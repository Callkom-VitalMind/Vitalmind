import unittest

import numpy as np

from train_causal_fall import (NET_HIP_VELOCITY, feature_window,
                               fit_logistic, window_label)


def sequence(hip_ys):
    poses = np.zeros((len(hip_ys), 17, 3), dtype=float)
    poses[:, :, 2] = 1
    for i, hip_y in enumerate(hip_ys):
        poses[i, :, 0] = np.linspace(hip_y - .2, hip_y + .2, 17)
        poses[i, :, 1] = np.linspace(.3, .7, 17)
        poses[i, [5, 6], 0] = hip_y - .12
        poses[i, [11, 12], 0] = hip_y
    times = np.arange(len(hip_ys)) * .25
    return poses, times, np.ones(len(hip_ys), dtype=bool), np.full(len(hip_ys), "tracked")


class CausalFeatureTests(unittest.TestCase):
    def test_reversal_changes_signed_time_normalized_motion(self):
        original = feature_window(*sequence([.35, .4, .45, .5, .55]))
        reversed_motion = feature_window(*sequence([.55, .5, .45, .4, .35]))
        self.assertGreater(original[NET_HIP_VELOCITY], 0)
        self.assertLess(reversed_motion[NET_HIP_VELOCITY], 0)
        self.assertAlmostEqual(original[NET_HIP_VELOCITY], -reversed_motion[NET_HIP_VELOCITY])
        self.assertFalse(np.allclose(original, reversed_motion))

    def test_missing_tracking_does_not_become_zero_velocity(self):
        poses, times, valid, tracking = sequence([.35, .4, .45, .5, .55])
        valid[:] = False
        tracking[:] = "lost"
        self.assertIsNone(feature_window(poses, times, valid, tracking))

    def test_net_motion_does_not_bridge_missing_pose(self):
        poses, times, valid, tracking = sequence([.35, .4, .95, .95, 1.0])
        valid[2] = False
        tracking[2] = "lost"
        features = feature_window(poses, times, valid, tracking)
        self.assertIsNotNone(features)
        self.assertAlmostEqual(features[NET_HIP_VELOCITY], .2)

    def test_fall_recording_windows_are_not_all_positive(self):
        row = dict(label=1, dataset="URFD", usable_onset_seconds=2.0,
                   lying_start_seconds=3.0)
        self.assertEqual(window_label(row, 1.5), "negative")
        self.assertEqual(window_label(row, 2.5), "positive")
        self.assertEqual(window_label(row, 3.5), "ambiguous_transition_or_postfall")
        self.assertEqual(window_label(dict(row, usable_onset_seconds=None), 2.5), "unlabelled_onset")

    def test_normalization_uses_training_windows_only(self):
        first = np.zeros(36)
        second = np.ones(36)
        training = [(dict(id="neg", split="train"), {}, [dict(label="negative", feature=first)]),
                    (dict(id="pos", split="train"), {}, [dict(label="positive", feature=second)])]
        validation = [(dict(id="val", split="validation"), {}, [dict(label="negative", feature=np.full(36, 100))])]
        fitted = fit_logistic(training + validation, 1.0)
        np.testing.assert_allclose(fitted["mean"], .5)


if __name__ == "__main__":
    unittest.main()
