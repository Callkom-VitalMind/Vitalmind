# Control D integration — protocol v2

## Result

Control D -> BLE -> original ESP32 biosignal node -> Classic SPP/RFCOMM -> Jetson.
The oximeter supplies pulse rate and SpO2. The ESP32 decodes and forwards them;
the Jetson displays and stores them without calculating them from raw PPG.
One TMP117 and an AD8232 connect to the ESP32. Jetson captures USB microphone audio directly.
No Wi-Fi, phone app or cloud endpoint is used in this acquisition path.

## Firmware

Use an original ESP32/WROOM with Classic Bluetooth. This implementation targets
the Mike/SpO2 BLE device and UUIDs in the supplied `sketch_oct5a.ino`; another
Control D hardware revision may need different UUIDs or a decoder change.

The ProtoCentral dependency and its I2C/reset/MFIO acquisition are removed.
No separate Control D library is needed: `BLEDevice`/`BluetoothSerial` come with
the ESP32 Arduino core; `ControlDBci.h` is the included streaming BCI decoder.
It handles split/batched frames, resynchronization, pulse values >=128, the 255
pulse/127 SpO2 invalid sentinels, and no-signal/probe/no-finger/searching flags.
It does not retain waveform bytes or turn signal strength into confidence.

From the extracted project root, using PlatformIO:

```bash
pio run -e biosignal_control_d
pio run -e biosignal_control_d -t upload
pio device monitor -b 115200
```

`platformio.ini` pins `espressif32@6.10.0` (Arduino-ESP32 2.0.17), ESP32 Dev Module,
and the Huge APP partition. TMP117 uses the core's Wire library. For Arduino IDE use those same versions
and select **Huge APP (3MB No OTA/1MB SPIFFS)**. Keep `ControlDBci.h` and
`ControlDConfig.h` next to `VitalMind_Biosignal_Node.ino`. Do not substitute a
BLE-only NimBLE stack while retaining Classic SPP. Do not release BLE memory.

In `ControlDConfig.h`, optionally set `CONTROL_D_BLE_ADDRESS` to your particular
oximeter. With the empty default, discovery accepts the expected service or
Mike/SpO2 name, then verifies the notify characteristic. Check the logged address
and bind it when multiple nearby oximeters are possible. Close the phone app,
turn on the oximeter and fit a finger. The ESP32 scans/retries independently of
its temperature/SPP loop. A disconnected unit is rescanned; a connected unit
without complete BCI frames for ten seconds is disconnected and retried.

The default publishes the latest decoded observation at up to 1 Hz, plus immediate
status/validity transitions. This is a forwarding cadence, not a claim about the
device's internal measurement/averaging rate. Three seconds without a new frame
makes the reading stale. Status-only heartbeats continue once per second.

Wire TMP117 SDA to GPIO21 and SCL to GPIO22. Wire AD8232 OUTPUT to GPIO32,
LO+ to GPIO34, and LO− to GPIO35. See [the wiring guide](README.md) for power
and ground. ECG sampling is enabled by default.

## Jetson

Copy the complete updated `Code/vitalmind_pc_receiver` directory and flash the
new biosignal firmware together. In that directory:

```bash
python3 -m pip install -r requirements.txt
python3 dashboard_server.py --vitals-port /dev/rfcomm0 --debug --record
```

Use your actual RFCOMM or Windows outgoing COM port. Existing pairing and
PING/PONG/OFFSET synchronization stay in use. Pair the Jetson with
**VitalMind-Vitals**; the ESP32 connects to Control D separately over BLE.
The dashboard opens at http://127.0.0.1:8000; existing camera/audio flags still work.
Do not run a standalone receiver against the same port at the same time.

New observations are checked for valid units/ranges, ordered by packet/reading ID,
and expire independently of temperature/ECG/heartbeat traffic. A new connection
needs a fresh observation before values reappear. Invalid/disconnected/stale
readings display dashes. Receipt age also includes delay relative to host epoch
time, so an old buffered packet does not appear fresh on arrival.

## Packet fields

Every vitals JSON packet has `schema_version: 2`, `sensor_type: "vitals"`,
`packet_number`, synchronized `first_sample_timestamp_us`, and
`timestamp_clock: "unix_us"`. Source is `vitals_source: "control_d"`.

