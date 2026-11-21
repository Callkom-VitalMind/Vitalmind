import queue
import threading
import unittest
from unittest.mock import patch

import numpy as np

from live_causal_observer import (LiveWindow, SharedState, due_tick_after_gaps, frame_for_tick,
                                  observation_status, quality_fields, stop_camera,
                                  torso_discontinuity)
from train_causal_fall import FEATURE_NAMES


def history():
    poses = np.zeros((17, 3), np.float32)
    poses[:, 0] = np.linspace(.2, .8, 17)
    poses[:, 1] = np.linspace(.3, .7, 17)
    poses[:, 2] = 1
    return [(i * .25, poses.copy(), True, "tracked") for i in range(5)]


def head(bias):
    weights = np.zeros(len(FEATURE_NAMES) + 1)
    weights[-1] = bias
    return dict(mean=np.zeros(len(FEATURE_NAMES)), std=np.ones(len(FEATURE_NAMES)),
                weights=weights, threshold=.9)


class FakeProcess:
    def __init__(self, stop_after=None):
        self.stop_after = stop_after
        self.alive = True
        self.terminate_called = False
        self.kill_called = False

    def join(self, *_):
        if self.stop_after == "join":
            self.alive = False
        elif self.stop_after == "terminate" and self.terminate_called:
            self.alive = False

    def is_alive(self):
        return self.alive

    def terminate(self):
        self.terminate_called = True

    def kill(self):
        self.kill_called = True
        self.alive = False


class LiveObserverTests(unittest.TestCase):
    def test_missing_current_frame_is_unknown_even_if_window_has_history(self):
        for fresh, pose_valid in ((False, True), (True, False)):
            status, score, streak, _ = observation_status(history(), fresh, pose_valid, head(10), 1)
            self.assertEqual((status, score, streak), ("unknown", None, 0))

    def test_warmup_and_observation_statuses(self):
        self.assertEqual(observation_status(history()[:4], True, True, head(10), 0)[0], "warming up")
        self.assertEqual(observation_status(history(), True, True, head(10), 1)[:3],
                         ("possible fall", 1 / (1 + np.exp(-10)), 2))
        self.assertEqual(observation_status(history(), True, True, head(-10), 1)[0], "no fall detected")

    def test_camera_stop_graceful_and_forced(self):
        for stop_after, expected in (("join", "graceful"), ("terminate", "terminated_after_timeout"),
                                     (None, "killed_after_timeout")):
            with self.subTest(expected=expected):
                process = FakeProcess(stop_after)
                stop = threading.Event()
                self.assertEqual(stop_camera(process, stop, .01), expected)
                self.assertTrue(stop.is_set())
                self.assertFalse(process.alive)

    def test_processing_stale_overrides_last_prediction(self):
        state = SharedState()
        state.update(**quality_fields("possible fall", .99, []))
        state.last_update -= 1
        snapshot = state.snapshot()
        self.assertEqual(snapshot["unknown_reasons"], ["timing_gap", "processing_stale"])
        self.assertEqual(snapshot["input_quality_status"], "unknown")
        self.assertIsNone(snapshot["fall_score"])
        self.assertIsNone(snapshot["fall_probability"])

    def test_missed_ticks_precede_current_sample(self):
        skipped, current = due_tick_after_gaps(1.0, 1.82)
        self.assertEqual(skipped, [1.0, 1.25, 1.5])
        self.assertEqual(current, 1.75)

    def test_delivered_after_slot_end_is_selected_by_capture_time(self):
        frames = queue.Queue()
        early = (1, 9.99, 10.10, None, "v4l2_buffer_monotonic", None)
        late_delivery = (2, 10.22, 10.33, None, "v4l2_buffer_monotonic", None)
        frames.put(early)
        frames.put(late_delivery)
        with patch("live_causal_observer.time.monotonic", return_value=10.34):
            selected, pending, rejected = frame_for_tick(frames, None, 10, 9.8, threading.Event())
        self.assertEqual((selected, pending, rejected), (late_delivery, None, None))

    def test_stale_capture_is_never_reused(self):
        frames = queue.Queue()
        stale = (1, 9.6, 10.1, None, "v4l2_buffer_monotonic", None)
        future = (2, 10.25, 10.34, None, "v4l2_buffer_monotonic", None)
        frames.put(stale)
        frames.put(future)
        with patch("live_causal_observer.time.monotonic", return_value=10.35):
            selected, pending, rejected = frame_for_tick(frames, None, 10, 9.8, threading.Event())
        self.assertEqual((selected, pending, rejected), (None, future, stale))

    def test_live_window_uses_only_captures_from_the_past_second(self):
        scorer = head(10)
        scorer["window_seconds"] = 1
        window = LiveWindow(scorer)
        pose = history()[0][1]
        times = [10.01, 10.26, 10.51, 10.76, 11.04]
        for stamp in times[:4]:
            _, score, reasons, _ = window.observe(stamp, pose, "tracked", [])
            self.assertIsNone(score)
            self.assertEqual(reasons, ["insufficient_window_history"])
        status, score, reasons, samples = window.observe(times[-1], pose, "tracked", [])
        self.assertEqual([sample[0] for sample in samples], times[1:])
        self.assertEqual((status, reasons), ("possible fall", []))
        self.assertIsNotNone(score)

    def test_input_gaps_and_tracking_breaks_forget_preceding_motion(self):
        scorer = head(10)
        scorer["window_seconds"] = 1
        pose = history()[0][1]
        moved = pose.copy()
        moved[:, 1] += .4
        self.assertTrue(torso_discontinuity(pose, moved, (480, 640, 3)))
        self.assertFalse(torso_discontinuity(pose, pose, (480, 640, 3)))
        for reasons in (["missing_frame"], ["timing_gap"], ["tracking_switch"],
                        ["low_joint_confidence", "tracking_loss"]):
            with self.subTest(reasons=reasons):
                window = LiveWindow(scorer)
                for stamp, *_ in history():
                    window.observe(stamp, pose, "tracked", [])
                status, score, got_reasons, samples = window.observe(1.25, None, "lost", reasons)
                self.assertEqual((status, score, got_reasons, samples), ("unknown", None, reasons, []))
                self.assertEqual(window.streak, 0)
                self.assertEqual(window.observe(1.5, pose, "acquired", [])[2],
                                 ["insufficient_window_history"])


if __name__ == "__main__":
    unittest.main()
