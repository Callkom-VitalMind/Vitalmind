"""Contract-aligned experimental variant; baseline source remains unchanged."""
import os
from pathlib import Path
import run_review as launcher
from review_guard import grounding_problems
core = launcher.review_window
_original_schema = core.response_schema
_original_run = core.run_review
_original_validate = core.validate_output

def validate_output(reply, record, schema):
    return _original_validate(reply, record, schema) + grounding_problems(reply, record)

def request_for(record, *args, **kwargs):
    request=launcher.request_for(record,*args,**kwargs)
    if not record["context"]["symptoms"]:
        request["messages"][0]["content"] += "\nNo patient-reported symptom information was supplied. Do not assert cough, breathlessness, or any other symptom as present."
    return request

def response_schema(record, output_schema):
    schema = _original_schema(record, output_schema)
    schema["properties"]["limitations"]["minItems"] = 1
    if not core.evidence_available(record):
        schema["properties"]["assessment_state"]["enum"] = ["insufficient_evidence"]
    return schema

def run_review(*args, **kwargs):
    report = _original_run(*args, **kwargs)
    report["application_variant"] = "strict_contract_v1"
    report["ollama_base_url"] = "http://127.0.0.1:11435"
    return report

if __name__ == "__main__":
    os.chdir(Path(__file__).resolve().parent)
    core.BASE_URL = "http://127.0.0.1:11435"
    core.DEFAULT_MODEL = "vitalmind-medgemma:latest"
    core.response_schema = response_schema
    core.run_review = run_review
    core.request_for = request_for
    core.validate_output = validate_output
    raise SystemExit(core.main())
