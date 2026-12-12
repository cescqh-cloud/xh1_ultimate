"""Check the 24-film build against the 29-film control and the legacy native-style icons."""
import argparse
from pathlib import Path
import struct

import verify_imaging29 as imaging
import verify_extra_films as vf
from verify_natural_color import rows
import patch_xh1_film_suite as base
import patch_xh1_ultimate as ult


def icon(image, index):
    width, height, flags, addr = struct.unpack_from(
        "<HHII", image, ult.NEW_ICO_EXT_VA + 12 * index
    )
    graphic = ult._parse_gvff_at(image, addr)
    encoded = base.encode_gvff(graphic)
    payload = image[addr:addr+len(encoded)]
    # Original NC contains nonzero command padding. Compare its raw bytes
    # against the legacy build and round-trip the decoded geometry separately.
    assert base.parse_gvff(payload) == graphic
    if index > 5:
        assert payload == encoded
    return (width, height, flags), payload, graphic


def verify(image, control29, legacy22):
    removed = {28, 29, 30, 31, 34}
    order = [6, 2, 4, 27, 25, 26, 32, 33]
    for node in (*vf.STILL_MENU_NODES, *vf.MOVIE_MENU_NODES):
        before, current = rows(control29, node), rows(image, node)
        assert list(current) == [ui for ui in before if ui not in removed], hex(node)
        for slot, ui in enumerate(order):
            fields = struct.unpack("<12I", current[ui][1])
            first = 0xff000bbc + 5 * slot
            if node in (0xf87798, 0xf55ac0):
                assert fields[4] == first + 3
            elif node in (0xf86c00, 0xf2ae80, 0xf67d18):
                assert fields[1] == first + 4
            else:
                assert fields[4] == first + 2
                if fields[1]:
                    assert fields[1] == first + 4
                if node == 0xf97638:
                    assert fields[6] == first
    for index in range(1, 31):
        assert icon(image, index)[:2] == icon(legacy22, index)[:2], index
    for index in range(31, 41):
        size, _, graphic = icon(image, index)
        assert size == icon(legacy22, (index - 1) % 5 + 1)[0]
        if index < 36:
            assert any(p["cmds"].count(2) > 1 for p in graphic["paths"])
        else:
            assert len(graphic["paths"]) == 1
            path = graphic["paths"][0]
            outer, hole = base.split_subpaths(path["cmds"], path["coords"])
            assert base._subpath_signed_area(*outer) * base._subpath_signed_area(*hole) < 0
            assert len(hole[0]) == 19
    assert len({icon(image, i)[1] for i in range(3, 41, 5)}) == 8
    cpu, _ = imaging.film_reader(image)
    for item in (*base.FILM_MAIN_CONV_ITEMS, *base.FILM_BKT_CONV_ITEMS):
        for mode in (25, 26, 27, 28, 31):
            assert vf.convert(cpu, item, mode, 1, 0) == 0
            assert vf.convert(cpu, item, mode, 3, 0) == 0
    for mode in range(19, 256):
        vf.run(cpu, base.XH1_MODE_JUMP_VA, regs={
            imaging.R0: vf.CONTEXT + base.CTX_PRESET_OFF, imaging.R1: mode,
        })
        expected = mode - 18 if mode <= 24 else {29: 7, 30: 8}.get(mode, 0)
        assert cpu.mem_read(vf.CONTEXT + base.CTX_CUSTOM_SLOT_OFF, 1)[0] == expected
    imaging.compare_films(control29, image)
    print("24 profiles, all menu routes, 40 vector resources and sparse mode IDs passed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("image", "control29", "legacy22"):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    if not __debug__:
        raise SystemExit("Run without -O")
    verify(args.image.read_bytes(), args.control29.read_bytes(), args.legacy22.read_bytes())
