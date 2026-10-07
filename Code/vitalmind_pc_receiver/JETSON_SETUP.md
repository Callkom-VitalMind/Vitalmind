# VitalMind Jetson mid-evaluation bundle

This package receives the existing VitalMind ESP32 streams on Jetson, performs lightweight audio preparation, and serves a local browser dashboard. It includes estimated HR and SpO2 from raw red/IR PPG, raw ECG plots (when present), calibrated temperatures in Celsius, microphone waveforms, playback of the latest up to five seconds, a USB camera preview, actual acquisition rates, timestamps, sequence gaps, and stale/error indicators. These dashboard PPG estimates use signal processing, not a trained model, and SpO2 requires reference calibration. Dashboard mode includes no transcription or video recording.

The host code expects the existing VitalMind PING/PONG synchronization protocol, AUD2 binary stereo int24 audio packets, and newline-delimited vitals JSON. The updated audio sketch resets clock synchronization on Bluetooth connection changes; re-upload it to use the reconnect fix. Its pins and binary protocol are unchanged. A USB serial monitor showing readings alone does not prove that Bluetooth packets match this protocol.

## 1. Copy and extract

On your Fedora laptop (a new terminal, not inside Jetson SSH):

```bash
scp ~/Downloads/VitalMind_Jetson_MidEval.zip sarcs@10.99.3.206:/home/sarcs/callkom/
```

On Jetson, first stop any old receiver/dashboard and `webcam_preview.py` with Ctrl+C in their terminals. Stop the Fedora Bluetooth receiver too so it releases the ESP32. Keep the ESP32s powered.

```bash
sudo apt update
sudo apt install -y unzip
cd ~/callkom
unzip -o VitalMind_Jetson_MidEval.zip
cd VitalMind_Jetson_MidEval
bash setup_jetson.sh
source .venv/bin/activate
```

This creates a separate folder inside `callkom`, preserving your other project files. The setup uses Ubuntu's system Python/OpenCV with a virtual environment and small Python dependencies. It targets your Jetson Ubuntu 22.04 setup. Internet is needed for package installation; the dashboard then runs locally without internet. Do not copy a Fedora virtual environment to Jetson.

## 2. Pair the vitals ESP32

Check that Jetson has a Bluetooth adapter:

```bash
bluetoothctl list
rfkill list bluetooth
sudo rfkill unblock bluetooth
sudo systemctl start bluetooth
bluetoothctl
```

Inside the `bluetoothctl` prompt, enter one line at a time:

```text
power on
agent off
agent NoInputNoOutput
default-agent
scan on
```

Wait until `7C:9E:BD:F9:97:3A` appears. Then:

```text
scan off
pair 7C:9E:BD:F9:97:3A
trust 7C:9E:BD:F9:97:3A
quit
```

If it is already paired/trusted, proceed. If there is no controller, you need an enabled compatible Bluetooth adapter; this package cannot create one. A stale bond may require `bluetoothctl remove 7C:9E:BD:F9:97:3A`, then pairing again. Only do that when pairing fails. Firmware must support the same pairing mode; if firmware bonds are stale, clear them with the firmware's existing reset procedure. Do not disable authentication globally.

Create the port and grant your user access:

```bash
sudo rfcomm release 0
sudo rfcomm bind 0 7C:9E:BD:F9:97:3A 1
sudo setfacl -m "u:$(id -un):rw" /dev/rfcomm0
ls -l /dev/rfcomm0
```

`Can't release device: No such device` is harmless when there was no prior binding. Use `bind`; opening the port in Python starts the connection. Do not also run `rfcomm connect`, a second receiver, or a separate port test while the dashboard is running. Repeat bind/ACL steps after reboot or recreation of the device.

## 3. Find the USB camera

```bash
v4l2-ctl --list-devices
ls -l /dev/video*
```

Use the capture device listed for your USB webcam, commonly `/dev/video0`. A webcam may expose multiple nodes; a metadata-only node will not work. If needed, check capabilities:

```bash
v4l2-ctl -d /dev/video0 --all
v4l2-ctl -d /dev/video0 --list-formats-ext
```

If your account cannot open the selected camera:

```bash
sudo setfacl -m "u:$(id -un):rw" /dev/video0
```

Replace `/dev/video0` in every command if your camera uses another capture node. This preview supports USB V4L2 cameras; a CSI camera requires a different capture pipeline. The old camera preview must be stopped because it can hold the same device open.

## 4. Run vitals and camera first

```bash
cd ~/callkom/Code/vitalmind_pc_receiver
source .venv/bin/activate
python dashboard_server.py --vitals-port /dev/rfcomm0 --camera /dev/video0 --debug
```

Keep this terminal running. Clock synchronization can take several seconds before readings start. Audio remains disabled until the audio ESP32 is added. If you have no camera connected yet, omit `--camera /dev/video0`.

On Fedora, open a second local terminal and leave this tunnel running:

```bash
ssh -N -L 8000:127.0.0.1:8000 sarcs@10.99.3.206
```

Open **http://127.0.0.1:8000** in your Fedora browser. If you already have this tunnel, reuse it. `localhost` without a tunnel on Fedora refers to Fedora, not Jetson. The default server listens only on Jetson localhost.

## 5. Add the audio ESP32

Stop the dashboard with Ctrl+C before adding/rebinding a serial device. On Jetson:

```bash
bluetoothctl
```

Inside that prompt:

```text
power on
agent off
agent NoInputNoOutput
default-agent
scan on
```

Find `VitalMind-Audio`. Its actual MAC address is not known in this package. Write it down; the audio and vitals ESP32 addresses must be different. Replace `AA:BB:CC:DD:EE:FF` below with the discovered audio MAC, then enter:

