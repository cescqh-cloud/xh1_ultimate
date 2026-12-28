"""Tests for the offline mode-0 shortlist, with optional 2.15 VM checks."""

import os
import unittest
from copy import deepcopy
from pathlib import Path

try:
    from tools import af_shortlist as short
    from tools import af_shortlist_bench as bench
except ModuleNotFoundError as exc:
    if exc.name not in {"numpy", "cv2"} or os.getenv("XH1_MODE0"):
        raise
    raise unittest.SkipTest("needs numpy and opencv") from exc


def cell(x, y=20, level=0, quality=90, pair=1):
    d = 2 * short.RADII[level]
    box = [
        round(v * z / (128 * base), 3)
        for v, z, base in zip([128 * x, 128 * y, d, d], [640, 480] * 2, [408, 305] * 2)
    ]
    return {
        "pair": pair,
        "mirrored": False,
        "scale": level,
        "origin": [x, y],
        "scores": [0, quality, 12],
        "box": box,
    }


class Shortlist(unittest.TestCase):
    def test_example_without_model_or_labels(self):
        import json

        src = (
            Path(__file__).resolve().parents[1]
            / "docs/research/af-mode0-shortlist-case.json"
        )
        sample = json.loads(src.read_bytes())
        result = bench.example(sample)
        self.assertEqual(
            [
                result[k]
                for k in (
                    "candidate_count",
                    "outside_grid",
                    "groups_before_limit",
                    "discarded_by_limit",
                )
            ],
            [265, 2, 18, 8],
        )
        self.assertEqual(
            [r[0] >> 16 for r in result["rows"]],
            [31, 28, 22, 20, 17, 16, 14, 13, 13, 12],
        )
        self.assertEqual(bench.example({"raw": sample["raw"][::-1]}), result)
        self.assertEqual(bench.measure(result["selected"], sample["refs"])["hits"], 10)

    def test_reject_conflicts_and_two_stage_compression(self):
        raw = [cell(11, 11, 1, 99), cell(12, 11, 1, 98), cell(16, 16), cell(17, 16)]
        with self.assertRaises(ValueError):
            short.select(raw + [cell(11, 11, 1, 91)])
        cells = short.a.attach_support(raw)
        groups = short.groups(cells)
        self.assertEqual(groups[0]["same_level"], 2)
        variants = dict(bench.variants(cells, groups))
        self.assertEqual(
            [len(variants[k]) for k in ("supported", "per_level", "two_stage")],
            [4, 2, 1],
        )

    def test_separate_ranking_from_encoded_score(self):
        raw = [cell(j, 20, quality=110) for j in range(3)] + [
            cell(90 + j) for j in range(6)
        ]
        self.assertEqual(short.select(raw)["rows"][0][0] >> 16, 6)
        ordered = short.select(raw, quality_order=True)
        self.assertEqual([m >> 16 for m, _, _ in ordered["rows"]], [3, 6])
        self.assertEqual(ordered["rows"][0][1], 0)
        self.assertEqual(ordered["order_trial"], "quality")

    def test_per_level_limits(self):
        raw = [cell(x, level=i) for x in range(20) for i in (0, 1)]
        limited = bench.limit_per_level(raw, 16)
        self.assertEqual(len(limited), 32)
        self.assertEqual(limited, raw[:32])

    def test_empty_duplicate_and_vote_definition(self):
        self.assertEqual(short.select([])["rows"], [])
        c = cell(12)
        self.assertEqual(short.select([c] * 11)["rows"], [])
        rows = [c, cell(13), cell(12, pair=3)]
        result = short.select(rows)
        self.assertEqual(result["selected"][0]["support"], 3)
        self.assertEqual(result["rows"], [[2 << 16, 12 * 128, 20 * 128]])
        self.assertIsNone(result["hardware_candidates"])

    def test_decimate_after_grouping_and_consistent_codes(self):
        raw = [
            cell(60 * (i % 6) + j, 60 * (i // 6), quality=100 - i)
            for i in range(12)
            for j in range(5 if i == 11 else 3)
        ]
        saved = deepcopy(raw)
        result = short.select(raw)
        self.assertEqual(result, short.select(raw[::-1]))
        self.assertEqual(raw, saved)
        self.assertEqual(result["groups_before_limit"], 12)
        self.assertEqual(len(result["rows"]), 10)
        self.assertEqual(result["rows"][0], [5 << 16, 300 * 128, 60 * 128])
        self.assertEqual(short.select(raw, "long")["rows"][0], [100 << 16, 0, 0])
        self.assertEqual(short.select(raw, "short")["rows"][0][0] >> 16, 12)
        self.assertTrue(
            all(c["box"] in [q["box"] for q in raw] for c in result["selected"])
        )
        self.assertEqual(
            short.select([dict(c, ref=[0] * 4, support=99) for c in raw]), result
        )

    def test_alternate_scale_and_edge(self):
        raw = [cell(11, 11, 1, 99), cell(12, 11, 1, 98), cell(16, 16), cell(17, 16)]
        out = short.select(raw)
        self.assertEqual(out["groups_before_limit"], 1)
        self.assertEqual(out["rows"][0][0] & 15, 0)
        self.assertEqual(out["groups"][0]["anchor"]["scale"], 1)
        self.assertEqual(out["rows"][0][0] >> 16, 4)
        self.assertEqual(short.select([cell(377)])["outside_grid"], 1)
        self.assertEqual(short.pack(cell(376, 273), 65535), [0xFFFF0000, 48128, 34944])
        for score in (-1, 65536, 1.5):
            with self.assertRaises(ValueError):
                short.pack(cell(20), score)
        for bad in (
            dict(cell(8), scale=10),
            dict(cell(8), box=[0, 0, 12, 13]),
            dict(cell(8), pair=2),
        ):
            with self.assertRaises(ValueError):
                short.select([bad])

    def test_voting_saturation_and_match_accounting(self):
        raw = [cell(x, y) for y in range(20, 26) for x in range(20, 26)]
        self.assertEqual(short.select(raw)["rows"][0][0] >> 16, 36)
        self.assertEqual(short.select(raw, "votes31")["rows"][0][0] >> 16, 31)
        left, right = cell(0), cell(300)
        result = bench.measure([left] * 10 + [right], [left["box"], right["box"]])
        self.assertEqual(
            (result["before_hits"], result["hits"], result["duplicates"]), (2, 1, 9)
        )
        self.assertEqual(result["capacity_loss"], 1)


@unittest.skipUnless(
    os.getenv("XH1_FACE_IMAGE") and os.getenv("XH1_DAT"),
    "needs verified SD image and DAT",
)
class OriginalCPU(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from tools import af_shortlist_replay as replay

        cls.report = replay.audit(
            Path(os.environ["XH1_FACE_IMAGE"]), Path(os.environ["XH1_DAT"])
        )

    def test_clamp_and_no_promotion(self):
        result = self.report["bank"]
        self.assertEqual(result["addresses_per_word"], 16)
        self.assertEqual(result["eleventh_last"], list(range(1, 11)))
        self.assertEqual(result["eleventh_first"][0], 65535)
        self.assertEqual(result["shadow_only"], list(range(1, 11)))
        self.assertEqual(result["reads"]["33"], 3)

    def test_score_and_prior(self):
        probes = self.report["prior"]
        self.assertEqual(probes["empty"]["after"], [7])
        self.assertEqual(probes["inside"]["after"], [9, 62])
        self.assertEqual(probes["edge"]["after"], [41])
        self.assertEqual(probes["changed_empty"]["after"], [3])
        self.assertEqual(probes["changed_inside"]["after"], [17, 62])
        self.assertEqual(self.report["score"]["65535"], [32767, 21844, 16383])
        self.assertEqual(self.report["descriptor"]["32"]["pending"], 0)
        self.assertEqual(self.report["descriptor"]["1"]["ordinary"], list(range(10)))
