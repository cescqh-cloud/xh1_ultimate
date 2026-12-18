import json

import cv2
import numpy as np
import pytest

from xh1_computational_engine.stitch import (
    StitchInputError,
    align_shift,
    alpha_composite,
    covered_bounds,
    find_max_crop,
    save_frame,
    validate_offset_measurements,
)
from xh1_computational_engine.stitch_cli import main


def _windows(width, height, offsets):
    texture = np.random.default_rng(6424).random((height + 64, width + 256, 3), dtype=np.float32)
    texture = cv2.GaussianBlur(texture, (0, 0), 1.25)
    center = (128 + (width - 1) / 2, 32 + (height - 1) / 2)
    return [
        cv2.getRectSubPix(texture, (width, height), (center[0] + x, center[1] + y))
        for x, y in offsets
    ]


def test_large_shift_registration_and_explicit_radius():
    frames = _windows(720, 480, [(0, 0), (120, -16)])
    dx, dy, confidence = align_shift(*frames)
    assert (dx, dy) == pytest.approx((120, -16), abs=0.15)
    assert confidence >= 0.8
    with pytest.raises(StitchInputError, match="radius"):
        align_shift(*frames, search_radius=64)


def test_subpixel_offset_reports_texture_measurement():
    frames = _windows(320, 192, [(0, 0), (17.25, -3.5)])
    result = validate_offset_measurements(frames, [(100, 50), (118, 46)])
    assert result[1][:2] == pytest.approx((17.25, -3.5), abs=0.2)


def test_periodic_texture_cannot_verify_a_nearby_alias():
    rng = np.random.default_rng(6424)
    texture = np.tile(rng.random((30, 16, 3), dtype=np.float32), (8, 34, 1))
    reference = texture[8:200, 20:340]
    shifted = texture[8:200, 42:362]
    with pytest.raises(StitchInputError, match="periodic|ambiguous"):
        align_shift(reference, shifted)


def test_rejects_repeated_positions_beyond_reference():
    offsets = [(0, 0), (35, 0), (35, 0)]
    with pytest.raises(StitchInputError, match="duplicate"):
        validate_offset_measurements(_windows(240, 160, offsets), offsets)


def test_missing_corner_allows_smaller_crop():
    offsets = [(0, 0), (-120, -80), (120, -80), (-120, 80), (96, 60)]
    # Height is rounded up. The largest exact 3:2 crop would be 900 by 600.
    assert find_max_crop(offsets, 720, 480, (3, 2)) == (-91, -61, 901, 601)


def test_disjoint_group_has_no_center_crop():
    with pytest.raises(StitchInputError, match="covered crop"):
        find_max_crop([(0, 0), (300, 0)], 120, 80, (65, 24))


def test_fractional_footprint_and_resampling_agree():
    width, height = 120, 80
    offsets = [(-1.25, 0.5), (17.25, -3.5)]
    assert covered_bounds(offsets, width, height) == (-1, -3, 137, 80)
    xx = np.arange(width, dtype=np.float32)[None, :]
    yy = np.arange(height, dtype=np.float32)[:, None]

    def sample(x, y):
        luminance = 0.1 + (x + 2 * y) / 1000
        return np.repeat(luminance[..., None], 3, axis=2)

    frames = [sample(xx + x, yy + y) for x, y in offsets]
    crop = find_max_crop(offsets, width, height, (65, 24))
    left, top, w, h = crop
    expected = sample(np.arange(left, left+w)[None, :], np.arange(top, top+h)[:, None])
    output, mask, _ = alpha_composite(frames, offsets, crop, tile_height=7)
    whole, whole_mask, _ = alpha_composite(frames, offsets, crop)
    assert mask.all() and whole_mask.all()
    assert np.max(np.abs(output - expected)) < 1e-6
    assert np.array_equal(output, whole)


def test_center_crop_matches_pixel_oracle():
    rng = np.random.default_rng(92)
    for _ in range(72):
        dims = rng.integers(5, 20, size=2)
        width, height = map(int, dims)
        offsets = [tuple(map(float, v)) for v in rng.integers(-40, 41, size=(4, 2)) / 4]
        left = min(int(np.ceil(x)) for x, _ in offsets)
        top = min(int(np.ceil(y)) for _, y in offsets)
        right = max(int(np.floor(x+width-1)) + 1 for x, _ in offsets)
        bottom = max(int(np.floor(y+height-1)) + 1 for _, y in offsets)
        xx = np.arange(left, right)[None, :]
        yy = np.arange(top, bottom)[:, None]
        mask = np.logical_or.reduce([
            (xx >= x) & (xx <= x+width-1) & (yy >= y) & (yy <= y+height-1)
            for x, y in offsets
        ])
        expected = None
        for w in range(right-left, 0, -1):
            h = (2*w+2)//3
            if h > bottom-top:
                continue
            dx = (right-left-w)//2
            dy = (bottom-top-h)//2
            if mask[dy:dy+h, dx:dx+w].all():
                expected = (left+dx, top+dy, w, h)
                break
        if expected is None:
            with pytest.raises(StitchInputError):
                find_max_crop(offsets, width, height, (3, 2))
        else:
            assert find_max_crop(offsets, width, height, (3, 2)) == expected


def test_checked_cli_uses_measured_offsets_for_image_and_mask(tmp_path):
    offsets = [(0, 0), (90, -2)]
    for idx, frame in enumerate(_windows(320, 192, offsets)):
        save_frame(str(tmp_path / f"{idx}.png"), frame)
    sidecar = tmp_path / "group.json"
    sidecar.write_text(json.dumps({
        "aspect": [65, 24],
        "frames": [{"path": "0.png", "offset": [0, 0]}, {"path": "1.png", "offset": [91, -2]}],
    }))
    image = tmp_path / "merged.png"
    mask = tmp_path / "mask.png"
    report = tmp_path / "report.json"
    code = main([str(sidecar), "-o", str(image), "--mask", str(mask), "--report",
                 str(report), "--check-offsets"])
    assert code == 0
    data = json.loads(report.read_text())
    assert data["output"]["output_size"] == [410, 152]
    assert data["coverage_pixels"] == 410 * 152
    assert data["registration"][1][:2] == [90, -2]
