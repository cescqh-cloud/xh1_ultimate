"""Exploratory multi-view search using X-H1 mode 0 on the host CPU."""

from __future__ import annotations

import ctypes
import shutil
import subprocess
import tempfile
from functools import lru_cache
from pathlib import Path

import numpy as np

if __package__:
    from . import af_mode0_detect as d
else:
    import af_mode0_detect as d

PAIRS = (1, 3, 5, 7, 9)


def reflect(box):
    x, y, w, h = box
    return [round(640 - x - w, 3), y, w, h]


def check(image):
    if image.shape != (480, 640) or image.dtype != np.uint8:
        raise ValueError("expected a 640x480 grayscale image")


@lru_cache(maxsize=1)
def _accelerator():
    cc = shutil.which("cc")
    if not cc:
        return None
    source = Path(__file__).with_name("af_mode0_scan.c")
    with tempfile.TemporaryDirectory(prefix="xh1-views-") as folder:
        lib = Path(folder) / "scan.so"
        subprocess.run(
            [cc, "-std=c11", "-O3", "-shared", "-fPIC", str(source), "-o", str(lib)],
            check=True,
        )
        fn = ctypes.CDLL(str(lib)).scan_mode0
    u, i, j = [
        np.ctypeslib.ndpointer(dtype=t, flags="C_CONTIGUOUS")
        for t in (np.uint8, np.int8, np.int32)
    ]
    fn.argtypes = [u, j, i, u, u, j, j, ctypes.c_int, j, ctypes.c_int]
    fn.restype = ctypes.c_int32
    return fn


class Scanner:
    """The compiled loop is optional. NumPy uses unchanged af_mode0_detect rules."""

    def __init__(self, net, native=True):
        self.net = net
        self.fn = _accelerator() if native else None
        if not self.fn:
            return
        sizes = [len(b.modes) for b in net.banks]
        if sizes != [30, 600, 50, 600, 50, 750, 100, 750, 100, 750, 100]:
            raise ValueError("unexpected classifier layout")
        self.cuts = np.cumsum([0] + sizes, dtype=np.int32)
        self.weights = np.ascontiguousarray(
            np.concatenate([b.scores for b in net.banks]), np.int8
        )
        if self.weights.shape != (3880, 128):
            raise ValueError("unexpected weights")
        pts, lev, mode, threshold = [
            np.concatenate([getattr(b, name) for b in net.banks])
            for name in ("points", "levels", "modes", "thresholds")
        ]
        if (
            np.any((lev < 0) | (lev > 2))
            or np.any((mode < 0) | (mode > 3))
            or np.any(pts < 0)
            or np.any(pts >= (32 >> lev[:, None, None]))
        ):
            raise ValueError("unexpected feature")
        self.layout = []
        for i in range(10):
            w, h = np.array(d.SIZES[i : i + 7 : 3], np.int32).T.copy()
            starts = np.cumsum([0, w[0] * h[0], w[1] * h[1]], dtype=np.int32)
            offsets = (
                4 * (starts[lev, None] + pts[:, :, 1] * w[lev, None] + pts[:, :, 0])
                + mode[:, None]
            )
            rows = np.column_stack((offsets, lev, mode == 1, threshold)).astype(
                np.int32
            )
            self.layout.append((w, int(h[0]), rows))

    def scan(self, image):
        check(image)
        if not self.fn:
            return {k: d.detect(self.net, image, pair=k)["candidates"] for k in PAIRS}
        planes = d.pyramid(self.net, image)
        found = {k: [] for k in PAIRS}
        out = np.empty((256, 9), np.int32)
        for i, (w, h, rows) in enumerate(self.layout):
            pixels = np.concatenate(
                [p.reshape(-1, 4) for p in planes[i : i + 7 : 3]]
            ).astype(np.uint8)
            while True:
                n = self.fn(
                    pixels,
                    rows,
                    self.weights,
                    d.addresses(15),
                    d.addresses(30),
                    self.cuts,
                    w,
                    h,
                    out,
                    len(out),
                )
                if n >= 0:
                    break
                out = np.empty((len(out) * 2, 9), np.int32)
            for r in out[:n]:
                k, x, y = map(int, r[:3])
                c = d.projected(self.net, i, x, y, r[3:6], r[6:])
                if k != 1:
                    c["arm_words"] = None
                found[k].append(c)
        return found


