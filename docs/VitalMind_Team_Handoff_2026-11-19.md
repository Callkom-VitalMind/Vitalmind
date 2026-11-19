# VitalMind teammate handoff — 19 November 2026

This document was reconstructed from the checked-out repository, the previous Codex handoff context, the exported Jetson source, the proposed update, and saved experiment reports. A pre-existing file at this path was not present in the checkout or the previous workspace. The branch is a source and evidence handoff; it has not been deployed to the acquisition Jetson.

## Source reconciliation

- Base repository: `154bafb` on `main`. The proposed `VitalMind_Plan_Update.zip` and `vitalmind-jetson-source.tar.gz` were examined separately; their SHA-256 hashes are `b4631a96fe1c66a1f5fd7d68f900d333b1d7370e94bcae0abccdedeb06211ab0` and `4a8f6724fd6b691e778dd9b7bc9c49e7dd3021fc911c0feff45cff6ca74caa92`.
- The earlier smoke report found all 54 exported snapshot files byte-identical to the board and 77 production source files unchanged during staging. A later read-only export recovered the voice, chat, one-window review, and dashboard files missing from the proposed ZIP.
- The recovered dashboard, `voice_chat.py`, review wrapper/adapter/guard, and their tests are integrated here. The dashboard still exposes voice HTTP actions, current acquisition status, playback, camera preview, bounded review summaries, and the accepted review display. The proposed receiver's bounded/atomic NPZ writer, late-row accounting, TMP117 parsing, and offline replay are integrated with it. `RecordingSummary` now forwards TMP117 rows to the recorder; a failed acquisition stream clears its own live values and leaves the other stream running.
- The proposed TMP117/AD8232 firmware file is byte-identical to the repository firmware, so this branch makes no firmware change. Its pin and enable assumptions still require physical wiring and installed-firmware confirmation before any flash. The USB frame-clock change is retained as **staging-only source and tests** under `staging/usb_clock_candidate/` and is not applied to the active USB worker.
- Source lineage: the AI schema/runner in `ai_v1/` includes the proposed offline audio/timing guardrails; the independent live adapter and strict wrapper came from the recovered Jetson source. `Code/audio_review/` reads the same root AI schema and runner. No historical `buffer_to_schema.py` was recovered; the current `window_adapter.py` is a separately implemented adapter, not a reproduction of its reported 95 tests.

## Status by layer

| Layer | Status and evidence | Remaining gate |
| --- | --- | --- |
| Software source | Integrated branch; local fixture and regression checks described below | Review on the target Jetson before deployment |
| Synthetic recorder → NPZ → input/audit/reference note | Prior isolated Jetson staging passed 82 software tests and 17 artifact checks; this branch reruns its integrated-source suites | Synthetic data does not establish sensor accuracy |
| YAMNet ROAR experiment | CPU inference on Jetson; participant-separated held-out results in [sanitized report](verification/EXPERIMENT_RESULTS_2026-11-16.md) | Threshold 0.05 is exploratory, with many throat-clearing false flags |
| USB frame-clock candidate | Staging-only 49 receiver tests; five short and thirteen longer windows reached the classifier; guided short takes were scored | Repeated drift characterization, reviewed actual-mic labels, physical disconnect/reconnect |
| MedGemma review | Live source had limited one-window smoke evidence; this merged runner has fixture checks | Run first-attempt fictional cases and one traced real window on the target, manually inspect every claim |
| Continuous AI / clinical prediction / training | Planned | Defined task, authorized labeled data, patient-separated evaluation, bounded scheduler and sustained resource tests |

The previous staging path was `/mnt/ssd/vitalmind-staging/plan-smoke-20261112T221033Z`. The reports state `/mnt/ssd/vitalmind` was unchanged. Nothing in this branch starts a new capture, training job, model server, or firmware update.

## Reproduce the software checks

Use Python 3.10 on the Jetson or a compatible local Python, in a fresh environment. `Code/vitalmind_pc_receiver/requirements.txt` supplies NumPy, pyserial and sounddevice; `Code/audio_review/requirements.txt` adds SciPy, `jsonschema==4.25.1`, and optional model runtime `ai-edge-litert==2.1.5`. OpenCV is supplied by the Jetson system packages for camera preview. The review runner itself needs only Python and jsonschema; Ollama is needed only for an actual model request. The local handoff checks used Python 3.14, NumPy 2.5.3, SciPy 1.18.1, jsonschema 4.26.0 and pyserial 3.5, so the Jetson package combination remains a separate acceptance check.

```bash
python3 -m venv .venv-handoff
. .venv-handoff/bin/activate
python -m pip install -r Code/vitalmind_pc_receiver/requirements.txt -r Code/audio_review/requirements.txt -r ai_v1/requirements.txt
export PYTHONPATH="$PWD:$PWD/Code/vitalmind_pc_receiver:$PWD/Code/audio_review"
python -B -m unittest discover -s Code/vitalmind_pc_receiver/tests -v
python -B -m unittest discover -s Code/audio_review -v
python -B -m unittest discover -s ai_v1 -v
python -B -m unittest discover -v
python ai_v1/review_window.py --validate-examples
python Code/audio_review/temporal_evidence.py
```

