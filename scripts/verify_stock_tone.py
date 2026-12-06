"""执行整数档高光、阴影构建的 ARM 设置读写。需要 Python unicorn。"""

import argparse
import struct
from pathlib import Path

from unicorn import UC_ARCH_ARM, UC_MODE_ARM, Uc
from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3

from verify_extra_films import RAM, run


READ_SETTING = 0x00C06810
WRITE_SETTING = 0x00BCB2E8
MAIN = 0x012F3050
PRESET_DEFAULTS = 0x010A2AEC
PRESET_COUNT = 7

# 半档 (11..16) 与相邻的整数档等距，兼容读取时取靠近 0 档的一侧；7..10 保留字统一回退 0 档 (4)。
LEGACY_VALUES = {7: 4, 8: 4, 9: 4, 10: 4, 11: 1, 12: 2, 13: 3, 14: 4, 15: 4, 16: 5, 255: 4}
TONE_ITEMS = (
    (0x284, 0x2A7, 0xF5C, 0x38, (0xF8FF20, 0xF462E0, 0xF8A010, 0xF468A8)),
    (0x286, 0x2A9, 0xF5D, 0x39, (0xF55740, 0xF634C8, 0xF72020, 0xF534C8)),
)


def read_setting(cpu, item, bank, slot):
    return run(cpu, READ_SETTING, regs={
        UC_ARM_REG_R0: item, UC_ARM_REG_R1: bank, UC_ARM_REG_R3: slot,
    })


def write_setting(cpu, item, value, bank, slot):
    return run(cpu, WRITE_SETTING, regs={
        UC_ARM_REG_R0: item, UC_ARM_REG_R1: value,
        UC_ARM_REG_R2: bank, UC_ARM_REG_R3: slot,
    })


def verify(stock, image):
    cpu = Uc(UC_ARCH_ARM, UC_MODE_ARM)
    cpu.mem_map(0x1000, ((len(image) + 0xFFF) & ~0xFFF) - 0x1000)
    cpu.mem_write(0x1000, image[0x1000:])
    cpu.mem_map(RAM, 0x10000)

    values = {**{i: i for i in range(7)}, **LEGACY_VALUES}
    for item, main_offset, preset_offset, default_offset, nodes in TONE_ITEMS:
        for bank in range(2):
            bank_base = MAIN + bank * 0x1704
            for slot in range(PRESET_COUNT + 1):
                address = bank_base + (preset_offset + slot * 0x100 if slot < PRESET_COUNT else main_offset)
                for value, expected in values.items():
                    cpu.mem_write(address, bytes([value]))
                    assert read_setting(cpu, item, bank, slot) == expected, (
                        f"读取 {item:#x} bank={bank} slot={slot} value={value} 应为 {expected}"
                    )
                    assert cpu.mem_read(address, 1)[0] == value
                    assert write_setting(cpu, item, value, bank, slot) == 1
                    assert cpu.mem_read(address, 1)[0] == expected

        # C1–C7 恢复默认时，原厂 setter 直接从预设默认表装入字节。
        for slot in range(PRESET_COUNT):
            cpu.mem_write(PRESET_DEFAULTS + slot * 0x100 + default_offset, b"\x04")
            assert write_setting(cpu, item, 0x1AFFFFFF, 0, slot) == 1
            assert read_setting(cpu, item, 0, slot) == 4

        for node in nodes:
            start = node + 0x14
            assert image[start:start + 8] == stock[start:start + 8], f"菜单 {node:#x} 应使用原厂表"
            pointer = struct.unpack_from("<I", image, start)[0]
            assert [struct.unpack_from("<I", image, pointer + i * 8)[0] for i in range(8)] == [
                *range(7), 0x7FFFFFFE,
            ]
    print("原厂高光、阴影菜单及 C1–C7 和当前设置的整数档读写通过")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--orig", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    verify(args.orig.read_bytes(), args.out.read_bytes())


if __name__ == "__main__":
    main()
