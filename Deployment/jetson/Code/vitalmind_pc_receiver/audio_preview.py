"""Bounded consecutive-sample PCM preview. Original timestamps are retained."""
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
        self.frames = 0

    def add(self, first_us, rate, samples):
        if not 0 < rate <= 192000 or len(samples) == 0:
            return
        first_us, rate = int(first_us), int(rate)
        end_us = first_us + int(round(len(samples) * 1_000_000 / rate))
        if rate != self.rate or (self.chunks and samples.shape[1] != self.chunks[-1][1].shape[1]):
            self.chunks.clear()
            self.frames = 0
        self.rate, self.end_us = rate, end_us
        self.chunks.append((first_us, np.asarray(samples, dtype=np.int32).copy()))
        self.frames += len(samples)
        # Keep at most five seconds of received samples, regardless of timestamp
        # jitter or Bluetooth stalls. Packet timestamps must not erase speech.
        excess = max(0, self.frames - int(self.seconds * rate))
        self.frames -= excess
        while excess and self.chunks:
            first, chunk = self.chunks.popleft()
            removed = min(excess, len(chunk))
            excess -= removed
            if removed < len(chunk):
                self.chunks.appendleft((first + removed * 1_000_000 // rate, chunk[removed:]))

    def snapshot(self):
        return self.rate, self.end_us, list(self.chunks)


def make_wav(snapshot, channel="stereo", normalize=False, seconds=5):
    rate, end_us, chunks = snapshot
    if not chunks:
        raise ValueError("Waiting for audio samples")
    if channel not in ("stereo", "left", "right", "mix"):
        raise ValueError("Invalid audio channel")
    timeline = np.concatenate([samples for _, samples in chunks], axis=0)
    if channel == "right" and timeline.shape[1] < 2:
        raise ValueError("This microphone is mono; select Mono / channel 1 or Mix")
    count = min(len(timeline), max(1, int(round(seconds * rate))))
    skipped = len(timeline) - count
    start_us = chunks[0][0]
    for first_us, samples in chunks:
        if skipped < len(samples):
            start_us = first_us + skipped * 1_000_000 // rate
            break
        skipped -= len(samples)
    timeline = timeline[-count:].astype(np.float64)
    timeline -= timeline.mean(axis=0)
    timeline /= 256.0  # Signed int24 -> PCM16; no timestamp-derived silence.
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
    metadata = dict(duration_s=count / rate, received_frames=count,
                    missing_frames=0, inserted_silence_frames=0,
                    layout="consecutive_received_samples", capture_gaps_reconstructed=False,
                    start_unix_us=start_us, end_unix_us=end_us,
                    sample_rate_hz=rate, channels=pcm.shape[1])
    return output.getvalue(), metadata
