# Mini USB microphone + Jetson multimodal test

Current connections: mini USB mic -> Jetson USB audio; USB camera -> Jetson V4L2;
Control D/temperatures/optional ECG -> biosignal ESP32 -> Jetson Bluetooth SPP.
The audio ESP32 and INMP441 microphones are no longer required. Legacy
`--audio-port` remains available for old audio hardware.

## Install and identify the microphone

Copy the updated `Code/` directory to Jetson, keep all receiver modules together,
plug in the USB mic, and run from `Code/vitalmind_pc_receiver`:

```bash
bash setup_jetson.sh
source .venv/bin/activate
arecord -l
python receive_vitalmind.py --list-audio-devices
```

Setup installs ALSA tools, PortAudio, sounddevice and existing dependencies.
Choose the USB mic's **PortAudio input index** from the Python listing. ALSA card
numbers from `arecord -l` are different. Avoid selecting the webcam microphone.
Examples below use index `2`; replace it with your actual Python input index.
A unique device name also works: `--audio-device "USB PnP Sound Device"`.
Indexes can change after reboot/reconnection. `--audio-device` with no value uses
the system default input; it does not automatically discover a USB microphone.

## Test audio alone

```bash
python dashboard_server.py --audio-device 2 --debug
```

Open [the dashboard](http://127.0.0.1:8000) on Jetson. For remote access, run
`ssh -N -L 8000:127.0.0.1:8000 USER@JETSON_IP` on your laptop, replacing the
user/IP, and open the same URL there.

Speak for five seconds. Check that received frames/s approaches the displayed
target and channel 1 changes with speech. Click **Load latest clip**, then **Play**.
Default capture is **one real channel** at the device's default rate, often
44.1/48 kHz. Channel 2 is disabled for mono; no synthetic stereo is created.
Boosting preview volume also boosts noise; saved PCM is unchanged.

For supported stereo devices, add `--audio-channels 2`. Request a particular rate
with `--audio-rate 16000` or `--audio-rate 48000`. Unsupported formats fail
explicitly; there is no application resampling or silent fallback. Virtual
ALSA/PortAudio devices may do their own conversion.

Stop with Ctrl+C before another program opens the microphone. To record audio
alone without the dashboard, run until Ctrl+C:

```bash
python receive_vitalmind.py --audio-device 2 --audio-only --debug
```

## Test all modalities

Follow [JETSON_SETUP.md](JETSON_SETUP.md) to bind the **vitals** ESP32 as
`/dev/rfcomm0` and find the camera capture node. No audio Bluetooth pairing or
second RFCOMM port is needed. Then run:

```bash
python dashboard_server.py --audio-device 2 --vitals-port /dev/rfcomm0 --camera /dev/video0 --debug
```

Verify microphone/playback, Control D, temperatures and camera together. Omit
unavailable modalities for isolated tests. This runs locally without cloud speech.
To record audio and biosignals, stop and repeat with `--record`:

```bash
python dashboard_server.py --audio-device 2 --vitals-port /dev/rfcomm0 --camera /dev/video0 --record --debug
```

Speak while clapping once in camera view for a basic live timing check.
The existing camera is **preview only**: video/frames are not recorded in the
windows. This is an acquisition test; no multimodal inference/fusion model is
implemented, and frame-accurate synchronization has not been calibrated.

## Recordings and timing

`--record` creates `captures/session_*/`:

| File | Contents |
| --- | --- |
| `audio_continuous.wav` | Original captured PCM16, native channel count/rate; accepted buffers joined consecutively |
| `audio_index.csv` | Buffer number, first-sample Unix microseconds, rate, frames, WAV frame offset and timing basis |
| `audio_metadata.json` | Device, source, input format, channels and timing basis |
| `vitals.jsonl` and existing vitals outputs | Validated biosignal/Control D data when enabled |
| `windows/window_*.npz` | Audio and biosignals in the same Unix-aligned five-second windows |

USB input creates no `AUD2` packets or `audio_packets.bin`. PCM16 is losslessly
promoted to int32 and shifted left 8 bits to match the existing preview scale;
this adds no signal precision. Read the new canonical audio key:

```python
import numpy as np

with np.load("captures/session_.../windows/window_....npz", allow_pickle=False) as w:
    audio = w["audio_int24_in_int32"]  # (frames, channels); mono is (N, 1)
    pcm16 = (audio >> 8).astype(np.int16)  # exact recovery for USB recordings
    times = w["audio_timestamp_unix_us"]
    rate = int(w["audio_sample_rate_hz"])
    channels = int(w["audio_channels"])
    print(w["audio_source"], w["audio_timing_basis"])
```

`audio_stereo_int24_in_int32` remains only for two-channel windows. Consumers
that assumed stereo must use the canonical key and `audio_channels`. The exporter
accepts old and new recordings:

```bash
python export_audio_wav.py captures/session_YOUR_SESSION --output wav --channel mix
```

Audio uses PortAudio's first-sample ADC timestamp mapped once to host Unix time.
If ADC timing is unavailable initially, metadata says `host_frame_estimate`, and
time advances by sample count from the first buffer. Camera times are after frame
reads; Control D times are ESP32 BLE receipt. USB/device buffering, clock drift,
camera latency and oximeter averaging are not calibrated. Set Jetson's clock before
recording and avoid clock steps during sessions.

Input overflow/errors, a full bounded queue, backwards audio timestamps and
inactive/stalled input stop acquisition and report errors. No automatic reconnect
is included. WAV playback joins accepted samples without inserting missing time.
On normal Ctrl+C, accepted queued buffers drain and partial windows flush after
workers stop. Pending windows are not flushed if a worker remains blocked.

## Troubleshooting

- Missing mic: check USB connection, `lsusb`, `arecord -l` and the Python device list.
  A USB-powered analogue mic without a USB audio interface will not enumerate.
- Permissions: inspect `/dev/snd/` access and your user's audio permissions. Re-login
  after group changes; use the normal Jetson user/session.
- Busy input: stop old dashboards, recorders and speech tests using the same mic.
- Unsupported format: omit `--audio-rate`, keep `--audio-channels 1`, and check the
  device selection. A mono mic cannot supply stereo.
- Silence/low level: use `alsamixer` to select the USB card and inspect capture
  mute/gain; speak again and reload a clip.
- Overflow/backlog: close heavy processes, check USB power/storage, and lower camera
  load with `--camera-width 320 --camera-height 240 --camera-fps 5`.
- Missing sounddevice/PortAudio: rerun `bash setup_jetson.sh` and activate `.venv`.

## Validation and AI disclosure

Codex implemented this migration from the request to replace the audio sensor with
a mini USB microphone on Jetson and test multimodality. Mock-device regression
checks cover mono/stereo scaling, WAV/NPZ storage, shared five-second boundaries,
ADC/fallback timing, preview and errors. The actual Jetson, microphone, camera and
Bluetooth hardware were not available; use the steps above to validate them.

References: [sounddevice streams](https://python-sounddevice.readthedocs.io/en/latest/api/streams.html),
[device discovery/format checks](https://python-sounddevice.readthedocs.io/en/latest/api/checking-hardware.html).
