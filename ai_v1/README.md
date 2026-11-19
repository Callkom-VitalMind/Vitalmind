# VitalMind AI v1: saved-window review notes

This repo copy of the AI v1 runner builds on the original handoff. It accepts
the unchanged v1.0 evidence schema and runs separately from the deployed
Jetson wrapper. [Stage a saved recording](../Code/audio_review/README.md) to build
input, an audit and a deterministic reference note without calling a model.

The runner provides these checks:

- Evidence references are selected from actual input paths through the output
  schema, and the model sees those paths alongside the original field values.
- The prompt is shorter and prioritizes supplied symptoms and measured changes.
- Targeted coverage checks flag omitted current values, trend endpoints, and
  symptom references. These checks do not prove the clinical interpretation.
- Follow-up entries must be questions. Python validation errors appear in a
  separate section, not under the model's question list.
- Narrative text is never replaced with a canned response. Raw output stays in
  every report. The hand-authored illustrative output is used for code tests
  only and is never sent to the model or substituted at runtime.
- Supplied trends and symptoms are placed first in the evidence index. Required
  trend endpoints are highlighted as input facts, without a prepared narrative.
- A failed returned response can receive one model-generated correction attempt
  using validation feedback. Both requests, raw responses, checks and timings
  are retained in `attempts`. Success on the first call does not trigger a second
  call. Repeated failure remains FAIL; there is no template fallback or forced
  success. Service/network failures are not automatically retried.
- Runtime schemas cap the summary, finding text and array sizes. Limitations
  must be distinct, with at most four entries. A modest repetition penalty is
  explicit in the request options. These are generation controls, not evidence
  of improved clinical correctness.
- Actual trend duration is supplied explicitly in seconds. A targeted check
  rejects numeric time spans not supplied by window/history/measurement metadata
  (for example, 5 minutes for the 15-second fixture). It does not detect every
  possible temporal claim or wrong association between otherwise valid times.
- Invalid JSON stopped at the token limit is reported as such. Large invalid
  output is shortened only in terminal display; complete text stays in reports.
- A key finding cannot mix an audio citation with other evidence references.
  The prompt instructs the model to describe audio separately and avoid
  inferred audio-vitals timing or causation. Manually review narrative claims.

This runnable package uses the agreed input schema v1.0 and asks the existing
local MedGemma model for a structured review note: summary, findings with input
evidence, limitations, and relevant follow-up questions. It does not train a
model, process raw audio/ECG, predict outcomes, or establish clinical validity.

Keep the older smoke-test scripts and reports separate from this repo copy.

## One-time setup

From the repo root:

```bash
python3 -m venv .venv-ai
source .venv-ai/bin/activate
python -m pip install -r ai_v1/requirements.txt
python ai_v1/review_window.py --validate-examples
```

The dependency is `jsonschema` 4.25.1 and its supporting packages. The example
checks need no Ollama. For inference, the default is the project's local
Ollama on `127.0.0.1:11435` and the existing `vitalmind-medgemma:latest` model
alias. Check availability with `python ai_v1/review_window.py --check`.
Use `--model` and `--ollama-port` to target a different local test instance.

## First actual model run

```bash
python ai_v1/review_window.py --input ai_v1/examples/context_and_trend.json --max-attempts 1
```

This fictional case includes reported breathlessness, pulse rate, skin
temperature and supplied SpO2 values changing over an observed interval.
Look for correct use of these observations, explicit limitations, and no
invented diagnosis, urgency label or probability. The illustrative note stored
in the examples folder is hand-authored, not a measured model response.
The first diagnostic run above disables retry so its first-attempt behavior
and latency are clear. The default without that flag still permits two calls.

The longer output may take longer than the earlier vital-echo test. The actual
elapsed time will be printed. A PASS covers only targeted software checks;
manually review the statements and whether their evidence really supports them.

## Other cases

```bash
python ai_v1/review_window.py --input ai_v1/examples/complete.json
python ai_v1/review_window.py --input ai_v1/examples/all_missing.json
python ai_v1/review_window.py --input ai_v1/examples/missing_spo2.json
python ai_v1/review_window.py --input ai_v1/examples/audio_pending.json
```

`--validate-only` checks an input without contacting Ollama. `--timeout` controls
the allowed time per request (default 600 seconds). `--model` selects an already
installed model. `--max-attempts 1` disables the single validation-feedback retry;
the default is at most 2 model calls. Responses are never rewritten by Python.

## Results and later sessions

When run from the project directory, reports go in `results/reviews_v1/`.
Each report includes the original input, actual request, raw model response,
parsed response, checks and elapsed time. In VS Code open a report and expand
`parsed_response` to inspect the note. Input validation failures stop before
model inference. Model/response failures are saved with a failing status.
For a retried run, the top-level note is the last model response and `attempts`
retains every response, including the first failed one. Total elapsed time
includes both calls; each attempt also records its own time.

When opening another terminal later:

```bash
source .venv-ai/bin/activate
```

There is no need to reinstall the dependency on every run. `deactivate` leaves
this Python environment when finished.

## Scope and checks

Input validation uses the full Draft 2020-12 schemas plus timestamp, trend
arithmetic and signal-provenance checks. Output generation uses Ollama's JSON
schema format. The output checker tests schema, pointer resolution, coverage
of supplied numeric values/trends and symptom citations, question formatting,
missing evidence state, nonempty limitations, and a few unsupported numerical
claim patterns. It is not a general hallucination or clinical-correctness detector.
An existing JSON Pointer can still be cited for a statement it does not support.

The copied runner changes were checked with fixtures and mocked Ollama responses.
The earlier Jetson one-window wrapper has its own limited model smoke evidence;
this integrated runner has not been evaluated against a fresh model response.

Optional code checks (do not contact the model):

```bash
python -m unittest discover -s ai_v1 -p 'test_*.py' -v
```

See `SCHEMA_GUIDE.md` for field meanings and sensor selection. The offline
stager handles saved-window conversion and freshness. Live scheduling is not
part of this update. Clinical prediction and calibration require suitable
labeled data and a defined validation task.
