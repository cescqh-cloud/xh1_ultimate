"""Coverage-preserving translation utilities for offline X-H1 mosaic captures."""

from __future__ import annotations

import json
import math
import struct
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

__all__ = [
    "StitchInputError",
    "align_shift",
    "alpha_composite",
    "covered_bounds",
    "find_max_crop",
    "load_session",
    "read_frame",
    "read_mask",
    "save_frame",
    "save_mask",
    "stitch_group",
    "validate_frame_group",
    "validate_offset_measurements",
]


class StitchInputError(ValueError):
    """Raised when input frames do not justify a coverage extension."""


def _gray(frame: np.ndarray) -> np.ndarray:
    if frame.ndim == 3:
        return cv2.cvtColor(frame, cv2.COLOR_RGB2GRAY)
    return frame


def _coarse_shift(reference: np.ndarray, image: np.ndarray) -> tuple[float, float]:
    """Estimate a non-circular offset and reject competing correlation peaks."""
    height, width = reference.shape
    shape = (2 * height, 2 * width)
    spectra = []
    for plane in (reference, image):
        detail = plane - cv2.GaussianBlur(plane, (0, 0), 2.0)
        if not float(detail.std()) > 1e-6:
            raise StitchInputError("Frames have no registrable texture")
        spectrum = np.fft.rfft2(detail, s=shape, axes=(0, 1))
        auto = np.fft.irfft2(np.abs(spectrum) ** 2, s=shape, axes=(0, 1))
        auto = np.fft.fftshift(auto) / auto[0, 0]
        auto[height-5:height+6, width-5:width+6] = 0
        if float(auto.max()) >= 0.78:
            raise StitchInputError("Periodic texture makes the registration ambiguous")
        spectra.append(spectrum)
    cross = spectra[0] * spectra[1].conj()
    magnitude = np.abs(cross)
    cross /= magnitude + max(1e-12, 0.1 * float(np.median(magnitude)))
    response = np.fft.fftshift(np.fft.irfft2(cross, s=shape, axes=(0, 1)))
    y, x = np.unravel_index(response.argmax(), response.shape)
    peak = float(response[y, x])
    rms = float(response.std())
    response[max(0, y-3):y+4, max(0, x-3):x+4] = 0
    runner_up = max(1e-12, float(response.max()))
    if not (peak >= 10 * rms and peak >= 1.55 * runner_up):
        raise StitchInputError("Registration peak is ambiguous or too weak")
    return float(x - width), float(y - height)


