"""Evaluate full images from INRIA Pointing '04, without a seed box.

Gourier, Hall & Crowley, Estimating Face Orientation from Robust Detection of
Salient Facial Features, Pointing 2004. See docs/research/af-mode0-angles.md.
"""

from __future__ import annotations

import argparse
import gzip
import json
import re
import tarfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cv2
import numpy as np

if __package__:
    from . import af_mode0_angles as a
else:
    import af_mode0_angles as a

d = a.d
TAR_HASH = "5629cb428f38c65ba0220f480ea53ba859f56fbfc5a34e7396a981f0485ed209"
ROLLS = tuple(range(-60, 61, 15))
PANS = tuple(range(-90, 91, 15))
ITEM = [
    "long_bank",
    "mirrored",
    "scale",
    "x",
    "y",
    "gate",
    "long",
    "short",
    "gate_margin",
    "long_margin",
    "short_margin",
    "box_x",
    "box_y",
    "width",
    "height",
]


def pictures(archive):
    if d.stock.sha(archive.read_bytes()) != TAR_HASH:
        raise ValueError("expected the original 2011 HeadPoseImageDatabase.tar.gz")
    with tarfile.open(archive, "r:gz") as z:
        files = {
            m.name: z.extractfile(m).read()
            for m in z
            if m.name.startswith("Person") and m.isfile()
        }
    if len(files) != 5580:
        raise ValueError("missing Pointing'04 data")
    for k, v in sorted(files.items()):
        if not k.endswith(".jpg"):
            continue
        name = Path(k).stem
        n, s, tilt, pan = map(
            int,
            re.fullmatch(r"person(\d\d)([12])\d\d([+-]\d+)([+-]\d+)", name).groups(),
        )
        fields = files[k[:-3] + "txt"].split()
        if fields[0].decode() != name + ".jpg" or fields[1] != b"Face":
            raise ValueError("unmatched annotations")
        yield n, s, tilt, pan, name, list(map(int, fields[-4:])), v


def prepare(src, roll):
    g = cv2.imdecode(
        np.frombuffer(src, np.uint8),
        cv2.IMREAD_GRAYSCALE | cv2.IMREAD_IGNORE_ORIENTATION,
    )
    if g.shape != (288, 384):
        raise ValueError("unexpected sensor crop")
    frame = cv2.resize(g, (640, 480), interpolation=cv2.INTER_AREA)
    rotation = cv2.getRotationMatrix2D((319.5, 239.5), roll, 1.0)
    if roll:
        frame = cv2.warpAffine(
            frame, rotation, (640, 480), flags=cv2.INTER_LINEAR, borderValue=96
        )
    return frame, rotation


def score(engine, task):
    n, s, tilt, pan, name, target, src, roll = task
    frame, rotation = prepare(src, roll)
    found = []
    for mirror, im in enumerate((frame, frame[:, ::-1].copy())):
        for k, rows in engine.scan(im).items():
            for r in rows:
                box = a.reflect(r["box"]) if mirror else r["box"]
                found.append(
                    [
                        k,
                        mirror,
                        r["scale"],
                        *r["origin"],
                        *r["scores"],
                        *r["minimum_margins"],
                        *box,
                    ]
                )
    cx, cy, w, h = np.array(target) * 5 / 3
    x, y = rotation @ [cx, cy, 1]
    ref = [float(round(u, 4)) for u in (x - w / 2, y - h / 2, w, h)]
    return {
        "name": name,
        "id": n,
        "session": s,
        "tilt": tilt,
        "pan": pan,
        "roll": roll,
        "ref": ref,
        "items": found,
    }


def keep(row, group):
    pair, mirrored = row[:2]
    if group == "baseline":
        return pair == 1 and not mirrored
    if group == "direct":
        return not mirrored
    if group == "nine":
        return pair != 1 or not mirrored
    raise ValueError("unknown routing experiment")


