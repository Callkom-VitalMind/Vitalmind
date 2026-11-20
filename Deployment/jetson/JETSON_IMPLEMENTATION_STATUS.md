# VitalMind implementation and viva log

## Current brief for viva
1. We chose the SSD because system storage was nearly full. New project files stay in /mnt/ssd/vitalmind.
2. We imported the supplied receiver/firmware source and AI handoff, verified their hashes and preserved the original baseline. We did not develop all imported code from scratch.
3. We created an ARM Python environment and ran 42 receiver software tests, 22 AI fixture tests and five schema examples successfully.
4. We downloaded a separately verified MedGemma Q4_K_M artifact and isolated its model storage/service from the previous team's project.
5. Problems: model alias needed :latest; automatic GPU allocation failed; eight GPU layers completed inference. CPU-only diagnostic was slower. No driver/global power changes were needed.
6. Model outputs initially failed because limitations were empty and one all-missing answer used the wrong review state. We preserved failures and tested a separate generation-schema variant that enforces the existing contract.
7. That variant passed one fictional all-missing case in 40.876 seconds, one attempt. No general accuracy, clinical validity or sustained throughput claim follows.
8. Remaining: real USB microphone/ESP32 acquisition, original adapter recovery or documented new adapter, real-window integration, broader model evaluation, sustained profiling and five separate research pilots.


## Scope
New project at /mnt/ssd/vitalmind on Jetson 10.132.21.206. Existing SSD projects belong to the previous team; they are not our implementation. All new project files, environments, captures and model artifacts stay inside this folder. No push or firmware flashing performed.

## 1. Storage and connection inspection
- Verified Orin Nano Super, ARM64, L4T R36.4.7, 7.4 GiB RAM and Python 3.10.12.
- SSD mounted as ext4 at /mnt/ssd: 197 GiB free. System partition has only 1.3 GiB free.
- Why SSD: enough space for model weights and recordings without filling system storage.
- User explicitly authorized deletion of old /home/sarcs/callkom before this new project. It was removed, with no verified pendrive backup. The removed contents cannot be claimed preserved. Main receiver Python hashes matched the laptop before deletion.

## 2. Source staging
- Copied supplied laptop receiver and ESP32 source into Code/. This is an imported starting baseline, not newly developed work or proof of hardware operation.
- Copied supplied AI handoff into handoff/ without changing its recovered baseline.
- Source manifest records SHA256 hashes; transfer is checked against bundle SHA256.
- Problem: SSH control socket was absent. Used the existing authenticated visible SSH terminal and a temporary one-file LAN transfer endpoint with SHA256 verification. No passwords in chat or files.

## 3. Blockers at initial inspection
- USB microphone and camera not currently detected. RFCOMM port absent; ESP32 paired but disconnected. Hardware tests pending.
- System Python lacks sounddevice and jsonschema. An ARM environment inside this folder is needed.
- Existing Ollama 0.30.6 service and medgemma:latest belong to previous team. Existing model tag is not proof of the required checkpoint. Do not alter their service/model.
- Historical buffer_to_schema.py, adapter config/tests and C1/C2 checker were not found in the bounded search; absent from supplied handoff too. Historical 95 tests are not current evidence.
- Pendrive remains unmounted; free space/backup/restore not verified. No further cleanup authorized.

## Evidence categories
Software tests, model factuality evaluation, actual hardware tests and clinical validation are separate. At initial staging none had passed; later sections record completed checks. No clinical validation claimed.

## Initial next action (completed below)
Verify staged source hashes; create SSD-only Python environment; run acquisition regression tests and recovered AI fixture tests; inspect model provenance before import.

## 4. ARM Python environment and software baseline
- Created .venv using system Python 3.10 and --system-site-packages to reuse installed ARM NumPy/OpenCV/pyserial without modifying them.
- Installed sounddevice and jsonschema 4.25.1 in .venv; temporary/cache paths under runtime/. No apt installation performed.
- Receiver: 42 software regression tests passed (mock serial/audio and local HTTP). See evidence/receiver_tests.log.
- Recovered review runner: 22 fixture/mocked-response tests passed. See evidence/ai_fixture_tests.log.
- All five fictional JSON inputs passed schema/semantic validation. No model contacted. See evidence/ai_input_validation.log.
- Copied recovered ai_v1 into project root for use; handoff/ remains unchanged as baseline.
- Why: verify parsing, missingness, stale/duplicate handling and storage logic before using actual sensors or model inference.
- These are not sensor hardware tests, actual model evaluations or clinical validation.

## 5. MedGemma preparation
- Model weights need no fine-tuning for the initial structured-review baseline.
- Required changes are application prompt, explicit sensor-to-schema adapter, factuality checks, bounded scheduling and provenance.
- Previous team's medgemma:latest is not accepted as our baseline solely by its name.
- Checking local GGUF against published SHA256 for mradermacher/medgemma-1.5-4b-it-GGUF Q4_K_M:
  ee5121f1b6ffda000f65bcf14b86a653f1beae2438663381f61980e3cf639454
- Source: https://huggingface.co/mradermacher/medgemma-1.5-4b-it-GGUF/blob/main/medgemma-1.5-4b-it.Q4_K_M.gguf
- A matched local artifact can be copied; otherwise obtain a separate verified artifact in models/.
- Existing Ollama service and previous team's project remain unchanged.

## 6. Isolated model setup started
- Local existing GGUF hash differs from requested published artifact; not imported as the baseline.
- Downloading a separate SHA256-verified Q4_K_M artifact into models/.
- Added tools/setup_model.sh and tools/start_model.sh, isolated model store and loopback port 11435.
- Added run_review.py wrapper; recovered runner source remains unchanged.
- No training or weight edits; input conversion and factuality evaluation remain pending.
- Setup log: evidence/model_setup.log. Background PID recorded in runtime/model_setup.pid.

