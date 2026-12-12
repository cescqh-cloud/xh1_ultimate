"""用同一基底的两个完整 SD 镜像，检查 HN 的独立槽位、原有数据和中文菜单。"""
from pathlib import Path
import argparse
import hashlib
import struct

from verify_effect_help import Machine, DISPLAY_PROPERTY, native_text
from verify_extra_films import STILL_MENU_NODES, MOVIE_MENU_NODES
import patch_xh1_ultimate as ult
import patch_xh1_film_suite as suite
from tools import classic_lcd_assets as lcd

ROOT = Path(__file__).resolve().parents[1]


def rows(image, node):
    values, display = struct.unpack_from("<II", image, node+0x14)
    result = {}
    for i in range(64):
        key, child = struct.unpack_from("<II", image, values+8*i)
        if key == 0x7ffffffe:
            return result
        assert key not in result
        result[key] = (child, image[display+i*48:display+(i+1)*48])
    raise AssertionError(hex(node))


def convert_table(image, item):
    start = struct.unpack_from("<I", image, suite.SEG0_CONV_INDEX_VA + 4*item)[0]
    result = []
    for i in range(64):
        row = struct.unpack_from("<4I", image, start+16*i)
        if row == (65535,)*4:
            return result
        result.append(row)
    raise AssertionError(hex(item))


def verify_winged_h(image):
    # 固定草稿 C 五个原生尺寸的基准，避免只校验 GVFF 尺寸而放过旧 HN 或错图。
    digest = hashlib.sha256()
    ids = {}
    for index, (kind, _, width, height) in enumerate(suite.GFX50S_NC_ICONS, start=56):
        ids[kind] = 0xFF000BBB + index
        w, h, _, addr = struct.unpack_from("<HHII", image, ult.NEW_ICO_EXT_VA + 12*index)
        assert (w, h) == (width, height), kind
        icon = ult._parse_gvff_at(image, addr)
        assert len(icon["paths"]) == 2
        assert len(icon["paths"][1]["cmds"]) == 19, kind
        digest.update(suite.encode_gvff(icon))
    assert digest.hexdigest() == "a4b514189f0986263943d34a28f39b007cf365d1d8fc9027575b5371a848b46e"
    for node in (*STILL_MENU_NODES, *MOVIE_MENU_NODES):
        fields = struct.unpack("<12I", rows(image, node)[33][1])
        if node in (0xF87798, 0xF55AC0):
            assert fields[4] == ids["QMENU"]
        elif node in (0xF86C00, 0xF2AE80, 0xF67D18):
            assert fields[1] == ids["VALS"]
        else:
            assert fields[4] == ids["MAIN"]
        if node in (0xF69B28, 0xF887C8, 0xF97638, 0xF58E88, 0xF867E8):
            assert fields[1] == ids["VALS"]
        if node == 0xF97638:
            assert fields[6] == ids["OL"]
    print("翼形 H 的 5 个矢量资源与 13 个菜单节点通过")


def verify(old, new):
    verify_winged_h(new)
    previous = ult.load_ultimate_config(ROOT/"xh1_ultimate_27_ricoh.json")
    overlay = ult.load_ultimate_config(ROOT/"xh1_natural_color_experimental.json")
    hn = overlay["extra_films"].pop("HN")
    assert previous == overlay
    assert lcd.active_vintage_specs(28)[:-1] == lcd.active_vintage_specs(27)
    for node in (*STILL_MENU_NODES, *MOVIE_MENU_NODES):
        a, b = rows(old, node), rows(new, node)
        assert list(b).index(33) == list(b).index(32)+1
        assert 27 in a and 27 in b
        assert b.pop(33)[0] == 0
        assert list(a.items()) == list(b.items()), f"{node:#x} 原胶片菜单有变化"
    for item in (*suite.FILM_MAIN_CONV_ITEMS, *suite.FILM_BKT_CONV_ITEMS):
        a, b = convert_table(old, item), convert_table(new, item)
        assert b[:len(a)] == a and len(b) == len(a)+1
        assert b[-1][0] == b[-1][2] == 30
        assert all(row[0] != 30 and row[2] != 30 for row in a)
    # The 11 existing custom films have 5 vector icons and 4 messages each.
    for start, length in ((ult.NEW_ICO_EXT_VA, 12*(1+11*5)), (ult.NEW_MSG_EXT_VA, 66*(6+11*4))):
        assert old[start:start+length] == new[start:start+length]
    # Compare the byte payloads for the existing custom icon streams as well.
    for index in range(1, 56):
        ptr = struct.unpack_from("<I", old, ult.NEW_ICO_EXT_VA+12*index+8)[0]
        size, paths, paints = struct.unpack_from("<3I", old, ptr+16)
        end = ptr + size + 36*paints
        for _ in range(paths):
            commands, coords = struct.unpack_from("<2I", old, end+44)
            end += 52 + ((commands+4) & ~3) + coords
        assert old[ptr:end] == new[ptr:end]
    # Stage C parameters, WB priority, and all 11 current custom profiles.
    start = ult.SEG1_RO_CAVE_START
    curves = start + 40*2 + 112*2 + 24
    m27, m28 = curves + 11*168, curves + 12*168
    assert old[start:m27] == new[start:m27]
    assert old[m27:m27+11*20] == new[m28:m28+11*20]
    assert new[m27:m28] == struct.pack("<84H", *(v for ch in hn["curves_rgb"] for v in ch))
    assert new[m28+11*20:m28+12*20] == struct.pack("<9hH", *hn["matrix_q10"], 0)
    # Resolve strings through the native language and property getters.
    machine = Machine(new)
    for page in (0x42, 0x7a):
        def text(ui, field):
            return native_text(machine, machine.call(DISPLAY_PROPERTY, page, 0x264, ui, field))
        assert text(27, 2) == "REALA ACE"
        assert text(33, 2) == "HASSELBLAD"
        comment = text(33, 3)
        assert comment == "哈苏自然色实验版，日光下肤色柔和"
        print(f"page {page:#x}: {text(27, 2)} / {text(33, 2)} / {comment}")
    # Read through the firmware lookup for every named menu, including brackets.
    for node in (*STILL_MENU_NODES, *MOVIE_MENU_NODES):
        if node in (0xF87798, 0xF55AC0):  # Q grid cells contain only icons
            continue
        _, display = rows(new, node)[33]
        title_id, = struct.unpack_from("<I", display, 8)
        assert native_text(machine, title_id) == "HASSELBLAD", hex(node)
        if node not in (0xF86C00, 0xF2AE80, 0xF67D18):  # bracket rows have no help
            help_id, = struct.unpack_from("<I", display, 12)
            assert native_text(machine, help_id) == "哈苏自然色实验版，日光下肤色柔和", hex(node)
    assert lcd.active_vintage_specs(28)[-1][1:5] == (30, "HN", "HN", "HASSELBLAD")
    icons = [machine.call(DISPLAY_PROPERTY, 3, 0x264, key, 4) for key in rows(new, 0xf87798)]
    assert len(icons) == 28 and 0 not in icons
    assert icons.count(machine.call(DISPLAY_PROPERTY, 3, 0x264, 33, 4)) == 1
    print("28 款菜单、12 组转换表、既有胶片数据、HN 读回、主菜单和 C1–C7 中文说明通过")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("baseline", type=Path)
    p.add_argument("image", type=Path)
    args = p.parse_args()
    verify(args.baseline.read_bytes(), args.image.read_bytes())
