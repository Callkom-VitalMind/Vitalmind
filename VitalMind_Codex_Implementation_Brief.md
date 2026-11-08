# VitalMind: Codex implementation brief for Jetson

Prepared 31 October 2026 from the supplied AI handoff, current source ZIP, and the user's terminal results. This file is a continuation brief, not a claim that deployment or research validation is complete. Verify live state before changing it.

## 1. Assignment and working boundaries

Help Team CallKom implement VitalMind on its Jetson: reliable local acquisition, an evidence-grounded AI review note, a responsive dashboard, reproducible recordings, and measured research pilots. Work directly through SSH from Codex on the laptop. Keep the working system recoverable while progressing through the milestones below.

First read this file, the repository's existing AGENTS.md instructions, AI_HANDOFF_CONTEXT.md, and the extracted VitalMind_AI_Handoff documentation. Inspect the actual source before choosing commands. The schema files and current code establish interfaces; report conflicts between older notes, newer code and live hardware. Do not assume this brief contains every source file.

Continue routine inspection, reversible implementation, tests and deployment to the project working directory without repeatedly asking for confirmation. Ask for missing credentials or physical actions through the user's own terminal workflow. Do not request passwords in chat or put them into code, command arguments or logs. Stop before formatting drives, reflashing the Jetson, deleting unique data, replacing unrelated projects, or other destructive actions. Do not push to GitHub without explicit authorization.

## 2. Known paths and access

| Item | Last known value; verify before use |
|---|---|
| Laptop project | `/home/Rangraj7/callkom/esw-m26-40_callkom/` |
| Jetson login | `sarcs` |
| Jetson hotspot IP | `10.132.21.206`; DHCP can change it |
| Updated Jetson acquisition folder | `/home/sarcs/callkom/vitalmind_usb/` |
| Older Jetson acquisition folder | `/home/sarcs/callkom/vitalmind_dashboard/`; preserve it |
| Original AI project to locate | `~/vitalmind-ai` on the original development machine; locate rather than assume which host |
| ESP32 SPP address | `CC:50:E3:BE:D0:0A`, name `VitalMind-Vitals`, RFCOMM channel 1 |
| Jetson serial device | `/dev/rfcomm0`, created by binding the ESP32 |
| Dashboard | Jetson loopback `http://127.0.0.1:8000/` |

The laptop repository contains `Code/vitalmind_pc_receiver/` and `Code/vitalmind_esp32/`. The updated receiver directory was transferred separately to `vitalmind_usb` on Jetson. Inspect both copies and establish a canonical source; avoid silently editing an obsolete copy. Preserve uncommitted changes and record source versions/hashes before synchronizing. Never copy an x86 laptop virtual environment onto ARM Jetson.

### Password-based SSH without a new key

The user prefers password authentication. If the shared connection below does not exist, have the user run the following in the laptop's ordinary terminal, using the current IP:

```bash
mkdir -p ~/.ssh/vitalmind-control
chmod 700 ~/.ssh/vitalmind-control
ssh -M -S ~/.ssh/vitalmind-control/jetson.sock -o ControlPersist=1h -o ServerAliveInterval=30 -o PubkeyAuthentication=no -fN sarcs@10.132.21.206
```

The user enters the password directly at SSH's prompt. The socket is a reusable authenticated connection, not a password file. It expires after one hour without active client sessions, or if connectivity fails. Codex and the connection must run as the same local user and have permission to access the socket.

Check and use it from the laptop:

```bash
ssh -S ~/.ssh/vitalmind-control/jetson.sock -O check sarcs@10.132.21.206
ssh -S ~/.ssh/vitalmind-control/jetson.sock -o BatchMode=yes sarcs@10.132.21.206 'hostname'
```

Run Jetson commands remotely through this connection. A laptop shell or a laptop `127.0.0.1` endpoint is not the Jetson. SSH access does not automatically grant passwordless sudo. If local sandbox permissions block access, use the normal approval mechanism for the specific SSH operation; do not disable protections globally.

## 3. Established state versus pending work