## 7. Model artifact imported; alias issue resolved
- Downloaded GGUF passed published SHA256 check. Registered separate model in models/ollama on port 11435 using autodetected gemma3-instruct template.
- Initial no-inference environment check failed: model name without :latest did not exactly match the API tag.
- Fix: changed only run_review.py default alias to vitalmind-medgemma:latest. Recovered ai_v1 source remains unchanged.
- We did not fine-tune or edit model weights. Original GGUF hash and effective runtime Modelfile are saved in evidence/.
- Starting actual fictional-input model checks; results must be recorded separately from software tests.
- Actual model case all_missing: exit 1 (0=targeted checks pass, 1=failed response, 2=input/environment error). See evidence/model_all_missing.log. Manual evidence review still required.
- Actual model case context_and_trend: exit 1 (0=targeted checks pass, 1=failed response, 2=input/environment error). See evidence/model_context_and_trend.log. Manual evidence review still required.
- Actual model case missing_spo2: exit 1 (0=targeted checks pass, 1=failed response, 2=input/environment error). See evidence/model_missing_spo2.log. Manual evidence review still required.
- Actual model case audio_pending: exit 1 (0=targeted checks pass, 1=failed response, 2=input/environment error). See evidence/model_audio_pending.log. Manual evidence review still required.

## 8. Actual GPU inference failure and diagnostic
- All four fictional cases failed before generation with CUDA memory allocation errors for model/context/KV buffers. These are runtime failures, not generated factuality scores. Raw errors retained in results/model_baseline/.
- No GPU inference success claimed. Resource sample is only 20 seconds, not sustained profiling or an energy benchmark.
- Added explicit VITALMIND_NUM_GPU override to the launcher; requested options remain visible in saved requests. Recovered runner baseline unchanged.
- Trying one CPU-only all-missing case with one attempt and 300-second timeout. No drivers, power modes, global services or weights changed.

## 9. Source preservation and hardware status
- Reverified 60 imported source/document files against transfer hashes; no changes. Mutable report excluded. Working ai_v1 is byte-identical to preserved handoff baseline.
- Real audio-device enumeration found only onboard/virtual ALSA devices; no USB microphone. See evidence/audio_devices.log. Receiver help command works in the new environment.
- Acquisition regression tests use mock devices; no microphone, oximeter or combined hardware test has passed yet.
- Current source still uses DS18B20 temperature fields and inherited offsets; these are not validated TMP117/skin/core temperature calibration results.
- CPU diagnostic loaded the model with 4096 context and API-reported size_vram=0; response pending at this checkpoint. This is CPU execution, not GPU offload.
- Model files currently use approximately 7.0 GiB including original verified GGUF and Ollama import artifacts; SSD has approximately 190 GiB free.
- Next: inspect actual CPU response, address GPU resource fit inside project configuration, then test connected microphone/ESP32 before sensor-to-AI integration.

## 10. First actual generated review (CPU)
- CPU-only all-missing case generated a response in 76.793 seconds; context 4096, one attempt.
- Returned insufficient_evidence and no fabricated normal scalar values in the inspected note.
- Targeted checker correctly FAILed the response because limitations was empty. This single example does not establish general factuality.
- Preserved raw response, full request and timings in results/cpu_diagnostic/all_missing/. No output was rewritten to force a pass.
- Next diagnostic: explicitly request 8 GPU layers instead of automatic full offload, permit the original runner one correction, preserve both attempts. No global resource configuration changed.

## 11. Reduced GPU offload and contract variant
- Eight requested GPU layers completed two attempts in 78.945 seconds without CUDA allocation failure. API size_vram was 1,107,726,171 bytes. This is one short run, not sustained resource validation.
- Both attempts retained. Final answer failed: empty limitations and wrong assessment state for all-missing input. No fabricated normal scalar values observed in the inspected final answer.
- Launcher now defaults to eight GPU layers; explicit VITALMIND_NUM_GPU=0 still selects CPU diagnostics.
- Root cause in output contract: generation grammar allowed empty limitations although checker requires nonempty limitations. Added a separate run_review_strict.py variant with minItems=1 and an all-missing-only insufficient_evidence state constraint.
- This aligns generation with existing application checks; it does not establish general semantic factuality or clinical accuracy. Model text is not rewritten.
- Preserved imported baseline byte-for-byte; strict reports carry application_variant=strict_contract_v1. Running one separate single-attempt all-missing test.

## 12. Initial setup checkpoint
- Strict contract variant all-missing: targeted checks PASS, 40.876 seconds, one attempt. Manually inspected summary/findings/limitations: insufficient evidence, missing signals stated, no invented normal scalar measurements.
- Report: results/strict_contract_v1/all_missing/review_20261031T123003868366Z.json.
- Only one fictional strict-variant case has been evaluated; other cases and broader semantic review remain pending. Baseline failures remain visible.
- No sensor hardware acceptance, clinical validation, model training, firmware flashing or GitHub push performed.
- All new Jetson files are inside /mnt/ssd/vitalmind. Previous-team model/service unchanged. Project Ollama remains listening on loopback 11435; it is not a boot service.
- Immediate next action: connect USB microphone, power ESP32/oximeter, confirm real device identity, recreate missing RFCOMM binding with user-entered sudo if needed, then run acquisition and recording/reload checks.

