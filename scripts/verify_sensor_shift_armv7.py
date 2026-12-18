"""Run the standalone ARMv7 RGB8 row compositor on two JPEGs in Unicorn."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import sys
import time

import numpy as np
from PIL import Image
from unicorn import (
    UC_ARCH_ARM, UC_MODE_ARM, UC_PROT_EXEC, UC_PROT_READ, UC_PROT_WRITE, Uc,
)
from unicorn.arm_const import (
    UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_SP, UC_CPU_ARM_CORTEX_A9,
)

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from xh1_computational_engine.stitch import find_max_crop, validate_offset_measurements

PAGE = 4096
A, B, OUT = 0x100000, 0x200000, 0x300000
REQUEST, STACK, HALT = 0x400000, 0x500000, 0x600000
STACK_BYTES = 4 * PAGE
GUARD = b"\x63" * 16


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def pages(size):
    return (size + PAGE - 1) & -PAGE


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def compile_row(cc: Path, output: Path) -> str:
    zig = cc.stem.lower() == "zig"
    target = (["cc", "-target", "arm-freestanding-eabi", "-mcpu=cortex_a9"] if zig
              else ["-march=armv7-a", "-mfloat-abi=soft"])
    command = [
        str(cc), *target, "-marm", "-std=c11", "-O2", "-ffreestanding", "-fno-builtin",
        "-fno-stack-protector", "-fno-unwind-tables", "-fno-asynchronous-unwind-tables",
        "-Wall", "-Wextra", "-Werror", "-nostdlib",
        "-Wl,-e,mosaic_blend_row,--build-id=none",
        str(ROOT / "xh1_computational_engine" / "armv7" / "mosaic_row.c"), "-o", str(output),
    ]
    subprocess.run(command, check=True)
    return subprocess.check_output([str(cc), "version" if zig else "--version"], text=True).splitlines()[0]


def load_elf(cpu: Uc, data: bytes) -> tuple[int, int, int]:
    check(data[:7] == b"\x7fELF\x01\x01\x01", "Expected little-endian ELF32")
    kind, machine, _, entry, phoff, _, _, _, entsize, count = struct.unpack_from("<HHIIIIIHHH", data, 16)
    check(kind == 2 and machine == 40 and entry % 4 == 0 and entsize == 32, "Expected executable ARM/A32")
    protections = {}
    loads = []
    executable_bytes = 0
    for index in range(count):
        row = struct.unpack_from("<8I", data, phoff + index * entsize)
        ptype, offset, address, _, file_size, mem_size, flags, _ = row
        if ptype != 1 or mem_size == 0:
            continue
        check(file_size <= mem_size and offset + file_size <= len(data), "Invalid ELF load length")
        check(PAGE <= address and address + mem_size <= A, "ELF load overlaps scanline workspace")
        prot = ((UC_PROT_READ if flags & 4 else 0) |
                (UC_PROT_WRITE if flags & 2 else 0) |
                (UC_PROT_EXEC if flags & 1 else 0))
        for page in range(address & -PAGE, pages(address + mem_size), PAGE):
            protections[page] = protections.get(page, 0) | prot
        loads.append((address, offset, file_size, mem_size, flags))
        if flags & 1:
            executable_bytes += file_size
    check(any(addr <= entry < addr + size and flags & 1 for addr, _, size, _, flags in loads),
          "ELF entry is outside executable data")
    for page, prot in protections.items():
        check(not (prot & UC_PROT_WRITE and prot & UC_PROT_EXEC), "Writable executable ELF page")
        cpu.mem_map(page, PAGE, prot)
    for addr, offset, size, _, _ in loads:
        if size:
            cpu.mem_write(addr, data[offset:offset+size])
    return entry, executable_bytes, len(protections) * PAGE


class ArmRow:
    def __init__(self, elf: bytes, max_source_width: int, max_output_width: int):
        self.cpu = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        self.cpu.ctl_set_cpu_model(UC_CPU_ARM_CORTEX_A9)
        self.entry, self.executable_bytes, self.code_mapped_bytes = load_elf(self.cpu, elf)
        self.source_pages = pages(max_source_width * 3)
        self.output_pages = pages(max_output_width * 3 + 2 * len(GUARD))
        self.max_output_width = max_output_width
        check(max(self.source_pages, self.output_pages) < B - A, "Scanline workspace is too wide")
        self.cpu.mem_map(A, self.source_pages, UC_PROT_READ)
        self.cpu.mem_map(B, self.source_pages, UC_PROT_READ)
        self.cpu.mem_map(OUT, self.output_pages, UC_PROT_READ | UC_PROT_WRITE)
        self.cpu.mem_map(REQUEST, PAGE, UC_PROT_READ)
        self.cpu.mem_map(STACK, STACK_BYTES, UC_PROT_READ | UC_PROT_WRITE)

    def stage_source(self, base, row):
        if row is None:
            return 0, 0
        check(len(row) % 3 == 0 and 0 < len(row) <= self.source_pages, "Invalid source row")
        # The right edge abuts an unmapped page.
        pointer = base + self.source_pages - len(row)
        self.cpu.mem_write(pointer, row)
        return pointer, len(row) // 3

    def blend(self, a, b, a_left, b_left, left, width) -> tuple[int, bytes]:
        cpu = self.cpu
        check(0 <= width <= self.max_output_width, "Invalid output row length")
        ap, aw = self.stage_source(A, a)
        bp, bw = self.stage_source(B, b)
        byte_count = width * 3
        address = OUT + len(GUARD)
        cpu.mem_write(OUT, GUARD + b"\xA5" * byte_count + GUARD)
        cpu.mem_write(REQUEST, struct.pack("<IIIiiiIII", ap, bp, address,
                                          a_left, b_left, left, aw, bw, width))
        cpu.reg_write(UC_ARM_REG_R0, REQUEST)
        cpu.reg_write(UC_ARM_REG_SP, STACK + STACK_BYTES)
        cpu.reg_write(UC_ARM_REG_LR, HALT)
        cpu.emu_start(self.entry, HALT, count=512 + 150 * width)
        check(cpu.reg_read(UC_ARM_REG_PC) == HALT, "Scanline routine did not return")
        check(cpu.mem_read(OUT, len(GUARD)) == GUARD, "Leading output canary changed")
        check(cpu.mem_read(address + byte_count, len(GUARD)) == GUARD, "Trailing output canary changed")
        return cpu.reg_read(UC_ARM_REG_R0), bytes(cpu.mem_read(address, byte_count))


def reference_row(rows, starts, left, width):
    """Accumulate independently over the output coordinates."""
    totals = np.zeros((width, 3), dtype=np.uint16)
    counts = np.zeros(width, dtype=np.uint16)
    for row, x in zip(rows, starts):
        if row is None:
            continue
        rgb = np.frombuffer(row, dtype=np.uint8).reshape(-1, 3)
        begin = max(left, x)
        end = min(left + width, x + len(rgb))
        if begin < end:
            totals[begin-left:end-left] += rgb[begin-x:end-x]
            counts[begin-left:end-left] += 1
    check(bool(counts.all()), "Reference crop contains an uncovered pixel")
    result = (totals + counts[:, None] // 2) // counts[:, None]
    return result.astype(np.uint8).tobytes(), int(np.count_nonzero(counts == 1))


def edge_cases(arm):
    a = bytes([10, 120, 255, 100, 150, 101, 150, 200, 0])
    b = bytes([101, 151, 100, 201, 0, 255, 4, 40, 24])
    for rows, starts, left, width in [
        ((a, b), (-2, 0), -2, 5),
        ((a, b), (1, -2), -2, 6),
        ((None, b), (4, -2), -1, 2),
        ((a, None), (2**31-1, 0), 2**31-1, 3),
    ]:
        expected, _ = reference_row(rows, starts, left, width)
        check(arm.blend(*rows, *starts, left, width) == (0, expected), "ARM edge case mismatch")
    check(arm.blend(a, b, 0, 4, 0, 7) == (1, b"\xa5"*21), "Gap must leave output untouched")
    check(arm.blend(a, b, 0, 0, 0, 0) == (2, b""), "Zero-width row must be rejected")


def synthetic_pair(folder: Path, size, delta):
    """Encode two windows from one seeded scene as separate JPEGs."""
    width, height = size
    dx, dy = delta
    bounds = width + abs(dx), height + abs(dy)
    rng = np.random.default_rng(6424)
    small = rng.integers(8, 248, size=(bounds[1]//4+1, bounds[0]//4+1, 3), dtype=np.uint8)
    scene = Image.fromarray(small).resize(bounds, Image.Resampling.BICUBIC)
    x, y = max(-dx, 0), max(-dy, 0)
    paths = []
    for name, (ox, oy) in zip(("first", "second"), ((x, y), (x+dx, y+dy))):
        path = folder / (name + ".jpg")
        with path.open("xb") as stream:
            scene.crop((ox, oy, ox+width, oy+height)).save(
                stream, format="JPEG", quality=94, subsampling=0,
            )
        paths.append(path)
    return paths


def read_jpeg(path):
    with Image.open(path, formats=("JPEG",)) as image:
        check(image.getexif().get(274, 1) == 1, "Use JPEGs in the native camera orientation")
        return np.array(image.convert("RGB"))


def verify(args):
    args.out.mkdir(parents=True, exist_ok=False)
    paths = args.jpeg or synthetic_pair(args.out, args.size, args.offset)
    a, b = map(read_jpeg, paths)
    check(a.shape == b.shape, "JPEG dimensions must match")
    height, width = a.shape[:2]
    dx, dy = args.offset
    check(abs(dx) < width and abs(dy) < height, "Known offsets must leave some image overlap")
    offsets = [(0, 0), (dx, dy)]
    measurements = validate_offset_measurements([a, b], offsets)
    check(max(abs(measurements[1][0]-dx), abs(measurements[1][1]-dy)) <= 0.5,
          "Measured image displacement differs from the known integer offset")
    left, top, crop_width, crop_height = find_max_crop(offsets, width, height, (65, 24))
    check(crop_width > width, "The crop must add horizontal coverage")

    elf = args.out / "mosaic_row.elf"
    compiler = compile_row(args.cc.resolve(strict=True), elf)
    arm = ArmRow(elf.read_bytes(), max(width, 3), max(crop_width, 7))
    edge_cases(arm)
    result = np.empty((crop_height, crop_width, 3), dtype=np.uint8)
    single_source = 0
    start = time.perf_counter()
    for iy in range(crop_height):
        y = top + iy
        row0 = a[y].tobytes() if 0 <= y < height else None
        row1 = b[y - dy].tobytes() if 0 <= y - dy < height else None
        status, actual = arm.blend(row0, row1, 0, dx, left, crop_width)
        wanted, single = reference_row((row0, row1), (0, dx), left, crop_width)
        check(status == 0 and actual == wanted, f"ARM differs from the reference at row {iy}")
        result[iy] = np.frombuffer(actual, dtype=np.uint8).reshape(crop_width, 3)
        single_source += single
    elapsed = time.perf_counter() - start

    png = args.out / "mosaic.png"
    with png.open("xb") as stream:
        Image.fromarray(result).save(stream, format="PNG")
    report = {
        "evidence": "synthetic_jpeg_windows" if args.jpeg is None else "supplied_jpeg_pair",
        "run": "ARMv7-A/A32 row compositing in Unicorn on Cortex-A9, with host JPEG decode and PNG encode",
        "compiler": compiler,
        "source_width_height": [width, height],
        "input_sha256": [sha256(path) for path in paths],
        "known_offset_xy": [dx, dy],
        "measured_offset_xy": list(measurements[1][:2]),
        "crop_xywh": [left, top, crop_width, crop_height],
        "rows_verified": crop_height,
        "differing_bytes": 0,
        "pixels_with_one_source": single_source,
        "pixels_outside_reference": crop_width * crop_height
        - max(0, min(width, left + crop_width) - max(0, left))
        * max(0, min(height, top + crop_height) - max(0, top)),
        "row_data_bytes": (2 * width + crop_width) * 3 + 36,
        "row_workspace_page_bytes": 2 * arm.source_pages + arm.output_pages + PAGE + STACK_BYTES,
        "elf_executable_load_bytes": arm.executable_bytes,
        "elf_mapped_bytes": arm.code_mapped_bytes,
        "edge_cases_verified": 6,
        "elf_sha256": sha256(elf),
        "mosaic_sha256": sha256(png),
        "row_comparison_seconds": round(elapsed, 4),
    }
    with (args.out / "report.json").open("x", encoding="utf-8") as stream:
        json.dump(report, stream, indent=2)
        stream.write("\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cc", required=True, type=Path, help="zig.exe or arm-none-eabi-gcc")
    parser.add_argument("--out", required=True, type=Path, help="A new output directory")
    parser.add_argument("--jpeg", type=Path, nargs=2, help="Optional JPEG pair in placement order")
    parser.add_argument("--size", type=int, nargs=2, default=(720, 480),
                        metavar=("WIDTH", "HEIGHT"), help="Synthetic JPEG dimensions")
    parser.add_argument("--offset", type=int, nargs=2, metavar=("DX", "DY"),
                        help="Pixel placement of JPEG 2 relative to JPEG 1")
    args = parser.parse_args()
    if args.jpeg is not None and args.offset is None:
        parser.error("--jpeg requires a known --offset")
    if args.offset is None:
        args.offset = (120, -16)
    if min(args.size) < 64:
        parser.error("Synthetic dimensions must be at least 64 pixels")
    if args.jpeg is None and any(abs(d) >= n for d, n in zip(args.offset, args.size)):
        parser.error("Synthetic JPEG windows must overlap")
    try:
        verify(args)
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"ARMv7 verification failed: {error}\n")
