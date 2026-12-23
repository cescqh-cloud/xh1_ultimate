"""Offline twofold crop checks. Firmware and the optional photo are supplied separately."""

import os
import unittest
from pathlib import Path

try:
    import numpy as np

    from tools import af_window_replay as trial
except ModuleNotFoundError as exc:
    if exc.name not in {"numpy", "elftools", "unicorn"} or os.environ.get("XH1_FACE_IMAGE"):
        raise
    raise unittest.SkipTest("install the ARM window test dependencies") from exc


class WindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.code = trial.build_arm()
        cls.src = np.random.default_rng(1917).integers(0, 256, 640 * 480 * 2, dtype=np.uint8).tobytes()

    def test_every_arm_byte_matches_the_independent_reference(self):
        out = trial.arm_crop(self.src, self.code)
        self.assertEqual(len(out), 614400)
        self.assertTrue(out == trial.reference(self.src))
        self.assertNotEqual(out[:256], self.src[:256])

    def test_aligned_nonoverlapping_destinations_work_either_side_of_the_input(self):
        for offset in (-614400, 614400, 614408):
            with self.subTest(offset=offset):
                self.assertTrue(
                    trial.arm_crop(self.src, self.code, offset=offset) == trial.reference(self.src)
                )

    def test_first_and_last_pair_and_both_auxiliary_lanes(self):
        out = trial.arm_crop(self.src, self.code)
        # Pixel pairs at (160,120) and (478,359).
        for origin, dest in [(120 * 1280 + 320, 0), (359 * 1280 + 956, 614400 - 8)]:
            a, b, p, q = self.src[origin : origin + 4]
            self.assertEqual(out[dest : dest + 8], bytes((a, a, p, q, b, b, p, q)))
        self.assertEqual(out[:1280], out[1280:2560])
        self.assertEqual(out[-1280:], out[-2560:-1280])

    def test_pixels_outside_the_center_cannot_change_output(self):
        altered = np.frombuffer(self.src, np.uint8).copy().reshape(480, 1280)
        altered[:120] ^= 255
        altered[360:] ^= 255
        altered[:, :320] ^= 255
        altered[:, 960:] ^= 255
        self.assertTrue(trial.arm_crop(altered.tobytes(), self.code) == trial.reference(self.src))

    def test_invalid_lengths_and_overlapping_or_unaligned_buffers_are_rejected(self):
        for data in (self.src[:-1], self.src + b"!"):
            with self.assertRaises(ValueError):
                trial.arm_crop(data, self.code)
        for offset in (0, 8, -8, 614396, 614404):
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                trial.arm_crop(self.src, self.code, offset=offset)

    def test_invalid_firmware_is_rejected_before_any_execution(self):
        for image in (b"", bytes(51232768)):
            with self.assertRaises(ValueError):
                trial.experiment(image, self.src, self.code)

    def test_inverse_box_uses_edges_and_has_no_extra_pixel_at_the_boundary(self):
        self.assertEqual(trial.backmap([0, 0, 640, 480]), [160, 120, 320, 240])
        self.assertEqual(trial.backmap([1, 3, 9, 7]), [160.5, 121.5, 4.5, 3.5])
        with self.assertRaises(ValueError):
            trial.backmap([0, 0, 641, 480])


