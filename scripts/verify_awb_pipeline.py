"""Execute released ARM instructions with synthetic RAM, not a camera test.

The original AWB estimator and memset are controlled at their entry points.
The conversion routine, NVRAM writer/reader, AWB wrapper and EXIF selector
execute in Unicorn. The still output is tested by verify_awb_capture_output.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
from pathlib import Path

from unicorn import Uc, UC_ARCH_ARM, UC_MODE_ARM, UC_HOOK_CODE
from unicorn.arm_const import (
    UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3,
    UC_ARM_REG_R4, UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R7,
    UC_ARM_REG_R8, UC_ARM_REG_R9, UC_ARM_REG_R10, UC_ARM_REG_R11,
    UC_ARM_REG_R12, UC_ARM_REG_SP, UC_ARM_REG_LR, UC_ARM_REG_PC,
    UC_ARM_REG_CPSR,
)

RETURN = 0xFFFF0000
RAM = 0x04000000
OUT = RAM + 0x8000
STACK = 0x0500F000
MAIN = 0x012F3050
WB = MAIN + 0x243
AWB_SCRATCH = 0x01D0BB00
REGS = [
    UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3,
    UC_ARM_REG_R4, UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R7,
    UC_ARM_REG_R8, UC_ARM_REG_R9, UC_ARM_REG_R10, UC_ARM_REG_R11,
    UC_ARM_REG_R12,
]


class Machine:
    def __init__(self, image: bytes) -> None:
        self.uc = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        self.uc.mem_map(0, (len(image) + 0xFFF) & ~0xFFF)
        self.uc.mem_write(0, image)
        self.uc.mem_map(RAM, 0x10000)
        self.uc.mem_map(0x05000000, 0x10000)
        self.uc.mem_map(RETURN, 0x1000)
        self.core_grb: tuple[int, int, int] | None = None
        self.core_return = 0
        self.visited: set[int] = set()
        self.calls: list[str] = []
        self.uc.hook_add(UC_HOOK_CODE, self.on_code)

    def on_code(self, uc: Uc, address: int, size: int, _data: object) -> None:
        self.visited.add(address)
        if address == 0x00D3B5B0:
            dst = uc.reg_read(UC_ARM_REG_R0)
            value = uc.reg_read(UC_ARM_REG_R1) & 0xFF
            length = uc.reg_read(UC_ARM_REG_R2)
            uc.mem_write(dst, bytes([value]) * length)
            self.calls.append(f"mock memset({dst:#x}, {value}, {length})")
            uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))
        elif address == 0x0175D9FC and self.core_grb is not None:
            dst = uc.reg_read(UC_ARM_REG_R1)
            uc.mem_write(dst, struct.pack("<3H", *self.core_grb))
            uc.reg_write(UC_ARM_REG_R0, self.core_return)
            self.calls.append(f"mock AWB estimator output={self.core_grb}, return={self.core_return}")
            uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

    def call(self, start: int, args: tuple[int, ...] = (), *, stop: int = RETURN,
             extra: dict[int, int] | None = None) -> int:
        self.visited = set()
        self.calls = []
        self.uc.reg_write(UC_ARM_REG_CPSR, 0x13)
        for index, reg in enumerate(REGS):
            self.uc.reg_write(reg, 0x11110000 + index * 0x101)
        for reg, value in zip(REGS, args):
            self.uc.reg_write(reg, value)
        for reg, value in (extra or {}).items():
            self.uc.reg_write(reg, value)
        self.uc.reg_write(UC_ARM_REG_SP, STACK)
        self.uc.reg_write(UC_ARM_REG_LR, RETURN)
        self.uc.emu_start(start, stop, count=100000)
        pc = self.uc.reg_read(UC_ARM_REG_PC)
        assert pc == stop, f"instruction budget/early termination pc={pc:#x}, target={stop:#x}"
        return self.uc.reg_read(UC_ARM_REG_R0)

    def convert(self, value: int, src: int, dst: int) -> int:
        return self.call(0x00C13838, (0x204, value, src, dst))

    def set_wb(self, value: int) -> int:
        # Disable stock diagnostic-log flags; keep the real setter/store path.
        self.uc.mem_write(0x01384146, b"\x00")
        self.uc.mem_write(0x0138E569, b"\x00")
        return self.call(0x00BCB2E8, (0x204, value, 0, 7))

    def get_wb(self) -> int:
        # Public getter follows C127A8 -> C48624 (returns context 7) -> C06810.
        return self.call(0x00B510B8, (0x204, 0))

    def awb(self, grb: tuple[int, int, int], status: int = 0) -> dict[str, object]:
        self.uc.mem_write(RAM, bytes(0x400))
        fallback = (302, 500, 600)
        self.uc.mem_write(RAM + 0x1C8, struct.pack("<3H", *fallback))
        self.uc.mem_write(OUT, bytes(6))
        self.core_grb = grb
        self.core_return = status
        self.call(0x01762F88, (RAM, OUT))
        self.core_grb = None
        output = struct.unpack("<3H", self.uc.mem_read(OUT, 6))
        return {
            "input_grb": grb, "awb_status": status, "output_grb": output,
            "hook_entered": 0x01762FF0 not in self.visited and status == 0,
            "mocks": self.calls.copy(),
        }

    def exif(self, scene: int = 2, native_mode: int = 0) -> dict[str, object]:
        self.uc.mem_write(RAM, bytes(0x400))
        self.uc.mem_write(RAM + 0x354, bytes([scene]))
        self.uc.mem_write(RAM + 0x363, bytes([native_mode]))
        result = self.call(0x018B8E88, (RAM,))
        return {"scene_354": scene, "native_wb_363": native_mode,
                "return": result, "hook_entered": 0x018B8EE8 in self.visited}


def verify(image: bytes, filename: str = "ffboot.bin") -> dict[str, object]:
    machine = Machine(image)
    results: dict[str, object] = {
        "firmware": filename, "size": len(image),
        "sha256": hashlib.sha256(image).hexdigest(),
        "scope": "Released ARM instructions in Unicorn with synthetic RAM. Original AWB estimator and memset mocked. Direct wrapper calls bypass real menu and upstream ISP scheduling; not hardware or full firmware execution.",
        "ui_to_capture_integration_verified": False,
        "params_at_0x01baa930": struct.unpack_from("<6i", image, 0x01BAA930),
    }
    conversion = []
    pipelines = []
    legacy_wrapper = (struct.unpack_from("<I", image, 0x01762FEC)[0] >> 24) == 0xEA
    for ui in (0, 12, 13):
        bkup = machine.convert(ui, 0, 1)
        mode = machine.convert(ui, 0, 3)
        dev = machine.convert(ui, 0, 4)
        roundtrip_ui = machine.convert(bkup, 1, 0)
        assert (bkup, mode, dev, roundtrip_ui) == (ui, 0, 2, ui)
        conversion.append({"ui": ui, "bkup": bkup, "mode": mode,
                           "devpara": dev, "ui_from_bkup": roundtrip_ui})
        assert machine.set_wb(bkup) == 1
        saved = machine.get_wb()
        assert saved == ui == machine.uc.mem_read(WB, 1)[0]
        warm = machine.awb((302, 380, 877))
        daylight = machine.awb((302, 642, 512))
        indoor = machine.awb((302, 439, 753))
        exif = machine.exif(native_mode=mode)
        if legacy_wrapper:
            expected = {0: (302, 380, 877), 12: (302, 338, 991), 13: (302, 441, 755)}[ui]
            assert tuple(warm["output_grb"]) == expected
        else:
            assert tuple(warm["output_grb"]) == (302, 380, 877)
            assert tuple(indoor["output_grb"]) == (302, 439, 753)
            assert warm["hook_entered"] is False
        assert tuple(daylight["output_grb"]) == (302, 642, 512)
        assert exif["return"] == {0: 0, 12: 1, 13: 2}[ui]
        pipelines.append({"ui": ui, "saved_main_243": saved,
                          "warm": warm, "daylight": daylight, "indoor": indoor,
                          "exif": exif})
    results["conversion"] = conversion
    results["pipelines"] = pipelines
    machine.set_wb(13)
    failure = machine.awb((302, 380, 877), status=1)
    assert failure["output_grb"] == (302, 500, 600)
    assert failure["hook_entered"] is False
    results["stock_awb_failure_bypass"] = failure
    gate = [machine.exif(scene=scene) for scene in (0, 1, 2, 3, 4, 0x1D, 0x1F, 0x21, 0x22, 0x23, 0x24, 0x2C)]
    results["exif_stock_scene_gate"] = gate
    for entry in gate:
        assert entry["return"] in (0, 2)
    results["checks_passed"] = True
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    results = verify(args.image.read_bytes(), args.image.name)
    encoded = json.dumps(results, ensure_ascii=False, indent=2)
    if args.output is not None:
        args.output.write_text(encoded + "\n", encoding="utf-8")
    print(encoded)


if __name__ == "__main__":
    main()
