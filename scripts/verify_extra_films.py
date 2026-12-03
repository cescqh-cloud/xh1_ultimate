"""离线执行 22 胶片实验构建的 ARM 分支。需要 Python unicorn。"""

import argparse
import json
import struct
import sys
from pathlib import Path

from unicorn import UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_ARM, Uc
from unicorn.arm_const import (
    UC_ARM_REG_FP, UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1,
    UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_R4, UC_ARM_REG_R5, UC_ARM_REG_SP,
)

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import patch_xh1_film_suite as base  # noqa: E402
import patch_xh1_ultimate as ultimate  # noqa: E402


RAM = 0x04000000
STACK = RAM + 0x8000
RETURN = RAM + 0x100
CONTEXT = RAM + 0x200
PARAMS = RAM + 0x400
CURVES = RAM + 0x800
FRAME = RAM + 0x1200
CONVERT = 0x00C13838

# 包括静态主菜单、Fn、Q 列表、Q 图标和三个胶片包围子菜单。
STILL_MENU_NODES = (0xF69B28, 0xF887C8, 0xF97638, 0xF9D7F0, 0xF87798, 0xF86C00, 0xF2AE80, 0xF67D18)
MOVIE_MENU_NODES = (0xF58E88, 0xF867E8, 0xF43430, 0xF67AE0, 0xF55AC0)


def run(cpu, address, stop=RETURN, regs=None):
    for reg in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_R4, UC_ARM_REG_R5):
        cpu.reg_write(reg, 0)
    cpu.reg_write(UC_ARM_REG_FP, FRAME)
    cpu.reg_write(UC_ARM_REG_SP, STACK)
    cpu.reg_write(UC_ARM_REG_LR, RETURN)
    for reg, value in (regs or {}).items():
        cpu.reg_write(reg, value)
    cpu.emu_start(address, stop, count=10000)
    assert cpu.reg_read(UC_ARM_REG_PC) == stop, f"ARM 分支 {address:#x} 未抵达预期返回点"
    return cpu.reg_read(UC_ARM_REG_R0)


def convert(cpu, item, value, field_in, field_out):
    return run(cpu, CONVERT, regs={
        UC_ARM_REG_R0: item, UC_ARM_REG_R1: value,
        UC_ARM_REG_R2: field_in, UC_ARM_REG_R3: field_out,
    })


def test_menu_values(image, films):
    extra_ids = {film["ui_id"] for film in films}
    for node in (*STILL_MENU_NODES, *MOVIE_MENU_NODES):
        values, display = struct.unpack_from("<II", image, node + 0x14)
        rows = []
        for index in range(64):
            value, child = struct.unpack_from("<II", image, values + index * 8)
            if value == 0x7FFFFFFE:
                assert struct.unpack_from("<I", image, display + index * 48)[0] == 0xFFFFFFFF
                break
            rows.append((value, child))
        else:
            raise AssertionError(f"胶片菜单 {node:#x} 缺少结束行")
        for film in films:
            matches = rows.count((film["ui_id"], 0))
            assert matches == int(node in STILL_MENU_NODES), (hex(node), film["key"], matches)
        if node in (0xF87798, 0xF86C00, 0xF2AE80, 0xF67D18):
            assert len(rows) == len(set(value for value, _ in rows)) == 22
        elif node in MOVIE_MENU_NODES:
            assert all(value not in extra_ids for value, _ in rows)


