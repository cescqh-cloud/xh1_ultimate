"""用完整 SD 镜像验证 29 款的 EB / PF 分离、原档位兼容和哈苏图标。"""
import argparse
import struct
from pathlib import Path

from verify_effect_help import Machine, DISPLAY_PROPERTY, native_text
from verify_extra_films import STILL_MENU_NODES, MOVIE_MENU_NODES
from verify_natural_color import convert_table, rows, verify_winged_h
import patch_xh1_film_suite as suite
import patch_xh1_ultimate as ult
from tools import classic_lcd_assets as lcd

ROOT = Path(__file__).resolve().parents[1]


def verify(image: bytes) -> None:
    original = ult.load_ultimate_config(ROOT / "xh1_ultimate_22_experimental.json")
    previous = ult.load_ultimate_config(ROOT / "xh1_natural_color_experimental.json")
    config = ult.load_ultimate_config(ROOT / "xh1_ultimate_29.json")
    eb = original["films"]["EB"]
    pf = previous["films"]["EB"]
    assert config["films"]["EB"] == eb and config["extra_films"]["PF"] == pf
    assert eb["matrix_q10"] != pf["matrix_q10"] and eb["curves_rgb"] != pf["curves_rgb"]
    # 按实际 MODE 顺序直接解包全 13 组参数，独立于运行时转换脚本。
    expected = [previous["films"]["NC"], eb, previous["films"]["NN"], previous["films"]["RA"]]
    expected.extend(previous["extra_films"][key] for key in ("FC", "P4", "NF", "RV", "RT", "RS", "BW", "HN"))
    expected.append(pf)
    curves = ult.SEG1_RO_CAVE_START + 40 * 2 + 112 * 2 + 24
    matrices = curves + 168 * len(expected)
    for slot, spec in enumerate(expected):
        assert struct.unpack_from("<9h", image, matrices + 20 * slot) == tuple(spec["matrix_q10"]), slot
        assert struct.unpack_from("<84H", image, curves + 168 * slot) == tuple(
            v for channel in spec["curves_rgb"] for v in channel), slot
    for item in (*suite.FILM_MAIN_CONV_ITEMS, *suite.FILM_BKT_CONV_ITEMS):
        table = convert_table(image, item)
        bracket = item in suite.FILM_BKT_CONV_ITEMS
        for ui, mode, ptp, dev in ((2, 20, 0x11, 18), (33, 30, 0x1B, 28), (34, 31, 0x1C, 29)):
            if bracket:
                ptp = dev = 0x7FFFFFFE
            assert table[ui] == (mode, ptp, mode, dev), hex(item)
            assert sum(row[0] == mode for row in table) == 1
    machine = Machine(image)
    for node in (*STILL_MENU_NODES, *MOVIE_MENU_NODES):
        menu = rows(image, node)
        order = list(menu)
        pos = order.index(15)
        assert order[pos:pos+9] == [15, 2, 34, 28, 29, 30, 31, 32, 33], hex(node)
        grid = node in (0xF87798, 0xF55AC0)
        bracket = node in (0xF86C00, 0xF2AE80, 0xF67D18)
        for ui, spec, slot in ((2, eb, 2), (34, pf, 13)):
            fields = struct.unpack("<12I", menu[ui][1])
            icon = fields[1 if bracket else 4]
            assert 0xFF000BBB + (slot - 1)*5 < icon <= 0xFF000BBB + slot*5
            if not grid:
                assert native_text(machine, fields[2]) == spec["title"]
                if not bracket:
                    assert native_text(machine, fields[3]) == spec["comment"]
    for page in (0x42, 0x7A):
        for ui, spec in ((2, eb), (34, pf)):
            label = machine.call(DISPLAY_PROPERTY, page, 0x264, ui, 2)
            assert native_text(machine, label) == spec["title"]
    assert lcd.active_vintage_specs(29)[:22] == lcd.active_vintage_specs(22)
    assert lcd.render_vintage_film_bitmap(20, film_count=29) == lcd.render_vintage_film_bitmap(20, film_count=22)
    assert lcd.render_vintage_film_bitmap(31, film_count=29) == lcd.render_vintage_film_bitmap(20, film_count=28)
    verify_winged_h(image)
    print("29 款检查通过。EB 与 PF 独立，13 组颜色参数、菜单顺序、标题、编号与肩屏映射一致。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path)
    verify(parser.parse_args().image.read_bytes())
