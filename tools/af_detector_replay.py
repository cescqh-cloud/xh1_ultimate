"""Trace the X-H1 classifier, geometry and candidate ABI in a CPU-only VM."""

from __future__ import annotations

import argparse
import json
import struct
from contextlib import closing
from pathlib import Path

import unicorn as uc

if __package__:
    from . import af_detector_model as model
    from . import af_face_replay as base
    from . import af_window_replay as trial
else:
    import af_detector_model as model
    import af_face_replay as base
    import af_window_replay as trial


REG = 0xFFF71000
PYRAMID = REG + 0x80
GRID = REG + 0x280
READ = 0xC7EF48
INPUTS = [
    (640, 480, 0),
    (640, 240, 0),
    (416, 312, 0),
    (320, 240, 0),
    (800, 480, 0),
    (640, 480, 4),
    (640, 480, 8),
]


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def setup(c, mode=0, error=0):
    """Run ARM initialization. Stop the resource request before device I/O."""
    c.write(0x10E9404, "B", 255)  # cold resource cache
    c.write(0x10E9408, "B", 1)
    c.write(base.DRIVER + 14, "B", 3)
    c.write(0x259DE30, "6B", *([1] * 6))
    c.write(base.STATUS, "I", 0x01110111)
    reads = []

    def request():
        reads.append([c.reg(i) for i in range(4)])
        c.ret(error)  # never fabricate classifier data

    def orientation():
        c.write(c.reg(0), "B", 1)
        c.ret()

    c.hook(READ, request)
    for pc in (0xD3FFAC, 0x1AE8424, 0x1AE8534, 0x5780C):
        c.hook(pc, c.ret)  # OS, hardware bring-up, IRQ and diagnostic boundaries
    c.hook(0xCD3708, orientation)
    if error:
        return c.call(0x1AEABE8, mode)
    c.call(0x1AE9288)
    require(c.call(0x1AECDA4, 0, mode) == 0, "initialization failed")
    require(len(reads) == 1, "unexpected number of resource requests")
    return reads[0]


def tables(c):
    counts = c.read(REG + 0x470) + c.read(REG + 0x480, "4H") + c.read(REG + 0x4C0, "6H")
    pointers = [c.read(REG + 0x474, "3I")]
    for block, step, num in [(0x490, 16, 4), (0x4E0, 32, 6)]:
        for i in range(num):
            pointers.append(
                [c.read(REG + block + step * j + i * 4)[0] for j in range(3)]
            )
    return counts, pointers


