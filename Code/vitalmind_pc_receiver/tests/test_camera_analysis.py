import time
import unittest

from camera_analysis import CameraAnalysis
from camera_preview import CameraPreview


class CameraAnalysisTests(unittest.TestCase):
    def test_expiry_uses_frame_arrival_and_clears_count(self):
        analysis = CameraAnalysis()
        analysis.publish("ready", 2, 42, time.monotonic() - 4)
        self.assertEqual(analysis.snapshot()["status"], "stale")
        self.assertIsNone(analysis.snapshot()["detections"])

    def test_capture_errors_and_demo_frames_do_not_reach_model(self):
        camera = CameraPreview()
        camera._store(b"jpeg", 123, 640, 480)
        self.assertEqual(camera.analysis_sample()[:2], (b"jpeg", 123))
        camera.error = "camera disconnected"
        self.assertIsNone(camera.analysis_sample())
        camera._store(b"svg", 124, 640, 480, "image/svg+xml")
        self.assertIsNone(camera.analysis_sample())
