> **Latest authoritative handoff:** [20 November checkpoint](Resources/VITALMIND_CURRENT_HANDOFF.md). Earlier entries below are historical and superseded where noted.

# VitalMind Jetson implementation status

**Handoff updated:** 12 November 2026. **Latest actual hardware session:** 12 November 2026. Earlier detailed results below remain historical unless explicitly refreshed here.

This repository report combines the original 8 November offline handoff with the verified 12 November session. It is **not** the complete Jetson append-only report. Four actual source files were recovered; the complete deployed application and private evidence still require export.

## Laptop development — 18 November 2026

Local change to the root acquisition dashboard. In preview mode a serial disconnect or clock-sync failure invalidates ESP32 readings immediately. The same worker retries the port and repeats its normal clock handshake after a three-second wait. Audio and camera keep their independent workers. Recording retains its existing stop-on-error behavior. The captured SSD source is a separate version and still needs reconciliation before deployment.

45 receiver software tests passed on the laptop, including simulated disconnect/recovery, microphone frame ingestion during the outage, recording stop behavior and a loopback HTTP check. Physical radio reconnection, camera continuity and Jetson runtime are pending. Next board test: disconnect the ESP32 during combined preview, confirm live audio and advancing camera frames throughout, then restore power and check for fresh readings after clock sync.

### Camera model baseline (workspace only)

Added optional OpenCV 4 HOG/SVM people detection to camera preview and an offline video replay CLI. The model processes sampled frames; the current AI-v1 camera field remains capture-only. The dashboard serves counts and source timestamps under camera.analysis. Replay on a three-second constructed clip (black, OpenCV basketball sample, black) returned 0, 1, 0 detections at seconds 0, 1, 2 with OpenCV 4.14.0 on the laptop. All 47 receiver tests passed. Jetson performance, actual USB video and detection accuracy for seated or occluded subjects remain unmeasured. Next: evaluate representative labelled clips and align the accepted observation stream with five-second audio and sensor windows. See [camera usage](Code/vitalmind_pc_receiver/DASHBOARD.md).

## Historical continuation checkpoint — 12 November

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

## 20 November 2026 — local next-milestone checkpoint

See Resources/NEXT_IMPLEMENTATION_PLAN.md for changes, blockers and next actions.
Added bounded latest-only review worker, offline ASR WER evaluator and model
capability probe. Restored USB microphone support removed upstream, preserving
TMP117 firmware. Four new software checks passed. Live SSH capability probe
confirmed running MedGemma has no advertised image support. No model training,
remote deployment, installation or GitHub push performed. Hardware acceptance
and clinical validation of these changes remain pending.

Validation: all 51 receiver software tests passed in the laptop test environment,
including the loopback HTTP test. This does not establish Jetson hardware or
clinical performance.

## 20 November — sensor acceptance and laptop-only recovery

Read Resources/LAPTOP_OFFLINE_HANDOFF.md and its private local package README.
Recovered 72 actual deployed files, test evidence/results, Whisper source, both
model weights (matching SHA256), laptop CPU Whisper build, persistent local venv.
47 exported application tests pass on Jetson and laptop. CPU model-load/synthetic
silence smoke passes; not speech accuracy. No training performed.

Receiver rebound R7 10.75.35.206 and resynchronized Bluetooth: prior ~570s ESP32
age became subsecond. TMP117 invalid even with packets; user confirms ESP32
GPIO21/22 wiring; debug-port read denied without sudo. No physical root cause
confirmed. Audio initially mono44100 and camera ~5FPS; 15s speech attempt returned
[MUSIC PLAYING], not the requested sentence. USB mic/camera then stopped and all
external USB devices/hub disappeared from lsusb. No usable test WAV recovered.
ECG not deliberately tested. Pending hub reconnection, debug inspection and real
speech/video/temperature retest. No sufficient labelled training corpus exists.
Project model server left unchanged, dashboard running with visible faults.
Private weights/evidence/env/build are Git-ignored; nothing pushed.

## Confirmed USB controller failure (20 November, later check)
Kernel journal reports at 02:59:29: `xHCI host controller not responding,
assume dead` and `HC died; cleaning up`. USB peripherals and internal Bluetooth
were disconnected together. This explains why moving microphone/camera directly
to Jetson ports did not restore detection. The trigger (power, driver, device or
other fault) is not established. Earlier hub-only suspicion is superseded by this
controller-level evidence. Recovery/reboot has not been performed. Preserve work
and coordinate reboot; re-enumerate sensors and resync Bluetooth afterward.
TMP117's earlier invalid readings remain a separate unresolved issue.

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

## Final bounded audio search and publication checkpoint

Added participant-grouped RBF head experiment: precision54.55%,recall91.53%,F1=.6835 on previously exposed comparison clips. Worse than preferred linear head; not promoted. Preferred remains precision67.11%,recall86.44%,F1=.7556,offline only. Video job stopped, MoveNet downloaded only. Public aggregate table and exact deployed source exported for teammate continuation; no private model/data assets included.


## 1 December 2026 — consolidated presentation and startup handoff

Published documentation of the work through the latest user-reported successful
combined check. The detailed record covers the architecture, source profiles,
model and dataset decisions, measured audio/video comparisons, local LoRA
pilot, public numeric-readback evaluation, live sensor/model checks, and known
limitations. The current runbook identifies the separate SSD app/model/video
paths, Python runtime, RFCOMM setup, model and detector launch commands, laptop
tunnel, authorized VPN proxy, readiness checks, shutdown and rollback paths.

Read Resources/FINAL_IMPLEMENTATION_AND_RESEARCH.md and
Resources/jetson_handoff/START_CURRENT_SETUP.md before starting the board.
The latest teammate firmware inspected was GitHub 3b58a2f. The deployed app was
/mnt/ssd/vitalmind-staging/findings-integration.q8fK8i and the camera observer
/mnt/ssd/vitalmind-staging/video-prototype-v0.1.2. Video source and frozen results
are on handoff/video-v0.1.2 at 81ee1d9. Whisper Small replaced Tiny as preferred
live ASR after a poor Tiny transcript and a successful repeated phrase. YAMNet
flagged a live cough. MedGemma's live answer matched both attached oximeter
readings in 26.3 seconds. TMP117 sent three valid 28.11–28.18 °C readings over
RFCOMM and later showed 27.04 °C in the dashboard. ECG samples arrived, with
waveform-quality validation still pending. USB-controller failures required
reboot, and the original trigger remains unresolved.

The laptop completed a 16-step text-only QLoRA pilot with 1,114,112 trainable
parameters using MIMIC-IV-derived value summaries. Its adapter remains an
offline candidate. The live Ollama alias uses the original MedGemma. A public
100-record paired readback comparison preserved numeric fields in 100/100
cases for both base and adapter. Exact-format pass counts were 44/100 and
50/100, explained by trailing SpO2-unit whitespace; unit-whitespace
normalization yielded 100/100 for both. All 100 masked cases failed the null
missing-field check. Clearer instructions fixed two full-note examples for
the adapter; this has not been established on the expanded set. Aggregate
evidence is in Resources/verification/MEDGEMMA_PILOT_20261130.json.

Later recorder, scheduler, freshness and oximeter-ordering fixes passed isolated
Jetson software tests. Their deployment into the active folder needs checking.
Live voice and fall-score presentation updates were applied. The detailed guide
preserves these distinctions and the original five research pilots as pending
controlled studies. The video immediate-advisory development replay found 8/9
falls with one false event and median 0.84-second delay.

The Jetson was unreachable during preparation of this documentation update.
Current startup state could not be rechecked. Existing saved evidence and
source were audited; this update launches no new services or training.
