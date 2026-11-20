/* VitalMind biosignal node, schema v2.
 * Control D BLE processed pulse/SpO2 -> Bluetooth Classic SPP -> Jetson.
 * Two existing DS18B20 channels and optional AD8232 are retained.
 * No Pulse Express library, raw PPG, Wi-Fi, vendor app or cloud connection.
 * Supports Arduino-ESP32 2.x and 3.x BLE APIs; platformio.ini pins 2.0.17.
 */
#include <Arduino.h>
#include <esp_arduino_version.h>
#include <BluetoothSerial.h>
#include <esp_gap_bt_api.h>
#include <OneWire.h>
#include <esp_timer.h>
#include <freertos/FreeRTOS.h>
#include <freertos/queue.h>
#include <freertos/task.h>
#include <BLEDevice.h>
#include "ControlDBci.h"
#include "ControlDConfig.h"

// Forward declarations also support Arduino's generated function prototypes.
struct EcgChunk;
struct OximeterSnapshot;

#if !defined(CONFIG_BT_SPP_ENABLED)
#error "This sketch requires an original ESP32 with Bluetooth Classic SPP."
#endif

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

BluetoothSerial SerialBT;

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
uint32_t debugStartMs = 0;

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


struct OximeterSnapshot {
  bool connected = false;
  ControlDReading reading{};
  uint64_t receivedUs = 0;
  uint64_t frameNumber = 0;
};

portMUX_TYPE oximeterMux = portMUX_INITIALIZER_UNLOCKED;
OximeterSnapshot oximeter;
ControlDBci bci;

OximeterSnapshot copyOximeter() {
  portENTER_CRITICAL(&oximeterMux);
  OximeterSnapshot result = oximeter;
  portEXIT_CRITICAL(&oximeterMux);
  return result;
}

void clearOximeter(bool connected) {
  portENTER_CRITICAL(&oximeterMux);
  oximeter.connected = connected;
  oximeter.receivedUs = 0;
  oximeter.reading = ControlDReading{};
  bci.reset();
  portEXIT_CRITICAL(&oximeterMux);
}

const char *oximeterStatus(const OximeterSnapshot &sample, uint64_t nowUs) {
  if (!sample.connected) return "disconnected";
  if (!sample.receivedUs) return "waiting";
  if (nowUs - sample.receivedUs >= CONTROL_D_STALE_US) return "stale";
  return sample.reading.valid ? "valid" : "invalid";
}

void notifyControlD(BLERemoteCharacteristic *, uint8_t *data, size_t length, bool) {
  // Never do SPP writes, JSON construction or blocking operations here.
  const uint64_t receivedUs = esp_timer_get_time();
  portENTER_CRITICAL(&oximeterMux);
  for (size_t i = 0; i < length; ++i) {
    ControlDReading reading;
    if (bci.feed(data[i], reading)) {
      oximeter.reading = reading;
      oximeter.receivedUs = receivedUs;
      ++oximeter.frameNumber;
    }
  }
  portEXIT_CRITICAL(&oximeterMux);
}

class ControlDClientCallbacks : public BLEClientCallbacks {
  void onConnect(BLEClient *) override {}
  void onDisconnect(BLEClient *) override {
    clearOximeter(false);
  }
};

bool isControlD(BLEAdvertisedDevice &device) {
  if (CONTROL_D_BLE_ADDRESS[0]) {
    return device.getAddress().equals(BLEAddress(CONTROL_D_BLE_ADDRESS));
  }
  const std::string name(device.getName().c_str());
  return (device.haveServiceUUID() && device.isAdvertisingService(BLEUUID(CONTROL_D_SERVICE_UUID)))
      || name.find("Mike") != std::string::npos || name.find("SpO2") != std::string::npos;
}

