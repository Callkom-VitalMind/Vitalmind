"""Local USB microphone acquisition for Jetson/PortAudio.

Only the callback copies bytes and timestamps into a bounded queue. Disk I/O,
NumPy conversion and dashboard updates happen in the receiver worker thread.
"""
from contextlib import ExitStack
import csv
import json
import math
import queue
import threading
import time
import wave

import numpy as np


def sounddevice_module():
    try:
        import sounddevice
    except (ImportError, OSError) as error:
        raise RuntimeError(
            "USB audio needs sounddevice and PortAudio. On Jetson run "
            "bash setup_jetson.sh, then use .venv/bin/python."
        ) from error
    return sounddevice


def device_selector(value):
    if value == "default":
        return None
    return int(value) if str(value).isdigit() else value


def add_audio_arguments(parser):
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--audio-device", nargs="?", const="default",
                        help="USB microphone index/name from --list-audio-devices; omit value for default input")
    source.add_argument("--audio-port", help="legacy ESP32 Bluetooth audio SPP port")
    parser.add_argument("--list-audio-devices", action="store_true")
    parser.add_argument("--audio-rate", type=int, help="USB capture Hz; default uses device native/default rate")
    parser.add_argument("--audio-channels", type=int, choices=(1, 2), default=1,
                        help="USB input channels (default: 1, mono)")


def validate_audio_arguments(parser, args):
    if args.list_audio_devices:
        print(sounddevice_module().query_devices())
        return False
    if args.audio_rate is not None and not 8000 <= args.audio_rate <= 192000:
        parser.error("--audio-rate must be 8000..192000")
    if args.audio_device is None and (args.audio_rate is not None or args.audio_channels != 1):
        parser.error("--audio-rate/--audio-channels require --audio-device")
    return True


class CaptureQueue:
    """Bounded callback handoff; overflow invalidates capture instead of hiding loss."""
    def __init__(self, rate, channels, max_chunks=128):
        self.rate, self.channels = rate, channels
        self.chunks = queue.Queue(maxsize=max_chunks)
        self.failed = threading.Event()
        self.error = None
        self.anchor = None
        self.timing_basis = None
        self.frame_cursor = 0
        self.previous_adc = None
        self.previous_frames = None
        self.boundary_delta_min_us = None
        self.boundary_delta_max_us = None
        self.adc_minus_frame_min_us = None
        self.adc_minus_frame_max_us = None
        self.gap_offset_us = 0
        self.gap_count = 0
        self.gap_total_us = 0

    def callback(self, indata, frames, timing, status):
        if self.failed.is_set():
            return
        try:
            if status:
                raise RuntimeError(f"USB input status: {status}")
            adc = float(timing.inputBufferAdcTime)
            current = float(timing.currentTime)
            valid_adc = math.isfinite(adc) and math.isfinite(current) and 0 < adc <= current
            if self.anchor is None:
                epoch_us = time.time_ns() // 1000
                self.timing_basis = "portaudio_adc_frame_clock" if valid_adc else "host_frame_estimate"
                first_us = (epoch_us - round((current - adc) * 1_000_000)
                            if valid_adc else epoch_us - round(frames * 1_000_000 / self.rate))
                self.anchor = (adc, first_us)
            if self.timing_basis == "portaudio_adc_frame_clock":
                if not valid_adc:
                    raise RuntimeError("USB ADC timestamp became unavailable during capture")
                first_us = self.anchor[1] + round(self.frame_cursor * 1_000_000 / self.rate) + self.gap_offset_us
                adc_us = self.anchor[1] + round((adc - self.anchor[0]) * 1_000_000)
                boundary_us = None
                gap_us = 0
                if self.previous_adc is not None:
                    boundary_us = round((adc - self.previous_adc) * 1_000_000
                                        - self.previous_frames * 1_000_000 / self.rate)
                    # Preserve a measurable positive break in the audio timeline
                    # so replay will split spans instead of scoring across it.
                    # A large break or overlap invalidates capture.
                    if boundary_us < -1_000 or boundary_us > 10_000:
                        raise RuntimeError(f"USB ADC discontinuity: {boundary_us} us")
                    if boundary_us > 1_000:
                        gap_us = boundary_us
                        first_us += gap_us
                        self.gap_offset_us += gap_us
                        self.gap_count += 1
                        self.gap_total_us += gap_us
                drift_us = adc_us - first_us
            else:
                first_us = self.anchor[1] + round(self.frame_cursor * 1_000_000 / self.rate)
                adc_us = drift_us = boundary_us = None
                gap_us = 0
            raw = bytes(indata)
            if len(raw) != frames * self.channels * 2:
                raise RuntimeError("USB input returned an unexpected PCM16 buffer size")
            self.chunks.put_nowait((int(first_us), frames, raw, adc_us, drift_us, boundary_us, gap_us))
            if valid_adc:
                self.previous_adc, self.previous_frames = adc, frames
                self.adc_minus_frame_min_us = min(drift_us, self.adc_minus_frame_min_us) if self.adc_minus_frame_min_us is not None else drift_us
                self.adc_minus_frame_max_us = max(drift_us, self.adc_minus_frame_max_us) if self.adc_minus_frame_max_us is not None else drift_us
                if boundary_us is not None:
                    self.boundary_delta_min_us = min(boundary_us, self.boundary_delta_min_us) if self.boundary_delta_min_us is not None else boundary_us
                    self.boundary_delta_max_us = max(boundary_us, self.boundary_delta_max_us) if self.boundary_delta_max_us is not None else boundary_us
            self.frame_cursor += frames
        except queue.Full:
            self.error = "USB audio processing backlog: capture queue full"
            self.failed.set()
        except Exception as error:
            self.error = str(error)
            self.failed.set()


