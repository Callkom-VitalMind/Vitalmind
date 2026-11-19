# VitalMind model-input contract v1.0

This package defines the engineering input contract for the next implementation.
It does not change the files already working on your laptop. The current
`run_window.py` 0.1 and `test_medgemma.py` 0.4 use the older smoke-test layout;
they will need an explicit adapter/update before reading these examples.

All examples are fictional. The illustrative output is written to demonstrate
the intended format; it is not an actual MedGemma response or clinical advice.

## Files

- `input.schema.json`: JSON Schema Draft 2020-12 for the input contract.
- `review_note_output.schema.json`: proposed structured output for the next
  MedGemma evaluation task.
- `examples/complete.json`: supplied scalar readings; waveform modalities absent.
- `examples/all_missing.json`: no scalar readings.
- `examples/missing_spo2.json`: one missing scalar reading.
- `examples/audio_pending.json`: recording available, analysis not performed.
- `examples/context_and_trend.json`: fictional symptom and a measured short trend.
- `examples/illustrative_review_note.json`: hand-authored output example for that
  richer fictional input.

## Hardware and ownership

| Input | Current source | How it enters the model record |
| --- | --- | --- |
| SpO2 | Control D pulse oximeter | `measurements.spo2`, percent |
| Primary pulse rate | Control D pulse oximeter | `measurements.pulse_rate`, bpm |
| Skin temperature | TMP117 | `measurements.skin_temperature`, degC, explicit forearm site |
| ECG | AD8232 | `signals.ecg` capture metadata and independently computed features |
| PPG | MAX30102 | `signals.ppg`; optional independently computed secondary pulse rate |
| Audio | USB microphone | `signals.audio`; no findings until a processor actually produces them |
| Camera | USB/CSI camera, optional | `signals.camera` capture metadata; camera analysis is outside v1.0 |

TMP117 and USB audio supersede the earlier DS18B20 and INMP441 choices for this
contract. Source strings are identifiers, not assertions of clinical accuracy.
The exact microphone model and actual capture rates must come from hardware
configuration. The 48 kHz mono value in one fictional example is not a hardware
requirement. No ECG/PPG sampling rates are hard-coded into the contract.

AD8232 is a single-lead ECG front end. Capturing its waveform does not establish
a diagnosis. MAX30102 is an optical sensor module; this contract does not
automatically substitute unvalidated MAX30102 SpO2 estimates for the Control D
reading. Different heart/pulse-rate sources remain explicitly separate.

## Contract sections

1. `schema_version`: `1.0`. A semantic or breaking field change needs a version
   change; the data producer and consumer must agree on the version.
2. `window`: opaque window/session identifiers, UTC end timestamp, duration in
   seconds. Default project window duration is 5 seconds; the schema allows
   other positive durations. Window interval is [end-duration, end).
3. `context`: optional age, reported symptoms, known conditions, oxygen-use
   status, and the source of that information. Unknown fields are null.
4. `measurements`: scalar readings with unit, source, availability status,
   assessed quality, and age relative to window end.
5. `signals`: waveform/camera availability, metadata, processing state, and
   actual downstream results. Unavailable modalities remain represented.
6. `history`: actual retained history duration and independently calculated
   trends. No history is represented by duration 0 and an empty trend array.

## Scalar selection and missing-value rules

- v1 selects the most recent engineering-valid scalar sample timestamped before
  window end, within the source's configured freshness limit. It does not
  average the window or infer a missing number. If a later sample is invalid
  but an earlier one is used, its true age and source-quality information must
  remain visible and the adapter must record the selection in its audit log.
- Freshness limits are per-source adapter configuration, not values invented by
  MedGemma. Until actual device timing is characterized, live use is pending.
- `age_s` is window-end time minus sample acquisition time, not file modification
  time. Host/device timestamps need a consistent clock mapping first. Unknown
  acquisition time cannot be treated as fresh; retain it outside the usable
  scalar payload and mark status `invalid` until mapped.
- `present` means a finite number exists and passes engineering/freshness
  checks; it does not mean healthy or clinically verified.
- `missing`, `stale`, and `invalid` require `value: null`. Retain excluded raw
  values in the source archive/audit log, outside this usable model payload.
- `quality` is `not_assessed`, `acceptable`, or `poor`. `acceptable` must come
  from an implemented device/quality check, never a convenient default.
- Poor quality is a limitation, not evidence of disease. The model may report
  the uncertainty; it must not treat such a value as a verified clinical fact.
- Zero is not a missing-value sentinel. Null is not normal/negative/absent.
- `symptoms: null` means unknown; `symptoms: []` means an explicitly supplied
  empty symptom list. The same distinction applies to known conditions.
- Context values require a real provenance source. A reported symptom does not
  become an independently observed sign. Missing context is allowed.
- `skin_temperature.site` is `forearm_skin` in v1.0. If placement changes, update
  the contract deliberately. Do not turn forearm measurements into core body
  temperature or assert fever/hypothermia from them alone.

## Signal rules

- `available` reports capture availability, not successful medical analysis.
- `sample_rate_hz`, audio `channels`, coverage and frame counts must reflect
  actual files/capture metadata. Unknown metadata stays null.
