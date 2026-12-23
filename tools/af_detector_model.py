"""Host calculations for X-H1 face research. No trained model or hardware inference."""

from __future__ import annotations

import hashlib
import math

import numpy as np

SLOT = 0x008F0000
RESOURCE_BYTES = 0x60000
WIDTHS = (8, 64, 1)


def layout(mode, counts, pointers):
    """Test the inferred widths against every adjacent start in address order."""
    if len(counts) != len(pointers) or not counts:
        raise ValueError("inconsistent table descriptors")
    groups, regions = [], []
    for i, (n, ptrs) in enumerate(zip(counts, pointers)):
        if not n and ptrs == [0, 0, 0]:
            continue
        # Modes 1 and 2 still set three pointers each for groups 2 and 4.
        # The gaps match their mode-0 capacity, although the count register is 0.
        capacity = 50 if mode in (1, 2) and i in (2, 4) and n == 0 else n
        if len(ptrs) != 3 or capacity <= 0:
            raise ValueError("incomplete table descriptor")
        offsets = [p - SLOT for p in ptrs]
        groups.append({"index": i, "count": capacity, "offsets": offsets})
        regions.extend((pos, width * capacity) for pos, width in zip(offsets, WIDTHS))
    end = 0
    for pos, size in sorted(regions):
        if pos != end:
            raise ValueError(f"gap or overlap near offset {pos:#x}")
        end += (size + 7) & ~7
    if not 0 < end <= RESOURCE_BYTES:
        raise ValueError("unexpected resource size")
    return {"mode": mode, "counts": counts, "groups": groups, "bytes": end}


def geometry_mask(words):
    """One falsifiable packing hypothesis, not a requirement for a real resource.

    Bits 60-61 select one of 32, 16 or 8. Six 10-bit points form three
    non-degenerate pairs. Bits 62-63 are unconstrained.
    """
    level = (words >> 60) & 3
    edge = 32 >> level
    valid = level < 3
    for shift in range(0, 60, 5):
        valid &= ((words >> shift) & 31) < edge
    for shift in range(0, 60, 20):
        valid &= ((words >> shift) & 1023) != ((words >> (shift + 10)) & 1023)
    return valid


def scan(data, profiles):
    """All 8-byte-aligned origins with 100% compatible geometry in all banks.

    Use a prefix sum so checking an origin costs O(number of banks). A match
    only nominates an offset for inspection. No score bytes are interpreted.
    """
    if len(data) >= 1 << 31:
        raise ValueError("scan expects a small offline resource or boot image")
    words = np.frombuffer(data, "<u8", len(data) // 8)
    errors = np.empty(len(words) + 1, dtype=np.uint32)
    errors[0] = 0
    np.cumsum(~geometry_mask(words), out=errors[1:])
    matches = []
    for cfg in profiles:
        size = (cfg["bytes"] + 7) // 8
        origins = np.arange(max(0, len(words) - size + 1), dtype=np.int32)
        for group in sorted(cfg["groups"], key=lambda g: -g["count"]):
            first = origins + group["offsets"][0] // 8
            origins = origins[errors[first] == errors[first + group["count"]]]
            if not origins.size:
                break
        matches.append((origins * 8).tolist())
    return matches


def inspect(blob, profile):
    """Summarize a caller-supplied resource, never serialize the tables."""
    if len(blob) not in (profile["bytes"], RESOURCE_BYTES):
        raise ValueError("provide one aligned table set or one 384 KiB resource")
    evidence = []
    for g in profile["groups"]:
        n = g["count"]
        a, b, c = g["offsets"]
        unique = [len(set(blob[p : p + n * w])) for p, w in zip((a, b, c), WIDTHS)]
        words = np.frombuffer(blob, "<u8", n, a)
        evidence.append(
            {
                "index": g["index"],
                "distinct_bytes": unique,
                "geometry_matches": int(geometry_mask(words).sum()),
                "count": n,
            }
        )
    return {
        "sha256": hashlib.sha256(blob).hexdigest(),
        "nonconstant_groups": sum(min(g["distinct_bytes"]) > 1 for g in evidence),
        "groups": evidence,
    }


def search(levels, i):
    """Compute the five variable search fields for a full frame at one scale."""
    width, height = levels[i]
    w0, h0 = levels[0]

    def ratio(j):
        w, h = levels[j]
        return min(256 * (w0 - 1) // (w - 1), 256 * (h0 - 1) // (h - 1))

    # ARM 0x1AE8F18 builds the affine mapping from the three root grids.
    step = ratio(i)
    correction = ratio(i % 3) * ((1 << (i // 3)) - 1) // 2
    x = (256 * (w0 - 1) - (width - 1) * step) // 2 + correction
    y = (256 * (h0 - 1) - (height - 1) * step) // 2 + correction
    # 0x1AF028C writes two related horizontal spans, not a candidate count.
    inner = 4 * (((width - 36) // 4 + 2) // 2)
    return [inner + 32, inner, step, x, y]


def decode(row, radii):
    """Predict the first 20 bytes of a history entry apart from one padding byte."""
    if (
        not isinstance(row, (tuple, list))
        or len(row) != 3
        or any(type(v) is not int or not 0 <= v < 2**32 for v in row)
    ):
        raise ValueError("expected three unsigned 32-bit words")
    meta, x, y = row
    level = meta & 15
    if level >= 10:
        raise ValueError("unverified scale")
    radius = radii[level]
    x &= 0xFFFF
    y &= 0xFFFF
    metric = ((2 * radius - 128) // 306) * 25 // 32
    return [
        level,
        x,
        y,
        (x + radius) & 0xFFFF,
        (y + radius) & 0xFFFF,
        metric,
        2 * radius,
        2 * radius,
        meta >> 16,
        meta >> 12 & 3,
        meta >> 8 & 15,
    ]


def gain(bank, i):
    """Reconstruct the four 512-entry inverse square-root tables exactly."""
    if bank not in range(4) or i not in range(512):
        raise ValueError("gain table index out of range")
    return min(2047, round((12288 >> bank) / math.sqrt(i))) if i else 2047
