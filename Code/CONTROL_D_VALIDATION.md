# TMP117 and AD8232 update validation

Date: 2026-11-19

- Wiring in the sketch is TMP117 SDA=21, SCL=22, AD8232 OUTPUT=32, LO+=34, LO-=35.
- ECG is enabled by default at 500 SPS in 50-sample packets.
- One TMP117 is sampled at 1 Hz at I2C address 0x48, with device-ID validation,
  conversion-ready checks, failed-read handling and automatic reconfiguration.
- Host suite passed all 30 tests, including TMP117 signed counts, valid zero,
  missing readings, recording arrays, dashboard state, ECG and existing audio.
- The actual TMP117 firmware functions passed a simulated I2C check covering
  missing hardware, configuration, signed/zero values, disconnect/reconnect,
  conversion timeout and the power-on sentinel.
- A firmware-shaped temperature event reached the dashboard as 33.75 degrees C
  and appeared in terminal debug with raw count 4320. Incomplete events were rejected.
- The complete sketch compiled with Xtensa GCC 8.4.0 against Arduino-ESP32 2.0.17.
  It linked using the existing core, BLE, BluetoothSerial and Wire archives plus
  the verified matching SDK. PlatformIO's automated build was blocked by automatic
  approval review because it attempted to contact its external telemetry service.
- The portable C++ oximeter decoder and Python/JavaScript syntax checks passed.
- Removed the stale generated .ino.cpp copy from the sketch directory. Arduino
  and PlatformIO regenerate their own build files from the current .ino.

Physical ESP32, TMP117, ECG and Control D tests remain pending. A missing sensor
produces an unavailable reading and an I2C diagnostic. ECG, temperature and
oximeter packets are separate events, so each individual JSON packet can have
empty arrays or null fields for sensors whose readings it does not carry.

# Historical Control D update validation

Date: 2026-10-29

- ESP32 firmware: compiled and linked successfully with PlatformIO espressif32 6.10.0 / Arduino-ESP32 2.0.17 and OneWire 2.3.8.
- Static RAM: 40,148 bytes of 327,680 (12.3%); runtime Bluetooth heap was not measured.
- Application flash: 1,156,301 bytes of the configured 3,145,728-byte application partition (36.8%).
- Host suite: 29 tests passed, including HTTP API, fragmented serial input, direct-value display, stale/invalid/reconnect behaviour, processed NPZ rows, no raw PPG storage, and retained temperature/ECG/audio functionality.
- Portable C++ BCI decoder: compiled with C++11, warnings as errors; passed frame splitting/batching/resynchronization, status flags, invalid sentinels, and pulse rates including 127/128/180/250/254.
- Dashboard JavaScript: Node syntax check passed.
- Python modules: compile check passed.

No physical ESP32, oximeter or Jetson was available. BLE discovery/subscription, repeated physical reconnects, simultaneous BLE/SPP stability, actual measurement validity and negotiated encryption remain hardware checks. The implementation uses the UUIDs and BCI protocol targeted by the supplied sketch. The separate test sketch's Wi-Fi dashboard is not part of the new firmware.

The third-party OneWire 2.3.8 build emitted its existing preprocessor warnings about #undef directives; the firmware build still succeeded.
