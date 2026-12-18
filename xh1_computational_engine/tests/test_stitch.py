import numpy as np
import pytest

from xh1_computational_engine.stitch import (
    align_shift,
    covered_bounds,
    find_max_crop,
    StitchInputError,
)


def test_align_shift_recovers_known_integer_translation():
    rng = np.random.default_rng(1)
    reference = rng.random((96, 128), dtype=np.float32)
    shifted = np.roll(reference, (6, -11), axis=(0, 1))

    dx, dy, confidence = align_shift(reference, shifted)

    assert (dx, dy) == pytest.approx((11.0, -6.0), abs=0.25)
    assert confidence > 0.8


def test_align_shift_rejects_duplicate_frames():
    frame = np.random.default_rng(2).random((96, 128), dtype=np.float32)

    with pytest.raises(StitchInputError, match="duplicate"):
        align_shift(frame, frame)


def test_covered_bounds_keeps_only_true_overlap_of_three_frames():
    width, height = 120, 80
    offsets = [(-40.0, 0.0), (0.0, 0.0), (40.0, 0.0)]

    bounds = covered_bounds(offsets, width, height)

    assert bounds == (-40, 0, 160, 80)


def test_find_max_crop_returns_centered_xpan_inside_coverage():
    width, height = 120, 80
    offsets = [(-40.0, 0.0), (0.0, 0.0), (40.0, 0.0)]

    crop = find_max_crop(offsets, width, height, aspect=(65, 24))

    left, top, crop_width, crop_height = crop
    assert crop_width > width
    assert abs(crop_width / crop_height - 65 / 24) < 0.02
    assert covered_bounds(offsets, width, height)[0] <= left
    assert left + crop_width <= covered_bounds(offsets, width, height)[2]
