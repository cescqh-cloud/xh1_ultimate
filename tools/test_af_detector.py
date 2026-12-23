"""Independent checks for the detector boundary. No sensor or model needed."""

import os
import random
import unittest
from pathlib import Path

try:
    import numpy as np

    from tools import af_detector_model as model
    from tools import af_detector_replay as lab
except ModuleNotFoundError as exc:
    if exc.name not in {"numpy", "unicorn", "elftools"} or os.environ.get(
        "XH1_FACE_IMAGE"
    ):
        raise
    raise unittest.SkipTest("install the AF replay dependencies") from exc


class ModelTest(unittest.TestCase):
    def test_small_geometry_table_is_found_after_relocation(self):
        # Three distinct point pairs at sublevel 1. No actual weights.
        word = (1 << 60) | sum(i << (10 * i) for i in range(6))
        data = b"".join((word + (i << 5)).to_bytes(8, "little") for i in range(12))
        layout = {"bytes": 96, "groups": [{"count": 12, "offsets": [0]}]}
        blob = bytes(32) + data + bytes(16)
        self.assertEqual(model.scan(blob, [layout]), [[32]])
        self.assertEqual(model.scan(bytes(96), [layout]), [[]])
        self.assertEqual(model.scan(data[:-1], [layout]), [[]])
        self.assertEqual(
            model.scan((word | (3 << 60)).to_bytes(8, "little") * 12, [layout]), [[]]
        )

    def test_invalid_tables_and_unsupported_scales_are_rejected(self):
        with self.assertRaises(ValueError):
            model.layout(0, [1], [[0x8F0000, 0x8F0008, 0x8F0038]])
        for row in [[0xA, 0, 0], [0, -1, 0], [0, 1], [0, 1 << 32, 0], [0, True, 1]]:
            with self.subTest(row=row), self.assertRaises(ValueError):
                model.decode(row, [2048] * 10)
        with self.assertRaises(ValueError):
            lab.run(b"not a boot image")

    def test_raw_fields_and_truncation(self):
        result = model.decode([0xBEEF62F0, 0x55550080, 0xEEEE0001], [2048] * 10)
        self.assertEqual(result, [0, 128, 1, 2176, 2049, 9, 4096, 4096, 0xBEEF, 2, 2])

    def test_gain_lut_boundaries(self):
        self.assertEqual([model.gain(k, 0) for k in range(4)], [2047] * 4)
        self.assertEqual([model.gain(k, 64) for k in range(4)], [1536, 768, 384, 192])
        self.assertEqual(model.gain(0, 37), 2020)
        self.assertEqual(model.gain(3, 511), 68)
        for pair in [(4, 0), (-1, 0), (0, 512), (1, -1)]:
            with self.assertRaises(ValueError):
                model.gain(*pair)

    def test_projection_uses_centred_rounded_down_grid(self):
        levels = [(408, 305), (323, 242), (257, 192), (204, 152)]
        self.assertEqual(model.search(levels, 0), [220, 188, 256, 0, 0])
        self.assertEqual(model.search(levels, 1), [176, 144, 322, 254, 111])
        self.assertEqual(model.search(levels, 3), [120, 88, 513, 154, 308])


