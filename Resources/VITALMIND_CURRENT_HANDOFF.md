> **Updated handoff index — 1 December 2026.** The [implementation and research record](FINAL_IMPLEMENTATION_AND_RESEARCH.md) and [startup runbook](jetson_handoff/START_CURRENT_SETUP.md) describe the later integrated dashboard, Whisper Small selection, YOLO video observer, LoRA pilot, measured results and source differences. The dated content below is retained as the November 20 checkpoint.

> **Model results superseded:** read [today’s audio/video update](MODEL_TRAINING_UPDATE_20261120.md) for the newer precision profile and completed offline video experiments. Sensor integration details below remain historical.

# Start here: VitalMind handoff — 20 November 2026

This is the current engineering checkpoint. Older status tables and the November19
teammate branch remain historical evidence, not proof of current deployment.

## Which source to use

- **Deployment/jetson/** is the complete source exported from the actual
  `/mnt/ssd/vitalmind` deployment, including voice, adapter, AI-v1, strict review,
  dashboard, receiver, firmware reference, model-only scripts and tests. Read its
  EXPORTED_SOURCE_MANIFEST.json for provenance. Imported sources are not a claim
  that all included experimental scripts are safe/accepted production paths.
- Root **Code/** contains the repository acquisition baseline plus USB/camera,
  bounded-review and reproducible training changes. Its dashboard is a different
  source profile and does not replace the exported full voice/review dashboard.
- The existing **handoff/vitalmind-ai-2026-11-19** branch adds an offline audio
  replay/recording implementation and earlier YAMNet reports. It was inspected,
  not merged or silently deployed here. Compare it deliberately before migration.

Do not copy root Code/ over the Jetson deployment or combine source profiles
piecemeal. Start tests in an isolated checkout, preserve the live folder first.

## What was implemented and actually demonstrated

| Component | Evidence | Remaining limitation |
|---|---|---|
| ESP32 → Jetson | Paired VitalMind-Vitals CC:50:E3:BE:D0:0A, Bluetooth Classic SPP/rfcomm0; PING/PONG/OFFSET handshake | Reconnect/clock stability unfinished; ESP32-to-Jetson is not BLE |
| Control D → ESP32 | BLE pulse/SpO2, fresh values demonstrated; stale/disconnected readings clear | Oximeter intermittently disconnected; no clinical validation |
| TMP117 → ESP32 | GPIO21 SDA, GPIO22 SCL,3.3V/GND; ~25.95–26.01C seen in debug and dashboard | Measurement site unverified; not automatically body/skin temperature |
| USB microphone → Jetson | Mono44100Hz and real spoken transcript demonstrated | Timestamp overlaps/input-overflow faults remain; no WER benchmark |
| USB camera → Jetson | Brio100640x480 ~5FPS; HOG person baseline | No validated fall detection or person-count accuracy |
| ECG | Firmware/acquisition exists | Excluded from requested deliberate hardware acceptance |
| MedGemma | Local1.5-4B Q4_K_M via Ollama11435; real80bpm/98% review passed targeted checks in59.156s | Historical review, no clinical correctness guarantee; installed deployment completion-only |
| Bounded review | One active callback + one replaceable pending window; age/demo/fault gates;2 adapter jobs and1 model job completed | Opt-in finite runs; global voice/review scheduling, retention and long-run profiling unfinished |

USB host failed with `xHCI host controller not responding, assume dead` and
`HC died; cleaning up`. Power cycle restored USB/Bluetooth. This is controller
failure evidence, not proof of its power/driver root cause. Symptoms must not be
hidden by timestamp clamping. Firmware flashed from exact main58cafa5 earlier;
4MB pre-flash backup remains private on Jetson rollback. Do not flash based only
on this source without checking the installed board and wiring.

## Current live state at handoff

User removed all sensors and requested model-only work. Dashboard/sensor/review
workers are STOPPED; port8000 was verified closed. Video training/download job
was also STOPPED at the user's later instruction. No boot autorun enabled.
Do not assume an old dashboard URL or historical reading is current. Last R7 SSH
address sarcs@10.75.35.206 is DHCP-dependent. Owner services/Tailscale unchanged.
User enters SSH/sudo passwords privately in terminals. No credentials committed.

## Audio models and final measured results

YAMNet base is official MediaPipe float32 TFLite, frozen. We trained small heads
on its1024D mean-pooled features. ROAR v1:120 clips/5 training participants;
238 comparison clips/10 separate participants. Later experiments select parameters
using leave-one-training-participant-out validation with fold-specific scaling.

| Candidate | Precision | Recall | F1 | TP / FN / FP / TN |
|---|---:|---:|---:|---|
| Original YAMNet threshold0.05 |65.33%|83.05%|0.7313|49 /10 /26 /153|
| **Preferred linear head L2=1, threshold0.5** |**67.11%**|**86.44%**|**0.7556**|51 /8 /25 /154|
| Group-CV linear head |57.45%|91.53%|0.7059|54 /5 /40 /139|
| Group-CV nonlinear RBF head |54.55%|91.53%|0.6835|54 /5 /45 /134|

More tuning did NOT improve balanced performance. Preferred head remains an
OFFLINE CANDIDATE, not live cough inference.16/60 throat-clearing controls and
9/59 laughter controls were falsely flagged. Training fit100% suggests overfit.
The comparison set was already exposed in earlier work: these are descriptive
comparisons, NOT new independent acceptance or statistically proven improvement.
Do not repeatedly chase this same set. Outputs are clip scores, not calibrated
probabilities, localized cough events, disease predictions or cough counts.

Reproduce from Code/audio_training/train_yamnet_head.py, tune_yamnet_head.py,
train_yamnet_rbf.py using their --help. Existing private cached-feature/ROAR paths
are required; scripts record protocol, split/hash, parameters, predictions and
results. Aggregate public metrics are in Resources/verification/AUDIO_TRAINING_20261120.json.

Jetson candidate files: models/audio/yamnet.tflite and yamnet_cough_head.npz;
metadata candidate_metadata.json points to exact experiment artifacts. Model
hashes are in the aggregate report. The weaker health_sound_model.pkl was
archived under rollback/retired_health_classifier_20261120. Its420-example
ESC50/synthetic-silence experiment had no wheeze data and flawed label/split
assumptions; its exported source is historical, not the recommended model.

Whisper tiny.en remains the deployed voice selection; small.en was downloaded,
not established as better on this microphone. MedGemma and Whisper were retained
because YAMNet cannot perform speech transcription or write medical reviews.

## Video model status

Downloaded **MoveNet Lightning int8**,2.8MiB, into
models/video/movenet_lightning_int8.tflite on Jetson. SHA256:
`cd7cc22fa946e5d146a7b98d496853e1923e22828d3972d579973f27f91bb105`.
Source: https://huggingface.co/nxp/movenet-imx/resolve/main/original_model/movenet_quant.tflite
Old Google links failed; vendor-published original artifact loaded successfully in
existing LiteRT runtime and ran on real URFD frames. Torso confidence dropped
on a floor posture. MoveNet is a pose model, NOT a trained fall detector.

Code/video_training/train_urfd.py was deployed and dataset download began, then
user explicitly stopped video work. **No trained fall classifier, video accuracy
or fall-alarm acceptance is claimed.** Whole-sequence classification in that script
is a preliminary offline baseline; uniform full-clip sampling uses future frames,
so it cannot be called a causal live alarm. Dataset split is recording-disjoint;
subject identities are unverified. URFD is academic CC-BY-NC-SA4.0. Downloaded
archives remain private, resumable on Jetson; no weights/data committed.

## Tests and reproducibility

Publication checks passed:55 root receiver/bridge tests,47 exported application
tests,22 exported AI-contract tests. These are separate suites, not a combined
accuracy score. Export manifest verified against all81 source files; snapshot
Git attributes preserve original bytes/line endings.


From repository root, in a compatible local virtual environment:
```
PYTHONPATH=Code/vitalmind_pc_receiver python -B -m unittest discover -s Code/vitalmind_pc_receiver/tests
cd Deployment/jetson
PYTHONPATH=.:Code/vitalmind_pc_receiver python -B -m unittest discover -s . -p 'test_*.py'
python -B -m unittest discover -s ai_v1
```
Use requirements appropriate to the selected source profile. Jetson uses its
existing Python3.10 venv with system OpenCV; laptop checks used Python3.14 with
existing NumPy/SciPy/jsonschema and copied pyserial/OpenCV. This is not a portable
pip-freeze lock. No new Jetson packages installed during this checkpoint.
Do not run setup/download scripts automatically. Model-only scripts use the
pre-existing isolated staging LiteRT environment, not the dashboard venv.
CPU Whisper was built and loaded on laptop; synthetic-silence smoke is not speech
accuracy. Test counts are software checks, not hardware/clinical scores.

On actual board, only after physical sensor checks and rollback:
```
cd /mnt/ssd/vitalmind
. .venv/bin/activate
bash tools/start_model.sh
bash run_dashboard_lan.sh --background
```
Enumerate microphone again; card/index numbers changed on reboot. Restore paired
RFCOMM port and temporary permissions through sudo if missing; do not start a
second reader or change the required Classic-SPP transport. Dashboard uses trusted
LAN HTTP, not authenticated internet hosting. Project model11435 must stay isolated
from owner11434. Model download/licence/access is separate from source export.

## Next work, in order

1. Keep user-requested model-only state until sensors are available; no video
   training restart without user direction.
2. Fix/measure microphone overflow/timestamp recovery and Bluetooth reconnect;
   test missing/stale/fault windows without hiding failure or fabricating values.
3. Collect human-labelled actual-mic cough, throat clearing, speech, laughter and
   noise with subject/session-separated untouched acceptance data. Freeze candidate
   and thresholds before evaluation; report false alerts/hour and missed events.
4. Confirm TMP117 location. Add justified temperature summaries to the review
   adapter without calling ambient readings skin/body temperature. Preserve age,
   validity, provenance and unsupported/missing states.
5. When video work resumes, compare MoveNet Thunder/Lightning coverage and speed,
   train with causal labelled windows, validate sitting/bending/lying confounders,
   and test another dataset/unseen subjects. Do not ask users to perform falls.
6. Fuse ONLY real same-session timestamped evidence; never pair unrelated ROAR
   audio and URFD video as synchronized clinical examples. MedGemma receives
   structured qualified evidence; current installation does not accept images.
7. Profile sustained CPU/GPU/RAM/thermal behaviour, bounded voice/review contention,
   evidence retention and shutdown. Then run the five original research pilots
   independently with their baselines. None is a completed research result here.

## What is intentionally not in Git

Weights, model pickle/NPZ, raw audio/video, datasets, per-clip private evidence,
full flash backups, caches, environments, credentials and private chat logs.
Local2.7GB offline package remains Git-ignored. GitHub alone provides source,
checks and aggregates, not every asset needed to reproduce an old run. Preserve
all existing owner work and rollback. No formatting/reflash/unique-data deletion.
