"""Read actual X-H1 menu rows, help resources, conversion and setting writes."""

from __future__ import annotations

import argparse
import struct
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

import patch_xh1_ultimate as ultimate
from verify_wb_menu import CURRENT_MENU, Machine


MENU_NODE = 0x00C13A08
CHILD_ITEM = 0x0157BE54
ROW_VALUE = 0x0157BB78
DISPLAY_PROPERTY = 0x0157AA80
LOOKUP_TEXT = 0x029FFE98
CONVERT = 0x00C13838
UI_COMMIT = 0x0172C4DC
WRITE_SETTING = 0x00BCB2E8
READ_SETTING = 0x00C06810
MAIN = ultimate.NVRAM_MAIN_BASE

PAGES = (("IQ", 0x42), ("C1–C7", 0x7A))
EFFECTS = {
    "CCE": (ultimate.CCE_ITEM_ID, ultimate.CCE_MAIN_OFF, ultimate.CCE_C17_OFF, 0xED, 0xE),
    "FX Blue": (ultimate.CCFXB_ITEM_ID, ultimate.CCFXB_MAIN_OFF, ultimate.CCFXB_C17_OFF, 0xEE, 0xF),
}
MENU_LABELS = (0x5AA, 0x5AB, 0x5AC)
HELP_TEXT = {
    'CCE': (("略微加深高饱和色阶调", "关闭色彩效果"),
            ("Mild color gradation", "Disable Color Chrome")),
    'FX Blue': (("略微加深蓝色阶调", "关闭蓝色增强"),
                ("Mild blue enhancement", "Disable blue enhancement")),
}


def word(image: bytes | bytearray, address: int) -> int:
    return struct.unpack_from("<I", image, address)[0]


def child_for_key(image: bytes | bytearray, parent: int, key: int) -> tuple[int, int]:
    values = word(image, parent + 0x14)
    for index in range(64):
        value, child = struct.unpack_from("<2I", image, values + 8 * index)
        if value == key:
            assert child != 0
            return index, child
        assert value != 0x7FFFFFFE, f"菜单 {parent:#x} 缺少菜单项 {key:#x}"
    raise AssertionError(f"菜单 {parent:#x} 缺少结束行")


def native_text(machine: Machine, message: int) -> str:
    pointer = machine.call(LOOKUP_TEXT, message, 0)
    assert pointer == ultimate.NEW_MSG_EXT_VA + 66 * (message - 0xF75), hex(pointer)
    codes = struct.unpack("<28H", machine.uc.mem_read(pointer, 56))
    return "".join(chr(code - 0xE100 if 0xE100 <= code <= 0xE1FF else code)
                   for code in codes[:codes.index(0)])


def check_stock(image: bytes) -> None:
    machine = Machine(image)
    for name, page in PAGES:
        rows = [(machine.call(DISPLAY_PROPERTY, page, 0x2F, value, 1),
                 machine.call(DISPLAY_PROPERTY, page, 0x2F, value, 2)) for value in range(3)]
        assert rows == list(zip(MENU_LABELS, (0x5A7, 0x5A8, 0x5A9)))
        print(f"原厂 {name} 颗粒效果帮助 {[hex(help_id) for _, help_id in rows]}")


def check_settings(machine: Machine, item: int, main_offset: int, preset_offset: int) -> None:
    journal_coverage = None
    for value in (2, 1, 0):
        assert machine.call(CONVERT, item, value, 0, 1) == value
        assert machine.call(CONVERT, item, value, 1, 0) == value
        machine.call(UI_COMMIT, item, value)
        native_write = [call for call in machine.setter_calls if call["address"] == hex(WRITE_SETTING)]
        assert [(call["item"], call["value"], call["r2"], call["r3"])
                for call in native_write] == [(item, value, 0, 7)]
        assert machine.uc.mem_read(MAIN + main_offset, 1)[0] == value
        journal_coverage = [(call["offset"], call["offset"] + call["length"])
                            for call in machine.mock_calls if call["kind"] == "journal_write"]
        assert machine.call(READ_SETTING, item, 0, 0, 7) == value
        for bank in range(2):
            for slot in range(7):
                address = MAIN + bank * ultimate.NVRAM_BANK_STRIDE + preset_offset + slot * 0x100
                assert machine.call(WRITE_SETTING, item, value, bank, slot) == 1
                assert machine.uc.mem_read(address, 1)[0] == value
                assert machine.call(READ_SETTING, item, bank, 0, slot) == value
    ranges = ", ".join(f"[{start:#x}, {end:#x})" for start, end in journal_coverage or ())
    print(f"  当前设置与两组 C1–C7 读写通过，当前设置写入记录范围 {ranges}，参数偏移 {main_offset:#x}")


def check_image(image: bytes) -> list[str]:
    machine = Machine(image)
    failures = []
    for effect, (item, main_offset, preset_offset, iq_key, preset_key) in EFFECTS.items():
        for (name, page), key in zip(PAGES, (iq_key, preset_key)):
            parent = machine.call(MENU_NODE, page)
            row, child = child_for_key(image, parent, key)
            machine.uc.mem_write(CURRENT_MENU, struct.pack("<3I", parent, 0, row))
            assert machine.call(CHILD_ITEM, 1) == item
            rows = []
            for index, (expected_value, expected_title) in enumerate(zip((2, 1, 0), MENU_LABELS)):
                machine.uc.mem_write(CURRENT_MENU, struct.pack("<3I", child, 0, index))
                value = machine.call(ROW_VALUE, index)
                assert value == expected_value
                title_id = machine.call(DISPLAY_PROPERTY, page, item, value, 1)
                assert title_id == expected_title
                help_id = machine.call(DISPLAY_PROPERTY, page, item, value, 2)
                rows.append((value, hex(title_id), hex(help_id), native_text(machine, help_id)))
            print(f"{name} {effect} {rows}")
            if len({text for _, _, _, text in rows}) != len(rows):
                failures.append(f"{name} {effect} 的三档帮助文字重复")
            if tuple(row[3] for row in rows[1:]) not in HELP_TEXT[effect]:
                failures.append(f"{name} {effect} 的弱/关说明与档位不对应")
        check_settings(machine, item, main_offset, preset_offset)
    return failures


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stock", type=Path, required=True)
    parser.add_argument("--image", type=Path, required=True)
    args = parser.parse_args()
    check_stock(args.stock.read_bytes())
    image = args.image.read_bytes()
    failures = check_image(image)
    for failure in failures:
        print(f"FAIL {failure}")
    return bool(failures)


if __name__ == "__main__":
    raise SystemExit(main())
