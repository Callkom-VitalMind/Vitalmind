> **Current startup — 1 December 2026.** Use [START_CURRENT_SETUP.md](START_CURRENT_SETUP.md) for the integrated dashboard, camera observer, Whisper Small, models, and VPN access. This older runbook remains as the baseline recovery record.

# Recover, verify and restart the Jetson project

These instructions describe the recorded deployment. Startup/device binding and a user-triggered voice turn were exercised again on 12 November; complete source recovery and the full software suite were not. Four deployed files are available in [a partial snapshot](recovered_source_20261112/README.md), which cannot run independently. Root `Code/` now has the upstream ESP32 TMP117 change; reconcile it with the SSD voice/review source and actual wiring before deployment. First verify paths, current hardware and ownership.

## 1. Reconnect without sharing a password

Find the Jetson's current IP from its own terminal/router or resolve `sarcs.local`. The last verified address was `10.149.124.206` on 12 November; the laptop subsequently changed networks and name resolution failed. Replace the quoted placeholder before running:

```sh
JETSON_HOST='sarcs@REPLACE_WITH_CURRENT_IP'
ssh -F /dev/null "$JETSON_HOST"
```

Enter the password at SSH's terminal prompt, never in a chat, script, argument, environment variable or commit. `-F /dev/null` was used because the laptop's default SSH configuration had caused a permissions error. Do not install a new key or change the owner's existing Tailscale account just to resume this workflow.

On the board, inspect before starting processes:

```sh
hostname
uname -m
findmnt /mnt/ssd
df -h / /mnt/ssd
ls -la /mnt/ssd/vitalmind
cd /mnt/ssd/vitalmind
cat JETSON_IMPLEMENTATION_STATUS.md
```

Inspect repository instructions if present and compare this local report with the offline handoff. Check running receiver/model processes and their actual command lines before opening hardware or starting duplicate services. Earlier `/home/sarcs/callkom/...` and previous-team SSD projects are not the canonical deployment.

## 2. Recover source before editing

From the laptop, retrieve to a **new staging directory**, not over the existing checkout. This dry run avoids large/runtime/user-data directories and keeps the small model setup scripts and Modelfile eligible for review:

```sh
JETSON_HOST='sarcs@REPLACE_WITH_CURRENT_IP'
RECOVERY_DIR="$(mktemp -d /tmp/vitalmind-source.XXXXXX)"
rsync -a --dry-run \
  --exclude='.git/' --exclude='.venv/' --exclude='__pycache__/' \
  --exclude='*.pyc' --exclude='runtime/' --exclude='evidence/' \
  --exclude='results/' --exclude='captures/' --exclude='speech_sessions/' \
  --exclude='rollback/' --exclude='tools/whisper.cpp/' \
  --exclude='models/ollama/' --exclude='*.gguf' --exclude='*.bin' \
  --exclude='*.partial' --exclude='*.zip' --exclude='*.wav' \
  --exclude='*.mp4' --exclude='*.npz' --exclude='.env*' \
  -e 'ssh -F /dev/null' \
  "$JETSON_HOST:/mnt/ssd/vitalmind/" "$RECOVERY_DIR/"
```

Review the dry-run list, then repeat the same command without `--dry-run` to copy. Do not add `--delete`. The board source should not change. Preserve the staging directory and record hashes before merging anything into Git.

Use [the inventory](JETSON_FILES.md) to check completeness. Compare recovered source against both this repository's baseline and the board's rollback copies. Inspect for secrets/user data even in source directories. Export selected evidence separately for local verification/redaction; do not bulk-publish the evidence tree. Back up unique board data and verify restore before any cleanup.

This handoff intentionally does not regenerate deployed files from prose. If a named file is missing, report the gap and recover it from an actual rollback/export rather than claiming an equivalent reconstruction is the original.

## 3. Use the ARM project environment

On Jetson:

```sh
cd /mnt/ssd/vitalmind
source .venv/bin/activate
python -c 'import sys; print(sys.executable); print(sys.version)'
```

The executable should be inside this project. The prior environment used Python 3.10 with system site packages and project-installed dependencies. Verify actual versions of NumPy, SciPy, sounddevice, pyserial, OpenCV and jsonschema; only jsonschema 4.25.1 was explicitly pinned in the recovered handoff. Do not copy an x86 laptop environment onto ARM or claim a new environment is reproduced without checks.

## 4. Check the ESP32 and microphone

Control D must be powered, have stable finger contact, and be near the ESP32; close a competing phone BLE app. Jetson communicates with the ESP32 over SPP, rather than opening a competing oximeter BLE reader.

The recorded ESP32 identity was `VitalMind-Vitals`, address `CC:50:E3:BE:D0:0A`, SPP channel 1. Verify the actual paired identity first. If `/dev/rfcomm0` is missing, create its binding in the Jetson terminal:

```sh
sudo rfcomm bind 0 CC:50:E3:BE:D0:0A 1
sudo setfacl -m "u:$(id -un):rw" /dev/rfcomm0
ls -l /dev/rfcomm0
```

