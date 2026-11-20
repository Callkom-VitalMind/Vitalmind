# One-window sensor-to-MedGemma review

Work only in `/mnt/ssd/vitalmind`. Activate `source .venv/bin/activate`.

The historical `buffer_to_schema.py` was not recovered. `window_adapter.py` is a new independent adapter, version `summary_adapter_0.1`; it makes no claim to reproduce the historical 95 tests.

## Acquisition and timing

Keep exactly one reader on `/dev/rfcomm0`. Launch `python -u -B Code/vitalmind_pc_receiver/dashboard_server.py --audio-device 'USB PnP Sound Device' --vitals-port /dev/rfcomm0` in preview mode. The current deployment runs this in the background, with PID `runtime/dashboard_live.pid` and log `evidence/dashboard_live.log`.

Audio and actual Control D reading events are grouped into consecutive Unix-time five-second intervals. ESP32 PING/PONG midpoint clock mapping is engineering synchronization; BLE receipt time is not optical acquisition time, and oximeter averaging latency is unknown. No sample-accurate cross-sensor precision is claimed.

Summaries finalize after a three-second arrival allowance. Later chunks/readings are dropped and counted. There are at most 12 retained windows (about 60 seconds), and at most 256 reading records per window. Overflow prevents adaptation. These are consecutive buckets, not overlapping windows. In record mode the original recorder and in-memory summary both receive callbacks.

## Adapt and audit

`python -B review_live_window.py` captures one finalized window and writes `producer_window.json`, schema-validated `input.json`, `audit.json`, and provenance under a unique `evidence/window_reviews/` directory. It does not invoke the model unless `--infer` is supplied.

`python -B review_live_window.py --infer` allows one local model attempt if a fresh scalar is available. `--infer --allow-incomplete` explicitly evaluates missing-evidence handling. One process lock prevents concurrent one-window reviews. There is no continuous inference queue.

The independently implemented adapter checks interval, timestamps, source, reading identity, engineering ranges and configured freshness (default three seconds, not a clinically validated threshold). It selects the latest eligible actual reading before window end and preserves its true age. Every candidate inclusion/exclusion is audited. Stale/invalid/missing values stay null. There are no fabricated history trends or substituted temperatures. Unverified modalities remain unavailable; captured audio stays `not_run`, with cough count null. RMS/peak remain engineering diagnostics in the audit; sample counts alone do not establish temporal coverage.

The runner uses isolated Ollama loopback port 11435 and `vitalmind-medgemma:latest`. Input, output, source hashes, runtime/model metadata, attempts, failures and timings stay in project evidence. `evidence/latest_review.json` is atomically published for the dashboard. Only notes passing targeted checks are displayed; failed attempts remain in saved evidence. The UI labels the historical observation interval and age. Targeted checks are not general semantic or clinical validation.

## Verification and rollback

`PYTHONPATH=$PWD/ai_v1 python -B -m unittest -v test_window_adapter test_review_collector test_review_guard ai_v1.test_review_window` runs the 39 software checks. Hardware finger-removal/reconnect, actual SpO2 transfer, saved raw recording/reload, sustained thermal/resource and clinical validation remain separate acceptance work.

The November 1 smoke run used real captured microphone availability and missing oximeter data. One model attempt returned `insufficient_evidence` in 32.736 seconds and passed targeted checks. This does not establish correct output for valid SpO2/HR or clinical use.

Prior files are preserved in dated `rollback/bridge_*` directories. Stop only the project receiver process, restore the desired backed-up files, and restart from `.venv`. Do not alter previous-team projects or the existing Tailscale account. No firmware, drivers or global model service were changed.

Observed fictional symptom-hallucination failure and corrective guard are documented in JETSON_IMPLEMENTATION_STATUS.md. Guarded real valid-scalar smoke review passed in 36.743 s.
