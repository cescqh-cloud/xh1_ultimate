"""离线执行扩展胶片构建的 ARM 分支。需要 Python unicorn。"""

import argparse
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


def test_menu_values(image, films, reala_ui):
    extra_ids = {film["ui_id"] for film in films}
    custom_ids = extra_ids | {2, 4, 6, reala_ui}
    tested_icons = {
        0xF97638: ((1, 150, 42), (4, 36, 36), (6, 36, 36)),  # 档位栏、菜单、拍摄叠层
        0xF87798: ((4, 80, 48),),  # 照片 Q 格
        0xF55AC0: ((4, 80, 48),),  # 视频 Q 格
    }
    for node in (*STILL_MENU_NODES, *MOVIE_MENU_NODES):
        values, display = struct.unpack_from("<II", image, node + 0x14)
        rows = []
        for index in range(64):
            value, child = struct.unpack_from("<II", image, values + index * 8)
            if value == 0x7FFFFFFE:
                assert struct.unpack_from("<I", image, display + index * 48)[0] == 0xFFFFFFFF
                break
            rows.append((value, child))
            if value in custom_ids and not child:
                for field, width, height in tested_icons.get(node, ()):
                    icon = struct.unpack_from("<I", image, display + index * 48 + field * 4)[0]
                    entry = ultimate.NEW_ICO_EXT_VA + (icon - 0xFF000BBB) * 12
                    assert icon > 0xFF000BBB
                    dimensions, _, address = struct.unpack_from("<III", image, entry)
                    assert dimensions == (height << 16) | width, (hex(node), value, hex(icon), dimensions)
                    assert image[address:address + 4] == b"GVFF"
        else:
            raise AssertionError(f"胶片菜单 {node:#x} 缺少结束行")
        assert len(rows) == len({value for value, _ in rows}), f"胶片菜单 {node:#x} 重复使用同一个界面编号"
        assert rows.count((reala_ui, 0)) == 1, f"胶片菜单 {node:#x} 缺少独立的 RA"
        for film in films:
            matches = rows.count((film["ui_id"], 0))
            assert matches == 1, (hex(node), film["key"], matches)
        if node in (0xF87798, 0xF86C00, 0xF2AE80, 0xF67D18, 0xF55AC0):
            assert len(rows) == 20 + len(films)
        elif node in MOVIE_MENU_NODES:
            assert len(rows) == 14 + len(films) and extra_ids.issubset({value for value, _ in rows})


def test_fx_blue(cpu):
    # 也覆盖 JSON 中自定义蓝曲线的情况，默认蓝曲线为全零。
    blue_curves_va = ultimate.SEG1_RO_CAVE_START + 40 + 40 + 112
    cpu.mem_write(blue_curves_va, struct.pack("<56h", *([0] + [-8] * 26 + [0] + [0] + [-16] * 26 + [0])))
    settings = ultimate.NVRAM_MAIN_BASE + ultimate.CCE_MAIN_OFF
    matrix_va = FRAME - 0x6C
    identity = struct.pack("<9q", 1024, 0, 0, 0, 1024, 0, 0, 0, 1024)

    def parameters(cce, blue):
        cpu.mem_write(settings, bytes((cce, blue)))
        cpu.mem_write(matrix_va, identity)
        run(cpu, base.XH1_MATRIX_HOOK_VA, stop=base.XH1_MATRIX_HOOK_VA + 4, regs={UC_ARM_REG_R5: CONTEXT})
        run(cpu, 0x01754C24, stop=0x01754C28, regs={
            UC_ARM_REG_R0: CONTEXT, UC_ARM_REG_R1: CURVES,
            UC_ARM_REG_R2: CURVES + 168, UC_ARM_REG_R3: CURVES + 170,
        })
        run(cpu, base.XH1_STILL_CURVE_COPY_VA, regs={UC_ARM_REG_R0: CONTEXT, UC_ARM_REG_R1: PARAMS})
        live = bytes(cpu.mem_read(CURVES, 168))
        still = b"".join(cpu.mem_read(PARAMS + offset, 56) for offset in (0x4A, 0x86, 0xC2))
        assert live == still
        return bytes(cpu.mem_read(matrix_va, 72)), live

    for ui, name in ((14, "CLASSIC CHROME"), (13, "PRO Neg. Hi"), (12, "PRO Neg. Std"), (0, "PROVIA")):
        cpu.mem_write(CONTEXT, bytes(0x200))
        cpu.mem_write(CONTEXT + 0x51, b"\x01")
        mode = convert(cpu, 0x264, ui, 0, 3)
        run(cpu, base.XH1_MODE_JUMP_VA, regs={
            UC_ARM_REG_R0: CONTEXT + base.CTX_PRESET_OFF, UC_ARM_REG_R1: mode,
        })
        off = parameters(0, 0)
        weak = parameters(0, 1)
        strong = parameters(0, 2)
        if ui in (14, 13):
            assert off == weak == strong, f"{name} 开启 FX Blue 后改变了色彩参数"
            cce = parameters(2, 0)
            assert cce != off and parameters(2, 2) == cce, f"{name} 应保留色彩效果"
        else:
            assert all(a != b and b != c for a, b, c in zip(off, weak, strong)), f"{name} 应保留 FX Blue 两档"
    print("CC / NH 蓝色增强旁路，普通色彩效果和 PROVIA / PRO Neg. Std 蓝色增强通过")


