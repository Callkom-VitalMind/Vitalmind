"""Check consecutive playback without losing the raw timing/packet evidence."""
import io
from pathlib import Path
import struct
import tempfile
import threading
import sys
import types
import unittest
from unittest.mock import patch
import wave

import numpy as np

from audio_preview import AudioPreview, make_wav
from dashboard_server import LiveState, PreviewWindows
from export_audio_wav import export_window
# Transport is mocked in these tests; numerical checks can run without pyserial.
try:
    import serial
except ModuleNotFoundError:
    serial = types.ModuleType("serial")
    serial.Serial = lambda *args, **kwargs: None
    serial.SerialException = OSError
    serial.SerialTimeoutException = TimeoutError
    sys.modules["serial"] = serial
import receive_vitalmind as receiver


def read_pcm(source):
    stream = io.BytesIO(source) if isinstance(source, bytes) else str(source)
    with wave.open(stream, "rb") as wav:
        channels, rate, count = wav.getnchannels(), wav.getframerate(), wav.getnframes()
        pcm = np.frombuffer(wav.readframes(count), dtype="<i2").reshape(-1, channels)
    return pcm, rate


def packet(number, first_us, values, flags=1, corrupt=False):
    values = np.asarray(values, np.int32).reshape(-1, 2)
    payload = bytearray()
    for value in values.flat:
        word = int(value) & 0xFFFFFF
        payload.extend((word & 255, (word >> 8) & 255, (word >> 16) & 255))
    header = receiver.AUDIO_HEADER.pack(int.from_bytes(b"AUD2", "little"),
        1, 1, flags, 2, 3, 0, len(values), number, first_us, 16000, len(payload), 0)
    crc = receiver.crc16_ccitt(header[:-2] + payload)
    if corrupt:
        crc ^= 1
    return header[:-2] + struct.pack("<H", crc) + payload


class FakeSerial:
    def __init__(self, raw, stop):
        self.raw = bytearray(raw)
        self.stop = stop
        self.port = "fake"

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def read(self, count):
        if not self.raw:
            self.stop.set()
            return b""
        count = min(count, 7, len(self.raw))
        data = bytes(self.raw[:count])
        del self.raw[:count]
        return data


