# VitalMind demos

## Recorded ECG replay

The dashboard rendered 2.4 seconds from MIT-BIH Arrhythmia Database record 100, lead MLII. The preview reduced 864 recorded samples to 299 plotted points and preserved the original extrema and time span. The source recording was sampled at 360 Hz. The live ESP32 acquisition uses 500 samples per second, and the display reduction happens in the browser.

![VitalMind dashboard ECG panel showing three peaks in a recorded MLII trace](ecg-replay.png)

Source data from Moody and Mark, [MIT-BIH Arrhythmia Database v1.0.0](https://doi.org/10.13026/C2F305), PhysioNet. [Record 100 metadata](https://physionet.org/content/mitdb/1.0.0/100.hea). This screenshot shows a replay. The Jetson receiver's lead-off and reconnect behavior was checked separately using synthetic packets.

## Run the laptop demo

From the repository root, use Python with the [receiver requirements](../Code/vitalmind_pc_receiver/requirements.txt) installed.

```bash
python3 Code/vitalmind_pc_receiver/dashboard_server.py --demo --host 127.0.0.1 --port 8000
```

Open [the local dashboard](http://127.0.0.1:8000/) to see simulated pulse, SpO₂, temperature, audio, and camera activity. The page labels the data as simulated.

For a hardware demo, follow the [Jetson runbook](../Resources/jetson_handoff/START_CURRENT_SETUP.md). Check for fresh sensor values, send a question, and use a labelled prerecorded clip to exercise the fall advisory. Verify Android notification delivery on the paired phone. [Android setup](../Code/android_vitalmind_alerts/README.md)
