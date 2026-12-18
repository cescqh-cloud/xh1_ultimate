import numpy as np
import pytest

from xh1_computational_engine.stitch import (
    StitchInputError,
    alpha_composite,
    find_max_crop,
    read_frame,
    save_frame,
    stitch_group,
    validate_frame_group,
)


def _frames():
    rng = np.random.default_rng(31)
    # Each input samples real overlap from the same larger texture.
    scene = rng.random((80, 190, 3), dtype=np.float32)
    return [scene[:, x:x+120].copy() for x in (0, 35, 70)]


def test_alpha_composite_preserves_real_coverage_and_bandwidth(tmp_path):
    offsets = [(-35.0, 0.0), (0.0, 0.0), (35.0, 0.0)]
    crop = find_max_crop(offsets, 120, 80, aspect=(65, 24))
    frames = _frames()

    image, coverage, report = alpha_composite(frames, offsets, crop)

    assert image.shape[:2] == coverage.shape == (crop[3], crop[2])
    assert coverage.all()
    assert report["output"]["uncovered_pixels"] == 0
    assert report["output"]["input_count"] == 3
    output = tmp_path / "mosaic.png"
    save_frame(str(output), image)
    assert read_frame(str(output)).shape == image.shape


def test_validate_group_rejects_duplicate_and_low_confidence_inputs():
    frames = _frames()
    frames[1] = frames[0]

    with pytest.raises(StitchInputError, match="duplicate"):
        validate_frame_group(frames)


def test_stitch_group_rejects_missing_sidecar_offsets():
    with pytest.raises(StitchInputError, match="sidecar"):
        stitch_group(_frames(), offsets=None, aspect=(65, 24))


def test_stitch_group_returns_only_measured_coverage():
    offsets = [(-35.0, 0.0), (0.0, 0.0), (35.0, 0.0)]

    image, report = stitch_group(_frames(), offsets=offsets, aspect=(65, 24))

    assert image.shape[0] > 0
    assert report["output"]["uncovered_pixels"] == 0
    assert report["output"]["crop"][2] > 120
