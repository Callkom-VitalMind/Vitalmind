"""Software tests: synthetic PCM and injected scores, no claimed detector accuracy."""
import copy
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np
from jsonschema import Draft202012Validator

from receive_vitalmind import FiveSecondWindows
from replay_audio import PCM_LIMIT, attach_audio, load_window, replay

ROOT = Path(__file__).resolve().parents[2]
START = 1_792_526_400_000_000
SESSION = "session_replay_fixture"
RATE = 44_100


class TestScorer:
    processor_id = "unit_test_injected_score"

    def __init__(self, score):
        self.value = score
        self.blocks = 0

    def score(self, waveform):
        assert waveform.shape == (15_600,) and waveform.dtype == np.float32
        assert np.isfinite(waveform).all() and np.max(np.abs(waveform)) <= 1
        self.blocks += 1
        return self.value


class AudioReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        contract = ROOT / "ai_v1"
        cls.schema = Draft202012Validator(json.loads((contract / "input.schema.json").read_text()))
        cls.fixture = json.loads((contract / "examples/audio_pending.json").read_text())

    def record(self, chunks):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.session = Path(temporary.name) / SESSION
        (self.session / "windows").mkdir(parents=True)
        collector = FiveSecondWindows(self.session, require_audio=True, require_vitals=False)
        collector.configure_audio(dict(source="usb_microphone", sample_rate_hz=RATE, channels=1,
                                       capture_sample_bits=16, timing_basis="portaudio_adc"))
        for offset, duration, value in chunks:
            samples = np.full((int(duration * RATE), 1), value, dtype=np.int32)
            collector.add_regular_samples("audio", START + int(offset * 1_000_000), RATE, samples)
        if not chunks:
            collector.add_regular_samples("ecg", START, 500, np.zeros((8, 1), np.uint16))
        collector.flush_all()
        return load_window(self.session / "windows" / f"window_{START}.npz")

    def review(self, window, signal):
        from datetime import datetime, timezone

        record = copy.deepcopy(self.fixture)
        record["window"]["session_id"] = SESSION
        record["window"]["end_time_utc"] = datetime.fromtimestamp(
            window.end_us / 1_000_000, timezone.utc).isoformat()
        self.schema.validate(record)
        enriched = attach_audio(record, window, signal)
        self.schema.validate(enriched)
        self.assertEqual(record["measurements"], enriched["measurements"])
        self.assertEqual(record["signals"]["ecg"], enriched["signals"]["ecg"])
        return record, enriched

    def test_real_recorder_format_to_review_schema(self):
        window = self.record([(0, 5, 50_000)])
        self.assertEqual(window.rate, RATE)
        scorer = TestScorer(0.8)
        signal, audit = replay(window, scorer, 0.5)
        self.assertEqual(scorer.blocks, 9)
        self.assertEqual(signal["processing_status"], "processed")
        self.assertIn("flagged a cough-like sound", signal["findings"][0])
        self.assertNotIn("0.8", json.dumps(signal))
        self.assertIsNone(signal["features"]["cough_event_count"])
        self.assertEqual(audit["scored_blocks"][0]["start_unix_us"], START)
        self.assertEqual(audit["scored_blocks"][0]["cough_like_score"], 0.8)
        self.assertEqual(audit["cross_stream_alignment"], "unverified")
        self.assertGreater(audit["analyzed_coverage_fraction"], 0.9)
        self.review(window, signal)

    def test_low_score_is_not_missing_or_a_confirmed_absence(self):
        window = self.record([(0, 5, 40_000)])
        signal, audit = replay(window, TestScorer(0.1), 0.5)
        self.assertEqual(signal["processing_status"], "processed")
        self.assertTrue(all(not block["flagged"] for block in audit["scored_blocks"]))
        self.assertIn("No analyzed audio block crossed", signal["findings"][0])
        self.review(window, signal)

    def test_metadata_only_and_missing(self):
        window = self.record([(0, 5, 40_000)])
        signal, audit = replay(window)
        self.assertTrue(signal["available"])
        self.assertEqual(signal["processing_status"], "not_run")
        self.assertFalse(signal["findings"])
        self.assertFalse(audit["scored_blocks"])
        self.review(window, signal)
        window = self.record([])
        signal, audit = replay(window, TestScorer(0.8), 0.5)
        self.assertFalse(signal["available"])
        self.assertIsNone(signal["sample_rate_hz"])
        self.assertEqual(signal["processing_status"], "not_run")
        self.assertEqual(audit["reason"], "audio_missing")
        self.review(window, signal)

    def test_gap_is_never_joined_for_scoring(self):
        window = self.record([(0, 0.6, 50_000), (2, 0.6, 50_000)])
        scorer = TestScorer(0.8)
        signal, audit = replay(window, scorer, 0.5)
        self.assertEqual(scorer.blocks, 0)
        self.assertEqual(signal["processing_status"], "insufficient_signal")
        self.assertEqual(audit["reason"], "no_complete_classifier_block")
        self.assertAlmostEqual(signal["coverage_fraction"], 0.24, places=5)
        self.review(window, signal)

    def test_scoring_uses_capture_time_after_gap(self):
        window = self.record([(0, 0.3, 50_000), (2, 2.9, 50_000)])
        signal, audit = replay(window, TestScorer(0.8), 0.5)
        self.assertEqual(signal["processing_status"], "processed")
        self.assertEqual(audit["scored_blocks"][0]["start_unix_us"], START + 2_000_000)
        self.assertLessEqual(audit["scored_blocks"][-1]["end_unix_us"], START + 4_900_001)

    def test_overlap_and_clipping_block_findings(self):
        for chunks, reason in (
            ([(0, 1.5, 50_000), (1, 2, 50_000)], "timestamp_overlap_or_nonmonotonic"),
            ([(0, 5, PCM_LIMIT - 256)], "too_many_near_full_scale_samples"),
        ):
            with self.subTest(reason=reason):
                window = self.record(chunks)
                scorer = TestScorer(0.8)
                signal, audit = replay(window, scorer, 0.5)
                self.assertEqual(signal["quality"], "poor")
                self.assertEqual(signal["processing_status"], "insufficient_signal")
                self.assertEqual(audit["reason"], reason)
                self.assertEqual(scorer.blocks, 0)
                self.review(window, signal)

    def test_window_identity_and_existing_findings_protected(self):
        window = self.record([(0, 5, 50_000)])
        signal, _ = replay(window, TestScorer(0.8), 0.5)
        record, enriched = self.review(window, signal)
        with self.assertRaisesRegex(ValueError, "already-processed"):
            attach_audio(enriched, window, signal)
        record["window"]["session_id"] = "another_session"
        with self.assertRaisesRegex(ValueError, "session IDs differ"):
            attach_audio(record, window, signal)
        record["window"]["session_id"] = SESSION
        record["window"]["duration_s"] = 10
        with self.assertRaisesRegex(ValueError, "different time intervals"):
            attach_audio(record, window, signal)

    def test_reject_invalid_detector_result(self):
        window = self.record([(0, 5, 50_000)])
        with self.assertRaisesRegex(ValueError, "outside"):
            replay(window, TestScorer(float("nan")), 0.5)

    def test_record_and_preview_ids_require_matching_snapshot(self):
        window = self.record([(0, 5, 50_000)])
        signal, _ = replay(window)
        record, _ = self.review(window, signal)
        record["window"]["session_id"] = "session_preview"
        summary = {
            "session_id": "session_preview", "complete": True,
            "window_start_unix_us": window.start_us, "window_end_unix_us": window.end_us,
            "audio": {"sample_count": len(window.samples), "sample_rate_hz": RATE, "channels": 1},
        }
        snapshot = {"demo": False, "session": str(self.session), "review_windows": [summary]}
        enriched = attach_audio(record, window, signal, snapshot)
        self.schema.validate(enriched)
        summary["complete"] = False
        with self.assertRaisesRegex(ValueError, "finalized review window"):
            attach_audio(record, window, signal, snapshot)
        summary["complete"] = True
        summary["audio"]["sample_count"] -= 1
        with self.assertRaisesRegex(ValueError, "frame counts differ"):
            attach_audio(record, window, signal, snapshot)


if __name__ == "__main__":
    unittest.main()
