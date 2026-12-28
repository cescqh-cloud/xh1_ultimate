"""Compress nine-route mode-0 windows into at most ten experimental CPU records.

No hardware detections are used. The anchor supplies the ranking evidence,
while the previously calibrated representative supplies geometry only.
"""

from __future__ import annotations

import argparse
import json
import math
import subprocess
from pathlib import Path

if __package__:
    from . import af_box_select as s
else:
    import af_box_select as s

a = s.a
RADII = (2048, 2690, 3313, 4160, 5338, 6646, 8384, 10635, 13312, 16832)
LIMIT = 10
CODES = ("votes", "votes31", "long", "short")


def pack(c, score):
    """Reverse the host projection into a test triple. Pose and roll stay 0."""
    i = c["scale"]
    if type(i) is not int or not 0 <= i < len(RADII):
        raise ValueError("unknown level")
    if type(score) is not int or not 0 <= score <= 65535:
        raise ValueError("expected a 16-bit unsigned score")
    x, y, w, h = c["box"]
    d = 2 * RADII[i]
    if not all(math.isfinite(v) for v in (x, y, w, h)) or (
        abs(w - d * 640 / (408 * 128)) > 0.001 or abs(h - d * 480 / (305 * 128)) > 0.001
    ):
        raise ValueError("expected an original projected window")
    u, v = round(x * 408 * 128 / 640), round(y * 305 * 128 / 480)
    if not (0 <= u <= 408 * 128 - d and 0 <= v <= 305 * 128 - d):
        return None
    return [score << 16 | i, u, v]


def canonical(raw):
    """Resolve exact duplicates, reject conflicting copies, drop off-grid boxes."""
    unique = {}
    outside = 0
    for row in raw:
        c = {
            k: row[k] for k in ("pair", "mirrored", "scale", "origin", "scores", "box")
        }
        if c["pair"] not in a.PAIRS or (c["pair"] == 1 and c["mirrored"]):
            raise ValueError("expected nine-route candidates")
        if pack(c, 0) is None:
            outside += 1
            continue
        x, y = c["origin"]
        key = (c["mirrored"], c["pair"], c["scale"], y, x)
        if unique.setdefault(key, c) != c:
            raise ValueError("conflicting scores or boxes at one route and origin")
    # Match the scanner traversal for ties, even when the input was shuffled.
    return [unique[k] for k in sorted(unique)], outside


def groups(cells):
    result = s.representatives(s.partitions(cells))
    for g in result:
        anchor = g["anchor"]
        sites = set()
        for c in cells:
            if a.d.iou(anchor["box"], c["box"]) >= 0.5:
                level, x, y = pack(c, 0)
                sites.add((level, x, y))
        g["same_level"] = sum(level == anchor["scale"] for level, _, _ in sites)
        long, short = anchor["scores"][1:]
        g["codes"] = {
            "votes": len(sites),
            "votes31": min(31, len(sites)),
            "long": long,
            "short": short,
        }
    return result


def ranked(groups, code):
    if code not in CODES:
        raise ValueError("unknown confidence trial")
    # Stable ties retain the normalized quality order from partitions.
    return sorted(groups, key=lambda g: g["codes"][code], reverse=True)


def select(raw, code="votes", *, quality_order=False):
    rows, outside = canonical(raw)
    cells = a.attach_support(rows)
    if code not in CODES:
        raise ValueError("unknown confidence trial")
    clusters = groups(cells)
    ordered = clusters if quality_order else ranked(clusters, code)
    chosen = ordered[:LIMIT]
    return {
        "candidate_count": len(raw),
        "outside_grid": outside,
        "duplicates_removed": len(raw) - outside - len(rows),
        "supported": sum(c["support"] >= 3 for c in cells),
        "groups_before_limit": len(ordered),
        "discarded_by_limit": len(ordered) - len(chosen),
        "score_trial": code,
        "order_trial": "quality" if quality_order else code,
        "groups": chosen,
        "selected": [g["primary"] for g in chosen],
        "rows": [pack(g["primary"], g["codes"][code]) for g in chosen],
        "hardware_candidates": None,
        "note": "Host simulation. Scores use the anchor, boxes use the supported representative. Pose and roll codes are placeholders. Rows are inputs for offline replay only.",
    }


def search(net, frame, *, native=True, code="votes", quality_order=False):
    if tuple(net.radii) != RADII:
        raise ValueError("unexpected radii")
    result = a.search(a.Scanner(net, native), frame)
    output = select(result["candidates"], code, quality_order=quality_order)
    output.update({k: result[k] for k in ("model", "space", "luma_sha256")})
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", type=Path, help="2.15 DAT or mode0.bin")
    parser.add_argument("photo", type=Path)
    parser.add_argument("--boot", type=Path, help="full SD image when using mode0.bin")
    parser.add_argument("--numpy", action="store_true")
    parser.add_argument("--score", choices=CODES, default="votes")
    parser.add_argument(
        "--quality-order",
        action="store_true",
        help="rank by normalized anchor scores independently of the encoded word",
    )
    args = parser.parse_args()
    try:
        net = a.d.load(args.model, args.boot)
        frame, rect, size = a.d.fit(args.photo)
        result = search(
            net,
            frame,
            native=not args.numpy,
            code=args.score,
            quality_order=args.quality_order,
        )
        result.update(content_rect=rect, original_size=size)
    except (ValueError, OSError, subprocess.CalledProcessError, a.d.cv2.error) as e:
        parser.error(str(e))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
