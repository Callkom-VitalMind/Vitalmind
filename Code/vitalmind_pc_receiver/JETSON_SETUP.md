# VitalMind Jetson: USB microphone + camera + Control D vitals

Audio now comes directly from a mini USB microphone plugged into Jetson. The
biosignal ESP32 still provides schema-v2 Control D HR/SpO2, one TMP117 temperature reading and
AD8232 ECG through Bluetooth SPP. Follow [USB_MICROPHONE.md](USB_MICROPHONE.md) for the full
microphone test, recording formats, timing limits and troubleshooting.

## 1. Install and identify the USB microphone

From the extracted project root:

```bash
cd Code/vitalmind_pc_receiver
bash setup_jetson.sh
source .venv/bin/activate
arecord -l
python receive_vitalmind.py --list-audio-devices
```

Choose the mini USB mic's PortAudio input index from the Python list. No audio
ESP32 pairing, audio firmware, INMP441 wiring or second RFCOMM port is needed.
Keep all host modules together and use the updated biosignal firmware described
in [../CONTROL_D_MIGRATION.md](../CONTROL_D_MIGRATION.md).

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

## 4. Run the multimodal test

Replace `2` with the microphone input index from the Python device listing:

```bash
python dashboard_server.py --audio-device 2 --vitals-port /dev/rfcomm0 --camera /dev/video0 --debug
```

Open http://127.0.0.1:8000 on Jetson. For remote viewing, keep this tunnel running
on your laptop, replacing the user/IP, then open the same URL locally:

```bash
ssh -N -L 8000:127.0.0.1:8000 USER@JETSON_IP
```

Speak, load a clip, press Play, and check audio, Control D/temperature readings and
camera together. Vitals clock synchronization may take several seconds while USB
audio starts independently. Default microphone capture is native-rate mono. Use
`--audio-channels 2` only with a stereo device; `--audio-rate` requests a supported
rate explicitly. A microphone-only test is `python dashboard_server.py --audio-device 2`.

Preview saves no sensor recordings. To save audio and biosignal windows, stop and
repeat the multimodal command with `--record`. Video remains preview only. Audio
and biosignals share Unix-aligned five-second NPZ windows; this does not establish
calibrated hardware synchronization or implement a multimodal inference model.
See [USB_MICROPHONE.md](USB_MICROPHONE.md) for the exact data keys and output files.

Control D readings are device-reported, not recalculated by Jetson. Invalid,
disconnected or three-second-old readings display dashes. Temperature/ECG packets
do not refresh the oximeter age. Control D timestamps mark ESP32 BLE receipt;
camera timestamps are after frame reads. Temperature offsets remain +0.25 C skin
and +0.50 C ambient after raw / 16 conversion. Missing ECG reflects firmware setup.

## 5. Recovery and shutdown

A USB/serial worker error stops sensor acquisition; HTTP remains available to show
the error. Stop with Ctrl+C, fix power/device/permissions and relaunch. Automatic
reconnection is not included. Camera failures appear separately without simulated
replacement data. For serial conflicts use `sudo fuser -v /dev/rfcomm0` and stop
the old receiver. For no-PONG errors verify firmware, device identity and port
ownership. Do not run `rfcomm connect` alongside a bound receiver.

For a software-only simulated test run `python dashboard_server.py --demo`.
To reduce load, add `--camera-width 320 --camera-height 240 --camera-fps 5`.
Watch disk space with `df -h .` and `du -sh captures` during recording.
Finish with Ctrl+C on dashboard and SSH tunnel. Optionally release the vitals
binding afterwards with `sudo rfcomm release 0`.

Mock-device software checks were run locally. Actual Jetson microphone, camera,
Bluetooth acquisition and browser playback still require the hardware tests above.
