#!/usr/bin/env python3
"""Read-only, CPU-side X-H1 face/eye ABI experiment. See docs/research/af-face.md.

Only full, pinned Ultimate SD images run. No network, live device access, firmware
patches, detector model, or real DMA. Every address here is in the guest VM.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import struct
from contextlib import closing
from pathlib import Path

import unicorn as uc
from unicorn import arm_const as arm

RELEASES = {
    "35bb2731ee4ad7008e4aad8bac4b68b46284496a13d045edb9e57f93f7554ba3": "v1.1.7-beta",
    "e42cfa6de3c71f6f25b84f263e5731480ef9f8d3f4ee4da6a2d0914ad559f36f": "v1.1.6",
}
IMAGE_BYTES = 51_232_768
# Same text/rodata/data boundaries as scripts/verify_af_boost.py. The small
# low segment supplies compiler helpers (e.g. division and word stores).
RX = uc.UC_PROT_READ | uc.UC_PROT_EXEC
RW = uc.UC_PROT_READ | uc.UC_PROT_WRITE
SEGMENTS = (
    (0x00040000, 0x00070000, RX),
    (0x00B51000, 0x00E79000, RX),
    (0x00E79000, 0x010C7000, uc.UC_PROT_READ),
    (0x010C7000, 0x0156D000, RW),
    (0x0156D000, 0x01B22000, RX),
    (0x01B22000, 0x01CD1000, uc.UC_PROT_READ),
    (0x01CD1000, 0x02658000, RW),
)
VIDEO = 0x01F9B7EC
RING = VIDEO + 0x10FC
LIVE_RING = VIDEO + 0xE9C
MANAGER = 0x020BDD60
DRIVER = 0x01D09B14
HISTORY = 0x02598FA0
FACES = 0x0259D160
OUTPUT = 0x01EAABA0
CONFIRM = 0x01D8DCAC
# Invented test addresses, not camera allocations.
FRAME_A, FRAME_B = 0x03600000, 0x03700000
SCRATCH, STACK = 0x03800000, 0x04008000
PUBLISHED = SCRATCH + 0x1000
NOTIFY, RETURN = 0x04010000, 0x04010004
SOURCE, START, SIZE = 0xFFF71048, 0xFFF71004, 0xFFF71040
STATUS, RESULTS = 0xFFF71818, 0xFFF71600


def hex32(value):
    return f"0x{value:08X}"


def signed(value):
    return value - (1 << 32) if value >= (1 << 31) else value


class Camera:
    """Single-threaded. Queue boundaries are captured, then replayed explicitly."""

    def __init__(self, image):
        self.cpu = c = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_ARM)
        c.ctl_set_cpu_model(arm.UC_CPU_ARM_CORTEX_A15)
        for lo, hi, perms in SEGMENTS:
            c.mem_map(lo, hi - lo, perms)
            c.mem_write(lo, image[lo:hi])
        for base, length in [
            (FRAME_A, 0x97000),
            (FRAME_B, 0x96000),
            (SCRATCH, 0x4000),
            (STACK - 0x8000, 0x9000),
            (0xFFF71000, 0x1000),
        ]:
            c.mem_map(base, length, RW)
        c.mem_map(NOTIFY, 0x1000, RX)
        c.reg_write(arm.UC_ARM_REG_C1_C0_2, 0xF00000)
        c.reg_write(arm.UC_ARM_REG_FPEXC, 0x40000000)
        self.handles = []
        self.tasks = {}
        self.events = []
        self.dispatch_trace = []
        self.queue = []
        self.writes = []
        self.descriptor = self.driver_rc = None
        self.notified = self.eye_done = 0
        self.result_reads = 0
        self.offsets = []
        self.windows = []
        self.sites = set()
        self.actor = 0x43
        self.manual_eye = True
        self.eye_rc = None
        self.job = None
        # OS boundaries: queue creation, critical sections, locks, timer.
        for pc in (
            0xD37BC8,
            0xD36E18,
            0xD36E28,
            0xD98810,
            0xD98858,
            0xD37AF4,
            0xD37B40,
            0xD3A66C,
            0xD3A690,
            0xD3A5E0,
            0xD3847C,
        ):
            self.hook(pc, self.ret)
        self.hook(0xD38468, self.tick)
        self.hook(0xD36F30, self.register)
        self.hook(0xD373D4, lambda: self.ret(self.actor))
        self.hook(0xD37F58, self.send)
        self.hook(0xD381A8, self.receive)
        for site in (0x1AEEB70, 0x1A84F3C):
            self.hook(site, self.observe_dispatch)
        self.hook(0x1AE7F34, self.observe_worker)
        self.hook(0x1AE74C4, self.window_start)
        self.hook(0x1AE77AC, self.window_end)
        # Synthetic settings, frame geometry and fixed 4:3 aspect.
        self.hook(0xD23D18, self.ret)
        self.hook(0xD23A88, lambda: self.ret(1))
        self.hook(0x191A05C, self.geometry)
        self.hook(0x1919EE4, self.geometry)
        self.hook(0x1918D84, self.ret)
        # Observe the actual descriptor and return without changing them.
        self.hook(0x1AE94AC, self.observe_descriptor)
        self.hook(0x191B3DC, self.observe_return)
        self.hook(NOTIFY, self.notify)
        self.hook(0x1918CA0, self.eye_callback)
        self.hook(0x1A8D42C, self.eye_return)
        self.watch(uc.UC_HOOK_MEM_WRITE, 0xFFF71000, 0xFFF71FFF, self.mmio)
        self.watch(uc.UC_HOOK_MEM_READ, RESULTS + 16, RESULTS + 207, self.count_words)

    def close(self):
        for handle in self.handles:
            self.cpu.hook_del(handle)
        self.handles.clear()

    def hook(self, pc, fn):
        self.watch(uc.UC_HOOK_CODE, pc, pc, lambda *_: fn())

    def watch(self, kind, begin, end, fn):
        self.handles.append(self.cpu.hook_add(kind, fn, begin=begin, end=end))

    def read(self, address, fmt="I"):
        return list(struct.unpack("<" + fmt, self.cpu.mem_read(address, struct.calcsize("<" + fmt))))

    def write(self, address, fmt, *values):
        self.cpu.mem_write(address, struct.pack("<" + fmt, *values))

    def reg(self, index):
        return self.cpu.reg_read(arm.UC_ARM_REG_R0 + index)

    def ret(self, value=0):
        self.cpu.reg_write(arm.UC_ARM_REG_R0, value)
        self.cpu.reg_write(arm.UC_ARM_REG_PC, self.cpu.reg_read(arm.UC_ARM_REG_LR))

    def call(self, entry, *args):
        c = self.cpu
        for n in range(4):
            c.reg_write(arm.UC_ARM_REG_R0 + n, args[n] if n < len(args) else 0)
        for n, value in enumerate(args[4:]):
            self.write(STACK + n * 4, "I", value)
        c.reg_write(arm.UC_ARM_REG_SP, STACK)
        c.reg_write(arm.UC_ARM_REG_LR, RETURN)
        try:
            c.emu_start(entry, RETURN, count=15_000_000)
        except uc.UcError as exc:
            raise RuntimeError(f"guest {hex32(entry)} at {hex32(c.reg_read(arm.UC_ARM_REG_PC))}") from exc
        if c.reg_read(arm.UC_ARM_REG_PC) != RETURN or c.reg_read(arm.UC_ARM_REG_SP) != STACK:
            raise RuntimeError(f"guest {hex32(entry)} did not return with a balanced stack")
        return signed(self.reg(0))

    def tick(self):
        self.write(self.reg(0), "I", 100_000)
        self.ret()

    def register(self):
        task, name, _, _, entry = self.read(self.reg(0), "5I")
        label = bytes(self.cpu.mem_read(name, 8)).split(b"\0")[0].decode("ascii")
        self.tasks[label] = [task, hex32(entry)]
        self.ret()

    def send(self):
        event, sender, target, size, data = self.read(self.reg(1), "HBBII")
        if self.reg(0) != target:
            raise RuntimeError("queue destination mismatch")
        self.events.append([target, event, size])
        payload = bytes(self.cpu.mem_read(data, size)) if size else b""
        self.queue.append((event, sender, target, payload))
        if target == 0x84 and event == 0x18C5 and size == 152:
            self.job = payload
        self.ret()

    def receive(self):
        # An RTOS receive copies into an already allocated guest buffer.
        # Stop at the *next* wait, after one native dispatch iteration.
        if self.reg(0) != self.actor:
            raise RuntimeError("unexpected task at receive")
        if self.wait_sp is not None:
            self.cpu.emu_stop()
            return
        self.wait_sp = self.cpu.reg_read(arm.UC_ARM_REG_SP)
        event, sender, target, payload = self.queue.pop(0)
        addr = self.reg(1)
        dest = self.read(addr + 8)[0]
        expected = {0x4B: (0x0259BFAC, 8), 0x43: (0x01FA2EB0, 0xCC), 0x84: (0x0259DE50, 152)}
        base, capacity = expected[target]
        if dest != base or len(payload) > capacity:
            raise RuntimeError(f"unexpected receive buffer {hex32(dest)}")
        self.write(addr, "HBBI", event, sender, target, len(payload))
        if payload:
            self.cpu.mem_write(dest, payload)
        self.ret()

    def observe_dispatch(self):
        pc = self.cpu.reg_read(arm.UC_ARM_REG_PC)
        self.dispatch_trace.append([hex32(pc), hex32(self.reg(3))])

    def observe_worker(self):
        pc = self.cpu.reg_read(arm.UC_ARM_REG_PC)
        lr = self.cpu.reg_read(arm.UC_ARM_REG_LR)
        self.dispatch_trace.append([hex32(lr - 4), hex32(pc)])

    def window_start(self):
        self.window = (
            self.reg(0),
            self.reg(1),
            self.reg(2),
            self.read(self.reg(3), "HH"),
            len(self.offsets),
        )

    def window_end(self):
        dest, width, height, center, start = self.window
        data = self.cpu.mem_read(dest, width * height)
        self.windows.append(
            {
                "dimensions": [width, height],
                "center": center,
                "samples": len(self.offsets) - start,
                "unique_bytes": sorted(set(data)),
            }
        )

    def geometry(self):
        self.write(self.reg(0), "10I", 480, 640, 0, 0, 480, 640, 0, 0, 480, 640)
        self.ret()

    def observe_descriptor(self):
        self.descriptor = self.read(self.reg(1), "I5HB")

    def observe_return(self):
        self.driver_rc = signed(self.reg(0))

    def notify(self):
        self.notified += 1
        self.ret()

    def eye_callback(self):
        self.eye_done += 1
        if self.manual_eye:
            self.ret()

    def eye_return(self):
        self.eye_rc = signed(self.reg(0))

    def mmio(self, cpu, access, addr, size, value, user):
        if addr in (SOURCE, START):
            self.writes.append([addr, value])

    def count_words(self, cpu, access, addr, size, value, user):
        if size != 4 or addr != RESULTS + 16 + 4 * self.result_reads:
            raise RuntimeError("unexpected result bank read")
        self.result_reads += 1

    def submit(self, index, buf, width=640, height=480, ready=True, state=12, eye=False):
        # One eligible ring slot. The real selector, ownership and submit path run.
        self.write(DRIVER + 1, "B", 1)
        self.write(MANAGER, "B", 1)
        self.write(0x0259DE30, "6B", *([1] * 6))
        self.write(STATUS, "I", 0x01110111)
        self.write(VIDEO + 0x1CC, "BB", 1, 1)
        self.write(VIDEO + 0x1C, "B", state)
        self.write(VIDEO + 0x142, "B", int(eye))
        self.write(VIDEO + 0x120, "B", 0x21)
        self.write(VIDEO + 0x7010, "I", 640)
        self.frame = buf
        self.slot = slot = (RING if state == 12 else LIVE_RING) + index * 32
        self.write(slot, "IB7xII", buf, 3 if ready else 0, width, height)
        # Configure the normal size as the driver does on initialization.
        self.call(0x1AE8710)
        if self.call(0x191951C, 0, 100, 0x1A89558):
            raise RuntimeError("manager setup failed")
        self.call(0x1A8D5E4)
        pending = self.read(VIDEO + 0x29, "B")[0]
        return {
            "descriptor": self.descriptor,
            "driver_rc": self.driver_rc,
            "writes": self.writes,
            "register_size": self.read(SIZE, "HH"),
            "pending": pending,
            "slot_taken": self.read(VIDEO + 0x6FF2, "H")[0] if pending else None,
            "slot_mask": self.read(slot + 0x14)[0],
            "driver_state": self.read(DRIVER + 1, "B")[0],
        }

    def dispatch(self, actor):
        if not self.queue or self.queue[0][2] != actor:
            raise RuntimeError(f"no message for task {actor}")
        # Resume the face and MOVD loops after boot initialization. The eye
        # loop can start at its task entry. No handler is selected by Python.
        entry = {0x4B: 0x1AEEAE0, 0x43: 0x1A84EC8, 0x84: 0x1AE83CC}[actor]
        self.wait_sp = None
        self.actor = actor
        c = self.cpu
        c.reg_write(arm.UC_ARM_REG_SP, STACK)
        if actor == 0x4B:
            c.reg_write(arm.UC_ARM_REG_R4, DRIVER)
        if actor == 0x43:
            self.write(0x1FA2EAC, "I", 0x1FA2EB0)
            self.write(0x1FA2F84, "I", 0x1FA2F88)
        c.emu_start(entry, RETURN, count=15_000_000)
        if c.reg_read(arm.UC_ARM_REG_PC) != 0xD381A8 or c.reg_read(arm.UC_ARM_REG_SP) != self.wait_sp:
            raise RuntimeError(f"task {actor} did not return to its next receive")

    def publish(self, case):
        """Simulate completion, retaining all real coordinate transforms."""
        self.write(0x0259D7B3, "B", 100)
        center = {"left": 102, "right": 306, "split": 102, "split_x240": 153}.get(case, 204)
        count = int(case != "empty")
        # Synthetic level-0 result, 408x305 grid, half-size 16, Q7 units.
        raw = [300 << 16, (center - 16) * 128, (152 - 16) * 128 + 64]
        self.write(RESULTS, "I", count)
        if count:
            self.write(RESULTS + 16, "III", *raw)
        self.call(0x1AE9588)
        self.dispatch(0x4B)
        self.write(0x1EFB764 + 0x64, "I", NOTIFY)
        self.write(VIDEO + 0x1D0, "I", PUBLISHED)
        mode = self.read(VIDEO + 0x1C, "B")[0]
        self.table = self.read(0x1D01140 + 4 * mode)[0]
        self.dispatch(0x43)
        return {
            "raw": raw if count else [],
            "published": self.read(PUBLISHED, "7I"),
            "events": self.events,
            "notified": self.notified,
            "table": hex32(self.table),
            "after": [
                self.read(DRIVER + 1, "B")[0],
                self.read(MANAGER, "B")[0],
                self.read(VIDEO + 0x29, "B")[0],
                self.read(self.slot + 0x14)[0],
            ],
        }

    def separate_input(self):
        # Test fixture only: change the virtual CPU's face argument once.
        # Neither the slot nor the firmware code is edited.
        if self.reg(2) != FRAME_B:
            raise RuntimeError("unexpected original frame")
        self.cpu.reg_write(arm.UC_ARM_REG_R2, FRAME_A)

    def scheduled(self, state, enabled, case):
        """Let the 0x15E3 handler itself decide whether to call the eye API."""
        self.manual_eye = False
        if case in ("split", "split_x240"):
            self.cpu.mem_write(FRAME_A, bytes([37, 38, 250, 251]) * (640 * 480 // 2))
            self.cpu.mem_write(FRAME_B, bytes([128, 129, 252, 253]) * (640 * 480 // 2))
            self.hook(0x191AC84, self.separate_input)
        submit = self.submit(2, FRAME_B, state=state, eye=enabled)
        result = self.publish(case)
        masks = [submit["slot_mask"], self.read(self.slot + 0x14)[0]]
        pending = [self.read(VIDEO + 0x66, "B")[0]]
        eye = None
        if self.job is not None:
            eye = self.run_eye(self.eye_rc)
        if self.events[-1][:2] == [0x43, 0x1615]:
            self.dispatch(0x43)
            masks.append(self.read(self.slot + 0x14)[0])
            pending.append(self.read(VIDEO + 0x66, "B")[0])
        result.update(
            masks=masks,
            eye_pending=pending,
            eye=eye,
            submit=submit,
            slot_address=hex32(self.read(self.slot)[0]),
            dispatch=self.dispatch_trace,
        )
        return result

    def complete(self, case):
        self.write(0x0259D948, "4B", 100, 100, 100, 100)
        result = self.publish(case)
        if case == "public_only":
            # Move all three high-level copies without editing the detector records.
            for block in (PUBLISHED, OUTPUT, CONFIRM):
                if self.read(block, "7I") != result["published"]:
                    raise RuntimeError("public views did not match before edit")
                self.write(block + 4, "6I", 135, 215, 51, 51, 160, 240)
            result["after_edit"] = self.read(PUBLISHED, "7I")
        if case == "no_history":
            self.write(HISTORY, "B", 0)
        if case == "no_current":
            self.write(FACES, "B", 0)
        result["history_count"] = self.read(HISTORY, "B")[0]
        result["current_count"] = self.read(FACES, "B")[0]
        result["history_xy_q7"] = self.read(HISTORY + 10, "HH") if result["history_count"] else None
        result["internal_xy_q7"] = self.read(FACES + 4, "HH") if result["current_count"] else None
        result["eye"] = self.eye_request(int(case != "eye_off"))
        # Request fresh records through a second native caller after the eye control.
        # These are two of its views, not an identified autofocus command.
        self.call(0x19518A4)
        result["reader"] = {
            "selector_1": self.read(0x02053664, "7I"),
            "selector_3": self.read(0x020539D8, "7I"),
        }
        return result

    def sample(self, cpu, access, addr, size, value, user):
        if size != 1:
            raise RuntimeError("unexpected frame read width")
        self.offsets.append(addr - self.frame)
        self.sites.add(hex32(cpu.reg_read(arm.UC_ARM_REG_PC)))

    def eye_request(self, enabled):
        # A separate invocation, not evidence of automatic eye AF scheduling.
        self.write(SCRATCH, "II", 480, 640)
        rc = self.call(0x1919B24, self.frame, SCRATCH, 0, SCRATCH + 8, enabled, 0x1A89548)
        if self.job is None:
            return {"request_rc": rc, "reads": 0}
        return self.run_eye(rc)

    def run_eye(self, rc):
        base, width, height = struct.unpack_from("<IHH", self.job)
        if [base, width, height] != [self.frame, 640, 480]:
            raise RuntimeError("unexpected eye image descriptor")
        history = list(struct.unpack_from("<HH", self.job, 14))
        current = list(struct.unpack_from("<HH", self.job, 68))
        self.watch(uc.UC_HOOK_MEM_READ, base, base + 2 * width * height - 1, self.sample)
        self.dispatch(0x84)
        if not self.offsets:
            raise RuntimeError("no frame reads in eye worker")
        xs = [a % (2 * width) // 4 * 2 + a % 2 for a in self.offsets]
        ys = [a // (2 * width) for a in self.offsets]
        trace = struct.pack(f"<{len(self.offsets)}I", *self.offsets)
        return {
            "request_rc": rc,
            "frame": [hex32(base), width, height],
            "windows": self.windows,
            "history_xy_q7": history,
            "face_xy_q7": current,
            "reads": len(xs),
            "bounds_xyxy": [min(xs), min(ys), max(xs), max(ys)],
            "byte_lanes": sorted({a % 4 for a in self.offsets}),
            "read_pcs": sorted(self.sites),
            "offsets_sha256": hashlib.sha256(trace).hexdigest(),
            "callback_count": self.eye_done,
        }


def replay(image):
    if len(image) != IMAGE_BYTES:
        raise ValueError("expected the full 51,232,768 byte SD ffboot.bin")
    digest = hashlib.sha256(image).hexdigest()
    if digest not in RELEASES:
        raise ValueError("unknown ffboot.bin SHA-256, refusing to emulate")
    with closing(Camera(image)) as c:
        c.call(0x1AE9658)
        tasks = c.tasks
    cases = {
        "a": (0, FRAME_A),
        "b": (6, FRAME_B),
        "idle": (2, FRAME_A, 640, 480, False),
        "misaligned": (2, FRAME_A + 4),
        "aligned_plus_8": (2, FRAME_A + 8),
    }
    for width, height in [(320, 240), (404, 303), (508, 381), (416, 312)]:
        cases[f"{width}x{height}"] = (2, FRAME_A, width, height)
    inputs, reads, frames = {}, {}, {}
    for name, args in cases.items():
        with closing(Camera(image)) as c:
            inputs[name] = c.submit(*args)
    for reported in (0, 1, 10, 16, 32):
        with closing(Camera(image)) as c:
            c.write(RESULTS, "I", reported)
            c.call(0x1AE9114, SCRATCH)
            reads[str(reported)] = c.result_reads
    for name in (
        "left",
        "center",
        "right",
        "empty",
        "no_history",
        "no_current",
        "eye_off",
        "public_only",
    ):
        with closing(Camera(image)) as c:
            if c.submit(2, FRAME_A)["slot_mask"] != 2:
                raise RuntimeError("expected a held slot before completion")
            frames[name] = c.complete(name)
    scheduled = {}
    for name, state, enabled in (
        ("3", 3, True),
        ("4", 4, True),
        ("disabled", 4, False),
        ("split", 4, True),
        ("split_x240", 4, True),
    ):
        with closing(Camera(image)) as c:
            scheduled[name] = c.scheduled(state, enabled, name)
    return {
        "release": RELEASES[digest],
        "sha256": digest,
        "unicorn": uc.__version__,
        "scope": "CPU replay only. Synthetic MMIO, inputs and OS. Explicit eye requests in frames only.",
        "tasks": tasks,
        "submit": inputs,
        "slot_reads": reads,
        "frames": frames,
        "scheduled": scheduled,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fw", required=True, type=Path, help="Full release SD ffboot.bin")
    args = parser.parse_args()
    try:
        report = replay(args.fw.read_bytes())
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
