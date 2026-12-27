"""Cross-check the multi-view path against the unchanged single-bank scorer."""

import os
import unittest
from pathlib import Path

try:
    import numpy as np

    from tools import af_mode0_angles as a
    from tools import af_mode0_detect as d
except ModuleNotFoundError as exc:
    if exc.name not in {"cv2", "numpy"} or os.environ.get("XH1_MODE0"):
        raise
    raise unittest.SkipTest("requires numpy and opencv") from exc


class Geometry(unittest.TestCase):
    def test_reflected_edges_are_in_original_coordinates(self):
        b = [120.25, 111.75, 99.5, 100]
        self.assertEqual(a.reflect(b), [420.25, 111.75, 99.5, 100])
        self.assertEqual(a.reflect(a.reflect(b)), b)

    def test_reject_unknown_dimensions(self):
        with self.assertRaises(ValueError):
            a.search(None, np.zeros((640, 480), np.uint8))


@unittest.skipUnless(
    os.environ.get("XH1_MODE0")
    and os.environ.get("XH1_FACE_IMAGE")
    and os.environ.get("XH1_EVAL_DIR"),
    "optional stock parameters and photographs",
)
class Native(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.net = d.load(
            Path(os.environ["XH1_MODE0"]), Path(os.environ["XH1_FACE_IMAGE"])
        )
        cls.folder = Path(os.environ["XH1_EVAL_DIR"])

    def test_every_bank_vs_reference(self):
        engine = a.Scanner(self.net)
        for name, mirror in [("astronaut.png", False), ("sts135.jpg", True)]:
            image = d.fit(self.folder / name)[0]
            if mirror:
                image = image[:, ::-1].copy()
            found = engine.scan(image)
            self.assertEqual(sorted(found), [1, 3, 5, 7, 9])
            for pair, candidates in found.items():
                standard = d.detect(self.net, image, pair=pair)["candidates"]
                self.assertEqual(candidates, standard)


class Routes(unittest.TestCase):
    def test_nine_paths_including_reflection(self):
        self.assertEqual(
            [
                (a.role(k, False)["direction"], a.role(k, False)["roll_deg"])
                for k in a.PAIRS
            ],
            [
                ("frontal", 0),
                ("frontal", 30),
                ("right", -15),
                ("right", -45),
                ("right", 15),
            ],
        )
        self.assertEqual(a.role(7, True), {"direction": "left", "roll_deg": 45})
        self.assertEqual(a.role(3, True), {"direction": "frontal", "roll_deg": -30})
        with self.assertRaises(ValueError):
            a.role(2, False)

    def test_support_is_independent_of_annotations(self):
        def item(x, pair, long):
            return {"box": [x, 100, 90, 90], "pair": pair, "scores": [10, long, 7]}

        rows = [item(200, 3, 60), item(201, 5, 66), item(202, 9, 35), item(470, 1, 10)]
        ranked = a.attach_support(rows)
        self.assertEqual([c["support"] for c in ranked], [3, 3, 3, 1])
        self.assertEqual([c["pair"] for c in a.merge(rows, 1)], [3, 1])
        self.assertEqual([c["pair"] for c in a.merge(rows, 3)], [3])
        self.assertEqual(a.merge([], 3), [])
        self.assertNotIn("support", rows[0])

    def test_no_double_count_of_mirrored_frontal(self):
        class Fake:
            def scan(self, g):
                return {
                    i: [
                        {
                            "box": [30, 50, 80, 80],
                            "scale": 0,
                            "scores": [1, 20, 5],
                            "arm_words": [0, 1, 2],
                        }
                    ]
                    for i in a.PAIRS
                }

        r = a.search(Fake(), np.zeros((480, 640), np.uint8))
        self.assertEqual(len(r["candidates"]), 9)
        self.assertEqual(len(r["selected"]), 2)
        self.assertEqual(r["selected"][1]["box"], [530, 50, 80, 80])
        self.assertIsNone(r["hardware_candidates"])
        self.assertTrue(all("arm_words" not in c for c in r["candidates"]))


class Measurements(unittest.TestCase):
    def test_fresh_results_are_json_serializable_before_writing_raw_rows(self):
        import json

        from tools import af_angle_bench as b

        class Capture:
            def scan(self, g):
                item = {
                    "scale": 4,
                    "origin": [1, 2],
                    "box": [120.0, 110.0, 150.0, 150.0],
                    "scores": [10, 20, 30],
                    "minimum_margins": [1, 2, 3],
                }
                return {5: [item]}

        _, photo = d.cv2.imencode(".jpg", np.zeros((288, 384), np.uint8))
        frame = b.score(
            Capture(), (7, 1, 0, -60, "sample", [117, 111, 90, 90], photo.tobytes(), 0)
        )
        report = json.loads(json.dumps(b.aggregate([frame])))
        self.assertEqual(report["metrics"]["level"]["nine"]["hit50"], 1)

    def test_no_annotations_in_proposals_and_one_hit_per_image(self):
        from tools import af_angle_bench as b

        candidate = [7, 1, 2, 1, 3, 31, 44, 6, 2, 2, 2, 40, 60, 90, 90]
        frame = {"items": [candidate] * 3, "ref": [40, 60, 90, 90]}
        report = b.evaluate(frame, "nine")
        self.assertEqual(report["raw"], 3)
        self.assertEqual(report["hit50"], 1)
        self.assertEqual(report["kept50"], 1)
        self.assertEqual(report["kept"], 1)
        self.assertEqual(b.evaluate(frame, "direct")["raw"], 0)
        off = b.evaluate(dict(frame, ref=[290, 50, 80, 80]), "nine")
        self.assertEqual(off["kept"], 1)
        self.assertEqual(off["kept50"], 0)
        self.assertEqual(off["far"], 1)

    def test_pan_roll_and_reflection_are_independent(self):
        from tools import af_angle_bench as b

        self.assertTrue(b.in_sector(1, 15, 0))
        self.assertTrue(b.in_sector(3, -15, 1))
        self.assertTrue(b.in_sector(5, -60, 0))
        self.assertTrue(b.in_sector(5, 60, 1))
        self.assertFalse(b.in_sector(5, 60, 0))
        self.assertFalse(b.in_sector(3, 60, 1))


class ScaleDiagnostic(unittest.TestCase):
    def test_scale_alternative_preserves_support_threshold(self):
        def square(diameter, scale, score):
            return {
                "pair": 5,
                "scale": scale,
                "scores": [10, score, 2],
                "box": [100 - diameter / 2, 100 - diameter / 2, diameter, diameter],
            }

        group = [
            square(80, 2, 70),
            square(80, 2, 69),
            square(64, 1, 20),
            square(40, 0, 55),
        ]
        pool = a.attach_support(group)
        self.assertEqual([r["scale"] for r in a.suppress(pool, 3)], [2])
        self.assertEqual([r["scale"] for r in a.separate_scales(pool)], [2, 1])

    def test_signed_roll_tables_and_three_mask_banks(self):
        from tools import af_angle_audit as audit

        if not os.environ.get("XH1_FACE_IMAGE"):
            self.skipTest("optional SD image")
        data = audit.cpu(Path(os.environ["XH1_FACE_IMAGE"]))
        self.assertEqual(data["roll_masks"], [2051, 2051, 2051])
        self.assertEqual(len(data["synthetic"]), 36)
        self.assertEqual(data["signed_pose"], [0, 1, -1])
        self.assertEqual(data["signed_roll"], [0, 1, 2, 3, 4, 5, 6, -5, -4, -3, -2, -1])
        self.assertTrue(data["circular_table_verified"])


@unittest.skipUnless(
    os.environ.get("XH1_HEADPOSE")
    and os.environ.get("XH1_MODE0")
    and os.environ.get("XH1_FACE_IMAGE"),
    "optional pose database",
)
class HeadPose(unittest.TestCase):
    def test_rotated_photographs_agree_with_single_bank_numpy(self):
        from tools import af_angle_bench as bench

        net = d.load(Path(os.environ["XH1_MODE0"]), Path(os.environ["XH1_FACE_IMAGE"]))
        engine = a.Scanner(net)
        items = list(bench.pictures(Path(os.environ["XH1_HEADPOSE"])))
        self.assertEqual(len(items), 2790)
        by_name = {t[4]: t for t in items}
        for pair, roll in [(1, 0), (3, 30), (5, -15), (7, -45), (9, 15)]:
            source = by_name["person01146+0+0" if pair <= 3 else "person01142+0-60"]
            frame, _ = bench.prepare(source[-1], roll)
            result = engine.scan(frame)
            self.assertTrue(result[pair])
            self.assertEqual(
                result[pair], d.detect(net, frame, pair=pair)["candidates"]
            )

    def test_annotations_do_not_change_candidates(self):
        from tools import af_angle_bench as bench

        net = d.load(Path(os.environ["XH1_MODE0"]), Path(os.environ["XH1_FACE_IMAGE"]))
        engine = a.Scanner(net)
        t = next(
            t
            for t in bench.pictures(Path(os.environ["XH1_HEADPOSE"]))
            if t[4] == "person01142+0-60"
        )
        first = bench.score(engine, (*t, -45))
        other = bench.score(engine, (*t[:5], [70, 90, 30, 30], t[-1], -45))
        self.assertNotEqual(first["ref"], other["ref"])
        self.assertTrue(first["items"])
        self.assertEqual(first["items"], other["items"])