def role(pair, mirrored):
    """Pilot response centers on a 15-degree grid, not chip output codes."""
    if pair not in PAIRS:
        raise ValueError("expected a mode-0 long bank")
    angle = {1: 0, 3: 30, 5: -15, 7: -45, 9: 15}[pair]
    side = "frontal" if pair <= 3 else ("left" if mirrored else "right")
    return {"direction": side, "roll_deg": -angle if mirrored else angle}


def orient(candidate, pair, mirrored):
    result = {k: v for k, v in candidate.items() if k != "arm_words"}
    if mirrored:
        result["box"] = reflect(candidate["box"])
    result.update(pair=pair, mirrored=mirrored, hypothesis=role(pair, mirrored))
    return result


def attach_support(rows):
    """Number of colocated raw windows (includes self, across all supplied routes)."""
    if not rows:
        return []
    a = np.array([c["box"] for c in rows], np.float64)
    x, y, w, h = a.T
    endx = x + w
    endy = y + h
    area = w * h
    support = []
    for i in range(0, len(a), 128):
        sl = slice(i, i + 128)
        ix = np.maximum(
            0, np.minimum(endx[sl, None], endx) - np.maximum(x[sl, None], x)
        )
        iy = np.maximum(
            0, np.minimum(endy[sl, None], endy) - np.maximum(y[sl, None], y)
        )
        common = ix * iy
        support.extend(
            ((common / (area[sl, None] + area - common)) >= 0.50).sum(1).tolist()
        )
    return [dict(c, support=n) for c, n in zip(rows, support)]


def suppress(supported, minimum, *, across_scales=True):
    if minimum < 1:
        raise ValueError("expected a positive support threshold")

    def rank(c):
        a, b = (600, 50) if c["pair"] < 5 else (750, 100)
        return (c["scores"][1] / a, c["scores"][2] / b)

    kept = []
    for c in sorted(supported, key=rank, reverse=True):
        if c["support"] >= minimum and all(
            d.iou(c["box"], q["box"]) < 0.35
            for q in kept
            if across_scales or c["scale"] == q["scale"]
        ):
            kept.append(c)
    return kept


def separate_scales(supported):
    """Post-hoc diagnostic. Keep competing scales without moving or resizing boxes."""
    return suppress(supported, 3, across_scales=False)


def merge(rows, minimum=3):
    return suppress(attach_support(rows), minimum)


def search(scanner, image):
    check(image)
    raw = []
    for m, im in ((False, image), (True, image[:, ::-1].copy())):
        for k, group in scanner.scan(im).items():
            if m and k == 1:
                continue
            raw.extend(orient(c, k, m) for c in group)
    supported = attach_support(raw)
    return {
        "model": d.stock.RESOURCE_SHA256,
        "luma_sha256": d.stock.sha(image.tobytes()),
        "space": "640x480, xywh; origin is on the searched (possibly reflected) scale grid",
        "hypothesis_note": "Pilot response centers, directions as viewed, positive roll CCW. Pair 9 spans 0 to +15 before reflection. Not calibrated pose estimates or device codes.",
        "windows_per_orientation": sum((w - 31) * (h - 31) for w, h in d.SIZES[:10]),
        "candidate_count": len(raw),
        "candidates": supported,
        "selected_without_support": suppress(supported, 1),
        "selected": suppress(supported, 3),
        "per_scale_diagnostic": separate_scales(supported),
        "hardware_candidates": None,
    }


def main():
    import argparse
    import json

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", type=Path, help="stock 2.15 DAT or decoded mode0.bin")
    parser.add_argument("photo", type=Path)
    parser.add_argument(
        "--boot", type=Path, help="full SD image for LUTs when using the block"
    )
    parser.add_argument(
        "--numpy",
        action="store_true",
        help="use the previous scorer without compilation",
    )
    args = parser.parse_args()
    try:
        net = d.load(args.model, args.boot)
        frame, rect, orig = d.fit(args.photo)
        out = search(Scanner(net, not args.numpy), frame)
        out.update(content_rect=rect, original_size=orig)
    except (ValueError, OSError, subprocess.CalledProcessError, d.cv2.error) as e:
        parser.error(str(e))
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
