# VitalMind Jetson implementation status

**Handoff updated:** 12 November 2026. **Latest actual hardware session:** 12 November 2026. Earlier detailed results below remain historical unless explicitly refreshed here.

This repository report combines the original 8 November offline handoff with the verified 12 November session. It is **not** the complete Jetson append-only report. Four actual source files were recovered; the complete deployed application and private evidence still require export.

## Latest continuation checkpoint — 12 November

- Pulled upstream `f2ec5ce2552f06b2df922049e84f5e2a24992d25` (`change ds18b20 temperature sensor to tmp117`) before this update. The incoming ZIP was byte-identical to the local untracked ZIP; preserved it before fast-forwarding. Existing upstream files/history are retained.
- **Two source versions need reconciliation:** root `Code/` is the latest upstream ESP32/TMP117 acquisition code; the SSD deployment contains the newer voice/chat/review work with its earlier temperature handling. Four byte-exact deployed files are preserved separately in [the partial recovery](Resources/jetson_handoff/recovered_source_20261112/README.md), with hashes. Do not overlay the incomplete snapshot onto the upstream code or deploy an older receiver over the complete SSD project.
- Reconnected to verified Jetson `sarcs.local` at `10.149.124.206`; SSH host key matched the previously used board. Project `/mnt/ssd/vitalmind`, ARM `.venv`, SSD mount and files were inspected. Root had about 1.5 GiB free; SSD about 190 GiB. These are session observations, not current capacity guarantees.
- Preserved the previous dashboard log, restored the existing ESP32 RFCOMM binding/device ACL after user-entered sudo authentication, and restarted the existing dashboard and isolated Ollama on port 11435. Model availability check passed without inference; Ollama reported 0.30.6 and the recorded model digest matched. The owner's port-11434 service and Tailscale were left intact.
- Direct laptop HTTP `/` and `/api/live` returned 200 at `http://10.149.124.206:8000`. USB PnP microphone captured **one channel at 44,100 Hz**. ESP32/Control D later reported connected, valid readings with age 0.385 seconds at a checkpoint.
- One user-triggered voice turn reached `replied`: model stage 21.096 seconds, no voice/receiver error at that checkpoint. Only text lengths were recorded (5 transcript characters, 156 reply characters); no conversation content is included here. This demonstrates one short integration turn, not answer quality, speech accuracy or clinical validation. The 66-check suite was **not rerun** on 12 November.
- **Subsequent fault:** the ESP32 serial stream disconnected (`device reports readiness to read but returned no data`), and the existing receiver stopped acquisition, including audio. No fix was applied. This is additional evidence that sustained reliability/reconnection remains unfinished.
- User described **one TMP117 attached directly to Jetson**. Identification-register probes at addresses 0x48–0x4B on header buses 7 and 1 received no device response. No working direct-Jetson temperature acquisition was established. The later upstream commit instead documents TMP117 on **ESP32 GPIO21/22, 3V3/GND**, address 0x48. Confirm actual wiring and installed firmware before choosing either path; do not silently assume they match.
- The user stopped dashboard/receiver edits before any were applied. The single-microphone/single-temperature UI refinement and direct-Jetson TMP117 driver remain pending. Camera preview support remains existing functionality; camera image inference and clinical audio analysis were not implemented. Camera-enabled multimodality was discussed only, with camera optional/disabled until a defined task and evaluation exist.
- On-board restart metadata/report entries were saved during the hardware session (`evidence/resume_check_*`, `evidence/resume_user_test_*`, `JETSON_IMPLEMENTATION_STATUS.md`). These complete files have not been retrieved here. Later handoff preparation found the shared SSH session closed, the laptop on a different network and `sarcs.local` unresolved. **Current process/hardware state is unknown**; this does not establish that the board was shut down.

**Next action:** reconnect the board and finish the read-only source/config/test/report export described in the runbook. Reconcile the upstream TMP117 change with the deployed voice/review source, confirm wiring, then reproduce software checks and hardware acceptance. Preserve rollback paths. No flashing, cleanup or additional implementation is authorized by this handoff-only update.

## Historical implementation detail

The following deployment table and milestone details describe the 31 October–1 November baseline. The checkpoint above supersedes their older network, shutdown and source-recovery statements.

## Start here

- [Continuation guide](Resources/jetson_handoff/README.md)
- [Restart and recovery](Resources/jetson_handoff/RUN_AND_RECOVER.md)
- [Recorded test evidence](Resources/jetson_handoff/TEST_EVIDENCE.md)
- [Jetson source/evidence inventory](Resources/jetson_handoff/JETSON_FILES.md)
- [Original implementation brief](VitalMind_Codex_Implementation_Brief.md), a historical requirements document whose older paths/status must not override this report or live inspection.

## What was demonstrated

Two paths were implemented and exercised on the Jetson:

1. **Sensor review:** USB microphone + ESP32/Control D acquisition → timestamped five-second summary → independent adapter and inclusion/exclusion audit → validated AI-v1 input → isolated local MedGemma → checked saved note → dashboard display.
2. **Conversation:** Jetson USB microphone → local English speech transcription → editable transcript → local MedGemma chat with a fresh pulse/SpO₂ snapshot → plain-text reply in the dashboard.