def usb_audio_worker(device, session, windows, stop, debug, live=None, record=True,
                     rate=None, channels=1):
    sd = sounddevice_module()
    selector = device_selector(device)
    info = sd.query_devices(selector, "input")
    if channels not in (1, 2) or channels > info["max_input_channels"]:
        raise ValueError(f"{info['name']} does not support {channels} input channels")
    rate = int(rate if rate is not None else info["default_samplerate"])
    if not 8000 <= rate <= 192000:
        raise ValueError("USB audio sample rate must be 8000..192000 Hz")
    sd.check_input_settings(device=selector, channels=channels, dtype="int16", samplerate=rate)
    capture = CaptureQueue(rate, channels)
    metadata = dict(source="usb_microphone", device_name=info["name"],
                    device_selector=device, channels=channels, sample_rate_hz=rate,
                    capture_sample_bits=16, stored_sample_format="int24_in_int32",
                    pcm16_to_int24_shift=8, timestamp_clock="unix_us",
                    timing_basis="pending", frame_accurate_sync_verified=False)
    index_file = None
    wav = None
    with ExitStack() as stack:
        if record:
            session.mkdir(parents=True, exist_ok=True)
            wav = stack.enter_context(wave.open(str(session / "audio_continuous.wav"), "wb"))
            wav.setnchannels(channels)
            wav.setsampwidth(2)
            wav.setframerate(rate)
            index_file = stack.enter_context((session / "audio_index.csv").open("w", newline="", encoding="utf-8"))
            index = csv.writer(index_file)
            index.writerow(["packet_number", "first_sample_timestamp_us", "sample_rate_hz",
                            "frames", "wav_frame_offset", "timing_basis", "adc_timestamp_us",
                            "adc_minus_frame_clock_us", "adc_boundary_delta_us", "detected_gap_us"])
        def callback(indata, frames, timing, status):
            if not stop.is_set():
                capture.callback(indata, frames, timing, status)
        stream = stack.enter_context(sd.RawInputStream(
            device=selector, samplerate=rate, channels=channels, dtype="int16",
            blocksize=0, latency="high", callback=callback))
        print(f"USB microphone: {info['name']} | {rate} Hz | {channels} channel(s)", flush=True)
        number, offset, last_end_us = 0, 0, None
        last_received = time.monotonic()
        while not stop.is_set() or not capture.chunks.empty():
            if capture.failed.is_set():
                raise RuntimeError(capture.error)
            try:
                first_us, frames, raw, adc_us, drift_us, boundary_us, gap_us = capture.chunks.get(timeout=0.25)
            except queue.Empty:
                if not stream.active or time.monotonic() - last_received > 3:
                    raise RuntimeError("USB microphone stream stopped; check USB connection")
                continue
            last_received = time.monotonic()
            if capture.failed.is_set():
                raise RuntimeError(capture.error)
            if last_end_us is not None and first_us < last_end_us - 1000:
                raise RuntimeError("USB microphone timestamps moved backwards/overlapped")
            last_end_us = first_us + frames * 1_000_000 // rate
            if number == 0:
                metadata["timing_basis"] = capture.timing_basis
                windows.configure_audio(metadata)
                if live is not None:
                    live.configure_audio(metadata)
                if record:
                    (session / "audio_metadata.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")
            # Promote before shifting so negative/extreme PCM16 samples stay exact.
            audio = np.frombuffer(raw, dtype=np.int16).reshape(frames, channels).astype(np.int32) << 8
            if wav is not None:
                # WAV is little endian even on hosts with a different native byte order.
                wav.writeframesraw((audio >> 8).astype("<i2").tobytes())
                index.writerow([number, first_us, rate, frames, offset, capture.timing_basis,
                                adc_us, drift_us, boundary_us, gap_us])
                index_file.flush()
            windows.add_regular_samples("audio", first_us, rate, audio)
            if live is not None:
                live.audio(number, first_us, rate, audio)
            debug.record_audio(dict(packet_number=number, first_sample_timestamp_us=first_us,
                                    sample_rate_hz=rate), audio)
            number += 1
            offset += frames
        if capture.failed.is_set():
            raise RuntimeError(capture.error)
        if record:
            (session / "audio_timing_audit.json").write_text(json.dumps(dict(
                timing_basis=capture.timing_basis, nominal_sample_rate_hz=rate,
                recorded_frames=offset, adc_minus_frame_clock_min_us=capture.adc_minus_frame_min_us,
                adc_minus_frame_clock_max_us=capture.adc_minus_frame_max_us,
                adc_boundary_delta_min_us=capture.boundary_delta_min_us,
                adc_boundary_delta_max_us=capture.boundary_delta_max_us,
                discontinuity_limit_us=1_000,
                detected_gap_count=capture.gap_count,
                detected_gap_total_us=capture.gap_total_us,
                gap_rejection_limit_us=10_000,
                cross_device_alignment_validated=False,
            ), indent=2) + "\n", encoding="utf-8")
