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
For the current FIFO firmware, pulse intervals use sample counts at the
declared sampling rate. FIFO-drain timestamps are estimates, not capture
times; their jitter must not discard samples or determine heart rate.
Packet sequence gaps, major contact-level changes and long interruptions restart estimation. Unreported
sensor FIFO overruns cannot be detected by this host-only approximation.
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
    ANALYSIS_S = 6.0
    # Sensor-specific optical floor, well above the ~600-count background in
    # the supplied recording. Recalibrate if LED current/optical setup changes.
    MIN_IR_DC = 5000.0

    def __init__(self, clock=time.monotonic, fifo_timing=False, min_ir_dc=MIN_IR_DC):
        self.clock = clock
        self.fifo_timing = fifo_timing
        self.min_ir_dc = float(min_ir_dc)
        self.reset()

    def reset(self):
        self.samples = deque()
        self.rate = None
        self.last_received = None
        self._cached = None
        self._computed_at = float("-inf")
        self._packet_number = None
        self._next_sample_us = None
        self._source_end_us = None
        self._last_dc = None

    def observe_packet(self, number):
        """Observe every vitals packet, including temperature-only packets.

        Reject duplicates/out-of-order packets; restart after loss or reboot.
        Packet numbers are the firmware's transport sequence, not sample IDs.
        """
        number = int(number)
        previous = self._packet_number
        if previous is not None:
            if number == previous or (number < previous and number != 0):
                return False
            if number != previous + 1:
                self.reset()
        self._packet_number = number
        return True

    def _restart_samples(self, rate):
        number = self._packet_number
        self.reset()
        self._packet_number = number
        self.rate = rate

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
            self._restart_samples(rate)
        now = self.clock()
        dc = float(np.median(values[:, 1]))
        if (self._last_dc is not None and min(dc, self._last_dc) > 0
                and max(dc, self._last_dc) / min(dc, self._last_dc) > 2.0):
            # Do not mix finger placement/removal with the preceding pulse window.
            self._restart_samples(rate)
        source_end = int(first_us) + round((len(values) - 1) * 1_000_000 / rate)
        if self.fifo_timing:
            interrupted = (self.last_received is not None
                           and now - self.last_received >= self.STALE_S)
            source_jump = (self._source_end_us is not None
                           and (int(first_us) - self._source_end_us > 750_000
                                or source_end - self._source_end_us < -2_000_000))
            if interrupted or source_jump:
                self._restart_samples(rate)
            timeline_start = (float(first_us) if self._next_sample_us is None
                              else self._next_sample_us)
        self._last_dc = dc
        added = False
        for index, (red, infrared) in enumerate(values):
            timestamp = (round(timeline_start + index * 1_000_000 / rate)
                         if self.fifo_timing else
                         int(first_us) + round(index * 1_000_000 / rate))
            if self.samples and timestamp <= self.samples[-1][0]:
                continue  # Do not count overlapping/repeated samples twice.
            if self.samples and timestamp - self.samples[-1][0] > 250_000:
                self.samples.clear()
                self._cached = None
            self.samples.append((timestamp, float(red), float(infrared)))
            added = True
        if added:
            self.last_received = now
            self._source_end_us = source_end
            if self.fifo_timing:
                self._next_sample_us = timeline_start + len(values) * 1_000_000 / rate
            cutoff = self.samples[-1][0] - self.WINDOW_S * 1_000_000
            capacity = int(self.WINDOW_S * rate) + 1
            while self.samples and (self.samples[0][0] < cutoff
                                    or len(self.samples) > capacity):
                self.samples.popleft()

    def _empty(self, status, message):
        return dict(heart_rate_bpm=None, spo2_percent=None, status=status,
                    message=message, source="host_ppg_estimate",
                    timing_basis="sample_count_at_nominal_rate" if self.fifo_timing else "packet_timestamps",
                    timestamp_us=self._source_end_us if self.samples else None)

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
        if self._last_dc is not None and self._last_dc < self.min_ir_dc:
            return self._empty("waiting", "Optical signal too low; check finger placement")
        if len(self.samples) < self.MINIMUM_S * self.rate * 0.85:
            return result
        # A shorter recent slice excludes old settling motion; the full bounded
        # history and original source timestamps remain available.
        points = np.asarray(self.samples, dtype=np.float64)[-int(self.ANALYSIS_S * self.rate):]
        span_s = (points[-1, 0] - points[0, 0]) / 1_000_000
        if span_s < self.MINIMUM_S - 1.0 / self.rate:
            return result
        coverage = (len(points) - 1) / (span_s * self.rate)
        if not 0.90 <= coverage <= 1.10:
            return self._empty("invalid", "PPG has missing or inconsistent sample timing")

        dc_red, dc_ir = points[:, 1:].mean(axis=0)
        if dc_ir <= 0 or np.any(points[:, 2] <= 0):
            return self._empty("invalid", "No usable infrared PPG signal")
        block_length = max(1, round(self.rate))
        block_count = len(points) // block_length
        levels = points[-block_count * block_length:, 2].reshape(block_count, block_length).mean(axis=1)
        if np.ptp(levels) / dc_ir > 0.04:
            return self._empty("settling", "Optical level is settling; hold finger still with light pressure")
        red = self._pulse_band(points[:, 1], self.rate)
        infrared = self._pulse_band(points[:, 2], self.rate)
        rms_ir = float(np.sqrt(np.mean(infrared ** 2)))
        if not self.MIN_PERFUSION <= rms_ir / dc_ir <= 0.20:
            return self._empty("invalid", "Weak or excessive PPG pulsation; check finger contact")

        # Select plausible spectral fundamentals, then independently require a
        # repeating waveform AND regular actual pulse-peak intervals. A single
        # strong two-beat autocorrelation peak can reflect alternating amplitudes
        # rather than the beat period; it must not veto all shorter pulse periods.
        power = np.abs(np.fft.rfft(infrared)) ** 2
        frequency = np.fft.rfftfreq(len(infrared), d=1.0 / self.rate)
        candidates = np.flatnonzero((power[1:-1] > power[:-2])
                                   & (power[1:-1] >= power[2:])) + 1
        candidates = [index for index in candidates
                      if self.MIN_BPM / 60 <= frequency[index] <= self.MAX_BPM / 60]
        candidates.sort(key=lambda index: power[index], reverse=True)
        band_power = float(power.sum())
        peaks = np.flatnonzero((infrared[1:-1] > infrared[:-2])
                              & (infrared[1:-1] >= infrared[2:])) + 1
        margin = max(1, round(0.25 * self.rate))
        peaks = peaks[(peaks >= margin) & (peaks < len(infrared) - margin)
                      & (infrared[peaks] > 0.20 * rms_ir)]
        bpm = None
        for candidate in candidates:
            if band_power <= 0 or power[candidate] / band_power < 0.12:
                continue
            period_s = 1.0 / frequency[candidate]
            lag = round(period_s * self.rate)
            left, right = infrared[:-lag], infrared[lag:]
            norm = np.sqrt(np.dot(left, left) * np.dot(right, right))
            repeatability = float(np.dot(left, right) / norm) if norm > 0 else 0.0
            if repeatability < 0.25:
                continue
            selected = []
            distance = 0.65 * period_s * self.rate
            for peak in sorted(peaks, key=lambda p: infrared[p], reverse=True):
                if all(abs(int(peak) - other) >= distance for other in selected):
                    selected.append(int(peak))
            selected.sort()
            if len(selected) < 3:
                continue
            # Three/four slow peaks need strong repeatability; lower correlation
            # is accepted only with at least five independently regular pulses.
            if len(selected) < 5 and repeatability < 0.70:
                continue
            positions = []
            for peak in selected:
                left, center, right = infrared[peak - 1:peak + 2]
                curvature = left - 2.0 * center + right
                shift = 0.0 if curvature == 0 else np.clip(
                    0.5 * (left - right) / curvature, -0.5, 0.5)
                positions.append(peak + float(shift))
            peak_us = np.interp(positions, np.arange(len(points)), points[:, 0] - points[0, 0])
            intervals = np.diff(peak_us) / 1_000_000
            interval = float(np.median(intervals))
            estimate = 60.0 / interval
            if (self.MIN_BPM <= estimate <= self.MAX_BPM
                    and np.std(intervals) / interval <= 0.15
                    and abs(interval - period_s) / period_s <= 0.15):
                bpm = estimate
                break
        if bpm is None:
            return self._empty("invalid", "No consistent pulse period; keep finger steady and use light pressure")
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
        if self.fifo_timing:
            result["message"] = "PPG estimates from sample-count timing; SpO2 requires reference calibration"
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
