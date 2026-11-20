import unittest

from continuous_review import choose_window


class SelectionTests(unittest.TestCase):
    def window(self, end=10_000_000, eligible=True):
        return dict(window_id=str(end), session_id='test-session', complete=True,
                    window_end_unix_us=end, model_review_eligible=eligible)

    def test_latest_eligible_completed_window_is_selected(self):
        first, latest = self.window(), self.window(11_000_000)
        result = choose_window(dict(review_windows=[latest, first]), 15_000_000, 15)
        self.assertIs(result, latest)

    def test_stale_future_demo_faults_and_unfinished_are_held(self):
        for data in [dict(demo=True), dict(errors=['mic interrupted']),
                     dict(review_windows=[self.window(30_000_000)]),
                     dict(review_windows=[dict(self.window(), complete=False)]),
                     dict(review_windows=[self.window(1_000_000)])]:
            data.setdefault('review_windows', [self.window()])
            self.assertIsNone(choose_window(data, 11_000_000, 5))

    def test_missing_modalities_require_explicit_opt_in(self):
        data = dict(review_windows=[self.window(eligible=False)])
        self.assertIsNone(choose_window(data, 11_000_000, 15))
        self.assertIsNotNone(choose_window(data, 11_000_000, 15, True))

    def test_boolean_end_is_not_a_timestamp(self):
        data = dict(review_windows=[self.window(True)])
        self.assertIsNone(choose_window(data, 1, 15))
