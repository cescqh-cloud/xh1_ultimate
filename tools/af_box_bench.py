"""Replay the saved multiview detections and evaluate box selection on the host."""

from __future__ import annotations

import argparse
import gzip
import json
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median

if __package__:
    from . import af_angle_bench as source
    from . import af_box_select as s
    from . import af_mode0_bench as controls
else:
    import af_angle_bench as source
    import af_box_select as s
    import af_mode0_bench as controls

a = s.a


def candidates(q):
    # Neither the image labels nor subject metadata reach the selector.
    return [
        {
            "pair": t[0],
            "mirrored": bool(t[1]),
            "scale": t[2],
            "origin": t[3:5],
            "scores": t[5:8],
            "box": t[-4:],
        }
        for t in q["items"]
        if source.keep(t, "nine")
    ]


def center_first(c):
    """Geometric proxy only. The hardware score word and shortlist are unknown."""
    x, y, w, h = c["box"]
    z = s.sort_key(
        round((x + w / 2) * 408 * 128 / 640),
        round((y + h / 2) * 305 * 128 / 480),
        c["scale"],
        s.confidence(c),
    )
    # Ties use the same host confidence as the baseline.
    return (-z[1], -z[2], -z[3], z[4])


def alternatives(cells, sets, groups):
    old = [g["anchor"] for g in groups]
    if a.suppress(cells, 3) != old:
        raise AssertionError("old anchor mismatch")
    chosen = [g["primary"] for g in groups]
    extra = [g["anchor"] for g in groups if g["anchor"]["box"] != g["primary"]["box"]]

    def project(**kwargs):
        return [{"box": s.project(c, **kwargs)} for c in old]

    return {
        "raw": cells,
        "supported": [c for c in cells if c["support"] >= 3],
        "old": old,
        "unscaled_scores": [
            g[0] for g in s.partitions(cells, rank=lambda c: tuple(c["scores"][1:3]))
        ],
        "per_scale": a.separate_scales(cells),
        "center_first": [g[0] for g in s.partitions(cells, rank=center_first)],
        "smallest": [min(s.eligible(g), key=lambda c: c["scale"]) for g in sets],
        "primary": chosen,
        "with_anchors": chosen + extra,
        "translated": project(resize=False),
        "resized": project(translate=False),
        "side5": project(branch5=True),
        "target": project(),
    }


def cases(raw):
    cells = a.attach_support(raw)
    sets = s.partitions(cells)
    groups = s.representatives(sets)
    return groups, alternatives(cells, sets, groups)


def observe(items, ref):
    overlap = [a.d.iou(c["box"], ref) for c in items]
    ratio = None
    if items:
        w, h = items[0]["box"][2:]
        ratio = w * h / (ref[2] * ref[3])
    return (
        len(items),
        int(max(overlap, default=0) >= 0.5),
        sum(v < 0.2 for v in overlap),
        int(bool(items) and overlap[0] >= 0.5),
        ratio,
        overlap[0] if items else None,
    )


def summary(rows):
    out = {"frames": len(rows)}
    for key in rows[0][1]:
        values = [r[key] for _, r, _ in rows]
        ratios = [v[4] for v in values if v[4] is not None]
        first = [v[5] for v in values if v[5] is not None]
        tab = {
            "boxes": sum(v[0] for v in values),
            "hits": sum(v[1] for v in values),
            "far": sum(v[2] for v in values),
        }
        if key not in ("raw", "supported"):
            tab.update(
                first=sum(v[3] for v in values),
                first_at_iou={
                    str(t): sum(z >= t for z in first) for t in (0.4, 0.5, 0.6, 0.7)
                },
                present=len(ratios),
                area_median=round(median(ratios), 4) if ratios else None,
                area_over_2=sum(v > 2 for v in ratios),
                first_iou_median=round(median(first), 4) if first else None,
            )
        out[key] = tab
    for measure, j in [("any", 1), ("first", 3)]:
        pairs = Counter((r["old"][j], r["primary"][j]) for _, r, _ in rows)
        out[measure + "_changes"] = {
            "both": pairs[1, 1],
            "gained": pairs[0, 1],
            "lost": pairs[1, 0],
            "neither": pairs[0, 0],
        }
    out["first_level_drop"] = dict(
        sorted(Counter(str(z) for _, _, z in rows if z is not None).items())
    )
    out["losses"] = {
        "no_raw_match": sum(1 - r["raw"][1] for _, r, _ in rows),
        "support": sum(r["raw"][1] - r["supported"][1] for _, r, _ in rows),
        "selection": sum(r["supported"][1] - r["primary"][1] for _, r, _ in rows),
        "order": sum(r["primary"][1] - r["primary"][3] for _, r, _ in rows),
    }
    return out


