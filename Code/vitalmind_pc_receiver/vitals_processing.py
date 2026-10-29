"""DS18B20 conversion and existing temperature offsets; no oximeter estimation."""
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
