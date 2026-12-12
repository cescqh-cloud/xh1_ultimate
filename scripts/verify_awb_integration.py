"""Exercise native upper WB postprocessing, with explicit synthetic inputs.

This does not emulate sensor/DSP AWB statistics, menu actions, or camera timing.
Only memset, thread/mutex and capture scheduler descriptor plumbing are stubbed.
Native default parameter loading and the parent call execute in ARM. Stop at
the final fine-adjustment entry: no claim is made about unavailable device LUTs.
This measures the cache input, upstream of the later still-output patch.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
from pathlib import Path

from unicorn import Uc, UC_ARCH_ARM, UC_MODE_ARM, UC_HOOK_CODE, UC_HOOK_MEM_READ
from unicorn.arm_const import (
    UC_CPU_ARM_CORTEX_A15,
    UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3,
    UC_ARM_REG_R4, UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R7,
    UC_ARM_REG_R8, UC_ARM_REG_R9, UC_ARM_REG_R10, UC_ARM_REG_R11,
    UC_ARM_REG_R12, UC_ARM_REG_SP, UC_ARM_REG_LR, UC_ARM_REG_PC,
    UC_ARM_REG_CPSR,
)

RETURN = 0xFFFF0000
RAM = 0x04000000
STACK = 0x0500F000
MAIN = 0x012F3050
WB = MAIN + 0x243
REGS = [UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3,
        UC_ARM_REG_R4, UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R7,
        UC_ARM_REG_R8, UC_ARM_REG_R9, UC_ARM_REG_R10, UC_ARM_REG_R11,
        UC_ARM_REG_R12]
PARAM = 0x06000000
RECORD = RAM
CONTEXT = RAM + 0x5000
DESCRIPTOR = RAM + 0x6000


class NativeMachine:
    def __init__(self, image: bytes) -> None:
        self.uc = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        self.uc.ctl_set_cpu_model(UC_CPU_ARM_CORTEX_A15)
        self.uc.mem_map(0, (len(image)+0xFFF) & ~0xFFF)
        self.uc.mem_write(0, image)
        self.uc.mem_map(RAM, 0x10000)
        self.uc.mem_map(0x05000000, 0x10000)
        self.uc.mem_map(RETURN, 0x1000)
        self.visited = set()
        self.calls = []
        self.uc.hook_add(UC_HOOK_CODE, self.on_code)
        self.uc.mem_map(PARAM, 0x200000)
        self.uc.mem_write(0x116B728, struct.pack("<I", PARAM))
        self.plumbing: list[dict[str, object]] = []
        self.raw_selection_reads: list[int] = []
        self.trace: list[int] = []
        self.uc.hook_add(UC_HOOK_MEM_READ, self.on_read)

    def on_read(self, uc, _access, address, size, _value, _data) -> None:
        if address <= WB < address + size:
            self.raw_selection_reads.append(uc.reg_read(UC_ARM_REG_PC))

    def on_code(self, uc, address: int, size: int, data: object) -> None:
        self.visited.add(address)
        self.trace.append(address)
        if address == 0xD3B5B0:
            dst = uc.reg_read(UC_ARM_REG_R0)
            value = uc.reg_read(UC_ARM_REG_R1) & 255
            length = uc.reg_read(UC_ARM_REG_R2)
            uc.mem_write(dst, bytes([value]) * length)
            self.calls.append(f"mock memset({dst:#x}, {value}, {length})")
            uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))
        returns = {
            0xD373D4: (0, "thread identity"),
            0xD37284: (0, "thread lock"),
            0x18A6B04: (DESCRIPTOR, "scheduler descriptor lookup"),
            0x18A8C04: (0, "scheduler dependency wait"),
            0x18A8D44: (0, "scheduler completion"),
            0x18A891C: (0, "scheduler skipped-stage completion"),
            0x18A8488: (0, "scheduler stage status"),
        }
        if address in returns:
            value, name = returns[address]
            self.plumbing.append({"address": hex(address), "name": name,
                                  "return": value})
            uc.reg_write(UC_ARM_REG_R0, value)
            uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

    def call(self, start: int, args: tuple[int, ...] = (), *, stop: int = RETURN,
             extra: dict[int, int] | None = None, stack_args: tuple[int, ...] = ()) -> int:
        self.visited = set()
        self.calls = []
        self.plumbing = []
        self.raw_selection_reads = []
        self.trace = []
        self.uc.reg_write(UC_ARM_REG_CPSR, 0x13)
        for index, reg in enumerate(REGS):
            self.uc.reg_write(reg, 0x11110000 + index * 0x101)
        for reg, value in zip(REGS, args):
            self.uc.reg_write(reg, value)
        for reg, value in (extra or {}).items():
            self.uc.reg_write(reg, value)
        self.uc.reg_write(UC_ARM_REG_SP, STACK)
        self.uc.reg_write(UC_ARM_REG_LR, RETURN)
        if stack_args:
            self.uc.mem_write(STACK, struct.pack("<"+"I"*len(stack_args), *stack_args))
        try:
            self.uc.emu_start(start, stop, count=2000000)
        except Exception as exc:
            raise RuntimeError(f"pc={self.uc.reg_read(UC_ARM_REG_PC):#x} "
                               f"visited={len(self.visited)} calls={self.calls[-3:]} "
                               f"plumbing={self.plumbing[-3:]}") from exc
        pc = self.uc.reg_read(UC_ARM_REG_PC)
        assert pc == stop, (f"budget/early end pc={pc:#x}, target={stop:#x} "
                            f"plumbing={self.plumbing} "
                            f"trace={[hex(x) for x in self.trace[-40:]]}")
        return self.uc.reg_read(UC_ARM_REG_R0)

    def initialise_defaults(self) -> dict[str, object]:
        self.call(0xD23C54)
        return {"entry": "0x00D23C54", "instruction_addresses": len(self.visited),
                "mocks": self.calls.copy(), "native_wb_parameter_204": self.uc.mem_read(PARAM+0x204, 1)[0]}

    def convert(self, value: int, source: int, target: int) -> int:
        return self.call(0xC13838, (0x204, value, source, target))

    def set_wb(self, value: int) -> int:
        self.uc.mem_write(0x1384146, bytes([0]))
        self.uc.mem_write(0x138E569, bytes([0]))
        return self.call(0xBCB2E8, (0x204, value, 0, 7))

    def prepare_record(self, ui: int, grid: tuple[int, int] = (0, 0)) -> dict[str, int]:
        bkup = self.convert(ui, 0, 1)
        mode = self.convert(bkup, 1, 3)
        dev = self.convert(bkup, 1, 4)
        assert (bkup, mode, dev) == (ui, 0, 2)
        assert self.set_wb(bkup) == 1
        assert self.uc.mem_read(WB, 1)[0] == ui
        self.call(0xD23C30, (0x204, dev))
        self.uc.mem_write(RECORD, bytes(0x4000))
        self.uc.mem_write(CONTEXT, struct.pack("<I", RECORD))
        self.uc.mem_write(DESCRIPTOR, bytes(0x100))
        self.uc.mem_write(RECORD+0x1894, struct.pack("<I", 10))
        for offset, value in {0x350: 1, 0x354: 2, 0x363: mode,
                              0x364: grid[0] & 255, 0x365: grid[1] & 255,
                              0x717: 1, 0x2E4C: 1}.items():
            self.uc.mem_write(RECORD+offset, bytes([value]))
        for offset in (0xCAE, 0x2960, 0x296C):
            self.uc.mem_write(RECORD+offset, struct.pack("<3H", 302, 380, 877))
        return {"ui": ui, "bkup_main_243": self.uc.mem_read(WB, 1)[0],
                "native_mode_363": mode, "devpara_conversion": dev}

    def native_parent(self, ui: int, parent_variant: int = 0,
                      grid: tuple[int, int] = (0, 0)) -> dict[str, object]:
        selection = self.prepare_record(ui, grid)
        if parent_variant == 1:
            self.uc.mem_write(RECORD+0x354, bytes([0x20]))
            self.uc.mem_write(RECORD+0x38E, bytes([2]))
        self.call(0x18A9064, (CONTEXT,))
        recalc_stage = {
            "entry": "0x018A9064", "returned": True,
            "record_flags_2e4a_2e4b": list(self.uc.mem_read(RECORD+0x2E4A, 2)),
            "entered_old_wrapper": 0x1762F88 in self.visited,
            "entered_priority_hook": 0x156D484 in self.visited,
            "main_243_reads": [hex(x) for x in self.raw_selection_reads],
            "mocks": self.calls.copy(), "plumbing": self.plumbing.copy(),
        }
        # Stop at the real final-math input boundary; device calibration values
        # are not available and final color output is intentionally unclaimed.
        self.call(0x18A9264, (CONTEXT, parent_variant), stop=0x192450C)
        pointer = self.uc.reg_read(UC_ARM_REG_R0)
        grb = struct.unpack("<3H", self.uc.mem_read(pointer+4, 6))
        return {**selection, "parent_variant": parent_variant, "grid": grid,
                "entry": "0x018A9264", "stop": "0x0192450C",
                "fine_adjustment_input_grb": grb,
                "fine_adjustment_call_site": hex(self.uc.reg_read(UC_ARM_REG_LR)-4),
                "native_devpara_204": self.uc.mem_read(PARAM+0x204, 1)[0],
                "fine_adjustment_output_not_executed": True,
                "preceding_native_recalc_stage": recalc_stage,
                "record_296c": struct.unpack("<3H", self.uc.mem_read(RECORD+0x296C, 6)),
                "record_cae": struct.unpack("<3H", self.uc.mem_read(RECORD+0xCAE, 6)),
                "entered_native_parent": 0x1866824 in self.visited,
                "entered_awb_estimator": 0x175D9FC in self.visited,
                "entered_old_wrapper": 0x1762F88 in self.visited,
                "entered_priority_hook": 0x156D484 in self.visited,
                "main_243_reads": [hex(x) for x in self.raw_selection_reads],
                "mocks": self.calls.copy(), "plumbing": self.plumbing.copy(),
                "instruction_addresses": len(self.visited)}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("image", type=Path)
    ap.add_argument("--output", type=Path)
    args = ap.parse_args()
    image = args.image.read_bytes()
    for address, word in {0x18A9064: 0xE92D4FF0, 0x18A9264: 0xE92D4878,
                          0x1866824: 0xE92D4FF0, 0x192450C: 0xE92D48F0}.items():
        assert struct.unpack_from("<I", image, address)[0] == word, f"unsupported code layout at {address:#x}"
    machine = NativeMachine(image)
    defaults = machine.initialise_defaults()
    cases = [machine.native_parent(ui, variant) for variant in (0, 1) for ui in (0, 12, 13)]
    result = {"image": args.image.name, "sha256": hashlib.sha256(image).hexdigest(),
              "estimator_bypass_reproduced": True,
              "hardware_verified": False, "full_ui_to_capture_integration_verified": False,
              "exit_zero_meaning": "Cached gains reached the native fine-adjustment entry. The still output is tested by verify_awb_capture_output.",
              "scope": __doc__, "defaults": defaults,
              "cases": cases,
              "assertions": {"all_modes_have_same_native_gain_input": len({tuple(c['fine_adjustment_input_grb']) for c in cases}) == 1,
                             "all_cases_enter_native_postprocessor": all(c['entered_native_parent'] for c in cases),
                             "all_cases_have_auto_devpara": all(c['native_devpara_204'] == 2 for c in cases),
                             "all_recalc_flags_are_zero": all(c['preceding_native_recalc_stage']['record_flags_2e4a_2e4b'] == [0, 0] for c in cases),
                             "all_inputs_are_nonzero_warm_grb": all(c['fine_adjustment_input_grb'] == (302, 380, 877) for c in cases),
                             "recalc_flags_zero_bypasses_old_wrapper": all(not c['preceding_native_recalc_stage']['entered_old_wrapper'] for c in cases),
                             "recalc_flags_zero_bypasses_priority_hook": all(not c['preceding_native_recalc_stage']['entered_priority_hook'] for c in cases),
                             "no_case_reads_main_243_in_native_postprocessing": all(not c['main_243_reads'] for c in cases),
                             "no_case_visits_old_priority_hook": all(not c['entered_priority_hook'] for c in cases)}}
    assert all(result["assertions"].values())
    encoded = json.dumps(result, ensure_ascii=False, indent=2)
    if args.output:
        args.output.write_text(encoded+"\n", encoding="utf-8")
    print(encoded)


if __name__ == "__main__":
    main()
