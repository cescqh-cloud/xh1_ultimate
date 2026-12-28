"""Compare bounded mode-0 selection on the saved real-photo window sets."""

from __future__ import annotations

import argparse
import gzip
import json
from collections import defaultdict
from dataclasses import replace
from pathlib import Path

import cv2
import numpy as np

if __package__:
    from . import af_shortlist_bench as b
    from . import af_stream_select as s
else:
    import af_shortlist_bench as b
    import af_stream_select as s

PRIMARY = s.Policy()
CORE = {
    "online16": PRIMARY,
    "online16_ascending": replace(PRIMARY, order="small-first"),
    "online32": replace(PRIMARY, capacity=32),
    "finalize6_plus10": replace(PRIMARY, capacity=6, finalize=True),
    "finalize22_plus10": replace(PRIMARY, capacity=22, finalize=True),
    "no_peak": replace(PRIMARY, radius=0),
    "peak5": replace(PRIMARY, radius=2),
    "peak9": replace(PRIMARY, radius=4),
    "full_online16": replace(PRIMARY, scope="full"),
    "full_online32": replace(PRIMARY, scope="full", capacity=32),
}
DENSE = dict(
    CORE,
    online10=replace(PRIMARY, capacity=10),
    online24=replace(PRIMARY, capacity=24),
    online64=replace(PRIMARY, capacity=64),
    online16_first=replace(PRIMARY, admission="first"),
    online16_first_ascending=replace(PRIMARY, admission="first", order="small-first"),
    plain16=replace(PRIMARY, merge="none"),
    late16=replace(PRIMARY, merge="late"),
    late32=replace(PRIMARY, merge="late", capacity=32),
    full_late32=replace(PRIMARY, scope="full", merge="late", capacity=32),
    full_no_peak=replace(PRIMARY, scope="full", radius=0),
    full_online16_ascending=replace(PRIMARY, scope="full", order="small-first"),
    finalize6_ascending=replace(
        PRIMARY, capacity=6, finalize=True, order="small-first"
    ),
    full_finalize6_plus10=replace(PRIMARY, scope="full", capacity=6, finalize=True),
    full_finalize22_plus10=replace(PRIMARY, scope="full", capacity=22, finalize=True),
)


def centered(net, archive):
    """Place small faces inside the stock search region to stress its cache."""
    tiles = []
    side = 80
    for person, session, tilt, pan, name, target, src in b.old.source.pictures(archive):
        if person < 6 or tilt or pan:
            continue
        im = cv2.imdecode(
            np.frombuffer(src, np.uint8),
            cv2.IMREAD_GRAYSCALE | cv2.IMREAD_IGNORE_ORIENTATION,
        )
        cx, cy, w, h = target
        # Pad for a 160 square centered on the annotation. Only the scene
        # generator and evaluator use it.
        padded = np.pad(im, ((side, side), (side, side)), constant_values=96)
        square = padded[cy : cy + 2 * side, cx : cx + 2 * side]
        if square.shape != (2 * side, 2 * side):
            raise ValueError("unexpected centered crop")
        tile = cv2.resize(square, (side, side), interpolation=cv2.INTER_AREA)
        tiles.append((session, person, name, w / 2, h / 2, tile))
    tiles.sort(key=lambda t: t[:2])
    if len(tiles) != 20:
        raise ValueError("expected 20 head-on source photos")
    scanner = s.a.Scanner(net)
    for nw, nh in ((5, 2), (4, 4), (5, 4)):
        for shift in range(20):
            image = np.full((480, 640), 96, np.uint8)
            refs = []
            names = []
            for i in range(nw * nh):
                _, _, name, w, h, tile = tiles[(shift + i) % 20]
                x = (640 - nw * side) // 2 + (i % nw) * side
                y = (480 - nh * side) // 2 + (i // nw) * side
                image[y : y + side, x : x + side] = tile
                refs.append([x + (side - w) / 2, y + (side - h) / 2, w, h])
                names.append(name)
            result = s.a.search(scanner, image)
            yield {
                "grid": [nw, nh],
                "shift": shift,
                "refs": refs,
                "sources": names,
                "luma_sha256": result["luma_sha256"],
                "model": result["model"],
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
                    for c in result["candidates"]
                ],
            }


