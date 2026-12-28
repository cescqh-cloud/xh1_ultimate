"""Probe the 2.15 result boundary in an isolated CPU replay with synthetic inputs."""

from __future__ import annotations

import argparse
import json
import struct
from contextlib import closing
from pathlib import Path

import unicorn as uc

if __package__:
    from . import af_box_replay as arm
    from . import af_shortlist as short
    from . import af_shortlist_bench as bench
else:
    import af_box_replay as arm
    import af_shortlist as short
    import af_shortlist_bench as bench

base = arm.base
require = arm.dr.require
EXTRA = ((0x1C51C90, 0x1C51D54), (0x1CF59FC, 0x1CF5A3C), (0x1D02790, 0x1D027A0))
SHADOW = 0x2598D34
COUNT = base.RESULTS
LIMIT = short.LIMIT


def write_rows(c, addr, rows):
    for i, r in enumerate(rows):
        c.write(addr + 12 * i, "3I", *r)


def scores(history):
    return [entry[8] for entry in history]


def history(c):
    return [
        c.read(base.HISTORY + 4 + 60 * i, "Bx8H2B")
        for i in range(c.read(base.HISTORY, "B")[0])
    ]


def feed(
    vm,
    rows,
    *,
    prior=None,
    reported=None,
    shadow=None,
    descriptor=None,
    replacement=None,
):
    """One fresh submission. Override only specified fields inside the VM."""
    with closing(arm.Camera(vm.im)) as c:
        c.begin(vm.settings)

        def modify():
            if descriptor is not None:
                c.write(c.reg(1) + 14, "B", descriptor)
            if replacement is not None:
                c.write(c.reg(0) + 3, "B", replacement)

        c.hook(0x1AE94AC, modify)
        r = c.submit(2, base.FRAME_B, state=4)
        data = {
            "pending": r["pending"],
            "rc": r["driver_rc"],
            "controls": c.read(0xFFF71570, "3I"),
            "replacement": c.read(base.DRIVER + 6, "B")[0],
        }
        if not r["pending"]:
            return data
        if prior is not None:
            p = base.SCRATCH + 0x2000
            c.write(p, "2H", *prior)
            c.write(p + 19, "B", 5)
            require(c.call(0x1AE9558, 1, p) == 0, "failed to set prior")
        n = len(rows) if reported is None else reported
        c.write(COUNT, "I", n)
        write_rows(c, COUNT + 16, rows)
        if shadow is not None:

            def override():
                c.write(SHADOW, "I", len(shadow))
                write_rows(c, SHADOW + 4, shadow)

            c.hook(0x1AF18A0, override)
        c.hook(0x1AF1A84, lambda: data.update(after=scores(history(c))))
        c.call(0x1AE9588)
        c.dispatch(0x4B)
        count = min(n & 31, LIMIT)
        require(c.result_reads == count * 3, "unexpected bank read count")
        expected = rows[:count] if shadow is None else shadow[:LIMIT]
        require(
            c.history == [arm.dr.model.decode(w, vm.radii) for w in expected],
            "history mismatch",
        )
        data.update(ordinary=scores(c.history), reads=c.result_reads)
        return data


def bank(vm):
    got = struct.unpack_from("<49I", vm.im, 0x1C51C90)
    want = [COUNT] + [COUNT + 16 + 12 * i + 4 * j for j in range(3) for i in range(16)]
    require(list(got) == want, "result address table mismatch")
    rows = [vm.row(i % 10, 65535 if i == 10 else i + 1) for i in range(16)]
    reads = {}
    with closing(arm.Camera(vm.im)) as c:
        write_rows(c, COUNT + 16, rows)
        for n in [*range(64), 0xFFFFFFE1, 0xFFFFFFFF]:
            c.result_reads = 0
            c.write(COUNT, "I", n)
            c.write(base.SCRATCH, "50I", *([0xDEADBEEF] * 50))
            c.call(0x1AE9114, base.SCRATCH)
            used = min(n & 31, LIMIT)
            expected = [n] + [w for r in rows[:used] for w in r]
            require(
                c.read(base.SCRATCH, "50I")
                == expected + [0xDEADBEEF] * (50 - len(expected)),
                "result copy or sentinel mismatch",
            )
            require(c.result_reads == 3 * used, "unexpected number of reads")
            reads[str(n)] = c.result_reads
    first = [rows[10], *rows[:10], *rows[11:]]
    result = {
        "addresses_per_word": 16,
        "reads": reads,
        "eleventh_last": feed(vm, rows)["ordinary"],
        "eleventh_first": feed(vm, first)["ordinary"],
        "shadow_only": feed(vm, [], shadow=rows)["ordinary"],
    }
    require(
        result["eleventh_last"] == list(range(1, 11)) == result["shadow_only"]
        and result["eleventh_first"] == [65535, *range(1, 10)],
        "order or cap changed",
    )
    return result