def test_saved_reala(cpu, reala_ui, *, check_conversion=True, extra_films=()):
    settings = [(0x264, 7, 0x293)]  # 当前胶片
    settings.extend((0x264, slot, 0xF51 + slot * 0x100) for slot in range(7))
    settings.extend((0x26C + index, 7, 0x299 + index) for index in range(6))
    pairs = [(14, 17), (15, 18), (16, 19), (17, 20), (20, 2), (22, reala_ui)]
    pairs.extend((film["bkup_id"], film["ui_id"]) for film in extra_films)
    for bank in (0, 1):
        for item, slot, offset in settings:
            address = ultimate.NVRAM_MAIN_BASE + bank * ultimate.NVRAM_BANK_STRIDE + offset
            for saved, expected_ui in pairs:
                if check_conversion:
                    assert convert(cpu, item, expected_ui, 0, 1) == saved
                value = bytes([saved])
                assert run(cpu, 0x00BCB2E8, regs={
                    UC_ARM_REG_R0: item, UC_ARM_REG_R1: saved,
                    UC_ARM_REG_R2: bank, UC_ARM_REG_R3: slot,
                }) == 1
                assert cpu.mem_read(address, 1) == value
                restored = run(cpu, 0x00C06810, regs={UC_ARM_REG_R0: item, UC_ARM_REG_R1: bank, UC_ARM_REG_R3: slot})
                assert restored == saved, (hex(item), bank, slot, saved, restored)
                assert cpu.mem_read(address, 1) == value, "读取胶片设置时不应改写 NVRAM"
                if check_conversion:
                    assert convert(cpu, item, restored, 1, 0) == expected_ui
    print("含 BKUP 20、RA、ACROS 与扩展胶片的当前设置、C1–C7 和包围读写通过")