class AudioPlaybackTests(unittest.TestCase):
    def test_preview_joins_samples_across_timestamp_gaps(self):
        preview = AudioPreview(5)
        first = np.array([[256, 512], [512, 1024]], np.int32)
        second = np.array([[768, 1536], [1024, 2048]], np.int32)
        preview.add(1_000_000, 16000, first)
        preview.add(10_000_000, 16000, second)
        wav, meta = make_wav(preview.snapshot())
        pcm, rate = read_pcm(wav)
        expected = np.rint((np.vstack((first, second)) - np.vstack((first, second)).mean(axis=0)) / 256).astype(np.int16)
        np.testing.assert_array_equal(pcm, expected)
        self.assertEqual(len(pcm), 4)
        self.assertEqual(rate, 16000)
        self.assertEqual(meta["missing_frames"], 0)
        self.assertEqual(meta["layout"], "consecutive_received_samples")
        self.assertFalse(meta["capture_gaps_reconstructed"])

    def test_preview_retains_samples_when_timestamp_moves_backwards(self):
        preview = AudioPreview(5)
        preview.add(2_000_000, 100, np.ones((5, 2), np.int32))
        preview.add(1_000_000, 100, np.ones((5, 2), np.int32))
        self.assertEqual(preview.frames, 10)
        wav, _ = make_wav(preview.snapshot())
        self.assertEqual(len(read_pcm(wav)[0]), 10)

    def test_preview_bounded_by_received_frames_and_partial_trim(self):
        preview = AudioPreview(1)
        preview.add(0, 100, np.arange(140 * 2).reshape(140, 2))
        self.assertEqual(preview.frames, 100)
        self.assertEqual(preview.chunks[0][0], 400_000)
        np.testing.assert_array_equal(preview.chunks[0][1], np.arange(280).reshape(140, 2)[40:])

    def test_sample_rate_change_clears_old_preview(self):
        preview = AudioPreview(5)
        preview.add(0, 100, np.ones((10, 2), np.int32))
        preview.add(0, 200, np.ones((20, 2), np.int32))
        self.assertEqual(preview.frames, 20)
        self.assertEqual(len(preview.chunks), 1)

    def test_channels_normalization_and_input_unchanged(self):
        values = np.array([[10000, -20000], [20000, -40000], [-30000, 60000]], np.int32)
        before = values.copy()
        preview = AudioPreview(5)
        preview.add(0, 16000, values)
        stereo = read_pcm(make_wav(preview.snapshot())[0])[0]
        for channel, index in (("left", 0), ("right", 1)):
            pcm, _ = read_pcm(make_wav(preview.snapshot(), channel)[0])
            np.testing.assert_array_equal(pcm[:, 0], stereo[:, index])
        mixed, _ = read_pcm(make_wav(preview.snapshot(), "mix", True)[0])
        self.assertEqual(mixed.shape, (3, 1))
        self.assertLessEqual(int(np.abs(mixed.astype(np.int32)).max()), 32767)
        np.testing.assert_array_equal(values, before)

    def test_live_state_audio_duration_uses_frames_not_timestamp_span(self):
        state = LiveState(audio=True)
        state.audio(1, 1_000_000, 16000, np.ones((1600, 2), np.int32))
        state.audio(2, 10_000_000, 16000, np.ones((1600, 2), np.int32))
        self.assertEqual(state.snapshot()["audio_clip"]["duration_s"], 0.2)

    def make_window(self, directory):
        source = Path(directory) / "window.npz"
        np.savez(source, audio_stereo_int24_in_int32=np.array([[256, -256], [512, -512], [768, -768], [1024, -1024]], np.int32),
                 audio_timestamp_unix_us=np.array([0, 10000, 2000000, 2010000]),
                 audio_sample_rate_hz=np.int32(100), window_start_unix_us=np.int64(0),
                 window_end_unix_us=np.int64(5000000))
        return source

    def test_export_default_is_consecutive(self):
        with tempfile.TemporaryDirectory() as directory:
            source = self.make_window(directory)
            output = Path(directory) / "joined.wav"
            meta = export_window(source, output)
            self.assertEqual(len(read_pcm(output)[0]), 4)
            self.assertEqual(meta["received_frames"], 4)
            self.assertEqual(meta["missing_frames"], 0)

    def test_export_can_preserve_timestamp_gaps_explicitly(self):
        with tempfile.TemporaryDirectory() as directory:
            source = self.make_window(directory)
            output = Path(directory) / "timed.wav"
            meta = export_window(source, output, preserve_gaps=True)
            self.assertEqual(len(read_pcm(output)[0]), 500)
            self.assertEqual(meta["missing_frames"], 496)
            self.assertTrue(meta["timestamp_gaps_preserved"])

    def test_continuous_recorder_order_crc_and_raw_packets(self):
        first = np.array([[256, -256], [512, -512]], np.int32)
        second = np.array([[768, -768], [1024, -1024]], np.int32)
        accepted = packet(1, 1_000_000, first) + packet(3, 10_000_000, second)
        raw = packet(0, 0, first, flags=0) + packet(0, 0, first, corrupt=True) + accepted
        with tempfile.TemporaryDirectory() as directory:
            session = Path(directory)
            stop = threading.Event()
            port = FakeSerial(raw, stop)
            with patch.object(receiver.serial, "Serial", return_value=port), patch.object(receiver, "synchronize_clock"):
                receiver.audio_worker("fake", session, PreviewWindows(), stop, receiver.TerminalDebug(False, 1), record=True)
            pcm, rate = read_pcm(session / "audio_continuous.wav")
            np.testing.assert_array_equal(pcm, np.vstack((first, second)) >> 8)
            self.assertEqual(rate, 16000)
            self.assertEqual((session / "audio_packets.bin").read_bytes(), accepted)

    def test_preview_mode_creates_no_recording_files(self):
        with tempfile.TemporaryDirectory() as directory:
            session = Path(directory)
            stop = threading.Event()
            port = FakeSerial(packet(1, 1_000_000, [[256, -256]]), stop)
            state = LiveState(audio=True)
            with patch.object(receiver.serial, "Serial", return_value=port), patch.object(receiver, "synchronize_clock"):
                receiver.audio_worker("fake", session, PreviewWindows(), stop, receiver.TerminalDebug(False, 1), state, record=False)
            self.assertEqual(list(session.iterdir()), [])
            self.assertTrue(state.snapshot()["audio_clip"]["available"])


if __name__ == "__main__":
    unittest.main()
