"""Build deterministic stress inputs and compare cuts on identical raw windows.

Pointing'04 data credit and limitations are in docs/research/af-mode0-shortlist.md.
Image labels are read by the evaluator only. No faces or pixels are exported.
"""

from __future__ import annotations

import argparse
import gzip
import json
from collections import Counter, defaultdict
from pathlib import Path

import cv2
import numpy as np

if __package__:
    from . import af_box_bench as old
    from . import af_shortlist as short
else:
    import af_box_bench as old
    import af_shortlist as short

a = short.a
GRIDS = ((3, 2), (5, 2), (4, 3), (4, 4), (5, 4))


def crowd(scanner, archive, oblique=False):
    pans = (-60, -45, -30, -15, 15, 30, 45, 60) if oblique else (0,)
    inputs = {}
    left, top, size = (24, -12, 312) if oblique else (64, 0, 240)
    for n, session, tilt, pan, name, target, src in old.source.pictures(archive):
        if n >= 6 and tilt == 0 and pan in pans:
            im = cv2.imdecode(
                np.frombuffer(src, np.uint8),
                cv2.IMREAD_GRAYSCALE | cv2.IMREAD_IGNORE_ORIENTATION,
            )
            square = im[:size, left : left + size]
            if top < 0:
                square = np.pad(square, ((-top, -top), (0, 0)), constant_values=96)
            inputs[((session - 1) * 10 + n - 6, pan)] = (name, target, square)
    if len(inputs) != 20 * len(pans):
        raise ValueError("unexpected photo count")
    for nx, ny in GRIDS:
        side = min(640 // nx, 480 // ny)
        for shift in range(20):
            frame = np.full((480, 640), 96, np.uint8)
            ids = []
            refs = []
            for j in range(nx * ny):
                index = (j + shift) % 20
                pan = pans[(index + shift) % len(pans)]
                name, (cx, cy, w, h), img = inputs[(index, pan)]
                x = (640 - side * nx) // 2 + (j % nx) * side
                y = (480 - side * ny) // 2 + (j // nx) * side
                frame[y : y + side, x : x + side] = cv2.resize(
                    img, (side, side), interpolation=cv2.INTER_AREA
                )
                ids.append(name)
                r = side / size
                refs.append(
                    [
                        x + (cx - left - w / 2) * r,
                        y + (cy - top - h / 2) * r,
                        w * r,
                        h * r,
                    ]
                )
            trial = a.search(scanner, frame)
            yield {
                "grid": [nx, ny],
                "shift": shift,
                "sources": ids,
                "refs": refs,
                "luma_sha256": trial["luma_sha256"],
                "model": trial["model"],
                "raw": [
                    [
                        c["pair"],
                        int(c["mirrored"]),
                        c["scale"],
                        *c["origin"],
                        *c["scores"],
                        *c["minimum_margins"],
                        *c["box"],
                    ]
                    for c in trial["candidates"]
                ],
            }


def example(record, code="votes", *, quality_order=False):
    return short.select(
        old.candidates({"items": record["raw"]}), code, quality_order=quality_order
    )


def limit_per_level(ordered, limit):
    counts = Counter()
    kept = []
    for c in ordered:
        if counts[c["scale"]] < limit:
            counts[c["scale"]] += 1
            kept.append(c)
    return kept


def variants(cells, clusters):
    by_score = sorted(cells, key=short.s.confidence, reverse=True)
    yield "scan", sorted(cells, key=lambda c: (-c["scale"], *reversed(c["origin"])))
    yield "raw_quality", by_score
    for name, limited in (
        ("early_cut", by_score[: short.LIMIT]),
        ("raw16", by_score[:16]),
        ("per_level16", limit_per_level(by_score, 16)),
    ):
        early = short.s.representatives(short.s.partitions(a.attach_support(limited)))
        yield name, [g["primary"] for g in early]
    yield "supported", [c for c in by_score if c["support"] >= 3]
    peaks = a.separate_scales(cells)
    yield "per_level", peaks
    # Deliberately keep the original vote field and eligibility. Only the
    # set of boxes surviving the first within-level pass changes here.
    for name, retained in (
        ("two_stage", peaks),
        ("peaks16", limit_per_level(peaks, 16)),
    ):
        two_stage = short.s.representatives(short.s.partitions(retained))
        yield name, [g["primary"] for g in two_stage]
    yield "vote_anchor", [g["anchor"] for g in short.ranked(clusters, "votes")]
    for key, func in (
        ("same_level", lambda g: g["same_level"]),
        ("support", lambda g: g["anchor"]["support"]),
        ("members", lambda g: g["count"]),
    ):
        yield key, [g["primary"] for g in sorted(clusters, key=func, reverse=True)]
    yield "anchor", [g["anchor"] for g in clusters]
    yield "quality", [g["primary"] for g in clusters]
    for code in short.CODES:
        yield code, [g["primary"] for g in short.ranked(clusters, code)]
    for threshold in (7, 9, 11):
        yield (
            f"cut{threshold}",
            [
                g["primary"]
                for g in short.ranked(clusters, "votes")
                if g["codes"]["votes"] >= threshold
            ],
        )


def measure(items, refs):
    # Maximum one-to-one matching, including when two targets overlap.
    owner = {}

    def assign(i, seen):
        for t in edges[i]:
            if t not in seen:
                seen.add(t)
                if t not in owner or assign(owner[t], seen):
                    owner[t] = i
                    return True
        return False

    edges = []
    limit = min(len(items), short.LIMIT)
    hits = far = matching = 0
    for i, c in enumerate(items):
        overlaps = [a.d.iou(c["box"], ref) for ref in refs]
        edges.append([j for j, v in enumerate(overlaps) if v >= 0.5])
        if i < limit:
            matching += bool(edges[-1])
            far += max(overlaps, default=0) < 0.2
        assign(i, set())
        if i + 1 == limit:
            hits = len(owner)
    return {
        "before": len(items),
        "over10": int(len(items) > short.LIMIT),
        "outputs": limit,
        "before_hits": len(owner),
        "hits": hits,
        "first": int(bool(edges and edges[0])),
        "duplicates": matching - hits,
        "unmatched": limit - matching,
        "far": far,
        "capacity_loss": len(owner) - hits,
        "ranking_loss": min(short.LIMIT, len(owner)) - hits,
    }


def run(windows, mosaics, audit=None):
    totals = defaultdict(lambda: defaultdict(Counter))
    frames = defaultdict(Counter)
    dense = []

    def evaluate(raw, refs, buckets):
        rows, outside = short.canonical(raw)
        cells = a.attach_support(rows)
        groups = short.groups(cells)
        metrics = {k: measure(v, refs) for k, v in variants(cells, groups)}
        cap = min(len(refs), short.LIMIT)
        raw_hits = metrics["raw_quality"]["before_hits"]
        counts = {
            "frames": 1,
            "targets": len(refs),
            "capacity": cap,
            "raw": len(raw),
            "raw_over10": int(len(raw) > 10),
            "outside": outside,
            "raw_ceiling": min(cap, raw_hits),
            "supported": sum(c["support"] >= 3 for c in cells),
            "groups": len(groups),
            "saturated": sum(g["codes"]["votes"] > 31 for g in groups),
        }
        for bucket in buckets:
            frames[bucket].update(counts)
            for k, item in metrics.items():
                totals[bucket][k].update(item)
        return metrics

    with gzip.open(windows, "rt", encoding="utf8") as stream:
        for q in map(json.loads, stream):
            if q["id"] < 6:
                continue
            buckets = ["rotated"] if q["roll"] else ["natural"]
            if not q["roll"] and not q["tilt"] and abs(q["pan"]) >= 45:
                buckets.append("profile")
            evaluate(old.candidates(q), [q["ref"]], buckets)

    for q in json.loads(mosaics.read_bytes()):
        raw = old.candidates({"items": q["raw"]})
        n = len(q["refs"])
        metrics = evaluate(raw, q["refs"], ["crowd", f"n{n}"])
        trial = short.select(raw)
        check = measure(trial["selected"], q["refs"])
        if (
            check["hits"] != metrics["votes"]["hits"]
            or len(trial["rows"]) != metrics["votes"]["outputs"]
        ):
            raise AssertionError("CLI and benchmark diverged")
        dense.append(
            {
                "targets": n,
                "shift": q["shift"],
                "raw": len(raw),
                "luma_sha256": q["luma_sha256"],
                "rows": trial["rows"],
                "groups": trial["groups_before_limit"],
                "metrics": metrics,
            }
        )
    scenes = {}
    if audit:
        for name, row in json.loads(audit.read_bytes())["checks"]["scenes"].items():
            scenes[name] = evaluate(
                row["report"]["candidates"], row["references"], ["scenes"]
            )
    files = [windows, mosaics] + ([audit] if audit else [])
    return {
        "frames": frames,
        "totals": totals,
        "dense": dense,
        "scenes": scenes,
        "inputs": {p.name: a.d.stock.sha(p.read_bytes()) for p in files},
        "hardware_candidates": None,
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="mode", required=True)
    build = sub.add_parser("crowd")
    build.add_argument("model", type=Path)
    build.add_argument("archive", type=Path)
    build.add_argument("--boot", type=Path)
    build.add_argument("--oblique", action="store_true")
    sample = sub.add_parser("show")
    sample.add_argument("case", type=Path)
    sample.add_argument("--score", choices=short.CODES, default="votes")
    sample.add_argument("--quality-order", action="store_true")
    test = sub.add_parser("test")
    test.add_argument("windows", type=Path)
    test.add_argument("mosaics", type=Path)
    test.add_argument("--audit", type=Path)
    args = p.parse_args()
    if args.mode == "show":
        print(
            json.dumps(
                example(
                    json.loads(args.case.read_bytes()),
                    args.score,
                    quality_order=args.quality_order,
                ),
                indent=2,
            )
        )
    elif args.mode == "crowd":
        net = a.d.load(args.model, args.boot)
        print(
            json.dumps(
                list(crowd(a.Scanner(net), args.archive, args.oblique)),
                sort_keys=True,
                separators=(",", ":"),
            )
        )
    else:
        print(
            json.dumps(
                run(args.windows, args.mosaics, args.audit), indent=2, sort_keys=True
            )
        )


if __name__ == "__main__":
    main()
