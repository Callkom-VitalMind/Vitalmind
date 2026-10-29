#pragma once

// Set to your oximeter's advertised BLE address to bind to a particular unit.
// Leave empty for discovery by the supplied service UUID or Mike/SpO2 name.
// The selected address is printed at 115200 baud; verify it before deployment.
constexpr char CONTROL_D_BLE_ADDRESS[] = "";
constexpr char CONTROL_D_SERVICE_UUID[] = "49535343-fe7d-4ae5-8fa9-9fafd205e455";
constexpr char CONTROL_D_NOTIFY_UUID[] = "49535343-1e4d-4bd9-ba61-23c647249616";
constexpr uint32_t CONTROL_D_PUBLISH_INTERVAL_MS = 1000;
constexpr uint64_t CONTROL_D_STALE_US = 3000000ULL;
constexpr uint64_t CONTROL_D_RECONNECT_US = 10000000ULL;
