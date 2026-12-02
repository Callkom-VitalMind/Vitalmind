# VitalMind hardware and source guide

The current demo uses one ESP32 biosignal board and a Jetson Orin Nano. The Control D oximeter connects to the ESP32 over BLE. The ESP32 sends oximeter, TMP117, and AD8232 data to the Jetson as timestamped JSON over Bluetooth Classic SPP. The mono USB microphone and Logitech Brio 100 plug directly into the Jetson.

## ESP32 wiring and firmware

Use an original ESP32 or ESP32-WROOM development board. The firmware uses both BLE and Classic SPP, so a BLE-only ESP32 variant cannot run this configuration.

| Input | ESP32 connection | Acquisition |
| --- | --- | --- |
| Control D oximeter | BLE, no wired connection | The ESP32 forwards new device-reported pulse and SpO₂ up to 1 Hz. It clears stale values after three seconds. |
| TMP117 | SDA to GPIO21, SCL to GPIO22, VCC to 3V3, and GND to GND. Default I²C address `0x48`. | One reading per second. Signed sensor counts divided by 128 give degrees Celsius. |
| AD8232 | OUT to GPIO32, LO+ to GPIO34, LO− to GPIO35, 3.3 V, and GND | 500 samples/s in 50-sample packets, with lead-off status |

From the repository root, build the [biosignal sketch](vitalmind_esp32/VitalMind_Biosignal_Node/) with the board configuration in [platformio.ini](../platformio.ini):

```sh
pio run -e biosignal_control_d
```

The [Control D integration guide](CONTROL_D_MIGRATION.md) covers flashing, BLE device selection, wiring checks, RFCOMM pairing, packet fields, and recording formats. The [validation notes](CONTROL_D_VALIDATION.md) document the decoder and receiver checks. Start ECG checks on the bench without electrodes. Person-connected ECG requires an isolated, battery-powered setup with appropriate protection.

## Jetson and development entry points

| Task | Guide |
| --- | --- |
| Start the provisioned hardware demo | [Current Jetson runbook](../Resources/jetson_handoff/START_CURRENT_SETUP.md). Pair with `VitalMind-Vitals`, use the configured RFCOMM device, and follow the runbook for the camera observer, model service, and dashboard. |
| Check the USB microphone or record locally | [USB microphone guide](vitalmind_pc_receiver/USB_MICROPHONE.md). The receiver uses `--audio-device` for direct USB input. |
| Run without hardware | [Simulated laptop dashboard](../Demos/README.md#run-the-laptop-demo). |
| Set up the ward gateway and Android client | [Gateway and Android guide](android_vitalmind_alerts/README.md). |

The Jetson receiver performs a `PING/PONG/OFFSET` exchange before accepting live ESP32 packets. Keep one receiver on the serial link. Preview is in memory by default. Use `--record` on the checkout's receiver to save captured packets and five-second windows. For the integrated demo, follow the provisioned runbook for the active source and model files.

## Earlier two-ESP32 audio setup

The [INMP441 audio sketch](vitalmind_esp32/VitalMind_Audio_Node/) and `--audio-port` support the earlier Bluetooth audio node. That node uses GPIO26 for BCLK, GPIO25 for word select, and GPIO33 for shared data. The left microphone selects its slot with L/R tied to GND, and the right microphone selects its slot with L/R tied to 3V3. Both microphones share 3V3 and ground.

Pair that board as `VitalMind-Audio` when reproducing the older setup. Its `AUD2` binary packets contain 128 frames of interleaved signed 24-bit stereo audio at 16 kHz with a CRC16. Recordings can include `audio_packets.bin`, `audio_index.csv`, `vitals.jsonl`, and `windows/window_<unix_us>.npz`. The [receiver dashboard notes](vitalmind_pc_receiver/DASHBOARD.md) include the earlier two-port example. Use the USB microphone guide above for the current demo.
