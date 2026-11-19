"""USB callback timing, native mono/stereo, storage and failure regression checks."""
import argparse
import csv
import io
import json
from pathlib import Path
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import wave

import numpy as np

from audio_preview import AudioPreview, make_wav
from dashboard_server import LiveState, PreviewWindows
from export_audio_wav import export_window
import usb_audio

# Same transport mock as the legacy tests; no physical serial port is used.
try:
    import serial
except ModuleNotFoundError:
    serial = SimpleNamespace(Serial=lambda *a, **kw: None,
                             SerialException=OSError, SerialTimeoutException=TimeoutError)
    sys.modules["serial"] = serial
import receive_vitalmind as receiver


def timing(adc=10.0, current=10.1):
    return SimpleNamespace(inputBufferAdcTime=adc, currentTime=current)


class FakeAudio:
    def __init__(self, stop, samples, status=False):
        self.stop, self.samples, self.status = stop, samples, status
        self.settings = None
        self.closed = False

    def query_devices(self, *args):
        return dict(name="Mini USB Mic", max_input_channels=self.samples.shape[1], default_samplerate=48000)

    def check_input_settings(self, **kwargs):
        self.settings = kwargs

    def RawInputStream(self, **kwargs):
        self.stream_settings = kwargs
        owner = self
        class Stream:
            active = True
            def __enter__(self):
                callback = kwargs["callback"]
                callback(owner.samples.tobytes(), len(owner.samples), timing(), owner.status)
                # Stop after capture so the worker must drain queued accepted data.
                owner.stop.set()
                return self
            def __exit__(self, *args):
                owner.closed = True
        return Stream()