- Earlier identification is Jetson Orin Nano 8 GB, Ubuntu 22.04. Verify `/proc/device-tree/model`, architecture, RAM, L4T/JetPack, storage, cooling and runtime versions. Original Nano and Orin Nano are different machines.
- ESP32 paired/trusted successfully; `sdptool` established Classic SPP channel 1. The user reported the vitals receiver working after its clock handshake was used.
- USB audio is detected as `USB PnP Sound Device: Audio (hw:0,0)`. The updated Python list showed PortAudio input index 0, one input channel. An ALSA capture showed a changing level meter. The dashboard selected 44,100 Hz mono in one run. These facts do not establish long-term audio reliability.
- The old `vitalmind_dashboard` receiver rejected `--list-audio-devices`. The updated `vitalmind_usb` receiver accepted it. This was a source-version/path mismatch.
- Combined dashboard acceptance is still pending. A recent failure was a missing `/dev/rfcomm0`; the user recreated it and then accidentally removed it with `rfcomm release 0`. Rebinding and restarting were instructed, but final success was not reported.
- A verified pendrive backup has not been established in this conversation. Inventory and verification must precede cleanup.
- The AI handoff recovers a review runner, schema, examples and 22 fixture/mocked-response tests. It does not establish model accuracy or a clinically validated system.

## 4. Acquisition interfaces to preserve

### Oximeter and ESP32

Path: Control D oximeter -> BLE -> original ESP32 -> Bluetooth Classic SPP -> Jetson. Pair Jetson with the ESP32, not directly with the oximeter for this implementation. Close the oximeter's phone app during testing and verify the actual selected oximeter identity.

Firmware: `Code/vitalmind_esp32/VitalMind_Biosignal_Node/VitalMind_Biosignal_Node.ino`, with `ControlDBci.h` and `ControlDConfig.h`. A Git pull does not flash a board. Verify the installed firmware before concluding that source changes are active.

The inspected firmware refuses to send vitals until both `SerialBT.hasClient()` and `clockSynced` are true. `receive_vitalmind.py` performs `PING,<token>`, receives `PONG,<token>,<esp_us>`, and sends `OFFSET,<offset_us>`. A plain `cat` test does not initialize this protocol. Disconnecting clears the synchronization state.

With other readers stopped, recreate a missing binding on Jetson:

```bash
sudo rfcomm bind 0 CC:50:E3:BE:D0:0A 1
sudo setfacl -m "u:$(id -un):rw" /dev/rfcomm0
ls -l /dev/rfcomm0
```

Use the existing binding if it is already correct. `release 0` removes it; do not release a successful binding before starting the receiver. Use a single serial reader. Do not run `cat`, `rfcomm connect`, a standalone receiver and the dashboard against the same link simultaneously. Opening the bound device in Python initiates the connection.

Schema-v2 packets include `vitals_source=control_d`, `heart_rate_bpm`, `spo2_percent`, `oximeter_status`, `oximeter_connected`, a reading ID, and `vitals_measurement_timestamp_us`. Those values are device-reported; Jetson does not recompute them from raw PPG. This version removes the old raw PPG arrays. Confidence is unavailable and null, not an invented percentage.

Heartbeat/temperature packets can have null HR and SpO2; they must not refresh a previous oximeter observation. Check validity and reading identity as well as packet arrival. The timestamp marks ESP32 BLE receipt, not a verified optical acquisition time; internal oximeter averaging latency is unknown.

The inspected acquisition ZIP still implements two DS18B20 channels and has `AD8232_PRESENT=false`. The AI handoff describes an intended TMP117 replacement for forearm skin temperature. Verify actual wiring and implementation; do not assume TMP117 or ECG processing is working. No GPIO/firmware changes without checking hardware requirements and preserving the working sketch.

### USB microphone and dashboard

USB microphone capture uses `usb_audio.py` / PortAudio through sounddevice. `--audio-device` selects it; `--audio-port` is for the legacy ESP32 audio node. ALSA card numbers and PortAudio indices are separate. Enumerate devices again after reconnects/reboots; use a unique name or validated configuration rather than assuming index 0 forever.

Known commands from the updated receiver directory, with its correct Jetson environment active:

```bash
python3 receive_vitalmind.py --list-audio-devices
python3 -u dashboard_server.py --audio-device 0 --debug
python3 -u receive_vitalmind.py --vitals-only --vitals-port /dev/rfcomm0 --debug
python3 -u dashboard_server.py --audio-device 0 --vitals-port /dev/rfcomm0 --debug
```

Run those acquisition commands individually, stopping competing readers first. Start with native/default sample rate and mono. Explicit 16 kHz requires actual device support or a deliberately evaluated resampler; do not silently mislabel 44.1/48 kHz samples as 16 kHz. Preview gain must not change stored PCM without an explicit processing record.

For laptop playback, keep a laptop SSH tunnel open:

