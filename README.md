# VitalMind

**Team 40 · CallKom · ESW**

VitalMind is a bedside monitoring prototype that brings device-reported pulse and oxygen saturation, temperature, ECG, and room observations into one local dashboard. A Jetson Orin Nano handles acquisition and inference. The Android client displays patient status and can receive fall advisories through a ward gateway.

```mermaid
flowchart LR
    S[Oximeter, TMP117 and AD8232] --> E[ESP32 biosignal node]
    E -->|Bluetooth SPP| J[Jetson dashboard receiver]
    M[USB microphone] --> A[Whisper transcription and YAMNet cough flags]
    V[USB camera] --> F[Pose tracker and fall classifier]
    A --> J
    F --> J
    J -->|Question and timestamped observations| L[Local MedGemma]
    L -->|Checked reply| J
    J --> G[Authenticated ward gateway]
    G --> P[Android patient status and alerts]
```

## Evaluation evidence

| Component | Marks | Where to look |
| --- | ---: | --- |
| Problem Statement, Methodology & System Design | 5 | [System design and model decisions](Resources/FINAL_IMPLEMENTATION_AND_RESEARCH.md#1-what-we-built) |
| IoT Framework & Hardware Implementation | 10 | [Firmware, wiring, and packet formats](Code/README.md), [Control D integration](Code/CONTROL_D_MIGRATION.md), [Android gateway source](Code/android_vitalmind_alerts/) |
| Deployment, Data Collection & Analysis | 10 | [Jetson startup and checks](Resources/jetson_handoff/START_CURRENT_SETUP.md), [datasets](Resources/FINAL_IMPLEMENTATION_AND_RESEARCH.md#3-datasets-and-their-roles), [measured results](Resources/FINAL_IMPLEMENTATION_AND_RESEARCH.md#4-results-to-use-in-the-presentation), [demo evidence](Demos/) |
| Question & Answers | 5 | [Viva questions](Resources/FINAL_IMPLEMENTATION_AND_RESEARCH.md#9-viva-questions) |
| Presentation & Technical Understanding | 5 | [Final presentation PDF](Presentation/VitalMind_Final_Presentation.pdf) |
| GitHub Submission & Documentation | 5 | [Source map and startup](#start-here), [references and AI disclosure](Resources/) |
| **Total** | **40** | |

## Start here

- **Jetson with hardware:** use the [provisioned Jetson runbook](Resources/jetson_handoff/START_CURRENT_SETUP.md) to identify the active source, check sensors, and start the local models. Follow the [Android guide](Code/android_vitalmind_alerts/README.md) for the authenticated browser dashboard and phone client.
- **Laptop without hardware:** run the [simulated dashboard](Demos/README.md#run-the-laptop-demo).
- **Source layout:** [Code](Code/) holds firmware, receiver code, Android source, and training tools. [Deployment](Deployment/jetson/) holds the exported Jetson integration. [Resources](Resources/) contains reproducibility notes and aggregate results.

## Selected results

- The selected YAMNet rules achieved **83.9% precision and 79.7% recall** on the 238-clip ROAR development comparison. Precision fell to **36.8%** on the cough-sparse ESC-50 test. [Audio results](Resources/verification/AUDIO_PRECISION_20261120.json)
- The fall observer issued advisories for **8 of 9** adjudicable falls, with **one false advisory** across 17 development recordings and a **0.84-second median** delay for matched advisories. The independent holdout was incomplete. [Video results](Resources/FINAL_IMPLEMENTATION_AND_RESEARCH.md#video-evolution-and-current-policy)
- In the MedGemma readback experiment, the base and LoRA variants each copied both values in **100 of 100** complete cases. Both scored **0 of 100** on returning the correct null for the deliberately masked value. The live Jetson uses the quantized base, and the score change caused by quantization on this task remains unmeasured. [MedGemma results](Resources/verification/MEDGEMMA_PILOT_20261130.json) · [Next model experiment](Resources/MODEL_IMPROVEMENT.md)

These are prototype engineering results from software checks, hardware observations, and replay datasets. Clinical validation and a live fall notification on a paired Android phone remain open.

## AI assistance

The team used Codex for code, debugging, test execution, literature lookup, and documentation. Prompt examples and affected artifacts are recorded in the [research report](Resources/FINAL_IMPLEMENTATION_AND_RESEARCH.md).