def configuration(vm, mode=0, *, initial=None, packed=None):
    """Trace the three neighboring controls and intervene before the mode copy."""
    with closing(arm.Camera(vm.im)) as c:
        log = []

        def record(cpu, access, address, size, value, user):
            lr = cpu.reg_read(base.arm.UC_ARM_REG_LR)
            log.append([base.hex32(lr - 4), base.hex32(address), base.hex32(value)])

        c.watch(uc.UC_HOOK_MEM_WRITE, 0xFFF71570, 0xFFF7157B, record)
        c.cpu.mem_map(arm.SETTINGS, len(vm.settings), uc.UC_PROT_READ)
        c.cpu.mem_write(arm.SETTINGS, vm.settings)
        c.write(0x116B728, "I", arm.SETTINGS)
        if initial is not None:
            c.write(0x1D0279C, "I", initial)
        c.call(0x1AEDBCC)
        if packed is not None:
            c.write(0x259C6DC, "I", packed)
        keys = c.read(0x1CF59FC, "16I")
        values = [c.call(0xD23A88, k) for k in keys]
        fields = [c.call(0xD23A88, k) for k in (0x8511, 0x8512, 0x850F, 0x8510)]
        arm.dr.setup(c, mode)
        ready = c.submit(2, base.FRAME_B, state=4)
        require(ready["pending"] == 1, "mode setup failed")
        controls = c.read(0xFFF71570, "3I")
        seed = 11 if initial is None else initial
        word = (
            packed
            if packed is not None
            else (int.from_bytes(bytes(fields), "big") if mode == 0 else 8)
        )
        require(controls == [7, word, seed * 65537], "unexpected control words")
        return {
            "writes": log,
            "controls": controls,
            "mode0_settings": dict(zip(map(hex, keys), values)),
            "mode0_bytes": fields,
            "search": [base.hex32(w) for w in c.read(0xFFF71274, "2I")],
        }


def descriptor_trials(vm):
    rows = [vm.row(i, i) for i in range(10)]
    report = {}
    for n in (0, 1, 7, 10, 11, 15, 31, 32, 255):
        v = feed(vm, rows, descriptor=n)
        if n <= 31:
            require(
                v["pending"] == 1
                and v["controls"] == [n, 0x0E071008, 0x000B000B]
                and v["ordinary"] == v["after"] == list(range(10)),
                "descriptor affected ordinary decoding",
            )
        else:
            require(v["pending"] == 0 and v["rc"] == -255, "descriptor was accepted")
        report[str(n)] = v
    return report


def priors(vm):
    rows = [vm.row(5, 41), vm.row(4, 62)]
    edge = vm.row(0, 41, x=204, y=152)
    probes = {
        "empty": feed(vm, [], prior=(320, 240)),
        "inside": feed(vm, rows, prior=(204, 152)),
        "edge": feed(vm, [edge], prior=(188, 152)),
        "one_inside": feed(vm, [edge], prior=(189, 152)),
        "changed_empty": feed(vm, [], prior=(320, 240), descriptor=3, replacement=17),
        "changed_inside": feed(
            vm, rows, prior=(204, 152), descriptor=3, replacement=17
        ),
    }
    expected = [[7], [9, 62], [41], [9], [3], [17, 62]]
    require(
        [row["after"] for row in probes.values()] == expected, "prior behavior changed"
    )
    return probes


