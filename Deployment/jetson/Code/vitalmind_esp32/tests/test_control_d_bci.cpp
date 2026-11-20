#include <assert.h>
#include <stdint.h>
#include <vector>
#include "../VitalMind_Biosignal_Node/ControlDBci.h"

static std::vector<uint8_t> frame(unsigned pulse, unsigned spo2, unsigned head=0x88, unsigned flags=0) {
  return {uint8_t(head), 10, uint8_t(flags | ((pulse & 128) >> 1)),
          uint8_t(pulse & 127), uint8_t(spo2)};
}

int main() {
  ControlDBci parser;
  ControlDReading reading;
  unsigned checks = 0;
  for (unsigned pulse : {25, 72, 127, 128, 130, 180, 250, 254}) {
    for (auto byte : frame(pulse, 98)) {
      if (parser.feed(byte, reading)) {
        assert(reading.valid && reading.pulse == pulse && reading.spo2 == 98);
        ++checks;
      }
    }
  }
  assert(checks == 8);
  // An invalid sentinel is the reconstructed 255, not the valid low byte 127.
  for (auto byte : frame(255, 98)) if (parser.feed(byte, reading)) assert(!reading.valid);
  for (auto byte : frame(72, 127)) if (parser.feed(byte, reading)) assert(!reading.valid);
  for (auto byte : frame(0, 98)) if (parser.feed(byte, reading)) assert(!reading.valid);
  for (auto byte : frame(72, 0)) if (parser.feed(byte, reading)) assert(!reading.valid);
  for (unsigned flag : {0x10, 0x20}) {
    for (auto byte : frame(72, 98, 0x88 | flag))
      if (parser.feed(byte, reading)) assert(!reading.valid);
    for (auto byte : frame(72, 98, 0x88, flag))
      if (parser.feed(byte, reading)) assert(!reading.valid);
  }
  // Every possible notification boundary: the parser retains partial frames.
  auto bytes = frame(180, 97);
  for (size_t split=0; split <= bytes.size(); ++split) {
    parser.reset();
    unsigned complete=0;
    for (size_t i=0; i<split; ++i) complete += parser.feed(bytes[i], reading);
    for (size_t i=split; i<bytes.size(); ++i) complete += parser.feed(bytes[i], reading);
    assert(complete==1 && reading.pulse==180 && reading.valid);
  }
  parser.reset();
  assert(!parser.feed(1, reading));  // Discard leading noise.
  assert(!parser.feed(0x88, reading));
  assert(!parser.feed(4, reading));
  for (auto byte : frame(72, 96)) if (parser.feed(byte, reading)) ++checks;
  assert(checks==9 && reading.spo2==96); // New sync byte replaced corrupt partial frame.
  parser.reset();
  auto batch=frame(72, 98);
  auto second=frame(180, 97);
  batch.insert(batch.end(), second.begin(), second.end());
  unsigned complete=0;
  for (auto byte : batch) complete += parser.feed(byte, reading);
  assert(complete==2 && reading.pulse==180);
}