Use an already-correct binding rather than recreating/removing it. The ACL is per device node and can disappear after reboot/rebinding. Do not run `rfcomm release`, `cat`, a standalone receiver and the dashboard concurrently on the same connection. The Python receiver's clock handshake is required before this firmware streams.

Enumerate the mic from the project environment:

```sh
python -B Code/vitalmind_pc_receiver/dashboard_server.py --list-audio-devices
```

The last working selector was the unique name `USB PnP Sound Device`; its native rate was 44.1 kHz mono. Index 24/card 2 was observed, but indexes are not permanent. Do not force 16 kHz capture on a device that rejects it. The voice recognizer performs a separately documented resample.

## 5. Start the project model and dashboard

Both project processes were stopped at the end of the last session. The LAN dashboard launcher alone does not start Ollama.

Inspect the recovered model scripts/configuration, then use the project startup path:

```sh
cd /mnt/ssd/vitalmind
source .venv/bin/activate
bash tools/start_model.sh
python -B run_review.py --check
./run_dashboard_lan.sh --background
```

`tools/start_model.sh` was recorded as using project model/cache paths, `OLLAMA_HOST=127.0.0.1:11435`, `OLLAMA_MODELS=<project>/models/ollama`, one parallel model operation and cloud disabled. Its final bytes must be inspected before execution. It also checked the existing Ollama identity; private keys/authentication state must not be copied into Git. Do not replace it by starting the owner's/global server on port 11434 or blindly reimport/re-download weights.

Check the model tag/digest against [the artifact inventory](JETSON_FILES.md). `run_review.py --check` is an availability check, not inference or accuracy validation. Eight GPU layers were used in application requests after automatic offload exhausted memory; do not assume full GPU offload is stable.

The LAN launcher prints `http://JETSON_LAN_IP:8000`. Open that same URL on the Jetson or another device on the same accessible Wi-Fi/hotspot. A laptop tunnel is unnecessary. `localhost` on a phone/laptop refers to that device; IP changes require using the new printed address. This prototype LAN server has no production authentication; keep it on a trusted network. The existing Tailscale ownership/configuration must remain unchanged. Internet-wide/public access was not configured.

The background receiver has a PID in `runtime/dashboard_live.pid` and log `evidence/dashboard_live.log`. A duplicate launcher should report the existing receiver rather than opening hardware again. Existing serial permissions/hardware are prerequisites. Boot initialization and automatic launch after power-on were not implemented.

## 6. Reproduce checks and one review

Only after recovering the actual test files, the last full suite was run with:

```sh
PYTHONPATH="$PWD/ai_v1" python -B -m unittest \
  test_chat_reply_format test_chat_sensor_context \
  test_voice_chat test_voice_http \
  test_window_adapter test_review_collector test_review_guard \
  ai_v1.test_review_window
python -B -m unittest test_dashboard_endpoint
```

The first command recorded 66 passing checks; the second recorded three separately. A current rerun can legitimately differ if source/environment changed. These tests are not available in the older GitHub baseline alone. Save the new source hashes, environment and output. See [the evidence guide](TEST_EVIDENCE.md) for earlier suites and actual-model results.

With acquisition healthy, use the independent adapter/bridge:

```sh
python -B review_live_window.py
python -B review_live_window.py --infer
```

Run these as distinct experiments if both are needed: the first only exports/validates; the second captures its own window and requests inference. Default review is held if no fresh scalar is selected. `--infer --allow-incomplete` was used explicitly for missing-evidence research checks, not to invent a reading. The bridge follows the launcher's active bind address, keeps one model operation at a time and saves a unique input/audit/provenance/result directory. Inspect source for exact current flags and timeout behavior.

The dashboard's accepted note is historical; inspect its observation time and age. Do not overwrite or reinterpret failed outputs as successful. A valid JSON pointer is not proof that a statement is supported.

## 7. Verify voice conversation

In **Talk to MedGemma**, Record → speak English into the Jetson USB mic → Stop/transcribe → check/edit the text → Send. Record automatically ends at 15 seconds. Responses are text; spoken reply synthesis is not present. No cloud speech service is required during use.

Each Send should show an attached valid pulse/SpO₂ snapshot or explicit unavailable status. Check source/time/age and compare the answer to that exact snapshot. Old chat readings must not become current after disconnection. The final app parses a one-answer-field response and shows prose only; raw sensor JSON or a token-truncated answer is a regression.

Recognition errors such as the greeting misheard as “Emma” need correction in the editable transcript. Do not assume an ASR name/number is the user's identity/measurement. A short passing turn does not establish general speech accuracy or clinical suitability.

## 8. Shutdown and next work

Inspect project PID files, actual process command lines and working directories before stopping anything. Stop only this project's receiver/children and isolated model server, verify ports 8000/11435 close, then type `exit` in the SSH terminal. Do not kill all system processes, change the owner's network services or power off the board unless separately requested.

Before adding a continuous five-second AI trigger, fix/characterize the observed microphone timestamp-overlap failure and complete sustained acceptance. A roughly 30–37 second review needs a bounded scheduling/overload policy; the demonstration intentionally did not create an unbounded inference queue.
