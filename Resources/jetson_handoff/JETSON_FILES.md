# Files to recover from the Jetson

All paths below are relative to `/mnt/ssd/vitalmind`. On 12 November the project tree was inspected and four actual files were exported to [the partial snapshot](recovered_source_20261112/README.md), with SHA256 hashes. The remaining source, tests, full report and private evidence still require retrieval. Root `Code/` now includes upstream ESP32 TMP117 changes; merge deliberately after complete recovery. Do not create look-alike files from this inventory and label them deployed source.

## Source and configuration

| Path | Purpose |
| --- | --- |
| `Code/vitalmind_pc_receiver/` | Deployed receiver/dashboard and dependencies. Preserve the entire source directory, then compare against GitHub's earlier version. |
| `Code/vitalmind_pc_receiver/dashboard_server.py` | Live state, five-second preview summaries, recording/summary fanout, voice API and saved-review display. |
| `Code/vitalmind_pc_receiver/dashboard.html` | Refreshed UI, voice controls, attached-sensor snapshot and historical model note display. |
| `Code/vitalmind_pc_receiver/voice_chat.py` | Local ASR, bounded conversation, current sensor context, response parsing/grounding and correction. |
| `Code/vitalmind_pc_receiver/usb_audio.py` | Existing capture/timestamp path relevant to the unresolved overlap fault. |
| `ai_v1/` | Recovered schema/runner/examples/tests used by the deployed application. |
| `handoff/project/ai_v1/` and `handoff/docs/` | Preserved original baseline/reference to compare with the active application. |
| `run_review.py`, `run_review_strict.py` | Project-local model endpoint/options and strict experimental variant/guard. |
| `review_guard.py` | Narrow extra checks based on observed fabricated symptoms/unprocessed findings. |
| `window_adapter.py` | Independently implemented adapter; not the missing historical `buffer_to_schema.py`. |
| `review_live_window.py` | One finalized-window export, audit, optional inference, provenance and atomic latest-review publication; LAN endpoint discovery. |
| `test_window_adapter.py`, `test_review_collector.py`, `test_review_guard.py` | Added adapter/window/guard checks. |
| `test_voice_chat.py`, `test_voice_http.py`, `test_chat_sensor_context.py`, `test_chat_reply_format.py` | Voice state, HTTP, sensor snapshot, numeric/format/coverage regressions. |
| `test_dashboard_endpoint.py` | LAN producer endpoint selection/fallback checks. |
| `run_dashboard_lan.sh` | Start a single receiver directly on the physical LAN from a Jetson terminal. |
| `tools/start_model.sh`, `tools/setup_model.sh` | Project-isolated Ollama startup/model setup. Retrieve these small scripts even when excluding the large vendored speech-tool tree. |
| `models/Modelfile` | Small textual model configuration; weights/store are separate and should not be committed. |
| `JETSON_IMPLEMENTATION_STATUS.md` | Original detailed on-board/viva report, distinct from this repository's offline reconstruction. |
| `WINDOW_REVIEW_RUNBOOK.md`, `VOICE_CHAT_RUNBOOK.md`, `DIRECT_DASHBOARD_ACCESS.md` | Original operational documentation. |
| `docs/`, source/hash manifests if present | Imported brief and source-transfer provenance. Inspect before publishing. |

The deployed source was backed up at several checkpoints under `rollback/`, including `bridge_20261101T012206`, `review_display_20261101T012505`, `grounding_guard`, `voice_20261101T034154`, `sensor_chat_20261101T034955`, `sensor_chat_numeric_format`, `reply_format_20261101T040226`, `reply_coverage`, `lan_access_20261101T041428` and `lan_endpoint`. Preserve them on the board; use them locally for comparison rather than committing every duplicate snapshot.

## Evidence to inspect locally

| Path | What it records |
| --- | --- |
| `evidence/receiver_tests.log`, `ai_fixture_tests.log`, `ai_input_validation.log` | Initial software baseline checks. |
| `evidence/bridge_software_checks.log` | Adapter/collector/runner/guard checks at the relevant revision. |
| `evidence/voice_software_checks.log` | Voice/controller/HTTP checks. |
| `evidence/sensor_chat_checks.log` | Sensor-context checks, ending at 58 checks in that phase. |
| `evidence/chat_reply_format_checks.log` | Final 66-check suite before LAN endpoint additions. |
| `evidence/window_reviews/` | Producer → input/audit → local model trace directories; see the evidence guide for known IDs. |
| `evidence/fictional_adapter_check/`, `fictional_guarded_review/` | Preserved fabricated-symptom failure and corrected fictional test. |
| `evidence/latest_review.json` | Atomically published historical note/status read by the dashboard; runtime data, not source. |
| `evidence/acquisition_timestamp_fault.json`, `dashboard_live_before_timestamp_restart.log` | Observed microphone timestamp-overlap telemetry and preceding log. |
| `evidence/voice_setup.log`, `whisper_source_commit.txt`, `whisper_model_metadata.json`, `whisper_sample.*` | Speech source build, model integrity and supplied-file transcription. |
| `evidence/sensor_chat_live_test.*`, `sensor_chat_both_test.*`, `sensor_chat_both_verified.*` | Actual conversational measurement tests, including a rejected intermediate reply. |
| `evidence/chat_json_echo_failure.json`, `chat_prose_regression.*`, `chat_prose_final.*` | Raw-JSON echo failure and prose/coverage replays. |
| `evidence/direct_lan_launch_check.json` | Listener/PID/terminal-independence properties. |
| `evidence/shutdown_check.json` | Verified project shutdown. |

Log files can be overwritten by later runs. Match a report to its input, source hash, model configuration and time. A filename or prior PASS summary is not sufficient evidence for the current source. Review/redact user content and unrelated information before publishing selected evidence.

## Model identity recorded during the sessions

| Artifact | Recorded identity |
| --- | --- |
| GGUF filename | `medgemma-1.5-4b-it.Q4_K_M.gguf` |
| GGUF source | `mradermacher/medgemma-1.5-4b-it-GGUF` on Hugging Face; separate copy downloaded/verified for this project |
| GGUF SHA256 | `ee5121f1b6ffda000f65bcf14b86a653f1beae2438663381f61980e3cf639454` |
| Ollama model name | `vitalmind-medgemma:latest` |
| Ollama digest | `5779fcde608d0a1259fbd54e127c144ec3c6cf20faae1d6f23f6c7cd409c18da` |
| Speech model | `ggml-tiny.en.bin` from the whisper.cpp model distribution |
| Speech model SHA256 | `921e4cf8686fdd993dcd081a5da5b6c365bfde1162e72b08d75ac75289920b1f` |
| whisper.cpp source commit / exact package versions | Recorded on the board; not recovered into this handoff. Read its manifests rather than inventing a version pin. |

These hashes identify recorded artifacts, not today's installed state. The team did not train or fine-tune these weights. Do not commit model weights or redistribute them without checking the applicable upstream terms.

## Keep out of source commits

Exclude `.venv`, compiled tools/whisper.cpp checkout/builds, GGUF/GGML weights, Ollama blobs, caches, temporary voice files, PID/lock files, raw audio/video, captures, arbitrary user transcripts, unredacted reports, private keys/authentication state, rollback duplicates and redundant ZIP archives. Keep the small source scripts/Modelfile and reviewed documentation separately.
