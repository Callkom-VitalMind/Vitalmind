from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np
from receive_vitalmind import FiveSecondWindows
from stage_recording import baseline_review, contract, stage
from temporal_evidence import EvidenceTime, demo, time_link
from vitals_processing import Tmp117Reading

START = 1_792_526_400_000_000


class FixtureScorer:
    processor_id = "fixture_only"

    def score(self, waveform):
        return 0.75


class StageRecordingTests(unittest.TestCase):
    def save(self, readings, *, audio=False, temperature=False, reading_ids=None):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        session = Path(tmp.name) / "session_stage_test"
        (session / "windows").mkdir(parents=True)
        writer = FiveSecondWindows(session)
        if audio:
            writer.add_regular_samples("audio", START, 16000, np.full((80000, 2), 50_000, np.int32))
        for i, (offset, valid, value) in enumerate(readings):
            writer.add_vital_reading({
                "timestamp_us": START + offset, "reading_id": reading_ids[i] if reading_ids else i + 1,
                "heart_rate_bpm": 73 if valid else None, "spo2_percent": value,
                "valid": valid, "status": "valid" if valid else "invalid",
                "source": "control_d", "timing_basis": "esp32_ble_receive",
            })
        if temperature:
            writer.add_tmp117(Tmp117Reading(START + 4_000_000, 4321))
        writer.add_regular_samples("ecg", START, 500, np.ones(5, np.uint16))
        writer.flush_all()
        return session / "windows" / f"window_{START}.npz"

    def test_recorded_values_audio_and_reference_review(self):
        path = self.save([(2_100_000, True, 98), (4_200_000, True, 97)], audio=True, temperature=True)
        record, audit = stage(path, FixtureScorer(), 0.5, forearm_skin=True)
        self.assertEqual(record["measurements"]["spo2"]["value"], 97)
        self.assertEqual(record["measurements"]["spo2"]["age_s"], 0.8)
        self.assertEqual(record["measurements"]["skin_temperature"]["value"], 4321/128)
        self.assertEqual(record["signals"]["ecg"]["processing_status"], "not_run")
        self.assertEqual(record["signals"]["audio"]["processing_status"], "processed")
        self.assertEqual(record["history"]["trends"], [])
        self.assertEqual(len(audit["oximeter_receipt_time_trace"]), 2)
        self.assertEqual(audit["window_close_reason"], "shutdown")
        self.assertTrue(audit["audio_spo2_timing"])
        self.assertTrue(all(row["verdict"] == "unknown_timing_error" for row in audit["audio_spo2_timing"]))
        self.assertFalse(contract.validate_output(baseline_review(record), record, contract.load_schemas()[1]))

    def test_latest_invalid_and_stale_are_not_rendered_as_normal(self):
        for readings, expected in (
            ([(3_000_000, True, 98), (4_500_000, False, None)], "invalid"),
            ([(2_000_000, True, 98)], "stale"),
            ([], "missing"),
        ):
            with self.subTest(expected=expected):
                record, audit = stage(self.save(readings, temperature=True))
                self.assertEqual(record["measurements"]["spo2"]["status"], expected)
                self.assertIsNone(record["measurements"]["spo2"]["value"])
                self.assertIsNone(record["measurements"]["skin_temperature"]["value"])
                self.assertEqual(audit["tmp117"]["reason"], "forearm_site_not_confirmed")
                self.assertFalse(record["signals"]["audio"]["available"])
                self.assertEqual(baseline_review(record)["assessment_state"], "insufficient_evidence")
                self.assertFalse(contract.validate_output(baseline_review(record), record, contract.load_schemas()[1]))

    def test_mixed_audio_and_vitals_citation_is_rejected(self):
        record, _ = stage(self.save([(4_200_000, True, 97)], audio=True), FixtureScorer(), 0.5)
        note = baseline_review(record)
        note["key_findings"][-1]["evidence_refs"].append("/measurements/spo2")
        problems = contract.validate_output(note, record, contract.load_schemas()[1])
        self.assertTrue(any("cross-stream timing is unverified" in item for item in problems))

    def test_reused_reading_id_cannot_refresh_old_evidence(self):
        path = self.save([(1_000_000, True, 98), (4_500_000, True, 98)], reading_ids=[8, 8])
        record, audit = stage(path)
        self.assertEqual(record["measurements"]["spo2"]["status"], "invalid")
        self.assertIsNone(record["measurements"]["spo2"]["value"])
        self.assertEqual(audit["oximeter"]["reason"], "reused_reading_id")
        self.assertEqual(audit["oximeter_receipt_time_trace"], [])

    def test_demo_has_clean_and_failure_controls(self):
        cases = demo()["cases"]
        expected = {
            "close_and_bounded": "within_tolerance",
            "same_window_but_separated": "separated",
            "nearby_arrival_time_only": "unknown_timing_error",
            "stale": "unusable_evidence",
            "missing_audio": "missing_evidence",
            "overlapping_error_bounds": "timing_ambiguous",
            "wrong_session": "session_mismatch",
        }
        self.assertEqual({case: result["evidence_check"] for case, result in cases.items()}, expected)
        self.assertEqual(sum(row["same_window_rule_links"] for row in cases.values()), 5)
        a, b = EvidenceTime("s", "mapped", 0, 0, 0), EvidenceTime("s", "mapped", 1000, 1000, 0)
        self.assertEqual(time_link(a, b, 1000), "within_tolerance")
        self.assertEqual(time_link(a, b, 999), "separated")
        self.assertEqual(time_link(a, EvidenceTime("s", "device_ticks", 0, 0, 0), 1000), "timebase_mismatch")


if __name__ == "__main__":
    unittest.main()
