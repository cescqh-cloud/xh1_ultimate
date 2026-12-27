"""Select a representative stock-model window per cluster on a host CPU.

The geometric target is an annotation convention fitted on Pointing'04, not
a hardware output. The default representative is always a supported input.
"""

from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path

if __package__:
    from . import af_mode0_angles as a
else:
    import af_mode0_angles as a


def sort_key(cx_q7, cy_q7, level, score, priority=1):
    """Raw five words at 0x1AECBE0 with the 2.15 settings used in replay."""
    d2 = ((cx_q7 >> 7) - 204) ** 2 + ((cy_q7 >> 7) - 152) ** 2
    return [priority, 25_500_000 // max(1, d2), d2, 9 - level, score]


def order(key):
    priority, composite, distance, reverse_level, score = key
    return priority, -composite, distance, reverse_level, -score


def confidence(c):
    long, short = (600, 50) if c["pair"] < 5 else (750, 100)
    return c["scores"][1] / long, c["scores"][2] / short


def project(c, *, translate=True, resize=True, branch5=False):
    """Predict a smaller rectangle relative to one pre-NMS window.

    Optional branch5 is the upright side geometry thought experiment only.
    """
    side = c["pair"] >= 5
    dx, dy, sx, sy = (0.10, -0.09, 0.61, 0.75) if side else (0, -0.02, 0.77, 0.75)
    if branch5:
        dx, dy, sx, sy = (0.175, 0, 0.65, 1) if side else (0, 0, 1, 1)
    if not translate:
        dx = dy = 0
    if not resize:
        sx = sy = 1
    if c["mirrored"]:
        dx = -dx
    x, y, w, h = c["box"]
    return [
        round(v, 3)
        for v in (
            x + w * (0.5 + dx - sx / 2),
            y + h * (0.5 + dy - sy / 2),
            w * sx,
            h * sy,
        )
    ]


def partitions(supported, rank=confidence):
    """Stable greedy assignment reproducing the anchors of the old suppressor."""
    sets = []
    for c in sorted(supported, key=rank, reverse=True):
        if c["support"] < 3:
            continue
        for group in sets:
            if a.d.iou(group[0]["box"], c["box"]) >= 0.35:
                group.append(c)
                break
        else:
            sets.append([c])
    return sets


def eligible(group):
    level = group[0]["scale"]
    return [c for c in group if 0 <= level - c["scale"] <= 2]


def representatives(sets):
    """No candidate may suppress another group's primary or original anchor."""
    results = []
    anchors = [g[0] for g in sets]
    for i, group in enumerate(sets):
        anchor = group[0]
        target = project(anchor)
        others = anchors[:i] + anchors[i + 1 :] + [g["primary"] for g in results]

        def separated(c, others=others):
            return all(a.d.iou(c["box"], q["box"]) < 0.35 for q in others)

        primary = max(
            filter(separated, eligible(group)),
            key=lambda c, target=target: a.d.iou(c["box"], target),
        )
        results.append(
            {
                "anchor": anchor,
                "primary": primary,
                "target": target,
                "count": len(group),
            }
        )
    return results


def groups(rows):
    """Input is a nine-route candidate list in 640x480 coordinates."""
    return representatives(partitions(a.attach_support(rows)))


def search(net, frame, *, native=True):
    report = a.search(a.Scanner(net, native), frame)
    result = representatives(partitions(report["candidates"]))
    if [g["anchor"] for g in result] != report["selected"]:
        raise RuntimeError("baseline suppression changed")
    return {
        "model": report["model"],
        "luma_sha256": report["luma_sha256"],
        "space": report["space"],
        "candidate_count": report["candidate_count"],
        "note": "Each group has one supported primary and its original score anchor. Target is a fitted interior rectangle, not a second detection. Host hypotheses only.",
        "selected": [g["primary"] for g in result],
        "groups": result,
        "hardware_candidates": None,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", type=Path, help="stock 2.15 DAT or mode0.bin")
    parser.add_argument("photo", type=Path)
    parser.add_argument(
        "--boot", type=Path, help="full SD image for LUTs with mode0.bin"
    )
    parser.add_argument("--numpy", action="store_true")
    args = parser.parse_args()
    try:
        net = a.d.load(args.model, args.boot)
        frame, rect, size = a.d.fit(args.photo)
        result = search(net, frame, native=not args.numpy)
        result.update(content_rect=rect, original_size=size)
    except (ValueError, OSError, subprocess.CalledProcessError, a.d.cv2.error) as e:
        parser.error(str(e))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
