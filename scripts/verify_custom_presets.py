"""Run native C1-C7 naming, copy, reset and journal paths in Unicorn."""

from __future__ import annotations

import argparse
import struct
from pathlib import Path

from unicorn import UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_ARM, Uc
from unicorn.arm_const import (
    UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1,
    UC_ARM_REG_R2, UC_ARM_REG_R3,
)

from verify_extra_films import RAM, STACK, convert, run

import patch_xh1_presets as presets_patch


MAIN = 0x012F3050
PROFILE = MAIN + 0xF24
DEFAULTS = 0x010A2AEC
NAME_OFFSET = 0x79
EFFECT_OFFSET = 0x94


class PresetProbe:
    def __init__(self, image: bytes):
        self.cpu = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        self.cpu.mem_map(0x1000, ((len(image) + 0xFFF) & ~0xFFF) - 0x1000)
        self.cpu.mem_write(0x1000, image[0x1000:])
        self.cpu.mem_map(RAM, 0x10000)
        self.journal = bytearray(0x1704)
        self.cpu.hook_add(UC_HOOK_CODE, self.on_code)

    def on_code(self, cpu, address, _size, _data):
        r0, r1, r2 = (cpu.reg_read(reg) for reg in (
            UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2,
        ))
        if address == 0x00D3B5B0:
            cpu.mem_write(r0, bytes([r1 & 0xFF]) * r2)
        elif address == 0x00D3B3CC:
            cpu.mem_write(r0, bytes(cpu.mem_read(r1, r2)))
        elif address == 0x00D3B0D8:
            length = 0
            while cpu.mem_read(r0 + length, 1)[0] != 0:
                length += 1
                assert length <= 1024
            r0 = length
        elif address in (0x00D420FC, 0x00D420D0):
            source, length, offset = struct.unpack("<3I", cpu.mem_read(r0, 12))
            assert offset + length <= len(self.journal)
            if address == 0x00D420FC:
                self.journal[offset:offset + length] = cpu.mem_read(source, length)
            else:
                cpu.mem_write(source, bytes(self.journal[offset:offset + length]))
            r0 = 0
        else:
            return
        cpu.reg_write(UC_ARM_REG_R0, r0)
        cpu.reg_write(UC_ARM_REG_PC, cpu.reg_read(UC_ARM_REG_LR))

    def call(self, address: int, *args: int) -> int:
        return run(self.cpu, address, regs=dict(zip((
            UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3,
        ), args)))

    def read(self, item: int, slot: int, bank: int = 0) -> int:
        return self.call(0x00C06810, item, bank, 0, slot)

    def write(self, item: int, value: int, slot: int, bank: int = 0) -> None:
        assert self.call(0x00BCB2E8, item, value, bank, slot) == 1

    def name(self, text: bytes, slot: int, bank: int = 0) -> None:
        self.cpu.mem_write(RAM, text.ljust(26, b"\0"))
        assert self.call(0x00BC9FB4, 0x2D7, RAM, bank, slot) == 1


def verify_config_validation() -> None:
    invalid = (
        ("name", "A" * 26), ("name", "中文"), ("name", "A\nB"),
        ("film", "UNKNOWN"), ("highlight", 0.25), ("shadow", float("nan")),
        ("noise_reduction", True), ("sharpness", 5),
        ("grain", "invalid"), ("dynamic_range", 150), ("unexpected", 0),
    )
    for field, value in invalid:
        settings = [{"name": f"GOOD {i}", "film": "PROVIA"} for i in range(7)]
        settings[-1][field] = value
        sentinel = bytearray(b"unchanged")
        try:
            presets_patch.patch_defaults(sentinel, settings, {"PROVIA": 0}, half_steps=True)
        except ValueError:
            assert sentinel == b"unchanged"
        else:
            raise AssertionError(f"错误配置未被拒绝: {field}")
    for settings in ([], [{}] * 6, [{}] * 8):
        try:
            presets_patch.patch_defaults(bytearray(), settings, {"PROVIA": 0}, half_steps=True)
        except ValueError:
            pass
        else:
            raise AssertionError("配置数量未被校验")


