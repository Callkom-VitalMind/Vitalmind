> USB microphone update: for the current Jetson + mini USB mic setup, follow [USB_MICROPHONE.md](USB_MICROPHONE.md). Audio Bluetooth ports below are legacy ESP32-only instructions. Vitals still use Bluetooth.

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

Display buffers are bounded; audio waveforms are subsampled independently of playback and full-resolution recordings. Audio preview, default WAV exports, and `audio_continuous.wav` join received samples consecutively without timestamp-derived silence. Original timestamps and packets remain available; this does not repair acquisition gaps. Temperature converts valid DS18B20 raw counts to Celsius by dividing by 16, then adds +0.25 °C for skin and +0.50 °C for ambient. Missing or stale temperatures display a dash. The Control D panel displays device-reported pulse rate and SpO2 directly. Invalid/disconnected readings and readings aged three seconds or more display dashes. No raw PPG or host oximeter estimator remains. Temperature/ECG packets do not refresh reading age. ECG is disabled by default in firmware; ECG and audio plots retain raw counts with automatic scaling.

## AI assistance
Codex assisted with the optional live receiver hooks, dashboard server, browser page, and verification. User prompts: “lets implement one by one”, following the request for a Jetson Orin Nano dashboard receiving ESP32 data through Bluetooth. Hardware behavior remains to be verified on Jetson.