void controlDWorker(void *) {
  BLEClient *client = BLEDevice::createClient();  // Reuse one client across retries.
  static ControlDClientCallbacks callbacks;
  client->setClientCallbacks(&callbacks);
  BLEScan *scanner = BLEDevice::getScan();
  scanner->setActiveScan(true);
  scanner->setInterval(160);
  scanner->setWindow(80);
  uint64_t connectedAtUs = 0;
  for (;;) {
    if (client->isConnected()) {
      OximeterSnapshot current = copyOximeter();
      const uint64_t latest = current.receivedUs ? current.receivedUs : connectedAtUs;
      if (esp_timer_get_time() - latest >= CONTROL_D_RECONNECT_US) {
        Serial.println("[Control D] No BCI frames for 10s; reconnecting");
        client->disconnect();
      }
      vTaskDelay(pdMS_TO_TICKS(250));
      continue;
    }
    clearOximeter(false);
    scanner->clearResults();
    // Scans/connections can block; they run here, never in the sensor/SPP loop.
    // Core 3.x returns a scanner-owned pointer; core 2.x returns by value.
#if ESP_ARDUINO_VERSION_MAJOR >= 3
    BLEScanResults *results = scanner->start(3, false);
#else
    BLEScanResults scanResults = scanner->start(3, false);
    BLEScanResults *results = &scanResults;
#endif
    for (int i = 0; results && i < results->getCount(); ++i) {
      BLEAdvertisedDevice device = results->getDevice(i);
      if (!isControlD(device)) continue;
      Serial.printf("[Control D] Connecting %s (%s)\n",
                    device.getAddress().toString().c_str(), device.getName().c_str());
      if (!client->connect(&device)) continue;
      // Core 2.0.17 retains a client's cached service objects after disconnect.
      // Rediscover on every connection so handles/callbacks use the new session.
      client->getServices();
      BLERemoteService *service = client->getService(BLEUUID(CONTROL_D_SERVICE_UUID));
      BLERemoteCharacteristic *characteristic = service
          ? service->getCharacteristic(BLEUUID(CONTROL_D_NOTIFY_UUID)) : nullptr;
      if (!characteristic || !characteristic->canNotify()) {
        Serial.println("[Control D] Expected notify characteristic unavailable");
        client->disconnect();
        break;  // Let the asynchronous disconnect complete before another attempt.
      }
      clearOximeter(true);
      connectedAtUs = esp_timer_get_time();
      characteristic->registerForNotify(notifyControlD);
      Serial.println("[Control D] Notifications requested; waiting for BCI frames");
      break;
    }
    scanner->clearResults();
    vTaskDelay(pdMS_TO_TICKS(1000));
  }
}

void printVitalsDebug() {
  if (millis() - debugStartMs < 1000) return;
  OximeterSnapshot sample = copyOximeter();
  const char *status = oximeterStatus(sample, esp_timer_get_time());
  Serial.printf("[VITALS] Control D=%s", status);
  if (!strcmp(status, "valid")) {
    Serial.printf(" HR=%u bpm SpO2=%u%%", sample.reading.pulse, sample.reading.spo2);
  }
  Serial.printf(" | BT=%s sync=%s ECG=%s\n", SerialBT.hasClient() ? "connected" : "disconnected",
                clockSynced ? "yes" : "waiting", AD8232_PRESENT ? "enabled" : "disabled");
  debugStartMs = millis();
}

bool sendVitalsJson(const EcgChunk *ecg, bool includeTemperature,
                    const OximeterSnapshot &sample, bool includeReading, uint64_t nowUs) {
  if (!SerialBT.hasClient() || !clockSynced) return false;
  const bool hasTemperature = includeTemperature && hasDs18b20Sensor();
  const char *status = oximeterStatus(sample, nowUs);
  includeReading = includeReading && sample.connected && sample.receivedUs
      && nowUs - sample.receivedUs < CONTROL_D_STALE_US;
  const uint64_t firstMonotonicUs = ecg ? ecg->firstMonotonicUs
      : hasTemperature ? latestTemperatureMonotonicUs
      : includeReading ? sample.receivedUs : nowUs;
  String json;
  json.reserve(1400);
  json = "{\"schema_version\":2,\"sensor_type\":\"vitals\",\"packet_number\":";
  json += String(packetNumber++);
  json += ",\"first_sample_timestamp_us\":";
  appendUint64(json, synchronizedTimestamp(firstMonotonicUs));
  json += ",\"timestamp_clock\":\"unix_us\",\"timestamp_source\":\"";
  json += ecg ? "ecg" : hasTemperature ? "ds18b20_conversion_complete"
      : includeReading ? "control_d_ble_receive" : "oximeter_status";
  json += "\",\"vitals_source\":\"control_d\",\"oximeter_connected\":";
  json += sample.connected ? "true" : "false";
  json += ",\"oximeter_status\":\"";
  json += status;
  json += "\",\"oximeter_reading_id\":";
  if (includeReading) appendUint64(json, sample.frameNumber); else json += "null";
  json += ",\"vitals_measurement_timestamp_us\":";
  if (includeReading) appendUint64(json, synchronizedTimestamp(sample.receivedUs)); else json += "null";
  json += ",\"heart_rate_bpm\":";
  if (includeReading && sample.reading.valid) json += String(sample.reading.pulse); else json += "null";
  json += ",\"spo2_percent\":";
  if (includeReading && sample.reading.valid) json += String(sample.reading.spo2); else json += "null";
  json += ",\"spo2_confidence_percent\":null,\"ecg_sample_rate_hz\":";
  json += String(ECG_SAMPLE_RATE_HZ);
  json += ",\"ecg_samples\":[";
  if (ecg) {
    for (size_t i = 0; i < ECG_SAMPLES_PER_PACKET; ++i) {
      if (i) json += ',';
      json += String(ecg->samples[i]);
    }
  }
  json += "],\"lead_off\":";
  json += ecg ? String(ecg->leadOff) : "null";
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


  json += ",\"dropped_ecg_chunks\":";
  json += String(droppedEcgChunks);
  json += '}';
  return SerialBT.println(json) > 0;
}

