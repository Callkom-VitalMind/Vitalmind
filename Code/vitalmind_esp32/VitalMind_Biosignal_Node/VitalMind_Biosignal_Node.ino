/*
 * VitalMind all-sensors test, based on the supplied ZIP.
 * Pulse Express RAW red/IR PPG + skin/ambient DS18B20 + optional AD8232.
 * Keeps the original JSON and PING/PONG/OFFSET protocol.
 * USB Serial diagnostics at 115200 work without a Bluetooth connection.
 * Raw mode does not calculate HR/SpO2; those JSON fields remain null.
 */
#include <Arduino.h>
#include <Wire.h>
#include <BluetoothSerial.h>
#include <esp_gap_bt_api.h>
#include <Preferences.h>
#include <OneWire.h>
#include <esp_timer.h>
#include <freertos/FreeRTOS.h>
#include <freertos/queue.h>
#include <freertos/task.h>
#include "protocentral_pulse_express.h"

#if !defined(CONFIG_BT_SPP_ENABLED)
#error "This sketch requires an original ESP32 with Bluetooth Classic SPP."
#endif

constexpr int PIN_I2C_SDA = 21;
constexpr int PIN_I2C_SCL = 22;
constexpr int PIN_PULSE_EXPRESS_RESET = 18;
constexpr int PIN_PULSE_EXPRESS_MFIO = 19;

constexpr int PIN_DS18B20_SKIN_DATA = 25;
constexpr int PIN_DS18B20_AMBIENT_DATA = 26;
constexpr size_t DS18B20_MAX_SENSORS = 2;
constexpr uint8_t DS18B20_FAMILY_CODE = 0x28;
constexpr uint32_t DS18B20_SAMPLE_RATE_HZ = 1;
constexpr uint32_t DS18B20_SAMPLE_PERIOD_MS = 1000;
constexpr uint32_t DS18B20_CONVERSION_TIME_MS = 750;

constexpr int PIN_ECG_OUT = 34;
constexpr int PIN_ECG_LO_PLUS = 35;
constexpr int PIN_ECG_LO_MINUS = 32;
constexpr bool AD8232_PRESENT = false;

constexpr uint32_t ECG_SAMPLE_RATE_HZ = 500;
constexpr size_t ECG_SAMPLES_PER_PACKET = 50;

constexpr uint32_t PPG_SAMPLE_RATE_HZ = 100;
constexpr size_t PPG_SAMPLES_PER_PACKET = 32;

BluetoothSerial SerialBT;
PulseExpress pulseExpress(
  PIN_PULSE_EXPRESS_RESET,
  PIN_PULSE_EXPRESS_MFIO,
  Wire
);

OneWire ds18b20SkinBus(PIN_DS18B20_SKIN_DATA);
OneWire ds18b20AmbientBus(PIN_DS18B20_AMBIENT_DATA);

OneWire *const ds18b20Buses[DS18B20_MAX_SENSORS] = {
  &ds18b20SkinBus,
  &ds18b20AmbientBus
};

const char *const ds18b20Labels[DS18B20_MAX_SENSORS] = {
  "skin",
  "ambient"
};

uint32_t packetNumber = 0;
int64_t epochOffsetUs = 0;
bool clockSynced = false;
char commandBuffer[48];
size_t commandLength = 0;
bool pulseExpressReady = false;
uint32_t debugStartMs = 0;
uint32_t debugPpgSamples = 0;
uint32_t debugEcgSamples = 0;
uint32_t debugRed = 0;
uint32_t debugIr = 0;
uint16_t debugEcg = 0;
uint8_t debugLeadOff = 0;
bool haveDebugPpg = false;
uint32_t lastDebugPpgMs = 0;

struct EcgChunk {
  uint64_t firstMonotonicUs;
  uint16_t samples[ECG_SAMPLES_PER_PACKET];
  uint8_t leadOff;
};

QueueHandle_t ecgQueue = nullptr;
volatile uint32_t droppedEcgChunks = 0;

struct Ds18b20Sensor {
  uint8_t address[8]{};
  int16_t raw1Over16C = 0;
  uint8_t resolutionBits = 0;
  bool present = false;
  bool valid = false;
};

