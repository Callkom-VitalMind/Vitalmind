"""Bounded, timestamp-aware PCM audio preview. No inference or disk writes."""
from collections import deque
import io
import wave
import numpy as np


class AudioPreview:
    def __init__(self, seconds=5):
        self.seconds = seconds
        self.chunks = deque()
        self.rate = None
        self.end_us = None

    def add(self, first_us, rate, samples):
        if not 0 < rate <= 192000 or len(samples) == 0:
            return
        first_us, rate = int(first_us), int(rate)
        end_us = first_us + int(round(len(samples) * 1_000_000 / rate))
        if rate != self.rate or (self.end_us is not None and end_us < self.end_us):
            self.chunks.clear()
        self.rate, self.end_us = rate, end_us
        self.chunks.append((first_us, np.asarray(samples, dtype=np.int32).copy()))
        cutoff = end_us - self.seconds * 1_000_000
        while self.chunks and self.chunks[0][0] + len(self.chunks[0][1]) * 1_000_000 / rate <= cutoff:
            self.chunks.popleft()
        # Defensive bound even if timestamps never advance.
        while sum(len(chunk) for _, chunk in self.chunks) > rate * (self.seconds + 1):
            self.chunks.popleft()

    def snapshot(self):
        return self.rate, self.end_us, list(self.chunks)


def make_wav(snapshot, channel="stereo", normalize=False, seconds=5):
    rate, end_us, chunks = snapshot
    if not chunks:
        raise ValueError("Waiting for audio samples")
    if channel not in ("stereo", "left", "right", "mix"):
        raise ValueError("Invalid audio channel")
    start_us = max(chunks[0][0], end_us - seconds * 1_000_000)
    count = max(1, int(round((end_us - start_us) * rate / 1_000_000)))
    timeline = np.zeros((count, 2), dtype=np.float64)
    occupied = np.zeros(count, dtype=bool)
    for first_us, samples in chunks:
        timestamps = first_us + np.arange(len(samples), dtype=np.int64) * 1_000_000 // rate
        indices = np.rint((timestamps - start_us) * rate / 1_000_000).astype(np.int64)
        keep = (indices >= 0) & (indices < count)
        timeline[indices[keep]] = samples[keep]
        occupied[indices[keep]] = True
    if occupied.any():
        timeline[occupied] -= timeline[occupied].mean(axis=0)
    timeline /= 256.0  # int24 to PCM16. Missing intervals remain zero.
    if channel == "left":
        timeline = timeline[:, :1]
    elif channel == "right":
        timeline = timeline[:, 1:2]
    elif channel == "mix":
        timeline = timeline.mean(axis=1, keepdims=True)
    if normalize:
        peak = float(np.abs(timeline).max())
        if peak > 0:
            timeline *= 0.95 * 32767 / peak
    pcm = np.clip(np.rint(timeline), -32768, 32767).astype("<i2")
    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setnchannels(pcm.shape[1])
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(pcm.tobytes())
    metadata = dict(duration_s=count / rate, received_frames=int(occupied.sum()),
                    missing_frames=int((~occupied).sum()), start_unix_us=start_us,
                    end_unix_us=end_us, sample_rate_hz=rate, channels=pcm.shape[1])
    return output.getvalue(), metadata