## Live reconnect check (2026-10-31)
- Shared SSH reconnected to sarcs@10.132.21.206; project path and SSD mount guard passed.
- USB mic enumerated as card 2 (USB PnP Sound Device); a three-second ALSA capture to /dev/null completed. ALSA negotiated 44.1 kHz despite the requested 16 kHz. This confirms stream capture only; signal quality/level and application integration remain unverified.
- ESP32 VitalMind-Vitals remains paired/trusted but disconnected; no /dev/rfcomm device exists. ESP32 acquisition is not operational in this check.
- The isolated MedGemma service on port 11435 responds with vitalmind-medgemma:latest. Ollama processes are running; no VitalMind receiver/dashboard process was found.
- Outcome: USB input path is minimally functional; full VitalMind combined acquisition/dashboard is not yet running. No clinical validation.

## ESP32 and microphone connection check (2026-10-31)
- Confirmed the only ESP32 address is CC:50:E3:BE:D0:0A (VitalMind-Vitals), paired/trusted and exposing the Serial Port Profile. BlueZ connect returned profile-unavailable and the device remained disconnected. No /dev/rfcomm0 exists. Passwordless sudo was unavailable, so RFCOMM binding needs the owner to enter the Jetson password.
- USB mic is card 2 device 0 (USB PnP Sound Device), receiver index 24. Three-second 16 kHz mono capture through plughw:2,0 returned 48,000 samples (RMS 46.6, peak 230); no audio was saved.
- Started dashboard with --audio-device 24 --audio-rate 16000; startup confirmed at http://127.0.0.1:8000 in preview-only, no-record mode. Paused it to perform the ESP32 privileged bind; restart after RFCOMM is created.

## Laptop dashboard and live device verification (2026-10-31)
- Bound ESP32 VitalMind-Vitals (CC:50:E3:BE:D0:0A) at /dev/rfcomm0; applied a per-device ACL for sarcs because the node is root:dialout. Receiver opened SPP, synchronized the ESP32 clock (best observed RTT 22.4 ms), and received live vitals packets.
- Receiver mic index 24 is USB PnP Sound Device (hw:2,0). Forced 16 kHz is unsupported; using its native 44.1 kHz avoids errors. Live API reported 493,866 audio frames at about 44.0 kHz, 9 vitals packets, and no errors at the check.
- Dashboard running on Jetson loopback port 8000 in preview-only mode. Laptop SSH tunnel maps localhost:8000 to Jetson localhost:8000; HTTP and live API checks succeeded. Firefox was opened via xdg-open. Open http://localhost:8000 on the laptop.
- Control D oximeter remains disconnected; no readings. No files were recorded. This is hardware acquisition verification, not clinical validation.

## Dashboard refresh and inference-path check (2026-10-31)
- Added a responsive midnight/teal visual theme, refreshed metric cards/buttons/tables and hover styling. Original dashboard HTML preserved as dashboard.html.pre-theme.bak. Served page check confirmed theme; no browser visual QA performed.
- Live dashboard remains preview-only: sensor frames/packets are held in process memory; no session/audio is written. --record enables capture under captures/session_...
- Dashboard documentation states automatic model inference is future work. Live sensor data is not routed to MedGemma; the isolated model was separately exercised on a single fictional case, not this live stream.
- Latest API check: no errors, USB audio at 44.1 kHz and ESP32 vitals packets arriving. Control D SpO2 object currently reports disconnected/null; user reports seeing SpO2 in UI, so confirm the live display against this backend field before claiming it is being received.

## Bounded review-window step (2026-10-31)
- Replaced the memory-only no-op window sink with bounded five-second summaries, retaining at most 12 windows in RAM. Summary fields include UNIX-microsecond bounds, audio sample count/rate/RMS/peak/clipping, compact vital readings, and missing/invalid flags; raw audio is not duplicated.
- Added review_windows to /api/live. AST/CLI check passed. Live API check showed zero errors, audio samples at 44.1 kHz and a timestamped window with audio features and vitals_missing when no reading fell in that interval. This correctly avoids inventing values.
- This completes the first acquisition-window slice only. No sensor window is sent to MedGemma yet; no model output is generated from live data.

## Timestamped review payload refinement (2026-10-31)
- The project .venv is activated in the shared Jetson shell; the running dashboard is launched with its python executable. Continue future Python commands after .
- Review summaries now carry schema_version, stable window_id, Unix-microsecond start/end, epoch-aligned 5-second basis, completion state, quality flags, and model_review_eligible. Windows with any missing/invalid/clipped signal are not marked eligible. No raw audio in the summary.
- Synchronization: audio uses host ADC timestamps; ESP32 timestamps are offset to host Unix time from three PING/PONG midpoint measurements, then both are assigned to the same epoch-aligned 5-second buckets. Cross-stream precision is explicitly marked unvalidated.
- Validation: syntax/CLI succeeded; live API had no receiver errors, three completed windows and zero ready windows because vitals_reading_count was zero and latest flags were [vitals_missing]. ESP32 packet counter alone is not proof that valid SpO2 readings were included. No data sent to MedGemma.

