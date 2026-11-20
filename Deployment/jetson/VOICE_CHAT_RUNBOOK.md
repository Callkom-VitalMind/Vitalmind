# Local microphone conversation

All code, tools, models and temporary files live under `/mnt/ssd/vitalmind`.
Run Python from `source .venv/bin/activate`. Keep the dashboard bound to Jetson loopback and use the laptop SSH tunnel to localhost:8000.

## User flow

Refresh the dashboard. In **Talk to MedGemma**, click **Record**, speak English into the Jetson USB microphone, then click **Stop & transcribe**. Recording automatically ends at 15 seconds. Inspect/edit the transcript and click **Send to MedGemma**. The reply appears as text. New conversation clears the limited in-memory chat history.

The conversation uses user speech and at most two prior turns. Each Send attaches a fresh engineering-valid pulse/SpO2 snapshot, or explicit unavailable status. The attached timestamp and age are displayed with the reply. This general conversation path is separate from the schema-checked sensor review path, and is not clinically validated. Recognition can be inaccurate, especially for names, numbers or accents; the editable transcript is deliberate.

## Local processing and bounds

- `voice_chat.py` receives copies from the existing acquisition callback. It does not open a second microphone or listen for questions until Record is clicked.
- Capture is bounded to 15 seconds, one active turn, 2000 input characters, four retained history messages and 256 generated tokens. Generation shares the one-model-operation lock with the sensor review bridge.
- The utterance is converted from the actual device rate to 16 kHz mono using scipy polyphase resampling, with DC removal and gain normalization only for recognition. Original acquisition samples are unchanged.
- Temporary PCM16 WAV/transcript files live in a private `runtime/voice` temporary directory and are deleted after recognition. Chat text stays in process/browser memory; it is not written to session logs by this feature.
- whisper.cpp CPU recognition uses two threads. Its official repository commit is recorded in `evidence/whisper_source_commit.txt`. The installed English tiny model is about 75 MiB; its SHA256 was checked against Hugging Face model LFS metadata and saved in `evidence/whisper_model_metadata.json`.
- The existing MedGemma service at loopback port 11435 handles text chat using eight GPU layers. No cloud speech service is used. Internet was used to install source/weights; routine recognition and model calls are local.
- HTTP control requests require bounded JSON and reject cross-origin browser requests. Keep the service behind the existing SSH tunnel.

## Verification

The build log is `evidence/voice_setup.log`. Whisper's bundled JFK sample is a software/audio-file smoke test, not a microphone hardware test. Its result is saved in `evidence/whisper_sample.txt`. Test modules `test_voice_chat` and `test_voice_http` cover state transitions, idle capture, silence, duration/input limits, stale/rate-changed microphones, cleanup, model errors and HTTP request controls.

The existing microphone timestamp-overlap issue remains a separate sustained-reliability concern. A failed acquisition stream stays visible and a new voice recording requires fresh audio. Do not claim that passing a short voice test establishes long-term capture reliability.

## Rollback

The deployment saves previous dashboard files in a dated `rollback/voice_*` folder. Stop only the project dashboard PID recorded in `runtime/dashboard_live.pid`, restore its backed-up dashboard files, and restart from `.venv`. The separate speech tool/model can remain unused; no system driver or package changes are required to disable voice chat.

Live user test: dashboard reached replied after a 2.52-second microphone utterance; model stage 8.015 seconds, no receiver/voice errors, temporary files cleaned. All 51 software checks passed. Contents remain private in memory.

Sensor-aware chat update: questions attach device-reported pulse/SpO2 at Send time. Readings must be valid, connected and younger than three seconds; receiver faults invalidate them. Older dialogue values are historical and are not reused as current. The UI displays attached values/time; this does not establish clinical normality. All 57 software checks passed.

Final sensor-chat verification: all 58 checks passed. A real attached 70 bpm / 98% snapshot was reproduced by the model in 8.473 seconds; evidence/sensor_chat_both_verified.json. Equivalent integer/decimal formatting is accepted; stale/invalid data stays unavailable.

Response formatting update: model output is constrained to an answer field; only parsed prose is displayed. Metadata echoes, repeated text and truncated output are rejected, with at most one correction attempt. All 66 checks passed. A live screenshot-question replay preserved 73 bpm and supplied qualified interpretation without dumping JSON. Correct recognition mistakes such as Emma in the editable transcript before Send.
