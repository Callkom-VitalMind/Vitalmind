from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time
import unittest

import numpy as np
from dashboard_server import LiveState, run_sensor
from receive_vitalmind import FiveSecondWindows, MAX_PENDING_WINDOWS, WINDOW_US
from vitals_processing import Tmp117Reading


class CaptureIntegrityTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.session = Path(tmp.name)
        (self.session / "windows").mkdir()

    def test_closed_window_cannot_be_reopened_by_any_stream(self):
        recorder = FiveSecondWindows(self.session, require_audio=True, require_vitals=False)
        pcm = np.zeros((4, 2), np.int32)
        recorder.add_regular_samples("audio", 0, 16000, pcm)
        recorder.add_regular_samples("audio", 8_001_000, 16000, pcm)
        path = self.session / "windows/window_0.npz"
        original = path.read_bytes()
        recorder.add_regular_samples("audio", 0, 16000, pcm)
        recorder.add_regular_samples("ecg", 0, 500, np.zeros(4, np.uint16))
        recorder.add_tmp117(Tmp117Reading(0, 4320))
        recorder.add_temperature_sample(0, 1, np.zeros(2, np.int16),
                                        np.ones(2, bool), ("skin", "ambient"), (None, None))
        recorder.add_vital_reading({"timestamp_us": 0})
        recorder.flush_all()
        self.assertEqual(original, path.read_bytes())
        self.assertEqual(recorder.status()["late_dropped"],
                         {"audio": 4, "ecg": 4, "tmp117": 1, "temperature": 1, "vitals": 1})
        self.assertGreater(recorder.progress["audio"], 8_000_000)
        with np.load(path, allow_pickle=False) as data:
            self.assertEqual(data["window_close_reason"].item(), "watermark")

    def test_stalled_vitals_cannot_accumulate_unbounded_audio_windows(self):
        recorder = FiveSecondWindows(self.session)
        for i in range(MAX_PENDING_WINDOWS + 3):
            recorder.add_regular_samples("audio", i * WINDOW_US, 16000, np.zeros((3, 2), np.int32))
        status = recorder.status()
        self.assertEqual(status["pending_windows"], MAX_PENDING_WINDOWS)
        self.assertEqual(status["windows_written"]["pending_limit"], 3)
        with np.load(self.session / "windows/window_0.npz", allow_pickle=False) as data:
            self.assertFalse(data["window_watermark_finalized"].item())
            self.assertEqual(data["window_close_reason"].item(), "pending_limit")
        self.assertFalse(list((self.session / "windows").glob(".window_*")))

    def test_failed_vitals_leave_audio_running_and_clear_stale_temperature(self):
        state = LiveState(audio=True, vitals=True)
        stop = threading.Event()
        now = time.time_ns() // 1000
        state.audio(1, now, 16000, np.ones((320, 2), np.int32))
        state.temperatures["tmp117"] = dict(value=33.75, timestamp_us=now,
                                           received=time.monotonic())
        def disconnect(event):
            raise OSError("simulated link disconnect")
        run_sensor("vitals", state, disconnect, stop)
        self.assertFalse(stop.is_set())
        snapshot = state.snapshot()
        self.assertTrue(snapshot["audio_clip"]["available"])
        self.assertEqual(snapshot["temperatures"], {})
        self.assertIn("disconnect", snapshot["errors"][0])
        self.assertIsNone(snapshot["oximeter_vitals"]["spo2_percent"])


if __name__ == "__main__":
    unittest.main()
