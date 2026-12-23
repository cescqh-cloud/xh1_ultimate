"""Read-only DAT tests. The original file is never a repository fixture."""

import hashlib
import json
import os
import unittest
from pathlib import Path

try:
    from tools import af_mode0_verify as check
except ModuleNotFoundError as exc:
    if exc.name != "numpy" or os.environ.get("XH1_DAT"):
        raise
    raise unittest.SkipTest("install numpy to check the table layout") from exc


class FormatTests(unittest.TestCase):
    def test_layout_matches_the_prior_register_trace(self):
        p = check.profile()
        self.assertEqual(sum(p["counts"]), 3880)
        self.assertEqual(len(p["groups"]), 11)
        self.assertEqual(p["bytes"], 283272)
        self.assertEqual(p["groups"][1]["offsets"][2], 0)
        self.assertEqual(p["groups"][2]["offsets"][2], 0x45250)
        self.assertEqual(check.START, 0x1450274)
        self.assertEqual(check.END, 0x14B0274)

    def test_all_eight_alignments_including_last_possible_start(self):
        layout = {"bytes": 8, "groups": [{"count": 1, "offsets": [0]}]}
        word = sum(i << (10 * i) for i in range(6)).to_bytes(8, "little")
        for n in range(8):
            self.assertIn(n, check.find_all(bytes(n) + word, layout))
        self.assertEqual(check.find_all(bytes(7), layout), [])

    def test_wrong_dat_or_resource_cannot_pass(self):
        for bad in (b"", bytes(393216), bytes(check.DAT_SIZE)):
            with self.assertRaises(ValueError):
                check.verify(bad)
        with self.assertRaises(ValueError):
            check.measure(bytes(283272), check.profile())
        self.assertEqual(
            check.measure(bytes(393216), check.profile())["geometry_matches"], 0
        )


@unittest.skipUnless(os.environ.get("XH1_DAT"), "requires an X-H1 2.15 stock DAT")
class StockTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = Path(os.environ["XH1_DAT"]).read_bytes()
        cls.report = check.verify(cls.data)
        cls.block = cls.data[0x1450274:0x14B0274].translate(bytes(range(255, -1, -1)))

    def test_original_resource_descriptors_match_the_mode0_request(self):
        import extract_film_profiles as stock

        layout = next(
            p for p in stock.LAYOUTS if p.model == "X-H1" and p.version == "2.15"
        )
        self.assertEqual(check.DAT_SHA256, layout.sha256)
        decoded = self.data.translate(bytes(range(255, -1, -1)))
        seg = stock.unpack_segment(decoded, layout.packed_segments[0])
        first, units, slot, second = seg.values(0x10A27C8, "4I")
        self.assertEqual(first + check.ROM_BASE, check.SOURCE)
        self.assertEqual(slot, check.model.SLOT)
        self.assertEqual(units * 65536, len(self.block))
        self.assertEqual(first + check.HEADER, check.START)
        self.assertEqual(second + check.HEADER, check.END)

    def test_one_hit_across_all_alignments(self):
        self.assertEqual(self.report["hits"], [0x1450274])
        self.assertEqual(self.report["origins_checked"], 54124329)
        self.assertEqual(
            self.report["resource"]["sha256"], hashlib.sha256(self.block).hexdigest()
        )
        self.assertEqual(self.report["resource"]["nonconstant_groups"], 11)
        self.assertEqual(self.report["measurements"]["geometry_matches"], 3880)
        self.assertEqual(self.report["measurements"]["levels"], [1805, 1325, 750])
        self.assertEqual(self.report["measurements"]["varying_rows_64"], 3880)
        self.assertEqual(self.report["measurements"]["one_byte_range"], [0, 63])
        self.assertEqual(self.report["measurements"]["tail_ff_bytes"], 109944)
        self.assertEqual(self.report["measurements"]["alignment_bytes"], 32)
        self.assertLess(len(json.dumps(self.report)), 12000)

    def test_wrong_origin_can_look_close(self):
        self.assertEqual(self.report["controls"]["plus_8"]["geometry_matches"], 3871)
        self.assertEqual(self.report["controls"]["no_header"]["geometry_matches"], 462)
        self.assertEqual(self.report["controls"]["as_stored"]["geometry_matches"], 0)
        self.assertTrue(
            all(not c["digest_ok"] for c in self.report["controls"].values())
        )

    def test_structure_alone_does_not_check_weights_or_filler(self):
        p = check.profile()
        for pos in [0x42990, 0, 0x45288, len(self.block) - 1]:
            damaged = bytearray(self.block)
            damaged[pos] ^= 1
            stats = check.measure(damaged, p)
            self.assertEqual(stats["geometry_matches"], 3880)
            self.assertFalse(stats["digest_ok"])
        damaged = bytearray(self.block)
        damaged[0x2A648 + 7] |= 0x30
        self.assertEqual(check.measure(damaged, p)["geometry_matches"], 3879)

    def test_damaged_input_is_rejected_before_scan(self):
        damaged = bytearray(self.data)
        damaged[check.START] ^= 1
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            check.verify(damaged)

    @unittest.skipUnless(os.environ.get("XH1_FACE_IMAGE"), "optional ARM cross-check")
    def test_unmodified_replay_profile_gives_identical_results(self):
        from tools import af_detector_replay as replay

        image = Path(os.environ["XH1_FACE_IMAGE"]).read_bytes()
        replay.trial.validated(image)
        p = replay.profile(image, 0)
        self.assertEqual(p["read"], [0x8F0000, 0xF1450000, 0x60000, 1])
        self.assertEqual(p["groups"], check.profile()["groups"])
        self.assertEqual(p["counts"], check.profile()["counts"])
        self.assertEqual(replay.model.inspect(self.block, p), self.report["resource"])
