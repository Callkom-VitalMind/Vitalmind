# Offline handoff — 20 November 2026

The verified local package is [laptop_handoff_20261120/README.md](laptop_handoff_20261120/README.md).
It is intentionally Git-ignored: includes model weights, private historical evidence,
a local virtual environment and build artifacts. Do not push this package.

Recovered actual deployed source (72 files), historical evidence, model weights
with matching SHA-256 and Whisper source. Laptop CPU Whisper build/silence smoke
passed; persistent local venv prepared. 47 application software tests passed on
both machines. No training or demonstrated accuracy gain.

Hardware: ESP32 timestamps were ~570s stale; receiver restart/resync made them
fresh. TMP117 remained invalid (ESP32 GPIO21/22 confirmed, address0x48 expected).
Exact physical cause needs USB diagnostics/wiring inspection. Mic and camera
initially acquired data, then failed together; external USB hub/devices disappeared
from lsusb. Spoken test returned [MUSIC PLAYING], not the requested sentence; no
usable audio clip was saved. ECG excluded from deliberate tests. Hardware retest
and labelled data collection remain blocked on hub reconnection.

Next: reconcile actual deployed sources, integrate bounded scheduling, obtain
labelled session-separated recordings, evaluate Whisper/camera baseline, then
consider training. No sufficient labelled training dataset was recovered.
See [next implementation plan](NEXT_IMPLEMENTATION_PLAN.md).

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