def luts(c):
    gain_addr, tone_addr = c.read(REG + 0x20, "II")
    measured = c.read(gain_addr, "2048H")
    mismatches = sum(x != model.gain(j // 512, j % 512) for j, x in enumerate(measured))
    tone = bytes(c.cpu.mem_read(tone_addr, 256))
    return [
        {
            "address": gain_addr,
            "entries": len(measured),
            "gain_mismatches": mismatches,
            "sha256": trial.sha(struct.pack("<2048H", *measured)),
        },
        {
            "address": tone_addr,
            "entries": len(tone),
            "distinct": len(set(tone)),
            "nondecreasing": list(tone) == sorted(tone),
            "sha256": trial.sha(tone),
        },
    ]


def profile(image, mode):
    """Monitor the path until START, without a completion or synthetic result."""
    with closing(base.Camera(image)) as c:
        activity = {
            "frame_cpu_accesses": 0,
            "model_cpu_accesses": 0,
            "results_before_completion": 0,
        }
        both = uc.UC_HOOK_MEM_WRITE | uc.UC_HOOK_MEM_READ

        def watch(lo, size, name):
            def count(*_):
                activity[name] += 1

            c.watch(both, lo, lo + size - 1, count)

        c.cpu.mem_map(model.SLOT, model.RESOURCE_BYTES, base.RW)
        watch(model.SLOT, model.RESOURCE_BYTES, "model_cpu_accesses")
        watch(base.FRAME_B, trial.N, "frame_cpu_accesses")
        watch(base.RESULTS, 208, "results_before_completion")
        addresses = [[] for _ in range(16)]

        def observe(cpu, access, address, size, value, obj):
            if (address - PYRAMID) % 16 == 8:
                addresses[(address - PYRAMID) // 16].append(value)

        c.watch(uc.UC_HOOK_MEM_WRITE, PYRAMID, PYRAMID + 255, observe)
        request = setup(c, mode)
        cfg = model.layout(mode, *tables(c))
        outcome = c.submit(2, base.FRAME_B, state=4)
        require(
            outcome["pending"] == 1 and c.writes[-1] == [base.START, 1] and not c.queue,
            "expected exactly the pending state",
        )
        levels = []
        for i, pair in enumerate(addresses):
            require(len(pair) == 2, "unexpected pyramid write count")
            row = c.read(PYRAMID + 16 * i, "4H")
            w, h, link, pitch = row
            require(pitch == ((w + 128) // 128) * 128, "unexpected stride field")
            require(link == (i + 3 if i < 13 else 31), "unexpected link field")
            if i:
                _, height, _, last_pitch, first, final = levels[-1]
                span = height * last_pitch
                require(
                    pair == [first + span, final + span // 2], "pyramid spacing changed"
                )
            levels.append(row + pair)
        dims = [r[:2] for r in levels]
        search = []
        for i in range(10):
            origin, w, h, a, b, step, x, y = c.read(GRID + 24 * i, "I4H3I")
            require(origin == 0 and [w, h] == dims[i], "unexpected search rectangle")
            fields = [a, b, step, x, y]
            require(fields == model.search(dims, i), f"projection mismatch at {i}")
            search.append(fields)
        packed = c.read(REG + 0x274, "Q")[0]
        nibbles = [(packed >> (4 * i)) & 15 for i in range(15)]
        # Negative control only. The ROM offset need not be an SD file offset.
        off = request[1] - 0xF0000000
        region = image[off : off + request[2]]
        span = region[: cfg["bytes"]]
        require(len(span) == cfg["bytes"], "short file offset probe")
        return dict(
            cfg,
            flat_offset_probe={
                "offset": off,
                "table_span_nonzero_bytes": len(span) - span.count(0),
                "whole_region_nonzero_bytes": len(region) - region.count(0),
            },
            **activity,
            read=request,
            levels=levels,
            search=search,
            luts=luts(c),
            scale_words=c.read(REG + 0x274, "2I"),
            scale_nibbles=[n for n in nibbles if n != 15],
            setup_fields=c.read(REG + 0x60, "6I"),
            count_aux=c.read(REG + 0x488, "II") + c.read(REG + 0x4CC, "3I"),
        )


def input_trial(image, width, height, offset):
    with closing(base.Camera(image)) as c:
        setup(c)
        result = c.submit(2, base.FRAME_B + offset, width, height, state=4)
        return {
            "request": [width, height, offset],
            "driver_rc": result["driver_rc"],
            "descriptor": result["descriptor"],
            "registers": c.read(base.SIZE, "HHII"),
            "starts": c.writes.count([base.START, 1]),
            "width_flag": c.read(REG + 0x18)[0],
            "scale_pair": c.read(REG + 0x64, "HH"),
            "pending": result["pending"],
        }


def eye_buffer(image, state):
    """Compare the MOVD .eyc request, face source, and software eye sampler.

    Exercise the diagnostic branch in the VM and stop before the file service.
    Only the two diagnostic setting reads are changed, not the selected slot.
    """
    with closing(base.Camera(image)) as c:
        setup(c)
        c.cpu.mem_write(base.FRAME_B, bytes((17, 59, 109, 213)) * (trial.N // 4))
        c.cpu.mem_protect(base.FRAME_B, trial.N, uc.UC_PROT_READ)
        ready = c.submit(2, base.FRAME_B, state=state, eye=True)
        require(ready["pending"] == 1, "input not submitted")
        addr = c.read(base.SOURCE)[0]
        captures = []

        def diagnostic():
            captures.append([c.reg(i) for i in range(4)])
            c.ret()

        c.hook(0x1917174, diagnostic)
        c.hook(0x1A8F8E0, lambda: c.cpu.reg_write(base.arm.UC_ARM_REG_R0, 1))
        c.hook(0x1A8F8F0, lambda: c.cpu.reg_write(base.arm.UC_ARM_REG_R0, 128))
        c.call(0x1A8F8D0)
        require(
            len(captures) == 1 and captures[0][1] == addr == base.FRAME_B,
            "unmatched diagnostic frame",
        )
        require(image[0x1B3257C:0x1B32581] == b".eyc\0", "unexpected file type")
        c.watch(uc.UC_HOOK_MEM_READ, addr, addr + trial.N - 1, c.sample)
        dest = base.SCRATCH + 64
        c.write(base.SCRATCH, "HH", 320, 240)
        c.call(0x1AE74C4, dest, 32, 32, base.SCRATCH, 1024, 0, addr, 640, 480)
        samples = bytes(c.cpu.mem_read(dest, 1024))
        require(
            len(c.offsets) == 1024 and samples == bytes((17, 59)) * 512,
            "unexpected eye sample",
        )
        steps = {b - a for a, b in zip(c.offsets, c.offsets[32:])}
        require(len(steps) == 1, "inconsistent eye stride")
        return {
            "state": state,
            "input": addr,
            "args": captures[0],
            "byte_stride": steps.pop(),
            "read_lanes": [sum(p % 4 == j for p in c.offsets) for j in range(4)],
            "sample_prefix": list(samples[:8]),
        }


def radii_q7(image):
    return list(struct.unpack_from("<10H", image, 0x1C539CC))


def candidate_trial(image, rows, counter=None):
    """Supply only result words. Check the ARM conversion before further sorting."""
    radii = radii_q7(image)
    if counter is None:
        counter = len(rows)
    used = min(counter & 31, 10)
    if len(rows) != used:
        raise ValueError("wrong number of result records")
    expected = [model.decode(row, radii) for row in rows]
    with closing(base.Camera(image)) as c:
        setup(c)
        ready = c.submit(2, base.FRAME_B, state=4)
        require(ready["pending"] == 1, "candidate trial did not start")
        c.write(0x259D7B3, "B", 100)  # test size setting from the face replay
        c.write(base.RESULTS, "I", counter)
        for j, row in enumerate(rows):
            c.write(base.RESULTS + 16 + 12 * j, "3I", *row)
        observed = []

        def capture():
            n = c.read(base.HISTORY, "B")[0]
            require(n == used, "unexpected history count")
            observed.extend(
                c.read(base.HISTORY + 4 + j * 60, "Bx8H2B") for j in range(n)
            )

        c.hook(0x1AF1994, capture)
        c.call(0x1AE9588)
        c.dispatch(0x4B)
        require(
            c.result_reads == used * 3 and observed == expected, "ARM record mismatch"
        )
        c.write(0x1EFB764 + 0x64, "I", base.NOTIFY)
        c.write(base.VIDEO + 0x1D0, "I", base.PUBLISHED)
        c.dispatch(0x43)
        n = c.read(base.PUBLISHED)[0]
        require(n <= 10, "unexpected publication count")
        published = [c.read(base.PUBLISHED + 4 + 88 * j, "8I") for j in range(n)]
        return {
            "count_word": counter,
            "rows": rows,
            "reads": c.result_reads,
            "history": observed,
            "published": published,
        }


def replay(image, rows):
    """First-frame, state-4 replay of up to ten supplied 640x480 result records."""
    trial.validated(image)
    if not isinstance(rows, list) or len(rows) > 10:
        raise ValueError("supply a JSON list of up to ten records")
    radii = radii_q7(image)
    for row in rows:
        level, x, y, *_ = model.decode(row, radii)
        if x + 2 * radii[level] > 408 * 128 or y + 2 * radii[level] > 305 * 128:
            raise ValueError("replay limited to boxes within the tested grid")
    return candidate_trial(image, rows)


def examples(image):
    radii = radii_q7(image)

    def raw(x=204, s=300, level=0):
        r = radii[level]
        return [(s << 16) | level, x * 128 - r, 152 * 128 + 64 - r]

    cases = {
        "empty": [],
        "zero": [raw(s=0)],
        "twins": [raw(), raw()],
        "left_high": [raw(102, 600), raw(306, 1)],
        "right_high": [raw(102, 1), raw(306, 600)],
        "center_low": [raw(102, 600), raw(204, 1)],
        "flags": [[0x012C12F0, 0x55555E00, 0xAAAA4440]],
    }
    cases.update({f"level_{i}": [raw(level=i)] for i in range(10)})
    result = {k: candidate_trial(image, v) for k, v in cases.items()}
    result["twelve"] = candidate_trial(
        image, [raw(102 + i * 20, i) for i in range(10)], 12
    )
    result["wrap"] = candidate_trial(image, [], 32)
    return result


def run(image):
    digest = trial.validated(image)
    profiles = [profile(image, i) for i in range(3)]
    with closing(base.Camera(image)) as c:
        error = setup(c, error=-1)
    return {
        "release": base.RELEASES[digest],
        "sha256": digest,
        "hardware_read": None,
        "pixel_candidates": None,
        "resource_copy": "stubbed; no payload transferred",
        "ram_slot_zero": not any(image[model.SLOT : model.SLOT + model.RESOURCE_BYTES]),
        "read_error": error,
        "profiles": profiles,
        "relocation_hits": model.scan(image, profiles),
        "input_trials": [input_trial(image, *a) for a in INPUTS],
        "eyc": [eye_buffer(image, state) for state in (3, 4)],
        "synthetic": examples(image),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path, help="full Ultimate SD ffboot.bin")
    options = parser.add_mutually_exclusive_group()
    options.add_argument("--resource", type=Path, help="inspect a local resource block")
    options.add_argument(
        "--rows", type=Path, help="replay a JSON array of raw word triples"
    )
    parser.add_argument(
        "--mode", type=int, choices=range(3), default=0, help="resource mode"
    )
    args = parser.parse_args()
    image = args.image.read_bytes()
    try:
        digest = trial.validated(image)
        if args.rows:
            result = {
                "sha256": digest,
                "provided_rows": replay(image, json.loads(args.rows.read_text())),
                "pixel_candidates": None,
            }
        elif args.resource:
            p = profile(image, args.mode)
            result = {
                "sha256": digest,
                "mode": args.mode,
                "resource": model.inspect(args.resource.read_bytes(), p),
                "pixel_candidates": None,
            }
        else:
            result = run(image)
    except (ValueError, RuntimeError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
