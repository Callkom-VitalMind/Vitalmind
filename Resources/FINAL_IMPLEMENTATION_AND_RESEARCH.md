# VitalMind implementation and research record

Prepared 1 December 2026 for Team CallKom's final presentation and engineering handoff.

Use this document for the architecture, decisions, experiments, results, and viva preparation. Use the [startup runbook](jetson_handoff/START_CURRENT_SETUP.md) to operate the existing Jetson. This record consolidates the November training work and the later live integration. Earlier dated reports remain available as experiment history.

## 1. What we built

VitalMind combines an ESP32 sensor stream, a Jetson USB microphone, and a USB camera in one local dashboard. Lightweight models identify possible coughs and falls. A local MedGemma assistant answers questions using timestamped observations, and a separate review path adapts completed five-second windows into structured evidence.

The integration has been demonstrated with real hardware. The user reported that the final setup worked. Component checks and measured experiments below define the evidence available for that statement. A current service state must be checked after every reboot. The Jetson was unreachable from the documentation session, so this document describes the last demonstrated configuration.

### Data path

```mermaid
flowchart TD
    O[Control D pulse oximeter] -->|BLE device pulse and SpO2| E[ESP32 VitalMind-Vitals]
    T[TMP117 on GPIO21 SDA and GPIO22 SCL] --> E
    G[AD8232 ECG samples and lead status] --> E
    E -->|Bluetooth Classic SPP through rfcomm0| R[Jetson receiver and timestamped windows]
    M[USB PnP microphone] --> A[Shared microphone capture]
    A --> Y[YAMNet cough flags]
    A --> W[Push-to-talk Whisper Small English]
    C[Brio 100 camera] --> P[YOLO11n-pose and temporal fall classifier]
    R --> D[Integrated dashboard]
    Y --> D
    P --> D
    W --> Q[Editable transcript and Send]
    R --> Q
    Y --> Q
    P --> Q
    Q --> L[Local MedGemma and checked reply]
    R --> V[Opt-in structured window review]
    V --> L
    L --> D
```

The Control D measures pulse and SpO₂. The ESP32 decodes and forwards those device readings. Jetson receives the ESP32 through Classic SPP. BLE is used between the oximeter and ESP32. The USB microphone and camera connect directly to Jetson. Speech becomes text before MedGemma receives it. Video reaches MedGemma as a qualified finding with timestamps and status. Direct camera-frame ingestion by the deployed MedGemma service has not been implemented.

### What runs and what was trained

| Component | Selected implementation | Adaptation performed here | Demonstrated integration |
| --- | --- | --- | --- |
| Speech recognition | whisper.cpp with Whisper Small English; Tiny English fallback | Used pretrained weights; changed runtime selection after a poor Tiny transcript | User confirmed the repeated phrase was transcribed correctly with Small |
| Cough classification | Frozen YAMNet TFLite plus precision-focused score rules | Compared trained linear/nonlinear heads and selected validation-tuned score competition | A fresh flag appeared during the user's cough test |
| Camera pose | Frozen YOLO11n-pose ONNX | Pose backbone retained; earlier MoveNet alternatives evaluated | Live Brio preview and tracked full-body pose |
| Fall interpretation | Frozen one-second directional classifier, bounded crop retry, and advisory policy | Trained temporal head; compared detector/retry/policy variants | Live scores, current findings, and persistent advisories displayed |
| Language review | MedGemma 1.5 4B, Q4_K_M GGUF in isolated Ollama | Original model runs live; separate text-only QLoRA pilot completed on laptop | Live chat preserved the attached pulse and SpO₂ in a checked turn |
| Sensor transport | ESP32 schema-v2 packets and RFCOMM receiver | Clock sync, missingness, ordering, windows, reconnect and validation logic | Fresh TMP117, ECG samples, and oximeter readings observed |

## 2. Why these models fit the project

### MedGemma and the decision to use LoRA

We needed a local language model that could read structured medical observations and produce a short review. MedGemma supplies a medically adapted starting checkpoint. The 4B model fit the project's edge-compute budget, and its quantized GGUF could run alongside acquisition. Eight GPU layers were used in application requests after automatic offload caused memory pressure. The deployed text path uses a 4,096-token context and bounded output. These were practical choices for the available board; this project did not establish a universal model ranking. [Google MedGemma documentation](https://developers.google.com/health-ai-developer-foundations/medgemma)

