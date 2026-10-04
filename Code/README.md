# VitalMind Phase-1 ESP32 acquisition sketches

These sketches acquire the two INMP441 streams without averaging and acquire raw AD8232 ADC samples when that board is added. The Pulse Express MAX32664D supplies PPG-derived heart rate and SpO2. Preprocessing, multimodal fusion, storage, and ML inference stay on the laptop in Phase 1 (and move to the Jetson in Phase 2). The Logitech Brio 100 connects directly to the laptop; it has no ESP32 wiring or firmware.

## Important board requirement

The sketches use `BluetoothSerial`, i.e. Bluetooth Classic SPP. Use an original ESP32 / ESP32-WROOM / ESP32 DevKit V1 for both nodes. ESP32-S3, ESP32-C3, and ESP32-C6 do **not** support Bluetooth Classic SPP. The laptop synchronizes both ESP clocks to Unix time before packets are transmitted.

## ESP32 #1: audio node (two INMP441 microphones)

| ESP32 GPIO | INMP441 left | INMP441 right | Purpose |
|---|---|---|---|
| 3V3 | VDD | VDD | 3.3 V only |
| GND | GND | GND | common ground |
| GPIO 26 | SCK/BCLK | SCK/BCLK | shared I2S bit clock |
| GPIO 25 | WS/LRCL | WS/LRCL | shared I2S word-select |
| GPIO 33 | SD | SD | both mic data outputs share this input |
| GND | L/R | — | selects the left I2S slot |
| 3V3 | — | L/R | selects the right I2S slot |

Keep these wires short. `L/R` must not be left floating. Upload `VitalMind_Audio_Node.ino`; pair the laptop with **VitalMind-Audio**. The audio payload is interleaved `[left_24bit_LE, right_24bit_LE]` at 16,000 frames/s/channel. Each fragment contains 128 stereo frames (8 ms), and no audio samples are averaged.

## ESP32 #2: biosignal node — ProtoCentral Pulse Express

This is the finger-shaped **ProtoCentral Pulse Express** board in your photo. It contains both the MAX32664D biometric hub and its MAX30102 optical sensor on one PCB. It replaces the small separate MAX30102 board entirely: do **not** connect any extra MAX30101/MAX30102 sensor.

| ESP32 GPIO | Pulse Express connection | Purpose |
|---|---|---|
| 3V3 | Qwiic VCC | board power |
| GND | Qwiic GND or `GND` header | common ground |
| GPIO 21 | Qwiic SDA or `SDA` header | I2C data |
| GPIO 22 | Qwiic SCL or `SCL` header | I2C clock |
| GPIO 18 | `RST` | resets the MAX32664D hub |
| GPIO 19 | `MFIO` | data-ready / hub-mode pin |

Use the Qwiic connector for the 3V3/GND/SDA/SCL lines; the labelled header in the photo provides `GND`, `RST`, `MFIO`, `SDA`, and `SCL`. Install **ProtoCentral Pulse Express SpO2 Heartrate and BPT sensor** through Arduino IDE's Library Manager. Upload `VitalMind_Biosignal_Node.ino`, pair the laptop with **VitalMind-Vitals**, and place a finger on the board's optical window.

The sketch calls `startEstimation()` and sends the Pulse Express board's PPG-derived heart rate and SpO2 in newline-delimited JSON. When the AD8232 arrives, set `AD8232_PRESENT` to `true`; each JSON packet will then also contain 50 raw ECG ADC samples at 500 SPS. No ECG filtering or feature extraction runs on the ESP32.

### Future AD8232 connections

| ESP32 GPIO | AD8232 pin | Purpose |
|---|---|---|
| 3V3 | 3.3V | power |
| GND | GND | common ground |
| GPIO 34 | OUTPUT | raw ECG analogue signal |
| GPIO 35 | LO+ | lead-off input |
| GPIO 32 | LO- | lead-off input |

## Packet formats and synchronization

The Python receiver performs a PING/PONG exchange with each node and sends the measured ESP-to-Unix clock offset back. Packet timestamps are then Unix microseconds, allowing the laptop to align both streams with Brio frames and split them into common five-second intervals.

| Packet | Magic bytes | Meaning |
|---|---|---|
| audio | `41 55 44 32` (`AUD2`) | typed binary header, packet number, first-frame timestamp, then 128 stereo raw 24-bit frames and CRC16 |
| vitals | newline-delimited JSON | sensor type, packet number, first-sample timestamp, ECG sample array, heart rate, SpO2 and PPG measurement timestamp |

Bluetooth is a byte stream. The supplied Python receiver buffers audio bytes, finds the `AUD2` magic, reads the declared payload length, and verifies CRC. It reads vitals up to the JSON newline terminator. It never assumes one Bluetooth `read()` equals one packet.

## Electrical safety

Do initial tests with a function generator / no electrodes. For any person-connected ECG or optical setup, use the patient-side battery and required medical-grade isolation/protection. Never connect a person-worn AD8232 circuit to a laptop-grounded USB supply without an appropriate isolation design.



# VitalMind Bluetooth receiver

## 1. Pair both ESP32 boards

Upload the updated sketches and power both original ESP32/WROOM boards. In Windows Bluetooth settings, pair with `VitalMind-Audio` and `VitalMind-Vitals`. Open Device Manager -> Ports (COM & LPT), then note the outgoing Standard Serial over Bluetooth Link COM port for each device.

List available ports if necessary:

```powershell
py -m serial.tools.list_ports
```

## 2. Install dependencies

```powershell
py -m pip install -r requirements.txt
```

## 3. Record both streams

Replace these example ports with the ports shown on your laptop:

```powershell
py receive_vitalmind.py --audio-port COM7 --vitals-port COM8
```

The receiver performs several PING/PONG exchanges with each ESP32, uses the lowest-delay exchange to estimate its clock offset, and then timestamps both streams in laptop Unix microseconds. Press Ctrl+C to stop.

Each session directory contains:

- `audio_packets.bin`: original validated `AUD2` binary fragments.
- `audio_index.csv`: packet numbers, timestamps and binary-file offsets.
- `vitals.jsonl`: original newline-delimited JSON vitals packets.
- `windows/window_<unix_us>.npz`: parsed lossless arrays grouped into exact five-second intervals.

A later preprocessing script can load a window like this:

```python
import numpy as np

window = np.load("captures/session_.../windows/window_....npz")
stereo_audio = window["audio_stereo_int24_in_int32"]  # shape (samples, 2)
audio_times = window["audio_timestamp_unix_us"]
ecg_adc = window["ecg_adc_counts"]
ecg_times = window["ecg_timestamp_unix_us"]
heart_rate = window["heart_rate_bpm"]
spo2 = window["spo2_percent"]
```

Packed signed 24-bit audio is losslessly sign-extended to NumPy `int32`. No audio sample is averaged, filtered or discarded by the parser.