def evaluate(record, group):
    raw = [
        {"pair": t[0], "mirrored": t[1], "scores": t[5:8], "box": t[-4:]}
        for t in record["items"]
        if keep(t, group)
    ]
    proposed = a.attach_support(raw)
    plain = a.suppress(proposed, 1)
    kept = a.suppress(proposed, 3)

    def overlaps(rows):
        return [d.iou(r["box"], record["ref"]) for r in rows]

    pre = overlaps(raw)
    nms = overlaps(plain)
    final = overlaps(kept)

    def hit(values, cut):
        return int(max(values, default=0) >= cut)

    return {
        "frames": 1,
        "raw": len(raw),
        "hit50": hit(pre, 0.5),
        "hit30": hit(pre, 0.3),
        "nms": len(nms),
        "nms50": hit(nms, 0.5),
        "nms_far": sum(u < 0.2 for u in nms),
        "kept": len(kept),
        "kept50": hit(final, 0.5),
        "kept30": hit(final, 0.3),
        "top50": int(bool(final) and final[0] >= 0.5),
        "far": sum(u < 0.2 for u in final),
        "extra": len(kept) - hit(final, 0.5),
    }


def in_sector(pair, pan, mirror):
    return abs(pan) <= 15 if pair <= 3 else (pan if not mirror else -pan) <= -45


def response(records, pair, mirror):
    """Angles retain the direction of the actual input, including for mirror routes."""
    result = {}
    for roll in ROLLS:
        frames = [r for r in records if r["tilt"] == 0 and r["roll"] == roll]

        def trial(subset):
            counts = [
                sum(
                    t[0] == pair and t[1] == mirror and d.iou(t[-4:], r["ref"]) >= 0.5
                    for t in r["items"]
                )
                for r in subset
            ]
            return [len(counts), sum(v > 0 for v in counts), sum(counts)]

        same = trial(r for r in frames if in_sector(pair, r["pan"], mirror))
        opposite = (
            trial(r for r in frames if in_sector(pair, -r["pan"], mirror))
            if pair >= 5
            else None
        )
        frontal = trial(r for r in frames if abs(r["pan"]) <= 15)
        result[str(roll)] = {"expected": same, "opposite": opposite, "frontal": frontal}
    return result


def aggregate(records):
    reports = {}
    by_angle = {}
    for pair in a.PAIRS:
        for mirror in (0, 1):
            key = f"{pair}{'M' if mirror else 'D'}"
            by_angle[key] = response(records, pair, mirror)
    for r in records:
        tags = []
        if r["roll"] == 0:
            tags.extend(["all_real", f"tilt_{r['tilt']}"])
            if r["tilt"] == 0:
                tags.extend(["level", f"pan_{r['pan']}", f"subject_{r['id']}"])
                if abs(r["pan"]) >= 45:
                    tags.append("profile")
                    tags.append("left" if r["pan"] > 0 else "right")
                if abs(r["pan"]) <= 15:
                    tags.append("near_frontal")
        else:
            tags.extend(["software_rotated", f"roll_{r['roll']}"])
        for group in ("baseline", "direct", "nine"):
            metrics = evaluate(r, group)
            for tag in tags:
                reports.setdefault(tag, {}).setdefault(group, Counter()).update(metrics)
    return {"routes": by_angle, "metrics": reports}


def summary(records):
    if len(records) != 5910 or len({(q["name"], q["roll"]) for q in records}) != 5910:
        raise ValueError("incomplete experiment")
    return {
        "model": d.stock.RESOURCE_SHA256,
        "input_hash": TAR_HASH,
        "hardware_candidates": None,
        "raw_fields": ITEM,
        "route_values": [
            "eligible_frames",
            "frames_with_iou_ge_0.5",
            "raw_windows_with_iou_ge_0.5",
        ],
        "pilot": aggregate([r for r in records if r["id"] <= 5]),
        "holdout": aggregate([r for r in records if r["id"] > 5]),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", type=Path)
    parser.add_argument("database", type=Path)
    parser.add_argument("--boot", type=Path)
    parser.add_argument(
        "--raw", type=Path, help="also write raw windows as gzip JSON lines"
    )
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()
    cv2.setNumThreads(1)
    engine = a.Scanner(d.load(args.model, args.boot))
    jobs = [
        (*t, r) for t in pictures(args.database) for r in (ROLLS if t[2] == 0 else [0])
    ]
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        records = list(pool.map(lambda t: score(engine, t), jobs))
    if args.raw:
        with gzip.open(args.raw, "wt", encoding="utf-8") as out:
            for row in records:
                print(json.dumps(row, separators=(",", ":")), file=out)
    print(json.dumps(summary(records), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
