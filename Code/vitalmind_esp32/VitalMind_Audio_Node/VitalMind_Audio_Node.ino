/*
  VitalMind stereo audio acquisition node.
  Target: original ESP32 / ESP32-WROOM with Bluetooth Classic SPP.
  Sends small binary fragments. No averaging, filtering, VAD or ML is done.
  The laptop performs a PING/PONG clock exchange, then sends OFFSET,<us>.
*/
#include <Arduino.h>
#include <BluetoothSerial.h>
#include "driver/i2s.h"
#include "esp_timer.h"

#if !defined(CONFIG_BT_SPP_ENABLED)
#error "This sketch requires an original ESP32 with Bluetooth Classic SPP."
#endif

constexpr i2s_port_t I2S_PORT = I2S_NUM_0;
constexpr int PIN_I2S_BCLK = 26;
constexpr int PIN_I2S_WS = 25;
constexpr int PIN_I2S_DIN = 33;
constexpr uint32_t SAMPLE_RATE_HZ = 16000;
constexpr uint16_t FRAMES_PER_PACKET = 128; // 8 ms per fragment

constexpr uint8_t SENSOR_TYPE_AUDIO = 1;
constexpr uint8_t FLAG_UNIX_TIMESTAMP = 0x01;

BluetoothSerial SerialBT;
uint32_t packetNumber = 0;
int64_t epochOffsetUs = 0;
bool clockSynced = false;
char commandBuffer[48];
size_t commandLength = 0;

struct __attribute__((packed)) AudioHeader {
  uint32_t magic;                       // bytes "AUD2"
  uint8_t version;                      // 1
  uint8_t sensor_type;                  // 1 = stereo audio
  uint8_t flags;                        // bit 0 = Unix timestamp
  uint8_t channels;                     // 2
  uint8_t sample_width_bytes;           // 3 (signed 24-bit)
  uint8_t reserved;
  uint16_t frames;
  uint32_t packet_number;
  uint64_t first_sample_timestamp_us;   // timestamp of first stereo frame
  uint32_t sample_rate_hz;
  uint16_t payload_bytes;
  uint16_t crc16;                       // header-without-CRC + payload
};

static_assert(sizeof(AudioHeader) == 32, "Unexpected AudioHeader layout");

uint16_t crc16Ccitt(const uint8_t *data, size_t len, uint16_t crc = 0xFFFF) {
  while (len--) {
    crc ^= static_cast<uint16_t>(*data++) << 8;
    for (uint8_t i = 0; i < 8; ++i) {
      crc = (crc & 0x8000) ? static_cast<uint16_t>((crc << 1) ^ 0x1021)
                           : static_cast<uint16_t>(crc << 1);
    }
  }
  return crc;
}

void writeSigned24Le(uint8_t *out, int32_t sample32) {
  // INMP441 puts its signed 24-bit result in the upper 24 bits.
  const int32_t sample24 = sample32 >> 8;
  out[0] = static_cast<uint8_t>(sample24);
  out[1] = static_cast<uint8_t>(sample24 >> 8);
  out[2] = static_cast<uint8_t>(sample24 >> 16);
}

uint64_t synchronizedTimestamp(uint64_t monotonicUs) {
  if (!clockSynced) return monotonicUs;
  return static_cast<uint64_t>(static_cast<int64_t>(monotonicUs) + epochOffsetUs);
}

void handleBluetoothCommands() {
  while (SerialBT.available()) {
    const char c = static_cast<char>(SerialBT.read());
    if (c == '\n') {
      commandBuffer[commandLength] = '\0';
      unsigned long long token = 0;
      long long receivedOffset = 0;
      if (sscanf(commandBuffer, "PING,%llu", &token) == 1) {
        const unsigned long long localUs = esp_timer_get_time();
        SerialBT.printf("PONG,%llu,%llu\n", token, localUs);
      } else if (sscanf(commandBuffer, "OFFSET,%lld", &receivedOffset) == 1) {
        epochOffsetUs = static_cast<int64_t>(receivedOffset);
        clockSynced = true;
        Serial.println("Clock synchronized by laptop");
      }
      commandLength = 0;
    } else if (c != '\r' && commandLength < sizeof(commandBuffer) - 1) {
      commandBuffer[commandLength++] = c;
    }
  }
}

