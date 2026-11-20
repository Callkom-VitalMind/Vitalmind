"""Control D device readings: validation, ordering and expiry; no PPG estimation."""
import math
import time


SCHEMA_VERSION = 2
STALE_S = 3.0
STATUSES = {"waiting", "valid", "invalid", "disconnected", "stale"}


def integer(value, name, minimum=0):
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ValueError(f"{name} must be an integer >= {minimum}")
    return value


def number(value, name, low, high):
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not math.isfinite(value) or not low <= value <= high):
        raise ValueError(f"{name} must be finite and in [{low}, {high}]")
    return float(value)


def validate_packet(packet):
    """Reject old raw-PPG firmware rather than accidentally logging its arrays."""
    if any(key.startswith("ppg_") or key in {"red_raw", "ir_raw"} for key in packet):
        raise ValueError("Raw PPG/old schema is unsupported; upload Control D firmware")
    if packet.get("schema_version") != SCHEMA_VERSION or packet.get("sensor_type") != "vitals":
        raise ValueError("Expected schema_version=2, sensor_type=vitals")
    integer(packet.get("packet_number"), "packet_number")
    integer(packet.get("first_sample_timestamp_us"), "first_sample_timestamp_us", 1)
    if packet.get("timestamp_clock") != "unix_us":
        raise ValueError("Vitals timestamps must be synchronized unix_us")
    if packet.get("vitals_source") != "control_d":
        raise ValueError("Expected vitals_source=control_d")
    if not isinstance(packet.get("oximeter_connected"), bool):
        raise ValueError("oximeter_connected must be boolean")
    status = packet.get("oximeter_status")
    if status not in STATUSES:
        raise ValueError("Unknown oximeter_status")
    if (not packet["oximeter_connected"]) != (status == "disconnected"):
        raise ValueError("Inconsistent connection/status")
    stamp, identity = (packet.get("vitals_measurement_timestamp_us"),
                       packet.get("oximeter_reading_id"))
    hr, spo2 = packet.get("heart_rate_bpm"), packet.get("spo2_percent")
    confidence = packet.get("spo2_confidence_percent")
    # Control D BCI packets do not provide a calibrated confidence percentage.
    if confidence is not None:
        raise ValueError("Control D confidence must be null")
    if stamp is None:
        if identity is not None or hr is not None or spo2 is not None:
            raise ValueError("Values/reading ID require a measurement timestamp")
        return None
    integer(stamp, "vitals_measurement_timestamp_us", 1)
    integer(identity, "oximeter_reading_id", 1)
    if status not in {"valid", "invalid"}:
        raise ValueError("Only fresh valid/invalid BLE frames are reading events")
    valid = status == "valid"
    if valid:
        hr = number(hr, "heart_rate_bpm", 1, 254)
        spo2 = number(spo2, "spo2_percent", 1, 100)
    elif hr is not None or spo2 is not None:
        raise ValueError("Invalid reading values must be null")
    return dict(timestamp_us=stamp, reading_id=identity, heart_rate_bpm=hr,
                spo2_percent=spo2, spo2_confidence_percent=None, valid=valid,
                status=status, source="control_d", timing_basis="esp32_ble_receive")


class PacketSequence:
    def __init__(self):
        self.previous = None
        self.restarted = False

    def accept(self, number):
        self.restarted = self.previous is not None and number == 0 and self.previous > 0
        if self.previous is not None and number <= self.previous and not self.restarted:
            return False
        self.previous = number
        return True


class ProcessedVitals:
    """Device readings expire independently of ECG/temperature/status packets."""
    def __init__(self, clock=time.monotonic, epoch_clock=time.time):
        self.clock, self.epoch_clock = clock, epoch_clock
        self.sequence = PacketSequence()
        self._clear()

    def _clear(self):
        self.connected = False
        self.status = "disconnected"
        self.reading = None
        self.received = None
        self.last_identity = None
        self.last_stamp = None

    def update(self, packet):
        reading = validate_packet(packet)
        if not self.sequence.accept(packet["packet_number"]):
            return None
        if self.sequence.restarted:
            self._clear()
        self.connected = packet["oximeter_connected"]
        self.status = packet["oximeter_status"]
        if self.status != "valid":
            self.reading = None
        if reading is None:
            return None
        if (self.last_identity is not None and reading["reading_id"] <= self.last_identity
                or self.last_stamp is not None and reading["timestamp_us"] <= self.last_stamp):
            return None
        self.last_identity, self.last_stamp = reading["reading_id"], reading["timestamp_us"]
        self.received = self.clock()
        self.reading = reading
        return reading

    def snapshot(self):
        age = None
        if self.received is not None:
            age = max(0.0, self.clock() - self.received,
                      self.epoch_clock() - self.last_stamp / 1_000_000)
        status = self.status
        if status == "valid" and (self.reading is None or not self.reading["valid"] or age is None):
            status = "waiting"
        elif status == "valid" and (age >= STALE_S
                or self.last_stamp / 1_000_000 - self.epoch_clock() > 2):
            status = "stale"
        messages = dict(disconnected="Control D disconnected; scanning for oximeter",
                        waiting="Connected; waiting for a fresh Control D reading",
                        invalid="Control D reports no usable reading; check finger contact",
                        stale="Control D reading is stale; waiting for fresh BLE data",
                        valid="Device-reported Control D readings")
        valid = status == "valid"
        return dict(heart_rate_bpm=self.reading["heart_rate_bpm"] if valid else None,
                    spo2_percent=self.reading["spo2_percent"] if valid else None,
                    spo2_confidence_percent=None, status=status, connected=self.connected,
                    source="control_d", timing_basis="esp32_ble_receive", message=messages[status],
                    timestamp_us=self.last_stamp, reading_id=self.last_identity,
                    age_s=None if age is None else round(age, 3))
