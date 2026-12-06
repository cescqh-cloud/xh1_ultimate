"""执行主菜单半档曲线和 Q 菜单整数档的 ARM 回归。需要 Python unicorn。"""

import argparse
import struct
from pathlib import Path

from unicorn import UC_ARCH_ARM, UC_MODE_ARM, Uc
from unicorn.arm_const import (
    UC_ARM_REG_C1_C0_2, UC_ARM_REG_FPEXC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3,
)

from verify_extra_films import CONTEXT, CURVES, RAM, run
from verify_stock_tone import LEGACY_VALUES, TONE_ITEMS, read_setting, write_setting


Q_PAGE = 3
Q_DISPLAY_PROPERTY = 4
Q_DISPLAY = 0x0157AA80
MENU_ROW_INDEX = 0x0157EDFC
MENU_STEP = 0x0157F040
ACTIVE_MENU = 0x012D2EC4
Q_ROW_COUNT = 0x0157ED14
LV_TONE_CURVE = 0x0175472C
STILL_TONE_CURVE = 0x0175191C
EEPROM_CACHE_PTR = 0x0116B728
EEPROM_DATA = RAM + 0x10000


def call(cpu, address, r0, r1=0, r2=0, r3=0):
    return run(cpu, address, regs={
        UC_ARM_REG_R0: r0, UC_ARM_REG_R1: r1, UC_ARM_REG_R2: r2, UC_ARM_REG_R3: r3,
    })


def make_cpu(image):
    cpu = Uc(UC_ARCH_ARM, UC_MODE_ARM)
    cpu.mem_map(0x1000, ((len(image) + 0xFFF) & ~0xFFF) - 0x1000)
    cpu.mem_write(0x1000, image[0x1000:])
    cpu.mem_map(RAM, 0x20000)
    cpu.reg_write(UC_ARM_REG_C1_C0_2, 0xF00000)
    cpu.reg_write(UC_ARM_REG_FPEXC, 0x40000000)
    cpu.mem_write(EEPROM_CACHE_PTR, struct.pack("<I", EEPROM_DATA))

    # 模拟一套校准缓存。每一整数档指向不同的原厂曲线，低层读取与运算执行实际 ARM。
    for index, key in enumerate(struct.unpack_from("<9H", image, 0x01BA3170), 1):
        cpu.mem_write(EEPROM_DATA + key, bytes([index]))
    for index in range(9):
        for key in struct.unpack_from("<6H", image, 0x01BA3280 + 12 * index):
            cpu.mem_write(EEPROM_DATA + key, bytes([index + 1]))
    for key in struct.unpack_from("<56H", image, 0x01BA30E4):
        cpu.mem_write(EEPROM_DATA + key, b"\x01")
    for key in struct.unpack_from("<48H", image, 0x01BA3030):
        cpu.mem_write(EEPROM_DATA + key, b"\x0b")
    still_curve_key = struct.unpack_from("<H", image, 0x01BA3D94)[0]
    cpu.mem_write(EEPROM_DATA + still_curve_key, b"\x01")
    cpu.mem_write(CONTEXT + 0x46, b"\x01")
    cpu.mem_write(CONTEXT + 0x51, b"\x01")
    cpu.mem_write(CONTEXT + 0x4F, b"\x04\x04")
    cpu.mem_write(ACTIVE_MENU, bytes(32))
    return cpu


def verify(stock, image):
    cpu = make_cpu(image)
    for channel, (item, _, _, _, nodes) in enumerate(TONE_ITEMS):
        q_node = nodes[-1]
        assert call(cpu, Q_ROW_COUNT, 0x43, q_node) == 7, f"Q 菜单 {item:#x} 应使用 7 个原厂档位"
        assert image[q_node:q_node + 32] == stock[q_node:q_node + 32]

        q_icons = [call(cpu, Q_DISPLAY, Q_PAGE, item, i, Q_DISPLAY_PROPERTY) for i in range(7)]
        assert q_icons == list(range(0xFF0006D2, 0xFF0006D9))

        setter = (0x01760F94, 0x017611F0)[channel]
        exif = (0x018B7D68, 0x018B7E30)[channel]
        parameter = CONTEXT + 0x4F + channel
        exif_input = CONTEXT + 0x3B7 - channel
        cpu.mem_write(ACTIVE_MENU, bytes(64))
        for node in nodes[:-1]:
            assert call(cpu, Q_ROW_COUNT, 0x43, node) == 13
            assert call(cpu, MENU_ROW_INDEX, 14, node, 0, 1) == 7

        def curve(value):
            assert write_setting(cpu, item, value, 0, 7) == 1
            stored = read_setting(cpu, item, 0, 7)
            assert stored == value, f"照片设置 {item:#x} 应保存 {value} 档的编号"
            call(cpu, setter, parameter, stored, 1, 0)
            assert cpu.mem_read(parameter, 1)[0] == value
            call(cpu, LV_TONE_CURVE, CONTEXT, CURVES)
            live_view = struct.unpack("<22H", cpu.mem_read(CURVES, 44))
            cpu.mem_write(CURVES, b"\x01" + bytes(0xFF))
            call(cpu, STILL_TONE_CURVE, CONTEXT, CURVES)
            assert struct.unpack("<22H", cpu.mem_read(CURVES + 4, 44)) == live_view
            return live_view

        native = [curve(value) for value in range(7)]
        for index in range(6):
            value = 11 + index
            got = curve(value)
            assert got == tuple((a + b + 1) // 2 for a, b in zip(native[index], native[index + 1]))
            assert got != native[index] and got != native[index + 1]
            cpu.mem_write(exif_input, bytes([value]))
            call(cpu, exif, CONTEXT, CURVES)
            assert struct.unpack("<i", cpu.mem_read(CURVES + 0xD8 + channel * 4, 4))[0] == 16 * index - 56

            for slot in range(7):
                assert write_setting(cpu, item, value, 0, slot) == 1
                assert read_setting(cpu, item, 0, slot) == value

            q_value = LEGACY_VALUES[value]
            assert call(cpu, Q_DISPLAY, Q_PAGE, item, value, Q_DISPLAY_PROPERTY) == q_icons[q_value]
            cpu.mem_write(ACTIVE_MENU + 8, bytes(4))
            assert call(cpu, MENU_ROW_INDEX, value, q_node, 0, 1) == q_value
            for key, delta in ((0x1E, -1), (0x1F, 1)):
                cpu.mem_write(ACTIVE_MENU, struct.pack("<7I", q_node, 0, q_value, 0, 0, 0, 7) + bytes(32))
                assert call(cpu, MENU_STEP, key) == 1
                assert struct.unpack("<I", cpu.mem_read(ACTIVE_MENU + 8, 4))[0] == (q_value + delta) % 7
            assert read_setting(cpu, item, 0, 7) == value, "Q 菜单读取应保留实际半档"
        call(cpu, setter, parameter, 4, 1, 0)

    print("高光、阴影各六个半档的取景、静态冲图、EXIF 与 C1–C7 通过，Q 拨轮沿用原厂整数档")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--orig", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    verify(args.orig.read_bytes(), args.out.read_bytes())


if __name__ == "__main__":
    main()
