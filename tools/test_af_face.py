"""Regression tests for the X-H1 face/eye CPU replay, never a live camera."""

import os
import unittest
from pathlib import Path

try:
    from tools import af_face_replay as probe
except ModuleNotFoundError as exc:
    # Keep unrelated theme tests usable without the optional ARM toolchain.
    # Explicit image runs must fail loudly on a missing dependency.
    if exc.name != "unicorn" or os.environ.get("XH1_FACE_IMAGE"):
        raise
    raise unittest.SkipTest("install unicorn==2.1.4 to run the face replay tests") from exc


class ImageTests(unittest.TestCase):
    def test_truncated_or_fastboot_image_is_rejected(self):
        with self.assertRaises(ValueError):
            probe.replay(bytes(200 * 1024))

    def test_unknown_full_image_is_rejected(self):
        with self.assertRaises(ValueError):
            probe.replay(bytes(51232768))


@unittest.skipUnless(os.environ.get("XH1_FACE_IMAGE"), "set XH1_FACE_IMAGE to a full release ffboot.bin")
class ArmReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = probe.replay(Path(os.environ["XH1_FACE_IMAGE"]).read_bytes())
        cls.inputs = cls.report.get("submit", {})
        cls.frames = cls.report.get("frames", {})

    def test_registers_two_distinct_tasks(self):
        self.assertEqual(
            self.report.get("tasks"), {"face": [0x4B, "0x01AEEAA8"], "eye": [0x84, "0x01AE83CC"]}
        )

    def test_two_slots_reach_the_actual_start_write(self):
        for key, slot, address in (("a", 0, 0x03600000), ("b", 6, 0x03700000)):
            with self.subTest(key=key):
                self.assertIn(key, self.inputs)
                r = self.inputs[key]
                self.assertEqual(r["descriptor"][:5], [address, 0, 0, 640, 480])
                self.assertEqual(r["writes"], [[0xFFF71048, address], [0xFFF71004, 1]])
                self.assertEqual([r["slot_taken"], r["slot_mask"], r["pending"]], [slot, 2, 1])
                self.assertEqual(r["driver_rc"], 0)

    def test_no_ready_slot_does_not_submit(self):
        self.assertIn("idle", self.inputs)
        r = self.inputs["idle"]
        self.assertIsNone(r["descriptor"])
        self.assertEqual(r["writes"], [])
        self.assertEqual(r["pending"], 0)

    def test_rejected_address_does_not_start_or_hold_the_slot(self):
        self.assertIn("misaligned", self.inputs)
        r = self.inputs["misaligned"]
        self.assertEqual(r["descriptor"][0], 0x03600004)
        self.assertEqual(r["driver_rc"], -255)
        self.assertEqual(r["writes"], [])
        self.assertEqual([r["pending"], r["slot_mask"]], [0, 0])
        self.assertEqual(r["driver_state"], 2)
        self.assertIn("aligned_plus_8", self.inputs)
        self.assertEqual(
            self.inputs["aligned_plus_8"]["writes"], [[0xFFF71048, 0x03600008], [0xFFF71004, 1]]
        )

    def test_request_size_cannot_be_used_as_hardware_size(self):
        for dims, expected in [
            ("320x240", [640, 240]),
            ("404x303", [640, 480]),
            ("508x381", [640, 480]),
            ("416x312", [416, 312]),
        ]:
            with self.subTest(dims=dims):
                self.assertIn(dims, self.inputs)
                r = self.inputs[dims]
                self.assertEqual(r["descriptor"][3:5], list(map(int, dims.split("x"))))
                self.assertEqual(r["register_size"], expected)
                self.assertEqual(r["writes"][-1], [0xFFF71004, 1])

    def test_hardware_reader_caps_at_ten_triples(self):
        self.assertEqual(self.report.get("slot_reads"), {"0": 0, "1": 3, "10": 30, "16": 30, "32": 0})

    def test_raw_candidates_reach_the_published_block_and_eye_sampler(self):
        # 408x305 Q7 grid, level 0 half-size 16. Fixtures center on 1/4, 1/2 and 3/4.
        for name, x, bounds in [
            ("left", 160, [145, 224, 173, 234]),
            ("center", 320, [306, 224, 334, 234]),
            ("right", 480, [466, 224, 494, 234]),
        ]:
            with self.subTest(name=name):
                self.assertIn(name, self.frames)
                f = self.frames[name]
                self.assertEqual(f["published"], [1, x - 25, 215, 51, 51, x, 240])
                self.assertEqual(f["notified"], 1)
                self.assertEqual(f["after"], [4, 2, 0, 0])
                self.assertEqual(f["events"], [[75, 0x16CE, 4], [67, 0x15E3, 1], [132, 0x18C5, 152]])
                eye = f["eye"]
                self.assertEqual(eye["bounds_xyxy"], bounds)
                self.assertEqual(eye["reads"], 2048)
                self.assertEqual(eye["byte_lanes"], [0, 1])
                self.assertEqual(eye["read_pcs"], ["0x01AE764C"])
                self.assertEqual(eye["history_xy_q7"], eye["face_xy_q7"])
                self.assertEqual(f["internal_xy_q7"], eye["face_xy_q7"])
                self.assertEqual(f["history_xy_q7"], eye["history_xy_q7"])
                self.assertEqual(eye["callback_count"], 1)

    def test_public_box_alone_does_not_move_eye_reads(self):
        self.assertIn("public_only", self.frames)
        edit, ref = self.frames["public_only"], self.frames["center"]
        self.assertEqual(edit["published"][5:], [320, 240])
        self.assertEqual(edit["after_edit"][5:], [160, 240])
        self.assertEqual(edit["eye"]["offsets_sha256"], ref["eye"]["offsets_sha256"])
        self.assertNotEqual(edit["eye"]["offsets_sha256"], self.frames["left"]["eye"]["offsets_sha256"])

    def test_native_face_callback_submits_eye_job_and_releases_its_own_slot(self):
        # Numeric dispatch states only. No mapping to user AF modes is assumed.
        for state, table in ((3, "0x01C4A5C8"), (4, "0x01C4CC60")):
            with self.subTest(state=state):
                self.assertIn("scheduled", self.report)
                f = self.report["scheduled"][str(state)]
                self.assertEqual(f["table"], table)
                self.assertEqual(
                    f["events"], [[75, 0x16CE, 4], [67, 0x15E3, 1], [132, 0x18C5, 152], [67, 0x1615, 0]]
                )
                self.assertEqual(f["masks"], [2, 0x100000, 0])
                self.assertEqual(f["eye_pending"], [1, 0])
                self.assertEqual(f["eye"]["frame"], ["0x03700000", 640, 480])
                self.assertEqual(
                    f["eye"]["offsets_sha256"], self.frames["center"]["eye"]["offsets_sha256"]
                )
                self.assertEqual(f["eye"]["callback_count"], 1)
                self.assertEqual(f["notified"], state - 3)

    def test_automatic_eye_gate_does_not_hold_slot_when_disabled(self):
        self.assertIn("scheduled", self.report)
        f = self.report["scheduled"]["disabled"]
        self.assertEqual(f["events"], [[75, 0x16CE, 4], [67, 0x15E3, 1]])
        self.assertEqual(f["masks"], [2, 0])
        self.assertEqual(f["eye_pending"], [0])
        self.assertIsNone(f["eye"])

    def test_firmware_task_loops_consume_the_messages_at_the_expected_handlers(self):
        schedule = self.report["scheduled"]
        for name in ("3", "4", "split", "split_x240", "disabled"):
            with self.subTest(name=name):
                f = schedule[name]
                self.assertIn("dispatch", f)
                expected = [["0x01AEEB70", "0x01AF2458"], ["0x01A84F3C", "0x01A8D1C4"]]
                if name != "disabled":
                    expected.extend([["0x01AE841C", "0x01AE7F34"], ["0x01A84F3C", "0x01A8B73C"]])
                self.assertEqual(f["dispatch"], expected)

    def test_reader_fetches_fresh_internal_coordinates_even_after_a_public_edit(self):
        for name, x in [("left", 160), ("center", 320), ("public_only", 320), ("right", 480)]:
            with self.subTest(name=name):
                f = self.frames[name]
                self.assertIn("reader", f)
                self.assertEqual(f["reader"]["selector_1"][5:7], [x, 240])
                self.assertEqual(f["reader"]["selector_3"][5:7], [x, 240])
        self.assertEqual(self.frames["empty"]["reader"]["selector_1"][0], 0)

    def test_changing_only_face_input_keeps_eye_on_the_original_ring_frame(self):
        # A hypothetical 320-wide center crop would put its x=160/640 at x=240.
        # The second fixture supplies that center directly. No pixel detection.
        for name, x in [("split", 160), ("split_x240", 240)]:
            with self.subTest(name=name):
                self.assertIn(name, self.report["scheduled"])
                f = self.report["scheduled"][name]
                self.assertEqual(f["submit"]["writes"], [[0xFFF71048, 0x03600000], [0xFFF71004, 1]])
                self.assertEqual(f["slot_address"], "0x03700000")
                self.assertEqual(f["eye"]["frame"][0], f["slot_address"])
                self.assertEqual(f["published"][5], x)
                self.assertEqual(f["masks"], [2, 0x100000, 0])
                lo, _, hi, _ = f["eye"]["bounds_xyxy"]
                self.assertTrue(lo <= x <= hi)
        self.assertEqual(
            self.report["scheduled"]["split"]["eye"]["offsets_sha256"],
            self.frames["left"]["eye"]["offsets_sha256"],
        )

    def test_sampled_eye_pixels_come_from_the_original_frame_on_both_passes(self):
        # A has 37/38, B has 128/129. Both have distinct markers in lanes 2/3.
        for name in ("split", "split_x240"):
            eye = self.report["scheduled"][name]["eye"]
            self.assertIn("windows", eye)
            self.assertEqual(len(eye["windows"]), 2)
            for window in eye["windows"]:
                self.assertEqual(window["dimensions"], [32, 32])
                self.assertEqual(window["samples"], 1024)
                self.assertEqual(window["unique_bytes"], [128, 129])
        self.assertEqual(self.report["frames"]["center"]["eye"]["windows"][0]["unique_bytes"], [0])

    def test_empty_and_missing_history_do_not_queue_eye_search(self):
        self.assertIn("empty", self.frames)
        self.assertEqual(self.frames["empty"]["published"], [0] * 7)
        for name in ["empty", "no_history", "no_current", "eye_off"]:
            with self.subTest(name=name):
                self.assertIn(name, self.frames)
                f = self.frames[name]
                self.assertEqual(f["published"][0], int(name != "empty"))
                self.assertEqual(f["history_count"], int(name not in ("empty", "no_history")))
                self.assertEqual(f["current_count"], int(name not in ("empty", "no_current")))
                self.assertEqual(f["eye"]["reads"], 0)
                self.assertFalse(any(e[0] == 132 for e in f["events"]))
                self.assertEqual(f["eye"]["request_rc"], 0x86)


if __name__ == "__main__":
    unittest.main()
