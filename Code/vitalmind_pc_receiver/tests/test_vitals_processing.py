"""Numerical checks of estimates and missing-data behavior, not clinical validation."""
import json
import time
import unittest

import numpy as np

from dashboard_server import LiveState
from vitals_processing import PPGEstimator, calibrated_temperatures, temperature_celsius


BASE_US = 1_700_000_000_000_000


def signal(bpm=72, seconds=8, rate=100, ratio=0.5, noise=0.0, drift=0.0):
    t = np.arange(round(seconds * rate)) / rate
    pulse = np.sin(2 * np.pi * bpm / 60 * t)
    red = 10000 + 200 * ratio * pulse + drift * t
    infrared = 12000 + 240 * pulse + drift * t
    values = np.column_stack((red, infrared))
    if noise:
        values += np.random.default_rng(51).normal(0, noise, values.shape)
    return np.rint(values).astype(np.uint32)


class VitalsProcessingTests(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.estimator = PPGEstimator(clock=lambda: self.now)

    def feed(self, values, rate=100, first=BASE_US):
        self.estimator.add(first, rate, values)
        return self.estimator.snapshot()

    def test_temperature_offsets_and_signed_values(self):
        self.assertEqual(temperature_celsius(464, "skin"), 29.25)
        self.assertEqual(temperature_celsius(519, "ambient"), 32.9375)
        self.assertEqual(temperature_celsius(-16, "ambient"), -0.5)
        self.assertIsNone(temperature_celsius(0, "skin", False))
        self.assertIsNone(temperature_celsius(None, "ambient"))

    def test_temperature_array_preserves_raw_and_missing(self):
        raw = np.array([[464, 519], [0, 0]], dtype=np.int16)
        before = raw.copy()
        result = calibrated_temperatures(raw, [[True, True], [False, True]], ("skin", "ambient"))
        np.testing.assert_array_equal(raw, before)
        np.testing.assert_allclose(result[0], [29.25, 32.9375])
        self.assertTrue(np.isnan(result[1, 0]))
        self.assertEqual(result[1, 1], 0.5)

    def test_known_pulse_rates_and_ratio(self):
        for bpm in (30, 40, 60, 72, 90, 120, 180, 220, 240):
            with self.subTest(bpm=bpm):
                self.estimator.reset()
                result = self.feed(signal(bpm=bpm))
                self.assertIsNotNone(result["heart_rate_bpm"], result)
                self.assertAlmostEqual(result["heart_rate_bpm"], bpm, delta=1.2)
                self.assertAlmostEqual(result["spo2_percent"], 98.757, delta=0.25)

    def test_noisy_pulse_with_drift(self):
        result = self.feed(signal(bpm=78, noise=8, drift=10))
        self.assertAlmostEqual(result["heart_rate_bpm"], 78, delta=1.5)
        self.assertAlmostEqual(result["spo2_percent"], 98.757, delta=0.5)

    def test_different_sample_rate(self):
        result = self.feed(signal(bpm=90, rate=50), rate=50)
        self.assertAlmostEqual(result["heart_rate_bpm"], 90, delta=1)

    def test_warmup_and_empty(self):
        self.assertEqual(self.estimator.snapshot()["status"], "waiting")
        result = self.feed(signal(seconds=2))
        self.assertIsNone(result["heart_rate_bpm"])
        self.assertIsNone(result["spo2_percent"])
        self.assertEqual(result["status"], "collecting")

    def test_flat_zero_and_drift_only_rejected(self):
        for values in (np.full((800, 2), 1000), np.zeros((800, 2)),
                       np.column_stack((10000 + np.arange(800), 12000 + np.arange(800)))):
            with self.subTest(values=values[0]):
                self.estimator.reset()
                result = self.feed(values)
                self.assertIsNone(result["heart_rate_bpm"])
                self.assertIsNone(result["spo2_percent"])

    def test_weak_signal_rejected(self):
        values = signal().astype(float)
        values = (values - [10000, 12000]) * 0.01 + [10000, 12000]
        result = self.feed(values)
        self.assertIsNone(result["heart_rate_bpm"])
        self.assertIsNone(result["spo2_percent"])

    def test_uncorrelated_red_does_not_report_spo2(self):
        values = signal()
        t = np.arange(800) / 100
        values[:, 0] = np.rint(10000 + 100 * np.sin(2 * np.pi * 2.6 * t)).astype(np.uint32)
        result = self.feed(values)
        self.assertIsNotNone(result["heart_rate_bpm"])
        self.assertIsNone(result["spo2_percent"])

    def test_irregular_pulse_rejected(self):
        t = np.arange(800) / 100
        pulse = np.sin(2 * np.pi * (0.7 * t + 0.18 * t ** 2))
        result = self.feed(np.column_stack((10000 + 100 * pulse, 12000 + 240 * pulse)))
        self.assertIsNone(result["heart_rate_bpm"])
        self.assertIsNone(result["spo2_percent"])

    def test_out_of_range_spo2_not_clamped(self):
        result = self.feed(signal(ratio=2.5))
        self.assertIsNotNone(result["heart_rate_bpm"])
        self.assertIsNone(result["spo2_percent"])

    def test_stale_results_expire(self):
        self.assertIsNotNone(self.feed(signal())["heart_rate_bpm"])
        self.now += 2.01
        result = self.estimator.snapshot()
        self.assertEqual(result["status"], "stale")
        self.assertIsNone(result["heart_rate_bpm"])
        self.assertIsNone(result["spo2_percent"])

    def test_interruption_and_rate_change_restart_warmup(self):
        self.feed(signal())
        result = self.feed(signal(seconds=0.2), first=BASE_US + 10_000_000)
        self.assertEqual(result["status"], "collecting")
        self.assertIsNone(result["heart_rate_bpm"])
        result = self.feed(signal(seconds=0.2, rate=50), rate=50, first=BASE_US + 11_000_000)
        self.assertEqual(result["status"], "collecting")

    def test_overlap_not_counted_twice(self):
        values = signal()
        self.feed(values)
        before = len(self.estimator.samples)
        self.feed(values)
        self.assertEqual(len(self.estimator.samples), before)

    def test_incomplete_timestamp_coverage_rejected(self):
        values = signal(seconds=10)
        for start in range(0, 1000, 20):
            self.estimator.add(BASE_US + start * 10_000, 100, values[start:start + 10])
        result = self.estimator.snapshot()
        self.assertEqual(result["status"], "invalid")
        self.assertIsNone(result["heart_rate_bpm"])

    def test_packet_chunks_match_continuous_signal(self):
        values = signal()
        for start in range(0, 800, 17):
            self.estimator.add(BASE_US + start * 10_000, 100, values[start:start + 17])
        result = self.estimator.snapshot()
        self.assertAlmostEqual(result["heart_rate_bpm"], 72, delta=1)
        self.assertAlmostEqual(result["spo2_percent"], 98.757, delta=0.25)

    def test_raw_signal_not_mutated(self):
        values = signal()
        before = values.copy()
        self.feed(values)
        np.testing.assert_array_equal(values, before)

    def test_live_state_exports_calibration_and_estimates(self):
        state = LiveState(vitals=True)
        first = time.time_ns() // 1000 - 8_000_000
        packet = dict(packet_number=1, first_sample_timestamp_us=first,
                      ppg_first_sample_timestamp_us=first, ppg_sample_rate_hz=100,
                      ds18b20_sample_timestamp_us=first, lead_off=None)
        state.vitals(packet, [], signal(), np.array([[464, 519]]),
                     np.array([[True, True]]), ("skin", "ambient"))
        result = state.snapshot()
        self.assertEqual(result["temperatures"]["skin"]["value"], 29.25)
        self.assertEqual(result["temperatures"]["ambient"]["value"], 32.9375)
        self.assertAlmostEqual(result["ppg_vitals"]["heart_rate_bpm"], 72, delta=1)
        self.assertIsNotNone(result["ppg_vitals"]["spo2_percent"])
        json.dumps(result, allow_nan=False)


if __name__ == "__main__":
    unittest.main()