@unittest.skipUnless(os.environ.get("XH1_FACE_IMAGE"), "requires a pinned full image")
class FirmwareTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.image = Path(os.environ["XH1_FACE_IMAGE"]).read_bytes()
        cls.data = lab.run(cls.image)

    def test_no_model_or_pixel_inference_claim(self):
        self.assertIsNone(self.data["pixel_candidates"])
        self.assertIsNone(self.data["hardware_read"])
        self.assertEqual(self.data["relocation_hits"], [[], [], []])
        self.assertTrue(self.data["ram_slot_zero"])
        self.assertEqual(self.data["read_error"], -1)
        for mode, cfg in enumerate(self.data["profiles"]):
            self.assertEqual(
                cfg["read"], [0x8F0000, 0xF1450000 + mode * 0x60000, 0x60000, 1]
            )
            self.assertEqual(cfg["flat_offset_probe"]["table_span_nonzero_bytes"], 0)
            self.assertEqual(cfg["model_cpu_accesses"], 0)
            self.assertEqual(cfg["frame_cpu_accesses"], 0)
            self.assertEqual(cfg["results_before_completion"], 0)
            self.assertEqual(cfg["bytes"], [0x45288, 0x17B50, 0x17B50][mode])
            self.assertEqual(
                sum(g["count"] for g in cfg["groups"]), [3880, 1330, 1330][mode]
            )
            self.assertEqual(sum(cfg["counts"]), [3880, 1230, 1230][mode])
            self.assertEqual(
                cfg["scale_nibbles"], list(range(9, 1 if mode else -1, -1))
            )

    def test_parameter_probe_detects_shifted_geometry_in_each_profile(self):
        for cfg in self.data["profiles"]:
            buf = bytearray(0x60000)
            for group in cfg["groups"]:
                n = group["count"]
                words = np.frombuffer(buf, "<u8", n, group["offsets"][0])
                words[:] = sum(i << (10 * i) for i in range(2, 6)) | (1023 << 10)
                words[:] |= np.arange(n, dtype=np.uint64)
                self.assertTrue(model.geometry_mask(words).all())
                words[0] |= np.uint64(3 << 60)
                self.assertFalse(model.geometry_mask(words)[0])
                words[0] &= np.uint64((1 << 60) - 1)
            self.assertIn(8, model.scan(bytes(8) + buf, [cfg])[0])
            self.assertFalse(model.inspect(bytes(0x60000), cfg)["nonconstant_groups"])
            with self.assertRaises(ValueError):
                model.inspect(bytes(100), cfg)

    def test_dma_profiles_and_mismatched_descriptor(self):
        dims = self.data["input_trials"]
        self.assertEqual(
            [r["registers"][:3] for r in dims[:5]],
            [
                [640, 480, 640],
                [640, 240, 640],
                [416, 312, 416],
                [640, 240, 640],
                [640, 480, 640],
            ],
        )
        self.assertEqual(dims[3]["request"], [320, 240, 0])
        self.assertEqual([r["width_flag"] for r in dims[:5]], [0, 0, 0, 0, 1])
        self.assertEqual([r["driver_rc"] for r in dims[-2:]], [-255, 0])
        self.assertEqual([r["starts"] for r in dims[-2:]], [0, 1])

    def test_eye_sample_and_eyc_record_share_the_face_slot(self):
        self.assertEqual(len(self.data["eyc"]), 2)
        for case in self.data["eyc"]:
            self.assertEqual(case["args"], [7, case["input"], 614400, 0])
            self.assertEqual(case["read_lanes"], [512, 512, 0, 0])
            self.assertEqual(case["byte_stride"], 1280)
            self.assertEqual(case["sample_prefix"], [17, 59] * 4)

    def test_projection_and_two_pass_storage(self):
        p = self.data["profiles"][0]
        self.assertEqual(p["levels"][0][:4], [408, 305, 3, 512])
        self.assertEqual(p["levels"][-1][:4], [12, 9, 31, 128])
        self.assertEqual(len(p["search"]), 10)
        self.assertEqual(p["levels"][1][4] - p["levels"][0][4], 512 * 305)
        self.assertEqual(p["levels"][1][5] - p["levels"][0][5], 256 * 305)
        self.assertEqual(p["luts"][0]["entries"], 2048)
        self.assertEqual(p["luts"][0]["gain_mismatches"], 0)
        self.assertEqual(p["luts"][1]["entries"], 256)

    def test_raw_candidate_bank_to_publisher(self):
        cases = self.data["synthetic"]
        self.assertEqual(cases["empty"]["published"], [])
        self.assertEqual(len(cases["twins"]["published"]), 2)
        self.assertEqual(
            cases["zero"]["published"][0][:6], [295, 215, 51, 51, 320, 240]
        )
        self.assertEqual(cases["left_high"]["published"][0][4], 160)
        self.assertEqual(cases["right_high"]["published"][0][4], 480)
        self.assertEqual(cases["center_low"]["published"][0][4], 320)
        self.assertEqual(len(cases["twelve"]["history"]), 10)
        self.assertEqual(cases["twelve"]["reads"], 30)
        self.assertEqual(cases["wrap"]["reads"], 0)
        for i in range(10):
            case = cases[f"level_{i}"]
            self.assertEqual(case["history"][0][0], i)
            self.assertEqual(case["published"][0][4:6], [320, 240])

    def test_varied_positions_and_metadata_are_compared_before_sort(self):
        rng = random.Random(215)
        for _ in range(10):
            rows = []
            for i, r in enumerate(lab.radii_q7(self.image)):
                x = rng.randint(0, 408 * 128 - 2 * r)
                y = rng.randint(0, 305 * 128 - 2 * r)
                meta = (
                    rng.randrange(65536) << 16
                    | rng.randrange(3) << 12
                    | rng.randrange(12) << 8
                    | i
                )
                rows.append([meta, x, y])
            out = lab.replay(self.image, rows)
            self.assertEqual(out["reads"], 30)
            for i, entry in enumerate(out["history"]):
                self.assertEqual(entry[:3], [i] + rows[i][1:])
                self.assertEqual(entry[8], rows[i][0] >> 16)

    def test_resource_summary_omits_the_model(self):
        cfg = self.data["profiles"][0]
        stats = model.inspect(bytes(range(256)) * 1536, cfg)
        self.assertEqual(stats["nonconstant_groups"], 11)
        self.assertEqual(set(stats), {"sha256", "groups", "nonconstant_groups"})
        self.assertEqual(
            set(stats["groups"][0]),
            {"index", "distinct_bytes", "geometry_matches", "count"},
        )

    def test_user_candidate_input_is_bounded(self):
        run = lab.replay(self.image, [[0x012C0000, 24064, 17472]])
        self.assertEqual(run["published"][0][:6], [295, 215, 51, 51, 320, 240])
        for bad in [[[10, 0, 0]], [[0, 0, 0]] * 11, [1], [[0, 0xFFFF, 0]]]:
            with self.assertRaises(ValueError):
                lab.replay(self.image, bad)
