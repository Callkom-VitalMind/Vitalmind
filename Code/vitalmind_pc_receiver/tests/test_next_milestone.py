import threading
import unittest

from evaluate_asr import evaluate
from model_readiness import image_capability
from review_scheduler import ReviewScheduler


class NextMilestoneTests(unittest.TestCase):
    def test_audio_errors_are_measured_not_claimed(self):
        result = evaluate([dict(reference='Heart rate is seventy',
                                hypothesis='heart rate seventy'),
                           dict(reference='', hypothesis='invented')])
        self.assertEqual(result['word_errors'], 2)
        self.assertEqual(result['wer'], .5)
        self.assertIsNone(evaluate([])['wer'])

    def test_vision_requires_explicit_support(self):
        self.assertFalse(image_capability({})['image_input'])
        self.assertFalse(image_capability(dict(capabilities=['completion']))['image_input'])
        self.assertTrue(image_capability(dict(capabilities=['vision']))['image_input'])

    def test_overload_replaces_pending_without_growing_queue(self):
        entered, release, finished = threading.Event(), threading.Event(), threading.Event()
        seen = []
        def review(window):
            seen.append(window['id'])
            if window['id'] == 1:
                entered.set()
                release.wait(2)
            else:
                finished.set()
            return 'historical result'
        worker = ReviewScheduler(review)
        try:
            worker.submit({'id': 1})
            self.assertTrue(entered.wait(1))
            worker.submit({'id': 2})
            worker.submit({'id': 3})
            self.assertEqual(worker.snapshot()['pending'], 1)
            release.set()
            self.assertTrue(finished.wait(1))
        finally:
            release.set()
            self.assertTrue(worker.close())
        self.assertEqual(seen, [1, 3])
        self.assertEqual(worker.snapshot()['replaced'], 1)
        with self.assertRaises(RuntimeError):
            worker.submit({})

    def test_old_evidence_never_runs_and_failure_is_visible(self):
        called = threading.Event()
        def fail(window):
            called.set()
            raise ValueError('backend unavailable')
        worker = ReviewScheduler(fail)
        try:
            worker.submit({}, evidence_age_s=20)
            # A barrier via the same condition waits for expiry without sleeps.
            with worker.condition:
                worker.condition.wait_for(lambda: worker.pending is None, timeout=.1)
            self.assertEqual(worker.snapshot()['expired'], 1)
            worker.submit({})
            self.assertTrue(called.wait(1))
        finally:
            worker.close()
        self.assertEqual(worker.snapshot()['failed'], 1)
        self.assertIn('backend unavailable', worker.snapshot()['error'])
