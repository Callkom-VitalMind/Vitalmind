# Next implementation plan — 20 November 2026

GitHub main verified live at 58cafa5, matching this checkout. Local changes remain
uncommitted and unpushed. Fetch could not write protected Git metadata; ls-remote
verified the remote branch instead.

## Completed locally
- Restored USB mono acquisition, recording/export and dependency declarations from
  repository commit 154bafb after upstream removed required USB interfaces.
  TMP117 firmware/pin changes remain intact.
- Added review_scheduler.py: one active callback, one replaceable pending window,
  evidence expiry, service timing, visible failures and historical result context.
  Opt-in library only: not yet connected to the live dashboard. Backend callbacks
  must enforce their own timeout; running callbacks cannot be forcibly cancelled.
- Added evaluate_asr.py: corpus word error rate from JSONL reference/hypothesis
  strings. No training or accuracy improvements claimed. No labelled training
  corpus was found in tracked project files.
- Added model_readiness.py. Read-only SSH to sarcs@192.168.55.1 succeeded.
  The running vitalmind-medgemma:latest on port 11435 advertises completion only.
  The probe confirmed image_input=false. No remote files or weights changed.

## Next work, in order
1. Recover/reconcile the complete deployed voice and review source locally, with
   rollback before deployment. Integrate finalized five-second summaries with the
   scheduler; expose pending/replaced/expired/failed counts and historical ages.
2. Run sustained microphone/camera/Bluetooth acceptance, reconnect and overload
   checks. Keep missing temperature, ECG lead-off and stale readings explicit.
3. Collect consented speech with human transcripts and session IDs. Measure WER
   and separately score numbers, negations and sensor names on held-out sessions.
   Compare compatible pretrained Whisper models before deciding on fine-tuning.
   Keep training/validation/test sessions separate. Never use fictional fixtures
   as evidence of clinical performance.
4. Define the camera task before model selection. Existing pretrained OpenCV HOG
   is a person-presence baseline, not clinical interpretation. Evaluate seated
   people, occlusion and low light on labelled clips before replacing it.
5. Official MedGemma 1.5 4B supports images and text, but this deployment does not
   advertise vision. Evaluate a compatible vision backend with matching encoder/
   projector; require both capability check and actual image smoke test. Sample
   frames on demand, not every video frame. Benchmark RAM, latency and capture
   interference before deployment. Sensor context does not require retraining.
6. Establish a measured integrated baseline, then run the five brief pilots
   separately: event triggering, SecondLook, cache feasibility, fault telemetry
   and event-preserving overload. Latest-only scheduling is a baseline, not the
   event-preserving research policy. No clinical validation has been performed.

## Commands (activate the project virtual environment first)
From Code/vitalmind_pc_receiver:
```
python -B model_readiness.py
python -B evaluate_asr.py /path/to/held_out_transcripts.jsonl
python -B -m unittest discover -s tests
```
ASR JSONL requires one object per utterance with reference and hypothesis strings.
The evaluator reads transcripts only; it does not record, upload or train.

References:
https://huggingface.co/google/medgemma-1.5-4b-it
https://github.com/ollama/ollama/blob/main/docs/api.md

## Implemented continuation — 20 November, after reboot

See Resources/LAPTOP_OFFLINE_HANDOFF.md latest checkpoint. The opt-in bridge is
now deployed and tested with both two adapter-only windows and exactly one real
MedGemma review. Modules are in Code/vitalmind_pc_receiver; receiver/dashboard
were not overwritten. Example on Jetson from /mnt/ssd/vitalmind:
```
.venv/bin/python -B Code/vitalmind_pc_receiver/continuous_review.py --project-root /mnt/ssd/vitalmind --duration-s 60
.venv/bin/python -B Code/vitalmind_pc_receiver/continuous_review.py --project-root /mnt/ssd/vitalmind --duration-s 90 --max-jobs 1 --infer
```
Default15s admission age and3s producer arrival grace are engineering choices,
not calibrated clinical thresholds. Status: runtime/continuous_review_status.json;
actual review provenance: evidence/window_reviews/; historical latest note:
evidence/latest_review.json. Runtime status is file-based, not a new dashboard
panel. Disk evidence grows per processed job: runs are duration-bounded, but
long-term evidence retention/quota remains to implement before unattended use.
Voice inference may compete for the same model server; that interaction is not
validated as an independent global scheduling policy. No indefinite service or
boot autorun enabled. Rollback copies are in rollback/continuous_review_20261120
for pre-existing module versions if present; newly added modules can simply be
left uninvoked. No GitHub push or model training performed.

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
