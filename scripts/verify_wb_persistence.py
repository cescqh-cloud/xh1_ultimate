"""Verify WA/AA UI identity and native C1-C7 copy/model rebuild in ARM.

Place beside verify_wb_menu.py; requires Unicorn. Memory helpers and journal
I/O are controlled boundaries. The native UI commit, C copy, model rebuild and
getter execute. No camera, complete event loop, physical flash or imaging test.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from unicorn import Uc
from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_PC, UC_ARM_REG_LR

from verify_wb_menu import Machine as MenuMachine, MAIN, PHOTO_CONTEXT

WB = MAIN+0x243
PROFILE = MAIN+0xF24
UI_GETTER = 0x1734E7C


class Machine(MenuMachine):
    def on_code(self, uc: Uc, address: int, size: int, data: object) -> None:
        if address == 0xD3B0D8:
            source = uc.reg_read(UC_ARM_REG_R0)
            length = 0
            while length < 1024 and uc.mem_read(source+length, 1)[0]:
                length += 1
            if length == 1024:
                raise RuntimeError("unterminated string in synthetic C profile")
            self.mock_calls.append({"kind": "strlen", "length": length})
            uc.reg_write(UC_ARM_REG_R0, length)
            uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))
        else:
            super().on_code(uc, address, size, data)


def verify(image: bytes, filename: str) -> dict[str, object]:
    machine = Machine(image)
    failures: list[str] = []

    def compare(name: str, actual: object, expected: object) -> None:
        if actual != expected:
            failures.append(f"{name}: got {actual!r}, expected {expected!r}")

    def commit(ui: int, context: int = 0x21) -> None:
        machine.uc.mem_write(PHOTO_CONTEXT, bytes([context]))
        machine.call(0x172C4DC, 0x204, ui, stop=0x172E454)

    aliases = []
    for ui in (12, 13):
        mode = machine.call(0xC13838, 0x204, ui, 0, 3)
        inverse = machine.call(0xC13838, 0x204, mode, 3, 0)
        compare(f"UI{ui} native MODE/inverse", (mode, inverse), (0, 0))
        aliases.append({"ui": ui, "native_mode": mode, "generic_inverse_ui": inverse})

    display = []
    for context in range(0x21, 0x25):
        for ui in (0, 12, 13):
            commit(ui, context)
            raw = machine.uc.mem_read(WB, 1)[0]
            mode = machine.uc.mem_read(PHOTO_CONTEXT+0x56, 1)[0]
            shown = machine.call(UI_GETTER, 0x204)
            compare(f"context{context:#x} UI{ui}", (raw, mode, shown), (ui, 0, ui))
            display.append({"context": context, "selected_ui": ui,
                            "main_bkup": raw, "native_mode": mode, "display_ui": shown})

    controls = []
    commit(13)
    for context in (0, 0x1D, 0x1F, 0x20, 0x2C):
        machine.uc.mem_write(PHOTO_CONTEXT, bytes([context]))
        machine.uc.mem_write(PHOTO_CONTEXT+0x56, bytes([0]))
        shown = machine.call(UI_GETTER, 0x204)
        expected = 13 if context == 0x2C else 0
        compare(f"unmodified context{context:#x}", shown, expected)
        controls.append({"context": context, "item": 0x204, "native_mode": 0,
                         "saved_bkup": 13, "display_ui": shown, "expected": expected})
    for mode in (1, 7, 11):
        machine.uc.mem_write(PHOTO_CONTEXT, bytes([0x21]))
        machine.uc.mem_write(PHOTO_CONTEXT+0x56, bytes([mode]))
        expected = machine.call(0xC13838, 0x204, mode, 3, 0)
        shown = machine.call(UI_GETTER, 0x204)
        compare(f"manual MODE{mode}", shown, expected)
        controls.append({"context": 0x21, "item": 0x204, "native_mode": mode,
                         "saved_bkup": 13, "display_ui": shown, "expected": expected})
    machine.uc.mem_write(PHOTO_CONTEXT, bytes([0x21]))
    machine.uc.mem_write(PHOTO_CONTEXT+0x56, bytes([0]))
    machine.uc.mem_write(MAIN+0x244, bytes([0]))
    shown = machine.call(UI_GETTER, 0x205)
    compare("item205 isolation", shown, 0)
    controls.append({"context": 0x21, "item": 0x205, "native_mode": 0,
                     "saved_item204_bkup": 13, "display_ui": shown, "expected": 0})

    copies = []
    for slot in range(7):
        for ui in (12, 13):
            commit(ui)
            machine.call(0xC12B68, 8, slot, 0)
            saved = machine.uc.mem_read(PROFILE+slot*0x100+0x0C, 1)[0]
            commit(0)
            machine.call(0xC12B68, slot, 8, 0)
            raw = machine.uc.mem_read(WB, 1)[0]
            machine.call(0xC3F97C, 0x21)
            mode = machine.uc.mem_read(PHOTO_CONTEXT+0x56, 1)[0]
            shown = machine.call(UI_GETTER, 0x204)
            compare(f"C{slot+1} UI{ui}", (saved, raw, mode, shown), (ui, ui, 0, ui))
            copies.append({"slot": slot+1, "saved_ui": ui,
                           "profile_bkup": saved, "reloaded_main_bkup": raw,
                           "rebuilt_native_mode": mode, "display_ui": shown})

    return {"image": filename, "sha256": hashlib.sha256(image).hexdigest(),
            "scope": __doc__, "hardware_verified": False, "imaging_effect_verified": False,
            "native_generic_inverse_unchanged": aliases,
            "photo_identity": display, "unchanged_behavior_controls": controls,
            "c1_c7_copy_and_model_rebuild": copies,
            "not_covered": ["complete key-event loop", "physical flash", "reboot", "AWB imaging"],
            "failures": failures, "checks_passed": not failures}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("image", type=Path)
    ap.add_argument("--output", type=Path)
    args = ap.parse_args()
    result = verify(args.image.read_bytes(), args.image.name)
    encoded = json.dumps(result, ensure_ascii=False, indent=2)
    if args.output:
        args.output.write_text(encoded+"\n", encoding="utf-8")
    print(encoded)
    if not result["checks_passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
