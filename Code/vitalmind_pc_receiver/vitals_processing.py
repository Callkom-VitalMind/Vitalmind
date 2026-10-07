"""Host-side temperature offsets and experimental PPG-derived vital signs.

Temperature offsets are added after converting DS18B20 words to Celsius.
Raw sensor samples and the ESP32 wire protocol are never modified.

HR = 60 / median pulse interval (seconds), following the MAX30102 FAQ:
https://support.analog.com/en-US/knowledgebase/article/000101121

R = (AC_red / DC_red) / (AC_ir / DC_ir)
SpO2 = -45.060 * R**2 + 30.354 * R + 94.845
https://support.analog.com/zh-CN/knowledgebase/article/KA-06685

AC is the RMS of detrended, pulse-band-filtered samples; DC is the raw mean.
The published SpO2 coefficients are a starting approximation, not calibration
of this sensor. Check against a reference oximeter before interpreting values.
Quality gates reject flat, weak, irregular, interrupted, or stale signals.
"""
from collections import deque
import time

import numpy as np


TEMPERATURE_OFFSETS_C = {"skin": 0.25, "ambient": 0.50}
SPO2_COEFFICIENTS = (-45.060, 30.354, 94.845)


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


class PPGEstimator:
    """Bounded eight-second history, refreshed at most once per second."""

    WINDOW_S = 8.0
    MINIMUM_S = 4.0
    STALE_S = 2.0
    MIN_BPM, MAX_BPM = 30.0, 240.0
    MIN_PERFUSION = 0.001

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.reset()

    def reset(self):
        self.samples = deque()
        self.rate = None
        self.last_received = None
        self._cached = None
        self._computed_at = float("-inf")

    def add(self, first_us, sample_rate_hz, samples):
        values = np.asarray(samples, dtype=np.float64)
        if values.size == 0:
            return
        rate = float(sample_rate_hz)
        if (values.ndim != 2 or values.shape[1] != 2
                or not np.isfinite(values).all() or not 20 <= rate <= 1000):
            self.reset()
            return
        if self.rate != rate:
            self.reset()
            self.rate = rate
        added = False
        for index, (red, infrared) in enumerate(values):
            timestamp = int(first_us) + round(index * 1_000_000 / rate)
            if self.samples and timestamp <= self.samples[-1][0]:
                continue  # Do not count overlapping/repeated samples twice.
            if self.samples and timestamp - self.samples[-1][0] > 250_000:
                self.samples.clear()
                self._cached = None
            self.samples.append((timestamp, float(red), float(infrared)))
            added = True
        if added:
            self.last_received = self.clock()
            cutoff = self.samples[-1][0] - self.WINDOW_S * 1_000_000
            capacity = int(self.WINDOW_S * rate) + 1
            while self.samples and (self.samples[0][0] < cutoff
                                    or len(self.samples) > capacity):
                self.samples.popleft()

    def _empty(self, status, message):
        return dict(heart_rate_bpm=None, spo2_percent=None, status=status,
                    message=message, source="host_ppg_estimate",
                    timestamp_us=self.samples[-1][0] if self.samples else None)

    @staticmethod
    def _pulse_band(values, rate):
        # Remove DC and linear drift before separating the pulsatile component.
        axis = np.linspace(-1.0, 1.0, len(values))
        ac = values - values.mean()
        ac -= axis * np.dot(axis, ac) / np.dot(axis, axis)
        spectrum = np.fft.rfft(ac)
        frequency = np.fft.rfftfreq(len(values), d=1.0 / rate)
        spectrum[(frequency < 0.5) | (frequency > 4.0)] = 0
        return np.fft.irfft(spectrum, n=len(values))

    def _calculate(self):
        result = self._empty("collecting", "Collecting at least 4 seconds of PPG")
        if len(self.samples) < self.MINIMUM_S * self.rate * 0.85:
            return result
        points = np.asarray(self.samples, dtype=np.float64)
        span_s = (points[-1, 0] - points[0, 0]) / 1_000_000
        if span_s < self.MINIMUM_S - 1.0 / self.rate:
            return result
        coverage = (len(points) - 1) / (span_s * self.rate)
        if not 0.90 <= coverage <= 1.10:
            return self._empty("invalid", "PPG has missing or inconsistent sample timing")

        dc_red, dc_ir = points[:, 1:].mean(axis=0)
        if dc_ir <= 0 or np.any(points[:, 2] <= 0):
            return self._empty("invalid", "No usable infrared PPG signal")
        red = self._pulse_band(points[:, 1], self.rate)
        infrared = self._pulse_band(points[:, 2], self.rate)
        rms_ir = float(np.sqrt(np.mean(infrared ** 2)))
        if not self.MIN_PERFUSION <= rms_ir / dc_ir <= 0.20:
            return self._empty("invalid", "Weak or excessive PPG pulsation; check finger contact")

        # Autocorrelation estimates the period and rejects nonperiodic noise.
        min_lag = max(1, int(self.rate * 60 / self.MAX_BPM))
        max_lag = min(int(self.rate * 60 / self.MIN_BPM), len(infrared) // 2)
        lags = np.arange(min_lag, max_lag + 1)
        scores = []
        for lag in lags:
            a, b = infrared[:-lag], infrared[lag:]
            norm = np.sqrt(np.dot(a, a) * np.dot(b, b))
            scores.append(float(np.dot(a, b) / norm) if norm > 0 else 0.0)
        scores = np.asarray(scores)
        candidates = np.flatnonzero((scores[1:-1] > scores[:-2])
                                   & (scores[1:-1] >= scores[2:])) + 1
        if len(scores) > 1 and scores[0] > scores[1]:
            candidates = np.r_[0, candidates]
        if len(scores) > 1 and scores[-1] > scores[-2]:
            candidates = np.r_[candidates, len(scores) - 1]
        if not len(candidates) or scores[candidates].max() < 0.70:
            return self._empty("invalid", "PPG is not sufficiently periodic")
        best = float(scores[candidates].max())
        candidate = candidates[scores[candidates] >= max(0.70, 0.95 * best)][0]
        period_s = float(lags[candidate]) / self.rate

        # HR uses actual timestamps of successive systolic peaks, not raw counts.
        peaks = np.flatnonzero((infrared[1:-1] > infrared[:-2])
                              & (infrared[1:-1] >= infrared[2:])) + 1
        margin = max(1, round(0.25 * self.rate))
        peaks = peaks[(peaks >= margin) & (peaks < len(infrared) - margin)
                      & (infrared[peaks] > 0.20 * rms_ir)]
        selected = []
        distance = 0.65 * period_s * self.rate
        for peak in sorted(peaks, key=lambda p: infrared[p], reverse=True):
            if all(abs(int(peak) - other) >= distance for other in selected):
                selected.append(int(peak))
        selected.sort()
        if len(selected) < 3:
            return self._empty("collecting", "Waiting for at least 3 clear pulse peaks")
        # Refine peak timing within a sample to avoid quantizing HR at 100 Hz.
        positions = []
        for peak in selected:
            left, center, right = infrared[peak - 1:peak + 2]
            curvature = left - 2.0 * center + right
            shift = 0.0 if curvature == 0 else np.clip(0.5 * (left - right) / curvature, -0.5, 0.5)
            positions.append(peak + float(shift))
        peak_us = np.interp(positions, np.arange(len(points)), points[:, 0] - points[0, 0])
        intervals = np.diff(peak_us) / 1_000_000
        interval = float(np.median(intervals))
        bpm = 60.0 / interval
        if (not self.MIN_BPM <= bpm <= self.MAX_BPM
                or np.std(intervals) / interval > 0.15
                or abs(interval - period_s) / period_s > 0.15):
            return self._empty("invalid", "Pulse intervals are irregular or ambiguous")
        result.update(heart_rate_bpm=round(bpm, 1), status="partial",
                      message="HR estimated; SpO2 needs usable red and infrared signals")

        rms_red = float(np.sqrt(np.mean(red ** 2)))
        if dc_red <= 0 or rms_red / dc_red < self.MIN_PERFUSION:
            return result
        correlation = float(np.dot(red, infrared) / (len(red) * rms_red * rms_ir))
        if correlation < 0.80:
            result["message"] = "HR estimated; red and infrared pulses do not agree"
            return result
        ratio = (rms_red / dc_red) / (rms_ir / dc_ir)
        a, b, c = SPO2_COEFFICIENTS
        spo2 = a * ratio ** 2 + b * ratio + c
        # Reject an out-of-range fit rather than forcing it to a healthy value.
        if not 0.02 <= ratio <= 1.84 or not 0 <= spo2 <= 100:
            result["message"] = "HR estimated; SpO2 ratio is outside the approximation range"
            return result
        result.update(spo2_percent=round(float(spo2), 1), status="available",
                      message="PPG estimates; SpO2 coefficients require reference calibration")
        return result

    def snapshot(self):
        now = self.clock()
        age = None if self.last_received is None else max(0.0, now - self.last_received)
        if not self.samples:
            result = self._empty("waiting", "Waiting for PPG samples")
        elif age >= self.STALE_S:
            result = self._empty("stale", "PPG is stale; waiting for fresh samples")
        else:
            if self._cached is None or now - self._computed_at >= 1.0:
                self._cached = self._calculate()
                self._computed_at = now
            result = dict(self._cached)
        result["age_s"] = None if age is None else round(age, 2)
        return result
