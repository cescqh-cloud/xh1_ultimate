"""Offline, read-only X-H1 2.15 mode-0 resource checks. Emit statistics only."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np

if __package__:
    from . import af_detector_model as model
else:
    import af_detector_model as model

# Same stock release and byte representation as extract_film_profiles.py.
DAT_SIZE = 54_407_600
DAT_SHA256 = "98187635e5b3e8356fbd9ad91d2d9b45863f2b451d8ce04f3a418d06e99646d0"
RESOURCE_SHA256 = "3fbe7bd29bca34c01b060258c3c2602d15802251f0b66db075794443b6028653"
SOURCE = 0xF1450000
ROM_BASE = 0xF0000000
HEADER = 0x274
START = HEADER + SOURCE - ROM_BASE
END = START + model.RESOURCE_BYTES

# Metadata observed by af_detector_replay.profile on both SD builds at 550f203.
# Each row holds the count and three byte offsets relative to the RAM slot.
DESCRIPTORS = (
    (30, 0x2A648, 0x42990, 0x00258),
    (600, 0x02B18, 0x11B28, 0x00000),
    (50, 0x450C0, 0x1DE48, 0x45250),
    (600, 0x1CB88, 0x2A7A0, 0x11548),
    (50, 0x040C8, 0x00598, 0x43110),
    (750, 0x33DA0, 0x059C8, 0x44DD0),
    (100, 0x43148, 0x35510, 0x43468),
    (750, 0x04258, 0x1EAC8, 0x03DD8),
    (100, 0x00278, 0x434D0, 0x2A738),
    (750, 0x1B418, 0x36E10, 0x1B128),
    (100, 0x117A0, 0x01218, 0x11AC0),
)


def profile():
    counts = [row[0] for row in DESCRIPTORS]
    pointers = [[model.SLOT + offset for offset in row[1:]] for row in DESCRIPTORS]
    return model.layout(0, counts, pointers)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def find_all(data, p):
    """Repeat the existing 8-byte stride scanner for all possible origins."""
    view = memoryview(data)
    hits = []
    for phase in range(8):
        hits.extend(phase + pos for pos in model.scan(view[phase:], [p])[0])
    return sorted(hits)


def measure(blob, p):
    if len(blob) != model.RESOURCE_BYTES:
        raise ValueError("expected exactly one 384 KiB region")
    matched, varying = 0, 0
    level_counts = np.zeros(4, dtype=np.int64)
    small = []
    for group in p["groups"]:
        a, b, c = group["offsets"]
        n = group["count"]
        words = np.frombuffer(blob, "<u8", n, a)
        matched += int(np.count_nonzero(model.geometry_mask(words)))
        level_counts += np.bincount(((words >> 60) & 3).astype(np.int64), minlength=4)
        rows = np.frombuffer(blob, "u1", 64 * n, b).reshape(n, 64)
        varying += int(np.count_nonzero(np.ptp(rows, axis=1)))
        small.append(blob[c : c + n])
    field = b"".join(small)
    return {
        "digest_ok": sha(blob) == RESOURCE_SHA256,
        "geometry_matches": matched,
        "levels": level_counts[:3].tolist(),
        "invalid_level": int(level_counts[3]),
        "varying_rows_64": varying,
        "one_byte_range": [min(field), max(field)],
        "alignment_bytes": p["bytes"] - sum(p["counts"]) * sum(model.WIDTHS),
        "tail_ff_bytes": blob[p["bytes"] :].count(255),
    }


def verify(raw):
    if len(raw) != DAT_SIZE or sha(raw) != DAT_SHA256:
        raise ValueError(
            "expected X-H1 2.15 stock FWUP0015.DAT with matching size and SHA-256"
        )
    data = raw.translate(bytes(range(255, -1, -1)))
    p = profile()
    block = data[START:END]
    resource = model.inspect(block, p)
    stats = measure(block, p)
    hits = find_all(data, p)
    n = sum(p["counts"])
    if not (
        hits == [START]
        and stats["digest_ok"]
        and stats["geometry_matches"] == n
        and stats["varying_rows_64"] == n
        and stats["one_byte_range"] == [0, 63]
        and stats["tail_ff_bytes"] == len(block) - p["bytes"]
        and resource["nonconstant_groups"] == len(p["groups"])
    ):
        raise ValueError("stock mode-0 data did not match the reference measurements")
    controls = {"as_stored": measure(raw[START:END], p)}
    for label, delta in (
        ("no_header", -HEADER),
        ("minus_4", -4),
        ("plus_4", 4),
        ("plus_8", 8),
        ("mode1_as_mode0", 0x60000),
        ("mode2_as_mode0", 0xC0000),
    ):
        controls[label] = measure(data[START + delta : END + delta], p)
    return {
        "stock_sha256": DAT_SHA256,
        "file_bytes": len(raw),
        "source": hex(SOURCE),
        "destination": hex(model.SLOT),
        "file_span_half_open": [hex(START), hex(END)],
        "stored_sha256": sha(raw[START:END]),
        "decoded_bytes": len(block),
        "table_span_bytes": p["bytes"],
        "table_span_sha256": sha(block[: p["bytes"]]),
        "origins_checked": len(data) - p["bytes"] + 1,
        "hits": hits,
        "resource": resource,
        "measurements": stats,
        "controls": controls,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dat", type=Path, help="stock FWUP0015.DAT")
    args = parser.parse_args()
    try:
        if args.dat.stat().st_size != DAT_SIZE:
            raise ValueError("wrong file size for X-H1 2.15")
        report = verify(args.dat.read_bytes())
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
