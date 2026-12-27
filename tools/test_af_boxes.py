"""Regression tests for host proposal selection and repeated CPU result replay."""

import os
import unittest
from copy import deepcopy
from pathlib import Path

try:
    from tools import af_box_select as select
except ModuleNotFoundError as exc:
    if exc.name not in {"numpy", "cv2"} or os.getenv("XH1_MODE0"):
        raise
    raise unittest.SkipTest("needs numpy and opencv") from exc


def proposal(scale, score, box, mirror=False):
    return {
        "pair": 5,
        "mirrored": mirror,
        "scale": scale,
        "scores": [1, score, 10],
        "box": box,
    }


class Selection(unittest.TestCase):
    def test_empty_and_singleton(self):
        self.assertEqual(select.groups([]), [])
        self.assertEqual(select.groups([proposal(4, 123, [10, 10, 120, 120])]), [])

    def test_reselect_supported_window_keep_anchor_and_do_not_mutate(self):
        large = proposal(6, 90, [0, 0, 200, 200])
        small = proposal(4, 70, [55, 17, 130, 130])
        mid = proposal(5, 80, [30, 10, 160, 160])
        cells = [large, mid, small, deepcopy(mid), deepcopy(mid)]
        old = deepcopy(cells)
        result = select.groups(cells)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["primary"]["box"], small["box"])
        self.assertEqual(result[0]["anchor"]["box"], large["box"])
        self.assertEqual(result[0]["target"], [59.0, 7.0, 122.0, 150.0])
        self.assertEqual(cells, old)

    def test_reflection_and_no_adjustment_without_evidence(self):
        r = proposal(6, 20, [10, 50, 200, 200], True)
        group = select.groups([r] * 3)[0]
        self.assertEqual(group["target"], [29.0, 57.0, 122.0, 150.0])
        self.assertEqual(group["primary"], group["anchor"])

    def test_no_chain_and_no_cross_group_collision(self):
        left = proposal(5, 60, [0, 0, 100, 100])
        right = proposal(5, 50, [67, 0, 100, 100])
        between = proposal(5, 40, [15, 0, 100, 100])
        collision = proposal(5, 30, [33, 0, 100, 100])
        cells = [left, right, between, collision] * 3
        result = select.groups(cells)
        self.assertEqual(
            [g["anchor"]["box"] for g in result], [left["box"], right["box"]]
        )
        self.assertEqual(sum(g["count"] for g in result), len(cells))
        self.assertLess(select.a.d.iou(*[g["primary"]["box"] for g in result]), 0.35)

    def test_cpu_key_precedence(self):
        key = select.sort_key
        self.assertEqual(key(204 * 128, 152 * 128, 6, 23), [1, 25500000, 0, 3, 23])
        self.assertEqual(key(220 * 128, 152 * 128, 4, 87), [1, 99609, 256, 5, 87])
        order = select.order
        self.assertLess(
            order(key(204 * 128, 152 * 128, 3, 1)),
            order(key(205 * 128, 152 * 128, 8, 100)),
        )
        self.assertLess(
            order(key(204 * 128, 152 * 128, 4, 1)),
            order(key(204 * 128, 152 * 128, 3, 100)),
        )


