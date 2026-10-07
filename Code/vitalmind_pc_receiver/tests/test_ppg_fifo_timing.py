"""Regressions for FIFO timestamp jitter and Jetson camera dependencies."""
import builtins
import threading
import unittest
from unittest.mock import patch

import numpy as np

from camera_preview import CameraPreview
from dashboard_server import LiveState
from vitals_processing import PPGEstimator


FIRST_US = 1_700_000_000_000_000


def pulses():
    t = np.arange(800) / 100
    pulse = np.sin(2 * np.pi * 1.2 * t)
    return np.rint(np.column_stack((10000 + 100 * pulse,
                                   12000 + 240 * pulse))).astype(np.uint32)


class FIFOTimingTests(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.estimator = PPGEstimator(clock=lambda: self.now, fifo_timing=True)

    def feed(self, jitter=True, temperatures=False):
        values = pulses()
        number = 0
        for block, start in enumerate(range(0, len(values), 17)):
            shift = (0, 80000, -80000, 30000, -30000)[block % 5] if jitter else 0
            self.assertTrue(self.estimator.observe_packet(number))
            self.estimator.add(FIRST_US + start * 10000 + shift, 100, values[start:start + 17])
            self.now += len(values[start:start + 17]) / 100
            number += 1
            if temperatures and block % 5 == 0:
                self.assertTrue(self.estimator.observe_packet(number))
                number += 1
        return number

    def test_overlapping_fifo_timestamps_keep_all_samples_and_estimate(self):
        before = pulses()
        self.feed()
        self.assertEqual(len(self.estimator.samples), 800)
        result = self.estimator.snapshot()
        self.assertAlmostEqual(result['heart_rate_bpm'], 72, delta=1)
        self.assertAlmostEqual(result['spo2_percent'], 98.8, delta=0.2)
        self.assertEqual(result['timing_basis'], 'sample_count_at_nominal_rate')
        np.testing.assert_array_equal(np.asarray(self.estimator.samples)[:, 1:], before)

    def test_temperature_packets_do_not_create_false_sequence_gaps(self):
        self.feed(temperatures=True)
        self.assertEqual(len(self.estimator.samples), 800)
        self.assertAlmostEqual(self.estimator.snapshot()['heart_rate_bpm'], 72, delta=1)

    def test_distinct_fifo_packets_may_share_estimated_timestamp(self):
        values = pulses()
        for number, start in enumerate(range(0, 800, 32)):
            self.assertTrue(self.estimator.observe_packet(number))
            self.estimator.add(FIRST_US, 100, values[start:start + 32])
        self.assertEqual(len(self.estimator.samples), 800)
        self.assertAlmostEqual(self.estimator.snapshot()['heart_rate_bpm'], 72, delta=1)

    def test_packet_loss_restarts_warmup(self):
        number = self.feed()
        self.assertIsNotNone(self.estimator.snapshot()['heart_rate_bpm'])
        self.assertTrue(self.estimator.observe_packet(number + 1))
        self.estimator.add(FIRST_US + 8_100_000, 100, pulses()[:17])
        self.assertEqual(len(self.estimator.samples), 17)
        self.assertIsNone(self.estimator.snapshot()['heart_rate_bpm'])

    def test_duplicates_and_out_of_order_do_not_refresh_ppg(self):
        number = self.feed()
        count = len(self.estimator.samples)
        received = self.estimator.last_received
        self.now += 1
        self.assertFalse(self.estimator.observe_packet(number - 1))
        self.assertFalse(self.estimator.observe_packet(number - 2))
        self.assertEqual(len(self.estimator.samples), count)
        self.assertEqual(self.estimator.last_received, received)

    def test_reboot_and_duplicate_zero(self):
        self.feed()
        self.assertTrue(self.estimator.observe_packet(0))
        self.estimator.add(10_000, 100, pulses()[:17])
        self.assertEqual(len(self.estimator.samples), 17)
        self.assertFalse(self.estimator.observe_packet(0))

    def test_wall_clock_interruption_restarts_warmup(self):
        number = self.feed()
        self.now += 2.1
        self.assertTrue(self.estimator.observe_packet(number))
        self.estimator.add(FIRST_US + 8_000_000, 100, pulses()[:17])
        self.assertEqual(len(self.estimator.samples), 17)
        self.assertIsNone(self.estimator.snapshot()['heart_rate_bpm'])

    def test_long_source_gap_restarts_warmup(self):
        number = self.feed()
        self.assertTrue(self.estimator.observe_packet(number))
        self.estimator.add(FIRST_US + 10_000_000, 100, pulses()[:17])
        self.assertEqual(len(self.estimator.samples), 17)

    def test_flat_fifo_signal_still_rejected(self):
        self.estimator.observe_packet(0)
        self.estimator.add(FIRST_US, 100, np.full((800, 2), 10000))
        result = self.estimator.snapshot()
        self.assertIsNone(result['heart_rate_bpm'])
        self.assertIsNone(result['spo2_percent'])

    def test_live_dashboard_uses_fifo_sample_clock(self):
        state = LiveState(vitals=True)
        values = pulses()
        for number, start in enumerate(range(0, 800, 17)):
            shift = (0, 80000, -80000, 30000, -30000)[number % 5]
            stamp = FIRST_US + start * 10000 + shift
            packet = dict(packet_number=number, first_sample_timestamp_us=stamp,
                          ppg_first_sample_timestamp_us=stamp, ppg_sample_rate_hz=100,
                          ds18b20_sample_timestamp_us=stamp, lead_off=None)
            state.vitals(packet, [], values[start:start + 17], [], [], None)
        result = state.snapshot()['ppg_vitals']
        self.assertAlmostEqual(result['heart_rate_bpm'], 72, delta=1)
        self.assertEqual(result['timing_basis'], 'sample_count_at_nominal_rate')


class CameraDependencyTests(unittest.TestCase):
    def test_missing_opencv_reports_actionable_environment_fix(self):
        original_import = builtins.__import__

        def import_without_cv2(name, *args, **kwargs):
            if name == 'cv2':
                raise ModuleNotFoundError("No module named 'cv2'", name='cv2')
            return original_import(name, *args, **kwargs)

        camera = CameraPreview('/dev/video0')
        with patch('builtins.__import__', side_effect=import_without_cv2):
            camera.run(threading.Event())
        result = camera.snapshot()
        self.assertIn('setup_jetson_camera.sh', result['error'])
        self.assertIn('.venv/bin/python', result['error'])
        self.assertEqual(result['frames'], 0)


if __name__ == '__main__':
    unittest.main()