These are working demonstrations of the basic paths. Continuous fault-free acquisition, clinical validity and the complete research plan were not established.

## Deployment and ownership

| Item | Last recorded configuration; verify before use |
| --- | --- |
| Active project | `/mnt/ssd/vitalmind` on the Jetson SSD |
| Board | Jetson **Orin Nano** 8 GB/Super development kit, aarch64; not the original Jetson Nano |
| OS/runtime | Ubuntu 22.04.5; Python 3.10.12; L4T R36.4.7 recorded during setup |
| Python environment | Project `.venv`; created on ARM with system site packages, not copied from the laptop |
| Hardware path | Control D oximeter → BLE → original ESP32 → Classic SPP `/dev/rfcomm0` → Jetson |
| Audio | `USB PnP Sound Device`; actual native 44,100 Hz mono; PortAudio index was 24 in the final session |
| Dashboard | Physical LAN interface, port 8000; last URL `http://10.132.21.206:8000` |
| Model | `vitalmind-medgemma:latest`, MedGemma 1.5 4B IT Q4_K_M community GGUF conversion |
| Isolated Ollama | `127.0.0.1:11435`, project store `models/ollama`; separate from the pre-existing service on 11434 |
| Model request settings | Eight GPU layers in application requests after automatic offload failed with CUDA OOM; context 4096 |
| Speech recognition | Local CPU whisper.cpp, English `ggml-tiny.en.bin`, two threads; source/weights inside the project |

Previous-team projects and the owner's existing Tailscale setup were outside this implementation. The owner declined a tailnet/account change, so it must remain untouched. No fine-tuning, firmware flashing, reflash or new clinical model training was performed in these sessions. A verified pendrive backup/full-device restore was not established; project rollback copies are not a substitute.

## Position against the original implementation plan

The numbered rows below follow section 6 of the original brief, rather than counting the shorter five-box demonstration as the entire project.

| Original milestone | Status at last session | Evidence or remaining work |
| --- | --- | --- |
| 1. Inspect hosts, source, board, hardware/storage/runtime | Substantial inspection completed; refresh required | Board/SSD/runtime/hardware and source baselines inspected. Current state unavailable on 8 November. |
| 2. Verify backup and restore before cleanup | **Not complete** | No verified pendrive backup or restore test. Do not infer that removed/unique old data was preserved. |
| 3. Establish canonical source and reproducible ARM environment | Partial | Fresh SSD project and ARM `.venv` worked. GitHub still lacks the deployed changes; recovery and versioned import remain necessary. |
| 4. Reliable combined acquisition and real recording/reload | Short hardware demonstrations passed; sustained acceptance pending | Audio, actual Control D readings and dashboard worked. A later microphone timestamp overlap stopped acquisition. Full disconnect/reconnect and recording/reload acceptance remains pending. |
| 5. Recover AI adapter and reproduce local model/checks | Independent replacement and limited evaluations completed | Recovered baseline runner/tests were used. Historical `buffer_to_schema.py` was unavailable; a new adapter was explicitly implemented. Historical 95-test claims were not reproduced. |
| 6. Trace a real window through adapter, audit and checked review | **One real interval demonstrated** | Saved 97% SpO₂ / 65 bpm readings were cross-checked through producer → audit → input → local model → dashboard. No implemented medical audio processor. |
| 7. Bounded live AI scheduling and resource profiling | Partial building blocks only | One-window worker/lock, bounded buffers and conversational jobs exist. No continuous sensor-review scheduler or sustained energy/thermal/RAM benchmark. |
| 8. Sustained fault/overload/shutdown acceptance | Pending beyond individual checks | Missingness, stale/invalid handling, shutdown and software fault cases checked. Clock drift/jumps, extended capture reliability and overload need dedicated acceptance work. |

All five research directions remain proposed, with no completed pilot/baseline comparison: event-triggered cascade; SecondLook; incremental inference/evidence expiry; observability-aware fault diagnosis; event-preserving overload handling.

## Implemented behavior

### Acquisition and summaries

- The receiver performs the ESP32 PING/PONG/OFFSET handshake. A plain serial `cat` does not initialize this firmware. Use one reader on the RFCOMM link.
- Actual Control D pulse/SpO₂ readings have distinct identity, source, timestamp, validity and expiry. Heartbeat/temperature/status packets do not create fresh oximeter readings. Missing confidence remains null.
- Summaries use consecutive epoch-aligned five-second intervals and a three-second arrival grace. The final implementation retained at most 12 intervals (about 60 seconds), not the historical 20-second note's assumed overlap. Vital lists are bounded to 256 records per window and deduplicated; late arrivals are counted/dropped.
- Summary fields include window/session identity, Unix-microsecond bounds, completion, basic audio count/rate/RMS/peak/clipping diagnostics, vital readings and quality flags. Raw audio is not duplicated into the model summary. Cross-stream precision is explicitly unvalidated; BLE receipt time is not verified optical acquisition time.
- In preview mode, acquisition is in memory. `--record` explicitly enables persisted captures. Record mode was updated to retain the summary API alongside the original recorder. A complete real raw recording/reload acceptance test was not established.

