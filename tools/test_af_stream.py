"""Regressions for local maxima, online admission, and 2.15 search registers."""

import json
import os
import unittest
from dataclasses import replace
from pathlib import Path

try:
    from tools import af_stream_select as s
except ModuleNotFoundError as exc:
    if exc.name not in {"numpy", "cv2"} or os.getenv("XH1_MODE0"):
        raise
    raise unittest.SkipTest("needs NumPy and OpenCV") from exc


def candidate(x, y, quality, *, level=0, pair=1, center=None):
    r = s.short.RADII[level]
    cx, cy = center or (x + r / 128, y + r / 128)
    box = [
        round(px * k / (128 * p), 3)
        for px, k, p in zip(
            (round(cx * 128) - r, round(cy * 128) - r, 2 * r, 2 * r),
            (640, 480, 640, 480),
            (408, 305, 408, 305),
        )
    ]
    return {
        "origin": [x, y],
        "box": box,
        "scale": level,
        "pair": pair,
        "mirrored": False,
        "scores": [1, quality, 1],
    }


class Streaming(unittest.TestCase):
    def test_local_max_keeps_losers_as_neighbors_until_flush(self):
        a, b, c = [candidate(i, 70, j) for i, j in zip((70, 71, 72), (2, 3, 5))]
        opposite = candidate(71, 70, 1, pair=3)
        stats = {}
        self.assertEqual(
            list(s.local_peaks(s.raster([a, b, c, opposite], "large-first"), 1, stats)),
            [opposite, c],
        )
        self.assertEqual(stats, {"peak_pending": 4, "peaks": 2})
        self.assertEqual(
            list(
                s.local_peaks(iter([candidate(70, 70, 2), candidate(71, 71, 2)]), 1, {})
            ),
            [candidate(70, 70, 2)],
        )

    def test_row_storage_matches_an_offline_local_maximum(self):
        rows = [
            candidate(x, y, (x * 13 + y * 7 + i) % 17, level=i)
            for i in (0, 1)
            for y in range(50, 110)
            for x in range(60, 70)
        ]
        for radius in (1, 2, 4):
            with self.subTest(radius=radius):
                ordered = s.raster(rows, "large-first")
                knobs = {}
                observed = list(s.local_peaks(iter(ordered), radius, knobs))
                expected = [
                    c
                    for c in ordered
                    if not any(
                        c["scale"] == peer["scale"]
                        and abs(c["origin"][0] - peer["origin"][0]) <= radius
                        and abs(c["origin"][1] - peer["origin"][1]) <= radius
                        and s.rank(peer) > s.rank(c)
                        for peer in ordered
                    )
                ]
                self.assertEqual(observed, expected)
                self.assertLessEqual(knobs["peak_pending"], 10 * (radius + 1))

    def test_stock_scope_includes_last_complete_window(self):
        def eligible(x, y):
            return s.in_scope(candidate(x, y, 1))

        self.assertEqual(
            [
                eligible(63, 48),
                eligible(64, 47),
                eligible(64, 48),
                eligible(312, 224),
                eligible(313, 224),
                eligible(312, 225),
            ],
            [False, False, True, True, False, False],
        )
        self.assertEqual(sum((w - 31) * (h - 31) for _, _, w, h in s.STOCK), 113842)

    def test_admission_policy_and_merge_timing(self):
        low, near, high, other = [
            candidate(x, 50, v) for x, v in ((70, 1), (71, 9), (72, 8), (200, 5))
        ]
        raw = [low, near, other]
        policy = s.Policy(radius=0, capacity=2, scope="full")
        online = s.select([*raw, high], policy)
        late = s.select([*raw, high], replace(policy, merge="late"))
        self.assertEqual([q["scores"][1] for q in online["selected"]], [9, 5])
        self.assertEqual(len(late["rows"]), 1)
        self.assertEqual(late["counts"]["evicted"], 1)
        top, stats = s.compress(
            iter([low, near, high, other]), replace(policy, merge="none")
        )
        rev, _ = s.compress(
            iter([other, high, near, low]), replace(policy, merge="none")
        )
        self.assertEqual(top, rev)
        self.assertEqual(stats["active_max"], 2)
        first, counts = s.compress(
            iter([low, near, high, other]),
            replace(policy, merge="none", admission="first"),
        )
        self.assertEqual([g.anchor for g in first], [near, low])
        self.assertEqual(counts["rejected"], 2)

    def test_online_association_depends_on_scale_order(self):
        rows = [
            candidate(30, 30, v, level=i, center=(cx, 100))
            for i, (cx, v) in enumerate(((120, 1), (133, 2), (148, 3)))
        ]
        self.assertGreaterEqual(s.a.d.iou(rows[0]["box"], rows[1]["box"]), s.OVERLAP)
        self.assertGreaterEqual(s.a.d.iou(rows[1]["box"], rows[2]["box"]), s.OVERLAP)
        self.assertLess(s.a.d.iou(rows[0]["box"], rows[2]["box"]), s.OVERLAP)
        forward, stats = s.compress(iter(rows), s.Policy())
        reverse, _ = s.compress(iter(rows[::-1]), s.Policy())
        self.assertEqual([g.members for g in forward], [3])
        self.assertEqual([g.members for g in reverse], [2, 1])
        self.assertEqual(stats["active_max"], 1)

    def test_finalize_only_when_no_future_scale_can_overlap(self):
        radii = s.short.RADII
        self.assertTrue(
            all(
                (radii[i] / radii[j]) ** 2 < s.OVERLAP
                for i in range(10)
                for j in range(i + s.MERGE_GAP + 1, 10)
            )
        )
        rows = [
            candidate(1, 1, i + 1, level=i, center=(204, 152)) for i in (0, 3, 6, 9)
        ]
        bounded, stats = s.compress(
            iter(rows), s.Policy(capacity=1, finalize=True, order="small-first")
        )
        unbounded, _ = s.compress(iter(rows), s.Policy())
        self.assertEqual(bounded, unbounded)
        self.assertEqual((stats["active_max"], stats["finalized_max"]), (1, 3))
        self.assertEqual(stats["simultaneous_max"], 4)

    def test_centered_fixture_saturates_the_stock_candidate_cache(self):
        from tools import af_shortlist_bench as b

        case = (
            Path(__file__).resolve().parents[1]
            / "docs/research/af-mode0-stream-case.json"
        )
        fixture = json.loads(case.read_bytes())
        raw = s.saved.candidates({"items": fixture["raw"]})
        online = s.select(raw)
        self.assertEqual(
            [
                online["counts"][k]
                for k in ("eligible", "peaks", "active_max", "evicted", "rejected")
            ],
            [157, 51, 16, 4, 3],
        )
        late = s.select(raw, s.Policy(merge="late"))
        self.assertEqual(
            [b.measure(p["selected"], fixture["refs"])["hits"] for p in (online, late)],
            [8, 1],
        )

    def test_previous_photo_fixture_uses_stock_grid_and_caps(self):
        p = (
            Path(__file__).resolve().parents[1]
            / "docs/research/af-mode0-shortlist-case.json"
        )
        raw = s.saved.candidates({"items": json.loads(p.read_bytes())["raw"]})
        stock = s.select(raw)
        full = s.select(raw, s.Policy(scope="full"))
        self.assertEqual(stock, s.select(raw[::-1]))
        self.assertEqual(stock["counts"]["eligible"], 83)
        self.assertEqual(stock["counts"]["peaks"], 26)
        self.assertEqual(len(stock["rows"]), 6)
        self.assertEqual(len(full["rows"]), 10)
        self.assertIsNone(stock["hardware_candidates"])


@unittest.skipUnless(
    os.getenv("XH1_FACE_IMAGE") and os.getenv("XH1_DAT"),
    "needs verified SD and DAT images",
)
class OriginalRegisters(unittest.TestCase):
    def test_profile_controls_and_result_boundary(self):
        from tools import af_stream_replay as r

        report = r.audit(
            Path(os.environ["XH1_FACE_IMAGE"]), Path(os.environ["XH1_DAT"])
        )
        standard = report["profiles"]["4"]
        self.assertEqual(standard["settings"]["0x8501"], 3)
        self.assertEqual(standard["settings"]["0x8513"], 0x55)
        self.assertEqual(
            standard["grid_at_start"][0],
            [64, 48, 280, 208, 156, 124, 256, 16384, 12288],
        )
        self.assertEqual(
            report["profiles"]["full"]["grid_at_start"][0][:4], [0, 0, 408, 305]
        )
        self.assertEqual(standard["decoded"][8], 77)
        self.assertEqual(report["recovery"]["words"], 354)
        self.assertEqual(report["recovery"]["cpu_result_accesses"], 0)
