"""Trace the calibrated mode-0 search regions and replay streamed proposals."""

from __future__ import annotations

import argparse
import json
from contextlib import closing
from pathlib import Path

import unicorn as uc

if __package__:
    from . import af_box_replay as arm
    from . import af_shortlist_bench as bench
    from . import af_shortlist_replay as previous
    from . import af_stream_select as stream
else:
    import af_box_replay as arm
    import af_shortlist_bench as bench
    import af_shortlist_replay as previous
    import af_stream_select as stream

base = arm.base
require = arm.dr.require
REG = arm.dr.REG
GRID = arm.dr.GRID
CONFIG = 0x259BFCC
EXTRA = previous.EXTRA + (
    (0x01C51D54, 0x01C51DD4),
    (0x01D01EB0, 0x01D02674),
)
MEMORY = 0x03A61000
MEMORY_BYTES = 0x60000
RESET = 0xFFF0A020
CALIBRATION = (0x8501, 0x8513, 0x8514, 0x8515, 0x8516)


def caller(cpu):
    return base.hex32(cpu.reg_read(base.arm.UC_ARM_REG_LR) - 4)


def grid(c, *, verify=True):
    dims = [c.read(REG + 0x80 + i * 16, "2H") for i in range(16)]
    require(tuple(map(tuple, dims)) == stream.a.d.SIZES, "unexpected source pyramid")
    rows = []
    for i in range(10):
        pos, w, h, a, b, step, x, y = c.read(GRID + 24 * i, "I4H3I")
        ox, oy = pos & 65535, pos >> 16
        inner = 4 * (((w - 36) // 4 + 2) // 2)
        expected_step, dx, dy = arm.dr.model.search(dims, i)[2:]
        require(
            not verify
            or (a, b, step, x, y)
            == (inner + 32, inner, expected_step, ox * step + dx, oy * step + dy),
            "unexpected widths or affine origin",
        )
        rows.append([ox, oy, w, h, a, b, step, x, y])
    return rows


def geometry(vm, state=4, *, preset=None, packed=None, scale_words=None):
    """Capture the search registers at START, then stimulate one bank read."""
    with closing(arm.Camera(vm.im)) as c:
        events = []
        working_memory_accesses = []
        profile = {}

        def finish_read(cpu, access, address, size, value, user):
            events.append(
                [
                    profile.get("phase", "init"),
                    access == uc.UC_MEM_WRITE,
                    base.hex32(address),
                    caller(cpu),
                ]
            )

        def start(cpu, access, address, size, value, user):
            if value == 1:
                profile["grid_at_start"] = grid(c)
                words = c.read(REG + 0x274, "2I")
                packed = words[0] | words[1] << 32
                profile["scale_words"] = list(map(base.hex32, words))
                profile["scale_nibbles"] = [
                    n for i in range(15) if (n := (packed >> (4 * i)) & 15) != 15
                ]
                profile["controls"] = {
                    base.hex32(REG + i): base.hex32(c.read(REG + i)[0])
                    for i in (
                        0x50,
                        0x54,
                        0x58,
                        0x560,
                        0x564,
                        0x570,
                        0x574,
                        0x578,
                        0x57C,
                    )
                }

        def memory_hit(cpu, access, address, size, value, user):
            working_memory_accesses.append([base.hex32(address), caller(cpu)])

        c.cpu.mem_map(MEMORY, MEMORY_BYTES, base.RW)
        c.watch(
            uc.UC_HOOK_MEM_READ | uc.UC_HOOK_MEM_WRITE,
            MEMORY,
            MEMORY + MEMORY_BYTES - 1,
            memory_hit,
        )
        c.watch(
            uc.UC_HOOK_MEM_READ | uc.UC_HOOK_MEM_WRITE,
            base.RESULTS,
            base.RESULTS + 207,
            finish_read,
        )
        c.watch(uc.UC_HOOK_MEM_WRITE, base.START, base.START + 3, start)
        if preset is not None:
            c.hook(0x1AEDFC0, lambda: c.cpu.reg_write(base.arm.UC_ARM_REG_R0, preset))
        if packed is not None:
            c.hook(0x1AEE15C, lambda: c.cpu.reg_write(base.arm.UC_ARM_REG_R0, packed))
        if scale_words is not None:
            c.hook(0x1AF011C, lambda: c.write(CONFIG + 0x7C, "2I", *scale_words))
        c.begin(vm.settings)
        settings = [c.call(0xD23A88, key) for key in CALIBRATION]
        profile.update(
            settings=dict(zip(map(hex, CALIBRATION), settings)),
            effective=[c.read(CONFIG + 0x709, "B")[0], *c.read(CONFIG + 0x721, "4B")],
            profile=c.read(CONFIG + 0x6E8, "B")[0],
            phase="submit",
            before=grid(c, verify=False),
        )
        sentinel = 0xABCD0010
        c.write(base.RESULTS, "I", sentinel)
        r = c.submit(2, base.FRAME_B, state=state)
        require(r["pending"] == 1 and r["driver_rc"] == 0, "submission failed")
        require(
            c.read(base.RESULTS) == [sentinel]
            and not events
            and not working_memory_accesses,
            "candidate or work memory access before the test completion",
        )
        profile["phase"] = "completion"
        # The first center and origin lie outside the default level-0 search
        # rectangle. The mocked chip can inject it to test the CPU reader.
        row = vm.row(0, 77, x=25, y=30)
        c.write(base.RESULTS, "I", 1)
        previous.write_rows(c, base.RESULTS + 16, [row])
        c.call(0x1AE9588)
        c.dispatch(0x4B)
        require(
            c.history == [arm.dr.model.decode(row, vm.radii)] and c.result_reads == 3,
            "unexpected CPU history",
        )
        require(
            [x[2] for x in events]
            == [base.hex32(base.RESULTS + i) for i in (0, 16, 20, 24)]
            and all(e[:2] == ["completion", False] for e in events),
            "unexpected bank accesses",
        )
        profile.pop("phase")
        profile.update(
            result_accesses=events,
            work_memory_accesses=working_memory_accesses,
            outside_search_read=row,
            decoded=c.history[0],
        )
        return profile


def recovery(vm):
    """Exercise the CPU save and restore around a modeled reset pulse."""
    low, size = REG + 8, 0x588
    pattern = [0xABCD0000 + i for i in range(size // 4)]
    empty = [0] * len(pattern)
    saved = []
    restored = []
    pulse = []
    accessed_results = []

    with closing(arm.Camera(vm.im)) as c:
        c.cpu.mem_map(MEMORY, 0x1000, base.RW)
        c.cpu.mem_map(RESET & ~0xFFF, 0x1000, base.RW)
        c.begin(vm.settings)
        c.write(low, f"{len(pattern)}I", *pattern)
        c.write(base.RESULTS, "I", 0x12345678)
        c.write(RESET, "I", 0x00800200)

        c.watch(
            uc.UC_HOOK_MEM_READ,
            low,
            low + size - 1,
            lambda cpu, ac, addr, *_: saved.append(addr),
        )
        c.watch(
            uc.UC_HOOK_MEM_WRITE,
            low,
            low + size - 1,
            lambda cpu, ac, addr, *_: restored.append(addr),
        )
        c.watch(
            uc.UC_HOOK_MEM_WRITE,
            RESET,
            RESET + 3,
            lambda cpu, ac, addr, n, val, _: pulse.append(val),
        )
        c.watch(
            uc.UC_HOOK_MEM_READ | uc.UC_HOOK_MEM_WRITE,
            base.RESULTS,
            base.RESULTS + 207,
            lambda cpu, ac, addr, *_: accessed_results.append(addr),
        )
        c.hook(0x1AE849C, lambda: c.write(REG, "I", 1))  # peripheral readiness

        def reset_model():
            c.write(low, f"{len(empty)}I", *empty)
            c.write(base.RESULTS, "I", 0)  # modeled reset, outside the CPU writes

        c.hook(0x1AE8510, reset_model)
        c.call(0x1AE847C)
        expected = list(range(low, low + size, 4))
        require(
            saved == restored == expected and not accessed_results,
            "unexpected reset access",
        )
        require(
            c.read(low, f"{len(pattern)}I")
            == c.read(MEMORY, f"{len(pattern)}I")
            == pattern
            and c.read(base.RESULTS) == [0]
            and pulse == [0x00800200, 0x00800A00],
            "save/restore mismatch",
        )
    return {
        "range": [base.hex32(low), base.hex32(low + size)],
        "words": len(pattern),
        "save_address": base.hex32(MEMORY),
        "pulse": list(map(base.hex32, pulse)),
        "cpu_result_accesses": len(accessed_results),
    }


def photo_trials(vm, path, policy):
    frames = []
    for q in json.loads(path.read_bytes()):
        inputs = bench.old.candidates({"items": q["raw"]})
        result = stream.select(inputs, policy)
        rows = result["rows"]
        first, second = vm.run([rows] * 2)
        published = second["published"]
        hit = bench.measure(result["selected"], q["refs"])["hits"]
        records = [{"box": p[:4]} for p in published]
        frames.append(
            {
                "grid": q["grid"],
                "shift": q["shift"],
                "luma_sha256": q["luma_sha256"],
                "rows": rows,
                "first": len(first["published"]),
                "published": published,
                "before_hits": hit,
                "after_hits": bench.measure(records, q["refs"])["hits"],
                "score_multiset_same": sorted(p[6] >> 16 for p in published)
                == sorted(r[0] >> 16 for r in rows),
            }
        )
    return {
        "frames": frames,
        "totals": {
            "before_boxes": sum(len(f["rows"]) for f in frames),
            "after_boxes": sum(len(f["published"]) for f in frames),
            "first_boxes": sum(f["first"] for f in frames),
            "before_hits": sum(f["before_hits"] for f in frames),
            "after_hits": sum(f["after_hits"] for f in frames),
            "score_multiset_same": sum(f["score_multiset_same"] for f in frames),
        },
    }


def audit(boot, dat, examples=()):
    policy = stream.Policy()
    vm = arm.Fixture(boot, dat, extra_regions=EXTRA)
    require(tuple(vm.radii) == stream.short.RADII, "unexpected mode-0 radii")
    profiles = {str(i): geometry(vm, i) for i in (1, 4, 12)}
    profiles.update(
        full=geometry(vm, preset=254),
        wide=geometry(vm, preset=255),
        first_level_full=geometry(vm, packed=0x15),
        fourth_level_preset0=geometry(vm, packed=0x54),
        ascending_words=geometry(vm, scale_words=(0x76543210, 0x0FFFFF98)),
    )
    stock = profiles["4"]["grid_at_start"]

    def addresses(config):
        return tuple(tuple(r[:4]) for r in profiles[config]["grid_at_start"])

    require(
        all(addresses(str(i)) == stream.STOCK for i in (1, 4, 12)), "wrong stock search"
    )
    require(
        addresses("full") == tuple((0, 0, w, h) for w, h in stream.a.d.SIZES[:10]),
        "wrong full search",
    )
    require(
        profiles["first_level_full"]["grid_at_start"][0]
        == profiles["full"]["grid_at_start"][0]
        and profiles["first_level_full"]["grid_at_start"][1:] == stock[1:],
        "level setting affected unrelated levels",
    )
    require(
        profiles["4"]["scale_nibbles"] == list(range(9, -1, -1)),
        "wrong scale field order",
    )
    ascending = profiles["ascending_words"]
    require(
        ascending["grid_at_start"] == stock
        and ascending["scale_nibbles"] == list(range(10))
        and ascending["decoded"] == profiles["4"]["decoded"],
        "scale words changed geometry or decoding",
    )
    return {
        "regions": vm.regions,
        "profiles": profiles,
        "recovery": recovery(vm),
        "photos": {p.name: photo_trials(vm, p, policy) for p in examples},
        "policy": vars(policy),
        "hardware_candidates": None,
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("boot", type=Path)
    p.add_argument("dat", type=Path)
    p.add_argument("cases", type=Path, nargs="*")
    args = p.parse_args()
    print(json.dumps(audit(args.boot, args.dat, args.cases), sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
