"""Offline mode-0 candidate filtering with local peaks and a bounded cache."""

from __future__ import annotations

import argparse
import json
import subprocess
from collections import deque
from dataclasses import dataclass
from pathlib import Path

if __package__:
    from . import af_box_bench as saved
    from . import af_shortlist as short
else:
    import af_box_bench as saved
    import af_shortlist as short

a = short.a
LIMIT = short.LIMIT
WINDOW = 32
OVERLAP = 0.35
# At mode-0 radii, a three-level gap has maximum IoU below 0.35.
MERGE_GAP = 2
STOCK = (
    (64, 48, 280, 208),
    (48, 36, 220, 164),
    (40, 32, 176, 128),
    (32, 24, 136, 100),
    *((0, 0, w, h) for w, h in a.d.SIZES[4:10]),
)
ORDERS = ("small-first", "large-first")
MERGES = ("online", "late", "none")
ADMISSION = ("weakest", "first")


@dataclass(frozen=True)
class Policy:
    radius: int = 1
    capacity: int = 16
    order: str = "large-first"
    scope: str = "stock"
    merge: str = "online"
    admission: str = "weakest"
    finalize: bool = False

    def __post_init__(self):
        if (
            type(self.radius) is not int
            or type(self.capacity) is not int
            or self.radius < 0
            or self.capacity < 1
        ):
            raise ValueError("radius must be nonnegative and capacity must be positive")
        if self.order not in ORDERS or self.scope not in ("stock", "full"):
            raise ValueError("unknown search traversal or scope")
        if self.merge not in MERGES or self.admission not in ADMISSION:
            raise ValueError("unknown merge or admission rule")
        if self.finalize and self.merge != "online":
            raise ValueError("scale finalization requires online matching")


@dataclass
class Peak:
    window: dict
    suppressed: bool = False


@dataclass
class Cluster:
    anchor: dict
    primary: dict
    members: int = 1

    def include(self, c):
        # Limit the persistent geometry to the current score anchor and the
        # best available original window. A previously discarded box is gone.
        choices = (self.anchor, self.primary, c)
        self.anchor = max((self.anchor, c), key=rank)
        target = short.s.project(self.anchor)
        self.primary = max(
            (q for q in choices if 0 <= self.anchor["scale"] - q["scale"] <= MERGE_GAP),
            key=lambda q: (a.d.iou(q["box"], target), rank(q)),
        )
        self.members += 1


def rank(c):
    long, short_score = c["scores"][1:]
    front = c["pair"] < 5
    x, y = c["origin"]
    # Integer equivalents of the previous normalization. Resolve all ties
    # independently of the arrival order.
    return (
        long * (5 if front else 4),
        short_score * (2 if front else 1),
        -int(c["mirrored"]),
        -c["pair"],
        -c["scale"],
        -y,
        -x,
    )


def in_scope(c):
    x, y = c["origin"]
    left, top, w, h = STOCK[c["scale"]]
    return left <= x <= left + w - WINDOW and top <= y <= top + h - WINDOW


def raster(windows, order):
    def key(c):
        x, y = c["origin"]
        level = c["scale"]
        return (
            level if order == "small-first" else -level,
            y,
            x,
            c["mirrored"],
            c["pair"],
        )

    return sorted(windows, key=key)


def prepare(raw, scope):
    rows, outside_grid = short.canonical(raw)
    eligible = [c for c in rows if scope == "full" or in_scope(c)]
    return eligible, {
        "raw": len(raw),
        "outside_grid": outside_grid,
        "duplicate_inputs": len(raw) - outside_grid - len(rows),
        "outside_search": len(rows) - len(eligible),
        "eligible": len(eligible),
    }


def local_peaks(ordered, radius, stats):
    """Yield raster-ordered peaks with at most radius+1 live rows per scale.

    Compare even to neighbors which lose elsewhere. Ordering must advance
    monotonically through scales and stay in y,x order within each scale.
    """
    stats.update(peak_pending=0, peaks=0)
    if radius == 0:
        for c in ordered:
            stats["peaks"] += 1
            yield c
        return

    pending = deque()
    spatial = {}

    def release():
        key = pending.popleft()
        p = spatial.pop(key)
        if not p.suppressed:
            stats["peaks"] += 1
            return p.window
        return None

    level = None
    for c in ordered:
        x, y = c["origin"]
        change = c["scale"] != level
        while pending and (change or y - pending[0][0] > radius):
            winner = release()
            if winner is not None:
                yield winner
        level = c["scale"]
        lane = (c["mirrored"], c["pair"])
        key = (y, x, *lane)
        if pending and key <= pending[-1]:
            raise ValueError("windows are not in raster order")
        p = Peak(c)
        strength = rank(c)
        for near_y in range(max(0, y - radius), y + 1):
            for near_x in range(max(0, x - radius), x + radius + 1):
                neighbor = spatial.get((near_y, near_x, *lane))
                if neighbor is not None:
                    if strength > rank(neighbor.window):
                        neighbor.suppressed = True
                    else:
                        p.suppressed = True
        pending.append(key)
        spatial[key] = p
        stats["peak_pending"] = max(stats["peak_pending"], len(pending))
    while pending:
        winner = release()
        if winner is not None:
            yield winner


