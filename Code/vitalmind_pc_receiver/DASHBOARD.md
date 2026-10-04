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

Live mode records original packets and five-second windows under `captures`. Ctrl+C stops the service and flushes pending windows. The browser polls every 200 ms; WebSocket delivery, browser recording controls, reconnect, inference, and replay are future steps. Sensor failures are shown in the dashboard and stop acquisition. Re-launch to reconnect.

Display buffers are bounded; audio previews are subsampled independently of full-resolution recordings. Temperature converts valid DS18B20 raw counts to Celsius by dividing by 16. Missing or stale temperatures display a dash. HR and SpO2 are unavailable until estimation is implemented. ECG is disabled by default in firmware. PPG/ECG/audio plots show raw counts, with automatic scaling.

## AI assistance
Codex assisted with the optional live receiver hooks, dashboard server, browser page, and verification. User prompts: “lets implement one by one”, following the request for a Jetson Orin Nano dashboard receiving ESP32 data through Bluetooth. Hardware behavior remains to be verified on Jetson.
