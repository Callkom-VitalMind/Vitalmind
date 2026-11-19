# Offline sensor and audio replay for VitalMind

Stage a **saved** VitalMind window as validated AI evidence, or attach one
experimental audio finding to an existing input. Replay opens no devices and
does not call Ollama. The Jetson's whisper.cpp voice conversation is a separate
transcription feature.

This branch includes the recovered voice/review source and the independent
`window_adapter.py`. The `--input` path below accepts an already adapted review
input; it does not replace that adapter.

## Try one saved window

Run this in the repo copy on the laptop or in a **separate staging directory**
on the Jetson. Keep the recorded NPZ under its original
`session_*/windows/window_*.npz` folder. Use a consented bench/test recording.
The receiver's `--record` mode produces this file; memory-only preview does not.
Do not start a second receiver on the existing mic or RFCOMM device.

```sh
python3 -m venv .venv-audio-replay
source .venv-audio-replay/bin/activate
python -m pip install -r Code/audio_review/requirements.txt

NPZ=/path/to/session_.../windows/window_....npz
python Code/audio_review/stage_recording.py "$NPZ" --output replay_stage
python ai_v1/review_window.py --input replay_stage/input.json --validate-only
```

This checks a saved Control D schema-v2 window and writes `input.json`,
`audit.json` and `baseline_review.json`. Add `--tmp117-forearm` only for a
confirmed forearm recording. Without it, the replay withholds temperature.
The audit retains time/source/quality details and close reason. To inspect
audio alone, use `replay_audio.py --window "$NPZ" --output replay_metadata`.

Without a sensor capture, install `Code/vitalmind_pc_receiver/requirements.txt`
in the same environment and run:

```sh
python Code/audio_review/demo_recording.py --output replay_demo
python Code/audio_review/temporal_evidence.py
```

The demo writes a fictional capture and a staged review. The timing experiment
compares a same-window rule with a conservative gate on seven synthetic cases.

The first replay checks recorded timestamps and PCM without loading a model.
Audio with no detector requested is `not_run`; a gap, timestamp overlap, or
clipping can prevent analysis. Partial blocks are not padded or scored across
gaps. The scoring path resamples contiguous mono audio to 16 kHz in memory.

For the **experimental model path**, download the official float32 model linked
in Google's [Audio Classifier guide](https://developers.google.com/edge/mediapipe/solutions/audio/audio_classifier).
The download is a one-time setup step. Inference is local. Do not commit weights.

```sh
curl -fL https://storage.googleapis.com/mediapipe-models/audio_classifier/yamnet/float32/latest/yamnet.tflite -o /tmp/vitalmind-yamnet.tflite
python Code/audio_review/replay_audio.py --window "$NPZ" \
  --model /tmp/vitalmind-yamnet.tflite --threshold 0.5 --output replay_scored
```

Pass the same `--model` and `--threshold` flags to `stage_recording.py` to
include detector evidence in the full input and audit.

The threshold above is an **exploratory setting**, not calibrated for our mic
or a medical use case. Review the embedded class map, the artifact SHA256
recorded in the audit and detector behavior on held-out bench clips before
choosing a threshold. The output audit distinguishes recorded coverage from
scored coverage and retains block timestamps and scores. MedGemma-facing
evidence describes what the detector flagged without treating its score as a
probability or counting overlapping blocks as distinct coughs.

## Attach it to the existing review input

Use the adapter-generated `input.json` for the **same recorded interval**. The
recovered dashboard creates a preview session ID separately from its recorder
directory. Save the `/api/live` response locally **while that recording session
is running**, after the target summary is finalized and before it ages out of
the API. That response ties the recording folder and preview ID together.
Keep it private; it may contain user text and other live data. A file from a
different session or a matching wall-clock timestamp alone is not sufficient.

```sh
AI_DIR=ai_v1
python Code/audio_review/replay_audio.py --window "$NPZ" \
  --input /path/to/input.json --schema "$AI_DIR/input.schema.json" \
  --snapshot /path/to/saved-live.json \
  --model /tmp/vitalmind-yamnet.tflite --threshold 0.5 --output replay_review

python "$AI_DIR/review_window.py" --input replay_review/review_input.json --validate-only
```

Omit `--snapshot` only if the adapter and recorder already use the same
session ID. The merge checks time bounds, session provenance and (when the
snapshot is used) finalized status and audio count/rate/channels. An input
with already processed audio is rejected. Vitals and other signals are
unchanged. A session or count mismatch should be investigated, not bypassed
by renaming the recording.

For an isolated inference test after the project's model is available, use
the [repo runner](../../ai_v1/README.md) on loopback 11435. Hardware/model acceptance: compare
the same interval with detector output and with audio unprocessed.
Check that vitals are unchanged, any acoustic statement is attributed to the
detector, and no timing/causal relationship with vitals is fabricated.
Exact block times stay in the audit. The replay's timing gate withholds
audio-vitals alignment when clock error or optical measurement delay is
unknown. A flagged 975 ms block also does not localize the acoustic event:
measure clock bounds and improve event localization before attempting links
at the example 500 ms tolerance.

## Verification for this patch

```sh
PYTHONPATH=Code/vitalmind_pc_receiver:Code/audio_review python -B -m unittest discover -s Code/audio_review -v
```

Tests use the uploaded repo's recorder to create synthetic 44.1 kHz mono NPZs,
the shipped AI-v1 input schema, and injected classifier scores. They exercise
data flow and rejection paths, not detector accuracy. The classifier model
download and board SSH were unreachable from the patch preparation workspace.
No actual YAMNet prediction, live MedGemma run, firmware flash, or Jetson
deployment was verified for this patch.