```text
scan off
pair AA:BB:CC:DD:EE:FF
trust AA:BB:CC:DD:EE:FF
quit
```

Back in the Jetson shell, enter its actual address when prompted:

```bash
read -r -p "Audio ESP32 MAC address: " AUDIO_MAC
sudo rfcomm release 1
sudo rfcomm bind 1 "$AUDIO_MAC" 1
sudo setfacl -m "u:$(id -un):rw" /dev/rfcomm1
```

An absent device on `release 1` is harmless. Channel 1 assumes the current ESP32 Serial Bluetooth service; do not guess other channels if the service differs. The audio firmware must send the VitalMind AUD2 protocol, not plain text or USB-only audio.

Run all streams:

```bash
cd ~/callkom/VitalMind_Jetson_MidEval
source .venv/bin/activate
python dashboard_server.py --vitals-port /dev/rfcomm0 --audio-port /dev/rfcomm1 --camera /dev/video0 --debug
```

Reuse the SSH tunnel and refresh the dashboard. Speak near the microphone. Select Stereo/Left/Right/Mix, click **Load latest clip**, then press **Play** in the audio controls. A browser does not automatically play microphone audio. If a microphone channel is unused, select the working channel. If quiet, enable **Boost preview volume** and load a new clip; this also boosts noise.

## 6. What processing does now

Jetson decodes signed int24 audio, keeps a bounded five-second buffer, joins received samples consecutively without timestamp-derived silence, removes DC offset, and converts it to PCM16 WAV for browser playback. WAV preparation happens on demand in memory. It does not clean noise, recognize speech, diagnose conditions, or reconstruct lost samples. Raw recordings are unchanged by preview volume boosting.

The camera captures at a requested 640x480 and 10 FPS by default. The browser requests the newest frame at up to 5 FPS. Actual FPS and camera read failures appear on the dashboard; requested settings depend on camera support. There is no accumulating video buffer or saved video. Camera timestamps are taken after frame reads on Jetson, so frame-accurate audio/video synchronization is not measured.

The dashboard distinguishes configured sample rates from received rates over a recent window. Sequence gaps indicate missing packet numbers, not every possible corruption/drop. Host-minus-sample age is a timing estimate, not a calibrated one-way network latency measurement. The dashboard estimates HR from pulse intervals and SpO2 from the ratio of red/IR AC-to-DC components. It needs at least four seconds of usable PPG; weak, interrupted, irregular, or stale signals display dashes. Missing ECG reflects firmware data. Temperature offsets are +0.25 °C for skin and +0.50 °C for ambient, applied after raw / 16 conversion.

## 7. Optional recording (uses disk)

Default preview mode saves no sensor recordings. To deliberately record, stop the dashboard and run:

```bash
python dashboard_server.py --vitals-port /dev/rfcomm0 --audio-port /dev/rfcomm1 --camera /dev/video0 --record --debug
```

Files are saved under `captures/session_*/` (raw audio packets/index, vitals JSON, five-second NPZ windows and metadata, plus consecutive stereo PCM16 `audio_continuous.wav`). Camera video is still not saved. Raw stereo int24 at 16 kHz is about 5.8 MB/minute before indexes and additional window storage. Watch available space and stop with Ctrl+C:

```bash
df -h .
du -sh captures
```

After stopping, export the most recent recording's audio to WAV:

```bash
SESSION=$(find captures -maxdepth 1 -type d -name 'session_*' | sort | tail -n 1)
python export_audio_wav.py "$SESSION" --output wav --channel left --normalize
```

This produces additional WAV/JSON files and uses more disk. Exports join received samples consecutively by default; add `--preserve-gaps` only when you deliberately want timestamp-derived silence. For the whole continuous recording, use `audio_continuous.wav` in the session directory. Continuous playback does not reconstruct missing captured samples or prove accurate acquisition timestamps. Choose `stereo`, `left`, `right`, or `mix` as appropriate. Keep recordings only as long as needed for evaluation.

## 8. Demo, recovery, and shutdown

Software-only smoke test (all data including the camera is visibly simulated):

```bash
python dashboard_server.py --demo
```

Use the same tunnel/browser URL. Stop it with Ctrl+C before running real sensors. Do not present demo data as real acquisition.

If a serial worker fails, an error appears on the page and acquisition stops; HTTP remains available so you can see the error. Automatic reconnection is not included. Stop with Ctrl+C, fix power/pairing/port ownership, then relaunch. Do not trust stale values. For a busy serial port:

```bash
sudo fuser -v /dev/rfcomm0 /dev/rfcomm1
```

Stop the identified old receiver in its own terminal. For protocol/no-PONG errors, verify device identity, firmware protocol and that the Fedora laptop is disconnected. Rebind only after stopping the dashboard. A camera error is shown without substituting a simulated feed; check device path, permissions and other camera programs.

To lower preview load:

```bash
python dashboard_server.py --vitals-port /dev/rfcomm0 --audio-port /dev/rfcomm1 --camera /dev/video0 --camera-width 320 --camera-height 240 --camera-fps 5
```

To finish, Ctrl+C the Jetson dashboard and the Fedora tunnel. Optional port cleanup:

```bash
sudo rfcomm release 0
sudo rfcomm release 1
```

## Included files and validation

Only runtime code, dashboard HTML, dependency list, setup script and this guide are included. No virtual environment, model weights, caches, recordings, firmware build artifacts or datasets are bundled.

Software checks cover fragmented vitals parsing, audio decoding, memory-only acquisition, bounded buffers, timestamp gaps, WAV channels/scaling, Celsius conversion, packet metrics, camera failure/status handling and HTTP media endpoints. JavaScript syntax is checked. Browser playback, layout and your actual ESP32s, Jetson camera and Bluetooth link require the steps above; hardware and browser playback have not been validated on your Jetson.