```bash
ssh -N -L 8000:127.0.0.1:8000 sarcs@10.132.21.206
```

The browser then opens laptop `http://127.0.0.1:8000/`. Speak, load the latest clip and press Play. This is clip playback, not guaranteed continuous live audio. Default dashboard preview is in memory; `--record` enables persisted captures including `audio_continuous.wav`, metadata/index files and numeric windows. An optional camera is preview-only in the inspected source; do not claim video recording unless implemented and tested.

Keep acquisition, HTTP service and AI inference independent. Preserve bounded buffering, overflow/error reporting and clean shutdown. A sensor or inference error must remain visible rather than becoming synthetic healthy data.

## 5. AI implementation requirements

Read `AI_HANDOFF_CONTEXT.md` and `VitalMind_AI_Handoff/docs/JETSON_RUNBOOK.md` for exact runner commands. Preserve the recovered baseline before improving it.

- Task: an evidence-grounded structured review note, not an unvalidated diagnosis. Required output sections are schema version, assessment state, summary, key findings, limitations and follow-up questions. Assessment state describes review sufficiency, not clinical severity.
- Current model: MedGemma 1.5 4B IT; historical Ollama tag `hf.co/mradermacher/medgemma-1.5-4b-it-GGUF:Q4_K_M`. Preserve/check model digest, Modelfile, template and runtime version. Historical laptop success does not establish Jetson performance or GPU offload.
- Run inference through local Ollama loopback as implemented. No vendor-cloud sensor processing or cloud clinical inference. Coding-agent context can leave the machine; use synthetic/de-identified development fixtures within the authorized scope and keep identifiable patient records outside it.
- The recovered runner uses structured text derived from JSON. Raw ECG and microphone PCM are not supported native input pathways in this implementation. Supply validated features only after actual processors exist; otherwise preserve `not_run` / unavailable states.
- Recover the original `ai_v1/buffer_to_schema.py`, configuration, tests, `BUFFER_ADAPTER.md`, original prompt/checker experiments and producer export. The handoff does not contain all of these. Search the actual original project. If unavailable, document the gap and implement independently testable work; do not fabricate the old interface or claim its historical 95 tests passed here.
- Build the real path: producer export -> adapter -> validated v1 input JSON plus audit -> local review runner -> checked output -> saved provenance and dashboard display.
- The schema-v2 ESP32 packet and the AI v1 input contract are different interfaces. Convert explicitly with timestamps, units, device/site/source semantics, validity and quality. Do not pass a raw packet or arbitrary old NPZ file directly to the model runner.
- Never invent normal values for missing measurements. Distinguish missing, stale, invalid, poor quality, unassessed quality and physiological abnormality. Forearm skin temperature is not core temperature. An empty signal is not a flatline; `not_run` is not a negative clinical finding.
- Trends require distinct real acquisition times and consistent session/device/site semantics. Copies of the same reading are not independent points. A SpO2 change is in percentage points. Preserve actual trend duration, timestamps and last-minus-first arithmetic; never use future data or carry a reading forward with a fresh timestamp.
- Evidence references must resolve AND support their claims. JSON grammar/pointer checks alone do not establish factuality. Explicitly test all-missing fabricated-normal failures, missing SpO2, stale observations and unprocessed ECG/audio. Preserve failing outputs and both attempts when a bounded retry is used.
- Review the actual buffering implementation. Older notes describe 20-second retention, five-second windows and a one-second grace, while the migration documentation mentions a three-second reorder allowance. Resolve the deployed configuration from code. Do not infer 80% overlap or a one-second stride from retention length.
- Record observation interval, evidence age, source/processor/model versions, timing basis, per-attempt latency and failures. The earlier <50 ms target was for small optimized inference; do not promise that latency for a 4B review model.

## 6. Implementation order and evidence of completion

