"""Regression tests for data integrity and failed-output handling; no model calls."""
import copy
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
from unittest.mock import patch

import review_window as runner


class ReviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.input_schema, cls.output_schema = runner.load_schemas()

    def record(self, name="context_and_trend"):
        return runner.parse_json((runner.ROOT / "examples" / (name + ".json")).read_text())

    def note(self):
        return runner.parse_json((runner.ROOT / "examples/illustrative_review_note.json").read_text())

    def test_all_examples_validate(self):
        for name in runner.CASE_NAMES:
            with self.subTest(name=name):
                runner.validate_input(self.record(name), self.input_schema)

    def test_contradictory_signal_findings_rejected(self):
        record = self.record()
        record["signals"]["audio"]["findings"] = ["Cough detected"]
        with self.assertRaises(ValueError):
            runner.validate_input(record, self.input_schema)

    def test_stale_number_and_unknown_symptom_provenance_rejected(self):
        for mutate in (
            lambda r: r["measurements"]["spo2"].update(status="stale"),
            lambda r: r["context"].update(source=None),
            lambda r: r["measurements"]["spo2"].update(value=True),
            lambda r: r["measurements"]["skin_temperature"].update(site="core"),
        ):
            record = self.record()
            mutate(record)
            with self.assertRaises(ValueError):
                runner.validate_input(record, self.input_schema)

    def test_invalid_trend_arithmetic_and_future_evidence_rejected(self):
        for mutate in (
            lambda r: r["history"]["trends"][0].update(delta=4),
            lambda r: r["history"]["trends"][0].update(end_time_utc="2026-10-20T14:01:05Z"),
            lambda r: r["history"].update(available_duration_s=1),
            lambda r: r["window"].update(end_time_utc="2026-10-20T14:00:05"),
        ):
            record = self.record()
            mutate(record)
            with self.assertRaises(ValueError):
                runner.validate_input(record, self.input_schema)

    def test_parser_rejects_duplicate_keys_and_nonfinite_numbers(self):
        for text in ('{"a":1,"a":2}', '{"value":NaN}'):
            with self.assertRaises(ValueError):
                runner.parse_json(text)
        record = self.record()
        record["measurements"]["spo2"]["value"] = float("inf")
        with self.assertRaises(ValueError):
            runner.validate_input(record, self.input_schema)

    def test_valid_note_and_bad_evidence_pointer(self):
        note = self.note()
        self.assertEqual(runner.validate_output(note, self.record(), self.output_schema), [])
        note["key_findings"][0]["evidence_refs"] = ["/history/trends/100"]
        self.assertTrue(runner.validate_output(note, self.record(), self.output_schema))

    def test_nested_output_and_missing_summary_fail(self):
        self.assertTrue(runner.validate_output({"review":self.note()}, self.record(), self.output_schema))
        note = self.note()
        del note["summary"]
        self.assertTrue(runner.validate_output(note, self.record(), self.output_schema))

    def test_all_missing_requires_insufficient_evidence(self):
        note = dict(schema_version="1.0",assessment_state="insufficient_evidence",
                    summary="No vital readings or interpreted findings are supplied.",
                    key_findings=[],limitations=["No usable observations."],follow_up_questions=[])
        self.assertEqual(runner.validate_output(note,self.record("all_missing"),self.output_schema), [])
        note["assessment_state"]="review_note_generated"
        self.assertTrue(runner.validate_output(note,self.record("all_missing"),self.output_schema))

    def test_unsupported_core_temperature_claim_fails(self):
        note = self.note()
        note["summary"]="Core temperature is 34.6 degrees C."
        self.assertTrue(runner.validate_output(note,self.record(),self.output_schema))

    def test_request_uses_schema_and_full_record(self):
        request=runner.request_for(self.record(),runner.DEFAULT_MODEL,self.output_schema)
        self.assertEqual(set(request["format"]["required"]),set(self.output_schema["required"]))
        prompt=request["messages"][0]["content"]
        index=json.loads(prompt.split("EVIDENCE_INDEX:\n")[1].split("\nAPPLICATION_CHECK:")[0])
        for pointer,value in index.items():
            self.assertEqual(value,runner.resolve_pointer(self.record(),pointer))
        refs=request["format"]["properties"]["key_findings"]["items"]["properties"]["evidence_refs"]["items"]["enum"]
        self.assertEqual(set(refs),set(index))
        self.assertNotIn("measurements.pulse_rate",refs)

    def test_real_v100_failure_is_rejected(self):
        # Regression for the user's screenshot: copied numbers, no SpO2/trend,
        # dotted references and a statement placed in the question list.
        bad=dict(schema_version="1.0",assessment_state="review_note_generated",
                 summary="Patient presents with breathlessness and a pulse rate of 104 bpm. Skin temperature is 34.6 degC.",
                 key_findings=[
                     dict(statement="Pulse rate is 104 bpm.",evidence_refs=["measurements.pulse_rate"]),
                     dict(statement="Skin temperature is 34.6 degC.",evidence_refs=["measurements.skin_temperature"])],
                 limitations=["No ECG findings are available."],
                 follow_up_questions=["Further investigation into the cause of breathlessness is required."])
        self.assertTrue(runner.validate_output(bad,self.record(),self.output_schema))
        # Correct reference syntax alone must not hide the omitted evidence.
        for finding in bad["key_findings"]:
            finding["evidence_refs"]=["/"+finding["evidence_refs"][0].replace(".","/")]
        problems=runner.validate_output(bad,self.record(),self.output_schema)
        self.assertTrue(any("spo2" in p for p in problems))
        self.assertTrue(any("trend" in p for p in problems))
        self.assertTrue(any("symptoms" in p for p in problems))
        self.assertTrue(any("questions" in p.lower() for p in problems))

    def test_coverage_accepts_decimal_and_sentence_punctuation(self):
        note=self.note()
        note["key_findings"][0]["statement"]="SpO2 changed from 98.0 to 94."
        self.assertEqual(runner.validate_output(note,self.record(),self.output_schema),[])
        note["key_findings"][0]["statement"]="SpO2 changed from 198 to 194."
        self.assertTrue(runner.validate_output(note,self.record(),self.output_schema))

    def test_failed_and_truncated_model_responses_remain_failures(self):
        valid=json.dumps(self.note())
        for response in (
            {"message":{"content":"bad JSON"}},
            {"message":{"content":valid},"done_reason":"length"},
            {"message":None},
        ):
            with patch.object(runner,"http_json",return_value=response):
                report=runner.run_review(self.record(),runner.DEFAULT_MODEL,30,self.input_schema,self.output_schema)
            self.assertFalse(report["passed_targeted_checks"])
            self.assertEqual(report["raw_ollama_response"],response)

    def test_raw_output_preserved_and_cli_report_written(self):
        raw=json.dumps(self.note())
        response={"message":{"content":raw},"done_reason":"stop"}
        with tempfile.TemporaryDirectory() as directory:
            argv=["review_window.py","--input",str(runner.ROOT/"examples/context_and_trend.json"),
                  "--output-dir",directory]
            with patch.object(runner,"http_json",return_value=response),patch("sys.argv",argv),redirect_stdout(io.StringIO()):
                code=runner.main()
            self.assertEqual(code,0)
            report=json.loads(next(Path(directory).glob("review_*.json")).read_text())
            self.assertEqual(report["response_text"],raw)
            self.assertEqual(report["input"],self.record())
            self.assertTrue(report["passed_targeted_checks"])

    def test_validation_mode_does_not_call_ollama(self):
        with patch.object(runner,"http_json",side_effect=AssertionError("Unexpected inference")), \
             patch("sys.argv",["review_window.py","--validate-examples"]),redirect_stdout(io.StringIO()):
            self.assertEqual(runner.main(),0)

    def test_missing_trend_gets_one_model_retry_and_both_outputs_preserved(self):
        bad=self.note()
        bad['key_findings'][0]={'statement':'Oxygen saturation is 94 percent.',
                               'evidence_refs':['/measurements/spo2']}
        valid=self.note()
        replies=[{'message':{'content':json.dumps(note)},'done_reason':'stop'} for note in (bad,valid)]
        with patch.object(runner,'http_json',side_effect=replies) as call:
            report=runner.run_review(self.record(),runner.DEFAULT_MODEL,30,self.input_schema,self.output_schema)
        self.assertEqual(call.call_count,2)
        self.assertTrue(report['passed_targeted_checks'])
        self.assertFalse(report['attempts'][0]['passed_targeted_checks'])
        self.assertEqual(json.loads(report['attempts'][0]['response_text']),bad)
        self.assertEqual(json.loads(report['response_text']),valid)
        second=call.call_args_list[1].args[1]
        self.assertIn('trend 0',second['messages'][0]['content'])

    def test_repeated_omission_stops_after_two_and_stays_failed(self):
        bad=self.note()
        bad['key_findings'][0]={'statement':'Oxygen saturation is 94 percent.',
                               'evidence_refs':['/measurements/spo2']}
        response={'message':{'content':json.dumps(bad)},'done_reason':'stop'}
        with patch.object(runner,'http_json',return_value=response) as call:
            report=runner.run_review(self.record(),runner.DEFAULT_MODEL,30,self.input_schema,self.output_schema)
        self.assertEqual(call.call_count,2)
        self.assertFalse(report['passed_targeted_checks'])
        self.assertEqual(report['attempts_used'],2)
        self.assertTrue(any('trend' in p for p in report['problems']))

    def test_single_attempt_and_network_failure_have_no_retry(self):
        response={'message':{'content':'{}'},'done_reason':'stop'}
        with patch.object(runner,'http_json',return_value=response) as call:
            report=runner.run_review(self.record(),runner.DEFAULT_MODEL,30,self.input_schema,self.output_schema,max_attempts=1)
        self.assertEqual(call.call_count,1)
        self.assertFalse(report['passed_targeted_checks'])
        with patch.object(runner,'http_json',side_effect=OSError('mock offline')) as call:
            report=runner.run_review(self.record(),runner.DEFAULT_MODEL,30,self.input_schema,self.output_schema)
        self.assertEqual(call.call_count,1)
        self.assertFalse(report['passed_targeted_checks'])

    def test_success_on_first_attempt_does_not_retry(self):
        raw=json.dumps(self.note())
        with patch.object(runner,'http_json',return_value={'message':{'content':raw},'done_reason':'stop'}) as call:
            report=runner.run_review(self.record(),runner.DEFAULT_MODEL,30,self.input_schema,self.output_schema)
        self.assertEqual(call.call_count,1)
        self.assertTrue(report['passed_targeted_checks'])
        self.assertEqual(report['response_text'],raw)

    def test_response_schema_has_hard_output_bounds(self):
        schema=runner.response_schema(self.record(),self.output_schema)
        runner.Draft202012Validator.check_schema(schema)
        self.assertEqual(schema['properties']['key_findings']['maxItems'],6)
        self.assertEqual(schema['properties']['limitations']['maxItems'],4)
        self.assertEqual(schema['properties']['follow_up_questions']['maxItems'],2)
        self.assertEqual(schema['properties']['summary']['maxLength'],320)

    def test_repeated_limitations_and_wrong_duration_from_screenshot_fail(self):
        for repeated in (4,20):
            note=self.note()
            note['limitations']=['ECG is not available.']*repeated
            self.assertTrue(runner.validate_output(note,self.record(),self.output_schema))
        note=self.note()
        note['summary']='Oxygen saturation decreased from 98% to 94% over 5 minutes.'
        problems=runner.validate_output(note,self.record(),self.output_schema)
        self.assertTrue(any('Unsupported numeric duration' in p for p in problems))
        note['summary']='Oxygen saturation decreased from 98% to 94% over 15 seconds.'
        self.assertEqual(runner.validate_output(note,self.record(),self.output_schema),[])

    def test_truncated_json_retains_explicit_token_limit_failure(self):
        response={'message':{'content':'{"summary":"unfinished'},'done_reason':'length'}
        with patch.object(runner,'http_json',return_value=response):
            report=runner.run_review(self.record(),runner.DEFAULT_MODEL,30,self.input_schema,self.output_schema,max_attempts=1)
        self.assertFalse(report['passed_targeted_checks'])
        self.assertIn('error',report)
        self.assertTrue(any('token limit' in p for p in report['problems']))


if __name__ == "__main__":
    unittest.main()