## November 1: one actual sensor window through local MedGemma
- Implemented independent summary_adapter_0.1 (historical adapter source remains unavailable), review_live_window.py, producer-window retention/arrival fixes, saved input/audit/provenance, and dashboard review display. Python execution uses /mnt/ssd/vitalmind/.venv/bin/python.
- Window handling: consecutive epoch-aligned five-second buckets, three-second arrival grace, at most 12 retained buckets, bounded/deduplicated vital reading lists, late-arrival count; record mode now retains the summary API via callback fanout. Cross-stream timing precision and oximeter averaging latency remain unvalidated.
- Adapter validates interval/source/timestamps/reading IDs/ranges and source freshness (engineering default three seconds). It selects actual fresh readings with true age, audits exclusions, keeps missing values null, and leaves unsupported signal processors not_run. RMS/peak stay engineering diagnostics; no cough count or medical audio interpretation was invented.
- Deployed with rollback snapshots: rollback/bridge_20261101T012206, rollback/review_display_20261101T012505, rollback/grounding_guard. WINDOW_REVIEW_RUNBOOK.md documents operation and rollback.
- Software: 39 checks passed in the ARM virtualenv (14 adapter/collector, 3 grounding guard, 22 recovered runner tests). Local JavaScript syntax check passed. Evidence: evidence/bridge_software_checks.log. Browser visual QA was not performed; dashboard HTML/API and laptop localhost tunnel were verified.
- Actual missing-oximeter captured window: evidence/window_reviews/0dbf336e96474559a98fd214d277a2fa. One local model attempt in 32.736 s returned insufficient_evidence, preserved missing scalar values, and passed targeted checks plus the new independent guard.
- Important preserved failure: evidence/fictional_adapter_check contains a fictional 97%/73 bpm example where the original checker reported PASS despite fabricated cough/breathlessness. independent_acceptance.json rejects it. Added a narrow unsupported-symptom/negative-cough guard and explicit missing-symptom prompting; this is not a general semantic hallucination detector. Revised fictional evaluation passed in 29.364 s without fabricated symptoms; reports retained under evidence/fictional_guarded_review.
- Actual valid Control D hardware window after user finger-contact setup: evidence/window_reviews/091872c3db684fbab15d2e097ba9e7ed. Producer -> audit -> model input values and timestamps were cross-checked: SpO2 97%, pulse 65 bpm, observation age relative to window end 0.052566 s. These are individual device-reported readings, not accuracy/calibration measurements. Audio capture metadata was included at 44.1 kHz, with analysis not_run.
- The actual local model returned the same 97% and 65 bpm, noted missing skin temperature and symptom context, and passed targeted checks in one attempt (36.743 s). Manually inspected summary/findings were supported by that saved input. Source manifest, raw response, request, attempt timing, selected-reading audit, and model/runtime provenance are saved beside the input.
- Latest checked historical note is atomically published at evidence/latest_review.json and shown in the dashboard with observation end/age. Failed notes are not displayed as accepted. Receiver remains independent, running in preview mode with evidence/dashboard_live.log and runtime/dashboard_live.pid; no raw microphone recording was enabled by this change.
- Completed slice: one-window real producer export -> independent adapter/audit -> validated v1 input -> local MedGemma -> checked saved note -> dashboard. This is software/hardware integration evidence, not clinical validation or a claim of sustained reliability.
- Next: bounded live scheduling and profiling. Reviews took about 30-37 s while windows arrive every 5 s; do not create an unbounded FIFO or promise one review per window. Finger removal, reconnect, raw-recording/reload, clock-jump/overload and sustained resource/thermal acceptance remain separate work. Existing Tailscale identity/services and previous-team projects were not modified.

## Extended acquisition fault after successful window review
- Final extended check found USB audio: USB microphone timestamps moved backwards/overlapped. The existing receiver halted acquisition instead of silently rewriting timestamps. This is a real reliability issue, not a model/adaptation failure.
- Saved errors/counters/audio metadata (without audio waveform) in evidence/acquisition_timestamp_fault.json and the preceding log in evidence/dashboard_live_before_timestamp_restart.log. Restarted the verified project receiver only.
- The prior saved real-window/model trace remains valid for that interval, but sustained acquisition acceptance is not complete. Next immediate engineering action: instrument PortAudio ADC timestamps and characterize the overlap under load before any timing-algorithm change or continuous AI scheduling. No timestamp error was suppressed or reclassified as healthy data.

## November 1: local microphone conversation implemented
- User-scoped target completed for an initial working voice path: Jetson USB microphone -> local speech transcription -> user-editable transcript -> local MedGemma conversation -> text reply in the laptop dashboard. Record/Stop/Send/New conversation controls are deployed; sensor review remains a separate path.
- Built official whisper.cpp inside tools/whisper.cpp, with no system package/driver changes. Source commit is in evidence/whisper_source_commit.txt. Installed ggml-tiny.en.bin (about 75 MiB) under models; SHA256 921e4cf8686fdd993dcd081a5da5b6c365bfde1162e72b08d75ac75289920b1f verified against the upstream Hugging Face LFS metadata. Evidence: voice_setup.log, whisper_model_metadata.json, whisper_sample.log/txt.
- Recognition is currently English. Existing .venv Python uses scipy polyphase resampling to 16 kHz mono with per-utterance DC/gain processing; raw acquisition samples are not changed. The native recognizer is CPU-only with two threads; MedGemma stays on isolated localhost:11435. No cloud speech API is used during conversation.
- Voice uses the existing callback, avoiding a second microphone reader. Capture starts only on Record, auto-stops at 15 seconds, and retains at most four history messages. Text input is capped at 2000 characters; model output is bounded to 256 tokens. One active turn and the shared model lock prevent overlapping model work. A simultaneous supplied-file synthetic model smoke call was correctly rejected as busy during the user test; no second model result was invented.
- Temporary utterance WAV/transcript files are created in private runtime/voice temporary directories and removed on success/failure. This feature does not persist user questions/replies to session files. The transcript can be corrected before Send. New conversation clears the in-memory history. Chat does not automatically receive sensor windows.
- Software: all 51 checks passed on the Jetson ARM .venv (39 existing integration/runner checks plus 12 voice/controller/HTTP checks). Covered idle no-recording, silence, input/duration limits, stale and rate-changed audio, cleanup, error handling, busy state, and cross-origin/JSON controls. Local JavaScript syntax check passed; no automated browser visual QA was performed.
- Recognizer smoke test on whisper.cpp supplied JFK sample returned the expected country/ask-not transcript. This is distinct from the microphone hardware test.
- Actual user-triggered dashboard hardware test confirmed by user and backend: 2.52 seconds of microphone audio, state replied, transcript 6 characters, reply 35 characters, model-stage elapsed 8.015 seconds, microphone_fresh true, no voice errors, no receiver errors. The question/reply contents were not printed or saved to this report. runtime/voice was empty after processing. This demonstrates one short live voice turn, not measured transcription accuracy or clinical validation.
- Laptop SSH tunnel was reopened and verified; voice panel is at http://localhost:8000. Updated source and usage are documented in VOICE_CHAT_RUNBOOK.md. Rollback: rollback/voice_20261101T034154. Dashboard remains running from .venv; existing Tailscale owner/configuration was not changed.
- Scope stop: voice-to-text-to-MedGemma with text replies is implemented as requested. Spoken reply synthesis, additional languages, sensor-grounded conversation, continuous wake-word listening and clinical validation are not implemented. The previously observed long-run microphone timestamp overlap remains a separate sustained-reliability issue; it was not suppressed by the voice feature.

