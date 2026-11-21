# Model training update — 20 November 2026

This update concerns offline audio/video models only. No sensor/dashboard changes
or live model activation. All training jobs completed. Weights, raw recordings,
datasets, per-clip predictions and environments are not committed. Trained
artifacts remain on the Jetson; hashes/configuration and aggregate reports below
identify them. Earlier model results remain historical, not silently overwritten.

## Audio: final precision-focused YAMNet profile

The YAMNet backbone stays frozen. New supervised block-level logistic and forest
heads were trained, but validation selected simpler acoustic-score competition.
Require Cough>=0.05, Cough>=2×ThroatClearing and Cough>=0.25×highest other-class
score in at least one complete0.975s block. Scores are uncalibrated; flags are not
cough counts or disease findings. See Code/audio_training/cough_precision.py.

| ROAR comparison (238 clips) | Precision | Recall | F1 | Accuracy |
|---|---:|---:|---:|---:|
| Previous linear head |67.1%|86.4%|0.756|86.1%|
| Precision profile |83.9%|79.7%|0.817|91.2%|

New TP47,FN12,FP9,TN170 versus previous TP51,FN8,FP25,TN154. This trades
four additional misses for16 fewer false flags. These ROAR participants were
already examined in earlier experiments; this is not a fresh acceptance set.

On ESC50 fold5 (8 cough/392 other clips), new TP7,FN1,FP12,TN380: precision36.8%,
recall87.5%,F1=.519,accuracy96.8%. Previous head precision16.7%,recall62.5%,
F1=.263. Rare positives make accuracy misleading; do not describe the model as
96.8% reliable. ESC5 was subsequently rechecked, not kept wholly untouched.

Data/preprocessing:2468 annotated blocks from full recordings of ONLY the original
five ROAR training participants (501 positives), plus1960 existing ESC50 negative
clips. ESC1–3 negative training,4 validation,5 comparison. Fold-specific fitting
and participant-separated validation; no comparison-label parameter selection.
The winning result improves decision logic, not newly fine-tuned YAMNet weights.

Private Jetson profile: models/audio/yamnet_precision_profile.json; previous
higher-recall head preserved. Full aggregates: verification/AUDIO_PRECISION_20261120.json.
Actual-microphone acceptance and continuous false-alert/delay measurements remain
pending. Dataset reference: https://github.com/karolpiczak/ESC-50

## Audio handoff — 21 November 2026

Keep **YAMNet** as the demo cough detector. The precision profile uses the
pretrained, frozen YAMNet model and the score rules above. The earlier trained
linear head is available for comparison. **Whisper tiny.en** is the configured
speech transcription model in the voice-enabled dashboard source. **MedGemma**
answers the submitted transcript using the available sensor context. This update
adds no speech transcription accuracy benchmark or MedGemma answer-quality score.

| Selected cough profile | Precision | Recall | F1 | Clip accuracy |
|---|---:|---:|---:|---:|
| ROAR comparison, 238 clips | 83.9% | 79.7% | 0.817 | 91.2% |
| ESC-50 fold 5, 400 clips | 36.8% | 87.5% | 0.519 | 96.8% |

These are previously used offline comparisons. ESC-50 fold 5 had just eight cough
clips, so its accuracy includes 380 correctly rejected non-cough clips. For
cough flags, the more useful figures there are seven detected cough clips and
12 false flags.

**Jetson microphone check.** The dedicated USB PnP input captured a 30-second
mono WAV at 44.1 kHz. The saved-WAV checker resampled it to 16 kHz and scored 61
complete overlapping blocks. YAMNet flagged a possible cough with a maximum
qualifying block score of 0.852 at the 0.05 threshold. This single positive check
shows that the recording-to-flag path works. Microphone precision, recall and
false alarms remain unmeasured. The recording stays on Jetson.

**Integration status.** The local audio overlay reuses the receiver's microphone
stream for both push-to-talk Whisper and a background YAMNet worker. The dashboard
shows a timestamped possible-cough flag. Pressing Send passes the transcript and
fresh cough status to MedGemma. The 47 application tests and a simulated shared
input, prompt and disconnect check passed. Live deployment is pending. This
report-only update describes the local overlay. The new WAV checker and live
overlay files are still in the local workspace.

**Resume here.** Use the voice-enabled source under `Deployment/jetson/` and
the published scorer at `Code/audio_training/cough_precision.py`. The local
overlay under `Deployment/jetson/Code/` contains `live_cough.py`, the dashboard
and voice chat edits, and `audio_training/check_cough_wav.py`. Merge those
audio-only changes against the current Jetson source when the shared dashboard
is available. The opt-in flag is
`--cough-model /mnt/ssd/vitalmind/models/audio/yamnet.tflite` and needs SciPy
and LiteRT. Then capture separate labelled cough, throat-clearing, speech,
laughter and room-noise clips at demo distance. Measure false flags and missed
coughs on fresh clips before deciding whether threshold tuning or more training
is needed.

