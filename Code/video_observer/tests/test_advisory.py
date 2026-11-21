import json
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest

from advisory import AdvisoryLatch, VisibilityReadout
from live_causal_observer import SharedState, quality_fields


class AdvisoryTests(unittest.TestCase):
    def test_latch_persists_and_keeps_original_track(self):
        with TemporaryDirectory() as directory:
            store = Path(directory) / "advisory.json"
            latch = AdvisoryLatch(.90, store)
            self.assertTrue(latch.observe(.90, "first", "run:track-1"))
            initial = latch.warning
            self.assertFalse(latch.observe(.91, "peak", "run:track-1"))
            self.assertFalse(latch.observe(.99, "other", "run:track-2"))
            self.assertFalse(latch.observe(None, "unknown", None))
            self.assertFalse(latch.observe(.25, "below", "run:track-1"))
            restored = AdvisoryLatch(.90, store)
            self.assertEqual(restored.warning, dict(initial, peak_score=.91, peak_sampled_at_utc="peak"))

    def test_clear_uses_warning_id_and_requires_new_crossing(self):
        latch = AdvisoryLatch(.90)
        self.assertTrue(latch.observe(.90, "first", None))
        warning = latch.warning
        self.assertIsNone(latch.clear("different"))
        self.assertEqual(latch.clear(warning["id"]), warning)
        self.assertFalse(latch.observe(.95, "continues", None))
        self.assertFalse(latch.observe(None, "loss", None))
        self.assertTrue(latch.observe(.95, "new crossing", None))
        self.assertNotEqual(latch.warning["id"], warning["id"])

    def test_advisory_is_separate_from_current_score_and_two_score_finding(self):
        state = SharedState(dict(threshold=.90, consecutive_scores=2))
        state.enable_advisory_clear()
        high = quality_fields("no fall detected", .95, [])
        state.update(window_tick=time.monotonic(), **high, schema_version="vitalmind.video.finding/1",
                     sampled_at_utc="first", track_id="run:track-1", possible_fall=False,
                     possible_fall_onset=False, streak=1)
        initial = state.snapshot()
        warning = initial["suspected_fall_advisory"]
        self.assertTrue(initial["advisory_onset"])
        self.assertFalse(initial["possible_fall"])
        unknown = quality_fields("unknown", None, ["invalid_current_pose"])
        state.update(window_tick=time.monotonic(), **unknown, sampled_at_utc="later", track_id=None,
                     possible_fall=None, possible_fall_onset=False, streak=0)
        current = state.snapshot()
        self.assertIsNone(current["fall_score"])
        self.assertIsNone(current["fall_probability"])
        self.assertIsNone(current["possible_fall"])
        self.assertEqual(current["suspected_fall_advisory"], warning)
        self.assertTrue(state.clear_advisory(warning["id"]))
        sink = StringIO()
        state.write_advisory_clears(sink, close=True)
        action = json.loads(sink.getvalue())
        self.assertEqual(action["event"], "suspected_fall_advisory_cleared")
        self.assertEqual(action["advisory"], warning)


class VisibilityTests(unittest.TestCase):
    def test_exit_requires_outward_motion_and_a_current_frame_without_detection(self):
        visibility = VisibilityReadout("run")
        frame = (480, 640, 3)
        seen = visibility.observe(1.0, frame, True, "acquired", "yolo_person", (60, 100, 170, 410))
        clipped = visibility.observe(1.25, frame, True, "tracked", "yolo_person", (-4, 100, 115, 410))
        self.assertEqual(seen["visibility_status"], "tracked")
        self.assertEqual(clipped["visibility_status"], "partially_visible")
        self.assertEqual(seen["track_id"], clipped["track_id"])
        missing_frame = visibility.observe(1.5, None, False, "lost", "no_detection", None)
        occlusion = visibility.observe(1.5, frame, False, "lost", "yolo_person", None)
        exit_view = visibility.observe(1.5, frame, False, "lost", "no_detection", None)
        expired = visibility.observe(2.5, frame, False, "untracked", "no_detection", None)
        self.assertEqual(missing_frame["visibility_status"], "visibility_unknown")
        self.assertEqual(occlusion["visibility_status"], "tracking_lost")
        self.assertEqual(exit_view["visibility_status"], "likely_out_of_frame")
        self.assertEqual(exit_view["visibility_reason"], "recent_outward_motion_at_left")
        self.assertEqual(expired["visibility_status"], "visibility_unknown")

    def test_stationary_person_by_edge_is_only_tracking_lost(self):
        visibility = VisibilityReadout("run")
        frame = (480, 640, 3)
        box = (3, 100, 130, 400)
        visibility.observe(1.0, frame, True, "acquired", "yolo_person", box)
        visibility.observe(1.25, frame, True, "tracked", "yolo_person", box)
        result = visibility.observe(1.5, frame, False, "lost", "no_detection", None)
        self.assertEqual(result["visibility_status"], "tracking_lost")


if __name__ == "__main__":
    unittest.main()
