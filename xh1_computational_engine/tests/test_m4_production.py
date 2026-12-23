import json

import cv2
import numpy as np
import pytest

from xh1_computational_engine.stitch import (
    StitchInputError,
    alpha_composite,
    find_max_crop,
    load_session,
    read_frame,
    read_mask,
    save_frame,
    save_mask,
    stitch_group,
    validate_offset_measurements,
)


# Sidecar offsets place frame 0 to the right of frame 2. Textures are cropped
# from a larger random field so frames have real, non-periodic overlap.
OFFSETS = [(0.0, 0.0), (35.0, 0.0), (-35.0, 0.0)]
ASPECT = (65, 24)
FRAME_W, FRAME_H = 120, 80


def _texture(width=320, height=176):
    rng = np.random.default_rng(97)
    coarse = rng.random((height, width, 3), dtype=np.float32)
    return 0.2 + 0.4 * cv2.resize(coarse, (width, height), interpolation=cv2.INTER_CUBIC)


def _canonical_frames():
    texture = _texture()
    origin_x, origin_y = 160, 88
    return [
        texture[
            origin_y + int(y) : origin_y + int(y) + FRAME_H,
            origin_x + int(x) : origin_x + int(x) + FRAME_W,
        ].copy()
        for x, y in OFFSETS
    ]


def _session_file(tmp_path, paths, offsets=OFFSETS, aspect=ASPECT):
    payload = {
        "aspect": list(aspect),
        "frames": [
            {"path": str(path), "offset": [float(x), float(y)]}
            for path, (x, y) in zip(paths, offsets)
        ],
    }
    sidecar = tmp_path / "session.json"
    sidecar.write_text(json.dumps(payload), encoding="utf-8")
    return sidecar


def test_load_session_resolves_paths_and_offsets(tmp_path):
    paths = [tmp_path / f"{i}.png" for i in range(3)]
    sidecar = _session_file(tmp_path, paths)

    session = load_session(sidecar)

    assert session["paths"] == paths
    assert session["offsets"] == OFFSETS
    assert session["aspect"] == ASPECT


def test_validate_offset_measurements_accepts_consistent_sidecar():
    measurements = validate_offset_measurements(_canonical_frames(), OFFSETS)

    assert len(measurements) == 3
    assert measurements[1][0] == pytest.approx(35.0, abs=1.5)
    assert measurements[2][0] == pytest.approx(-35.0, abs=1.5)


def test_validate_offset_measurements_rejects_wrong_sidecar_offset():
    offsets = [(0.0, 0.0), (35.0, 0.0), (45.0, 0.0)]

    with pytest.raises(StitchInputError, match="offset mismatch"):
        validate_offset_measurements(_canonical_frames(), offsets)


def test_validate_offset_measurements_rejects_rotated_frame():
    frames = _canonical_frames()
    center = (frames[1].shape[1] / 2, frames[1].shape[0] / 2)
    frames[1] = cv2.warpAffine(
        frames[1], cv2.getRotationMatrix2D(center, 8.0, 1.0),
        (frames[1].shape[1], frames[1].shape[0]),
        flags=cv2.INTER_LINEAR,
        borderValue=tuple(float(v) for v in frames[1][0, 0]),
    )

    with pytest.raises(StitchInputError):
        validate_offset_measurements(frames, OFFSETS)


def test_alpha_composite_supports_tiled_processing(tmp_path):
    frames = _canonical_frames()
    crop = find_max_crop(OFFSETS, FRAME_W, FRAME_H, ASPECT)

    tiled, coverage, report = alpha_composite(frames, OFFSETS, crop, tile_height=16)
    whole, _, _ = alpha_composite(frames, OFFSETS, crop)

    assert np.allclose(tiled, whole, atol=1e-6)
    assert coverage.all()
    assert report["output"]["tile_height"] == 16
    mask = tmp_path / "coverage.png"
    save_mask(str(mask), coverage)
    assert np.array_equal(read_mask(str(mask)), coverage)


