"""Replay 2.15 CPU box processing in a VM with a synthetic clock and result bank."""

from __future__ import annotations

import argparse
import json
import struct
from contextlib import closing
from pathlib import Path

import unicorn as uc

if __package__:
    from . import af_box_select as select
    from . import af_detector_replay as dr
else:
    import af_box_select as select
    import af_detector_replay as dr

base = dr.base
stock = select.a.d.stock
CFG = 0x259D7A8
SETTINGS = 0x5000000  # artificial read-only VM mapping
RANGES = (
    (0xD23A00, 0xD24000),
    (0x1918C00, 0x191B500),
    (0x1AE7000, 0x1AF5500),
    (0x1BD7294, 0x1BD729D),
    (0x1C5337C, 0x1C53B00),
)


def width_update(previous, delta):
    """Predict the conditional width store at 0x1AF2874, in Q7.

    With settings 16 and 8 the intermediate half-delta branch is unreachable.
    The input delta is the signed halfword, after temporal averaging.
    """
    if abs(delta) < 16 * 82:
        return previous
    return (previous + (328 if delta >= 0 else -328)) & 0xFFFF


def motion_length(dx, dy):
    """ARM integer iteration at 0x1AEA294. Comparisons use low 32-bit products."""

    def signed32(x):
        return base.signed(x & 0xFFFFFFFF)

    n = signed32(dx * dx + dy * dy)
    if n == 0:
        return 0
    # Displacements of associated faces in this experiment have a positive sum.
    if n < 0:
        raise ValueError("motion outside the confirmed history range")
    r = 1
    for _ in range(51):
        r = (r + n // r) // 2
        if signed32(r * r) <= n < signed32((r + 1) * (r + 1)):
            break
    return r


def center_step(slot, extra, delta, previous):
    """Position filter under the measured DAT settings. Truncate towards zero."""
    length = motion_length(*delta)
    dot = sum(1 if (d >= 0) == (last >= 0) else -1 for d, last in zip(delta, previous))
    active = length > 18 * 82 and dot >= 0
    cap = (16 + 5 * slot + extra) * 82
    gain = min(100, 100 * cap // length) if active else 0
    sx, sy = ((1 if d >= 0 else -1) * (abs(d) * gain // 100) for d in delta)
    return length, dot, int(active), gain, sx, sy


class Camera(base.Camera):
    now = 100_000

    def hook(self, pc, fn):
        # Use the actual settings readers, including for calibration startup.
        if pc not in (0xD23D18, 0xD23A88):
            super().hook(pc, fn)

    def tick(self):
        self.write(self.reg(0), "I", self.now)
        self.ret()

    def begin(self, settings):
        self.cpu.mem_map(SETTINGS, len(settings), uc.UC_PROT_READ)
        self.cpu.mem_write(SETTINGS, settings)
        self.write(0x116B728, "I", SETTINGS)
        self.call(0x1AEDBCC)
        dr.setup(self)
        dr.require(
            self.read(CFG + 11, "4B") == [100, 95, 95, 1]
            and self.read(CFG + 17, "4B") == [255, 5, 0, 0]
            and self.read(CFG + 45, "5B") == [18, 16, 5, 16, 8],
            "unexpected CPU settings",
        )
        self.hook(0x1AECA5C, self.sort_start)
        self.hook(0x1AECBE0, self.sort_keys)
        self.hook(0x1AECBE4, self.sort_end)
        self.hook(0x1AEAD18, lambda: self.branches.append(self.reg(0)))
        self.hook(0x1AF1994, self.capture)
        self.hook(0x1AF2820, self.before_width)
        self.hook(0x1AF2874, self.after_width)
        self.hook(0x1AEA370, self.center_input)
        self.hook(0x1AEA414, self.center_output)
        self.hook(0x1AEAD54, self.left_gate)
        self.hook(0x1AED464, lambda: self.gate_result(0))
        self.hook(0x1AED49C, lambda: self.gate_result(1))
        for pc in (0x1AF24CC, 0x1AF24EC, 0x1AF29B8):
            self.hook(pc, lambda pc=pc: self.snapshot(pc))

    def left_gate(self):
        self.gate = (self.reg(5), self.reg(6))

    def gate_result(self, slot):
        self.left_checks.append([slot, *self.gate, self.reg(0)])

    def before_width(self):
        d = self.reg(0)
        self.update = (self.reg(2), d - 65536 if d >= 32768 else d)

    def after_width(self):
        width = self.reg(3)
        dr.require(width == width_update(*self.update), "width update mismatch")
        self.widths.append([*self.update, width])

    def center_input(self):
        slot, extra = self.reg(0), self.reg(3)
        x, y, px, py = self.read(self.reg(2) + 4, "2H4x2i")
        dx, dy = base.signed(self.reg(12)), base.signed(self.reg(5))
        length, dot, rc, gain, sx, sy = center_step(slot, extra, (dx, dy), (px, py))
        dr.require(
            length == self.reg(6) and dot == base.signed(self.reg(8)),
            "motion length or direction mismatch",
        )
        self.next_center = (self.reg(1), rc, (x + sx) & 65535, (y + sy) & 65535)
        self.centers.append([slot, dx, dy, length, dot, extra, gain, sx, sy])

    def center_output(self):
        addr, rc, x, y = self.next_center
        dr.require(
            self.reg(0) == rc and self.read(addr, "2H") == [x, y],
            "center motion mismatch",
        )

    def snapshot(self, pc):
        if self.read(base.FACES, "B")[0]:
            self.first_record[base.hex32(pc)] = self.read(base.FACES + 80, "10H")

    def capture(self):
        self.history = [
            self.read(base.HISTORY + 4 + i * 60, "Bx8H2B")
            for i in range(self.read(base.HISTORY, "B")[0])
        ]

    def sort_start(self):
        self.source = self.reg(0) + 4
        self.active = self.reg(1)
        self.count = self.read(self.source - 4, "B")[0]

    def predicted(self):
        keys = []
        for i in range(self.count):
            p = self.source + i * 160
            x, y = self.read(p + 76, "HH")
            level = self.read(p + 158, "B")[0]
            score = self.read(p + 90, "H")[0]
            marked = self.read(p + 96, "B")[0] == 1
            keys.append(
                select.sort_key(x, y, level, score, int(not (self.active and marked)))
            )
        return keys

    def sort_keys(self):
        keys = [self.read(self.reg(3) + 20 * j, "5I") for j in range(self.reg(1))]
        dr.require(keys == self.predicted(), "sort key mismatch")
        self.sorts.append(
            {"address": base.hex32(self.source), "flag": self.active, "keys": keys}
        )

    def sort_end(self):
        if self.count > 1:
            dr.require(
                self.predicted() == sorted(self.sorts[-1]["keys"], key=select.order),
                "sort order mismatch",
            )

    def frame_result(self, rows, radii):
        if len(rows) > 10:
            raise ValueError("at most ten triples per frame")
        expected = []
        for row in rows:
            rec = dr.model.decode(row, radii)
            i, x, y = rec[:3]
            if (
                rec[9] >= 3
                or rec[10] >= 12
                or x + 2 * radii[i] > 408 * 128
                or y + 2 * radii[i] > 305 * 128
            ):
                raise ValueError("outside tested grid or pose range")
            expected.append(rec)
        self.actor = 0x43
        self.widths = []
        self.centers = []
        self.left_checks = []
        self.first_record = {}
        self.sorts = []
        self.branches = []
        self.history = []
        ready = self.submit(2, base.FRAME_B, state=4)
        dr.require(
            ready["pending"] == 1 and self.read(base.DRIVER + 14, "B") == [0],
            "expected mode 0 submission",
        )
        self.result_reads = 0
        self.write(base.RESULTS, "I", len(rows))
        for j, r in enumerate(rows):
            self.write(base.RESULTS + 16 + j * 12, "3I", *r)
        self.call(0x1AE9588)
        self.dispatch(0x4B)
        dr.require(
            self.history == expected and self.result_reads == len(rows) * 3,
            "input history mismatch",
        )
        self.write(0x1EFB764 + 0x64, "I", base.NOTIFY)
        self.write(base.VIDEO + 0x1D0, "I", base.PUBLISHED)
        self.dispatch(0x43)
        n = self.read(base.PUBLISHED)[0]
        dr.require(n <= 10, "unexpected count")
        return {
            "tick": self.now,
            "rows": rows,
            "history": self.history,
            "first_record": self.first_record,
            "width_updates": self.widths,
            "center_inputs": self.centers,
            "left_checks": self.left_checks,
            "sorts": self.sorts,
            "branches": self.branches,
            "published": [
                self.read(base.PUBLISHED + 4 + i * 88, "8I") for i in range(n)
            ],
        }


class Fixture:
    def __init__(self, boot, dat, *, extra_regions=()):
        import extract_film_profiles as fw

        self.im = boot.read_bytes()
        dr.trial.validated(self.im)
        self.radii = dr.radii_q7(self.im)
        raw = dat.read_bytes()
        if len(raw) != stock.DAT_SIZE or stock.sha(raw) != stock.DAT_SHA256:
            raise ValueError("expected the verified 2.15 DAT")
        layout = next(x for x in fw.LAYOUTS if x.sha256 == stock.DAT_SHA256)
        decoded = raw.translate(bytes(range(255, -1, -1)))
        self.settings = decoded[
            layout.calibration_dat : layout.calibration_dat + 0x4A000
        ]
        self.regions = {}
        for start in layout.packed_segments:
            seg = fw.unpack_segment(decoded, start)
            for a, b in RANGES + extra_regions:
                if seg.base <= a < b <= seg.base + len(seg.data):
                    chunk = seg.data[a - seg.base : b - seg.base]
                    dr.require(chunk == self.im[a:b], "SD and stock code differ")
                    self.regions[base.hex32(a)] = {
                        "length": b - a,
                        "sha256": stock.sha(chunk),
                    }
        dr.require(
            len(self.regions) == len(RANGES + extra_regions), "missing stock regions"
        )

    def row(self, level, score=87, x=204, y=152.5, pose=0, roll=0):
        if not (
            0 <= level < 10 and 0 <= score < 65536 and 0 <= pose < 3 and 0 <= roll < 12
        ):
            raise ValueError("invalid result metadata")
        r = self.radii[level]
        u, v = round(x * 128) - r, round(y * 128) - r
        if not (0 <= u <= 408 * 128 - 2 * r and 0 <= v <= 305 * 128 - 2 * r):
            raise ValueError("outside grid")
        return [score << 16 | pose << 12 | roll << 8 | level, u, v]

    def run(self, seq, step=33):
        result = []
        with closing(Camera(self.im)) as c:
            c.begin(self.settings)
            for i, rows in enumerate(seq):
                c.now = 100_000 + i * step
                result.append(c.frame_result(rows, self.radii))
        return result

    def unproject(self, c):
        """Reverse the rounded host projection. Pose and roll are placeholders."""
        x, y, w, h = c["box"]
        level = c["scale"]
        r = self.radii[level]
        if (
            abs(2 * r * 640 / (408 * 128) - w) > 0.001
            or abs(2 * r * 480 / (305 * 128) - h) > 0.001
        ):
            raise ValueError("expected an original projected window")
        u = round(x * 408 * 128 / 640)
        v = round(y * 305 * 128 / 480)
        if not (0 <= u <= 408 * 128 - 2 * r and 0 <= v <= 305 * 128 - 2 * r):
            return None
        return self.row(level, c["scores"][1], (u + r) / 128, (v + r) / 128)

    def settled_switch(self, anchor, primary):
        """Start the switch after four repeated anchors establish a track."""
        rows = self.run([[anchor]] * 4 + [[primary]] * 12)
        dr.require(all(f["published"] for f in rows[1:4]), "missing warm-up")
        return rows[4:]

    def photographs(self, bench):
        """Inject one pair per photo. Never submit pixels or infer bank pose codes."""
        out = {}
        for name, q in sorted(bench["level_images"].items()):
            if abs(q["pan"]) < 45:
                continue
            ref = q["ref"]
            g = q["groups"][0] if q["groups"] else None
            if not g:
                out[name] = {"ref": ref, "missing": True}
                continue
            raw, new = [self.unproject(g[k]) for k in ("anchor", "primary")]
            entry = {"ref": ref, "anchor": raw, "primary": new}
            out[name] = entry
            if new is not None:
                entry["new_twice"] = self.run([[new]] * 2)[1]["published"]
            if raw is None or new is None:
                continue
            entry["old_twice"] = self.run([[raw]] * 2)[1]["published"]
            # Same image twice. Use independent initial states for each test.
            repeated = self.run([[raw, new]] * 2)[1]
            entry["pair"] = repeated["published"]
            entry["sorts"] = repeated["sorts"]
            switched = self.run([[raw]] + [[new]] * 12)
            entry["width_updates"] = [w for f in switched for w in f["width_updates"]]
            entry["center_updates"] = [v for f in switched for v in f["center_inputs"]]
            warmed = self.settled_switch(raw, new)
            entry["settled_centers"] = [v for f in warmed for v in f["center_inputs"]]
            entry["settled_widths"] = [w for f in warmed for w in f["width_updates"]]
            entry["missing_after_four"] = [
                n for n, f in enumerate(warmed, 1) if not f["published"]
            ]
            if entry["missing_after_four"]:
                # Hold scores, radii, timing and relative motion fixed.
                a, b = raw.copy(), new.copy()
                a[1] += 16 * 128
                b[1] += 16 * 128
                shifted = self.settled_switch(a, b)
                entry["edge_control"] = {
                    "shift_dx_q7": 16 * 128,
                    "checks": [f["left_checks"] for f in warmed],
                    "shifted_checks": [f["left_checks"] for f in shifted],
                    "shifted_counts": [len(f["published"]) for f in shifted],
                }
            for n in (1, 2, 4, 8, 12):
                entry[f"after_four_{n}"] = warmed[n - 1]["published"]
                entry[f"new_after_old_{n}"] = switched[n]["published"]

        def report(key):
            cases = [
                q
                for q in out.values()
                if "pair" in q or (key == "new_all" and "new_twice" in q)
            ]
            field = "new_twice" if key == "new_all" else key
            scores = [
                [select.a.d.iou(c[:4], q["ref"]) for c in q[field]] for q in cases
            ]
            return {
                "n": len(cases),
                "present": sum(bool(s) for s in scores),
                "first": sum(bool(s) and s[0] >= 0.5 for s in scores),
                "hits": sum(max(s, default=0) >= 0.5 for s in scores),
                "count": sum(map(len, scores)),
            }

        return {
            "note": "Synthetic injection. No chip pixels. Use the first cluster, raw long sum as the score, pose=roll=0. 33 ticks between submissions. The switch series starts with one anchor (new_after_old) or four (after_four) then twelve repeats of the primary. Do not clip out-of-grid anchors. new_all includes valid primaries even if their anchor is invalid.",
            "totals": {
                k: report(k)
                for k in (
                    "new_all",
                    "old_twice",
                    "new_twice",
                    "pair",
                    "new_after_old_1",
                    "new_after_old_2",
                    "new_after_old_4",
                    "new_after_old_8",
                    "new_after_old_12",
                    "after_four_1",
                    "after_four_2",
                    "after_four_4",
                    "after_four_8",
                    "after_four_12",
                )
            },
            "images": out,
        }

    def geometry(self):
        """Trace the publication branch. Probe other helper modes separately."""
        records = []
        results = []
        with closing(Camera(self.im)) as c:
            c.begin(self.settings)
            cfg = c.read(CFG, "54B")
            for i in range(2):
                c.now += 33
                c.frame_result([self.row(5)], self.radii)
            # Use one confirmed centered face for all direct calls.
            p = base.FACES + 4
            original = c.read(p, "10H")
            for pose in range(3):
                for roll in range(12):
                    c.write(p + 16, "BB", pose, roll)
                    rects = []
                    for k in range(9):
                        rc = c.call(
                            0x1AEAD18, k, p, base.SCRATCH + 8, base.SCRATCH, 1, 0
                        )
                        dr.require(rc == 0, "rectangle helper rejected face")
                        rects.append(c.read(base.SCRATCH, "4H"))
                    results.append({"pose": pose, "roll": roll, "rectangles": rects})
        for pose in range(3):
            for roll in range(12):
                rows = [self.row(i, 100 - i, pose=pose, roll=roll) for i in range(10)]
                frame = self.run([rows, rows])[1]
                out = frame["published"]
                dr.require(
                    [c[7] >> 24 for c in out] == list(reversed(range(10))),
                    "expected all scales",
                )
                dr.require(
                    frame["branches"] == [3] * 40, "unexpected publication branch"
                )
                boxes = [r[:6] for r in reversed(out)]
                if records:
                    dr.require(
                        boxes == records[0]["rectangles"], "unexpected pose adjustment"
                    )
                records.append({"pose": pose, "roll": roll, "rectangles": boxes})
        return {
            "cfg_bytes": cfg,
            "source_record": original,
            "direct_modes_0_to_8_q7": results,
            "state4_mode3_by_level_640": records,
        }

    def trials(self):
        r = self.row
        sequences = {}
        for name, rows in {
            "duplicate": [r(5, 3), r(5, 151)],
            "adjacent": [r(3, 151), r(4, 3), r(5, 1)],
            "reversed_adjacent": [r(5, 1), r(4, 3), r(3, 151)],
            "priority": [
                r(7, 65535, x=220),
                r(3, 1),
                r(4, 90, x=202),
                r(5, 0, x=202),
                r(4, 120, x=202),
            ],
            "centered": [r(i, 100 - i) for i in range(10)],
            "near_edge": [r(3, x=33, y=33), r(3, x=375, y=272)],
        }.items():
            sequences[name] = self.run([rows] * 2)
        sequences["step_down"] = self.run([[r(7, 146)]] + [[r(6, 81, x=207)]] * 12)
        sequences["step_up"] = self.run([[r(6, 81)]] + [[r(7, 146)]] * 12)
        sequences["alternating"] = self.run([[r(7)], [r(6)]] * 4)
        sequences["dropout"] = self.run([[r(5)]] * 6 + [[]] * 5)
        for dx in (11, 12, 14, 25):
            sequences[f"center_dx_{dx}"] = self.run(
                [[r(5)]] * 2 + [[r(5, x=204 + dx)]] * 4
            )
        for d in (1476, 1477):
            sequences[f"boundary_dx_q7_{d}"] = self.run(
                [[r(5)]] * 2 + [[r(5, x=204 + d / 128)]]
            )
        sequences["diagonal"] = self.run(
            [[r(5)]] * 2 + [[r(5, x=229, y=157)]] * 3 + [[r(5, x=194, y=134)]] * 4
        )
        for t in [0, 1, 33, 319, 320, 479, 480, 481]:
            sequences[f"ticks_{t}"] = self.run([[r(3, 151)], [r(3, 80)]], step=t)
        for arg, values in {
            "level": [3, 4, 5, 6, 7],
            "roll": [0, 1, 3, 4, 8, 9, 11],
            "pose": [0, 1, 2],
        }.items():
            for v in values:
                q = {"level": 3, "score": 80}
                q[arg] = v
                sequences[f"{arg}_{v}"] = self.run(
                    [[r(3, 151, pose=1 if arg == "pose" else 0)], [r(**q)]]
                )
        diameters = list(struct.unpack_from("<10H", self.im, 0x1C539E0))
        boundaries = []
        for i, j in (
            (0, 0),
            (3, 3),
            (3, 4),
            (4, 3),
            (3, 5),
            (5, 5),
            (6, 6),
            (7, 7),
            (8, 8),
        ):
            cut = ((diameters[i] + diameters[j]) // 2) ** 2 * 50 // 100
            dx = 0
            while dx**2 < cut:
                dx += 1
            for delta in (dx - 1, dx):
                x = 204 - delta // 2
                f = self.run([[r(i, 151, x=x)], [r(j, 80, x=x + delta)]])[1]
                score = f["published"][0][6] >> 16
                dr.require(
                    score == (115 if delta**2 < cut else 80), "spatial gate mismatch"
                )
                boundaries.append([i, j, cut, delta, score])
        return {
            "radii_q7": self.radii,
            "left_check_columns": [
                "slot",
                "cx_q7",
                "left_extent_q7",
                "geometry_return",
            ],
            "width_columns": [
                "previous_q7",
                "averaged_minus_previous_q7_signed",
                "stored_q7",
            ],
            "center_columns": [
                "slot",
                "dx_q7",
                "dy_q7",
                "computed_length",
                "sign_dot_product",
                "extra",
                "step_percent",
                "output_dx_q7",
                "output_dy_q7",
            ],
            "diameters": diameters,
            "spatial_columns": [
                "previous",
                "current",
                "strict_d2_threshold",
                "dx",
                "published_score",
            ],
            "spatial": boundaries,
            "sequences": sequences,
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("boot", type=Path)
    parser.add_argument("dat", type=Path)
    parser.add_argument(
        "--boxes", type=Path, help="also replay the saved level profile pairs"
    )
    args = parser.parse_args()
    try:
        fixture = Fixture(args.boot, args.dat)
        result = dict(
            verified_regions=fixture.regions,
            geometry=fixture.geometry(),
            **fixture.trials(),
            note="CPU with stock settings data, synthetic state 4 and advancing time. Hardware completion and candidate words injected. No measured device results.",
            hardware_candidates=None,
        )
        if args.boxes:
            result["photos"] = fixture.photographs(json.loads(args.boxes.read_bytes()))
    except (ValueError, OSError, RuntimeError) as e:
        parser.error(str(e))
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
