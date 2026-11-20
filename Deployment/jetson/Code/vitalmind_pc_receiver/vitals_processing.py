"""Temperature decoding for TMP117 and legacy DS18B20 packets."""
from dataclasses import dataclass

import numpy as np


TEMPERATURE_OFFSETS_C = {"skin": 0.25, "ambient": 0.50}


def temperature_celsius(raw_word, label, valid=True):
    """Apply a label-specific additive offset once; missing stays missing."""
    if not valid or raw_word is None:
        return None
    return float(raw_word) / 16.0 + TEMPERATURE_OFFSETS_C.get(label, 0.0)


def calibrated_temperatures(raw, valid, labels):
    """Convert a temperature array while retaining its validity mask."""
    raw, valid = np.asarray(raw), np.asarray(valid, dtype=bool)
    offsets = np.array([TEMPERATURE_OFFSETS_C.get(label, 0.0)
                        for label in labels], dtype=np.float32)
    return np.where(valid, raw.astype(np.float32) / 16.0 + offsets, np.nan)


@dataclass(frozen=True)
class Tmp117Reading:
    timestamp_us: int
    raw: int | None

    @property
    def celsius(self) -> float | None:
        return None if self.raw is None else self.raw / 128.0


def parse_tmp117(packet: dict) -> Tmp117Reading | None:
    """Read a TMP117 event, including explicit invalid samples."""
    fields = ("tmp117_sample_timestamp_us", "tmp117_raw_1_128_c", "tmp117_valid")
    if not any(field in packet for field in fields):
        return None
    if not all(field in packet for field in fields):
        raise ValueError("Incomplete TMP117 event")
    timestamp, raw, valid = (packet[field] for field in fields)
    if type(timestamp) is not int or timestamp <= 0 or type(valid) is not bool:
        raise ValueError("Invalid TMP117 timestamp or validity flag")
    if valid and (type(raw) is not int or not -32767 <= raw <= 32767):
        raise ValueError("Invalid TMP117 signed register value")
    if not valid and raw is not None:
        raise ValueError("Invalid TMP117 samples must carry a null raw value")
    return Tmp117Reading(timestamp, raw)