Ds18b20Sensor temperatureSensors[DS18B20_MAX_SENSORS];
bool temperatureConversionInProgress = false;
uint32_t lastTemperatureConversionStartMs = 0;
uint64_t latestTemperatureMonotonicUs = 0;

void updateConnectionState() {
  static bool previous = false;
  const bool connected = SerialBT.hasClient();
  if (!connected) {
    clockSynced = false;
    commandLength = 0;
  }
  if (connected != previous) {
    Serial.println(connected ? "Bluetooth client connected; waiting for clock sync"
    : "Bluetooth client disconnected");
    previous = connected;
  }
}

void printVitalsDebug() {
  const uint32_t now = millis();
  const uint32_t elapsed = now - debugStartMs;
  if (elapsed < 1000) return;
  Serial.printf("[VITALS] PPG=%.0f samples/s | hub=%s | ",
                debugPpgSamples * 1000.0 / elapsed,
                pulseExpressReady ? "raw mode" : "unavailable");
  if (haveDebugPpg && now - lastDebugPpgMs < 2000) {
    Serial.printf("red=%lu IR=%lu | ", static_cast<unsigned long>(debugRed),
                  static_cast<unsigned long>(debugIr));
  } else {
    Serial.print("red/IR=no recent sample | ");
  }
  for (size_t i = 0; i < DS18B20_MAX_SENSORS; ++i) {
    Serial.print(ds18b20Labels[i]);
    if (temperatureSensors[i].present && temperatureSensors[i].valid) {
      Serial.printf("=%.2f C | ", temperatureSensors[i].raw1Over16C / 16.0);
    } else {
      Serial.print("=unavailable | ");
    }
  }
  if (AD8232_PRESENT) {
    Serial.printf("ECG=%.0f samples/s ADC=%u lead_off=%u dropped=%lu | ",
                  debugEcgSamples * 1000.0 / elapsed,
                  static_cast<unsigned>(debugEcg), static_cast<unsigned>(debugLeadOff),
                  static_cast<unsigned long>(droppedEcgChunks));
  } else {
    Serial.print("ECG=disabled | ");
  }
  Serial.printf("BT=%s sync=%s | HR/SpO2=not calculated in raw mode\n",
                SerialBT.hasClient() ? "connected" : "disconnected",
                clockSynced ? "yes" : "waiting");
  debugStartMs = now;
  debugPpgSamples = 0;
  debugEcgSamples = 0;
}

uint64_t synchronizedTimestamp(uint64_t monotonicUs) {
  if (!clockSynced) {
    return monotonicUs;
  }

  return static_cast<uint64_t>(
    static_cast<int64_t>(monotonicUs) + epochOffsetUs
  );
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
      } else if (
        sscanf(commandBuffer, "OFFSET,%lld", &receivedOffset) == 1
      ) {
        epochOffsetUs = static_cast<int64_t>(receivedOffset);
        clockSynced = true;
        Serial.println("Clock synchronized by host");
      }

      commandLength = 0;
    } else if (
      c != '\r' &&
      commandLength < sizeof(commandBuffer) - 1
    ) {
      commandBuffer[commandLength++] = c;
    }
  }
}

void appendRomAddress(String &json, const uint8_t *address) {
  static constexpr char HEX_DIGITS[] = "0123456789ABCDEF";

  for (size_t i = 0; i < 8; ++i) {
    json += HEX_DIGITS[(address[i] >> 4) & 0x0F];
    json += HEX_DIGITS[address[i] & 0x0F];
  }
}

void printRomAddress(const uint8_t *address) {
  for (size_t i = 0; i < 8; ++i) {
    if (address[i] < 16) {
      Serial.print('0');
    }
    Serial.print(address[i], HEX);
  }
}