class UsbAudioTests(unittest.TestCase):
    def test_adc_timestamp_and_fixed_epoch_anchor(self):
        capture = usb_audio.CaptureQueue(48000, 1)
        with patch.object(usb_audio.time, "time_ns", return_value=20_000_000_000):
            capture.callback(np.zeros((480, 1), np.int16), 480, timing(), False)
        # Wall clock is read once. An NTP step does not jump later audio timestamps.
        with patch.object(usb_audio.time, "time_ns", side_effect=AssertionError("reanchored")):
            capture.callback(np.zeros((480, 1), np.int16), 480, timing(10.01, 10.11), False)
        self.assertEqual(capture.chunks.get()[0], 19_900_000)
        self.assertEqual(capture.chunks.get()[0], 19_910_000)
        self.assertEqual(capture.timing_basis, "portaudio_adc_frame_clock")

    def test_callback_jitter_uses_frame_clock_and_preserves_adc_diagnostics(self):
        capture = usb_audio.CaptureQueue(44100, 1)
        with patch.object(usb_audio.time, "time_ns", return_value=20_000_000_000):
            capture.callback(np.zeros((384, 1), np.int16), 384, timing(), False)
            # ADC reports a second callback 200 us early; stored frames stay
            # continuous and the raw discrepancy remains in the queue.
            capture.callback(np.zeros((384, 1), np.int16), 384,
                             timing(10 + 384/44100 - .0002, 10.2), False)
        first, second = capture.chunks.get(), capture.chunks.get()
        self.assertEqual(second[0] - first[0], round(384*1_000_000/44100))
        self.assertEqual(second[4], -200)
        self.assertEqual(second[5], -200)
        self.assertFalse(capture.failed.is_set())

    def test_positive_adc_gap_is_preserved_for_replay(self):
        capture = usb_audio.CaptureQueue(44100, 1)
        data = np.zeros((384, 1), np.int16)
        capture.callback(data, 384, timing(), False)
        capture.callback(data, 384, timing(10 + 384/44100 + .003, 10.2), False)
        first, second = capture.chunks.get(), capture.chunks.get()
        self.assertFalse(capture.failed.is_set())
        self.assertEqual(second[0] - first[0], round(384*1_000_000/44100) + 3000)
        self.assertEqual(second[6], 3000)
        self.assertEqual(capture.gap_count, 1)

    def test_large_adc_overlap_fails_before_enqueue(self):
        capture = usb_audio.CaptureQueue(44100, 1)
        data = np.zeros((384, 1), np.int16)
        capture.callback(data, 384, timing(), False)
        capture.callback(data, 384, timing(10 + 384/44100 - .003, 10.2), False)
        self.assertTrue(capture.failed.is_set())
        self.assertIn("ADC discontinuity", capture.error)
        self.assertEqual(capture.chunks.qsize(), 1)

    def test_missing_adc_uses_explicit_frame_estimate(self):
        capture = usb_audio.CaptureQueue(16000, 1)
        raw = np.zeros((160, 1), np.int16)
        with patch.object(usb_audio.time, "time_ns", return_value=20_000_000_000):
            capture.callback(raw, 160, timing(0, 0), False)
            capture.callback(raw, 160, timing(0, 0), False)
        self.assertEqual(capture.timing_basis, "host_frame_estimate")
        self.assertEqual(capture.chunks.get()[0], 19_990_000)
        self.assertEqual(capture.chunks.get()[0], 20_000_000)

    def test_overflow_queue_full_and_invalid_buffer_are_visible(self):
        for mode in ("overflow", "full", "size"):
            with self.subTest(mode=mode):
                capture = usb_audio.CaptureQueue(16000, 1, max_chunks=1)
                raw = np.zeros((160, 1), np.int16)
                capture.callback(raw, 160, timing(), "input overflow" if mode == "overflow" else False)
                if mode == "full":
                    capture.callback(raw, 160, timing(), False)
                if mode == "size":
                    capture.callback(b"bad", 160, timing(), False)
                self.assertTrue(capture.failed.is_set())
                self.assertTrue(capture.error)

    def run_worker(self, directory, samples, record=True, rate=None, status=False):
        session = Path(directory)
        stop = threading.Event()
        sd = FakeAudio(stop, samples, status)
        windows = receiver.FiveSecondWindows(session, require_vitals=False) if record else PreviewWindows()
        if record:
            (session / "windows").mkdir()
        live = LiveState(audio=True)
        with patch.object(usb_audio, "sounddevice_module", return_value=sd):
            usb_audio.usb_audio_worker("USB", session, windows, stop,
                receiver.TerminalDebug(True, 1), live, record=record,
                channels=samples.shape[1], rate=rate)
        windows.flush_all()
        return sd, live

    def test_native_mono_wav_npz_metadata_and_export(self):
        samples = np.array([[-32768], [-123], [0], [123], [32767]], np.int16)
        with tempfile.TemporaryDirectory() as directory:
            sd, live = self.run_worker(directory, samples)
            root = Path(directory)
            self.assertTrue(sd.closed)
            self.assertEqual(sd.settings["samplerate"], 48000)
            self.assertEqual(sd.settings["channels"], 1)
            with wave.open(str(root / "audio_continuous.wav")) as wav:
                self.assertEqual((wav.getnchannels(), wav.getframerate()), (1, 48000))
                np.testing.assert_array_equal(np.frombuffer(wav.readframes(5), "<i2"), samples[:, 0])
            metadata = json.loads((root / "audio_metadata.json").read_text())
            self.assertEqual(metadata["timing_basis"], "portaudio_adc_frame_clock")
            self.assertEqual(metadata["capture_sample_bits"], 16)
            window = next((root / "windows").glob("*.npz"))
            with np.load(window, allow_pickle=False) as data:
                np.testing.assert_array_equal(data["audio_int24_in_int32"], samples.astype(np.int32) << 8)
                self.assertEqual(int(data["audio_channels"]), 1)
                self.assertNotIn("audio_stereo_int24_in_int32", data)
                self.assertTrue(np.all(np.diff(data["audio_timestamp_unix_us"]) > 0))
            result = export_window(window, root / "export.wav")
            self.assertEqual(result["channels"], 1)
            wav_bytes, result = live.wav("stereo", False)
            self.assertEqual(result["channels"], 1)
            with self.assertRaisesRegex(ValueError, "mono"):
                live.wav("right", False)
            state = live.snapshot()
            self.assertEqual(state["audio_input"]["source"], "usb_microphone")
            self.assertEqual(state["traces"]["right"], [])
            with (root / "audio_index.csv").open() as source:
                row = next(csv.DictReader(source))
            self.assertEqual(int(row["wav_frame_offset"]), 0)

    def test_stereo_and_explicit_rate(self):
        with tempfile.TemporaryDirectory() as directory:
            sd, live = self.run_worker(directory, np.array([[100, -100], [200, -200]], np.int16), rate=16000)
            self.assertEqual(sd.settings["samplerate"], 16000)
            _, result = live.wav("right", False)
            self.assertEqual(result["channels"], 1)

    def test_memory_preview_creates_no_files(self):
        with tempfile.TemporaryDirectory() as directory:
            _, live = self.run_worker(directory, np.ones((100, 1), np.int16), record=False)
            self.assertEqual(list(Path(directory).iterdir()), [])
            self.assertTrue(live.snapshot()["audio_clip"]["available"])

    def test_worker_reports_callback_failure_and_closes_stream(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(RuntimeError, "overflow"):
                self.run_worker(directory, np.ones((10, 1), np.int16), record=False, status="overflow")

    def test_unsupported_channels_rejected_before_stream(self):
        sd = FakeAudio(threading.Event(), np.ones((10, 1), np.int16))
        with patch.object(usb_audio, "sounddevice_module", return_value=sd):
            with self.assertRaisesRegex(ValueError, "does not support"):
                usb_audio.usb_audio_worker("USB", Path("unused"), None, None, None, channels=2)

    def test_mono_channel_2_export_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            self.run_worker(directory, np.ones((100, 1), np.int16))
            window = next((Path(directory) / "windows").glob("*.npz"))
            with self.assertRaisesRegex(ValueError, "mono"):
                export_window(window, Path(directory) / "right.wav", channel="right")

    def test_preview_clears_when_channel_count_changes(self):
        preview = AudioPreview()
        preview.add(0, 16000, np.ones((20, 2), np.int32))
        preview.add(10000, 16000, np.ones((30, 1), np.int32))
        wav, meta = make_wav(preview.snapshot())
        self.assertEqual(meta["channels"], 1)
        self.assertEqual(meta["received_frames"], 30)

    def test_device_selection_and_source_exclusivity(self):
        self.assertEqual(usb_audio.device_selector("3"), 3)
        self.assertIsNone(usb_audio.device_selector("default"))
        parser = argparse.ArgumentParser()
        usb_audio.add_audio_arguments(parser)
        self.assertEqual(parser.parse_args(["--audio-device"]).audio_device, "default")
        with self.assertRaises(SystemExit), patch("sys.stderr", io.StringIO()):
            parser.parse_args(["--audio-device", "USB", "--audio-port", "COM1"])

    def test_audio_and_vitals_share_five_second_boundaries(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "windows").mkdir()
            windows = receiver.FiveSecondWindows(root)
            windows.configure_audio(dict(source="usb_microphone", channels=1,
                sample_rate_hz=16000, capture_sample_bits=16, timing_basis="portaudio_adc"))
            # Eight samples straddle the 5-second edge; the last four match vitals.
            samples = np.arange(8, dtype=np.int32).reshape(-1, 1) << 8
            windows.add_regular_samples("audio", 4_999_750, 16000, samples)
            windows.add_vital_reading(dict(timestamp_us=5_000_010, heart_rate_bpm=72,
                spo2_percent=98, reading_id=1, valid=True, status="valid",
                source="control_d", timing_basis="ble_receipt"))
            windows.flush_all()
            with np.load(root / "windows" / "window_0.npz") as data:
                np.testing.assert_array_equal(data["audio_int24_in_int32"], samples[:4])
                self.assertEqual(len(data["heart_rate_bpm"]), 0)
            with np.load(root / "windows" / "window_5000000.npz") as data:
                np.testing.assert_array_equal(data["audio_int24_in_int32"], samples[4:])
                self.assertEqual(float(data["heart_rate_bpm"][0]), 72)
                self.assertEqual(int(data["vitals_measurement_timestamp_us"][0]), 5_000_010)

    def test_worker_failure_sets_stop_and_records_error(self):
        stop = threading.Event()
        errors = []
        def failed():
            raise RuntimeError("microphone disconnected")
        receiver.worker_entry("USB", failed, stop, errors=errors)
        self.assertTrue(stop.is_set())
        self.assertIn("microphone disconnected", errors[0])


if __name__ == "__main__":
    unittest.main()