def comparison(raw, refs, policies=DENSE):
    phases = {}
    for scope in ("full", "stock"):
        cells, counts = s.prepare(raw, scope)
        ceiling = b.measure(cells, refs)["before_hits"]
        phases[scope] = (cells, counts, ceiling)

    def peaks_for(scope, order, radius):
        key = (scope, order, radius)
        if key not in peaksets:
            cells, _, _ = phases[scope]
            stats = {}
            peaks = list(s.local_peaks(s.raster(cells, order), radius, stats))
            peaksets[key] = (
                peaks,
                {"ceiling": b.measure(peaks, refs)["before_hits"], **stats},
            )
        return peaksets[key]

    outcome = {}
    selected = {}
    peaksets = {}
    for scope, (cells, _, _) in phases.items():
        groups = s.short.groups(s.a.attach_support(cells))
        for code, ranked in (
            ("quality", groups),
            ("votes", s.short.ranked(groups, "votes")),
        ):
            label = f"{scope}_batch_{code}"
            before = [g["primary"] for g in ranked]
            outcome[label] = b.measure(before, refs)
            selected[label] = before[: s.LIMIT]

    rows = []
    for label, policy in policies.items():
        peaks, trace = peaks_for(policy.scope, policy.order, policy.radius)
        groups, counters = s.compress(iter(peaks), policy)
        items = [g.primary for g in groups]
        outcome[label] = {**b.measure(items, refs), **trace, **counters}
        selected[label] = items[: s.LIMIT]
        if label == "online16":
            for minimum in (2, 3):
                filtered = [g.primary for g in groups if g.members >= minimum]
                outcome[f"min_peaks{minimum}"] = b.measure(filtered, refs)
            rows = [
                s.short.pack(g.primary, g.anchor["scores"][1])
                for g in groups[: s.LIMIT]
            ]

    full_phases = {
        "raw": len(raw),
        "frames": 1,
        "targets": len(refs),
        "capacity": min(10, len(refs)),
    }
    for scope, (cells, counts, ceiling) in phases.items():
        full_phases[scope] = {"eligible": len(cells), "ceiling": ceiling, **counts}
    for level in range(10):
        full_phases[f"level{level}"] = {
            scope: sum(c["scale"] == level for c in cells)
            for scope, (cells, _, _) in phases.items()
        }

    deltas = {}
    for other in (
        "online16_ascending",
        "full_online16",
        "online32",
        "no_peak",
        "finalize6_plus10",
        "stock_batch_quality",
        "full_batch_quality",
        "full_online16_ascending",
        "online16_first_ascending",
    ):
        if other not in selected:
            continue
        ref = (
            "full_online16"
            if other == "full_online16_ascending"
            else (
                "online16_first" if other == "online16_first_ascending" else "online16"
            )
        )
        a, bx = ([tuple(c["box"]) for c in selected[key]] for key in (ref, other))
        diff = outcome[other]["hits"] - outcome[ref]["hits"]
        deltas[other] = {
            "order_diff": int(a != bx),
            "set_diff": int(set(a) != set(bx)),
            "gained_frames": int(diff > 0),
            "lost_frames": int(diff < 0),
            "net_hits": diff,
        }
    if "online16_ascending" in policies:
        forward, _ = peaks_for("stock", "large-first", 1)
        backward, _ = peaks_for("stock", "small-first", 1)
        if s.raster(forward, "small-first") != backward:
            raise AssertionError("scale order changed the local peak set")
    return {**full_phases, "deltas": deltas, "checks": outcome, "rows": rows}


def sum_records(target, data):
    for k, v in data.items():
        if isinstance(v, dict):
            sum_records(target.setdefault(k, {}), v)
        elif isinstance(v, int):
            if k.endswith("_max") or k == "peak_pending":
                target[k] = max(target.get(k, 0), v)
            else:
                target[k] = target.get(k, 0) + v


def evaluate(windows, straight, turned, audits=None, centered_cases=None):
    result = defaultdict(dict)

    def accumulate(raw, refs, buckets, *, dense=False):
        item = comparison(raw, refs, DENSE if dense else CORE)
        for label in buckets:
            sum_records(result[label], item)
        return item

    dense = {}
    sets = [("upright", straight), ("turned", turned)]
    if centered_cases:
        sets.append(("centered", centered_cases))
    for name, path in sets:
        rows = []
        for q in json.loads(path.read_bytes()):
            n = len(q["refs"])
            raw = b.old.candidates({"items": q["raw"]})
            item = accumulate(raw, q["refs"], [name, f"{name}_{n}"], dense=True)
            trial = s.select(raw)
            if (
                trial["rows"] != item["rows"]
                or len(trial["selected"]) != item["checks"]["online16"]["outputs"]
            ):
                raise AssertionError("selector and benchmark differ")
            rows.append(
                {
                    "grid": q["grid"],
                    "shift": q["shift"],
                    "luma_sha256": q["luma_sha256"],
                    **item,
                }
            )
        dense[name] = rows

    with gzip.open(windows, "rt", encoding="utf8") as data:
        for q in map(json.loads, data):
            if q["id"] < 6:
                continue
            labels = ["rotated" if q["roll"] else "natural"]
            if not q["roll"] and not q["tilt"] and abs(q["pan"]) >= 45:
                labels.append("profile")
            accumulate(b.old.candidates(q), [q["ref"]], labels)
    scenes = {}
    if audits:
        for name, q in json.loads(audits.read_bytes())["checks"]["scenes"].items():
            scenes[name] = accumulate(
                q["report"]["candidates"], q["references"], ["scenes"]
            )
    inputs = [windows, *(p for _, p in sets)] + ([audits] if audits else [])
    return {
        "inputs": {p.name: s.a.d.stock.sha(p.read_bytes()) for p in inputs},
        "totals": result,
        "dense": dense,
        "scenes": scenes,
        "positions_per_path": {
            scope: sum((w - 31) * (h - 31) for w, h in dims)
            for scope, dims in (
                ("full", s.a.d.SIZES[:10]),
                ("stock", [r[2:] for r in s.STOCK]),
            )
        },
        "policies": {k: vars(v) for k, v in DENSE.items()},
        "hardware_candidates": None,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("compare")
    p.add_argument("windows", type=Path)
    p.add_argument("upright", type=Path)
    p.add_argument("turned", type=Path)
    p.add_argument("--centered", type=Path)
    p.add_argument("--audit", type=Path)
    prepare = sub.add_parser("prepare")
    prepare.add_argument("model", type=Path)
    prepare.add_argument("archive", type=Path)
    prepare.add_argument("--boot", type=Path)
    args = parser.parse_args()
    if args.command == "prepare":
        net = s.a.d.load(args.model, args.boot)
        print(
            json.dumps(
                list(centered(net, args.archive)), sort_keys=True, separators=(",", ":")
            )
        )
    else:
        report = evaluate(
            args.windows, args.upright, args.turned, args.audit, args.centered
        )
        print(json.dumps(report, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
