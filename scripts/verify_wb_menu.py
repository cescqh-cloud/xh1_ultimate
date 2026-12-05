"""Verify X-H1 WB menu children and execute the native UI WB commit segment.

Requires Unicorn. Hardware notifications, the complete key-event loop, physical
flash, fine-tune exit, half-press, and reboot are outside this controlled test.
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
STACK = 0x0500F000
CURRENT_MENU = 0x012D2EC4
MAIN = 0x012F3050
WB_OFFSET = 0x243
PHOTO_CONTEXT = 0x01300BA8
REGS = (
    UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3,
    UC_ARM_REG_R4, UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R7,
    UC_ARM_REG_R8, UC_ARM_REG_R9, UC_ARM_REG_R10, UC_ARM_REG_R11,
    UC_ARM_REG_R12,
)
MENUS = (
    ("IQ", 0x00F60CD0), ("MyMenu", 0x00F8ED18),
    ("C1-C7", 0x00F54C28), ("Fn", 0x00F31DC0),
    ("Q", 0x00F9CD98),
)


class Machine:
    def __init__(self, image: bytes) -> None:
        self.uc = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        self.uc.mem_map(0, (len(image) + 0xFFF) & ~0xFFF)
        self.uc.mem_write(0, image)
        self.uc.mem_map(0x05000000, 0x10000)
        self.uc.mem_map(RETURN, 0x1000)
        self.journal = bytearray(0x1704)
        self.setter_calls: list[dict[str, int | str]] = []
        self.mock_calls: list[dict[str, int | str]] = []
        self.uc.hook_add(UC_HOOK_CODE, self.on_code)
        # Disable native diagnostic printing, without replacing settings logic.
        self.uc.mem_write(0x01384146, b"\0")
        self.uc.mem_write(0x0138E569, b"\0")

    def on_code(self, uc: Uc, address: int, _size: int, _data: object) -> None:
        a, b, c, d = (uc.reg_read(reg) for reg in REGS[:4])
        if address in (0x00B51098, 0x00BCB2E8):
            self.setter_calls.append({
                "address": hex(address), "item": a, "value": b,
                "r2": c, "r3": d,
            })
            return
        if address in (0x00D420D0, 0x00D420FC):
            source, length, offset = struct.unpack("<3I", uc.mem_read(a, 12))
            if offset + length > len(self.journal):
                raise RuntimeError("native journal request exceeds settings model")
            direction = "journal_read" if address == 0x00D420D0 else "journal_write"
            if direction == "journal_read":
                uc.mem_write(source, bytes(self.journal[offset:offset + length]))
            else:
                self.journal[offset:offset + length] = uc.mem_read(source, length)
            self.mock_calls.append({"kind": direction, "length": length, "offset": offset})
            uc.reg_write(UC_ARM_REG_R0, 0)
        elif address == 0x00D3B5B0:
            uc.mem_write(a, bytes([b & 0xFF]) * c)
            self.mock_calls.append({"kind": "memset", "length": c})
        elif address == 0x00D3B3CC:
            uc.mem_write(a, bytes(uc.mem_read(b, c)))
            self.mock_calls.append({"kind": "memcpy", "length": c})
        else:
            return
        uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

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
        self.uc.emu_start(address, stop, count=100000)
        pc = self.uc.reg_read(UC_ARM_REG_PC)
        if pc != stop:
            raise RuntimeError(f"instruction budget/early termination: {pc:#x}, expected {stop:#x}")
        return self.uc.reg_read(UC_ARM_REG_R0)


def verify(image: bytes, filename: str = "ffboot.bin") -> dict[str, object]:
    machine = Machine(image)
    failures: list[str] = []
    menus: list[dict[str, object]] = []
    for name, node in MENUS:
        values = struct.unpack_from("<I", image, node + 0x14)[0]
        rows: list[dict[str, object]] = []
        raw_rows: list[tuple[int, int]] = []
        for index in range(32):
            key, child = struct.unpack_from("<2I", image, values + index * 8)
            if key == 0x7FFFFFFE:
                break
            raw_rows.append((key, child))
        else:
            raise RuntimeError(f"{name}: missing values-table terminator")
        auto_children = [child for key, child in raw_rows if key == 0]
        if len(auto_children) != 1:
            raise RuntimeError(f"{name}: expected one original AUTO row")
        expected_child = auto_children[0]
        if [key for key, _ in raw_rows[:3]] != [0, 12, 13]:
            failures.append(f"{name}: expected AUTO/WA/AA as first three rows")
        for index, (key, child) in enumerate(raw_rows):
            if key not in (0, 12, 13):
                continue
            # Seed only the current menu descriptor/row. Both readers execute
            # original firmware instructions; no menu-reader hooks are used.
            machine.uc.mem_write(CURRENT_MENU, struct.pack("<3I", node, 0, index))
            kind = machine.call(0x0157BD48, 1)
            item = machine.call(0x0157BE54, 1)
            expected_kind, expected_item = (7, 0x288) if expected_child else (8, 0x59C)
            valid = child == expected_child and (kind, item) == (expected_kind, expected_item)
            if not valid:
                failures.append(f"{name} key {key}: child {child:#x}, kind {kind:#x}, item {item:#x}")
            rows.append({
                "index": index, "key": key, "child": hex(child),
                "expected_auto_child": hex(expected_child),
                "native_child_kind": kind, "native_child_item": item,
                "valid": valid,
            })
        if len(rows) != 3:
            failures.append(f"{name}: missing or duplicated AUTO/WA/AA rows")
        menus.append({"name": name, "node": hex(node), "row_count": len(raw_rows), "rows": rows})

    commits: list[dict[str, object]] = []
    for ui in (0, 12, 13):
        # Execute the real generic UI setting-commit function, including the
        # WB-specific arm and the public setter/journal path. Stop immediately
        # after persistence, before notification of display/ISP hardware.
        machine.call(0x0172C4DC, 0x204, ui, stop=0x0172E454)
        calls = machine.setter_calls.copy()
        mocks = machine.mock_calls.copy()
        main_value = machine.uc.mem_read(MAIN + WB_OFFSET, 1)[0]
        mode = machine.uc.mem_read(PHOTO_CONTEXT + 0x56, 1)[0]
        journal_value = machine.journal[WB_OFFSET]
        public = [call for call in calls if call["address"] == "0xb51098" and call["item"] == 0x204]
        native = [call for call in calls if call["address"] == "0xbcb2e8" and call["item"] == 0x204]
        valid = (
            len(public) == 1 and public[0]["value"] == ui
            and len(native) == 1 and native[0]["value"] == ui
            and main_value == journal_value == ui and mode == 0
            and any(call["kind"] == "journal_write" for call in mocks)
        )
        if not valid:
            failures.append(f"UI {ui}: native WB commit did not preserve BKUP/MODE/journal")
        commits.append({
            "ui": ui, "main_bkup": main_value, "mode": mode,
            "journal_bkup": journal_value, "setter_calls": calls,
            "mock_calls": mocks, "valid": valid,
        })
    refreshes: list[dict[str, object]] = []
    for scene in range(0x21, 0x25):
        machine.uc.mem_write(PHOTO_CONTEXT, bytes([scene]))
        for ui in (0, 12, 13):
            machine.call(0x0172C4DC, 0x204, ui, stop=0x0172E454)
            refreshed = machine.call(0x01734E7C, 0x204)
            saved = machine.uc.mem_read(MAIN + WB_OFFSET, 1)[0]
            valid = refreshed == saved == machine.journal[WB_OFFSET] == ui
            if not valid:
                failures.append(f"scene {scene:#x} UI {ui}: native menu refresh returned {refreshed}, saved {saved}")
            refreshes.append({"scene": scene, "ui": ui, "refreshed_ui": refreshed,
                              "main_bkup": saved, "valid": valid})
    return {
        "firmware": filename, "size": len(image),
        "sha256": hashlib.sha256(image).hexdigest(),
        "scope": "Original ARM child readers and native UI WB commit segment. Current descriptor/row and RAM initialized; memcpy, memset and journal boundary modeled. Not the complete key-event or camera pipeline.",
        "native_functions": {
            "child_kind": "0x0157BD48", "child_item": "0x0157BE54",
            "ui_commit_start": "0x0172C4DC", "ui_commit_stop_before_notifications": "0x0172E454",
        },
        "not_covered": ["fine-tune exit", "menu exit", "half-press", "C-slot switching", "reboot", "physical flash", "display/ISP notifications"],
        "menus": menus, "commits": commits, "refreshes": refreshes,
        "failures": failures, "checks_passed": not failures,
    }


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
    if not results["checks_passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
