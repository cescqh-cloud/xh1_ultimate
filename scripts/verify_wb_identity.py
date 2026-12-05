"""Check WB UI identity through the original getter and Fn-menu refresh actor.

Requires verify_wb_menu.py and Unicorn. The commit segment stops immediately
after journal persistence; no display/ISP notification is simulated. Refresh
starts at the native menu actor with op=1 and Fn WB menu id=0x0F, then stops at
0x01580360 after the actor stores its selected row. This is not a physical
key, complete menu-exit, reboot, or imaging test.
"""
from __future__ import annotations

import argparse
import gc
import hashlib
import json
import struct
from pathlib import Path

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn.arm_const import (
    UC_ARM_REG_R0, UC_ARM_REG_PC, UC_ARM_REG_SP, UC_ARM_REG_LR,
    UC_ARM_REG_CPSR,
)
from verify_wb_menu import (
    Machine, REGS, MAIN, WB_OFFSET, PHOTO_CONTEXT, CURRENT_MENU, STACK, RETURN,
)

BKUP = (0, 9, 10, 11, 8, 1, 2, 3, 4, 5, 6, 7, 12, 13)
MODE = (0, 8, 9, 10, 11, 1, 2, 3, 4, 5, 6, 7, 0, 0)


class IdentityMachine(Machine):
    def __init__(self, image: bytes) -> None:
        super().__init__(image)
        self.phase = "initialise"
        self.wb_writes: list[dict[str, object]] = []
        self.getter_entries: list[dict[str, object]] = []
        self.actor_value: int | None = None
        self.uc.hook_add(UC_HOOK_CODE, self.trace_code)
        self.uc.hook_add(UC_HOOK_MEM_WRITE, self.trace_write)

    def on_code(self, uc, address: int, size: int, data: object) -> None:
        if address in (0x00B51098, 0x00BCB2E8, 0x00D420D0, 0x00D420FC, 0x00D3B5B0, 0x00D3B3CC):
            super().on_code(uc, address, size, data)

    def trace_code(self, uc, address: int, _size: int, _data: object) -> None:
        if address == 0x01734E7C:
            self.getter_entries.append({
                "phase": self.phase, "entry": hex(address),
                "item": uc.reg_read(UC_ARM_REG_R0),
                "caller_return": hex(uc.reg_read(UC_ARM_REG_LR)),
            })
        if address == 0x01580340:
            self.actor_value = uc.reg_read(UC_ARM_REG_R0)

    def trace_write(self, uc, _access: int, address: int, size: int,
                    value: int, _data: object) -> None:
        for bank in (0, 1):
            target = MAIN + bank * 0x1704 + WB_OFFSET
            if address <= target < address + size:
                shift = (target - address) * 8
                self.wb_writes.append({
                    "phase": self.phase, "bank": bank,
                    "pc": hex(uc.reg_read(UC_ARM_REG_PC)),
                    "before": uc.mem_read(target, 1)[0],
                    "after": (value >> shift) & 0xFF,
                })

    def call(self, address: int, *args: int, stop: int = RETURN) -> int:
        self.setter_calls = []
        self.mock_calls = []
        self.uc.reg_write(UC_ARM_REG_CPSR, 0x13)
        for index, reg in enumerate(REGS):
            self.uc.reg_write(reg, 0x11110000 + index * 0x101)
        for reg, value in zip(REGS, args):
            self.uc.reg_write(reg, value)
        self.uc.reg_write(UC_ARM_REG_SP, STACK)
        self.uc.reg_write(UC_ARM_REG_LR, RETURN)
        self.uc.emu_start(address, stop, count=2000000)
        pc = self.uc.reg_read(UC_ARM_REG_PC)
        if pc != stop:
            raise RuntimeError(f"instruction budget/early stop {pc:#x}; expected {stop:#x}")
        return self.uc.reg_read(UC_ARM_REG_R0)