bool discoverDs18b20OnBus(
  OneWire &bus,
  Ds18b20Sensor &sensor,
  const char *label,
  int pin
) {
  uint8_t address[8];
  sensor.present = false;
  sensor.valid = false;
  bus.reset_search();

  while (bus.search(address)) {
    if (OneWire::crc8(address, 7) != address[7]) {
      Serial.println("Ignoring 1-Wire device with invalid ROM CRC");
      continue;
    }

    if (address[0] != DS18B20_FAMILY_CODE) {
      Serial.println("Ignoring non-DS18B20 1-Wire device");
      continue;
    }

    memcpy(sensor.address, address, 8);
    sensor.present = true;

    Serial.print("DS18B20 ");
    Serial.print(label);
    Serial.print(" GPIO");
    Serial.print(pin);
    Serial.print(" ROM=");
    printRomAddress(address);
    Serial.println();

    return true;
  }

  Serial.print("DS18B20 warning: no ");
  Serial.print(label);
  Serial.print(" sensor found on GPIO");
  Serial.println(pin);

  return false;
}

void discoverDs18b20Sensors() {
  discoverDs18b20OnBus(
    ds18b20SkinBus,
    temperatureSensors[0],
    "skin",
    PIN_DS18B20_SKIN_DATA
  );

  discoverDs18b20OnBus(
    ds18b20AmbientBus,
    temperatureSensors[1],
    "ambient",
    PIN_DS18B20_AMBIENT_DATA
  );
}

bool hasDs18b20Sensor() {
  for (size_t i = 0; i < DS18B20_MAX_SENSORS; ++i) {
    if (temperatureSensors[i].present) {
      return true;
    }
  }
  return false;
}

bool startDs18b20Conversion() {
  if (!hasDs18b20Sensor()) {
    return false;
  }

  lastTemperatureConversionStartMs = millis();
  bool started = false;

  for (size_t i = 0; i < DS18B20_MAX_SENSORS; ++i) {
    if (!temperatureSensors[i].present) {
      continue;
    }

    OneWire &bus = *ds18b20Buses[i];

    if (!bus.reset()) {
      temperatureSensors[i].valid = false;
      continue;
    }

    bus.select(temperatureSensors[i].address);
    bus.write(0x44);
    started = true;
  }

  temperatureConversionInProgress = started;
  return started;
}

bool readDs18b20Raw(OneWire &bus, Ds18b20Sensor &sensor) {
  uint8_t scratchpad[9];

  if (!bus.reset()) {
    return false;
  }

  bus.select(sensor.address);
  bus.write(0xBE);

  for (size_t i = 0; i < sizeof(scratchpad); ++i) {
    scratchpad[i] = bus.read();
  }

  if (OneWire::crc8(scratchpad, 8) != scratchpad[8]) {
    return false;
  }

  sensor.raw1Over16C = static_cast<int16_t>(
    (static_cast<uint16_t>(scratchpad[1]) << 8) |
    scratchpad[0]
  );

  sensor.resolutionBits =
  9 + ((scratchpad[4] >> 5) & 0x03);

  return true;
}

bool updateDs18b20Sampling() {
  if (!hasDs18b20Sensor()) {
    return false;
  }

  const uint32_t nowMs = millis();

  if (temperatureConversionInProgress) {
    if (
      static_cast<uint32_t>(
        nowMs - lastTemperatureConversionStartMs
      ) < DS18B20_CONVERSION_TIME_MS
    ) {
      return false;
    }

    for (size_t i = 0; i < DS18B20_MAX_SENSORS; ++i) {
      if (!temperatureSensors[i].present) {
        continue;
      }

      temperatureSensors[i].valid =
      readDs18b20Raw(
        *ds18b20Buses[i],
        temperatureSensors[i]
      );

      if (!temperatureSensors[i].valid) {
        Serial.print("DS18B20 ");
        Serial.print(ds18b20Labels[i]);
        Serial.print(" read/CRC failure for ROM ");
        printRomAddress(temperatureSensors[i].address);
        Serial.println();
      }
    }

    latestTemperatureMonotonicUs = esp_timer_get_time();
    temperatureConversionInProgress = false;
    return true;
  }

  if (
    static_cast<uint32_t>(
      nowMs - lastTemperatureConversionStartMs
    ) >= DS18B20_SAMPLE_PERIOD_MS
  ) {
    startDs18b20Conversion();
  }

  return false;
}

