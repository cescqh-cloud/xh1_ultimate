"""Command-line entry point for offline coverage-preserving mosaics."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .stitch import (
    StitchInputError,
    alpha_composite,
    find_max_crop,
    load_session,
    read_frame,
    save_frame,
    save_mask,
    stitch_group,
    validate_offset_measurements,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sidecar", type=Path, help="JSON with aspect and frames[{path, offset}]")
    parser.add_argument("-o", "--out", type=Path, required=True)
    parser.add_argument("--report", type=Path, help="Write the JSON report here")
    parser.add_argument("--mask", type=Path, help="Write the binary coverage mask here")
    parser.add_argument("--check-offsets", action="store_true",
                        help="Require sidecar offsets to match texture registration")
    args = parser.parse_args(argv)

    outputs = [args.out]
    if args.report:
        outputs.append(args.report)
    if args.mask:
        outputs.append(args.mask)
    if len({path.resolve() for path in outputs}) != len(outputs):
        parser.error("Output paths must be distinct")
    if any(path.exists() for path in outputs):
        parser.error("Choose unused output paths")

    try:
        session = load_session(args.sidecar)
        frames = [read_frame(str(path)) for path in session["paths"]]
        offsets = session["offsets"]
        if args.check_offsets:
            measurements = validate_offset_measurements(frames, offsets)
            image, report = stitch_group(
                frames, offsets=offsets, aspect=session["aspect"], check_offsets=True
            )
        else:
            crop = find_max_crop(offsets, frames[0].shape[1], frames[0].shape[0], session["aspect"])
            image, coverage, report = alpha_composite(frames, offsets, crop)
            measurements = [(0.0, 0.0, 1.0)]  # sidecar offsets are unverified
        report["sidecar"] = {
            "path": str(args.sidecar),
            "aspect": list(session["aspect"]),
            "offsets_verified": args.check_offsets,
        }
        report["registration"] = [list(item) for item in measurements]
        report["coverage_pixels"] = int(image.shape[0] * image.shape[1])
        save_frame(str(args.out), image)
        if args.mask:
            crop = tuple(report["output"]["crop"])
            _, coverage, _ = alpha_composite(frames, offsets, crop)
            save_mask(str(args.mask), coverage)
        if args.report:
            args.report.write_text(
                json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        return 0
    except (OSError, ValueError, StitchInputError) as error:
        print(str(error), file=sys.stderr)
        return 2
