# VitalMind

**ESW · Team 40 · CallKom**

Manual bedside checks leave gaps between rounds. We built VitalMind to see whether a single local system could show what happened between those checks. It brings pulse, oxygen saturation (SpO₂), temperature, ECG, and possible cough or fall events together on a Jetson dashboard. The Android client displays patient status through a ward gateway. Live fall notification delivery to a paired phone still needs verification.

## Start here

| I want to… | Open |
| --- | --- |
| Review the project | [Final presentation](Presentation/VitalMind_Final_Presentation.pptx) · [Final presentation video](https://drive.google.com/drive/folders/1GUDY2YvIcrAMB8DCvN7j4SV7k-i6ZHCP) · [Design, models, and datasets](Resources/FINAL_IMPLEMENTATION_AND_RESEARCH.md) |
| See the dashboard without hardware | [Laptop demo](Demos/README.md#run-the-laptop-demo) · [Recorded ECG replay](Demos/README.md#recorded-ecg-replay) |
| Run the hardware demo | [Provisioned Jetson startup and checks](Resources/jetson_handoff/START_CURRENT_SETUP.md) · [Android and ward gateway setup](Code/android_vitalmind_alerts/README.md) |

## IoT framework and hardware

```mermaid
flowchart TD
    O[Control D pulse oximeter] -->|BLE| E[ESP32 biosignal node]
    T[TMP117 temperature] -->|I2C| E
    H[AD8232 ECG] -->|Analog and lead-off signals| E
    E -->|Bluetooth Classic SPP| J[Jetson Orin Nano]
    M[USB microphone] -->|USB| J
    V[Brio 100 camera] -->|USB| J
    J --> D[Local dashboard]
    J --> G[Ward gateway]
    G -->|HTTPS| P[Android client]
```

| Input | What the prototype collects |
| --- | --- |
| Control D pulse oximeter | Device-reported pulse and SpO₂, forwarded up to once per second |
| TMP117 | Contact temperature at the sensor location, sampled at 1 Hz |
| AD8232 | Raw ECG samples at 500 samples/s and electrode lead-off status |
| USB microphone | Mono audio at 44.1 kHz in the tested setup. Whisper transcribes speech, and YAMNet flags possible coughs. |
| Logitech Brio 100 | About 10–15 preview frames/s in one live check. The fall observer evaluates pose about four times per second. |

The original ESP32 supports both BLE and Bluetooth Classic. The Jetson receiver synchronizes the ESP32 clock, groups data into five-second windows, and tracks whether readings are fresh. The 8 GB Orin Nano also runs the audio and camera models and serves quantized MedGemma locally through Ollama. MedGemma receives an editable transcript and timestamped observations. See the [hardware and firmware guide](Code/README.md) and the [model design notes](Resources/FINAL_IMPLEMENTATION_AND_RESEARCH.md#2-why-these-models-fit-the-project).

## Deployment and results

On the Jetson, we observed fresh vitals, ECG packets with lead-off status, a live camera feed, and a cough flag. In one end-to-end dashboard check, MedGemma preserved both pulse and SpO₂ from the attached snapshot and replied in 26.3 seconds. Receiver preview keeps data in memory. Recording mode saves original vitals packets and timestamped windows for analysis. [Live checks](Resources/FINAL_IMPLEMENTATION_AND_RESEARCH.md#live-checks-and-software-checks) · [Recording format](Code/CONTROL_D_MIGRATION.md#storage)

| Evaluation | What we observed |
| --- | --- |
| Cough detection | The selected YAMNet rules reached 83.9% precision and 79.7% recall on the 238-clip ROAR development comparison. Precision fell to 36.8% on the cough-sparse ESC-50 test. [Audio results](Resources/verification/AUDIO_PRECISION_20261120.json) |
| Fall advisories | The observer flagged 8 of 9 adjudicable falls across 17 development recordings, with one false advisory and a 0.84 s median delay for matched advisories. The independent holdout was incomplete. [Video results](Resources/FINAL_IMPLEMENTATION_AND_RESEARCH.md#video-evolution-and-current-policy) |
| MedGemma readback | The base and LoRA variants each preserved both values in all 100 complete cases. Both missed the required `null` in all 100 masked cases. The deployed Jetson uses the original quantized model. [MedGemma results](Resources/verification/MEDGEMMA_PILOT_20261130.json) |

The results come from development replays, software checks, and limited live hardware checks. Clinical validation remains open.

## Repository map

| Path | Contents |
| --- | --- |
| [`Code/vitalmind_esp32/`](Code/vitalmind_esp32/) · [`platformio.ini`](platformio.ini) | ESP32 firmware, decoder tests, and the biosignal board build configuration |
| [`Code/vitalmind_pc_receiver/`](Code/vitalmind_pc_receiver/) | Python receiver, dashboard, capture utilities, and tests |
| [`Code/android_vitalmind_alerts/`](Code/android_vitalmind_alerts/) | Android client, ward gateway, authenticated browser dashboard, and gateway tests |
| [`Code/audio_training/`](Code/audio_training/) · [`Code/video_training/`](Code/video_training/) · [`Code/medgemma_training/`](Code/medgemma_training/) | Model experiments and training scripts |
| [`Deployment/jetson/`](Deployment/jetson/) | Exported Jetson snapshot with voice, review, and model tooling. The current demo uses a separately provisioned integration. |
| [`Resources/`](Resources/) · [`Resources/verification/`](Resources/verification/) | Research notes, startup and handoff documentation, and machine-readable results |
| [`Demos/`](Demos/) · [`Presentation/`](Presentation/) | Demo instructions, replay evidence, and evaluation slides |

## AI assistance

We used Codex for code, debugging, tests, literature lookup, and documentation. Example requests included building five-second summaries, attaching detector findings to MedGemma questions, and testing missing readings. [Project research record](Resources/FINAL_IMPLEMENTATION_AND_RESEARCH.md#8-presentation-wording-and-evidence-boundaries)