def match(slots, c):
    """Best overlap with a current score anchor. A tie goes to its strength."""
    pool = []
    for slot in slots:
        anchor = slot.anchor
        if abs(c["scale"] - anchor["scale"]) <= MERGE_GAP:
            overlap = a.d.iou(anchor["box"], c["box"])
            if overlap >= OVERLAP:
                pool.append((overlap, rank(anchor), slot))
    if not pool:
        return None
    return max(pool, key=lambda item: item[:2])[2]


def strength(slot):
    return rank(slot.anchor)


def merge_late(slots):
    merged = []
    for slot in sorted(slots, key=strength, reverse=True):
        c = slot.anchor
        match_ = match(merged, c)
        if match_ is None:
            merged.append(slot)
        else:
            match_.include(c)
    return merged


def compress(peaks, policy):
    """Consume peaks once. Admission happens after any online merge."""
    active = []
    finalized = []
    stats = {
        "active_max": 0,
        "finalized_max": 0,
        "simultaneous_max": 0,
        "archived": 0,
        "archive_discarded": 0,
        "merged": 0,
        "admitted": 0,
        "evicted": 0,
        "rejected": 0,
    }
    level = None
    for c in peaks:
        if policy.finalize and c["scale"] != level:
            next_level = c["scale"]
            if level is not None and (next_level > level) != (
                policy.order == "small-first"
            ):
                raise ValueError("scale finalization requires monotone traversal")
            level = next_level
            finished = [
                slot for slot in active if abs(slot.anchor["scale"] - level) > MERGE_GAP
            ]
            if finished:
                active = [
                    slot
                    for slot in active
                    if abs(slot.anchor["scale"] - level) <= MERGE_GAP
                ]
                finalized = sorted(finalized + finished, key=strength, reverse=True)[
                    :LIMIT
                ]
                stats["archived"] += len(finished)
                stats["finalized_max"] = max(stats["finalized_max"], len(finalized))
        matched = match(active, c) if policy.merge == "online" else None
        if matched is not None:
            matched.include(c)
            stats["merged"] += 1
            continue
        record = Cluster(c, c)
        if len(active) == policy.capacity:
            weakest = min(range(len(active)), key=lambda i: strength(active[i]))
            if policy.admission == "first" or strength(record) <= strength(
                active[weakest]
            ):
                stats["rejected"] += 1
                continue
            active[weakest] = record
            stats["evicted"] += 1
        else:
            active.append(record)
        stats["admitted"] += 1
        stats["active_max"] = max(stats["active_max"], len(active))
        stats["simultaneous_max"] = max(
            stats["simultaneous_max"], len(active) + len(finalized)
        )
    stats["archive_discarded"] = stats["archived"] - len(finalized)
    if policy.merge == "late":
        before = len(active)
        active = merge_late(active)
        stats["merged"] = before - len(active)
    return sorted(finalized + active, key=strength, reverse=True), stats


def select(raw, policy=Policy()):
    windows, counts = prepare(raw, policy.scope)
    peaks = local_peaks(raster(windows, policy.order), policy.radius, counts)
    groups, stats = compress(peaks, policy)
    chosen = groups[:LIMIT]
    return {
        "policy": vars(policy),
        "counts": dict(counts, **stats),
        "groups_before_limit": len(groups),
        "groups": [vars(g) for g in chosen],
        "selected": [g.primary for g in chosen],
        "rows": [short.pack(g.primary, g.anchor["scores"][1]) for g in chosen],
        "hardware_candidates": None,
    }


def photo(model, source, boot, policy, *, native=True):
    net = a.d.load(model, boot)
    if tuple(net.radii) != short.RADII:
        raise ValueError("unexpected mode-0 radii")
    frame, rect, size = a.d.fit(source)
    raw = a.search(a.Scanner(net, native), frame)
    result = select(raw["candidates"], policy)
    result.update(luma_sha256=raw["luma_sha256"], content_rect=rect, original_size=size)
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    source = p.add_mutually_exclusive_group(required=True)
    source.add_argument("--case", type=Path, help="previous shortlist window fixture")
    source.add_argument("--photo", type=Path)
    p.add_argument("--model", type=Path, help="X-H1 2.15 DAT or decoded mode0.bin")
    p.add_argument("--boot", type=Path, help="SD image for standalone parameters")
    p.add_argument("--numpy", action="store_true")
    p.add_argument("--radius", type=int, default=1)
    p.add_argument("--capacity", type=int, default=16)
    p.add_argument("--order", choices=ORDERS, default="large-first")
    p.add_argument("--scope", choices=("stock", "full"), default="stock")
    p.add_argument("--merge", choices=MERGES, default="online")
    p.add_argument("--admission", choices=ADMISSION, default="weakest")
    p.add_argument(
        "--finalize-scales",
        action="store_true",
        help="keep ten additional finalized records",
    )
    args = p.parse_args()
    try:
        policy = Policy(
            args.radius,
            args.capacity,
            args.order,
            args.scope,
            args.merge,
            args.admission,
            args.finalize_scales,
        )
        if args.case:
            fixture = json.loads(args.case.read_bytes())
            report = select(saved.candidates({"items": fixture["raw"]}), policy)
        else:
            if args.model is None:
                p.error("--photo requires --model")
            report = photo(
                args.model, args.photo, args.boot, policy, native=not args.numpy
            )
    except (ValueError, OSError, subprocess.CalledProcessError, a.d.cv2.error) as exc:
        p.error(str(exc))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
