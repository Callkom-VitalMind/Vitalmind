#pragma once
#include <stddef.h>
#include <stdint.h>

// Five-byte BCI v1.2 framing used by the supplied "Mike" BLE sketch.
// Reference: https://github.com/zh2x/BCI_Protocol
// Only processed pulse/SpO2 are retained; pleth bytes are discarded.
struct ControlDReading {
  uint16_t pulse = 0;
  uint8_t spo2 = 0;
  bool valid = false;
};

class ControlDBci {
 public:
  void reset() { used_ = 0; }

  bool feed(uint8_t byte, ControlDReading &reading) {
    if (byte & 0x80) {  // A new header also resynchronizes a partial packet.
      bytes_[0] = byte;
      used_ = 1;
      return false;
    }
    if (!used_) return false;
    bytes_[used_++] = byte;
    if (used_ != sizeof(bytes_)) return false;
    used_ = 0;
    reading.pulse = (bytes_[3] & 0x7f) | ((bytes_[2] & 0x40) << 1);
    reading.spo2 = bytes_[4] & 0x7f;
    // Byte 1: no-signal/probe-unplugged. Byte 3: no-finger/searching.
    reading.valid = !(bytes_[0] & 0x30) && !(bytes_[2] & 0x30)
        && reading.pulse > 0 && reading.pulse < 255
        && reading.spo2 > 0 && reading.spo2 <= 100;
    return true;
  }

 private:
  uint8_t bytes_[5]{};
  size_t used_ = 0;
};