| Field | Meaning |
|---|---|
| `heart_rate_bpm` | Device pulse rate in bpm; no x10 scaling |
| `spo2_percent` | Device oxygen saturation percentage |
| `spo2_confidence_percent` | Always null; not available from this BCI stream |
| `vitals_measurement_timestamp_us` | ESP32 receipt time of the selected BLE frame, converted to Unix microseconds |
| `oximeter_reading_id` | Increasing frame identity; gaps reflect deliberate publish-rate limiting |
| `oximeter_connected` | BLE subscription/connection state |
| `oximeter_status` | valid, invalid, waiting, stale or disconnected |
| `tmp117_sample_timestamp_us` | TMP117 register read time in Unix microseconds |
| `tmp117_raw_1_128_c` | Signed TMP117 register word, or null on read failure |
| `tmp117_valid` | Whether the TMP117 reading succeeded |

Only a new selected observation carries a reading ID/timestamp and values. Invalid
frame events carry the ID/timestamp but null HR/SpO2. ECG/temperature/status-only
packets have null values/ID/reading timestamp, so they cannot refresh or duplicate
an older observation. Their connection/status fields still describe the oximeter.

The old `ppg_red`, `ppg_ir`, raw sample rate/timestamp fields and
`ppg_measurement_timestamp_us` are removed. The latter processed-reading timestamp
is renamed to `vitals_measurement_timestamp_us`. Old firmware packets are rejected
before logging. Uploading firmware without updating the host, or vice versa, is
not supported by this deliberate schema change.

## Storage

With `--record`, `vitals.jsonl` contains validated v2 packets. Five-second NPZ
windows retain the existing `heart_rate_bpm`, `spo2_percent` and
`spo2_confidence_percent` arrays and add aligned arrays:

- `vitals_measurement_timestamp_us`
- `oximeter_reading_id`, `oximeter_valid`, `oximeter_status`
- `vitals_source`, `vitals_timing_basis` (`esp32_ble_receive`)

Invalid readings use NaN values and a false validity mask. Confidence is NaN.
Repeated cached IDs do not create extra rows. No raw PPG arrays, sample rate,
timestamps or waveforms are written, including empty placeholders. Historical
recordings outside this package are not deleted or rewritten. TMP117 windows save `tmp117_raw_1_128_c`, `tmp117_celsius`,
`tmp117_valid` and `tmp117_timestamp_unix_us`. The receiver also decodes older
DS18B20 packets. Window closure has a three-second reorder
allowance; shutdown flushes partial windows. Source timestamps cannot remove the
oximeter's unknown internal measurement/averaging latency.

```python
import numpy as np
with np.load("captures/session_.../windows/window_....npz", allow_pickle=False) as w:
    valid = w["oximeter_valid"]
    pulse = w["heart_rate_bpm"][valid]
    spo2 = w["spo2_percent"][valid]
    received_us = w["vitals_measurement_timestamp_us"][valid]
```

## Verification

Run host regressions from `Code/vitalmind_pc_receiver`:

```bash
python3 -m unittest discover -s tests -v
```

Run the portable decoder test from the project root:

```bash
g++ -std=c++11 -Wall -Wextra -Werror Code/vitalmind_esp32/tests/test_control_d_bci.cpp -o /tmp/test_control_d_bci
/tmp/test_control_d_bci
```

Before using the physical setup, compare forwarded values against the device
display, remove/reinsert the finger, power-cycle the oximeter, leave temperatures
running while oximeter data stops, and check BLE/SPP coexistence on the actual
ESP32. The decoder and host pipeline can be checked offline; a software build
does not verify your particular device's protocol, RF reliability or encryption.

Protocol references: [BCI v1.2](https://github.com/zh2x/BCI_Protocol) and
[the original Mike-device investigation](https://thejeshgn.com/2020/08/05/reverse-engineering-a-bluetooth-low-energy-oximeter/).
Runtime libraries are the pinned Espressif core. This change was
implemented with ChatGPT assistance in response to the request to replace
ProtoCentral acquisition with Control D BLE and remove raw PPG processing/storage.
