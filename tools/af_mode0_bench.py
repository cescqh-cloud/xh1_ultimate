"""Reproducible, offline measurements. Annotations enter only after search."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import cv2
import numpy as np

if __package__:
    from . import af_mode0_detect as det
else:
    import af_mode0_detect as det

# Approximate face boxes in each source image, not camera ground truth.
SCENES = {
    "astronaut.png": [176, 64, 96, 101],
    "grace_hopper.jpg": [160, 125, 205, 218],
    "ppbd00603.jpg": [284, 62, 235, 289],
    "coffee.png": None,
    "rocket.jpg": None,
}
CREW = {
    "sts135-front.jpg": [
        [172, 61, 69, 79],
        [373, 66, 66, 84],
        [565, 63, 65, 83],
        [739, 76, 62, 73],
    ],
    "sts135.jpg": [
        [132, 133, 159, 216],
        [253, 99, 206, 253],
        [455, 85, 179, 275],
        [582, 100, 188, 235],
    ],
}
FIXTURES = {
    "sts135-front.jpg": "05e77a44cb6c5a0def0df7fef2410cdd7033a49c5a40d2f9f30d43386ec59423",
    "sts135.jpg": "5d88d89a2dbbd5ecf17e886f6553fb962011f27edf8916acc9583fcd47b0e96e",
    "astronaut.png": "88431cd9653ccd539741b555fb0a46b61558b301d4110412b5bc28b5e3ea6cb5",
    "coffee.png": "cc02f8ca188b167c775a7101b5d767d1e71792cf762c33d6fa15a4599b5a8de7",
    "grace_hopper.jpg": "a8ca6d734765703b09728ab47fe59f473d93ae3967fc24c7c0288c3c7adb7130",
    "lfw_subset.npy": "9560ec2f5edfac01973f63a8a99d00053fecd11e21877e18038fbe500f8e872c",
    "ppbd00603.jpg": "1a46b4b0d7bd00f7b02feabadf84fded2e920285c854e948a2fdfb7c2f44ac2f",
    "rocket.jpg": "c2dd0de7c538df8d111e479619b129464d0269d0ae5fd18ca91d33a7fdfea95c",
}


def test_data(folder):
    for name, digest in FIXTURES.items():
        if det.stock.sha((folder / name).read_bytes()) != digest:
            raise ValueError(f"unrecognized sample {name}")
    src = np.load(folder / "lfw_subset.npy", allow_pickle=False)
    if src.shape != (200, 25, 25):
        raise ValueError("need the ordered scikit-image subset")
    images = np.rint(src * 255).clip(0, 255).astype(np.uint8)
    # Keep separate scene boundaries throughout. Never stack into a mosaic.
    return [
        [
            np.pad(
                cv2.resize(a, (n, n), interpolation=cv2.INTER_LINEAR),
                ((pad, 40 - n - pad),) * 2,
                mode="edge",
            )
            for a in images
        ]
        for n in (25, 32, 40)
        for pad in [(40 - n) // 2]
    ]


def tiles(net, sets, variants):
    def planes(img):
        half = det.shrink(img)
        return [
            det.channels(det.normalize(net, a)) for a in (img, half, det.shrink(half))
        ]

    stack = [
        np.stack(q) for q in zip(*(planes(img) for group in sets for img in group))
    ]
    results = {}
    for name in variants:
        stats, slots, x, y, _, _ = det.score_windows(net, stack, name)
        outcomes = np.zeros((600, 9, 9), bool)
        outcomes[slots, y, x] = True
        # Only now use the 100/100 ordering for the two-class audit.
        views = outcomes.reshape(3, 2, 100, 9, 9)
        any_hit = views.any((0, 3, 4))
        results[name] = {
            "any": any_hit.sum(1).tolist(),
            "center": views[1, :, :, 4, 4].sum(1).tolist(),
            "per_size": views.any((3, 4)).sum(2).tolist(),
            "windows": stats,
            "miss_indices": np.nonzero(~any_hit[0])[0].tolist(),
            "false_indices": (100 + np.nonzero(any_hit[1])[0]).tolist(),
        }
    return results


def map_rect(box, source, dest):
    x, y, w, h = box
    a, b = source
    dx, dy, dw, dh = dest
    return [dx + x * dw / a, dy + y * dh / b, w * dw / a, h * dh / b]


def evaluate(report, target):
    items = report["selected"]
    overlap = [round(det.iou(t["box"], target), 5) for t in items] if target else []
    hit = bool(overlap and max(overlap) >= 0.5)
    return {
        "raw": len(report["candidates"]),
        "boxes": [t["box"] for t in items],
        "iou": overlap,
        "match": hit,
        "extra": len(items) - int(hit),
    }


def group_matches(selected, targets):
    """Greedy unique matches in score order. Target indices refer to source order."""
    hits = []
    remaining = set(range(len(targets)))
    overlaps = []
    for candidate in selected:
        row = [det.iou(candidate["box"], t) for t in targets]
        overlaps.append([round(i, 5) for i in row])
        if remaining:
            best = max(sorted(remaining), key=row.__getitem__)
            if row[best] >= 0.5:
                hits.append(best)
                remaining.remove(best)
    return {
        "hits": hits,
        "missed": sorted(remaining),
        "extra": len(selected) - len(hits),
        "iou": overlaps,
    }


def group_test(net, path, boot):
    frame, rect, original = det.fit(path)
    targets = [map_rect(t, original, rect) for t in CREW[path.name]]
    case = {
        "content_rect": rect,
        "original_size": original,
        "reference": targets,
        "tests": {},
    }
    for mirror, a in ((False, frame), (True, frame[:, ::-1].copy())):
        refs = [[640 - x - w, y, w, h] for x, y, w, h in targets] if mirror else targets
        trials = {}
        for pair in (1, 3, 5, 7, 9):
            out = det.detect(net, a, pair=pair)
            trials[str(pair)] = dict(
                banks=out["banks"],
                raw=len(out["candidates"]),
                boxes=[r["box"] for r in out["selected"]],
                **group_matches(out["selected"], refs),
            )
            if not mirror and pair == 1:
                case["primary"] = out
                if boot:
                    case["cpu_replay"] = det.publish(out, boot)
        case["tests"]["mirror" if mirror else "original"] = trials
    return case


def zoom(plane):
    return plane[120:360, 160:480].repeat(2, 0).repeat(2, 1)


def zoom_test(net, photo):
    base = cv2.imread(str(photo), cv2.IMREAD_GRAYSCALE)
    projected = [160, 120, 320, 240]

    def check(frame, box):
        full = det.detect(net, frame)
        crop = det.detect(net, zoom(frame))
        original = evaluate(full, box)
        mapped = {
            "candidates": crop["candidates"],
            "selected": [
                {"box": map_rect(r["box"], (640, 480), projected)}
                for r in crop["selected"]
            ],
        }
        return {
            "target": box,
            "original": original,
            "backmapped": evaluate(mapped, box),
        }

    prior = {}
    for name, x, y in (("left", 144, 144), ("right", 240, 208), ("outside", 0, 0)):
        a = np.full((480, 640), 96, np.uint8)
        a[y : y + 256, x : x + 256] = base[::2, ::2]
        prior[name] = check(
            a, map_rect(SCENES["astronaut.png"], (512, 512), [x, y, 256, 256])
        )
    sizes = []
    for side in (128, 144, 160, 176, 192, 208, 224, 240, 256):
        small = cv2.resize(base, (side, side), interpolation=cv2.INTER_AREA)
        for cx, cy in [(256, 208), (320, 240), (384, 272)]:
            x, y = cx - round(224 * side / 512), cy - round(115 * side / 512)
            a = np.full((480, 640), 96, np.uint8)
            a[y : y + side, x : x + side] = small
            box = map_rect(SCENES["astronaut.png"], (512, 512), [x, y, side, side])
            sizes.append(dict(check(a, box), side=side, center=[cx, cy]))
    return {"prior": prior, "size_controls": sizes}


def bench(net, folder, boot=None):
    cases = test_data(folder)
    report = {
        "model": det.stock.RESOURCE_SHA256,
        "fixtures": FIXTURES,
        "parameter_checks": det.facts(net),
        "lfw": tiles(net, cases, det.VARIANTS),
        "scenes": {},
        "hardware_candidates": None,
    }
    for file, target in SCENES.items():
        frame, rect, original = det.fit(folder / file)
        main = det.detect(net, frame)
        reference = map_rect(target, original, rect) if target else None
        row = {
            "content_rect": rect,
            "original_size": original,
            "reference": reference,
            "primary": main,
            "audit": evaluate(main, reference),
        }
        if boot:
            row["cpu_replay"] = det.publish(main, boot)
        variants = ("swap", "reverse", "strict", "last_only", "long_only")
        row["alternatives"] = {
            v: evaluate(det.detect(net, frame, v), reference) for v in variants
        }
        report["scenes"][file] = row
    report["controls"] = {}
    for key, a in [
        ("blank", np.full((480, 640), 128, np.uint8)),
        ("noise", np.random.default_rng(215).integers(0, 256, (480, 640), np.uint8)),
    ]:
        report["controls"][key] = evaluate(det.detect(net, a), None)
    report["zoom"] = zoom_test(net, folder / "astronaut.png")
    report["crew"] = {name: group_test(net, folder / name, boot) for name in CREW}
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", type=Path)
    parser.add_argument("samples", type=Path)
    parser.add_argument("--boot", type=Path)
    args = parser.parse_args()
    try:
        net = det.load(args.model, args.boot)
        print(json.dumps(bench(net, args.samples, args.boot), indent=2))
    except (OSError, ValueError, cv2.error) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