def _refine_shift(
    reference: np.ndarray, image: np.ndarray, offset: tuple[float, float],
) -> tuple[float, float, float]:
    """Refine translation in a distributed grid and check for spatial drift."""
    height, width = reference.shape
    radius = 3
    dx, dy = map(round, offset)
    sw, sh = width - abs(dx) - 2 * radius, height - abs(dy) - 2 * radius
    columns = 4 if sw >= 48 else 3
    side = min(sw // columns, sh // 3, 96)
    if side < 12:
        raise StitchInputError("Insufficient overlap for local registration")
    x0, y0 = max(dx, 0) + radius, max(dy, 0) + radius
    xs = np.linspace(x0, x0 + sw - side, columns, dtype=int)
    ys = np.linspace(y0, y0 + sh - side, 3, dtype=int)
    shifts, sites, scores = [], [], []

    def vertex(previous, peak, following):
        curvature = 2.0 * peak - previous - following
        return 0.5 * (following - previous) / curvature if curvature > 1e-8 else 0.0

    for y in ys:
        for x in xs:
            tile = reference[y:y+side, x:x+side]
            if float(tile.std()) <= 1e-5:
                continue
            rx, ry = x - dx - radius, y - dy - radius
            region = image[ry:ry+side+2*radius, rx:rx+side+2*radius]
            correlation = cv2.matchTemplate(region, tile, cv2.TM_CCOEFF_NORMED)
            iy, ix = np.unravel_index(correlation.argmax(), correlation.shape)
            peak = float(correlation[iy, ix])
            if ix in (0, 2*radius) or iy in (0, 2*radius) or peak < 0.72:
                continue
            sx = ix + vertex(correlation[iy, ix-1], peak, correlation[iy, ix+1])
            sy = iy + vertex(correlation[iy-1, ix], peak, correlation[iy+1, ix])
            shifts.append((dx + radius - sx, dy + radius - sy))
            sites.append((x / width, y / height, 1.0))
            scores.append(peak)

    if len(shifts) < math.ceil(columns * 3 * 0.75):
        raise StitchInputError("Too few matching texture regions for translation")
    estimates = np.asarray(shifts)
    center = np.median(estimates, axis=0)
    residual = np.linalg.norm(estimates - center, axis=1)
    grid = np.asarray(sites)
    trend = grid @ np.linalg.lstsq(grid, estimates, rcond=None)[0]
    if float(residual.max()) > 0.95 or np.linalg.norm(np.ptp(trend, axis=0)) > 1.15:
        raise StitchInputError("Translation-only model rejected: rotation or parallax")
    return float(center[0]), float(center[1]), float(np.median(scores))


def align_shift(
    reference: np.ndarray,
    image: np.ndarray,
    *,
    search_radius: int | None = None,
    min_confidence: float = 0.8,
) -> tuple[float, float, float]:
    """Place image in reference coordinates using coarse and local registration.

    Confidence is the median local normalized correlation. The optional radius
    applies to the estimate on each axis at native resolution.
    """
    ref, cur = (_gray(frame).astype(np.float32, copy=False) for frame in (reference, image))
    if ref.shape != cur.shape:
        raise StitchInputError("Frame dimensions differ")
    if ref.ndim != 2 or min(ref.shape) < 64:
        raise StitchInputError("Frames are too small for registration")
    if search_radius is not None and search_radius < 1:
        raise StitchInputError("Search radius must be positive")
    sizes = [ref.shape[::-1]]
    while max(sizes[-1]) > 480:
        sizes.append(tuple(max(64, (dimension + 1) // 2) for dimension in sizes[-1]))

    offset = None
    previous = sizes[-1]
    for size in reversed(sizes):
        a, b = (ref, cur) if size == sizes[0] else (
            cv2.resize(ref, size, interpolation=cv2.INTER_AREA),
            cv2.resize(cur, size, interpolation=cv2.INTER_AREA),
        )
        if offset is None:
            offset = _coarse_shift(a, b)
        else:
            offset = tuple(d * n / p for d, n, p in zip(offset, size, previous))
        dx, dy, confidence = _refine_shift(a, b, offset)
        offset = (dx, dy)
        previous = size
    if search_radius is not None and max(abs(dx), abs(dy)) > search_radius + 0.03:
        raise StitchInputError("Registration peak exceeds the permitted search radius")
    if confidence < min_confidence or math.hypot(dx, dy) < 0.5:
        raise StitchInputError("Frames are duplicate or registration confidence is low")

    def snap(value):
        integer = round(value)
        return float(integer) if abs(value - integer) < 0.03 else value

    return snap(dx), snap(dy), confidence


def _footprints(
    offsets: list[tuple[float, float]], width: int, height: int,
) -> list[tuple[int, int, int, int]]:
    if not offsets:
        raise StitchInputError("No frames were supplied")
    if width < 1 or height < 1:
        raise StitchInputError("Source dimensions must be positive")
    rectangles = []
    for x, y in offsets:
        if not (math.isfinite(x) and math.isfinite(y)):
            raise StitchInputError("Frame offsets must be finite")
        # Each output pixel center must be within a source row and column.
        rectangles.append((math.ceil(x), math.ceil(y), math.floor(x) + width, math.floor(y) + height))
    return rectangles


def _bounds(rectangles: list[tuple[int, int, int, int]]) -> tuple[int, int, int, int]:
    return (
        min(r[0] for r in rectangles), min(r[1] for r in rectangles),
        max(r[2] for r in rectangles), max(r[3] for r in rectangles),
    )


def covered_bounds(
    offsets: list[tuple[float, float]], width: int, height: int,
) -> tuple[int, int, int, int]:
    """Bounding box for the integer pixel centers supported by the inputs."""
    return _bounds(_footprints(offsets, width, height))


def _covers_crop(
    rectangles: list[tuple[int, int, int, int]], crop: tuple[int, int, int, int],
) -> bool:
    left, top, width, height = crop
    right, bottom = left + width, top + height
    # The active x intervals only change at source top and bottom edges.
    rows = {top}
    ordered = sorted(rectangles)
    for _, y0, _, y1 in ordered:
        rows.update(y for y in (y0, y1) if top < y < bottom)
    for y in rows:
        end = left
        for x0, y0, x1, y1 in ordered:
            if y0 <= y < y1 and x1 > end:
                if x0 > end:
                    return False
                end = x1
                if end >= right:
                    break
        if end < right:
            return False
    return True


def find_max_crop(
    offsets: list[tuple[float, float]], width: int, height: int, aspect: tuple[int, int],
) -> tuple[int, int, int, int]:
    """Largest fully covered centered crop with height rounded up to a pixel."""
    rectangles = _footprints(offsets, width, height)
    left, top, right, bottom = _bounds(rectangles)
    canvas_width, canvas_height = right - left, bottom - top
    p, q = aspect
    if p <= 0 or q <= 0:
        raise StitchInputError("Aspect components must be positive")
    low, high = 1, min(canvas_width, canvas_height * p // q)
    best = None
    # Centered candidates are nested, so full coverage is monotonic in width.
    while low <= high:
        w = (low + high) // 2
        h = (w * q + p - 1) // p
        crop = (left + (canvas_width - w) // 2, top + (canvas_height - h) // 2, w, h)
        if _covers_crop(rectangles, crop):
            best = crop
            low = w + 1
        else:
            high = w - 1
    if best is None:
        raise StitchInputError("No fully covered crop exists")
    return best


def _translation_residual(
    reference: np.ndarray,
    image: np.ndarray,
    dx: float,
    dy: float,
) -> float:
    """Normalized residual after applying the expected translation to ``image``."""
    ref = _gray(reference).astype(np.float32, copy=False)
    cur = _gray(image).astype(np.float32, copy=False)
    height, width = ref.shape
    matrix = np.array([[1.0, 0.0, dx], [0.0, 1.0, dy]], dtype=np.float32)
    aligned = cv2.warpAffine(
        cur, matrix, (width, height), flags=cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_CONSTANT, borderValue=0.0,
    )
    x0, x1 = max(0, math.ceil(dx)), min(width, width + math.floor(dx))
    y0, y1 = max(0, math.ceil(dy)), min(height, height + math.floor(dy))
    margin = 6
    x0, x1 = x0 + margin, x1 - margin
    y0, y1 = y0 + margin, y1 - margin
    if x1 <= x0 or y1 <= y0:
        raise StitchInputError("Insufficient overlap for sidecar verification")
    diff = np.abs(ref[y0:y1, x0:x1] - aligned[y0:y1, x0:x1])
    scale = max(float(ref[y0:y1, x0:x1].std()), 1e-3)
    return float(diff.mean() / scale)


def validate_frame_group(frames: list[np.ndarray]) -> list[tuple[float, float, float]]:
    """Register every frame against the first and reject low-confidence groups."""
    if len(frames) < 2:
        raise StitchInputError("At least two distinct frame positions are required")
    measurements = [(0.0, 0.0, 1.0)]
    for frame in frames[1:]:
        dx, dy, confidence = align_shift(frames[0], frame)
        if any(math.hypot(dx - x, dy - y) < 0.5 for x, y, _ in measurements):
            raise StitchInputError("Frames have duplicate measured positions")
        measurements.append((dx, dy, confidence))
    return measurements


def validate_offset_measurements(
    frames: list[np.ndarray],
    offsets: list[tuple[float, float]],
) -> list[tuple[float, float, float]]:
    """Check that sidecar offsets agree with frame-texture registration."""
    if len(frames) != len(offsets):
        raise StitchInputError("Frame and offset counts differ")
    measurements = validate_frame_group(frames)
    base_x, base_y = offsets[0]
    for frame, (expected_x, expected_y), (dx, dy, _) in zip(frames[1:], offsets[1:], measurements[1:]):
        want_x, want_y = expected_x - base_x, expected_y - base_y
        if not (abs(dx - want_x) <= 1.5 and abs(dy - want_y) <= 1.5):
            raise StitchInputError("Sidecar offset mismatch with measured image displacement")
        residual = _translation_residual(frames[0], frame, dx, dy)
        if residual > 0.18:
            raise StitchInputError(
                "Translation-only model rejected: rotation, parallax, or moving content"
            )
    return measurements


def _measured_placements(
    offsets: list[tuple[float, float]], measurements: list[tuple[float, float, float]],
) -> list[tuple[float, float]]:
    """Keep the sidecar origin while placing the other frames by their measured offsets."""
    base_x, base_y = offsets[0]
    return [(base_x + dx, base_y + dy) for dx, dy, _ in measurements]


def load_session(path: str | Path) -> dict:
    """Load a frame group from a JSON sidecar with paths relative to the sidecar."""
    sidecar = Path(path)
    payload = json.loads(sidecar.read_text(encoding="utf-8"))
    entries = payload.get("frames")
    if not isinstance(entries, list) or len(entries) < 2:
        raise StitchInputError("Sidecar must contain at least two frames")
    paths: list[Path] = []
    offsets: list[tuple[float, float]] = []
    for entry in entries:
        if not isinstance(entry, dict) or "path" not in entry or "offset" not in entry:
            raise StitchInputError("Sidecar frame entries need path and offset")
        candidate = Path(entry["path"])
        paths.append(candidate if candidate.is_absolute() else sidecar.parent / candidate)
        offset = entry["offset"]
        if not isinstance(offset, list) or len(offset) != 2:
            raise StitchInputError("Sidecar offsets must be [x, y]")
        offsets.append((float(offset[0]), float(offset[1])))
    aspect_value = payload.get("aspect", (65, 24))
    if not isinstance(aspect_value, (list, tuple)) or len(aspect_value) != 2:
        raise StitchInputError("Sidecar aspect must be [width, height]")
    aspect = (int(aspect_value[0]), int(aspect_value[1]))
    if aspect[0] <= 0 or aspect[1] <= 0:
        raise StitchInputError("Sidecar aspect must be [width, height]")
    return {"paths": paths, "offsets": offsets, "aspect": aspect, "sidecar": payload}


def alpha_composite(
    frames: list[np.ndarray],
    offsets: list[tuple[float, float]],
    crop: tuple[int, int, int, int],
    *,
    tile_height: int | None = None,
    exposure_correction: bool = False,
    vignetting_correction: bool = False,
    motion_threshold: float | None = None,
) -> tuple[np.ndarray, np.ndarray, dict]:
    """Blend overlapping frames while retaining a binary true-source coverage mask."""
    left, top, width, height = crop
    if len(frames) != len(offsets):
        raise StitchInputError("Frame and offset counts differ")
    if not frames or width < 1 or height < 1:
        raise StitchInputError("A crop requires sources and positive dimensions")
    if tile_height is not None and tile_height < 1:
        raise StitchInputError("Tile height must be positive")
    source_shapes = {frame.shape[:2] for frame in frames}
    if len(source_shapes) != 1:
        raise StitchInputError("Frame dimensions differ")
    for frame in frames:
        if frame.ndim != 3 or frame.shape[2] != 3:
            raise StitchInputError("Frames must be RGB images")
    source_height, source_width = next(iter(source_shapes))
    rectangles = _footprints(offsets, source_width, source_height)
    if not _covers_crop(rectangles, crop):
        raise StitchInputError("Crop contains uncovered pixels")
    row_step = tile_height or height

    gains = [1.0] * len(frames)
    corrections = [
        np.ones((source_height, source_width), dtype=np.float32) for _ in frames
    ]
    if vignetting_correction:
        yy, xx = np.mgrid[0:source_height, 0:source_width]
        radius = np.sqrt(
            ((xx - (source_width - 1) / 2) / max((source_width - 1) / 2, 1)) ** 2
            + ((yy - (source_height - 1) / 2) / max((source_height - 1) / 2, 1)) ** 2
        )
        vignette = np.clip(1.0 - 0.25 * radius**2, 0.6, 1.0).astype(np.float32)
        corrections = [correction / vignette for correction in corrections]

    if exposure_correction:
        corrected = [
            frame * correction[..., None]
            for frame, correction in zip(frames, corrections)
        ]
        base_x, base_y = offsets[0]
        for index in range(1, len(frames)):
            dx = math.floor(offsets[index][0] - base_x)
            dy = math.floor(offsets[index][1] - base_y)
            rx0, rx1 = max(0, dx), min(source_width, dx + source_width)
            ry0, ry1 = max(0, dy), min(source_height, dy + source_height)
            cx0, cx1 = rx0 - dx, rx1 - dx
            cy0, cy1 = ry0 - dy, ry1 - dy
            if rx1 <= rx0 or ry1 <= ry0:
                continue
            reference_patch = corrected[0][ry0:ry1, rx0:rx1]
            current_patch = corrected[index][cy0:cy1, cx0:cx1]
            denominator = float(np.sum(current_patch * current_patch))
            if denominator < 1e-6:
                continue
            gain = float(np.sum(reference_patch * current_patch) / denominator)
            if not np.isfinite(gain) or gain <= 0.0:
                continue
            gains[index] = gain
            corrections[index] = corrections[index] * gain

    prepared = [
        frame * correction[..., None]
        for frame, correction in zip(frames, corrections)
    ]
    result = np.zeros((height, width, 3), dtype=np.float32)
    coverage = np.zeros((height, width), dtype=bool)
    uncovered = 0
    motion_pixels = 0

    for row in range(0, height, row_step):
        stop = min(height, row + row_step)
        tile_height_now = stop - row
        contributions = np.zeros((len(frames), tile_height_now, width, 3), dtype=np.float32)
        valid = np.zeros((len(frames), tile_height_now, width), dtype=bool)
        for index, (frame, (x, y), (x0, y0, x1, y1)) in enumerate(zip(prepared, offsets, rectangles)):
            destination_x0 = max(0, x0 - left)
            destination_y0 = max(row, y0 - top)
            destination_x1 = min(width, x1 - left)
            destination_y1 = min(stop, y1 - top)
            if destination_x1 <= destination_x0 or destination_y1 <= destination_y0:
                continue
            source_x = destination_x0 + left - x
            source_y = destination_y0 + top - y
            span_w = destination_x1 - destination_x0
            span_h = destination_y1 - destination_y0
            if x == math.floor(x) and y == math.floor(y):
                sx, sy = int(source_x), int(source_y)
                patch = frame[sy:sy+span_h, sx:sx+span_w]
            else:
                transform = np.array([[1, 0, source_x], [0, 1, source_y]], dtype=np.float64)
                patch = cv2.warpAffine(
                    frame, transform, (span_w, span_h),
                    flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP,
                    borderMode=cv2.BORDER_CONSTANT,
                )
            region = np.s_[
                destination_y0 - row : destination_y1 - row,
                destination_x0 : destination_x1,
            ]
            contributions[index][region] = patch
            valid[index][region] = True

        tile_coverage = valid.any(axis=0)
        uncovered += int((~tile_coverage).sum())
        coverage[row:stop] = tile_coverage
        counts = valid.sum(axis=0)
        safe_counts = np.maximum(counts, 1)[..., None]
        averaged = contributions.sum(axis=0) / safe_counts

        if motion_threshold is not None:
            filled = np.where(valid[..., None], contributions, np.nan)
            spread = np.nanmax(filled, axis=0) - np.nanmin(filled, axis=0)
            moving = (counts > 1) & (spread.mean(axis=2) > motion_threshold)
            motion_pixels += int(moving.sum())
            if moving.any():
                first = np.argmax(valid, axis=0)
                yy_tile, xx_tile = np.indices(moving.shape)
                fallback = contributions[first, yy_tile, xx_tile]
                averaged = np.where(moving[..., None], fallback, averaged)

        result[row:stop] = np.where(tile_coverage[..., None], averaged, 0.0)

    if uncovered:
        raise StitchInputError(f"Crop contains {uncovered} uncovered pixels")
    report = {
        "output": {
            "input_count": len(frames),
            "uncovered_pixels": uncovered,
            "crop": list(crop),
            "output_size": [width, height],
        },
        "correction": {
            "relative_gains": [float(gain) for gain in gains],
            "motion_pixels": motion_pixels,
        },
    }
    if tile_height is not None:
        report["output"]["tile_height"] = tile_height
    return result, coverage, report


def stitch_group(
    frames: list[np.ndarray],
    *,
    offsets: list[tuple[float, float]] | None,
    aspect: tuple[int, int],
    check_offsets: bool = False,
) -> tuple[np.ndarray, dict]:
    """Validate, cover, crop, and blend one group of translated captures."""
    if offsets is None:
        raise StitchInputError("Missing measured sidecar offsets")
    if len(frames) != len(offsets):
        raise StitchInputError("Frame and offset counts differ")
    if check_offsets:
        measurements = validate_offset_measurements(frames, offsets)
        offsets = _measured_placements(offsets, measurements)
    else:
        measurements = validate_frame_group(frames)
    crop = find_max_crop(offsets, frames[0].shape[1], frames[0].shape[0], aspect)
    image, coverage, report = alpha_composite(frames, offsets, crop)
    report["registration"] = [list(item) for item in measurements]
    report["coverage_pixels"] = int(coverage.sum())
    return image, report


def _write_tiff16(path: str, image: np.ndarray) -> None:
    """Write a minimal uncompressed little-endian 16-bit RGB TIFF."""
    height, width = image.shape[:2]
    encoded = np.clip(image, 0.0, 1.0)
    pixels = np.rint(encoded * 65535.0).astype("<u2").tobytes()
    tags = [
        (256, 4, 1, width),
        (257, 4, 1, height),
        (258, 3, 3, 0),  # patched below with offset to [16, 16, 16]
        (259, 3, 1, 1),
        (262, 3, 1, 2),
        (273, 4, 1, 0),  # patched below with pixel offset
        (277, 3, 1, 3),
        (278, 4, 1, height),
        (279, 4, 1, len(pixels)),
        (284, 3, 1, 1),
    ]
    ifd_offset = 8
    bits_offset = ifd_offset + 2 + 12 * len(tags) + 4
    pixel_offset = bits_offset + 6
    tags[2] = (258, 3, 3, bits_offset)
    tags[5] = (273, 4, 1, pixel_offset)
    output = bytearray(b"II" + struct.pack("<HI", 42, ifd_offset))
    output += struct.pack("<H", len(tags))
    for tag, field_type, count, value in tags:
        if field_type == 3 and count == 1:
            payload = struct.pack("<HH", value, 0)
        else:
            payload = struct.pack("<I", value)
        output += struct.pack("<HHI", tag, field_type, count) + payload
    output += struct.pack("<I", 0)
    output += struct.pack("<HHH", 16, 16, 16)
    assert len(output) == pixel_offset
    output += pixels
    Path(path).write_bytes(output)


def read_frame(path: str) -> np.ndarray:
    """Read JPEG/PNG/TIFF as linear float RGB."""
    suffix = Path(path).suffix.lower()
    if suffix in {".tif", ".tiff"}:
        source = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
        if source is None:
            raise OSError(f"Cannot read frame: {path}")
        if source.ndim == 2:
            scale = 65535.0 if source.dtype == np.uint16 else 255.0
            return source.astype(np.float32) / scale
        if source.shape[2] == 4:
            source = source[..., :3]
        scale = 65535.0 if source.dtype == np.uint16 else 255.0
        return cv2.cvtColor(source.astype(np.float32) / scale, cv2.COLOR_BGR2RGB)
    with Image.open(path) as source:
        image = source.convert("RGB")
    return np.asarray(image, dtype=np.float32) / 255.0


def save_frame(path: str, image: np.ndarray) -> None:
    """Write linear float RGB to JPEG/PNG or 16-bit TIFF."""
    suffix = Path(path).suffix.lower()
    if suffix in {".tif", ".tiff"}:
        _write_tiff16(path, image)
        return
    encoded = np.clip(np.rint(image * 255.0), 0, 255).astype(np.uint8)
    Image.fromarray(encoded).save(path)


def save_mask(path: str, mask: np.ndarray) -> None:
    """Write a binary source-coverage mask as an 8-bit PNG."""
    Image.fromarray(mask.astype(np.uint8) * 255).save(path)


def read_mask(path: str) -> np.ndarray:
    """Read a binary source-coverage mask PNG."""
    with Image.open(path) as source:
        return np.asarray(source.convert("L")) > 127