## Video: basic, complete URFD and two-dataset candidates

Frozen MoveNet Lightning int8 extracts17 keypoints; a small temporal-summary
logistic classifier is trained. This predicts whether a WHOLE saved sequence
contains a staged fall. Sampling the whole clip uses future frames: this is NOT
causal live fall detection, an emergency alarm or a clinically validated model.

1. Earlier basic run:34 cached URFD recordings;25 passed pose checks. Test had
   only falls:4 detected of6 total,2 abstained. No meaningful precision/false-alarm
   test was available. That artifact is preserved.
2. Completed original URFD70-sequence RGB camera0 set (30 falls,40ADL), retaining
   recording-id split.45 sequences passed pose checks. Test accepted7/14 clips:
   TP4,TN3,FP0,FN0;7 abstained. Thus scored accuracy/precision/recall are100%, but
   overall fall recall is4/6=66.7%, and non-fall failures remain unknown. Do not
   advertise100% fall detection. URFD subject identities are unverified.
3. Added32 GMDCSA24 recordings: first4 sorted fall and4 ADL files per publisher
   subject1–4. Source revision5abac7693229900cf80f722e878fbb119211fc1c pinned with
   Git blob hash checks. Subjects1–2=train,3=validation,4=test; no subject mixing.
  19/32 passed pose checks. Fit a mixed-data head with training-only scaling and
   validation-only threshold selection, counting rejected validation falls as
   missed. L2 fixed1; comparison labels do not select the threshold.

**Mixed candidate test:22 total clips,13 scored,9 abstained.** On the13 scored:
TP5,FN1,FP0,TN7 => accuracy92.3%,precision100%,recall83.3%,F1=.909.
Counting rejected falls, it detects only5/10 falls: **50% overall fall recall**.
Precision100% is based on only5 positive predictions, not evidence of perfect
real-world specificity. Coverage13/22=59.1% is a major unresolved limitation.

On GMD's6 scored test clips alone: mixed TP1,FN1,FP0,TN4 versus URFD-only
TP1,FN1,FP1,TN3. Mixed data removed one false flag; recall on scored falls stayed
50%. Two further GMD test falls were rejected, so overall GMD fall recall is25%.
This is a small development comparison, not proof of robust generalization.

All video aggregates, exclusions/counts, hashes and fixed source protocol:
verification/VIDEO_MODELS_20261120.json. URFD is academic CC-BY-NC-SA4.0;
GMD publisher repository includes MIT licence; no dataset media redistributed.
Sources: https://fenix.ur.edu.pl/~mkepski/ds/uf.html and
https://zenodo.org/records/13354453 (publisher videos linked from that record).
CAUCAFall was researched; its download API returned403. No CAUCA training claimed.

## Source, artifacts and reproduction

- Code/audio_training/precision_cache.py, precision_train.py,
  precision_nonlinear.py, precision_external.py: actual experiments/protocols.
- Code/audio_training/cough_precision.py: artifact-specific selected scorer.
- Code/video_training/train_urfd.py: initial/full or --cached-only experiment.
- Code/video_training/train_video_mixed.py: --phase prepare then --phase fit;
  gmdcsa_subset.json pins selection/source hashes. No need to collect live sensors.
- Tests:4 audio and4 video model-specific software checks pass. They establish
  numerical/quality/split behavior, not accuracy. Use the existing Jetson staging
  LiteRT environment; no package installed during this work. Read each --help.

Private Jetson files under /mnt/ssd/vitalmind/models/video/:
fall_sequence_head.npz (cached basic), fall_sequence_head_urfd_complete.npz,
fall_sequence_head_mixed.npz, movenet_lightning_int8.tflite. Experiments are under
training_runs; runtime/video_basic_output.txt, video_complete_output.txt and
video_mixed_output.txt point to them. Earlier artifacts remain intact. Neither
video candidate is enabled live. Metadata comparison: experiment_comparison.json.

Next: improve pose coverage with a stronger/crop-aware pose estimator, evaluate
without counting abstentions as correct, add an untouched subject/site dataset,
then implement causal windows and event timing. Do not ask users to perform falls.
Audio needs independent actual-mic labels. Do not keep tuning these exposed test
sets or fuse unrelated public audio/video as synchronized patient evidence.
