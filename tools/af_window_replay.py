"""Offline X-H1 centered 2x window trial. No completion or face result injection."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import subprocess
from contextlib import closing
from pathlib import Path

import numpy as np
import unicorn as uc
from elftools.elf.elffile import ELFFile
from unicorn import arm_const as arm

if __package__:
    from . import af_face_replay as base
else:
    import af_face_replay as base

W, H = 640, 480
N = W * H * 2
BLANK = bytes((0, 0, 128, 128)) * (W * H // 2)
MODES = ("original", "copy", "crop", "blank", "crop_slot")
PICKS = [(256, 192), (320, 240), (400, 300), (17, 17), (622, 462)]


def sha(data):
    return hashlib.sha256(data).hexdigest()


def build_arm():
    """Clang emits an in-memory ARM object. Only execute a self-contained .text."""
    src = Path(__file__).with_name("af_center2x.c")
    cmd = [
        os.environ.get("CLANG", "clang"),
        "-target",
        "armv7-none-eabi",
        "-march=armv7-a",
        "-marm",
        "-mfloat-abi=soft",
        "-ffreestanding",
        "-fno-builtin",
        "-fno-stack-protector",
        "-fno-vectorize",
        "-fno-slp-vectorize",
        "-Wall",
        "-Wextra",
        "-Werror",
        "-O2",
        "-c",
        str(src),
        "-o",
        "-",
    ]
    obj = ELFFile(io.BytesIO(subprocess.check_output(cmd)))
    idx = obj.get_section_index(".text")
    text = obj.get_section(idx).data()
    if obj["e_machine"] != "EM_ARM" or not obj.little_endian or not 0 < len(text) <= 4096:
        raise ValueError("expected one small little-endian ARM routine")
    for sec in obj.iter_sections():
        if sec["sh_type"] in ("SHT_REL", "SHT_RELA") and sec["sh_info"] == idx and sec.data_size:
            raise ValueError("unresolved code relocation")
    (symbol,) = obj.get_section_by_name(".symtab").get_symbol_by_name("center2x")
    if symbol["st_value"] != 0 or symbol["st_shndx"] != idx:
        raise ValueError("unexpected ARM entry point")
    return text


def arm_crop(frame, code, *, offset=-0x100000):
    """Run the freestanding kernel in a separate VM with a read-only input."""
    src = base.FRAME_B
    dst = src + offset
    pc, stop, stack = 0x05000000, 0x05001000, 0x05100000
    c = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_ARM)
    c.ctl_set_cpu_model(arm.UC_CPU_ARM_CORTEX_A15)
    c.mem_map(pc, 4096, base.RX)
    c.mem_write(pc, code)
    c.mem_map(stack - 4096, 4096, base.RW)
    c.mem_map(src, N, uc.UC_PROT_READ)
    c.mem_write(src, frame[:N])
    # Only map disjoint, aligned targets. Bad pointer fixtures must return
    # without a store. Include the last page of non-page-aligned buffers.
    if abs(offset) >= N and dst % 8 == 0 and 0 < dst <= 0xFFFFFFFF - N:
        lo, hi = dst & ~4095, (dst + N + 4095) & ~4095
        c.mem_map(lo, hi - lo, base.RW)
        c.mem_write(dst, bytes([0xA5]) * N)
    for i, v in enumerate([src, len(frame), dst, N]):
        c.reg_write(arm.UC_ARM_REG_R0 + i, v)
    c.reg_write(arm.UC_ARM_REG_SP, stack)
    c.reg_write(arm.UC_ARM_REG_LR, stop)
    c.emu_start(pc, stop, count=6_000_000)
    if c.reg_read(arm.UC_ARM_REG_PC) != stop or c.reg_read(arm.UC_ARM_REG_SP) != stack:
        raise RuntimeError("crop kernel did not return normally")
    if c.reg_read(arm.UC_ARM_REG_R0):
        raise ValueError("bad frame length, alignment or overlap")
    return bytes(c.mem_read(dst, N))


def pairs(data):
    return np.frombuffer(data, np.uint8).reshape(H, W // 2, 4)


def plane(data):
    return pairs(data)[:, :, :2].reshape(H, W)


def reference(frame):
    # Compute the answer by independent coordinate indexing in three planes.
    rows = 120 + np.arange(H) // 2
    cols = 160 + np.arange(W) // 2
    expected = np.empty((H, W // 2, 4), np.uint8)
    expected[:, :, :2] = plane(frame)[rows[:, None], cols].reshape(H, W // 2, 2)
    expected[:, :, 2:] = pairs(frame)[rows[:, None], cols[::2] // 2, 2:]
    return expected.tobytes()


def test_frame():
    y, x = np.indices((H, W // 2))
    return np.stack((x + 3 * y, 5 * x - y, x ^ y, 7 * x + 11 * y), axis=-1).astype(np.uint8).tobytes()


def backmap(box):
    """Continuous edge coordinates for a half-open (x,y,width,height) rectangle."""
    x, y, w, h = box
    if not (0 <= x < x + w <= W and 0 <= y < y + h <= H):
        raise ValueError("box outside the 640x480 detector frame")
    return [160 + x / 2, 120 + y / 2, w / 2, h / 2]


def validated(image):
    if len(image) != base.IMAGE_BYTES or (digest := sha(image)) not in base.RELEASES:
        raise ValueError("use an approved full X-H1 Ultimate ffboot.bin")
    return digest


def submit(image, src, crop, state, mode):
    """Observe only through submission. No result bank, IRQ or callback is synthesized."""
    submitted = {"original": src, "copy": src, "crop": crop, "blank": BLANK, "crop_slot": crop}[mode]
    slot = base.FRAME_A if mode == "crop_slot" else base.FRAME_B
    expect = base.FRAME_B if mode == "original" else base.FRAME_A
    with closing(base.Camera(image)) as c:
        c.cpu.mem_write(base.FRAME_B, src)
        c.cpu.mem_write(base.FRAME_A, crop if mode == "original" else submitted)
        if mode in ("copy", "crop", "blank"):
            c.hook(0x191AC84, c.separate_input)
        accesses = [0, 0]

        def pixel_access(*_):
            accesses[0] += 1

        def bank_access(*_):
            accesses[1] += 1

        for start in (base.FRAME_A, base.FRAME_B):
            c.cpu.mem_protect(start, N, uc.UC_PROT_READ)
            c.watch(uc.UC_HOOK_MEM_READ | uc.UC_HOOK_MEM_WRITE, start, start + N - 1, pixel_access)
        c.watch(uc.UC_HOOK_MEM_READ | uc.UC_HOOK_MEM_WRITE, base.RESULTS, base.RESULTS + 207, bank_access)
        writes = []
        starts = []

        def observe(cpu, access, addr, size, value, user):
            writes.append((addr, size, value))
            if addr == base.START and value == 1:
                pointer = c.read(base.SOURCE)[0]
                if pointer not in (base.FRAME_A, base.FRAME_B):
                    raise RuntimeError("unexpected input address")
                # Host readback of guest memory, not a device or simulated DMA read.
                starts.append((pointer, c.read(base.SIZE, "HH"), sha(cpu.mem_read(pointer, N))))

        c.watch(uc.UC_HOOK_MEM_WRITE, 0xFFF71000, 0xFFF71FFF, observe)
        info = c.submit(2, slot, state=state, eye=False)
        if len(starts) != 1 or starts[0] != (expect, [W, H], sha(submitted)):
            raise RuntimeError(f"{mode} state {state}: unexpected buffer or geometry at start")
        if info["descriptor"][0] != expect or c.read(c.slot)[0] != slot:
            raise RuntimeError("descriptor / ring mismatch")
        if info["driver_rc"] or not info["pending"] or info["slot_mask"] != 2 or c.events:
            raise RuntimeError("unexpected driver state on return from submit")
        if accesses != [0, 0]:
            raise RuntimeError(f"unexpected ARM pixel or result accesses: {accesses}")
        norm = [(addr, size, 0 if addr == base.SOURCE else val) for addr, size, val in writes]
        return {
            "slot": base.hex32(slot),
            "source": base.hex32(starts[0][0]),
            "size": starts[0][1],
            "payload_sha256": starts[0][2],
            "start_count": len(starts),
            "write_count": len(writes),
            "normalized_writes": sha(json.dumps(norm).encode()),
            "exact_writes": sha(json.dumps(writes).encode()),
            "rc": info["driver_rc"],
            "frame_accesses": accesses[0],
            "result_accesses": accesses[1],
            "events": c.events,
            "mask": info["slot_mask"],
            "pending": info["pending"],
            "candidates": None,
        }


def sample_windows(image, frame):
    """Explicit 32x32 software samples in a fresh VM with no face submission."""
    luma = plane(frame)
    with closing(base.Camera(image)) as c:
        c.frame = base.FRAME_A
        c.cpu.mem_write(c.frame, frame)
        c.cpu.mem_protect(c.frame, N, uc.UC_PROT_READ)
        c.watch(uc.UC_HOOK_MEM_READ, c.frame, c.frame + N - 1, c.sample)
        dest = base.SCRATCH + 64
        samples = []
        for x, y in PICKS:
            c.offsets.clear()
            c.sites.clear()
            c.write(base.SCRATCH, "HH", x, y)
            c.cpu.mem_write(dest, bytes([0xAB]) * 1024)
            c.call(0x1AE74C4, dest, 32, 32, base.SCRATCH, 1024, 0, c.frame, W, H)
            actual = bytes(c.cpu.mem_read(dest, 1024))
            ref = luma[y - 16 : y + 16, x - 16 : x + 16].tobytes()
            diff = sum(m != n for m, n in zip(actual, ref))
            if diff or len(c.offsets) != 1024:
                raise RuntimeError(f"native sampling mismatch at {(x, y)}")
            samples.append(
                {
                    "xy": [x, y],
                    "reads": len(c.offsets),
                    "pc": sorted(c.sites),
                    "different_bytes": diff,
                    "sha256": sha(actual),
                }
            )
        return samples


def experiment(image, src, code):
    digest = validated(image)
    crop = arm_crop(src, code)
    ref = reference(src)
    if crop != ref:
        raise RuntimeError("ARM output differs from the independent planar reference")
    states = {}
    for state in (3, 4, 12):
        runs = {m: submit(image, src, crop, state, m) for m in MODES}
        if len({r["normalized_writes"] for r in runs.values()}) != 1:
            raise RuntimeError("register traces differed beyond the source address")
        states[str(state)] = runs
    return {
        "release": base.RELEASES[digest],
        "sha256": digest,
        "scope": "Offline CPU submission only. No face accelerator, completion event or synthetic candidate.",
        "hardware_read": None,
        "source_sha256": sha(src),
        "crop_sha256": sha(crop),
        "reference_sha256": sha(ref),
        "bytes_checked": N,
        "arm_bytes": len(code),
        "arm_sha256": sha(code),
        "roi_xywh": [160, 120, 320, 240],
        "states": states,
        "sampler": {
            name: sample_windows(image, data)
            for name, data in (("original", src), ("crop", crop), ("blank", BLANK))
        },
    }


# Public fixture provenance and the comparison procedure are in docs/research/af-window.md.
ASTRONAUT = "88431cd9653ccd539741b555fb0a46b61558b301d4110412b5bc28b5e3ea6cb5"


def photo_inputs(path):
    """Place the same known face twice in the crop and once outside it."""
    import cv2

    data = path.read_bytes()
    if sha(data) != ASTRONAUT:
        raise ValueError("the optional portrait fixture must be the pinned scikit-image astronaut.png")
    gray = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_GRAYSCALE)
    result = {}
    for name, x, y in [("left", 144, 144), ("right", 240, 208), ("outside", 0, 0)]:
        luma = np.full((H, W), 96, np.uint8)
        luma[y : y + 256, x : x + 256] = gray[::2, ::2]
        frame = np.full((H, W // 2, 4), 128, np.uint8)
        frame[:, :, :2] = luma.reshape(H, W // 2, 2)
        # Approximate center of the known subject at half the source resolution.
        result[name] = (frame.tobytes(), (x + 112, y + 57))
    return result


def external_check(src, zoom, center):
    """Independent sanity check on the pixels. No boxes are passed to the X-H1 VM."""
    import cv2

    cv2.setNumThreads(1)
    path = Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml"
    classifier = cv2.CascadeClassifier(str(path))

    def detect(frame):
        rects = classifier.detectMultiScale(
            plane(frame), scaleFactor=1.1, minNeighbors=5, minSize=(24, 24)
        )
        return sorted([list(map(int, box)) for box in rects])

    def mid(box):
        x, y, w, h = box
        return x + w / 2, y + h / 2

    def dist(a, b):
        return ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5

    def matching(rects):
        return [r for r in rects if dist(mid(r), center) <= 15]

    full = detect(src)
    crops = detect(zoom)
    mapped = [backmap(r) for r in crops]
    a, b = matching(full), matching(mapped)
    shift = dist(mid(a[0]), mid(b[0])) if len(a) == len(b) == 1 else None
    return {
        "engine": "OpenCV " + cv2.__version__,
        "classifier_sha256": sha(path.read_bytes()),
        "input_sha256": sha(zoom),
        "expected_center": list(center),
        "original_xywh": full,
        "crop_xywh": crops,
        "blank_xywh": detect(BLANK),
        "mapped_xywh": mapped,
        "center_shift": shift,
    }


def run(image, portrait=None, raw=None):
    validated(image)
    code = build_arm()
    if raw is not None:
        return {"raw": experiment(image, raw.read_bytes(), code)}
    cases = {"pattern": experiment(image, test_frame(), code)}
    if portrait is not None:
        for name, (src, center) in photo_inputs(portrait).items():
            report = experiment(image, src, code)
            zoom = arm_crop(src, code)
            if sha(zoom) != report["crop_sha256"]:
                raise RuntimeError("ARM crop was not deterministic")
            report["independent_opencv"] = external_check(src, zoom, center)
            cases[name] = report
    return cases


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fw", required=True, type=Path, help="full Ultimate ffboot.bin")
    inputs = parser.add_mutually_exclusive_group()
    inputs.add_argument(
        "--portrait", type=Path, help="add three positions of the pinned portrait fixture"
    )
    inputs.add_argument(
        "--raw", type=Path, help="one local 640x480 Y0 Y1 C0 C1 frame in place of the pattern"
    )
    args = parser.parse_args()
    try:
        report = run(args.fw.read_bytes(), args.portrait, args.raw)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
