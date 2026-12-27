"""Mode-0 angle diagnostics, controls and ARM metadata checks for fixed images."""

from __future__ import annotations

import argparse
import gzip
import json
import struct
from contextlib import closing
from pathlib import Path

import cv2
import numpy as np

if __package__:
    from . import af_angle_bench as bench
    from . import af_mode0_bench as original
else:
    import af_angle_bench as bench
    import af_mode0_bench as original

a = bench.a
d = a.d


def cpu(boot):
    """Replay synthetic records only. No inferred pose codes for real photographs."""
    if __package__:
        from . import af_detector_replay as arm
    else:
        import af_detector_replay as arm
    im = boot.read_bytes()
    arm.trial.validated(im)

    def table(at, fmt):
        return list(struct.unpack_from("<" + fmt, im, at))

    with closing(arm.base.Camera(im)) as camera:
        arm.setup(camera)
        camera.submit(2, arm.base.FRAME_B, state=4)
        masks = [camera.read(0xFFF71210 + i * 32)[0] for i in range(3)]
        counts = list(arm.tables(camera)[0])
    roll = table(0x1C539A0, "12b")
    trials = []
    for pose in range(3):
        for angle in range(12):
            first = (123 << 16) | (pose << 12) | (angle << 8)
            result = arm.replay(im, [[first, 188 * 128, 136 * 128 + 64]])
            history = result["history"][0][-2:]
            meta = result["published"][0][6]
            if history != [pose, angle] or meta != (123 << 16) | (angle << 8) | pose:
                raise RuntimeError("unexpected CPU pose/roll record")
            trials.append([first, *history, meta])
    return {
        "counts": counts,
        "roll_masks": masks,
        "signed_pose": table(0x1C539F4, "3b"),
        "signed_roll": roll,
        "circular_table_verified": table(0x1C539F8, "144b")
        == [roll[(x - y) % 12] for y in range(12) for x in range(12)],
        "synthetic_columns": [
            "input_word",
            "history_pose",
            "history_roll",
            "published_word6",
        ],
        "synthetic": trials,
        "hardware_candidates": None,
    }


def structure(net):
    output = []
    for i, bank in enumerate(net.banks):
        co = (bank.points + 0.5) / (32 >> bank.levels[:, None, None]) - 0.5
        z = co[:, :, 0] - 1j * co[:, :, 1]
        axis = (z * z).mean()
        # Direction of the second moment around the window center, modulo 180.
        offset = (np.angle(axis, deg=True) / 2) % 180 - 90
        output.append(
            {
                "bank": i,
                "rows": len(co),
                "sample_types": np.bincount(bank.modes, minlength=4).tolist(),
                "axis_relative_vertical": round(float(offset), 3),
                "strength": round(float(abs(axis) / np.mean(abs(z) ** 2)), 4),
            }
        )
    return output


def followup(rows):
    """Evaluate loss of coverage after proposal generation, never changing geometry."""
    stats = []
    subjects = {}
    for q in rows:
        if q["id"] <= 5 or q["tilt"] or q["roll"]:
            continue
        raw = [
            {"pair": t[0], "scale": t[2], "box": t[-4:], "scores": t[5:8]}
            for t in q["items"]
            if bench.keep(t, "nine")
        ]
        cells = a.attach_support(raw)
        good = [c for c in cells if c["support"] >= 3]
        chosen = a.suppress(cells, 3)
        per_scale = a.separate_scales(cells)
        ref = q["ref"]

        def hit(items, ref=ref):
            return int(any(d.iou(c["box"], ref) >= 0.50 for c in items))

        def ob(items, ref=ref):
            return [
                len(items),
                hit(items),
                sum(d.iou(c["box"], ref) < 0.20 for c in items),
            ]

        all_set = [cells, good, chosen, per_scale]
        ratio = None
        if chosen:
            w, h = chosen[0]["box"][2:]
            ratio = w * h / (ref[2] * ref[3])
        stats.append((q["pan"], [ob(s) for s in all_set], ratio))
        subjects[q["name"]] = [hit(g) for g in all_set]
    out = {
        "columns": [
            "all_raw",
            "support3_before_nms",
            "support3_merged",
            "support3_separate_scales",
        ],
        "values": ["boxes", "matched_frames", "far_boxes"],
        "hits": subjects,
    }
    for name, selected in [
        ("level", stats),
        ("profile", [r for r in stats if abs(r[0]) >= 45]),
    ]:
        ratios = np.array([v for _, _, v in selected if v is not None])
        out[name] = {
            "frames": len(selected),
            "totals": np.sum([z for _, z, _ in selected], axis=0).tolist(),
            "with_top": len(ratios),
            "top_area_ratio_median": round(float(np.median(ratios)), 4),
            "top_area_more_than_twice": int((ratios > 2).sum()),
        }
    return out


def controls(engine, path):
    for name, sha in original.FIXTURES.items():
        if d.stock.sha((path / name).read_bytes()) != sha:
            raise ValueError("unexpected prior photograph")
    scenes = {}
    stages = [
        "candidates",
        "selected_without_support",
        "selected",
        "per_scale_diagnostic",
    ]
    for name, refs in {
        **{k: [v] if v else [] for k, v in original.SCENES.items()},
        **original.CREW,
    }.items():
        pixels, rect, size = d.fit(path / name)
        report = a.search(engine, pixels)
        boxes = [original.map_rect(t, size, rect) for t in refs]
        result = {}
        for key in stages:
            entries = report[key]
            if key == "candidates":
                entries = sorted(entries, key=lambda v: v["scores"][1], reverse=True)
            audit = original.group_matches(entries, boxes)
            result[key] = {
                "hits": audit["hits"],
                "missed": audit["missed"],
                "count": len(entries),
            }
        scenes[name] = {
            "audit": result,
            "report": report,
            "references": boxes,
            "content_rect": rect,
        }
    rng = np.random.default_rng(215)
    controls = {}
    for name, img in [
        ("blank", np.full((480, 640), 128, np.uint8)),
        ("noise", rng.integers(0, 256, (480, 640), np.uint8)),
    ]:
        report = a.search(engine, img)
        controls[name] = [len(report[k]) for k in stages]
    # External tiny backgrounds are an isolated stress test, not whole-scene rates.
    patches = np.load(path / "lfw_subset.npy", allow_pickle=False)[100:]
    rows = []
    for img in patches:
        frame = np.full((480, 640), 96, np.uint8)
        frame[:, 80:560] = cv2.resize(
            np.rint(img * 255).clip(0, 255).astype(np.uint8),
            (480, 480),
            interpolation=cv2.INTER_LINEAR,
        )
        report = a.search(engine, frame)
        rows.append([len(report[k]) for k in stages])
    return {
        "scenes": scenes,
        "columns": stages,
        "controls": controls,
        "lfw_negatives_with_proposals": np.count_nonzero(rows, axis=0).tolist(),
        "lfw_negative_counts": rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", type=Path)
    parser.add_argument("windows", type=Path)
    parser.add_argument("samples", type=Path)
    parser.add_argument("--boot", type=Path)
    args = parser.parse_args()
    cv2.setNumThreads(1)
    net = d.load(args.model, args.boot)
    with gzip.open(args.windows, "rt") as source:
        diagnostic = followup(json.loads(line) for line in source)
    data = {
        "model": d.stock.RESOURCE_SHA256,
        "geometry": structure(net),
        "diagnostic": diagnostic,
        "checks": controls(a.Scanner(net), args.samples),
        "cpu": cpu(args.boot) if args.boot else None,
    }
    print(json.dumps(data, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