1. Inventory both hosts, source copies, environments, board identity, storage, mounts, model/runtime and current processes. Record the actual working paths and data flow. Check any repository instructions and preserve unrelated changes.
2. Back up unique code, uncommitted work, recordings, AI source/configuration, model artifacts/configuration and relevant service/environment state to the identified pendrive. Check capacity, preserve Linux metadata, verify content and test restore. A file backup is not a bootable whole-device image. No backup has yet been verified here.
3. Establish a versioned canonical checkout and a reproducible ARM environment. Synchronize code deliberately while excluding recordings, secrets and virtual environments. Retain the old working acquisition folder for rollback.
4. Validate USB microphone, Control D and combined acquisition on hardware. Include finger removal, oximeter disconnect/reconnect, missing temperature/ECG, stale readings and serial ownership. Confirm laptop playback. Persist and reload one real recording; retain raw acquisition where appropriate and distinguish invalid values from zeros.
5. Recover the AI adapter and reproduce schema/runner software checks, then actual local model behaviour. Run single-attempt fictional examples first, including all-missing. Distinguish fixture/mocked tests from model evaluations and clinical assessment.
6. Trace one actual saved window end-to-end through the adapter audit and review note. Cross-check every value and time reference against acquisition. Implement missing processors only for explicitly defined, testable tasks.
7. Integrate AI as a separate bounded worker. Measure service time, cold/warm runs, context/output length, RAM/swap, actual GPU offload, energy and thermal behaviour. Prevent unbounded FIFO growth when review time exceeds window arrival time. Display historical evidence and current evidence distinctly.
8. Run sustained missingness, disconnect, restart, clock, partial-window, overload and shutdown checks. Keep errors and unsupported outputs visible. Report what actually passed and what still needs physical testing.

Record progress in `JETSON_IMPLEMENTATION_STATUS.md` with completed commands/checks, exact versions, blockers and next action. Create meaningful checkpoints and keep rollback instructions. Do not stop at a plan when an authorized next implementation step is available.

## 7. Five research directions to retain

These are candidate studies, not implemented guarantees. Build a reproducible baseline before combining them; isolate improvements with ablations.

| Idea | Target contribution to investigate | Necessary comparisons / metrics |
|---|---|---|
| 1. Event-triggered LLM cascade | Trigger a review using a small detector under defined episode-level miss and delay objectives | Fixed interval, simple threshold and proposed trigger; episode recall, false alerts/hour, delay, calls, whole-system energy including idle/keep-alive |
| 2. SecondLook | Choose useful additional evidence for a specific unsupported or conflicting claim, within a bounded retry budget | Single pass, existing validation-feedback retry, blind re-ask and targeted evidence; accepted errors, claim resolution, unnecessary remeasurement, delay and energy |
| 3. Streaming incremental inference with evidence expiry | Reuse valid stable context while expiring changed/old evidence | Full recomputation, supported prefix caching and proposed expiry; latency, memory, energy, expired citations, factual errors and unsupported conclusion changes |
| 4. Observability-aware fault diagnosis | Use acquisition, transport and buffer telemetry to identify faults or explicitly retain unresolved causes | Sensor-only rules, telemetry rules and proposed method; localization macro-F1, unknown-cause abstention, diagnosis time and false dismissal of real physiological changes |
| 5. Event-preserving overload handling | Preserve brief labelled events and fresh observations under bounded memory/compute | FIFO, latest-only and simple extrema/event policies; event retention, delay, deadline misses, evidence age, queue size, energy and stale statements |

Suggested engineering sequence: baseline acquisition/review -> fault telemetry (4) -> triggering and bounded overload policy (1 and 5, measured separately) -> targeted verification (2) -> cache feasibility/pilot (3) after confirming backend support.

Do not equate Ollama model keep-alive with manual KV reuse. Overlapping input content is not automatically an unchanged causal prefix. Correct conclusion changes can follow new evidence, so raw flip rate alone is insufficient.

Do not call a statistical risk target guaranteed without a precise loss, calibration unit and applicable assumptions/proof. Chronological testing alone does not restore exchangeability. Engineering fault injections can validate pipeline behaviour; clinical-event performance needs suitable labelled physiological data and patient/session-separated evaluation. Do not create apparently synchronized clinical multimodal examples by joining unrelated subjects/datasets.

Hospital fine-tuning, LoRA/QLoRA and calibration require an agreed task, authorized data and reviewed labels. Preserve a baseline and separate training/validation/calibration/test data before training. Do not initiate hospital training from fictional fixtures or assume a quantized Ollama inference artifact is a training checkpoint. Do not use blanket escalation to a more severe clinical class as a substitute for an evaluated review policy.

## 8. First requested action for the receiving Codex session

Read the supplied context and source, test the authenticated SSH connection and perform a read-only inventory. Establish whether a verified backup exists, which source/environment is active on Jetson, and whether combined microphone/vitals acquisition actually works. Report the findings concisely, then proceed with the first authorized milestone that is ready. Ask only for genuinely missing credentials, physical actions or destructive decisions. Keep the user informed of actual progress and material blockers.