void setupI2s() {
  const i2s_config_t config = {
    .mode = static_cast<i2s_mode_t>(I2S_MODE_MASTER | I2S_MODE_RX),
    .sample_rate = SAMPLE_RATE_HZ,
    .bits_per_sample = I2S_BITS_PER_SAMPLE_32BIT,
    .channel_format = I2S_CHANNEL_FMT_RIGHT_LEFT,
    .communication_format = I2S_COMM_FORMAT_I2S,
    .intr_alloc_flags = ESP_INTR_FLAG_LEVEL1,
    .dma_buf_count = 8,
    .dma_buf_len = FRAMES_PER_PACKET,
    .use_apll = false,
    .tx_desc_auto_clear = false,
    .fixed_mclk = 0
  };
  const i2s_pin_config_t pins = {
    .bck_io_num = PIN_I2S_BCLK,
    .ws_io_num = PIN_I2S_WS,
    .data_out_num = I2S_PIN_NO_CHANGE,
    .data_in_num = PIN_I2S_DIN
  };
  i2s_driver_install(I2S_PORT, &config, 0, nullptr);
  i2s_set_pin(I2S_PORT, &pins);
  i2s_zero_dma_buffer(I2S_PORT);
}

void setup() {
  Serial.begin(115200);
  setupI2s();
  SerialBT.begin("VitalMind-Audio");
  Serial.println("Pair the laptop with VitalMind-Audio");
}

void loop() {
  static int32_t i2sWords[FRAMES_PER_PACKET * 2];
  static uint8_t payload[FRAMES_PER_PACKET * 2 * 3];
  size_t bytesRead = 0;

  handleBluetoothCommands();
  if (i2s_read(I2S_PORT, i2sWords, sizeof(i2sWords), &bytesRead,
               portMAX_DELAY) != ESP_OK) {
    return;
  }
  const uint64_t completedUs = static_cast<uint64_t>(esp_timer_get_time());
  handleBluetoothCommands();

  const uint16_t frames = bytesRead / (sizeof(int32_t) * 2);
  if (frames == 0) return;

  for (uint16_t i = 0; i < frames; ++i) {
    // Reorder I2S RIGHT_LEFT words into payload [left,right].
    writeSigned24Le(&payload[i * 6], i2sWords[i * 2 + 1]);
    writeSigned24Le(&payload[i * 6 + 3], i2sWords[i * 2]);
  }

  AudioHeader header = {
    .magic = 0x32445541UL,
    .version = 1,
    .sensor_type = SENSOR_TYPE_AUDIO,
    .flags = static_cast<uint8_t>(clockSynced ? FLAG_UNIX_TIMESTAMP : 0),
    .channels = 2,
    .sample_width_bytes = 3,
    .reserved = 0,
    .frames = frames,
    .packet_number = packetNumber++,
    .first_sample_timestamp_us = synchronizedTimestamp(
        completedUs - (static_cast<uint64_t>(frames - 1) * 1000000ULL /
                       SAMPLE_RATE_HZ)),
    .sample_rate_hz = SAMPLE_RATE_HZ,
    .payload_bytes = static_cast<uint16_t>(frames * 6),
    .crc16 = 0
  };

  header.crc16 = crc16Ccitt(reinterpret_cast<const uint8_t *>(&header),
                            sizeof(header) - sizeof(header.crc16));
  header.crc16 = crc16Ccitt(payload, header.payload_bytes, header.crc16);

  // Wait for laptop clock synchronization before emitting timestamped packets.
  if (SerialBT.hasClient() && clockSynced) {
    SerialBT.write(reinterpret_cast<const uint8_t *>(&header), sizeof(header));
    SerialBT.write(payload, header.payload_bytes);
  }
}
