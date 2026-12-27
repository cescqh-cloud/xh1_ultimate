"""Pixel-only X-H1 scoring hypotheses. No installed firmware images required for unit tests."""

import os
import unittest
from pathlib import Path

try:
    import numpy as np

    from tools import af_mode0_detect as det
except ModuleNotFoundError as exc:
    if exc.name not in {"numpy", "cv2"} or os.environ.get("XH1_MODE0"):
        raise
    raise unittest.SkipTest("install NumPy and OpenCV for pixel tests") from exc


def reference(a, b, c, half=False):
    """Independent scalar scorer for the hypothesized mixed-radix address."""
    raw = (a, b, c)
    d = [(x + 1) // 2 if half else x for x in raw]
    if d == [0, 0, 0]:
        return int(a >= 0)
    # Enumerate dominant axes from last to first at increasing contrast.
    start = 2
    for r, threshold in enumerate((1, 2, 4), 1):
        if max(map(abs, d)) >= 2 * threshold and r < 3:
            start += 2 * ((r + 1) ** 3 - r**3)
            continue
        for pivot in (2, 1, 0):
            radices = [r] * pivot + [r + 1] * (2 - pivot)
            side = radices[0] * radices[1]
            if abs(d[pivot]) < threshold or any(abs(x) >= threshold for x in d[:pivot]):
                start += 2 * side
                continue
            ix = 0
            for i, k in zip([i for i in range(3) if i != pivot], radices):
                value = d[i]
                digit = {
                    1: 0,
                    2: int(raw[i] >= 0),
                    3: 1 + int(value > 0) - int(value < 0),
                    4: int(value >= -1) + int(raw[i] >= 0) + int(value >= 2),
                }[k]
                ix = ix * k + digit
            return start + side * int(d[pivot] >= 0) + ix
    raise AssertionError()


class Unit(unittest.TestCase):
    def test_all_quantization_inputs(self):
        for radius in (15, 30):
            table = det.addresses(radius)
            full = range(-radius, radius + 1)
            ref = np.fromiter(
                (
                    reference(a, b, c, radius == 30)
                    for a in full
                    for b in full
                    for c in full
                ),
                dtype=np.uint8,
            )
            np.testing.assert_array_equal(table.ravel(), ref)
            self.assertEqual(len(np.unique(table)), 127 if radius == 15 else 128)
            self.assertEqual(int(table[radius, radius, radius]), 1)

    def test_score_and_threshold_sign_extension(self):
        a = np.array([0xF7, 0x18, 0x0D], dtype=np.uint8)
        self.assertEqual(det.expand(a).tolist(), [7, -1, -8, 1, -3, 0])
        self.assertEqual(
            det.signed(np.array([0, 31, 32, 63], np.uint8), 6).tolist(),
            [0, 31, -32, -1],
        )
        with self.assertRaises(ValueError):
            det.read_block(bytes(393216))

    def test_threshold_equality_and_early_failure(self):
        steps = np.array([[-2, 4, 1], [-3, 7, 1], [4, 0, -9]], dtype=np.int32)
        cut = np.array([-2, 1, 0])
        self.assertEqual(
            det.passed(steps.cumsum(1), cut, "primary").tolist(), [True, False, False]
        )
        self.assertEqual(
            det.passed(steps.cumsum(1), cut, "strict").tolist(), [False, False, False]
        )
        self.assertEqual(
            det.passed(steps.cumsum(1), cut, "last_only").tolist(), [True, True, False]
        )

    def test_filter_axes_and_half_difference(self):
        gray = np.zeros((5, 5), np.int16)
        gray[2, 1:4] = [9, 3, 12]
        channels = det.channels(gray)
        self.assertEqual(channels[2, 2].tolist(), [3, 3, 8, 1])
        q = np.array([[[5, 8, 2, 3, 6, 7], [5, 8, 2, 3, 6, 7]]], np.int16)
        self.assertEqual(
            det.differences(q, np.array([0, 1]), "primary").tolist(),
            [[[-3, -1, -1], [0, -1, -3]]],
        )

    def test_nearby_windows_are_not_two_faces(self):
        self.assertAlmostEqual(det.iou([0, 0, 10, 10], [5, 0, 10, 10]), 1 / 3)
        a = {"box": [30, 20, 50, 50], "scores": [0, 10, 1]}
        b = {"box": [31, 19, 50, 50], "scores": [0, 12, 0]}
        c = {"box": [200, 10, 50, 50], "scores": [0, 5, 5]}
        self.assertEqual(det.select([a, b, c]), [b, c])

    def test_group_matches_consume_the_label_once(self):
        from tools import af_mode0_bench as bench

        targets = [[0, 0, 10, 10], [100, 100, 10, 10]]
        rows = [{"box": a} for a in [targets[0], [1, 0, 10, 10], [15, 15, 10, 10]]]
        trial = bench.group_matches(rows, targets)
        self.assertEqual(trial["hits"], [0])
        self.assertEqual(trial["extra"], 2)
        self.assertEqual(trial["missed"], [1])


@unittest.skipUnless(
    os.environ.get("XH1_MODE0") and os.environ.get("XH1_FACE_IMAGE"),
    "need mode0 and full SD",
)
class NativeData(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.net = det.load(
            Path(os.environ["XH1_MODE0"]), Path(os.environ["XH1_FACE_IMAGE"])
        )

    @unittest.skipUnless(
        os.environ.get("XH1_TEST_PORTRAIT"), "optional public photograph"
    )
    def test_primary_words_run_on_the_original_cpu_path(self):
        frame, *_ = det.fit(Path(os.environ["XH1_TEST_PORTRAIT"]))
        report = det.detect(self.net, frame)
        result = det.publish(report, Path(os.environ["XH1_FACE_IMAGE"]))
        self.assertEqual(result["rows"], [report["selected"][0]["arm_words"]])
        self.assertEqual(result["published"][0][4:6], [290, 119])
        self.assertTrue(result["completion_simulated"])
        self.assertIsNone(report["hardware_candidates"])
        with self.assertRaises(ValueError):
            det.publish(
                dict(report, variant="swap"), Path(os.environ["XH1_FACE_IMAGE"])
            )

    @unittest.skipUnless(os.environ.get("XH1_DAT"), "optional stock container")
    def test_stock_and_sd_tables_match(self):
        second = det.load(Path(os.environ["XH1_DAT"]))
        for name in ("tone", "gain", "radii"):
            np.testing.assert_array_equal(
                getattr(second, name), getattr(self.net, name)
            )
        for a, b in zip(self.net.banks, second.banks):
            for name in ("points", "modes", "levels", "scores", "thresholds"):
                np.testing.assert_array_equal(getattr(a, name), getattr(b, name))

    def test_packed_parameter_invariants(self):
        stats = det.facts(self.net)
        self.assertEqual(stats["score_range"], [-7, 7])
        self.assertEqual(stats["score_values"], 496640)
        self.assertEqual(stats["distinct_byte_values"], 225)
        self.assertEqual(stats["threshold_range"], [-27, 17])
        self.assertEqual(stats["modes"], [2157, 36, 943, 744])
        self.assertEqual(stats["chains"], 2644)

    def test_constant_images_have_no_candidates(self):
        for gray in [0, 128, 255]:
            result = det.detect(self.net, np.full((480, 640), gray, np.uint8))
            self.assertEqual(result["counts"]["windows"], 245551)
            self.assertEqual(result["candidates"], [])
            self.assertIsNone(result["hardware_candidates"])

    @unittest.skipUnless(os.environ.get("XH1_TEST_PORTRAIT"), "optional public photo")
    def test_trace_reproduces_the_selected_window_and_stops_on_failure(self):
        frame, *_ = det.fit(Path(os.environ["XH1_TEST_PORTRAIT"]))
        top = det.detect(self.net, frame)["selected"][0]
        t = det.trace(self.net, frame, top["scale"], *top["origin"])
        self.assertTrue(t["accepted"])
        self.assertEqual([len(rows) for rows in t["stages"]], [30, 600, 50])
        for k, rows in enumerate(t["stages"]):
            self.assertEqual(rows[-1]["total"], top["scores"][k])
            self.assertEqual(
                min(r["total"] - r["cut"] for r in rows), top["minimum_margins"][k]
            )
            for r in rows:
                self.assertEqual(len(r["samples"]), 6)
                self.assertEqual(r["index"], reference(*r["raw"], r["mode"] == 1))
        fail = det.trace(self.net, frame, 0, 0, 0)
        self.assertFalse(fail["accepted"])
        row = fail["stages"][-1][-1]
        self.assertLess(row["total"], row["cut"])
        for point in [(-1, 0, 0), (10, 0, 0), (9, 20, 0), (0, 0, 274)]:
            with self.assertRaises(ValueError):
                det.trace(self.net, frame, *point)

    @unittest.skipUnless(os.environ.get("XH1_TEST_PORTRAIT"), "optional public image")
    def test_unseeded_portrait_and_reflected_position(self):
        frame, _, _ = det.fit(Path(os.environ["XH1_TEST_PORTRAIT"]))
        for image, x in [(frame, 290), (frame[:, ::-1].copy(), 350)]:
            report = det.detect(self.net, image)
            candidate = report["selected"][0]
            a, b, w, h = candidate["box"]
            self.assertLess(abs(a + w / 2 - x), 20)
            self.assertLess(abs(b + h / 2 - 107), 20)
            self.assertEqual(len(candidate["arm_words"]), 3)
            self.assertTrue(all(c >= 0 for c in candidate["scores"][1:]))
            self.assertTrue(all(v >= 0 for v in candidate["minimum_margins"]))


@unittest.skipUnless(
    os.environ.get("XH1_EVAL_DIR")
    and os.environ.get("XH1_MODE0")
    and os.environ.get("XH1_FACE_IMAGE"),
    "optional research fixtures",
)
class BenchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from tools import af_mode0_bench

        cls.bench = af_mode0_bench
        cls.path = Path(os.environ["XH1_EVAL_DIR"])
        cls.net = det.load(
            Path(os.environ["XH1_MODE0"]), Path(os.environ["XH1_FACE_IMAGE"])
        )

    def test_lfw_boundaries_kept_separate(self):
        p = self.bench.test_data(self.path)
        self.assertEqual(len(p), 3)
        result = self.bench.tiles(self.net, p, ["primary", "swap", "reverse"])
        self.assertEqual(result["primary"]["any"], [91, 0])
        self.assertEqual(result["primary"]["center"], [24, 0])
        self.assertEqual(result["swap"]["any"], [6, 0])
        self.assertEqual(result["reverse"]["any"], [1, 0])

    def test_crop_sample_is_the_prior_2x_reference(self):
        from tools import af_window_replay as trial

        for frame, _ in trial.photo_inputs(self.path / "astronaut.png").values():
            cropped = self.bench.zoom(trial.plane(frame))
            np.testing.assert_array_equal(cropped, trial.plane(trial.reference(frame)))

    def test_confirmations_and_scene_controls(self):
        for name in self.bench.SCENES:
            a, rect, original = det.fit(self.path / name)
            r = det.detect(self.net, a)
            target = self.bench.SCENES[name]
            if target:
                box = self.bench.map_rect(target, original, rect)
                self.assertEqual(len(r["selected"]), 1)
                self.assertGreater(det.iou(box, r["selected"][0]["box"]), 0.5)
            else:
                self.assertFalse(r["selected"])

    def test_crew_uses_separate_banks_and_does_not_use_references(self):
        path = self.path / "sts135-front.jpg"
        frame, rect, orig = det.fit(path)
        reports = det.detect(self.net, frame)
        refs = [self.bench.map_rect(t, orig, rect) for t in self.bench.CREW[path.name]]
        self.assertEqual(len(reports["candidates"]), 12)
        self.assertEqual(
            len(self.bench.group_matches(reports["selected"], refs)["hits"]), 3
        )
        self.assertEqual(det.detect(self.net, frame, pair=3)["candidates"], [])
