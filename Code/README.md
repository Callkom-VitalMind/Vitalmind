# VitalMind Phase-1 ESP32 acquisition sketches

The biosignal node receives device-reported pulse rate and SpO2 from Control D over BLE, then sends schema-v2 JSON to the Jetson over Bluetooth Classic SPP. It samples one TMP117 and raw AD8232 ECG. Audio now comes directly from a mini USB microphone on Jetson; the USB camera remains a live preview. Follow [USB microphone setup](vitalmind_pc_receiver/USB_MICROPHONE.md) for multimodal testing. No raw PPG is acquired, estimated or recorded. See [CONTROL_D_MIGRATION.md](CONTROL_D_MIGRATION.md) for firmware setup, packet schema and verification.

## Important board requirement

The sketches use `BluetoothSerial`, i.e. Bluetooth Classic SPP. Use an original ESP32 / ESP32-WROOM / ESP32 DevKit V1 for both nodes. ESP32-S3, ESP32-C3, and ESP32-C6 do **not** support Bluetooth Classic SPP. The laptop synchronizes both ESP clocks to Unix time before packets are transmitted.

## Legacy ESP32 #1: audio node (two INMP441 microphones)

This section is retained for old hardware. The current mini USB microphone plugs directly into Jetson and needs no audio ESP32, I2S wiring, firmware upload, or audio RFCOMM port.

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

## ESP32 #2: biosignal node — Control D BLE

Use the Bluetooth-enabled Control D unit compatible with the supplied Mike/SpO2 UUIDs.
It is battery-powered and connects wirelessly; remove the Pulse Express board and its
SDA/SCL/RST/MFIO wiring. No Control D vendor library is needed. The sketch uses the
Arduino-ESP32 BLE and BluetoothSerial libraries plus the included BCI decoder.

Build/upload from the project root with `pio run -e biosignal_control_d -t upload`.
The root `platformio.ini` pins Arduino-ESP32 2.0.17 and selects a
3 MB application partition for the combined BLE/SPP firmware. Arduino IDE users:
install Espressif ESP32 boards 2.0.17, select ESP32 Dev Module / Huge APP (3MB No OTA),
and keep both `.h` files beside the `.ino`. TMP117 uses the core's Wire library.

Set `CONTROL_D_BLE_ADDRESS` in `ControlDConfig.h` to your unit's address when known.
The empty default scans by UUID/name and logs the selected device. Verify that address.
Turn on the oximeter and close its phone app so the ESP32 can connect. Pair the Jetson
with **VitalMind-Vitals**, not with the oximeter. The oximeter reconnects automatically.
New readings are published at up to 1 Hz plus immediate validity/status changes; a
three-second timeout clears stale values. No data for ten seconds triggers a BLE reconnect.

### Sensor wiring

| Sensor | Module pin | ESP32 |
|---|---|---|
| TMP117 | SDA | GPIO21 |
| TMP117 | SCL | GPIO22 |
| TMP117 | VCC | 3V3 |
| TMP117 | GND | GND |
| AD8232 | OUTPUT | GPIO32 |
| AD8232 | LO+ | GPIO34 |
| AD8232 | LO− | GPIO35 |
| AD8232 | 3.3V | 3V3 |
| AD8232 | GND | GND |

The TMP117 uses I²C address `0x48` and delivers one signed temperature reading
per second. Celsius equals the raw word divided by 128. The sketch enables
AD8232 sampling at 500 samples/s in 50-sample chunks. Set `AD8232_PRESENT=false`
for a test without the ECG module fitted.

## Packet formats and synchronization

The Python receiver performs a PING/PONG exchange with each node and sends the measured ESP-to-Unix clock offset back. Packet timestamps are then Unix microseconds, allowing the laptop to align both streams with Brio frames and split them into common five-second intervals.

| Packet | Magic bytes | Meaning |
|---|---|---|
| audio | `41 55 44 32` (`AUD2`) | typed binary header, packet number, first-frame timestamp, then 128 stereo raw 24-bit frames and CRC16 |
| vitals | newline-delimited JSON | sensor type, packet number, first-sample timestamp, ECG sample array, device pulse rate/SpO2, validity, source, reading ID and BLE-receipt timestamp |

Bluetooth is a byte stream. The supplied Python receiver buffers audio bytes, finds the `AUD2` magic, reads the declared payload length, and verifies CRC. It reads vitals up to the JSON newline terminator. It never assumes one Bluetooth `read()` equals one packet.

## Electrical safety

Do initial tests with a function generator / no electrodes. For any person-connected ECG or optical setup, use the patient-side battery and required medical-grade isolation/protection. Never connect a person-worn AD8232 circuit to a laptop-grounded USB supply without an appropriate isolation design.



# VitalMind Bluetooth receiver

For the current mini USB microphone, use [USB_MICROPHONE.md](vitalmind_pc_receiver/USB_MICROPHONE.md). The following two-board Bluetooth instructions describe the legacy audio path.

## 1. Pair both ESP32 boards (legacy audio)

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
- `vitals.jsonl`: validated schema-v2 vitals packets, with no raw PPG fields.
- `windows/window_<unix_us>.npz`: parsed lossless arrays grouped into exact five-second intervals.

A later preprocessing script can load a window like this:

```python
import numpy as np

window = np.load("captures/session_.../windows/window_....npz")
stereo_audio = window["audio_stereo_int24_in_int32"]  # shape (samples, 2)
audio_times = window["audio_timestamp_unix_us"]
temperature = window["tmp117_celsius"]
ecg_adc = window["ecg_adc_counts"]
ecg_times = window["ecg_timestamp_unix_us"]
heart_rate = window["heart_rate_bpm"]
spo2 = window["spo2_percent"]
vital_times = window["vitals_measurement_timestamp_us"]
valid = window["oximeter_valid"]  # invalid rows have NaN HR/SpO2
source = window["vitals_source"]
```

Packed signed 24-bit audio is losslessly sign-extended to NumPy `int32`. No audio sample is averaged, filtered or discarded by the parser.

Codex assisted with replacing the DS18B20 acquisition with one TMP117 and updating the AD8232 pinout for the perfboard.