def calibration(g, ref):
    x, y, w, h = g["box"]
    u, v, W, H = ref
    sign = -1 if g["mirrored"] else 1
    return [sign * ((u + W / 2 - x) / w - 0.5), (v + H / 2 - y) / h - 0.5, W / w, H / h]


def evaluate(rows):
    subsets = defaultdict(list)
    fits = defaultdict(list)
    subjects = defaultdict(list)
    examples = {}
    for q in rows:
        groups, variants = cases(candidates(q))
        obs = {name: observe(items, q["ref"]) for name, items in variants.items()}
        drop = None
        if groups:
            g = groups[0]
            drop = g["anchor"]["scale"] - g["primary"]["scale"]
        record = (q["name"], obs, drop)
        if q["id"] <= 5:
            if not q["roll"] and not q["tilt"]:
                subsets["pilot"].append(record)
                if groups:
                    anchor = groups[0]["anchor"]
                    fits["front" if anchor["pair"] < 5 else "side"].append(
                        calibration(anchor, q["ref"])
                    )
            continue
        if q["roll"]:
            subsets["rotated"].append(record)
            continue
        subsets["natural"].append(record)
        if q["tilt"]:
            subsets["tilted"].append(record)
            continue
        subsets["level"].append(record)
        if abs(q["pan"]) >= 45:
            subsets["profile"].append(record)
            subjects[str(q["id"])].append(record)
        else:
            subsets["near_front"].append(record)
        examples[q["name"]] = {
            "pan": q["pan"],
            "ref": q["ref"],
            "groups": groups,
            "matched": {k: o[1] for k, o in obs.items()},
            "first_iou": {
                k: round(v[5], 5) if v[5] is not None else None
                for k, v in obs.items()
                if k not in ("raw", "supported")
            },
        }
    cases_by_person = {}
    for person, subset in subjects.items():
        tab = summary(subset)
        cases_by_person[person] = {
            k: tab[k] for k in ["frames", "any_changes", "first_changes", "losses"]
        }
    return {
        "pilot_medians": {
            k: {"n": len(v), "xywh": [round(median(z), 5) for z in zip(*v)]}
            for k, v in fits.items()
        },
        "totals": {k: summary(v) for k, v in subsets.items()},
        "profiles_by_subject": cases_by_person,
        "level_images": examples,
    }


def scenes(audit):
    out = {}
    for name, item in audit["checks"]["scenes"].items():
        g, methods = cases(item["report"]["candidates"])
        out[name] = {
            "groups": g,
            "reference": item["references"],
            "results": {
                k: controls.group_matches(v, item["references"])
                for k, v in methods.items()
                if k in ("old", "primary", "with_anchors", "target")
            },
        }
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("windows", type=Path)
    parser.add_argument("audit", type=Path)
    args = parser.parse_args()
    with gzip.open(args.windows, "rt", encoding="utf8") as f:
        data = evaluate(map(json.loads, f))
    data.update(
        scenes=scenes(json.loads(args.audit.read_bytes())),
        inputs={
            p.name: a.d.stock.sha(p.read_bytes()) for p in (args.windows, args.audit)
        },
        note="Host hypotheses only. Groups are selected before scoring against references. Rolled images repeat level sources. Pilot 01-05. Prior phase already reported on 06-15.",
        hardware_candidates=None,
    )
    print(json.dumps(data, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