### Adapter and local review

- `window_adapter.py` is an independent adapter, not recovered historical code. It validates the interval, time/source semantics, reading identity, finite engineering ranges and configured freshness (default three seconds, not a clinically validated threshold).
- It selects the latest eligible reading before the window end, preserving actual age and auditing exclusions. Stale/invalid/missing values stay null. There are no fabricated temperature values or history trends.
- Audio availability/metadata can reach the AI contract. Cough, ECG and other unsupported interpretation features stay null/`not_run`. RMS/peak diagnostics are not clinical findings; sample counts alone do not prove interval coverage.
- `review_live_window.py` captures/adapts one finalized window and optionally invokes one local model attempt. Input, audit, output, timing and provenance are saved. No unbounded FIFO or continuous per-window inference was introduced.
- The strict runner and additional grounding guard reject selected unsupported claims. A fabricated-symptom failure was preserved and used as a regression case. These checks do not establish general semantic or clinical correctness.
- The dashboard displays accepted historical notes with their observation interval/time. A previous note must not become a current measurement.

### Microphone conversation

- Push-to-talk uses the already-running Jetson microphone stream, with Record → Stop/transcribe → editable text → Send. It does not open a competing microphone reader.
- Local whisper.cpp converts speech to text. A temporary mono 16 kHz ASR clip is resampled from the real device rate and gain/DC processed for recognition only; original acquisition samples are unchanged. Temporary files are removed after processing. English was implemented; speech accuracy across accents/languages was not benchmarked.
- Conversation is bounded to 15 seconds of audio, 2,000 input characters, four retained history messages, 256 generated tokens and one active turn. Normal chat remains in memory; explicit development tests were saved separately.
- Every Send attaches the latest connected, valid, finite Control D pulse/SpO₂ snapshot younger than three seconds, with source/time/age. Faulted/stale/unavailable values are removed; old dialogue values are historical. The UI identifies the snapshot attached **at Send**, not a continuously refreshed measurement during model generation.
- Model replies are parsed from a one-answer-field contract and displayed as prose. Internal-JSON echoes, duplicate/repeated output, selected unsupported numeric claims and truncation are rejected. At most one correction attempt is allowed. Failed replies remain errors rather than displayed raw metadata.
- A question asking whether a reading is normal must receive a qualified explanation requiring context. This is not a validated normality/triage classifier. An ASR error that turned a greeting into “Emma” was a transcription mistake, not confirmed user identity.
- Replies are text. Spoken reply synthesis, wake-word listening and additional languages were not implemented.

### Direct network access and shutdown

`run_dashboard_lan.sh --background` detects the physical LAN address, activates `.venv`, launches one managed receiver and prints the URL. It excludes virtual/Tailscale interfaces, prevents duplicate launches, and uses project logs/PID files. Direct access was verified from the laptop without an SSH tunnel and confirmed by the user on a second device. This is trusted-LAN HTTP access, not public internet hosting or an authenticated production service. Boot startup was not automated.

The producer-to-review bridge was updated to discover the active LAN bind address with loopback fallback. Model inference remains on Jetson loopback 11435.

**Last recorded action:** at the user's request, the project dashboard/receiver and isolated Ollama processes were stopped. Their ports were confirmed closed. `exit` ended the shared SSH session, and the leftover laptop tunnel was closed. The Jetson was left powered on; unrelated services remained running. Do not assume those services have stayed stopped since then.

## Immediate continuation priorities

1. Retrieve and compare the final SSD source and local report before editing; GitHub's current `Code/` is an earlier baseline.
2. Inventory current services/hardware/storage and verify a backup/restore path. Preserve existing work and owner services.
3. Reproduce the documented software checks on the recovered bytes and trace one new actual reading. Recover exact environment/model/whisper source manifests.
4. Investigate the observed PortAudio timestamp overlap under load. Preserve raw timing/error telemetry; do not silently clamp timestamps or hide acquisition failures.
5. Complete raw recording/reload, finger-removal, reconnect and sustained acceptance.
6. If continuing beyond the user's demonstrated voice scope, implement and measure bounded sensor-review scheduling. A roughly 30–37 second review cannot be queued for every five-second window without an explicit overload policy.
7. Run the research studies separately with their required baselines and measurements. No clinical validation or guarantees should be inferred from the engineering demonstrations.

## Documentation provenance and AI assistance

The user asked to implement VitalMind step by step inside the SSD `vitalmind` folder, keep a viva/problem log, enable local voice conversation, attach current sensor values and allow direct Jetson dashboard access. Codex assisted with code, deployment and checks in those terminal sessions. This offline handoff was also prepared with Codex from the recorded work and repository inspection. No public chat link is available. Full private conversation logs, passwords, recordings, model weights and unrelated owner information are not included.