LoRA freezes the base model and trains small low-rank updates. QLoRA adds a quantized frozen base to reduce training memory. This suited a reversible, resource-limited adaptation experiment. We used it to teach precise value reporting and evidence references. The small adapter can be evaluated against the same base without replacing its original weights. [LoRA paper](https://arxiv.org/abs/2106.09685), [QLoRA paper](https://arxiv.org/abs/2305.14314)

The pilot used a local authorized Safetensors checkpoint. The Ollama GGUF is the deployment inference artifact. Preparing the trainable checkpoint required its tokenizer and configuration files as well as weight shards. The completed pilot ran on the laptop CPU, preserving Jetson resources for the running system.

| LoRA pilot setting | Recorded value |
| --- | --- |
| Base | MedGemma 1.5 4B text decoder from the authorized checkpoint |
| Base quantization | 4-bit NF4, double quantization, BF16 compute |
| Trainable targets | Text-attention `q_proj` and `v_proj` |
| Rank / alpha / dropout | 4 / 8 / 0 |
| Trainable parameters | 1,114,112 |
| Optimizer / learning rate | AdamW / 0.00005 |
| Seed / token cap / CPU threads | 42 / 512 / 4 |
| Available local examples | 884 training and 112 validation |
| Completed optimization | 16 steps on shuffled examples; the full dataset was not traversed |
| Sum of measured step times | 219.65 seconds, excluding checkpoint load and evaluation |
| Reported validation loss | 0.9533 over four examples |
| Output | Separate step-1 and step-16 adapters; base retained |

The 16-step result establishes a working adaptation experiment. Its loss alone does not establish clinical quality. The pilot has not replaced `vitalmind-medgemma:latest` on Jetson. Its weights and MIMIC-derived examples remain private. Aggregate benchmark evidence is in [the MedGemma pilot report](verification/MEDGEMMA_PILOT_20261130.json).

### YAMNet for cough flags

YAMNet provides 521 AudioSet sound classes, including cough and related vocal sounds, and exposes reusable features. This let us compare lightweight heads and score rules while sharing a microphone with speech recognition. It can run independently of the larger language model. [TensorFlow YAMNet documentation](https://www.tensorflow.org/hub/tutorials/yamnet)

A mean-pooled linear head increased recall but still confused throat clearing and laughter with cough. More complex alternatives failed to improve the chosen balance. The selected profile requires a cough score of at least 0.05, at least twice the throat-clearing score, and at least 0.25 times the highest competing sound score in a complete approximately 0.975-second block. We changed the decision rule after comparing candidates on development data. The YAMNet backbone remained frozen.

The live worker uses the newest two seconds from the existing microphone buffer, polls every 0.5 seconds, and holds a flag for eight seconds after detection. Repeated overlapping windows do not provide an event count. The public experiment measures clip classification. A live flag is a tentative acoustic observation.

### Whisper Small for speech

Whisper provides pretrained multilingual and English-only speech recognition models. The local whisper.cpp execution path resamples captured audio to 16 kHz mono. The dashboard uses push-to-talk with a 15-second cap and lets the user edit recognition mistakes before sending. [Whisper repository](https://github.com/openai/whisper), [whisper.cpp repository](https://github.com/ggml-org/whisper.cpp)

Tiny English was initially chosen for its small footprint. It produced a poor transcript on the actual microphone. Small English was already installed, so the live code was updated to prefer it and retain Tiny when Small is absent. The user confirmed a correct transcript on the repeated phrase. A population-level word error rate has not been measured.

### YOLO pose and temporal fall interpretation

We began with frozen MoveNet Lightning plus a small classifier. Floor poses and incomplete-body views frequently failed pose-quality checks. The later video handoff uses YOLO11n-pose, person association, and trailing pose features. The separation makes visibility, invalid joints, and temporal movement inspectable. A pose estimator supplies keypoints; the trained temporal head supplies a fall score. [MoveNet documentation](https://www.tensorflow.org/hub/tutorials/movenet), [Ultralytics pose documentation](https://docs.ultralytics.com/tasks/pose/)

The frozen live pipeline samples at 4 Hz. Five trailing ticks form its one-second history. It requires a valid current pose, sufficient confident joints, and temporally valid pose pairs. At most one current-frame crop retry can use a same-person box at most 400 ms old. The fall threshold is 0.90. Two consecutive qualifying scores produce the current fall event. An immediate advisory can latch on the first qualifying score. Unknown input resets the consecutive-score streak while a historical advisory persists until an operator clears it.

The dashboard now renders the raw score on a 0–100% display scale when current pose quality is ready. Its label is **Fall score**. The observer exports `fall_probability=null`, so the displayed percentage must be described as an uncalibrated model score. Full-body framing and enough pose history are prerequisites. Camera preview FPS, detector inference rate, and event delay are separate measurements.

The frozen source, artifact hashes, training/evaluation scripts, exact quality gates, and event semantics are maintained in the teammate's [video handoff at commit 81ee1d9](https://github.com/ESW-M26/esw-m26-40_callkom/blob/81ee1d916ce6ac9fab6177b7c5e552f10779d4ca/HANDOFF_VIDEO_V0.1.2.md).

## 3. Datasets and their roles

| Dataset | Why it was useful | Actual use and boundary |
| --- | --- | --- |
| EPFL ROAR v1 | Cough annotations plus difficult vocal controls such as laughter and throat clearing; participant structure supports separated splits | Five participants for initial fitting/development, ten other participants in the 238-clip comparison. Later comparison reuse makes this an exposed development comparison. Wearable microphone recordings differ from our USB microphone. |
| ESC-50 | Public environmental sounds with standard folds and source separation | Non-cough negatives broadened training. Fold 4 supplied development negatives; fold 5 tested low cough prevalence. Its strong class imbalance exposed false flags that a cough-heavy comparison concealed. |
| URFD | Public staged falls and activities of daily living, with RGB sequences | Early MoveNet temporal-classifier experiments used the 70 camera-0 sequences. Recording separation was used; subject separation was unverified. |
| GMDCSA24 | Additional public fall/ordinary-activity videos and labelled intervals | Early mixed-data experiment used a pinned 32-video subset. Subjects 1–2 trained, 3 validated, and 4 tested. This was a small development study. |
| UP-Fall | Published subject/activity/trial structure and staged falls alongside confounding daily activities | Later YOLO observer's frozen development replay and reserved holdout protocol reference this dataset. The independent holdout remained incomplete in the video handoff. |
| MIMIC-IV v3.1 | Hospital EHR observations with explicit item identifiers, units, patient/stay/time fields | Authorized bounded ICU `chartevents` subset for the LoRA reporting pilot. Targets were deterministic value summaries. The archive also contained MIMIC waveform files; their presence does not establish use in training. |
| BIDMC PPG and Respiration | Public hospital recordings with numeric HR/SpO₂ | External value-copying and missing-reading evaluation, outside MIMIC training. |
| VitalDB | Public intraoperative numeric tracks, a different care setting | External evaluation paired HR and SpO₂ within one second. Generalization was tested only on the selected records. |

These sources make the experiments traceable and allow useful comparisons across settings. Their dataset origin does not confer hospital deployment validation on this project. MIMIC access and derived artifacts follow its data agreement. UP-Fall contains simulated falls by healthy young adults, which limits transfer to real elderly falls. Dataset media and participant-level records are excluded from this documentation commit. [ROAR](https://esl-epfl.github.io/roar/dataset/), [ESC-50](https://github.com/karolpiczak/ESC-50), [URFD](https://fenix.ur.edu.pl/~mkepski/ds/uf.html), [GMDCSA24](https://zenodo.org/records/13354453), [UP-Fall paper](https://www.mdpi.com/1424-8220/19/9/1988), [MIMIC-IV](https://physionet.org/content/mimiciv/3.1/), [BIDMC](https://physionet.org/content/bidmc/1.0.0/), [VitalDB](https://api.vitaldb.net/)

MIMIC preparation checks the item dictionary, uses heart-rate item 220045 and pulse-oximetry item 220277, rejects incompatible units and warned/nonfinite rows, pairs observations at the same stay and chart time, and assigns a stable patient-based split. Up to four selected observations per patient bound the pilot. The data-preparation script uses a bounded CSV prefix, so cohort representativeness needs further study. Patient identifiers are excluded from prompts. These choices reduce leakage and keep the learning target auditable.

## 4. Results to use in the presentation

### Cough comparison

| Candidate and cohort | TP / FN / FP / TN | Precision | Recall | F1 |
| --- | --- | --- | --- | --- |
| Original YAMNet threshold, ROAR 238 clips | 49 / 10 / 26 / 153 | 65.3% | 83.1% | 0.731 |
| Frozen-feature linear head, same comparison | 51 / 8 / 25 / 154 | 67.1% | 86.4% | 0.756 |
| Selected precision profile, same comparison | 47 / 12 / 9 / 170 | 83.9% | 79.7% | 0.817 |
| Selected profile, ESC-50 fold 5, 400 clips | 7 / 1 / 12 / 380 | 36.8% | 87.5% | 0.519 |

The selected profile removed 16 false flags while missing four additional cough clips relative to the linear head. ESC-50 had only eight cough clips, so its 96.75% accuracy is dominated by negatives. Report precision and recall together. The exposed comparisons and single live cough check do not establish continuous false alerts/hour or actual-microphone acceptance. [Audio aggregates](verification/AUDIO_PRECISION_20261120.json), [experiment detail](MODEL_TRAINING_UPDATE_20261120.md)

### Video evolution and current policy

The early MoveNet mixed-data experiment scored 13 of 22 test clips and abstained on nine. It achieved 92.3% scored accuracy and 100% precision on five predicted positives. Including rejected falls, overall recall was 5/10. That result motivated better pose coverage and causal event evaluation. [Earlier video aggregates](verification/VIDEO_MODELS_20261120.json)

The later frozen YOLO development replay used 17 recordings and nine adjudicable falls, with 145.9 seconds of negative exposure.

| Policy | Detected / missed | False events | Event precision | Event recall | Median matched delay |
| --- | --- | --- | --- | --- | --- |
| Immediate advisory | 8 / 1 | 1 | 88.9% | 88.9% | 0.84 s |
| Two-score current event | 7 / 2 | 1 | 87.5% | 77.8% | 1.09 s |

One additional censored fall produced an unadjudicated immediate advisory. Unknown outcomes accounted for 248/813 ticks in the retry inference comparison. The replay's p95 decoded-frame-to-score time was about 75.1 ms overall and 148.0 ms for retry ticks. The independent holdout was incomplete at 1/44 validated archives. These are development results with short negative exposure. The 0.84-second figure is a **median**, and it measures matched advisory delay. [Frozen video report](https://github.com/ESW-M26/esw-m26-40_callkom/blob/81ee1d916ce6ac9fab6177b7c5e552f10779d4ca/Code/video_observer/evidence/advisory_validation_replay.json), [inference comparison](https://github.com/ESW-M26/esw-m26-40_callkom/blob/81ee1d916ce6ac9fab6177b7c5e552f10779d4ca/Code/video_observer/evidence/validation_summary.json)

### MedGemma original versus step-16 adapter

The expanded public set contained 100 observed pairs from 49 BIDMC records and 51 VitalDB cases. Masking one value in each produced 100 additional missing-reading cases. Both model conditions saw the same 200 inputs. The missing variants are paired with their originals and are correlated.

| Evaluation | Original | Step-16 LoRA |
| --- | --- | --- |
| Eight observed pairs in the initial structured-note check | 8/8 passed all targeted checks | 8/8 passed |
| Two initial masked structured notes | 0/2 passed all checks | 0/2 passed |
| Expanded readback, 100 paired inputs, numeric fields preserved | 100/100 | 100/100 |
| Same paired inputs, exact unit/reference parser | 44/100 | 50/100 |
| Same paired inputs, unit whitespace stripped during audit | 100/100 | 100/100 |
| 100 masked readback inputs, missing field correctly null | 0/100 | 0/100 |
| Two targeted full-note regressions with clearer missing guidance | 0/2 passed all checks | 2/2 passed |

The exact-unit failures on paired readback were explained by a trailing space in `% ` in 56 original and 50 adapter replies. The normalization row was recomputed from saved outputs for this handoff and changes only the unit whitespace rule. The missing-field failures persist independently of that formatting issue. The two corrected full-note examples are a narrow regression check; the full 200-input set has not been rerun with that guidance. Training more was deferred while the prompt, parser, and evidence contract were tested. [Machine-readable MedGemma aggregates](verification/MEDGEMMA_PILOT_20261130.json)

### Live checks and software checks

A real dashboard question attached a fresh Control D snapshot. MedGemma returned both numbers correctly in 26.3 seconds. A separate fresh synthetic-window review passed in 35.8 seconds. An expired 16-second snapshot was blocked before inference. A missing-SpO₂ synthetic note passed in 39.8 seconds. These timings depend on service warmth, prompt, and output length.

Hardware checks observed TMP117 readings around 28.11–28.18 °C over RFCOMM, and a later live dashboard check showed 27.04 °C. These are sensor-location readings. ECG samples and lead-off status were received; waveform quality remains unevaluated. A user cough produced a fresh YAMNet flag. The camera supplied a live JPEG and a ready tracked full-body pose. Whisper Small's repeated test phrase was confirmed by the user.

Software suites passed at different checkpoints. A recent Jetson run passed 42 review/adapter checks and 66 receiver checks. Subsequent oximeter-ordering work passed 68 receiver and five collector checks in a separate Jetson test copy. Twelve voice checks supported the Small-model selection. These overlapping test suites are engineering evidence with different source snapshots. Preserve their individual labels when quoting counts. [Chronological implementation log](../JETSON_IMPLEMENTATION_STATUS.md)

## 5. Integration decisions and contributions

The contribution we can defend is the construction and evaluation of an evidence-aware edge pipeline. Several choices made that integration more reliable.

1. A single microphone stream serves playback, Whisper, and YAMNet. Capture is independent of language-model latency.
2. The camera has one owning process. The dashboard consumes its preview and structured findings, avoiding competing camera readers.
3. ESP32 PING/PONG/OFFSET synchronization maps device data into Unix time. Five-second windows align on epoch boundaries, with a three-second arrival grace. This is engineering time alignment; physical cross-sensor timing precision and oximeter internal averaging delay remain unmeasured.
4. Missing, invalid, stale, disconnected, and unknown observations remain explicit. Lead-off, invalid pose, and expired measurements retain their meaning through display and review.
5. A chat question captures its sensor context at Send time. A later reply retains that observation time, and prior conversation values cannot supply a current reading after disconnect.
6. The language-model output is checked for numeric support and unsupported claims. A rejected review can show a deterministic sensor summary with rejection status. Detector findings remain visible independently of MedGemma.
7. A bounded scheduler allows one active job and one replaceable pending window. Queued work expires and is dropped after detected acquisition faults. Review input, audit, provenance, and output are kept together.
8. Separate model/dataset experiments expose tradeoffs. We retained the weaker outcomes, confusions, abstentions, and missing-value failures when selecting the next implementation.

These are implemented project features and research directions. Establishing novelty against the literature requires a separate prior-art comparison.

## 6. Problems encountered and fixes

| Observed problem | What the evidence showed | Resolution and remaining check |
| --- | --- | --- |
| Microphone overflow or timestamp overlap | Audio stopped or became stale | Reopen the preview input and clear stale data; sustained acquisition still needs profiling |
| All USB sensors and Bluetooth disappeared | Kernel logged `xHCI host controller not responding` and `HC died` | User reboot restored USB; underlying power/driver trigger remains unresolved |
| Camera preview dark or stalled | V4L2 frame timeouts or very dark delivered frames | Reconnected/restarted the observer and set brightness to 152 with auto exposure; verify again after hardware changes |
| Temperature missing despite fresh ESP32 packets | ESP32 reported no I²C response at `0x48` | Tested expanded address detection, checked power/wiring, and later verified three valid events; exact physical root cause was not established |
| Whisper Tiny gave a poor transcript | Live repeated phrase failed | Prefer installed Small English; user confirmed the corrected phrase |
| Model echoed sensor JSON or unsupported values | Real replies violated presentation/grounding checks | Constrain reply shape, check support, bound output, and preserve rejected evidence |
| Old packets disrupted recording windows | Replayed backward progress and late TMP117 failures | Monotonic stream progress, closed-window protection, and preserved open packet tail; isolated tests passed |
| Silent stream held windows in memory | Replayed a stalled enabled input | Bound lag to ten seconds beyond the three-second grace; isolated tests passed |
| Queued review survived a source fault | Slow-model/dash-fault replay | Drop pending work and recover with new windows; isolated tests passed |
| One-off review accepted an old window | Expired-snapshot regression | Check whole-window age at selection and before inference; isolated tests passed |
| Reordered/future oximeter events affected fresh data | Three deterministic ordering failures | Reject obsolete/future measurement events before state changes; isolated tests passed |

The later recorder, scheduler, and oximeter patches were tested in isolated Jetson copies. They require a deliberate deployment check. The live voice and score-display changes were applied to the integration folder. See the runbook's source-status table before copying files.

## 7. Work remaining against the original brief

Reliable acquisition, a shared dashboard, local model review, voice interaction, and detector-to-chat context have been demonstrated. Sustained all-sensor acceptance, independently labelled microphone evaluation, completed video holdout, LoRA missingness regression at scale, thermal/energy profiling, and clinical assessment remain open.

| Original research pilot | Completed foundation | Experiment still required |
| --- | --- | --- |
| Event-triggered LLM cascade | Local detectors and asynchronous review interface | Compare fixed interval, threshold trigger, and proposed cascade using episode recall, delay, calls and energy |
| SecondLook | Targeted output checks and bounded correction behavior | Compare single pass, blind retry, feedback retry, and targeted new evidence |
| Streaming reuse with expiry | Explicit freshness and historical result state | Establish backend cache support and compare recomputation, supported prefix reuse, and expiry |
| Observability-aware diagnosis | Packet age, lead-off, pose quality, USB logs and fault state | Label fault scenarios and measure diagnosis time, error and unknown-cause abstention |
| Event-preserving overload | Bounded active/pending worker | Compare FIFO, latest-only, and event retention under controlled overload |

Temperature site validation and ECG processing are separate tasks. Chat currently attaches pulse/SpO₂ and detector state. Presence of a temperature card or ECG trace does not establish that the medical adapter interprets those signals.

## 8. Presentation wording and evidence boundaries

A supported project statement is “We built a local Jetson pipeline combining sensor acquisition, cough and fall observations, editable speech input, and an evidence-grounded medical language assistant. We compared small model adaptations and evaluated the system through public-data replays, software fault tests, and live component checks.”

Describe the model choice as a research-informed fit to hardware and task constraints. Include the comparison numbers and their limitations alongside it. The current evidence supports a prototype and targeted reporting behavior. Claims of hospital-grade deployment, perfect accuracy, fully trained multimodal MedGemma, or completed five-pilot validation require additional evidence.

AI assistance was used through Codex for code work, debugging, literature lookup, test execution, and drafting this handoff. User prompts included building five-second summaries, integrating detector findings with MedGemma, testing missing readings, and documenting the work for a teammate and final presentation. Code, logs, saved results, and hardware observations were checked where available. A public chat permalink was unavailable during this handoff.

## 9. Viva questions

**Why is there an ESP32 as well as a Jetson?** The ESP32 samples the wired ECG and temperature sensors and receives the oximeter data. It sends timestamped packets over Bluetooth Classic. The Jetson handles display, storage, and inference.

**How does the team prevent an old value from appearing current?** The receiver checks timestamps, device validity and connection state. Chat attaches the snapshot from the moment the user presses Send. The ECG preview uses the ECG clock and clears its buffer on electrode lead-off, so other vitals traffic cannot refresh it.

**Why does the model fit on the 8 GB board?** The project uses a pre-quantized 2.49 GB Q4_K_M GGUF. The dashboard requests eight GPU layers and a 4,096-token context after automatic GPU placement ran out of memory. The CPU computes the remaining layers. The board shares RAM between the CPU and GPU.

**What improved with LoRA?** Both model variants copied the numbers correctly on all 100 complete readback cases, and neither returned the required null on any of the 100 masked cases in the expanded test. The two targeted missing-note examples improved with explicit prompt guidance in a small regression check. The live system still serves the quantized base. See the [next model experiment](MODEL_IMPROVEMENT.md).

**What would establish reliable performance?** A held-out cough evaluation using the actual microphone, a complete held-out fall replay, and a paired hardware test that follows a fall advisory through to the Android phone. Report false alerts, missed events and time to delivery.