## November 1: attach fresh sensor values to voice/text conversation
- Fixed the deliberate earlier separation between general chat and sensor review: each Send now calls LiveState.chat_context and attaches the latest valid device-reported Control D pulse/SpO2, source, reading identity, timestamp and age to that exact question. No raw audio is sent to MedGemma; speech is transcribed locally as before.
- Context is captured under the acquisition lock before the voice lock, avoiding lock inversion. Status/connection, finite engineering ranges, future time, age under three seconds and receiver health are checked. Stale/disconnected/invalid/faulted values are null; previous dialogue numbers cannot substitute for a missing current reading. The model is instructed to treat old chat readings as historical.
- Chat snapshot is visible beneath the reply as Attached at send, with values, timestamp and age at send. It is not silently refreshed during generation. The prompt distinguishes device-reported observations from clinical interpretation and requests age/activity/symptom context before a normality judgement.
- Added narrow response checks for preservation of requested measurement values and rejection of unsupported current-reading claims. At most one correction attempt is allowed; persistent failure is visible. This is not a general semantic or clinical validator.
- Software: all 57 checks passed on the Jetson .venv, including six sensor-context tests for fresh/stale/faulted observations, new snapshot each turn, request inclusion and numeric grounding. Local JavaScript syntax passed. HTML/UI text and fields were confirmed through the laptop tunnel; no browser visual automation was performed.
- Live replay of the user's screenshot question succeeded: attached pulse 62 bpm and SpO2 99%, sensor age at Send 0.249 s; model preserved 62 bpm and qualified interpretation with age/activity/symptoms. Model stage 8.429 s. Evidence: evidence/sensor_chat_live_test.json and .log. These are individual device readings, not calibration or clinical accuracy results.
- Source rollback: rollback/sensor_chat_20261101T034955. Existing .venv, local model service, speech transcription controls and bounded history remain in use. Normal conversation stays in process memory; only explicit development test artifacts above were saved.

### Sensor-aware chat final verification
- All 58 checks now pass on the Jetson, including a numeric-format regression check accepting equivalent observations such as 67 and 67.0. An initial two-metric test was rejected by the grounding guard; that failed state remains preserved in evidence/sensor_chat_both_test.json/.log. The raw rejected prose was not retained by normal chat, so its exact cause cannot be asserted retrospectively.
- Final actual two-metric chat test: source pulse 70 bpm, SpO2 98%, age at Send 0.096 s. MedGemma replied exactly with pulse 70 bpm and SpO2 98%, in 8.473 s, with no chat error. Evidence: evidence/sensor_chat_both_verified.json/.log. This proves fresh sensor values reach the conversational model; it is not physiological accuracy/clinical-normality validation.
- Additional rollback snapshot: rollback/sensor_chat_numeric_format. UI page must be refreshed to load the Attached at send display. Regular user chat remains memory-only; the saved examples above are explicit development tests.

## November 1: reject internal-JSON echo and truncated conversation replies
- User screenshot showed internal sensor JSON repeated as the conversational answer until the token limit. Sensor values were reaching the model, but the old acceptance check could pass an echo because it contained the right numbers. Saved the reported bad reply locally at evidence/chat_json_echo_failure.json before restart.
- Changed model input rendering from raw metadata JSON to concise device facts. The full timing/source snapshot remains application-owned and visible separately; it is not copied into the user-facing answer.
- Added a one-answer-field response schema, strict parsing with duplicate-field rejection, prose extraction, code/metadata-echo detection, repeated-sentence detection, and rejection of token-truncated responses. At most one correction attempt is allowed; a persistent failure becomes a visible error instead of displayed internal JSON. Model repetition penalty is 1.15. A normality question must include a qualified explanation rather than only the number.
- All 66 relevant tests passed on Jetson .venv. Added regression cases for response extraction, duplicate/concatenated JSON, the observed code-fenced metadata echo, repetition, truncation, correction and interpretation coverage. Evidence: evidence/chat_reply_format_checks.log.
- Live replay with the screenshot's misrecognized greeting succeeded: attached pulse 73 bpm, SpO2 99%, age at Send 0.163 s. Answer reported 73 bpm and requested age/activity/symptom information for interpretation, with no raw JSON or truncation. Model stage including any bounded correction was 15.122 s. Evidence: evidence/chat_prose_final.json/.log. Earlier prose-only intermediate test is preserved under evidence/chat_prose_regression.json/.log.
- The greeting transcription included Emma; this is a speech-recognition error in the supplied transcript, not a confirmed user identity. The editable transcript should be checked before Send. No speech-recognition accuracy or clinical-normality claim follows from this formatting fix.
- Rollback: rollback/reply_format_20261101T040226 and rollback/reply_coverage. Backend restarted to clear the malformed reply/history. Refresh the dashboard to load the current UI text. Conversation still uses local speech/model services and the project virtualenv.