def verify(image: bytes, *, presets: bool = False) -> None:
    verify_config_validation()
    probe = PresetProbe(image)
    for bank in (0, 1):
        for slot in range(7):
            probe.write(0x33, 1, slot, bank)
            probe.write(0x39, 2, slot, bank)
            probe.name(b"CLASSIC NEG", slot, bank)
            assert (probe.read(0x33, slot, bank), probe.read(0x39, slot, bank)) == (1, 2), "名称覆盖了色彩效果"
            probe.write(0x33, 2, slot, bank)
            address = PROFILE + bank * 0x1704 + slot * 0x100 + NAME_OFFSET
            assert bytes(probe.cpu.mem_read(address, 26)).rstrip(b"\0") == b"CLASSIC NEG", "色彩效果破坏了名称"

    probe.write(0x33, 1, 0)
    probe.write(0x39, 2, 0)
    probe.call(0x00C12B68, 0, 8, 0)
    assert (probe.read(0x33, 7), probe.read(0x39, 7)) == (1, 2), "载入 C1 丢失色彩效果"
    probe.write(0x33, 2, 7)
    probe.write(0x39, 1, 7)
    probe.call(0x00C12B68, 8, 0, 0)
    assert (probe.read(0x33, 0), probe.read(0x39, 0)) == (2, 1), "保存 C1 丢失色彩效果"

    for version, expected in ((2, b"\0\0"), (3, b"\1\2")):
        loaded = PresetProbe(image)
        loaded.journal[0x15E] = version
        for slot in range(7):
            start = 0xF24 + slot * 0x100
            loaded.journal[start:start + 0x100] = image[DEFAULTS + slot * 0x100:DEFAULTS + (slot + 1) * 0x100]
            loaded.journal[start + NAME_OFFSET:start + NAME_OFFSET + 26] = b"USER SAVED".ljust(26, b"\0")
            loaded.journal[start + 0x2D] = 1  # A manually saved Velvia recipe.
            loaded.journal[start + EFFECT_OFFSET:start + EFFECT_OFFSET + 2] = b"\1\2"
        loaded.call(0x00C13330)
        for slot in range(7):
            address = PROFILE + slot * 0x100
            assert bytes(loaded.cpu.mem_read(address + EFFECT_OFFSET, 2)) == expected
            assert bytes(loaded.cpu.mem_read(address + NAME_OFFSET, 26)).rstrip(b"\0") == b"USER SAVED", "开机覆盖了用户配方"
            assert loaded.read(0x264, slot) == 1, "开机替换了用户保存的胶片"

    if presets:
        # Compare tone values in tenths via the image's BKUP -> DevPara table.
        # Earlier builds used different backup IDs for the same half steps.
        expected = (
            (b"DAILY PROVIA", 0, -5, 0, 4, 2),
            (b"SOFT ASTIA", 3, -10, -5, 5, 2),
            (b"STREET NC", 19, -5, 5, 4, 1),
            (b"CAFE NN", 21, -5, -5, 5, 1),
            (b"CITY CC", 13, -5, 0, 4, 1),
            (b"SOFT PORTRA", 24, 0, 5, 5, 1),
            (b"MONO ACROS", 14, 0, 10, 4, 1),
        )
        for slot, (name, film, high_tenths, shadow_tenths, sharpness, grain) in enumerate(expected):
            for length in (0, 5, 25, 40):
                buffer = RAM + 0x100
                probe.cpu.mem_write(buffer, b"\xAA" * 42)
                probe.cpu.mem_write(STACK, struct.pack("<2I", 1, slot))
                probe.call(0x00BCA904, 0x2D7, buffer, length, 0)
                size = min(length, 25)
                assert bytes(probe.cpu.mem_read(buffer, size + 1)) == name[:size].ljust(size + 1, b"\0")
                assert bytes(probe.cpu.mem_read(buffer + size + 1, 41 - size)) == b"\xAA" * (41 - size)
            probe.call(0x00C12B68, slot, slot, 1)
            highlight, shadow = probe.read(0x284, slot), probe.read(0x286, slot)
            for item, saved, tenths in ((0x284, highlight, high_tenths), (0x286, shadow, shadow_tenths)):
                assert convert(probe.cpu, item, saved, 1, 4) == (tenths & 0xFFFFFFFF), (slot, hex(item), saved)
            for item, value in ((0x264, film),
                                (0x282, sharpness), (0x2F, grain), (0x208, 6),
                                (0x204, 0), (0x273, 1), (0x27D, 3), (0x280, 0),
                                (0x33, 0), (0x39, 0)):
                assert probe.read(item, slot) == value, (slot, hex(item), value)
            address = PROFILE + slot * 0x100 + NAME_OFFSET
            assert bytes(probe.cpu.mem_read(address, 26)).rstrip(b"\0") == name
            probe.call(0x00C12B68, slot, 8, 0)
            assert probe.read(0x264, 7) == film
            assert probe.read(0x284, 7) == highlight
            assert probe.read(0x286, 7) == shadow
    print("C1–C7 名称隔离、色彩效果保存/载入、重启恢复与旧版迁移通过")
    if presets:
        print("七组内置配方的机内重置、名称与拍摄设置载入通过")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path)
    parser.add_argument("--presets", action="store_true")
    args = parser.parse_args()
    verify(args.image.read_bytes(), presets=args.presets)


if __name__ == "__main__":
    main()