- `coverage_fraction` is the fraction of the requested window interval covered
  by captured samples, not a confidence score. For ECG, a leads-off flag can
  be known even when no signal is available.
- `processing_status` is `not_run`, `processed`, or `insufficient_signal`.
- A non-null feature or nonempty finding requires available data, status
  `processed`, and a nonempty `processor_id` identifying algorithm/model and
  version. Processor existence does not by itself establish clinical validity.
- Features are ECG-derived heart rate and beat count, PPG-derived pulse rate,
  and audio cough-event count. Each stays null until actually implemented and
  evaluated. No HRV, arrhythmia, respiratory-rate, or wheeze claims are promised
  by the current five-second pipeline.
- An empty `findings` list with `not_run` means no interpretation was performed,
  not that a disease/event was ruled out. Zero cough events is allowed only
  when a processor actually ran and produced zero.
- Camera capture is represented but v1.0 makes no image-based physiological or
  clinical inference. A webcam image is not automatically a validated medical
  imaging input.
- Raw waveform arrays, audio samples and frame pixels remain in local capture
  files. They are processed upstream or, for an explicitly supported vision
  workflow later, sent using the runtime's image attachment interface. A path
  or a base64 string in a JSON prompt is not equivalent to multimodal ingestion.

## History rules

- Trends use actual retained data from the same session and source/measurement
  semantics; never cross patient/session boundaries or use future windows.
- Use at least two distinct measurement times with engineering-valid,
  adequately assessed data. Repeated copies of a carried-forward sensor sample
  do not count as independent points. Do not calculate a trend through invalid,
  stale, or poor-quality samples or a device/site change.
- Each trend carries actual first/last measurement timestamps, first/last
  values, last-minus-first delta, unit and number of distinct points used.
- A SpO2 change is in percentage points, not relative percent. Pulse rate uses
  bpm and skin temperature degC. Delta must equal last_value minus first_value.
- `available_duration_s` is actual usable history, not desired retention. A
  20-second buffer does not imply minutes of observations. The history can be
  short even when it contains several windows.
- A descriptive observed trend is not a prediction of a future event.

## Useful model task

The smoke-test task merely checked transport and output handling. The next
evaluation task is an evidence-grounded review note that combines scalar
measurements, available historical changes, supplied symptoms/context and
upstream signal findings. It should describe important combinations, identify
conflicting/unreliable data, state what cannot be concluded and identify
missing information. It must not manufacture a disease or prognosis from a
short, context-free snapshot.

Every `key_findings` entry must cite one or more JSON Pointer paths into the
input (for example `/history/trends/0`). Resolve the pointer and inspect whether
it actually supports the statement; a valid path alone is not evidence of
semantic correctness. Concise explanations are sufficient; hidden reasoning
traces are not a project requirement.

The proposed output has `schema_version`, `assessment_state`, `summary`,
`key_findings`, `limitations`, and `follow_up_questions`. The state describes
whether a review note has enough evidence; it is not a patient acuity label.
Missing vitals must never be turned into reassuring conclusions.

No free-form LLM confidence number is a calibrated medical probability. A
future risk predictor needs a defined outcome and horizon, representative
labelled data, held-out evaluation and calibration. Its target, probability,
horizon and model version belong to an application-owned prediction result,
not numbers invented in the review note. That task is not finalized before
seeing what the hospital data can support.

## Evaluation and next implementation

1. Preserve the existing working smoke tests as a baseline.
2. Use the included `review_window.py` for v1 input validation, prompt
   construction and review-note output checks. Do not route v1 JSON through
   the older `run_window.py` 0.1.
3. Run the fictional fixtures, additional changed-value/single-missing cases,
   and poor-quality/conflicting/context-dependent examples.
4. Compare MedGemma against a simple deterministic template/rules baseline.
   Measure fact preservation, unsupported statements, evidence use, clinically
   reviewed usefulness and latency. More prose is not evidence of improvement.
5. If the model does not add measurable value, keep deterministic reporting
   for that task and focus modelling effort on a task supported by labels.
6. Adapt the evolving buffer output to this contract separately. Continue
   running AI offline on the laptop until integration is ready.
7. Decide the clinical target with the hospital mentor and dataset. Keep
   patient-level training/validation/test partitions separate, then evaluate
   adaptation and subsequent quantization independently.

The current local inference measured about 10–15 seconds per request. Sampling
five-second windows does not mean this model can process every window in real
time; scheduling and device benchmarking are separate implementation work.

## Primary references

- Google MedGemma model card: https://developers.google.com/health-ai-developer-foundations/medgemma/model-card
- TI TMP117: https://www.ti.com/product/TMP117
- Analog Devices AD8232: https://www.analog.com/en/products/ad8232.html
- Analog Devices MAX30102: https://www.analog.com/en/products/max30102.html

MedGemma 1.5 documents text and image inputs, not a native raw-audio or numeric
ECG input interface. Google positions it as a foundation requiring use-case
adaptation and validation; model benchmark results do not validate this sensor
system. This package is an engineering specification for research development.
