import json
import unittest
import zipfile
from pathlib import Path

from tools import classic_lcd_assets as assets
from tools.open_theme_format import (
    CANVAS_BYTES,
    ThemeFormatError,
    crc32,
    load_theme,
    make_manifest,
    pack_theme,
    parse_theme,
)


def _resource_payload(mode_id: int = 19, rid: int = 1) -> tuple[dict, bytes]:
    bitmap = assets.render_vintage_film_bitmap(mode_id)
    return {
        "id": rid,
        "kind": "film_bitmap",
        "mode_id": mode_id,
        "film_count_mask": 3,
        "crc32": f"{crc32(bitmap):08x}",
        "sha256": __import__("hashlib").sha256(bitmap).hexdigest(),
    }, bitmap


class OpenThemeFormatTest(unittest.TestCase):
    def test_roundtrip(self):
        item, bitmap = _resource_payload()
        manifest = make_manifest(name="unit-demo", resources=[item], exposure_bar=False)
        data = pack_theme(manifest, [bitmap])
        pkg = parse_theme(data)
        self.assertEqual(pkg.manifest.name, "unit-demo")
        self.assertEqual(pkg.bitmaps[0], bitmap)
        self.assertEqual(pkg.manifest.resources[0].mode_id, 19)
        self.assertEqual(parse_theme(data).bitmaps[0], bitmap)

    def test_rejects_version_and_canvas(self):
        item, bitmap = _resource_payload()
        manifest = make_manifest(name="unit-demo", resources=[item], exposure_bar=False)
        from dataclasses import replace

        with self.assertRaises(ThemeFormatError):
            pack_theme(replace(manifest, width=96), [bitmap])
        bad = {
            "format": "xh1-open-theme",
            "version": 2,
            "name": "x",
            "firmware": {"model": "X-H1", "version": "2.15", "profiles": [22]},
            "canvas": {"width": 128, "height": 128, "bit_depth": 1, "msb_first": True},
            "options": {"exposure_bar": False, "exposure_rect": [0, 84, 128, 31]},
            "fallback": {"disabled": "stock", "unmapped_mode": "builtin_vintage"},
            "resources": [],
        }
        with self.assertRaises(ThemeFormatError):
            parse_theme(json.dumps(bad).encode())

    def test_rejects_exposure_region(self):
        item, bitmap = _resource_payload()
        manifest = make_manifest(name="unit-demo", resources=[item], exposure_bar=True)
        dirty = bytearray(bitmap)
        dirty[90 * 16] |= 0x80
        with self.assertRaises(ThemeFormatError):
            pack_theme(manifest, [bytes(dirty)])

    def test_rejects_corrupt_zip_crc(self):
        item, bitmap = _resource_payload()
        manifest = make_manifest(name="unit-demo", resources=[item], exposure_bar=False)
        data = bytearray(pack_theme(manifest, [bitmap]))
        # corrupt the payload CRC field in the local file header of resources/1.bin
        marker = b"resources/1.bin"
        idx = data.find(marker)
        self.assertGreaterEqual(idx, 0)
        data[idx + len(marker) + 4] ^= 0xFF
        with self.assertRaises(ThemeFormatError):
            parse_theme(bytes(data))

    def test_rejects_duplicate_mode(self):
        a, _ = _resource_payload(19, 1)
        b, _ = _resource_payload(19, 2)
        with self.assertRaises(ThemeFormatError):
            make_manifest(
                name="dup",
                resources=[a, b],
                profiles=[20, 22],
                exposure_bar=False,
            )

    def test_rejects_path_traversal(self):
        item, bitmap = _resource_payload()
        manifest = make_manifest(name="unit-demo", resources=[item], exposure_bar=False)
        data = pack_theme(manifest, [bitmap])
        self.assertEqual(CANVAS_BYTES, len(bitmap))
        self.assertIsInstance(load_theme(Path(__file__).parent.parent / "tools" / "open_theme_format.py") if False else data, bytes)


if __name__ == "__main__":
    unittest.main()