def test_alpha_composite_corrects_relative_exposure_and_vignetting():
    frames = _canonical_frames()
    crop = find_max_crop(OFFSETS, FRAME_W, FRAME_H, ASPECT)
    gains = [1.0, 1.10, 0.90]
    yy, xx = np.mgrid[0:FRAME_H, 0:FRAME_W]
    radius = np.sqrt(
        ((xx - (FRAME_W - 1) / 2) / ((FRAME_W - 1) / 2)) ** 2
        + ((yy - (FRAME_H - 1) / 2) / ((FRAME_H - 1) / 2)) ** 2
    )
    vignette = np.clip(1.0 - 0.25 * radius**2, 0.6, 1.0)[..., None]
    shaded = [np.clip(frame * gains[i] * vignette, 0, 1) for i, frame in enumerate(frames)]

    image, _, report = alpha_composite(
        shaded, OFFSETS, crop, exposure_correction=True, vignetting_correction=True
    )

    expected = alpha_composite(frames, OFFSETS, crop)[0]
    assert np.mean(np.abs(image - expected)) < 0.05
    assert report["correction"]["relative_gains"][1] == pytest.approx(1.0 / 1.10, abs=0.12)
    assert report["correction"]["relative_gains"][2] == pytest.approx(1.0 / 0.90, abs=0.12)


def test_alpha_composite_falls_back_on_moving_region():
    frames = _canonical_frames()
    crop = find_max_crop(OFFSETS, FRAME_W, FRAME_H, ASPECT)
    frames[1][30:50, 80:110] = 1.0

    image, _, report = alpha_composite(frames, OFFSETS, crop, motion_threshold=0.15)

    assert report["correction"]["motion_pixels"] > 0
    left, top, width, height = crop
    region = image[30 + max(0, top) : 50 + max(0, top), 80 + max(0, left) : 110 + max(0, left)]
    assert region.mean() < 0.9


def test_stitch_group_checks_sidecar_offsets_when_requested():
    offsets = [(0.0, 0.0), (35.0, 0.0), (45.0, 0.0)]

    with pytest.raises(StitchInputError, match="offset mismatch"):
        stitch_group(_canonical_frames(), offsets=offsets, aspect=ASPECT, check_offsets=True)


def test_save_frame_supports_jpeg_and_16bit_tiff(tmp_path):
    frames = _canonical_frames()
    image = alpha_composite(frames, OFFSETS, find_max_crop(OFFSETS, FRAME_W, FRAME_H, ASPECT))[0]
    jpeg = tmp_path / "out.jpg"
    tiff = tmp_path / "out.tiff"
    save_frame(str(jpeg), image)
    save_frame(str(tiff), image)

    assert read_frame(str(jpeg)).shape == image.shape
    assert read_frame(str(tiff)).shape == image.shape


def test_stitch_cli_writes_image_report_and_mask(tmp_path):
    from xh1_computational_engine.stitch_cli import main

    paths = [tmp_path / f"frame_{i}.png" for i in range(3)]
    for path, frame in zip(paths, _canonical_frames()):
        save_frame(str(path), frame)
    sidecar = _session_file(tmp_path, [p.name for p in paths])
    out = tmp_path / "mosaic.png"
    report = tmp_path / "report.json"
    mask = tmp_path / "coverage.png"

    assert main([str(sidecar), "-o", str(out), "--report", str(report), "--mask", str(mask)]) == 0

    assert out.exists() and report.exists() and mask.exists()
    payload = json.loads(report.read_text(encoding="utf-8"))
    assert payload["output"]["uncovered_pixels"] == 0
    assert payload["output"]["input_count"] == 3
    assert payload["sidecar"]["aspect"] == list(ASPECT)
    assert read_mask(str(mask)).all()


def test_stitch_cli_refuses_to_overwrite_existing_output(tmp_path):
    from xh1_computational_engine.stitch_cli import main

    paths = [tmp_path / f"frame_{i}.png" for i in range(3)]
    for path, frame in zip(paths, _canonical_frames()):
        save_frame(str(path), frame)
    sidecar = _session_file(tmp_path, [p.name for p in paths])
    out = tmp_path / "mosaic.png"
    out.write_bytes(b"do not clobber")

    with pytest.raises(SystemExit):
        main([str(sidecar), "-o", str(out)])
    assert out.read_bytes() == b"do not clobber"