void ecgSamplerTask(void *) {
  TickType_t lastWake = xTaskGetTickCount();
  const TickType_t samplePeriod = pdMS_TO_TICKS(2);

  while (true) {
    EcgChunk chunk{};

    for (size_t i = 0; i < ECG_SAMPLES_PER_PACKET; ++i) {
      if (i == 0) {
        chunk.firstMonotonicUs = esp_timer_get_time();
      }

      chunk.samples[i] =
      static_cast<uint16_t>(analogRead(PIN_ECG_OUT));

      chunk.leadOff =
      (digitalRead(PIN_ECG_LO_PLUS) ? 0x01 : 0) |
      (digitalRead(PIN_ECG_LO_MINUS) ? 0x02 : 0);

      vTaskDelayUntil(&lastWake, samplePeriod);
    }

    if (xQueueSend(ecgQueue, &chunk, 0) != pdTRUE) {
      ++droppedEcgChunks;
    }
  }
}

void appendUnsignedArray(
  String &json,
  const PulseExpressRawSample *samples,
  size_t count,
  bool red
) {
  for (size_t i = 0; i < count; ++i) {
    if (i != 0) {
      json += ',';
    }

    const uint32_t value =
    red ? samples[i].red : samples[i].ir;

    json += String(static_cast<unsigned long>(value));
  }
}

void appendUint64(String &json, uint64_t value) {
  char buffer[32];

  snprintf(
    buffer,
    sizeof(buffer),
           "%llu",
           static_cast<unsigned long long>(value)
  );

  json += buffer;
}