@unittest.skipUnless(os.environ.get("XH1_FACE_IMAGE"), "supply XH1_FACE_IMAGE for stock ARM tests")
class SubmissionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = trial.test_frame()
        cls.result = trial.experiment(
            Path(os.environ["XH1_FACE_IMAGE"]).read_bytes(), cls.source, trial.build_arm()
        )

    def test_three_driver_states_keep_frame_dimensions_and_reduce_to_one_register_trace(self):
        states = self.result["states"]
        self.assertEqual(set(states), {"3", "4", "12"})
        for cases in states.values():
            self.assertEqual(set(cases), {"original", "copy", "crop", "blank", "crop_slot"})
            self.assertEqual(len({case["normalized_writes"] for case in cases.values()}), 1)
            for case in cases.values():
                self.assertEqual(case["size"], [640, 480])
                self.assertEqual(case["start_count"], 1)
                self.assertEqual(case["rc"], 0)

    def test_frame_digest_is_sampled_from_the_register_at_start(self):
        from hashlib import sha256

        raw = sha256(self.source).hexdigest()
        zoom = sha256(trial.reference(self.source)).hexdigest()
        dark = sha256(bytes([0, 0, 128, 128]) * 153600).hexdigest()
        for cases in self.result["states"].values():
            for name, target in [
                ("original", raw),
                ("copy", raw),
                ("crop", zoom),
                ("blank", dark),
                ("crop_slot", zoom),
            ]:
                case = cases[name]
                self.assertEqual(case["payload_sha256"], target)
                self.assertEqual(case["source"], "0x03700000" if name == "original" else "0x03600000")
                self.assertEqual(case["slot"], "0x03600000" if name == "crop_slot" else "0x03700000")

    def test_no_cpu_pixel_access_or_fabricated_completion_in_driver_path(self):
        self.assertIsNone(self.result["hardware_read"])
        for cases in self.result["states"].values():
            for case in cases.values():
                self.assertEqual(case["frame_accesses"], 0)
                self.assertEqual(case["result_accesses"], 0)
                self.assertEqual(case["events"], [])
                self.assertEqual(case["pending"], 1)
                self.assertEqual(case["mask"], 2)
                self.assertIsNone(case["candidates"])

    def test_synthetic_publication_is_never_called(self):
        from unittest.mock import patch

        with patch.object(
            trial.base.Camera, "publish", side_effect=AssertionError("fabricated completion")
        ):
            r = trial.submit(
                Path(os.environ["XH1_FACE_IMAGE"]).read_bytes(),
                self.source,
                trial.reference(self.source),
                4,
                "crop",
            )
        self.assertIsNone(r["candidates"])

    def test_separate_native_pixel_probe_matches_on_and_off_center(self):
        data = self.result["sampler"]
        self.assertGreaterEqual(len(data["crop"]), 3)
        for k in ("original", "crop", "blank"):
            for w in data[k]:
                self.assertEqual(w["reads"], 1024)
                self.assertEqual(w["different_bytes"], 0)
                self.assertEqual(w["pc"], ["0x01AE764C"])
        self.assertNotEqual(data["original"][0]["sha256"], data["crop"][0]["sha256"])


@unittest.skipUnless(
    os.environ.get("XH1_TEST_PORTRAIT"), "set XH1_TEST_PORTRAIT to the pinned public fixture"
)
class PortraitTests(unittest.TestCase):
    def test_reference_faces_move_and_the_outside_control_drops_out(self):
        path = Path(os.environ["XH1_TEST_PORTRAIT"])
        cases = trial.photo_inputs(path)
        self.assertEqual(set(cases), {"left", "right", "outside"})
        code = trial.build_arm()
        for name, (src, center) in cases.items():
            with self.subTest(name=name):
                zoom = trial.arm_crop(src, code)
                self.assertTrue(zoom == trial.reference(src))
                result = trial.external_check(src, zoom, center)
                self.assertTrue(result["original_xywh"])
                self.assertEqual(result["blank_xywh"], [])
                self.assertEqual(result["input_sha256"], trial.sha(zoom))
                if name == "outside":
                    self.assertEqual(result["crop_xywh"], [])
                    self.assertIsNone(result["center_shift"])
                else:
                    self.assertEqual(len(result["crop_xywh"]), 1)
                    self.assertLess(result["center_shift"], 4)
                    self.assertGreater(result["crop_xywh"][0][2], 80)

    def test_unpinned_reference_photo_not_accepted(self):
        with self.assertRaises(ValueError):
            trial.photo_inputs(Path(__file__))


if __name__ == "__main__":
    unittest.main()