## November 1: direct Jetson dashboard access without a laptop tunnel
- User requested access from other devices on the same network while running the app solely on the Jetson. The previous receiver listened only on 127.0.0.1:8000. Verified physical Wi-Fi interface wlP1p1s0, LAN address 10.132.21.206/24 and default gateway 10.132.21.119.
- Added executable run_dashboard_lan.sh. It activates the project .venv, detects the physical default-LAN IPv4 address, avoids Tailscale/virtual interfaces, checks port ownership and launches the existing receiver with the USB mic by name and /dev/rfcomm0. It supports foreground or --background mode; PID/host/log remain inside VitalMind. Repeated launch reports the existing receiver instead of creating another serial/audio reader.
- Migrated the verified existing receiver to bind 10.132.21.206:8000 specifically. This intentionally makes the existing prototype dashboard reachable on that trusted LAN. No firewall, firmware, Tailscale account, public forwarding or boot service changes were made. The laptop's prior loopback SSH forwarding is unnecessary for the direct URL.
- Verified direct HTTP/API access from the laptop to http://10.132.21.206:8000 without proxy/tunnel use, with microphone frames arriving and no receiver errors. User separately confirmed the URL loads on another device on the same Wi-Fi/hotspot.
- Verified ss shows the physical LAN listener, and a duplicate launcher call retained the same PID. stdin is /dev/null and SIGHUP is ignored, so background mode continues independently of the starting terminal. Evidence: evidence/direct_lan_launch_check.json. The Jetson and viewing devices still need a reachable common LAN; disconnecting a laptop that itself supplies the hotspot would remove that network.
- Updated review_live_window.py endpoint discovery to follow runtime/dashboard_host.txt with loopback fallback, preserving the internal producer-to-model bridge after changing the bind address. Three endpoint-selection tests passed on Jetson; a direct read through the bridge helper succeeded with no receiver errors. No model inference was needed for this networking check.
- User command on the Jetson: cd /mnt/ssd/vitalmind then ./run_dashboard_lan.sh --background. Current browser URL on Jetson/phone/laptop: http://10.132.21.206:8000. If DHCP changes the address, the launcher prints the new URL. Existing Bluetooth binding/access and working microphone are prerequisites; boot initialization is not automated by this change.
- Documentation: DIRECT_DASHBOARD_ACCESS.md. Previous launch state: rollback/lan_access_20261101T041428/previous_launch.json. Previous bridge source: rollback/lan_endpoint/review_live_window.py. All project changes stay under /mnt/ssd/vitalmind.

## User-requested shutdown
- Stopped the project dashboard/receiver, isolated VitalMind Ollama service and their descendants. Project process termination verified; prior-team services and owner Tailscale were left running. Evidence: evidence/shutdown_check.json. Exiting the shared SSH shell next.

## November 12: resume for dashboard and voice testing
- Resumed /mnt/ssd/vitalmind with its .venv. Preserved the prior dashboard log; application source unchanged and no files deleted.
- Restored the existing ESP32 RFCOMM binding/device access with user-entered sudo authentication. Started the existing project Ollama at 127.0.0.1:11435; run_review.py --check passed without inference.
- Started the existing LAN dashboard at http://10.149.124.206:8000 and opened it on the laptop. Direct laptop HTTP / and /api/live returned 200; USB PnP capture is at 44100 Hz, with voice available and fresh microphone data.
- Receiver errors at checkpoint: []. Control D status: disconnected. ESP32 status packets received; fresh pulse/SpO2 and a new voice/model reply have not been verified this session.
- Evidence: evidence/resume_check_20261112T100427016007Z.json. Next: power the oximeter with finger contact; use Record, Stop & transcribe, then Send. Prior long-run timestamp-overlap fault remains unresolved. No sustained or clinical validation claimed.
- Follow-up user-triggered dashboard test: local voice/model turn reached replied with no voice or receiver error; observed model-stage time 21.096 s, 5 transcript characters and 156 reply characters. Control D subsequently reported valid. This is one short hardware/integration check, with no answer-quality or clinical validation. Question/reply content was not copied to the report. Follow-up metadata: evidence/resume_user_test_20261112T100520317446Z.json.

## 2026-11-20 00:55 IST · Dashboard refresh

- Fetched GitHub main at 154bafb. Merged the upstream TMP117 receiver support and the laptop dashboard layout, camera detector and ESP32 preview retry into the existing SSD voice and review backend.
- Staged files and verified SHA256 checks. Previous deployed files are in rollback/dashboard-refresh.JWZ8vj.
- Dashboard is running at http://10.115.58.206:8000. Live check recorded 15213 microphone packets and 428 camera frames. ESP32 serial input enabled: False.
- 17 focused Jetson regression tests passed. Chrome displayed live camera detector output and voice controls. Isolated MedGemma on port 11435 replied to the synthetic prompt in 15.2 seconds.
- Next hardware check: restore the correct ESP32 serial binding and verify fresh Control D and TMP117 values.

### USB timestamp recovery and ESP32 check

