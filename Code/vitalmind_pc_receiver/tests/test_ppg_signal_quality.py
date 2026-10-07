"""Regressions for optical contact, settling and varying pulse amplitude."""
import unittest
import numpy as np
from vitals_processing import PPGEstimator

FIRST_US = 1_700_000_000_000_000


def signal(seconds=8, bpm=67, dc=(115000, 130000), ratio=0.5):
    t = np.arange(round(seconds * 100)) / 100
    pulse = np.sin(2 * np.pi * bpm / 60 * t)
    # Alternating strength and low-frequency drift reduce waveform correlation
    # even when the pulse intervals remain regular.
    envelope = 1.0 + 0.35 * np.sin(2 * np.pi * bpm / 120 * t)
    modulation = pulse * envelope + 0.3 * np.sin(2 * np.pi * 0.28 * t)
    return np.rint(np.column_stack((dc[0] * (1 + 0.006 * ratio * modulation),
                                   dc[1] * (1 + 0.006 * modulation))))


class SignalQualityTests(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.estimator = PPGEstimator(clock=lambda: self.now, fifo_timing=True)

    def test_regular_intervals_with_changing_amplitudes(self):
        self.estimator.add(FIRST_US, 100, signal())
        result = self.estimator.snapshot()
        self.assertIsNotNone(result['heart_rate_bpm'], result)
        # Slow drift and amplitude modulation shift individual optical maxima;
        # this checks a useful pulse estimate, including harmonic rejection.
        self.assertAlmostEqual(result['heart_rate_bpm'], 67, delta=3)

    def test_periodic_background_is_not_finger_contact(self):
        self.estimator.add(FIRST_US, 100, signal(dc=(900, 650)))
        result = self.estimator.snapshot()
        self.assertIsNone(result['heart_rate_bpm'])
        self.assertIsNone(result['spo2_percent'])
        self.assertIn('too low', result['message'])

    def test_contact_floor_can_be_calibrated_for_another_optical_setup(self):
        estimator = PPGEstimator(fifo_timing=True, min_ir_dc=100)
        estimator.add(FIRST_US, 100, signal(dc=(900, 650)))
        self.assertIsNotNone(estimator.snapshot()['heart_rate_bpm'])

    def test_finger_removal_clears_cached_reading_immediately(self):
        self.estimator.add(FIRST_US, 100, signal())
        self.assertIsNotNone(self.estimator.snapshot()['heart_rate_bpm'])
        self.now += 0.1  # Within the usual one-second computation cache.
        self.estimator.add(FIRST_US + 8_000_000, 100, np.tile([900, 650], (17, 1)))
        result = self.estimator.snapshot()
        self.assertEqual(len(self.estimator.samples), 17)
        self.assertIsNone(result['heart_rate_bpm'])
        self.assertIsNone(result['spo2_percent'])

    def test_contact_placement_restarts_warmup(self):
        self.estimator.add(FIRST_US, 100, np.tile([900, 650], (800, 1)))
        self.estimator.add(FIRST_US + 8_000_000, 100, signal(seconds=0.17))
        self.assertEqual(len(self.estimator.samples), 17)
        self.assertEqual(self.estimator.snapshot()['status'], 'collecting')

    def test_slow_optical_level_change_is_settling(self):
        values = signal(seconds=6)
        ramp = np.linspace(0.7, 1.0, len(values))
        self.estimator.add(FIRST_US, 100, values * ramp[:, None])
        result = self.estimator.snapshot()
        self.assertEqual(result['status'], 'settling')
        self.assertIsNone(result['heart_rate_bpm'])

    def test_noise_does_not_replace_missing_pulses(self):
        values = np.random.default_rng(2026).normal([115000, 130000], 1000, (800, 2))
        self.estimator.add(FIRST_US, 100, values)
        self.assertIsNone(self.estimator.snapshot()['heart_rate_bpm'])


if __name__ == '__main__':
    unittest.main()