def score_trials(vm):
    out = {}
    for score in (
        0,
        1,
        6,
        7,
        8,
        9,
        10,
        11,
        15,
        16,
        31,
        32,
        255,
        256,
        16383,
        16384,
        32767,
        32768,
        65535,
    ):
        meta, x, y = vm.row(5, score)
        row = [meta | 0xC0F0, x | 0xABCD0000, y | 0x43210000]
        seq = vm.run([[row]] * 4)
        expected = arm.dr.model.decode([meta, x, y], vm.radii)
        require(
            all(f["history"] == [expected] for f in seq),
            "unexpected use of unused bits",
        )
        values = [f["published"][0][6] >> 16 for f in seq[1:]]
        require(
            values == [((score * n) & 65535) // n for n in (2, 3, 4)],
            "score averaging changed",
        )
        out[str(score)] = values
    return out


def correspondence(trial, published, refs):
    """Pair by geometry alone, then verify the level and score independently."""
    selected = trial["selected"]
    order = []
    gained = lost = 0

    def hit(box):
        return any(short.a.d.iou(box, t) >= 0.5 for t in refs)

    for row in published:
        post = row[:4]
        k = max(
            range(len(selected)), key=lambda j: short.a.d.iou(post, selected[j]["box"])
        )
        original = selected[k]["box"]
        require(
            short.a.d.iou(original, post) > 0.85
            and row[7] >> 24 == selected[k]["scale"]
            and row[6] >> 16 == trial["rows"][k][0] >> 16,
            "mismatched publication",
        )
        order.append(k)
        gained += hit(post) and not hit(original)
        lost += hit(original) and not hit(post)
    require(sorted(order) == list(range(len(selected))), "ambiguous assignment")
    return {
        "permutation": order,
        "first_changed": int(bool(order and order[0] != 0)),
        "first_before": int(bool(selected and hit(selected[0]["box"]))),
        "first_reordered": int(bool(order and hit(selected[order[0]]["box"]))),
        "first_published": int(bool(published and hit(published[0][:4]))),
        "gained": gained,
        "lost": lost,
    }


def replay_crowd(vm, source):
    samples = []
    for q in json.loads(source.read_bytes()):
        trial = bench.example(q)
        rows = trial["rows"]
        first, second = vm.run([rows] * 2)
        published = second["published"]
        require(
            not first["published"] and len(published) == len(rows),
            "unexpected publication count",
        )
        require(
            sorted(row[6] >> 16 for row in published)
            == sorted(w[0] >> 16 for w in rows),
            "published scores changed",
        )
        compare = correspondence(trial, published, q["refs"])
        # Change only the high halfword. The chosen rows stay in the same order.
        inverse = [[((1024 - (m >> 16)) << 16) | (m & 65535), x, y] for m, x, y in rows]
        flipped = vm.run([inverse] * 2)[-1]["published"]
        same_order = [r[:6] for r in flipped] == [r[:6] for r in published]
        inverse_check = correspondence(dict(trial, rows=inverse), flipped, q["refs"])
        require(
            same_order == (inverse_check["permutation"] == compare["permutation"]),
            "inverse order comparison disagreed",
        )
        keys = [arm.select.sort_key(h[3], h[4], h[0], h[8]) for h in second["history"]]
        for original, alternate in zip(
            compare["permutation"], inverse_check["permutation"]
        ):
            require(
                keys[original][:4] == keys[alternate][:4],
                "unequal distance or scale swapped",
            )
        matches = bench.measure([{"box": row[:4]} for row in published], q["refs"])
        samples.append(
            {
                "targets": len(q["refs"]),
                "shift": q["shift"],
                "luma_sha256": q["luma_sha256"],
                "rows": rows,
                "published": published,
                "hits": matches["hits"],
                "same_order_inverse_scores": same_order,
                "inverse_order": inverse_check["permutation"],
                "tied_case_keys": None if same_order else keys,
                **compare,
            }
        )
    return {
        "frames": len(samples),
        "published": sum(len(x["published"]) for x in samples),
        "hits": sum(x["hits"] for x in samples),
        "totals": {
            k: sum(row[k] for row in samples)
            for k in (
                "first_changed",
                "first_before",
                "first_reordered",
                "first_published",
                "gained",
                "lost",
                "same_order_inverse_scores",
            )
        },
        "samples": samples,
    }


def audit(boot, dat, crowd=None):
    vm = arm.Fixture(boot, dat, extra_regions=EXTRA)
    require(tuple(vm.radii) == short.RADII, "unexpected 2.15 radii")
    result = {
        "stock_regions": vm.regions,
        "bank": bank(vm),
        "score": score_trials(vm),
        "descriptor": descriptor_trials(vm),
        "prior": priors(vm),
        "configuration": {
            **{str(i): configuration(vm, i) for i in range(3)},
            "initial13": configuration(vm, initial=13),
            "packed": configuration(vm, packed=0x01020304),
        },
        "note": "Synthetic inputs. Only the CPU parts run in the VM.",
        "hardware_candidates": None,
    }
    if crowd:
        result["crowd"] = replay_crowd(vm, crowd)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("boot", type=Path)
    parser.add_argument("dat", type=Path)
    parser.add_argument("--crowd", type=Path)
    args = parser.parse_args()
    print(json.dumps(audit(args.boot, args.dat, args.crowd), sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
