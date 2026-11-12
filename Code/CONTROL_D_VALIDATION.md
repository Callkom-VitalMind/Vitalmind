# Control D update validation

These results describe the earlier Control D build with DS18B20 sensors.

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