@unittest.skipUnless(
    os.getenv("XH1_FACE_IMAGE") and os.getenv("XH1_DAT"), "needs SD and DAT"
)
class Postprocessing(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from tools import af_box_replay as arm

        cls.vm = arm.Fixture(
            Path(os.environ["XH1_FACE_IMAGE"]), Path(os.environ["XH1_DAT"])
        )

    def test_duplicate_survival_and_blank(self):
        row = self.vm.row
        rows = [row(3, 151), row(4, 3), row(4, 50)]
        f = self.vm.run([rows, rows])
        self.assertEqual(f[0]["published"], [])
        self.assertEqual([r[6] >> 16 for r in f[1]["published"]], [50, 3, 151])
        self.assertEqual([r[7] >> 24 for r in f[1]["published"]], [4, 4, 3])
        self.assertEqual(f[1]["branches"], [3] * 12)

    def test_average_and_time(self):
        rows = [[self.vm.row(3, 151)], [self.vm.row(5, 80)]]
        self.assertEqual(self.vm.run(rows)[1]["published"][0][:4], [254, 174, 133, 133])
        self.assertEqual(self.vm.run(rows)[1]["published"][0][6] >> 16, 115)
        for t in [0, 480]:
            self.assertEqual(self.vm.run(rows, step=t)[1]["published"], [])

    def test_settled_transition_exercises_position_filter(self):
        r = self.vm.row
        series = self.vm.settled_switch(r(7, x=204), r(6, x=229))
        self.assertEqual(len(series), 12)
        self.assertEqual(series[0]["center_inputs"][0][1:3], [3200, 0])
        self.assertEqual(series[0]["center_inputs"][0][-2:], [1312, 0])
        self.assertEqual(series[0]["published"][0][4], 336)
        self.assertTrue(series[0]["width_updates"])

    def test_two_geometry_checks_at_left_edge(self):
        old, new = [8781832, 487, 3644], [6160390, 3804, 7533]
        frames = self.vm.settled_switch(old, new)
        self.assertEqual(
            [n for n, f in enumerate(frames, 1) if not f["published"]], [2, 3, 4, 5]
        )
        self.assertEqual(
            frames[3]["left_checks"][:2], [[0, 12704, 12592, 0], [1, 12366, 12592, 1]]
        )
        for r in (old, new):
            r[1] += 16 * 128
        self.assertTrue(all(f["published"] for f in self.vm.settled_switch(old, new)))

    def test_bounds(self):
        for args in [
            {"level": 10},
            {"level": -1},
            {"level": 3, "x": 1},
            {"level": 4, "pose": 3},
            {"level": 2, "roll": 12},
        ]:
            with self.assertRaises(ValueError):
                self.vm.row(**args)
        with self.assertRaises(ValueError):
            self.vm.run([[self.vm.row(1)] * 11])

    def test_spatial_and_angle_boundaries(self):
        r = self.vm.row
        for row, expected in [
            (r(3, 80, x=249), 115),
            (r(3, 80, x=250), 80),
            (r(6, 80), 115),
            (r(7, 80), 80),
            (r(3, 80, roll=9), 115),
            (r(3, 80, roll=8), 80),
            (r(3, 80, pose=2), 80),
        ]:
            t = self.vm.run([[r(3, 151, pose=1)], [row]])
            self.assertEqual(t[-1]["published"][0][6] >> 16, expected)

    def test_repeated_scale_change_has_memory(self):
        r = self.vm.row
        seq = self.vm.run([[r(7, 146)]] + [[r(6, 81)]] * 8)
        self.assertEqual(
            [f["published"][0][2] for f in seq[1:]],
            [233, 233, 233, 229, 225, 221, 221, 221],
        )
        self.assertEqual(seq[1]["first_record"]["0x01AF24EC"][7], 113)
        self.assertEqual(seq[1]["published"][0][7] >> 24, 6)


@unittest.skipUnless(os.getenv("XH1_WINDOWS"), "needs prior phase windows")
class FixedPhotographs(unittest.TestCase):
    def test_full_level_subset(self):
        import gzip
        import json

        from tools import af_box_bench as bench

        with gzip.open(os.environ["XH1_WINDOWS"], "rt") as f:
            rows = [
                q
                for line in f
                for q in [json.loads(line)]
                if not q["roll"] and not q["tilt"]
            ]
        report = bench.evaluate(rows)
        p = report["totals"]["profile"]
        self.assertEqual(
            (p["frames"], p["old"]["first"], p["primary"]["first"]), (160, 24, 124)
        )
        self.assertEqual((p["old"]["hits"], p["primary"]["hits"]), (30, 128))
        self.assertEqual(p["old"]["boxes"], p["primary"]["boxes"])
        self.assertEqual(p["old"]["far"], p["primary"]["far"])
        self.assertEqual(p["first_changes"]["lost"], 1)
        self.assertEqual(p["primary"]["area_over_2"], 28)
        self.assertEqual(report["totals"]["level"]["primary"]["hits"], 197)
        for row in rows:
            if row["id"] <= 5:
                continue
            selected = report["level_images"][row["name"]]
            raw = bench.candidates(row)
            for g in selected["groups"]:
                c = g["primary"].copy()
                self.assertGreaterEqual(c.pop("support"), 3)
                self.assertIn(c, raw)
            if selected["matched"]["old"]:
                self.assertTrue(selected["matched"]["with_anchors"])


@unittest.skipUnless(os.getenv("XH1_FACE_IMAGE"), "needs CPU replay dependencies")
class Tracking(unittest.TestCase):
    def test_signed_width_step(self):
        from tools import af_box_replay as arm

        for delta, expected in [
            (0, 0),
            (1311, 0),
            (-1311, 0),
            (1312, 328),
            (-1312, -328),
            (2048, 328),
        ]:
            self.assertEqual(arm.width_update(18000, delta), 18000 + expected)

    def test_motion_threshold_direction_and_fixed_width_math(self):
        from tools import af_box_replay as arm

        self.assertEqual(arm.motion_length(1536, 0), 1179648)
        self.assertEqual(arm.motion_length(0, 0), 0)
        self.assertEqual(arm.motion_length(1792, 0), 1792)
        self.assertEqual(arm.center_step(0, 0, (1476, 0), (0, 0))[-2:], (0, 0))
        self.assertEqual(arm.center_step(0, 0, (1477, 0), (0, 0))[-2:], (1299, 0))
        self.assertEqual(arm.center_step(0, 0, (1792, 0), (-1, -1))[-2:], (0, 0))
        self.assertEqual(arm.center_step(0, 0, (-1792, 0), (0, 0))[-2:], (-1308, 0))
        self.assertEqual(arm.center_step(1, 0, (1792, 0), (0, 0))[-2:], (1720, 0))
        self.assertEqual(arm.center_step(0, 5, (3200, 576), (0, 0))[-2:], (1664, 299))
