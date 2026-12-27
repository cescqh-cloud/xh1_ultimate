"""Offline mode-0 candidate experiment. No pretrained fallback or supplied boxes.

The six-point and quantization hypotheses are informed by the public XP4
research (see docs/research/af-mode0-detect.md). This NumPy implementation
uses the X-H1 data layout, exhaustive origins and independent host selection.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np

if __package__:
    from . import af_mode0_verify as stock
else:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from tools import af_mode0_verify as stock

# Geometry measured at the 640x480 configuration in af_detector_replay.
SIZES = (
    (408, 305),
    (323, 242),
    (257, 192),
    (204, 152),
    (161, 121),
    (128, 96),
    (102, 76),
    (80, 60),
    (64, 48),
    (51, 38),
    (40, 30),
    (32, 24),
    (25, 19),
    (20, 15),
    (16, 12),
    (12, 9),
)
ROOTS = ((188, 56, 401, 403), (4, 98, 508, 508), (0, 1, 639, 642))
LUT_HASH = "473ccdfdb727f5d0202ac595cf13ad34aef2cae3e7111fe4910416690d9400a0"
VARIANTS = (
    "primary",
    "swap",
    "reverse",
    "split",
    "plain",
    "strict",
    "unsigned",
    "last_only",
    "long_only",
)
BOOT_HASHES = {
    "35bb2731ee4ad7008e4aad8bac4b68b46284496a13d045edb9e57f93f7554ba3",
    "e42cfa6de3c71f6f25b84f263e5731480ef9f8d3f4ee4da6a2d0914ad559f36f",
}


@dataclass
class Bank:
    points: np.ndarray
    modes: np.ndarray
    levels: np.ndarray
    scores: np.ndarray
    thresholds: np.ndarray


@dataclass
class Detector:
    banks: list
    gain: np.ndarray
    tone: np.ndarray
    radii: np.ndarray


def signed(values, bits):
    sign = 1 << (bits - 1)
    return ((values.astype(np.int16) + sign) % (2 * sign)) - sign


def expand(raw):
    """Turn every score byte into even and odd signed four-bit weights."""
    return signed(np.stack([raw & 15, raw >> 4], axis=-1), 4).reshape(
        *raw.shape[:-1], -1
    )


def read_block(blob):
    if (
        len(blob) != stock.model.RESOURCE_BYTES
        or stock.sha(blob) != stock.RESOURCE_SHA256
    ):
        raise ValueError("expected the verified, decoded X-H1 mode-0 resource")
    banks = []
    for n, a, b, c in stock.DESCRIPTORS:
        words = np.frombuffer(blob, "<u8", n, a)
        points = (
            ((words[:, None] >> np.arange(0, 60, 5, dtype=np.uint64)) & 31)
            .reshape(n, 6, 2)
            .astype(np.int32)
        )
        modes = (words >> 62).astype(np.int32)
        levels = ((words >> 60) & 3).astype(np.int32)
        weights = expand(np.frombuffer(blob, "u1", n * 64, b).reshape(n, 64))
        limits = signed(np.frombuffer(blob, "u1", n, c), 6)
        banks.append(Bank(points, modes, levels, weights, limits))
    return banks


def load(resource, boot=None):
    """Use either the previous extracted file with SD data or the stock DAT alone."""
    raw = resource.read_bytes()
    is_dat = len(raw) == stock.DAT_SIZE and stock.sha(raw) == stock.DAT_SHA256
    if is_dat:
        decoded = raw.translate(bytes(range(255, -1, -1)))
        block = decoded[stock.START : stock.END]
        if not boot:
            import extract_film_profiles as reader

            layout = next(d for d in reader.LAYOUTS if d.sha256 == stock.DAT_SHA256)
            seg = reader.unpack_segment(decoded, layout.packed_segments[1])
            data, base = seg.data, seg.base
    else:
        block = raw
    banks = read_block(block)
    if boot:
        data, base = boot.read_bytes(), 0
        if stock.sha(data) not in BOOT_HASHES:
            raise ValueError("unknown full SD image")
    elif not is_dat:
        raise ValueError("a decoded block also needs --boot for the image LUTs")
    lut = data[0x1C51E50 - base : 0x1C52F50 - base]
    if stock.sha(lut) != LUT_HASH:
        raise ValueError("tone/gain table mismatch")
    return Detector(
        banks,
        np.frombuffer(lut, "<u2", 2048).astype(np.int64),
        np.frombuffer(lut, "u1", 256, 4096),
        np.frombuffer(data, "<u2", 10, 0x1C539CC - base).astype(int),
    )


def facts(net):
    modes = np.concatenate([g.modes for g in net.banks])
    pts = np.concatenate([g.points for g in net.banks])
    thresholds = np.concatenate([g.thresholds for g in net.banks])
    w = np.concatenate([g.scores for g in net.banks])
    pair = (w[:, ::2] & 15) + 16 * (w[:, 1::2] & 15)
    joined = np.all(pts[:, 1] == pts[:, 2], axis=1) & np.all(
        pts[:, 3] == pts[:, 4], axis=1
    )
    return {
        "modes": np.bincount(modes, minlength=4).tolist(),
        "chains": int(joined.sum()),
        "score_range": [int(w.min()), int(w.max())],
        "score_values": int(w.size),
        "distinct_byte_values": int(np.unique(pair).size),
        "threshold_range": [int(thresholds.min()), int(thresholds.max())],
        "addressable_rows": [len(b.modes) for b in net.banks],
    }


@lru_cache(maxsize=2)
def addresses(radius):
    """Mixed-radix index for all triplets. The shell number is 1, 2 or 3.

    At the first dominant axis, set the leading digit to 2*r plus the sign.
    Lesser axes before it have radix r, those after it have radix r+1. This
    gives disjoint shells [2,16), [16,54), [54,128) and two flat states.
    """
    if radius not in (15, 30):
        raise ValueError("unsupported contrast range")
    raw = np.indices((2 * radius + 1,) * 3, dtype=np.int16) - radius
    x = (raw + 1) // 2 if radius == 30 else raw
    contrast = np.abs(x)
    peak = contrast.max(0)
    r = 1 + (peak >= 2).astype(np.int16) + (peak >= 4)
    dominant = (contrast >= (1 << (r - 1))).argmax(0)
    code = np.zeros_like(peak)
    for j in range(3):
        v = x[j]
        sign = raw[j] >= 0
        ternary = 1 + np.sign(v)
        quaternary = (v >= -1).astype(np.int16) + sign + (v >= 2)
        before = np.where(r == 1, 0, np.where(r == 2, sign, ternary))
        after = np.where(r == 1, sign, np.where(r == 2, ternary, quaternary))
        code = np.where(
            dominant == j,
            code + (2 * r + sign) * r**j,
            np.where(j < dominant, r * code + before, (r + 1) * code + after),
        )
    table = np.where(peak == 0, raw[0] >= 0, code).astype(np.uint8)
    table.setflags(write=False)
    return table


def differences(q, modes, variant):
    """q has shape (positions, features, points)."""
    if variant == "split":
        return q[:, :, :3] - q[:, :, 3:]
    v = q[:, :, ::2] - q[:, :, 1::2]
    diag = modes == 1
    if diag.any():
        p = q[:, diag, :]
        # Mode 1 always has a center, four diagonal neighbors and a top center.
        v[:, diag, :] = p[:, :, [1, 3, 1]] + p[:, :, [2, 4, 3]] - 2 * p[:, :, [0, 0, 5]]
    return -v if variant == "reverse" else v


def channels(gray):
    """Within each plane mode 2 has a horizontal margin and mode 3 a vertical one."""
    gray = gray.astype(np.int16)
    x = np.pad(gray, 1, mode="edge")
    horiz = (x[1:-1, :-2] + gray + x[1:-1, 2:]) // 3
    vert = (x[:-2, 1:-1] + gray + x[2:, 1:-1]) // 3
    return np.stack([gray, gray, horiz, vert], axis=-1)


def normalize(net, plane):
    """9x9 local variance and Q8 gain are hypotheses. Use actual X-H1 table bytes."""
    a = net.tone[plane].astype(np.int64)

    def total(v):
        s = np.pad(v, 4, mode="edge").cumsum(axis=1).cumsum(axis=0)
        s = np.pad(s, ((1, 0), (1, 0)))
        return s[9:, 9:] + s[:-9, :-9] - s[:-9, 9:] - s[9:, :-9]

    mass = total(a)
    variance = (81 * total(a * a) - mass * mass) // 6561
    exponent = np.searchsorted([512, 2048, 8192], variance, side="right")
    g = net.gain[512 * exponent + (variance >> (2 * exponent))]
    return (8 + (g * (81 * a - mass)) // (4096 * 81)).clip(0, 15).astype(np.int16)


def shrink(a):
    h, w = (s // 2 for s in a.shape)
    return ((a[: h * 2, : w * 2].reshape(h, 2, w, 2).sum(axis=(1, 3)) + 2) // 4).astype(
        np.uint8
    )


def pyramid(net, luma):
    raw = []
    for i, (w, h) in enumerate(SIZES):
        if i < 3:
            x0, y0, dx, dy = ROOTS[i]
            x, fx = np.divmod(x0 + dx * np.arange(w), 256)
            y, fy = np.divmod(y0 + dy * np.arange(h)[:, None], 256)
            a = np.pad(luma, ((0, 1), (0, 1)), mode="edge")
            rows = a[:, x] * (256 - fx) + a[:, x + 1] * fx
            root = (
                rows[y, np.arange(w)] * (256 - fy)
                + rows[y + 1, np.arange(w)] * fy
                + 32768
            ) // 65536
            src = root.astype(np.uint8)
        else:
            src = shrink(raw[i - 3])
        if src.shape != (h, w):
            raise RuntimeError("unexpected pyramid dimensions")
        raw.append(src)
    return [channels(normalize(net, a)) for a in raw]


def passed(cumulative, thresholds, variant):
    if variant == "strict":
        return (cumulative > thresholds).all(1)
    if variant == "last_only":
        return cumulative[:, -1] >= thresholds[-1]
    return (cumulative >= thresholds).all(1)


def trace(net, luma, scale, x, y, pair=1):
    """Directly sample one primary window without flat offsets or batched cuts."""
    if not 0 <= scale < 10 or pair not in (1, 3, 5, 7, 9):
        raise ValueError("invalid scale or bank pair")
    w, h = SIZES[scale]
    if not (0 <= x <= w - 32 and 0 <= y <= h - 32):
        raise ValueError("origin outside this search plane")
    planes = pyramid(net, luma)
    stages = []
    result = {"scale": scale, "origin": [x, y], "stages": stages, "accepted": False}
    for k in (0, pair, pair + 1):
        bank = net.banks[k]
        rows = []
        stages.append(rows)
        total = 0
        for i, cut in enumerate(bank.thresholds):
            mode, level = int(bank.modes[i]), int(bank.levels[i])
            plane = planes[scale + 3 * level]
            xx, yy = bank.points[i].T
            p = plane[(y >> level) + yy, (x >> level) + xx, mode].tolist()
            if mode == 1:
                raw = [
                    p[1] + p[2] - 2 * p[0],
                    p[3] + p[4] - 2 * p[0],
                    p[1] + p[3] - 2 * p[5],
                ]
                radius = 30
            else:
                raw = [p[j] - p[j + 1] for j in (0, 2, 4)]
                radius = 15
            index = int(addresses(radius)[tuple(d + radius for d in raw)])
            weight = int(bank.scores[i, index])
            total += weight
            rows.append(
                {
                    "bank": k,
                    "row": i,
                    "mode": mode,
                    "level": level,
                    "samples": p,
                    "raw": raw,
                    "index": index,
                    "weight": weight,
                    "total": total,
                    "cut": int(cut),
                }
            )
            if total < cut:
                result["reason"] = "threshold"
                return result
        if k and total < 0:
            result["reason"] = "stage_total"
            return result
    result["accepted"] = True
    return result


def score_windows(net, planes, variant="primary", pair=1):
    """Exhaustive per-origin search. A stack of unrelated tiles is also supported."""
    if variant not in VARIANTS or pair not in (1, 3, 5, 7, 9):
        raise ValueError("unknown experiment")
    stack = [p.reshape(-1, *p.shape[-3:]) for p in planes]
    count, h, w, _ = stack[0].shape
    sizes = np.array([p.shape[1] * p.shape[2] for p in stack], np.int32)
    width = np.array([p.shape[2] for p in stack], np.int32)
    data = np.concatenate([p.reshape(-1, 4) for p in stack])
    start = np.array([0, count * sizes[0], count * (sizes[0] + sizes[1])], np.int32)
    tiles, y, x = np.indices((count, h - 31, w - 31), dtype=np.int32).reshape(3, -1)
    base = (
        start
        + tiles[:, None] * sizes
        + (y[:, None] >> np.arange(3, dtype=np.int32)) * width
        + (x[:, None] >> np.arange(3, dtype=np.int32))
    )
    active = np.arange(x.size)
    stats = {"windows": int(active.size)}
    scores = np.zeros((x.size, 3), np.int32)
    margins = np.full_like(scores, 32767)
    # Keeping long-only as a diagnostic avoids silently replacing the second gate.
    for slot, idx in enumerate([0, pair, pair + 1]):
        if slot == 2 and variant == "long_only":
            break
        bank = net.banks[idx]
        cuts = bank.thresholds
        if variant == "unsigned":
            cuts = cuts & 63
        loc = bank.points[:, :, 0] + bank.points[:, :, 1] * width[bank.levels, None]
        for i in range(0, len(cuts), 10):
            if not len(active):
                break
            sl = slice(i, i + 10)
            modes = bank.modes[sl]
            if variant == "plain":
                modes = np.zeros_like(modes)
            origin = base[active[:, None], bank.levels[sl]]
            v = data[origin[:, :, None] + loc[sl], modes[None, :, None]]
            d = differences(v, modes, variant)
            ix = addresses(15)[tuple((d.clip(-15, 15) + 15).transpose(2, 0, 1))]
            diag = modes == 1
            if diag.any():
                ix[:, diag] = addresses(30)[tuple((d[:, diag] + 30).transpose(2, 0, 1))]
            if variant == "swap":
                ix ^= 1
            increments = bank.scores[sl][np.arange(len(modes)), ix]
            sums = scores[active, slot, None] + increments.cumsum(1, dtype=np.int32)
            scores[active, slot] = sums[:, -1]
            margins[active, slot] = np.minimum(
                margins[active, slot], (sums - cuts[sl]).min(1)
            )
            if variant != "last_only" or i + 10 >= len(cuts):
                active = active[passed(sums, cuts[sl], variant)]
            if slot == 1 and i + 10 in (50, 200):
                stats[f"long_{i + 10}"] = len(active)
        stats[("gate", "long_threshold", "short_threshold")[slot]] = len(active)
        if slot:
            active = active[scores[active, slot] >= 0]
            stats[("", "long", "short")[slot]] = len(active)
    stats.setdefault("long_50", 0)
    stats.setdefault("long_200", 0)
    return stats, tiles[active], x[active], y[active], scores[active], margins[active]


def iou(a, b):
    def common(i):
        return max(0, min(a[i] + a[i + 2], b[i] + b[i + 2]) - max(a[i], b[i]))

    area = common(0) * common(1)
    return area / (a[2] * a[3] + b[2] * b[3] - area)


def select(candidates):
    """Host presentation only. Do not infer firmware ranking from this rule."""
    tops = []
    for c in sorted(candidates, key=lambda q: q["scores"][1:3], reverse=True):
        if all(iou(c["box"], other["box"]) < 0.35 for other in tops):
            tops.append(c)
    return tops


def projected(net, i, x, y, scores, margins):
    # Affine terms are checked against the CPU writes. Conversion to result
    # words and use of the long score in the metadata are host hypotheses.
    _, _, step, dx, dy = stock.model.search(SIZES, i)
    u, v = (x * step + dx) // 2, (y * step + dy) // 2
    diameter = 2 * int(net.radii[i])
    box = [
        round(q * z / 128 / s, 3)
        for q, z, s in zip([u, v, diameter, diameter], [640, 480] * 2, [408, 305] * 2)
    ]
    words = None
    if u + diameter <= 408 * 128 and v + diameter <= 305 * 128:
        words = [(int(scores[1]) << 16) | i, u, v]
    return {
        "scale": i,
        "origin": [x, y],
        "scores": scores.tolist(),
        "minimum_margins": margins.tolist(),
        "box": box,
        "arm_words": words,
    }


def detect(net, luma, variant="primary", pair=1):
    if luma.shape != (480, 640) or luma.dtype != np.uint8:
        raise ValueError("expected 640x480 unsigned gray pixels")
    planes = pyramid(net, luma)
    total = {}
    candidates = []
    for i in range(10):
        stats, _, xs, ys, scores, margins = score_windows(
            net, planes[i : i + 7 : 3], variant, pair
        )
        for k, val in stats.items():
            total[k] = total.get(k, 0) + val
        for x, y, s, m in zip(xs, ys, scores, margins):
            item = projected(net, i, int(x), int(y), s, m)
            if pair != 1 or variant != "primary":
                item["arm_words"] = None
            if variant == "long_only":
                item["scores"][2] = item["minimum_margins"][2] = None
            candidates.append(item)
    return {
        "variant": variant,
        "banks": [0, pair] if variant == "long_only" else [0, pair, pair + 1],
        "luma_sha256": stock.sha(luma.tobytes()),
        "counts": total,
        "candidates": candidates,
        "selected": select(candidates),
        "hardware_candidates": None,
    }


def fit(path):
    """Letterbox the entire photo. No data-dependent cropping or face proposal."""
    src = cv2.imdecode(
        np.frombuffer(path.read_bytes(), np.uint8),
        cv2.IMREAD_GRAYSCALE | cv2.IMREAD_IGNORE_ORIENTATION,
    )
    if src is None:
        raise ValueError("unreadable photograph")
    oh, ow = src.shape
    k = min(640 / ow, 480 / oh)
    w, h = round(ow * k), round(oh * k)
    left, top = (640 - w) // 2, (480 - h) // 2
    frame = np.full((480, 640), 96, np.uint8)
    frame[top : top + h, left : left + w] = cv2.resize(
        src, (w, h), interpolation=cv2.INTER_AREA
    )
    return frame, [left, top, w, h], [ow, oh]


def publish(report, boot):
    """Replay only host-estimated frontal records. No hardware completion claim."""
    if report["variant"] != "primary" or report["banks"] != [0, 1, 2]:
        raise ValueError("ARM replay limited to primary frontal candidates")
    if __package__:
        from . import af_detector_replay as arm
    else:
        from tools import af_detector_replay as arm
    rows = [c["arm_words"] for c in report["selected"] if c["arm_words"] is not None][
        :10
    ]
    result = arm.replay(boot.read_bytes(), rows)
    return dict(
        result, completion_simulated=True, omitted=len(report["selected"]) - len(rows)
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "model", type=Path, help="X-H1 2.15 DAT or the verified local mode 0 block"
    )
    parser.add_argument("photo", type=Path)
    parser.add_argument(
        "--boot", type=Path, help="pinned full SD image, needed with a block or --arm"
    )
    parser.add_argument(
        "--arm",
        action="store_true",
        help="simulate completion with computed host proposals",
    )
    parser.add_argument("--variant", choices=VARIANTS, default="primary")
    parser.add_argument(
        "--trace",
        nargs=3,
        type=int,
        metavar=("SCALE", "X", "Y"),
        help="also audit one primary window, using the scale grid origin",
    )
    parser.add_argument(
        "--pair",
        choices=(1, 3, 5, 7, 9),
        type=int,
        default=1,
        help="experimental long bank",
    )
    args = parser.parse_args()
    if args.arm and not args.boot:
        parser.error("--arm requires --boot")
    if args.trace and args.variant != "primary":
        parser.error("--trace only supports primary scoring")
    try:
        frame, rect, original = fit(args.photo)
        net = load(args.model, args.boot)
        output = detect(net, frame, args.variant, args.pair)
        output.update(
            content_rect=rect,
            original_size=original,
            model_sha256=stock.RESOURCE_SHA256,
            coordinate_space="640x480 grayscale, EXIF orientation ignored, x y width height",
        )
        if args.arm:
            output["simulated_cpu_replay"] = publish(output, args.boot)
        if args.trace:
            output["trace"] = trace(net, frame, *args.trace, pair=args.pair)
    except (OSError, ValueError, cv2.error) as exc:
        parser.error(str(exc))
    print(json.dumps(output, indent=2))


if __name__ == "__main__":
    main()
