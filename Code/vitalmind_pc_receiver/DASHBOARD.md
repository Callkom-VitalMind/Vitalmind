# VitalMind dashboard — step 1

From `Code/vitalmind_pc_receiver`:

```sh
python dashboard_server.py --demo
```

Open http://127.0.0.1:8000. Demo mode is simulated, requires only Python 3.10+, and does not record.

For hardware, install `requirements.txt`, pair both ESP32 devices and configure their Linux RFCOMM serial devices first:

```sh
python dashboard_server.py --audio-port /dev/rfcomm0 --vitals-port /dev/rfcomm1 --host 0.0.0.0
```

Open http://JETSON_IP:8000 from the same trusted local network. This prototype has no authentication; keep it on the trusted network. Confirm device paths match your pairing. Provide only one port to test one node.

Live mode previews in memory by default. Add `--record` to save original packets, five-second windows, and `audio_continuous.wav` under `captures`. Ctrl+C stops the service and closes recordings. The browser polls every 500 ms; WebSocket delivery, browser recording controls, automatic receiver reconnect, model inference, and replay are future steps. Sensor failures are shown in the dashboard and stop acquisition. Re-launch to reconnect.

Display buffers are bounded; audio waveforms are subsampled independently of playback and full-resolution recordings. Audio preview, default WAV exports, and `audio_continuous.wav` join received samples consecutively without timestamp-derived silence. Original timestamps and packets remain available; this does not repair acquisition gaps. The TMP117 temperature card converts signed raw counts to Celsius by dividing by 128, with no added offset. The legacy two-channel DS18B20 decoder retains its existing offsets for older packets. Missing or stale temperatures display a dash. The Control D panel displays device-reported pulse rate and SpO2 directly. Invalid/disconnected readings and readings aged three seconds or more display dashes. No raw PPG or host oximeter estimator remains. Temperature/ECG packets do not refresh reading age. ECG is enabled by default in firmware on GPIO32, with lead-off inputs GPIO34/35; ECG and audio plots retain raw counts with automatic scaling.

## AI assistance
Codex assisted with the optional live receiver hooks, dashboard server, browser page, and verification. User prompts: “lets implement one by one”, following the request for a Jetson Orin Nano dashboard receiving ESP32 data through Bluetooth. Hardware behavior remains to be verified on Jetson.

### Optional camera person detection (workspace prototype)

Use a Python environment with OpenCV 4.x and its HOG people detector.
From this directory, add `--camera 0 --camera-people` to the normal dashboard
command. The capture worker and preview use one camera handle. A second worker
samples the newest JPEG at most once per second, downscales to fit 640×480 and
runs the pretrained OpenCV HOG + linear SVM full-body detector. It keeps one
result. The source timestamp is the Jetson host time immediately after capture.
Missing, failed or expired frames give no current detection count. A count of
zero means the detector returned no boxes in that sample. Seated subjects,
occlusion and close-ups need separate evaluation.

On a laptop, run `python camera_analysis.py clip.mp4` with a constant-frame-rate
video to print timestamped JSON lines. Replay time is relative to the clip start.
The dashboard exposes live results under `/api/live → camera.analysis`.
AI-v1 accepts camera capture metadata only. A future adapter should join each
sample to the corresponding five-second interval, evaluate detector performance
on representative footage and version the evidence contract before sending
visual observations to MedGemma. Keep image-based or clinical interpretation
outside this detector's scope.