The USB microphone preview stopped after PortAudio reported overlapping timestamps.
Preview now logs the overlap and reopens the microphone. An interrupted voice clip
is discarded. Recording still stops on the fault. The prior files are in
rollback/audio-recovery.wvemsvww. A simulated overlap/reconnect check and 25 USB
audio and voice tests passed. Live counters advanced for both the microphone and
Brio camera after restarting. Two ESP32s named VitalMind-Vitals were paired, but
neither answered the Bluetooth serial probe. No RFCOMM binding was created.

### ESP32 Classic Bluetooth diagnosis

Bound the documented, paired ESP32 7C:9E:BD:F9:97:3A on RFCOMM channel 1.
The dashboard retries the connection, with zero accepted ESP32 packets.
A local HCI trace reported Page Timeout on that address before the application
handshake, and the alternate saved pairing did not advertise a serial service
during the probe. USB is power only for the intended deployment. USB microphone
and Brio video stayed live during this check.

### Cable session and firmware 58cafa5

Built GitHub 58cafa5 on the laptop. Flashed and verified the ESP32 through the
Jetson with a one-time Python flasher staged in /tmp and no package installation.
Previous flash saved in rollback/esp32-before-58cafa5.BUXZry/flash.bin.
Applied the matching TMP117 parser fix while retaining USB microphone, camera,
voice chat and sensor review. The cable dashboard is at http://192.168.55.1:8000.
Classic Bluetooth RFCOMM connected to CC:50:E3:BE:D0:0A on channel 1 and clock
sync completed. Live check received 110 vitals packets and 1200 ECG trace points
with lead-off status 3. TMP117 reported no valid value. Control D was off.
USB microphone and Brio video streamed. Local MedGemma generated a test reply.

## Latest checkpoint — recovered after power cycle (20 November 2026)

This supersedes the earlier USB-disconnected checkpoint. Reconnected by verified
R7 SSH at sarcs@10.75.35.206. USB hub/devices and Bluetooth returned after power
cycle. Started project Ollama on loopback11435 and dashboard on
http://10.75.35.206:8000. Restored paired ESP32 RFCOMM binding/temporary user ACLs
with user-entered sudo; installed nothing. Owner Ollama11434 unchanged.

Actual hardware evidence: fresh TMP11725.953–26.008C, raw counts3322–3323 seen
in USB debug; microphone USB PnP mono44100Hz, latest ~44081 samples/s; camera
640x480 ~5FPS, zero read failures in final snapshot. A timestamp-overlap fault
recovered once; sustained fault-free acquisition is NOT established. ECG excluded
from deliberate tests. Control D initially supplied fresh77bpm/99%, and the
reviewed historical window contained80bpm/98%; it was disconnected again at the
final check. Keep stale/disconnected values null rather than reusing that history.

Second spoken test returned: "Microphone test 1 2 3 4 5 6 7 8 9 10" in~2.34s
transcription time, demonstrating a real spoken transcript after recovery. This
is not a WER score: human reference has not been confirmed. Saved six bounded
5s audio previews and six camera frames with retrieval timestamps/header metadata
under the private laptop package reboot_capture/. These preview clips were
retrieved after the spoken transcript completed; do not assume they contain the
whole spoken utterance. Adjacent5s previews sampled~3s apart overlap; never split
these across training/test or treat them as independent synchronized clinical
examples. No adequate labelled clinical training dataset exists. No training done.

Implemented/deployed continuous_review.py and review_scheduler.py as opt-in
modules without replacing receiver/dashboard code. One active job, one replaceable
pending window, evidence-age admission, no duplicate consecutive window jobs,
bounded dashboard payload, fault/demo holds, bounded subprocess and process-group
shutdown, atomic status counters. Default adapter-only; inference explicit.
Acquisition-only8s run adapted2 actual finalized windows, no failures. Exactly
one --infer --max-jobs1 live review completed and passed targeted checks:
"Pulse rate is80bpm and SpO2 is98%. Skin temperature is missing."
Model inference59.156s; total callback~60.28s. This is historical evidence, not a
current reading. Ollama API reported size3336600287 bytes and size_vram1107726171
bytes at inspection; these backend-reported numbers are not whole-device peak
RAM/energy profiling. Five research pilots remain unrun.

TMP117 reaches the dashboard but existing medical adapter intentionally leaves
skin_temperature null until placement/site semantics are verified; do not silently
rename ambient/contact electronics temperature as body/skin temperature.
New bridge was stopped after its bounded checks; dashboard/model remain running.
47 recovered application tests passed on Jetson; local receiver/bridge suite55
passed. No clinical validation, sustained reliability or accuracy gain claimed.

Next: confirm temperature placement, add correct temperature-window semantics,
validate missing/stale/reconnect behavior, collect human-labelled session-separated
speech/video, measure ASR WER/task accuracy, then decide if fine-tuning is needed
and feasible. Do not fine-tune from synthetic fixtures or this tiny smoke sample.

## YAMNet transfer-learning experiment — 20 November 2026

Archived superseded health_sound_model.pkl under Jetson
rollback/retired_health_classifier_20261120 with original SHA256. MedGemma,
Whisper tiny.en/small.en and official YAMNet preserved. No package installed.
Added Code/audio_training/train_yamnet_head.py. Uses the pre-existing isolated
LiteRT runtime and real ROAR manifest/cached NPZ crops; verifies source hashes
and fixed YAMNet artifact hash. Frozen 1024D reduce_mean features, averaged over
complete blocks, feed a balanced L2 logistic head. Base network weights unchanged.
Train5 subjects/120 clips; compare10 separate subjects/238 clips. Mean/std fit on
training only. Fixed L2=1 and threshold0.5; no test-driven search. Protocol written
before extraction. These comparison participants were already evaluated in prior
work: not a new untouched acceptance set. No actual-mic or clinical guarantee.