void setup() {
  Serial.begin(115200);
  SerialBT.enableSSP();
  SerialBT.onAuthComplete([](bool success) {
    Serial.printf("[BT] Authentication: %s\n", success ? "SUCCESS" : "FAILED");
  });
  // In pinned core 2.0.17 btStart() uses BTDM. Do not release BLE memory.
  if (!SerialBT.begin("VitalMind-Vitals")) {
    Serial.println("SPP start failed");
    while (true) delay(1000);
  }
  BLEDevice::init("VitalMind-Vitals");
  esp_bt_io_cap_t capability = ESP_BT_IO_CAP_NONE;
  if (esp_bt_gap_set_security_param(ESP_BT_SP_IOCAP_MODE, &capability, sizeof(capability)) != ESP_OK) {
    Serial.println("SPP pairing configuration failed");
    while (true) delay(1000);
  }
  discoverDs18b20Sensors();
  startDs18b20Conversion();
  if (AD8232_PRESENT) {
    analogReadResolution(12);
    analogSetPinAttenuation(PIN_ECG_OUT, ADC_11db);
    pinMode(PIN_ECG_LO_PLUS, INPUT);
    pinMode(PIN_ECG_LO_MINUS, INPUT);
    ecgQueue = xQueueCreate(8, sizeof(EcgChunk));
    if (!ecgQueue || xTaskCreatePinnedToCore(ecgSamplerTask, "ecg-sampler", 4096,
                                            nullptr, 2, nullptr, 1) != pdPASS) {
      Serial.println("ECG task allocation failed");
      while (true) delay(1000);
    }
  }
  if (xTaskCreatePinnedToCore(controlDWorker, "control-d-ble", 8192,
                              nullptr, 1, nullptr, 0) != pdPASS) {
    Serial.println("Control D task allocation failed");
    while (true) delay(1000);
  }
  debugStartMs = millis();
  Serial.println("Control D acquisition started. Pair Jetson with VitalMind-Vitals.");
}

void loop() {
  updateConnectionState();
  handleBluetoothCommands();
  printVitalsDebug();
  const bool newTemperature = updateDs18b20Sampling();
  OximeterSnapshot sample = copyOximeter();
  const uint64_t nowUs = esp_timer_get_time();
  if (AD8232_PRESENT) {
    EcgChunk chunk;
    while (xQueueReceive(ecgQueue, &chunk, 0) == pdTRUE) {
      sendVitalsJson(&chunk, false, sample, false, nowUs);
    }
  }
  if (newTemperature) sendVitalsJson(nullptr, true, sample, false, nowUs);
  static uint32_t lastPublishMs = 0;
  static uint64_t lastFrameSent = 0;
  static const char *lastStatus = "";
  const char *status = oximeterStatus(sample, nowUs);
  if (strcmp(lastStatus, status) || millis() - lastPublishMs >= CONTROL_D_PUBLISH_INTERVAL_MS) {
    const bool newReading = sample.frameNumber != lastFrameSent;
    if (sendVitalsJson(nullptr, false, sample, newReading, nowUs)) {
      lastPublishMs = millis();
      lastStatus = status;
      lastFrameSent = sample.frameNumber;
    }
  }
  delay(1);
}