void sendVitalsJson(
  const EcgChunk *ecg,
  const PulseExpressRawSample *ppgSamples,
  size_t ppgCount,
  uint64_t ppgFirstMonotonicUs,
  bool includeTemperature
) {
  if (!SerialBT.hasClient() || !clockSynced) {
    return;
  }

  const bool hasPpg =
  ppgSamples != nullptr && ppgCount > 0;

  const bool hasTemperature =
  includeTemperature && hasDs18b20Sensor();

  if (
    ecg == nullptr &&
    !hasPpg &&
    !hasTemperature
  ) {
    return;
  }

  const uint64_t firstMonotonicUs =
  ecg != nullptr
  ? ecg->firstMonotonicUs
  : (hasPpg
  ? ppgFirstMonotonicUs
  : latestTemperatureMonotonicUs);

  const uint64_t firstTimestamp =
  synchronizedTimestamp(firstMonotonicUs);

  String json;
  json.reserve(1800);

  json += "{\"sensor_type\":\"vitals\",\"packet_number\":";
  json += String(packetNumber++);

  json += ",\"first_sample_timestamp_us\":";
  appendUint64(json, firstTimestamp);

  json +=
  ",\"timestamp_clock\":\"unix_us\","
  "\"timestamp_source\":\"";

  if (ecg != nullptr) {
    json += "ecg";
  } else if (hasPpg) {
    json += "ppg_estimated_from_fifo_read";
  } else {
    json += "ds18b20_conversion_complete";
  }

  json += "\",\"ecg_sample_rate_hz\":";
  json += String(ECG_SAMPLE_RATE_HZ);

  json += ",\"ecg_samples\":[";
  if (ecg != nullptr) {
    for (size_t i = 0; i < ECG_SAMPLES_PER_PACKET; ++i) {
      if (i != 0) {
        json += ',';
      }
      json += String(ecg->samples[i]);
    }
  }
  json += ']';

  json += ",\"lead_off\":";
  json += ecg != nullptr
  ? String(ecg->leadOff)
  : "null";

  json += ",\"ppg_sample_rate_hz\":";
  json += String(PPG_SAMPLE_RATE_HZ);

  json += ",\"ppg_first_sample_timestamp_us\":";
  if (hasPpg) {
    appendUint64(
      json,
      synchronizedTimestamp(ppgFirstMonotonicUs)
    );
  } else {
    json += "null";
  }

  json += ",\"ppg_red\":[";
  if (hasPpg) {
    appendUnsignedArray(
      json,
      ppgSamples,
      ppgCount,
      true
    );
  }

  json += "],\"ppg_ir\":[";
  if (hasPpg) {
    appendUnsignedArray(
      json,
      ppgSamples,
      ppgCount,
      false
    );
  }
  json += ']';

  json += ",\"ds18b20_sample_rate_hz\":";
  json += String(DS18B20_SAMPLE_RATE_HZ);

  json += ",\"ds18b20_sample_timestamp_us\":";
  if (hasTemperature) {
    appendUint64(
      json,
      synchronizedTimestamp(
        latestTemperatureMonotonicUs
      )
    );
  } else {
    json += "null";
  }

  json += ",\"ds18b20_sensor_labels\":[";
  if (hasTemperature) {
    for (size_t i = 0; i < DS18B20_MAX_SENSORS; ++i) {
      if (i != 0) {
        json += ',';
      }

      json += '\"';
      json += ds18b20Labels[i];
      json += '\"';
    }
  }
  json += ']';

  json += ",\"ds18b20_rom_hex\":[";
  if (hasTemperature) {
    for (size_t i = 0; i < DS18B20_MAX_SENSORS; ++i) {
      if (i != 0) {
        json += ',';
      }

      if (temperatureSensors[i].present) {
        json += '\"';
        appendRomAddress(
          json,
          temperatureSensors[i].address
        );
        json += '\"';
      } else {
        json += "null";
      }
    }
  }
  json += ']';

  json += ",\"ds18b20_raw_1_16_c\":[";
  if (hasTemperature) {
    for (size_t i = 0; i < DS18B20_MAX_SENSORS; ++i) {
      if (i != 0) {
        json += ',';
      }

      if (temperatureSensors[i].valid) {
        json += String(
          temperatureSensors[i].raw1Over16C
        );
      } else {
        json += "null";
      }
    }
  }
  json += ']';

  json += ",\"ds18b20_valid\":[";
  if (hasTemperature) {
    for (size_t i = 0; i < DS18B20_MAX_SENSORS; ++i) {
      if (i != 0) {
        json += ',';
      }

      json += temperatureSensors[i].valid
      ? "true"
      : "false";
    }
  }
  json += ']';

  json += ",\"ds18b20_resolution_bits\":[";
  if (hasTemperature) {
    for (size_t i = 0; i < DS18B20_MAX_SENSORS; ++i) {
      if (i != 0) {
        json += ',';
      }

      if (temperatureSensors[i].valid) {
        json += String(
          temperatureSensors[i].resolutionBits
        );
      } else {
        json += "null";
      }
    }
  }
  json += ']';

  json +=
  ",\"heart_rate_bpm\":null,"
  "\"spo2_percent\":null,"
  "\"spo2_confidence_percent\":null,"
  "\"ppg_measurement_timestamp_us\":null";

  json += ",\"dropped_ecg_chunks\":";
  json += String(droppedEcgChunks);

  json += '}';

  SerialBT.println(json);
}