def verify(image, films):
    test_menu_values(image, films)
    cpu = Uc(UC_ARCH_ARM, UC_MODE_ARM)
    cpu.mem_map(0x1000, ((len(image) + 0xFFF) & ~0xFFF) - 0x1000)
    cpu.mem_write(0x1000, image[0x1000:])
    cpu.mem_map(RAM, 0x10000)
    cpu.mem_write(ultimate.NVRAM_MAIN_BASE + ultimate.CCE_MAIN_OFF, b"\0\0")

    # 模拟原厂单通道曲线调用的输入输出。扩展分支须覆盖三个完整通道。
    base_curve = struct.pack("<28H", *([17] * 28))

    def original_curve(arm, address, size, _):
        arm.mem_write(arm.reg_read(UC_ARM_REG_R1), base_curve)
        arm.mem_write(arm.reg_read(UC_ARM_REG_R2), struct.pack("<H", 0x123))
        arm.mem_write(arm.reg_read(UC_ARM_REG_R3), struct.pack("<H", 0x3FFF))
        arm.reg_write(UC_ARM_REG_PC, arm.reg_read(UC_ARM_REG_LR))

    cpu.hook_add(UC_HOOK_CODE, original_curve, begin=base.XH1_BUILD_CURVE_1CH_VA, end=base.XH1_BUILD_CURVE_1CH_VA)

    for index, film in enumerate(films, 1):
        ui = film["ui_id"]
        mode = film["mode_id"]
        for item in (*ultimate.FILM_MAIN_CONV_ITEMS, *ultimate.FILM_BKT_CONV_ITEMS):
            assert convert(cpu, item, ui, 0, 3) == mode
            assert convert(cpu, item, mode, 3, 0) == ui
            assert convert(cpu, item, ui, 0, 1) == film["bkup_id"]
            assert convert(cpu, item, film["bkup_id"], 1, 0) == ui
        for field, value in ((2, film["ptp_id"]), (4, film["dev_id"])):
            assert convert(cpu, 0x264, ui, 0, field) == value
            assert convert(cpu, 0x264, value, field, 0) == ui

        cpu.mem_write(CONTEXT, bytes(0x200))
        cpu.mem_write(CONTEXT + 0x51, b"\x01")
        run(cpu, base.XH1_MODE_JUMP_VA, regs={
            UC_ARM_REG_R0: CONTEXT + base.CTX_PRESET_OFF, UC_ARM_REG_R1: mode,
        })
        assert cpu.mem_read(CONTEXT + base.CTX_PRESET_OFF, 1)[0] == base.PRESET_MODE_SAFE
        assert cpu.mem_read(CONTEXT + base.CTX_CUSTOM_SLOT_OFF, 1)[0] == film["slot"]

        expected = tuple(value for channel in film["curves_rgb"] for value in channel)
        run(cpu, 0x01754C24, stop=0x01754C28, regs={
            UC_ARM_REG_R0: CONTEXT, UC_ARM_REG_R1: CURVES,
            UC_ARM_REG_R2: CURVES + 168, UC_ARM_REG_R3: CURVES + 170,
        })
        rgb = tuple(struct.unpack("<84H", cpu.mem_read(CURVES, 168)))
        assert rgb == expected
        run(cpu, base.XH1_STILL_CURVE_COPY_VA, regs={UC_ARM_REG_R0: CONTEXT, UC_ARM_REG_R1: PARAMS})
        still = tuple(value for start in (0x4A, 0x86, 0xC2)
                      for value in struct.unpack("<28H", cpu.mem_read(PARAMS + start, 56)))
        assert still == expected
        run(cpu, base.XH1_MATRIX_HOOK_VA, stop=base.XH1_MATRIX_HOOK_VA + 4, regs={UC_ARM_REG_R5: CONTEXT})
        got_matrix = list(struct.unpack("<9q", cpu.mem_read(FRAME - 0x6C, 72)))
        assert got_matrix == film["matrix_q10"]

        run(cpu, 0x018D30CC, stop=0x018D31FC, regs={UC_ARM_REG_R3: mode, UC_ARM_REG_R4: PARAMS})
        dev = struct.unpack("<I", cpu.mem_read(PARAMS + 0x21D, 4))[0]
        assert dev == film["dev_id"]
        run(cpu, 0x018D39F4, stop=0x018D3B18, regs={UC_ARM_REG_R3: dev - 1, UC_ARM_REG_R4: PARAMS})
        assert cpu.mem_read(PARAMS + 5, 1)[0] == mode
        code = run(cpu, 0x018B9894, stop=0x018B9934, regs={UC_ARM_REG_R3: mode - 1})
        assert code == 0xF000 + 0x100 * index
        print(f"{film['title']} | UI {ui} ⇄ MODE {mode} ⇄ RAW {dev} | RGB×28 / Q10 / EXIF {code:#06x} 通过")

    for reserved in range(21, 25):
        assert convert(cpu, 0x264, reserved, 0, 3) == 0
    run(cpu, base.XH1_MODE_JUMP_VA, regs={
        UC_ARM_REG_R0: CONTEXT + base.CTX_PRESET_OFF, UC_ARM_REG_R1: 18,
    })
    assert cpu.mem_read(CONTEXT + base.CTX_CUSTOM_SLOT_OFF, 1)[0] == 0
    assert cpu.mem_read(CONTEXT + base.CTX_PRESET_OFF, 1)[0] == 9  # ETERNA
    print("Q 菜单及三组胶片包围列表各有 22 个选项，原厂 ETERNA 回退检查通过")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--config", type=Path, required=True)
    args = parser.parse_args()
    config = json.loads(args.config.read_text(encoding="utf-8"))
    films = ultimate.experimental_film_specs(config, use_chinese=True)
    if not films:
        parser.error("请提供带 extra_films 的实验配置")
    verify(args.out.read_bytes(), films)


if __name__ == "__main__":
    main()