The final `unittest discover` repeats the root tests and includes loopback HTTP tests. It does not contact hardware or Ollama. Use the exact branch source for all commands. The synthesized demo creates data and must remain outside Git:

For this integration, the active receiver suite passed **46/46**, offline audio replay **14/14**, AI contract **22/22**, and root review/voice/HTTP **48/48**. The isolated staging clock candidate passed **16/16** local tests. The synthetic CLI produced a saved NPZ, validated input, audit and deterministic note; all five fictional AI examples passed validation and all seven timing fixtures returned their expected states. Local HTTP tests needed loopback socket access outside the restricted sandbox. These are software checks on this branch, separate from the earlier Jetson experiment counts.

```bash
python Code/audio_review/demo_recording.py --output /tmp/vitalmind-replay-demo
python ai_v1/review_window.py --input /tmp/vitalmind-replay-demo/staged/input.json --validate-only
```

For a previously saved, consented schema-v2 recording, keep the original NPZ outside Git:

```bash
python Code/audio_review/stage_recording.py /path/to/session_.../windows/window_....npz --output /tmp/vitalmind-replay-stage
python ai_v1/review_window.py --input /tmp/vitalmind-replay-stage/input.json --validate-only
```

Only pass `--tmp117-forearm` after confirming sensor placement. The stage command emits `input.json`, `audit.json`, and `baseline_review.json`. Run `python -B review_live_window.py` against a running dashboard for a single finalized live preview window; it writes evidence locally without invoking the model. `--infer` explicitly requests one local model attempt. Do not confuse a passing schema/targeted check with clinical validation.

## Model and dataset configuration

- Review writer: MedGemma 1.5 4B instruction tuned, community Q4_K_M GGUF. The recovered Jetson wrapper used local Ollama `127.0.0.1:11435`, alias `vitalmind-medgemma:latest`, temperature 0, context 4096, maximum prediction 1024, repetition penalty 1.1, lookback 256 and five-minute keep-alive. The original tag was `hf.co/mradermacher/medgemma-1.5-4b-it-GGUF:Q4_K_M`. Prior local weight SHA-256 was `ee5121f1b6ffda000f65bcf14b86a653f1beae2438663381f61980e3cf639454`; the effective Modelfile and installed model digest must be checked on the actual target. No weights are committed.
- Audio detector: official Google MediaPipe YAMNet float32 TFLite, SHA-256 `4d8b4a53282dc83ef04e3e7dbc4fbc98082e34e44ed798e16c3a0cdd4c584faf`. The measured Jetson path used LiteRT 2.1.5, CPU XNNPACK, two interpreter threads, 16 kHz mono, 15,600-frame blocks and 7,680-frame hop. A clip flags if any complete block reaches threshold; scores are not probabilities or event counts.
- Dataset: EPFL ROAR version 1, [Zenodo record 7562332](https://zenodo.org/records/7562332). Five previously exposed participants were used for tuning; ten disjoint participants were held out. Trial 1 sitting/walking, quiet/traffic/music, cough/laughter/throat clearing/deep breathing were sampled with one five-second crop per eligible recording. Two short recordings were excluded without replacement. The selected threshold 0.05 came from a fixed 0.05–1.00 grid using tuning participant-macro F1; held-out and USB scores were not used to tune it. Full split IDs, crop rule, metrics and limitations are in the [sanitized report](verification/EXPERIMENT_RESULTS_2026-11-16.md). Dataset files, private mic audio, per-clip predictions, and model weights stay outside Git.

## Exact next steps for the teammate

1. Review this branch diff against `main`; verify installed ESP32 firmware, TMP117 wiring and placement, AD8232 pins, Jetson board/runtime, and current dashboard process before changing hardware. Do not flash from the repository firmware source based on source alone.
2. Recreate the environment and run all commands above on a **separate checkout or staging directory** on the Jetson. Record versions, test failures, and whether voice/chat, `/api/live`, playback, review summaries, and review display still work together. Keep the deployed application untouched until that check is complete.
3. Characterize the staged USB clock patch across repeated longer sessions using the original WAV/index and explicit gap indicators. The 60-second trial had a 1.013 ms gap and up to 172.649 ms ADC/frame-clock difference. Confirm cross-device timing error before using audio-vitals temporal links.
4. Independently listen to and annotate the five saved guided takes, then build a larger separately labeled actual-USB-mic cough and confounder set. Evaluate the frozen 0.05 threshold without retuning on the acceptance set. Report missed coughs, throat-clearing false flags, coverage, timing failures, and resource use.
5. Trace one consented saved vitals/audio window from raw capture to adapter audit, validated input, deterministic note, and a single-attempt MedGemma note. Check every value, timestamp, citation and missing state against acquisition. Preserve all attempts and failures; keep recordings and reports with user text outside Git.
6. Only after those gates, plan a bounded nonblocking live review worker and sustained disconnect, stale-data, restart, memory, temperature and overload tests. Patient data adaptation and training require a separately approved task, labels and patient-separated splits.

The commit excludes credentials, private recordings, patient data, model weights, dataset archives, caches and environments. The staging candidate is a code review artifact; it requires explicit hardware acceptance before use.