void setup() {
  Serial.begin(115200);

  Wire.begin(PIN_I2C_SDA, PIN_I2C_SCL);
  Wire.setClock(100000);

  // Use the backward-compatible SSP API, then explicitly select NoInputNoOutput.
  // This works with the Arduino-ESP32 2.x core pinned in platformio.ini.
  SerialBT.enableSSP();
  SerialBT.onAuthComplete([](bool success) {
    Serial.printf("[BT] Authentication: %s\n", success ? "SUCCESS" : "FAILED");
  });
  if (!SerialBT.begin("VitalMind-Vitals")) {
    Serial.println("Bluetooth failed to start");
    while (true) delay(1000);
  }
  esp_bt_io_cap_t btIoCapability = ESP_BT_IO_CAP_NONE;
  const esp_err_t btSecurityStatus = esp_bt_gap_set_security_param(
    ESP_BT_SP_IOCAP_MODE, &btIoCapability, sizeof(btIoCapability));
  if (btSecurityStatus != ESP_OK) {
    Serial.printf("[BT] Pairing configuration failed: %d\n", btSecurityStatus);
    while (true) delay(1000);
  }

  // Pairing cleanup is disabled because this Arduino-ESP32 BluetoothSerial
  // version does not provide deleteAllBondedDevices() or
  // getNumberOfBondedDevices().
  Serial.println("[BT] SSP NoInputNoOutput ready: VitalMind-Vitals");

  const PulseExpressStatus beginStatus = pulseExpress.begin();
  Serial.printf("Pulse Express begin: 0x%02X\n", static_cast<uint8_t>(beginStatus));
  if (beginStatus == PulseExpressStatus::Ok) {
    const auto version = pulseExpress.version();
    Serial.printf("Hub firmware: %u.%u.%u\n", version.major, version.minor, version.patch);
    const PulseExpressStatus modeStatus = pulseExpress.startRaw();
    Serial.printf("Pulse Express startRaw: 0x%02X\n", static_cast<uint8_t>(modeStatus));
    pulseExpressReady = modeStatus == PulseExpressStatus::Ok;
  }
  if (!pulseExpressReady) {
    Serial.println("PPG unavailable; continuing DS18B20/optional ECG tests.");
  }

  discoverDs18b20Sensors();
  startDs18b20Conversion();

  if (AD8232_PRESENT) {
    analogReadResolution(12);
    analogSetPinAttenuation(
      PIN_ECG_OUT,
      ADC_11db
    );

    pinMode(PIN_ECG_LO_PLUS, INPUT);
    pinMode(PIN_ECG_LO_MINUS, INPUT);

    ecgQueue =
    xQueueCreate(8, sizeof(EcgChunk));

    xTaskCreatePinnedToCore(
      ecgSamplerTask,
      "ecg-sampler",
      4096,
      nullptr,
      2,
      nullptr,
      1
    );
  }

  debugStartMs = millis();
  Serial.println(
    "Raw PPG + DS18B20 test started; "
    "pair VitalMind-Vitals"
  );
}

void loop() {
  updateConnectionState();
  printVitalsDebug();
  handleBluetoothCommands();

  const bool haveNewTemperatureSample =
  updateDs18b20Sampling();

  while (pulseExpressReady) {
    PulseExpressRawSample raw[PPG_SAMPLES_PER_PACKET];
    size_t count = 0;

    const PulseExpressStatus status =
    pulseExpress.readRaw(
      raw,
      PPG_SAMPLES_PER_PACKET,
      &count,
      true
    );

    if (status == PulseExpressStatus::Ok) {
      if (count == 0) {
        break;
      }

      debugPpgSamples += count;
      debugRed = raw[count - 1].red;
      debugIr = raw[count - 1].ir;
      haveDebugPpg = true;
      lastDebugPpgMs = millis();
      const uint64_t readCompleteUs =
      esp_timer_get_time();

      const uint64_t spanUs =
      (
        static_cast<uint64_t>(count - 1) *
        1000000ULL
      ) / PPG_SAMPLE_RATE_HZ;

      const uint64_t firstUs =
      readCompleteUs - spanUs;

      sendVitalsJson(
        nullptr,
        raw,
        count,
        firstUs,
        false
      );

      if (count < PPG_SAMPLES_PER_PACKET) {
        break;
      }

      handleBluetoothCommands();
      continue;
    }

    if (
      status !=
      PulseExpressStatus::NoDataAvailable
    ) {
      static uint32_t lastErrorMs = 0;
      if (millis() - lastErrorMs >= 1000) {
        Serial.printf("Pulse Express raw read error: 0x%02X\n", static_cast<uint8_t>(status));
        lastErrorMs = millis();
      }
      delay(5);
    }

    break;
  }

  if (AD8232_PRESENT) {
    EcgChunk chunk;

    while (
      xQueueReceive(ecgQueue, &chunk, 0) ==
      pdTRUE
    ) {
      debugEcgSamples += ECG_SAMPLES_PER_PACKET;
      debugEcg = chunk.samples[ECG_SAMPLES_PER_PACKET - 1];
      debugLeadOff = chunk.leadOff;
      sendVitalsJson(
        &chunk,
        nullptr,
        0,
        0,
        false
      );
    }
  }

  if (haveNewTemperatureSample) {
    sendVitalsJson(
      nullptr,
      nullptr,
      0,
      0,
      true
    );
  }
}