def verify(image: bytes, filename: str = "ffboot.bin") -> dict[str, object]:
    cases: list[dict[str, object]] = []
    failures: list[str] = []
    for scene in (0x21, 0x22, 0x23, 0x24):
        for ui in range(14):
            machine = IdentityMachine(image)
            machine.uc.mem_write(PHOTO_CONTEXT, bytes([scene]))
            machine.phase = "native_commit"
            machine.call(0x0172C4DC, 0x204, ui, stop=0x0172E454)
            commit_setters = [c for c in machine.setter_calls if c["item"] == 0x204]
            commit_mocks = machine.mock_calls.copy()
            stored_before = machine.uc.mem_read(MAIN + WB_OFFSET, 1)[0]
            native_mode = machine.uc.mem_read(PHOTO_CONTEXT + 0x56, 1)[0]
            machine.phase = "direct_getter"
            direct = machine.call(0x01734E7C, 0x204)
            getter_setters = [c for c in machine.setter_calls if c["item"] == 0x204]
            machine.phase = "native_fn_refresh_actor"
            # The actor looks up the real Fn WB descriptor, evaluates all native
            # availability rows, calls the native UI getter and resolves the
            # selected row. No getter, actor or conversion routine is mocked.
            machine.call(0x0157FA30, 1, 0x0F, 0, 0, stop=0x01580360)
            actor_setters = [c for c in machine.setter_calls if c["item"] == 0x204]
            selected_row = struct.unpack("<I", machine.uc.mem_read(CURRENT_MENU + 8, 4))[0]
            descriptor = struct.unpack("<I", machine.uc.mem_read(CURRENT_MENU, 4))[0]
            values = struct.unpack("<I", machine.uc.mem_read(descriptor + 0x14, 4))[0]
            actor_key = struct.unpack("<I", machine.uc.mem_read(values + selected_row * 8, 4))[0]
            stored_after = machine.uc.mem_read(MAIN + WB_OFFSET, 1)[0]
            expected_row = 0 if ui == 0 else (ui - 11 if ui in (12, 13) else ui + 2)
            valid = (
                stored_before == stored_after == machine.journal[WB_OFFSET] == BKUP[ui]
                and native_mode == MODE[ui]
                and direct == machine.actor_value == actor_key == ui
                and selected_row == expected_row
                and descriptor == 0x00F31DC0
                and not getter_setters and not actor_setters
                and not any(w["phase"] != "native_commit" for w in machine.wb_writes)
            )
            if not valid:
                failures.append(f"scene {scene:#x}, UI {ui}: getter {direct}, actor row/key {selected_row}/{actor_key}, BKUP {stored_before}->{stored_after}")
            cases.append({
                "scene": hex(scene), "selected_ui": ui, "expected_bkup": BKUP[ui],
                "native_mode": native_mode, "stored_before_refresh": stored_before,
                "direct_getter_ui": direct, "actor_getter_ui": machine.actor_value,
                "actor_selected_row": selected_row, "expected_row": expected_row,
                "actor_selected_key": actor_key, "stored_after_refresh": stored_after,
                "journal_bkup": machine.journal[WB_OFFSET],
                "commit_wb_setters": commit_setters,
                "direct_getter_wb_setters": getter_setters,
                "actor_wb_setters": actor_setters,
                "native_wb_field_writes": machine.wb_writes,
                "getter_entries": machine.getter_entries,
                "commit_boundary_models": commit_mocks,
                "valid": valid,
            })
            # Unicorn callbacks retain the machine through a reference cycle.
            # Release each full image mapping before starting the next case.
            del machine
            gc.collect()
    return {
        "firmware": filename, "sha256": hashlib.sha256(image).hexdigest(),
        "scope": __doc__,
        "initialisation": {
            "photo_context": hex(PHOTO_CONTEXT), "scene_values": ["0x21", "0x22", "0x23", "0x24"],
            "native_commit": "0x0172C4DC(item=0x204, selected UI)",
            "commit_stop": "0x0172E454 before ISP notifications",
            "actor": "0x0157FA30(op=1, menu=0x0F, r2=0, r3=0)",
            "refresh_stop": "0x01580360 after native selected-row write",
            "modelled_boundaries": ["memset", "memcpy", "journal read/write"],
            "unmodelled_hardware_or_events": ["physical key exit", "display/ISP notification", "C-slot switch", "reboot"],
        },
        "case_count": len(cases), "cases": cases, "failures": failures,
        "checks_passed": not failures,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = verify(args.image.read_bytes(), args.image.name)
    encoded = json.dumps(result, ensure_ascii=False, indent=2)
    if args.output:
        args.output.write_text(encoded + "\n", encoding="utf-8")
    print(encoded)
    if not result["checks_passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
