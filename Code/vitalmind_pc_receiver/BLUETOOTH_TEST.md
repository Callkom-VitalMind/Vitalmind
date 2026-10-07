# Bluetooth test: PPG + two temperatures

Firmware: `VitalMind_Biosignal_Node.ino` now sets `VITALMIND_DIRECT_SENSOR_TEST` to 0. Set it to 1 to return to the standalone USB test. ECG stays disabled.

Upload with the USB serial port selected. Open Serial Monitor at 115200, reset, and confirm Bluetooth and sensor startup. The device is named `VitalMind-Vitals`. Packets start only after a receiver completes the PING/PONG/OFFSET clock handshake; pairing alone does not start streaming.

Pair the ESP32 in Windows Bluetooth settings. Find its outgoing Bluetooth serial port (not the USB upload port) in Bluetooth COM-port settings or Device Manager. If Windows exposes no outgoing port, add an outgoing Bluetooth COM port for the device's serial service.

From `Code/vitalmind_pc_receiver`, use Python 3.10+:

```powershell
python -m pip install -r requirements.txt
python -m serial.tools.list_ports
python receive_vitalmind.py --vitals-only --vitals-port COM8 --debug
```

Replace COM8 with your outgoing Bluetooth port. Expect a synchronization message, increasing packet numbers, nonempty red/IR PPG arrays, and raw skin/ambient values. The dashboard uses skin Celsius = raw / 16 + 0.25 and ambient Celsius = raw / 16 + 0.50. HR and SpO2 remain null in the raw firmware stream; the dashboard estimates them from recent red/IR PPG pulses.

Stop the terminal receiver with Ctrl+C before starting the dashboard; only one application may own the Bluetooth port:

```powershell
python dashboard_server.py --vitals-port COM8
```

Open http://127.0.0.1:8000. The dashboard itself starts the receiver and records data. Do not run `receive_vitalmind.py` separately alongside it. Temperature cards should update; the PPG panel shows estimated HR and SpO2 after at least four seconds of usable pulses. Weak or stale PPG displays dashes. SpO2 requires reference calibration; audio and ECG remain absent.

For Jetson later, pair/configure the RFCOMM device, replace COM8 with its actual `/dev/rfcommN` path, and add `--host 0.0.0.0` to serve the dashboard on the trusted local network. Jetson hardware testing is pending.

If synchronization fails: confirm outgoing Bluetooth port, close other programs using that port, reset the board, and retry. If PPG initialization fails, resolve its wiring before streaming. Stop immediately if abnormal heating returns.

AI assistance: Codex enabled the existing Bluetooth firmware path, added startup diagnostics, and documented integration in response to “all three are working now we have to do the bluetooth integration part”. End-to-end hardware verification remains pending.