def verify(image, films, config_path=None):
    cpu = Uc(UC_ARCH_ARM, UC_MODE_ARM)
    cpu.mem_map(0x1000, ((len(image) + 0xFFF) & ~0xFFF) - 0x1000)
    cpu.mem_write(0x1000, image[0x1000:])
    cpu.mem_map(RAM, 0x10000)
    cpu.mem_write(ultimate.NVRAM_MAIN_BASE + ultimate.CCE_MAIN_OFF, b"\0\0")

    # ACROS 的原厂父菜单仍用 16。旧版 RA 保存的 BKUP 和 MODE 22 应恢复为独立项目。
    reala_ui = convert(cpu, 0x264, 22, 3, 0)
    test_menu_values(image, films, reala_ui)
    for item in (*base.FILM_MAIN_CONV_ITEMS, *base.FILM_BKT_CONV_ITEMS):
        assert convert(cpu, item, 16, 0, 3) == 0
        assert reala_ui not in (0, 16, 17, 18, 19, 20)
        assert convert(cpu, item, 22, 3, 0) == reala_ui
        assert convert(cpu, item, 22, 1, 0) == reala_ui
        assert convert(cpu, item, reala_ui, 0, 3) == 22

    def q_icon(value):
        return run(cpu, 0x0157AA80, regs={
            UC_ARM_REG_R0: 3, UC_ARM_REG_R1: 0x264, UC_ARM_REG_R2: value, UC_ARM_REG_R3: 4,
        })

    assert q_icon(17) == 0xFF0006EF  # 原厂 ACROS 图标
    assert q_icon(reala_ui) > 0xFF000BBB  # 扩展 RA 图标

    # 模拟原厂单通道曲线调用的输入输出。扩展分支须覆盖三个完整通道。
    base_curve = struct.pack("<28H", *([17] * 28))

    def original_curve(arm, address, size, _):
        arm.mem_write(arm.reg_read(UC_ARM_REG_R1), base_curve)
        arm.mem_write(arm.reg_read(UC_ARM_REG_R2), struct.pack("<H", 0x123))
        arm.mem_write(arm.reg_read(UC_ARM_REG_R3), struct.pack("<H", 0x3FFF))
        arm.reg_write(UC_ARM_REG_PC, arm.reg_read(UC_ARM_REG_LR))

    cpu.hook_add(UC_HOOK_CODE, original_curve, begin=base.XH1_BUILD_CURVE_1CH_VA, end=base.XH1_BUILD_CURVE_1CH_VA)

    cases = [(film, 0xF000 + 0x100 * (film["mode_id"] - 22)) for film in films]
    if any(film["key"] == "PF" for film in films) or len(films) == 4:
        # 29 款必须输出原 22 款 EB 的实际参数，包括从旧档位恢复时的转换值。
        # 自订配置（--config）时以同一份配置的 EB 为准，其余组合沿用官方基线。
        if config_path is not None:
            eb = ultimate.load_ultimate_config(Path(config_path))["films"]["EB"]
        else:
            eb = ultimate.load_ultimate_config(Path(__file__).resolve().parents[1] /
                                              ("xh1_ultimate_24.json" if len(films) == 4 else "xh1_ultimate_22_experimental.json"))["films"]["EB"]
        cases.append((dict(eb, ui_id=2, mode_id=20, bkup_id=20, ptp_id=0x11, dev_id=18, slot=2), 0x0900))
    for film, expected_code in cases:
        ui = film["ui_id"]
        mode = film["mode_id"]
        for item in (*base.FILM_MAIN_CONV_ITEMS, *base.FILM_BKT_CONV_ITEMS):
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
        assert code == expected_code
        print(f"{film['title']} | UI {ui} ⇄ MODE {mode} ⇄ RAW {dev} | RGB×28 / Q10 / EXIF {code:#06x} 通过")

    for reserved in range(21, 25):
        assert convert(cpu, 0x264, reserved, 0, 3) == 0
    run(cpu, base.XH1_MODE_JUMP_VA, regs={
        UC_ARM_REG_R0: CONTEXT + base.CTX_PRESET_OFF, UC_ARM_REG_R1: 18,
    })
    assert cpu.mem_read(CONTEXT + base.CTX_CUSTOM_SLOT_OFF, 1)[0] == 0
    assert cpu.mem_read(CONTEXT + base.CTX_PRESET_OFF, 1)[0] == 9  # ETERNA
    print(f"Q 菜单及三组胶片包围列表各有 {20 + len(films)} 个选项，原厂 ETERNA 回退检查通过")
    test_fx_blue(cpu)
    test_saved_reala(cpu, reala_ui, extra_films=films)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--config", type=Path, required=True)
    args = parser.parse_args()
    config = ultimate.load_ultimate_config(args.config)
    films = ultimate.experimental_film_specs(config, use_chinese=True)
    if not films:
        parser.error("请提供带 extra_films 的实验配置")
    verify(args.out.read_bytes(), films, args.config)


if __name__ == "__main__":
    main()