Initial run failed on float64 input; preserved failed log, explicitly cast float32,
and reran to a new unique directory. Completed in13.25s. Candidate TP51 FN8 FP25
TN154, precision0.6711, recall0.8644, F1=0.7556. Original YAMNet max-score0.05:
TP49 FN10 FP26 TN153, precision0.6533, recall0.8305, F1=0.7313. Candidate still
flags16/60 throat-clearing controls and9/59 laughter controls. Training fit100%
indicates overfitting risk; no statistical significance established. Candidate
artifact yamnet_cough_head.npz and metrics/protocol/predictions/features saved in
Jetson training_runs; not enabled in live dashboard. No GitHub push.

Next: recover microphone overflow acquisition and do independently labelled,
session-separated actual-mic cough/throat-clearing/speech/noise acceptance before
promotion. Do not repeatedly tune against the exposed comparison set.

## Offline video/fall research and training — 20 November 2026

User removed sensors and requested model-only work. Stopped project dashboard
and continuous-review workers; confirmed R7 port8000 closed. No sensor capture
started. Existing owner services unchanged.

GitHub handoff contains camera preview/person baseline, no trained fall model.
Researched official MoveNet docs/model card, Ultralytics pose docs, URFD academic
source and UP-Fall paper. Practical first baseline: frozen MoveNet17-keypoint pose
plus a small temporal-summary classifier; alternative YOLO pose requires new
runtime/export acceptance, Thunder should be compared for accuracy. No universal
best model is established. Full video transformer training not selected as first
baseline on this8GB shared Jetson.

Old Google download endpoints403/404; original NXP-published MoveNet Lightning
int8 artifact downloaded from
https://huggingface.co/nxp/movenet-imx/resolve/main/original_model/movenet_quant.tflite
Jetson models/video/movenet_lightning_int8.tflite, SHA256
cd7cc22fa946e5d146a7b98d496853e1923e22828d3972d579973f27f91bb105.
Existing isolated LiteRT runtime loads/executes it with input1x192x192x3 uint8 and
output1x1x17x3. Actual URFD RGB smoke on first/middle/last frames succeeded; final
floor posture had low torso confidence(~0.20–0.25), not validated detection.
No package installed on Jetson.

Implemented/deployed Code/video_training/train_urfd.py. Bounded two-worker download
of70 original camera0 RGB sequences (30 falls/40ADL),300MiB per archive cap,
20GiB free-space floor, archive hashes, no depth/IMU used. Dataset academic
CC-BY-NC-SA4.0: https://fenix.ur.edu.pl/~mkepski/ds/uf.html
Fit target is an OFFLINE whole-sequence fall-containing-video classification
baseline. Uniform32-frame sampling uses the whole sequence and is not a causal
live fall alarm or localized fall-onset detector. Train/validation/test separate
entire recordings by sequence id; subject identity separation UNVERIFIED, so no
unseen-person generalization claim. No frame-level split leakage. Low pose
confidence causes exclusion/abstention, with rejected positive test sequences
counted as missed in an explicit metric. Training-only normalization, fixedL2
logistic model, validation-only threshold choice. Fit uses temporal pose summaries,
not fine-tuning MoveNet weights. Pose-feature shape/missingness/metric synthetic
software checks passed; not accuracy evidence.

Background job launched, path stored in runtime/video_training_output.txt, PID
runtime/video_training.pid, log runtime/video_training.log. At this checkpoint,
data download/preparation remains IN PROGRESS; no trained fall classifier or
accuracy result claimed. Model weights and source are on Jetson. No live deployment,
GitHub push, reflash or owner service changes performed.

Next: inspect download/training failures and results/coverage on all test clips;
compare a posture-rule baseline, Thunder and temporal head; add causal sliding
windows plus event annotations and tracking/quality abstention before calling it
fall detection. Evaluate independently on another licensed dataset (UP-Fall RGB
subset with subject IDs or Le2i terms/access), not entire UP-Fall812GB download.
Measure missed falls, false alerts/hour, detection delay, lying/sitting/bending
confounders, CPU/RAM and sustained latency. Do not ask users to perform falls.
Eventually fuse event timestamps/quality with actual same-session sensors and feed
structured evidence to MedGemma. Do not fabricate synchronization by pairing URFD
video and ROAR audio from unrelated people. Five brief pilots remain separate.

## Narrowed model-only scope — 20 November 2026

User requested only video-model download and audio training. Stopped video
training/download PID54101 with SIGTERM after verifying its exact script argv;
retained downloaded data and models/video/movenet_lightning_int8.tflite. No further
video training performed. No dashboard/sensor restart, package install or GitHub
push. Added tune_yamnet_head.py and ran six regularization choices with five-fold
leave-one-participant-out on only the five original ROAR tuning participants;
fold-specific normalization and validation-only threshold selection. Cached frozen
YAMNet features reused; base network not fine-tuned. Synthetic numerical checks
passed. Optimization took0.42s, excluding staging and prior feature extraction.

CV selected L2=.1,threshold=.3. On the previously exposed238 comparison clips,
TP54 FN5 FP40 TN139: precision57.45%,recall91.53%,F1=.7059. This is WORSE balanced
performance than earlier head (TP51 FN8 FP25 TN154, precision67.11%,recall86.44%,
F1=.7556). Kept earlier head as preferred offline candidate, not live deployment.
Saved it and frozen base under Jetson models/audio/ with checksums and metadata;
preserved tuning results separately. No claim of universal best accuracy or new
independent acceptance. Actual-microphone labelled acceptance and more diverse
negative recordings are needed before further improvement claims.
