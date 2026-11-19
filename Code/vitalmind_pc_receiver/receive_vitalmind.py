"""Receive USB microphone and/or SPP streams: Control D HR/SpO2, ECG/temperature.

The biosignal protocol is schema v2. Raw PPG packets are rejected and never stored.
Device readings retain their BLE-receipt timestamps, source, validity and IDs in
five-second NPZ windows. No host-side HR/SpO2 estimation is performed.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import struct
import tempfile
import threading
import time
import wave
from collections import defaultdict
from contextlib import nullcontext
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import serial
from processed_vitals import ProcessedVitals, validate_packet
from vitals_processing import Tmp117Reading, parse_tmp117
from usb_audio import add_audio_arguments, validate_audio_arguments, usb_audio_worker

AUDIO_MAGIC = b"AUD2"
AUDIO_HEADER = struct.Struct("<IBBBBBBHIQIHH")
AUDIO_SENSOR_TYPE = 1
WINDOW_US = 5_000_000
REORDER_US = 3_000_000
MAX_PENDING_WINDOWS = 12


class ClockSyncError(RuntimeError):
    """Raised when the Bluetooth SPP link cannot complete PING/PONG sync."""


def crc16_ccitt(data: bytes, crc: int = 0xFFFF) -> int:
    for value in data:
        crc ^= value << 8
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) ^ 0x1021) & 0xFFFF
            else:
                crc = (crc << 1) & 0xFFFF
    return crc


def decode_signed_24le(payload: bytes) -> np.ndarray:
    """Losslessly sign-extend packed signed 24-bit audio to int32."""
    raw = np.frombuffer(payload, dtype=np.uint8).reshape(-1, 3)
    values = (
        raw[:, 0].astype(np.int32)
        | (raw[:, 1].astype(np.int32) << 8)
        | (raw[:, 2].astype(np.int32) << 16)
    )
    values[(values & 0x800000) != 0] -= 1 << 24
    return values


def optional_number(value) -> str:
    """A compact terminal representation that distinguishes null from zero."""
    return "null" if value is None else str(value)


class TerminalDebug:
    """Optional concise live sensor diagnostics; it never changes saved data."""

    def __init__(self, enabled: bool, audio_interval_s: float):
        self.enabled = enabled
        self.audio_interval_s = audio_interval_s
        self.audio_started = time.monotonic()
        self.last_audio_print = self.audio_started
        self.audio_frames = 0
        self.audio_packets = 0
        self.latest_audio_packet: dict | None = None
        self.left_min: int | None = None
        self.left_max: int | None = None
        self.right_min: int | None = None
        self.right_max: int | None = None

    def record_vitals(
        self,
        packet: dict,
        ecg_count: int,
        temperature_raw: np.ndarray,
        temperature_valid: np.ndarray,
        temperature_labels: tuple[str, str] | None,
        tmp117: Tmp117Reading | None = None,
    ) -> None:
        if not self.enabled:
            return

        temperature_text = "temperature_samples=0"
        if len(temperature_raw):
            labels = temperature_labels or ("skin", "ambient")
            values: list[str] = []
            for index, label in enumerate(labels):
                raw = (
                    str(int(temperature_raw[index]))
                    if temperature_valid[index]
                    else "null"
                )
                values.append(f"{label}_raw_1_16C={raw}")
            temperature_text = "DS18B20 " + " ".join(values)
        if tmp117 is not None:
            temperature_text = "TMP117 unavailable"
            if tmp117.raw is not None:
                temperature_text = f"TMP117 raw_1_128C={tmp117.raw} temp={tmp117.celsius:.3f} C"

        print(
            "[VITALS] "
            f"pkt={packet.get('packet_number')} "
            f"ts={packet.get('first_sample_timestamp_us')} us | "
            f"ECG_samples={ecg_count} lead_off="
            f"{optional_number(packet.get('lead_off'))} | "
            f"{temperature_text} | "
            f"HR={optional_number(packet.get('heart_rate_bpm'))} bpm | "
            f"SpO2={optional_number(packet.get('spo2_percent'))}% | "
            f"status={packet.get('oximeter_status')} source=control_d"
        )

    def record_audio(self, packet: dict, audio: np.ndarray) -> None:
        if not self.enabled or len(audio) == 0:
            return

        if self.latest_audio_packet is None:
            # Clock synchronization may take several seconds. Start the rate
            # timer with the first audio packet, not before opening the port.
            self.last_audio_print = time.monotonic()

        left = audio[:, 0]
        right = audio[:, 1] if audio.shape[1] > 1 else None
        left_min = int(left.min())
        left_max = int(left.max())
        right_min = int(right.min()) if right is not None else None
        right_max = int(right.max()) if right is not None else None
        self.left_min = left_min if self.left_min is None else min(self.left_min, left_min)
        self.left_max = left_max if self.left_max is None else max(self.left_max, left_max)
        if right is not None:
            self.right_min = right_min if self.right_min is None else min(self.right_min, right_min)
            self.right_max = right_max if self.right_max is None else max(self.right_max, right_max)
        self.audio_frames += len(audio)
        self.audio_packets += 1
        self.latest_audio_packet = packet

        now = time.monotonic()
        elapsed = now - self.last_audio_print
        if elapsed < self.audio_interval_s:
            return
        rate = self.audio_frames / elapsed
        expected = int(packet["sample_rate_hz"])
        print(
            "[AUDIO] "
            f"latest_pkt={packet['packet_number']} "
            f"ts={packet['first_sample_timestamp_us']} us | "
            f"packets={self.audio_packets} frames={self.audio_frames} | "
            f"received_rate={rate:.0f}/{expected} frames/s "
            f"({rate / expected * 100:.1f}%) | "
            f"channels={audio.shape[1]} ch1_raw_int24=[{self.left_min}, {self.left_max}] | "
            f"right_raw_int24=[{self.right_min}, {self.right_max}]"
        )
        self.last_audio_print = now
        self.audio_frames = 0
        self.audio_packets = 0
        self.left_min = self.left_max = None
        self.right_min = self.right_max = None


class FiveSecondWindows:
    """Thread-safe collector which splits regular samples at five-second edges."""

    def __init__(
        self, output_dir: Path, require_audio: bool = True,
        require_vitals: bool = True,
    ):
        self.output_dir = output_dir
        self.require_audio = require_audio
        self.require_vitals = require_vitals
        self.windows: dict[int, dict] = defaultdict(
            lambda: {
                "audio": [],
                "audio_timestamps": [],
                "ecg": [],
                "ecg_timestamps": [],
                "temperature": [],
                "temperature_valid": [],
                "temperature_timestamps": [],
                "tmp117": [],
                "vitals": [],
            }
        )
        self.progress: dict[str, int | None] = {"audio": None, "vitals": None}
        self.sample_rates = {
            "audio": 16000,
            "ecg": 500,
            "temperature": 1,
        }
        self.temperature_labels = ("skin", "ambient")
        self.temperature_rom_hex: tuple[str | None, str | None] = (None, None)
        self.closed_through = -1
        self.lock = threading.Lock()
        self.late_dropped = dict(audio=0, ecg=0, temperature=0, tmp117=0, vitals=0)
        self.windows_written = dict(watermark=0, pending_limit=0, shutdown=0)
        self.audio_metadata = dict(source="esp32_bluetooth", channels=2,
                                   capture_sample_bits=24, timing_basis="esp32_clock_sync")

    def configure_audio(self, metadata):
        with self.lock:
            self.audio_metadata = dict(metadata)
            self.sample_rates["audio"] = int(metadata["sample_rate_hz"])

    def status(self) -> dict:
        with self.lock:
            return dict(pending_windows=len(self.windows), max_pending_windows=MAX_PENDING_WINDOWS,
                        late_dropped=dict(self.late_dropped), windows_written=dict(self.windows_written))

    def _is_late(self, kind: str, start: int, count: int = 1) -> bool:
        if start >= self.closed_through:
            return False
        self.late_dropped[kind] += count
        return True

    def _advance_locked(self, stream: str, timestamp_us: int) -> None:
        previous = self.progress[stream]
        self.progress[stream] = timestamp_us if previous is None else max(previous, timestamp_us)
        self._flush_complete_locked()

    def add_regular_samples(
        self,
        kind: str,
        first_us: int,
        rate_hz: int,
        values: np.ndarray,
    ) -> None:
        if kind not in {"audio", "ecg"}:
            raise ValueError("Only audio and ECG have regular sample arrays")
        if len(values) == 0:
            return
        if rate_hz <= 0:
            raise ValueError(f"{kind} sample rate must be positive, got {rate_hz}")

        timestamps = first_us + (
            np.arange(len(values), dtype=np.int64) * 1_000_000 // rate_hz
        )
        window_starts = timestamps // WINDOW_US * WINDOW_US

        with self.lock:
            for start in np.unique(window_starts):
                mask = window_starts == start
                if self._is_late(kind, int(start), int(np.count_nonzero(mask))):
                    continue
                self.sample_rates[kind] = int(rate_hz)
                self.windows[int(start)][kind].append(values[mask].copy())
                self.windows[int(start)][f"{kind}_timestamps"].append(
                    timestamps[mask].copy()
                )
            self._advance_locked("audio" if kind == "audio" else "vitals", int(timestamps[-1]))

    def add_vital_reading(self, reading: dict) -> None:
        timestamp_us = reading["timestamp_us"]
        start = timestamp_us // WINDOW_US * WINDOW_US
        with self.lock:
            if self._is_late("vitals", start):
                return
            self.windows[start]["vitals"].append(dict(reading))
            self._bound_pending_locked()

    def add_temperature_sample(
        self,
        timestamp_us: int,
        rate_hz: int,
        raw_1_16_c: np.ndarray,
        valid: np.ndarray,
        labels: tuple[str, str],
        rom_hex: tuple[str | None, str | None],
    ) -> None:
        """Store one raw, labelled two-sensor DS18B20 reading."""
        if raw_1_16_c.shape != (2,) or valid.shape != (2,):
            raise ValueError("DS18B20 sample must contain exactly skin and ambient values")
        if rate_hz <= 0:
            raise ValueError(f"temperature sample rate must be positive, got {rate_hz}")

        start = timestamp_us // WINDOW_US * WINDOW_US
        with self.lock:
            if self._is_late("temperature", start):
                return
            self.sample_rates["temperature"] = int(rate_hz)
            self.temperature_labels = labels
            self.temperature_rom_hex = rom_hex
            self.windows[start]["temperature"].append(raw_1_16_c.reshape(1, 2).copy())
            self.windows[start]["temperature_valid"].append(valid.reshape(1, 2).copy())
            self.windows[start]["temperature_timestamps"].append(
                np.array([timestamp_us], dtype=np.int64)
            )
            self._advance_locked("vitals", int(timestamp_us))

    def add_tmp117(self, reading: Tmp117Reading) -> None:
        start = reading.timestamp_us // WINDOW_US * WINDOW_US
        with self.lock:
            if self._is_late("tmp117", start):
                return
            self.windows[start]["tmp117"].append(reading)
            self._advance_locked("vitals", reading.timestamp_us)

    def advance_vitals(self, timestamp_us: int) -> None:
        with self.lock:
            self._advance_locked("vitals", int(timestamp_us))

    def _flush_complete_locked(self) -> None:
        required_progress = [
            self.progress[kind]
            for kind, required in (
                ("audio", self.require_audio),
                ("vitals", self.require_vitals),
            )
            if required
        ]
        if required_progress and all(value is not None for value in required_progress):
            watermark = min(required_progress) - REORDER_US
            for start in sorted(self.windows):
                if start + WINDOW_US <= watermark:
                    self._write_locked(start, "watermark")
        self._bound_pending_locked()

    def _bound_pending_locked(self) -> None:
        # A stalled or missing required stream cannot grow pending memory forever.
        while len(self.windows) > MAX_PENDING_WINDOWS:
            self._write_locked(min(self.windows), "pending_limit")

    def _write_locked(self, start: int, reason: str) -> None:
        data = self.windows[start]
        audio = (
            np.concatenate(data["audio"], axis=0)
            if data["audio"]
            else np.empty((0, self.audio_metadata["channels"]), np.int32)
        )
        ecg = (
            np.concatenate(data["ecg"])
            if data["ecg"]
            else np.empty(0, np.uint16)
        )
        temperature = (
            np.concatenate(data["temperature"], axis=0)
            if data["temperature"]
            else np.empty((0, 2), np.int16)
        )
        temperature_valid = (
            np.concatenate(data["temperature_valid"], axis=0)
            if data["temperature_valid"]
            else np.empty((0, 2), np.bool_)
        )
        audio_timestamps = (
            np.concatenate(data["audio_timestamps"])
            if data["audio_timestamps"]
            else np.empty(0, np.int64)
        )
        ecg_timestamps = (
            np.concatenate(data["ecg_timestamps"])
            if data["ecg_timestamps"]
            else np.empty(0, np.int64)
        )
        temperature_timestamps = (
            np.concatenate(data["temperature_timestamps"])
            if data["temperature_timestamps"]
            else np.empty(0, np.int64)
        )
        vital_rows = data["vitals"]
        tmp117 = data["tmp117"]

        arrays = dict(
            window_start_unix_us=np.int64(start),
            window_end_unix_us=np.int64(start + WINDOW_US),
            capture_session_id=np.asarray(self.output_dir.name),
            window_close_reason=np.asarray(reason),
            window_watermark_finalized=np.bool_(reason == "watermark"),
            audio_sample_rate_hz=np.int32(self.sample_rates["audio"]),
            audio_int24_in_int32=audio,
            audio_channels=np.int32(self.audio_metadata["channels"]),
            audio_source=np.asarray(self.audio_metadata["source"]),
            audio_capture_sample_bits=np.int32(self.audio_metadata["capture_sample_bits"]),
            audio_timing_basis=np.asarray(self.audio_metadata["timing_basis"]),
            audio_timestamp_unix_us=audio_timestamps,
            ecg_sample_rate_hz=np.int32(self.sample_rates["ecg"]),
            ecg_adc_counts=ecg,
            ecg_timestamp_unix_us=ecg_timestamps,
            ds18b20_sample_rate_hz=np.int32(self.sample_rates["temperature"]),
            ds18b20_sensor_labels=np.asarray(self.temperature_labels, dtype="U16"),
            ds18b20_rom_hex=np.asarray(
                ["" if value is None else value for value in self.temperature_rom_hex],
                dtype="U16",
            ),
            ds18b20_raw_1_16_c=temperature,
            ds18b20_valid=temperature_valid,
            ds18b20_timestamp_unix_us=temperature_timestamps,
            tmp117_raw_1_128_c=np.array([r.raw if r.raw is not None else 0 for r in tmp117], dtype=np.int16),
            tmp117_celsius=np.array([r.celsius if r.raw is not None else np.nan for r in tmp117], dtype=np.float32),
            tmp117_valid=np.array([r.raw is not None for r in tmp117], dtype=np.bool_),
            tmp117_timestamp_unix_us=np.array([r.timestamp_us for r in tmp117], dtype=np.int64),
            schema_version=np.int32(2),
            vitals_measurement_timestamp_us=np.array([r["timestamp_us"] for r in vital_rows], dtype=np.int64),
            heart_rate_bpm=np.array([np.nan if r["heart_rate_bpm"] is None else r["heart_rate_bpm"] for r in vital_rows], dtype=np.float32),
            spo2_percent=np.array([np.nan if r["spo2_percent"] is None else r["spo2_percent"] for r in vital_rows], dtype=np.float32),
            spo2_confidence_percent=np.full(len(vital_rows), np.nan, dtype=np.float32),
            oximeter_reading_id=np.array([r["reading_id"] for r in vital_rows], dtype=np.uint64),
            oximeter_valid=np.array([r["valid"] for r in vital_rows], dtype=np.bool_),
            oximeter_status=np.asarray([r["status"] for r in vital_rows], dtype="U16"),
            vitals_source=np.asarray([r["source"] for r in vital_rows], dtype="U16"),
            vitals_timing_basis=np.asarray([r["timing_basis"] for r in vital_rows], dtype="U24"),
            **({"audio_stereo_int24_in_int32": audio} if self.audio_metadata["channels"] == 2 else {}),
        )
        target = self.output_dir / "windows" / f"window_{start}.npz"
        if target.exists():
            raise FileExistsError(f"Refusing to overwrite completed recording: {target}")
        # The replay reader should see a full archive or no archive.
        with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".window_", delete=False) as temp:
            temporary = Path(temp.name)
            try:
                np.savez_compressed(temp, **arrays)
                temp.close()
                os.replace(temporary, target)
            finally:
                temporary.unlink(missing_ok=True)
        self.windows.pop(start)
        self.closed_through = max(self.closed_through, start + WINDOW_US)
        self.windows_written[reason] += 1
        print(
            f"Saved window {start}: audio={len(audio)}, ECG={len(ecg)}, "
            f"TMP117={len(tmp117)}, DS18B20={len(temperature)}, vitals={len(vital_rows)}"
        )

    def flush_all(self) -> None:
        with self.lock:
            for start in sorted(list(self.windows)):
                self._write_locked(start, "shutdown")


def read_exact(port: serial.Serial, size: int, stop: threading.Event) -> bytes | None:
    data = bytearray()
    while len(data) < size and not stop.is_set():
        chunk = port.read(size - len(data))
        if chunk:
            data.extend(chunk)
    return bytes(data) if len(data) == size else None


def find_magic(port: serial.Serial, magic: bytes, stop: threading.Event) -> bool:
    matched = 0
    while not stop.is_set():
        byte = port.read(1)
        if not byte:
            continue
        if byte[0] == magic[matched]:
            matched += 1
        else:
            matched = 1 if byte == magic[:1] else 0
        if matched == len(magic):
            return True
    return False


def write_clock_command(
    port: serial.Serial,
    command: str,
    attempts: int = 3,
) -> None:
    """Write one clock command, allowing Windows Bluetooth time to connect."""
    payload = command.encode("ascii")
    last_error: Exception | None = None

    for attempt in range(1, attempts + 1):
        try:
            written = port.write(payload)
            if written != len(payload):
                raise serial.SerialTimeoutException(
                    f"only {written}/{len(payload)} bytes were written"
                )
            return
        except serial.SerialTimeoutException as error:
            last_error = error
            try:
                port.reset_output_buffer()
            except serial.SerialException:
                pass
            if attempt < attempts:
                print(
                    f"Bluetooth write timeout on {port.port}; "
                    f"retrying ({attempt}/{attempts})..."
                )
                time.sleep(1.0)

    raise ClockSyncError(
        f"cannot write clock-sync data to {port.port} after {attempts} attempts. "
        "On Windows, use the outgoing Bluetooth COM port assigned to the "
        "selected VitalMind ESP32. Close any other program using that COM "
        "port, then power-cycle the ESP32 and reconnect Bluetooth. "
        f"Last error: {last_error}"
    ) from last_error


def synchronize_clock(
    port: serial.Serial, trials: int = 3, reply_timeout_s: float = 12.0
) -> None:
    """Collect full PONG lines across serial timeouts; use the lowest RTT."""
    time.sleep(3.0)
    port.reset_input_buffer()
    best: tuple[int, int] | None = None
    pending = bytearray()

    for trial in range(trials):
        host_send_us = time.time_ns() // 1000
        print(f"Clock sync {port.port}: attempt {trial + 1}/{trials}...")
        write_clock_command(port, f"PING,{host_send_us}\n")
        deadline = time.monotonic() + reply_timeout_s
        matched = False

        while time.monotonic() < deadline and not matched:
            chunk = port.readline()
            if not chunk:
                continue
            pending.extend(chunk)
            while b"\n" in pending:
                line, _, remainder = pending.partition(b"\n")
                pending = bytearray(remainder)
                host_receive_us = time.time_ns() // 1000
                try:
                    label, echoed, esp_receive = line.decode("ascii").strip().split(",")
                    if label != "PONG" or int(echoed) != host_send_us:
                        continue
                    esp_receive_us = int(esp_receive)
                    if esp_receive_us < 0:
                        continue
                except (UnicodeDecodeError, ValueError):
                    continue
                rtt = host_receive_us - host_send_us
                if rtt < 0:
                    continue
                offset = (host_send_us + host_receive_us) // 2 - esp_receive_us
                if best is None or rtt < best[0]:
                    best = (rtt, offset)
                matched = True
                break
            if len(pending) > 4096:
                pending.clear()
        time.sleep(0.02)

    if best is None:
        raise ClockSyncError(
            f"clock synchronization received no valid PONG from {port.port}. "
            "Close other receivers, keep rfcomm connect stopped when using bind, "
            "and inspect the ESP32 USB monitor's Bluetooth connection state."
        )
    write_clock_command(port, f"OFFSET,{best[1]}\n")
    print(f"Synchronized {port.port}; best Bluetooth RTT={best[0]} us")


def audio_worker(
    port_name: str,
    session: Path,
    windows: FiveSecondWindows,
    stop: threading.Event,
    debug: TerminalDebug,
    live=None,
    record: bool = True,
) -> None:
    with (
        serial.Serial(port_name, 115200, timeout=0.2, write_timeout=1) as port,
        (session / "audio_packets.bin").open("ab") if record else open(os.devnull, "ab") as packet_file,
        (session / "audio_index.csv").open("a", newline="", encoding="utf-8") if record else open(os.devnull, "a", newline="", encoding="utf-8") as index_file,
        wave.open(str(session / "audio_continuous.wav"), "wb") if record else nullcontext(None) as continuous_wav,
    ):
        writer = csv.writer(index_file)
        if index_file.tell() == 0:
            writer.writerow(
                [
                    "packet_number",
                    "first_sample_timestamp_us",
                    "sample_rate_hz",
                    "frames",
                    "file_offset",
                    "packet_bytes",
                ]
            )

        if continuous_wav is not None:
            continuous_wav.setnchannels(2)
            continuous_wav.setsampwidth(2)
            continuous_wav.setframerate(16000)
        continuous_rate = None
        synchronize_clock(port)
        previous_packet: int | None = None

        while not stop.is_set():
            if not find_magic(port, AUDIO_MAGIC, stop):
                break
            rest = read_exact(port, AUDIO_HEADER.size - 4, stop)
            if rest is None:
                break
            header_bytes = AUDIO_MAGIC + rest
            (
                _, version, sensor_type, flags, channels, width, _, frames,
                packet_no, first_us, rate_hz, payload_len, received_crc,
            ) = AUDIO_HEADER.unpack(header_bytes)
            valid_header = (
                version == 1
                and sensor_type == AUDIO_SENSOR_TYPE
                and channels == 2
                and width == 3
                and frames > 0
                and 0 < rate_hz <= 192000
                and payload_len == frames * channels * width
                and payload_len <= 4096
            )
            if not valid_header:
                continue

            payload = read_exact(port, payload_len, stop)
            if payload is None:
                break
            if crc16_ccitt(header_bytes[:-2] + payload) != received_crc:
                print(f"Audio CRC failure near packet {packet_no}")
                continue
            if (flags & 0x01) == 0:
                continue
            if previous_packet is not None and packet_no != previous_packet + 1:
                print(
                    f"Audio packet gap: expected {previous_packet + 1}, "
                    f"received {packet_no}"
                )
            previous_packet = packet_no

            offset = packet_file.tell()
            packet_file.write(header_bytes + payload)
            packet_file.flush()
            writer.writerow(
                [packet_no, first_us, rate_hz, frames, offset, len(header_bytes) + len(payload)]
            )
            index_file.flush()

            audio = decode_signed_24le(payload).reshape(frames, 2)
            if continuous_wav is not None:
                if continuous_rate is None:
                    continuous_rate = rate_hz
                    continuous_wav.setframerate(rate_hz)
                elif rate_hz != continuous_rate:
                    raise ValueError("Audio sample rate changed during continuous recording")
                continuous_wav.writeframesraw((audio >> 8).astype("<i2").tobytes())
            windows.add_regular_samples("audio", first_us, rate_hz, audio)
            if live is not None:
                live.audio(packet_no, first_us, rate_hz, audio)
            debug.record_audio(
                {
                    "packet_number": packet_no,
                    "first_sample_timestamp_us": first_us,
                    "sample_rate_hz": rate_hz,
                },
                audio,
            )


def parse_raw_temperature(
    packet: dict,
) -> tuple[
    np.ndarray,
    np.ndarray,
    int | None,
    int | None,
    tuple[str, str] | None,
    tuple[str | None, str | None] | None,
]:
    """Validate one labelled raw DS18B20 skin/ambient reading.

    Invalid sensors are represented by a zero placeholder in the raw integer
    array and a matching False entry in the separate validity array. The
    validity array is what distinguishes an actual raw zero from missing data.
    """
    raw_values = packet.get("ds18b20_raw_1_16_c", [])
    if not raw_values:
        empty_raw = np.empty((0, 2), dtype=np.int16)
        empty_valid = np.empty((0, 2), dtype=np.bool_)
        return empty_raw, empty_valid, None, None, None, None

    valid_values = packet.get("ds18b20_valid")
    labels = packet.get("ds18b20_sensor_labels")
    rom_hex = packet.get("ds18b20_rom_hex")
    if (
        not isinstance(raw_values, list)
        or not isinstance(valid_values, list)
        or not isinstance(labels, list)
        or not isinstance(rom_hex, list)
        or len(raw_values) != 2
        or len(valid_values) != 2
        or len(labels) != 2
        or len(rom_hex) != 2
    ):
        raise ValueError("DS18B20 packet must contain two raw values, flags, labels, and ROM IDs")
    if tuple(labels) != ("skin", "ambient"):
        raise ValueError(f"unexpected DS18B20 labels {labels!r}")

    raw = np.zeros(2, dtype=np.int16)
    valid = np.asarray(valid_values, dtype=np.bool_)
    for index, is_valid in enumerate(valid):
        if is_valid:
            if raw_values[index] is None:
                raise ValueError("valid DS18B20 value cannot be null")
            value = int(raw_values[index])
            if not -32768 <= value <= 32767:
                raise ValueError(f"DS18B20 raw value out of int16 range: {value}")
            raw[index] = value
        elif raw_values[index] is not None:
            raise ValueError("invalid DS18B20 value must be null")

    timestamp_us = int(packet["ds18b20_sample_timestamp_us"])
    rate_hz = int(packet["ds18b20_sample_rate_hz"])
    if rate_hz <= 0:
        raise ValueError(f"invalid DS18B20 sample rate {rate_hz}")
    parsed_rom_hex = tuple(None if value is None else str(value) for value in rom_hex)
    return (
        raw.reshape(1, 2),
        valid.reshape(1, 2),
        timestamp_us,
        rate_hz,
        ("skin", "ambient"),
        parsed_rom_hex,
    )


def vitals_worker(
    port_name: str,
    session: Path,
    windows: FiveSecondWindows,
    stop: threading.Event,
    debug: TerminalDebug,
    live=None,
    record: bool = True,
) -> None:
    with (
        serial.Serial(port_name, 115200, timeout=0.2, write_timeout=1) as port,
        (session / "vitals.jsonl").open("a", encoding="utf-8") if record else open(os.devnull, "a", encoding="utf-8") as log,
    ):
        synchronize_clock(port)
        processed = ProcessedVitals()
        previous_packet: int | None = None
        partial_line = bytearray()
        discard_until_newline = False

        while not stop.is_set():
            chunk = port.readline()
            if not chunk:
                continue
            if discard_until_newline:
                if chunk.endswith(b"\n"):
                    discard_until_newline = False
                continue
            partial_line.extend(chunk)
            if len(partial_line) > 65536:
                partial_line.clear()
                discard_until_newline = not chunk.endswith(b"\n")
                print("Dropped oversized vitals line; waiting for the next packet.")
                continue
            if not partial_line.endswith(b"\n"):
                continue
            line = bytes(partial_line)
            partial_line.clear()
            try:
                packet = json.loads(line)
            except (UnicodeDecodeError, json.JSONDecodeError):
                continue
            if not isinstance(packet, dict) or packet.get("sensor_type") != "vitals":
                continue

            try:
                validate_packet(packet)
                tmp117 = parse_tmp117(packet)
                packet_no = int(packet["packet_number"])
                first_us = int(packet["first_sample_timestamp_us"])
                ecg = np.asarray(packet.get("ecg_samples", []), dtype=np.uint16)
                if len(ecg) and int(packet["ecg_sample_rate_hz"]) <= 0:
                    raise ValueError("Invalid ECG sample rate")
                (
                    temperature_raw,
                    temperature_valid,
                    temperature_timestamp_us,
                    temperature_rate_hz,
                    temperature_labels,
                    temperature_rom_hex,
                ) = parse_raw_temperature(packet)
            except (KeyError, TypeError, ValueError) as error:
                print(f"Dropped malformed vitals packet: {error}")
                continue

            if previous_packet is not None and packet_no <= previous_packet and packet_no != 0:
                continue
            if packet_no == 0 and previous_packet == 0:
                continue
            if previous_packet is not None and packet_no != previous_packet + 1:
                print(f"Vitals packet gap/restart: expected {previous_packet + 1}, received {packet_no}")
            previous_packet = packet_no
            reading = processed.update(packet)
            log.write(json.dumps(packet, separators=(",", ":"), allow_nan=False) + "\n")
            log.flush()
            if reading is not None:
                windows.add_vital_reading(reading)

            added_regular_samples = False
            if len(ecg):
                ecg_rate_hz = int(packet["ecg_sample_rate_hz"])
                windows.add_regular_samples("ecg", first_us, ecg_rate_hz, ecg)
                added_regular_samples = True
            if len(temperature_raw):
                assert (
                    temperature_timestamp_us is not None
                    and temperature_rate_hz is not None
                    and temperature_labels is not None
                    and temperature_rom_hex is not None
                )
                windows.add_temperature_sample(
                    temperature_timestamp_us,
                    temperature_rate_hz,
                    temperature_raw[0],
                    temperature_valid[0],
                    temperature_labels,
                    temperature_rom_hex,
                )
                added_regular_samples = True
            if tmp117 is not None:
                windows.add_tmp117(tmp117)
                added_regular_samples = True
            if not added_regular_samples:
                windows.advance_vitals(first_us)

            if live is not None:
                live.vitals(packet, ecg, temperature_raw, temperature_valid, temperature_labels, tmp117)
            debug.record_vitals(
                packet,
                len(ecg),
                temperature_raw[0] if len(temperature_raw) else np.empty(0, np.int16),
                temperature_valid[0] if len(temperature_valid) else np.empty(0, np.bool_),
                temperature_labels,
                tmp117,
            )


def worker_entry(
    name: str,
    worker,
    stop: threading.Event,
    *worker_args,
    errors=None,
) -> None:
    """Turn expected serial/clock failures into one useful terminal message."""
    try:
        worker(*worker_args)
    except Exception as error:
        print(f"\n{name} receiver stopped: {error}")
        if errors is not None:
            errors.append(f"{name}: {error}")
        stop.set()


def main() -> None:
    parser = argparse.ArgumentParser()
    add_audio_arguments(parser)
    parser.add_argument("--vitals-port", help="e.g. COM8 or /dev/rfcomm1")
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--vitals-only",
        action="store_true",
        help="run without the audio ESP and flush windows using vitals timestamps only",
    )
    mode_group.add_argument(
        "--audio-only",
        action="store_true",
        help="run without the vitals ESP and flush windows using audio timestamps only",
    )
    parser.add_argument("--output", default="captures")
    parser.add_argument(
        "--debug",
        action="store_true",
        help="print Control D readings, ECG and audio diagnostics without changing files",
    )
    parser.add_argument(
        "--debug-audio-interval",
        type=float,
        default=1.0,
        help="seconds between audio debug lines (default: 1.0)",
    )
    args = parser.parse_args()
    if not validate_audio_arguments(parser, args):
        return
    if args.vitals_only and (args.audio_port or args.audio_device is not None):
        parser.error("--vitals-only cannot be combined with an audio source")
    if not args.vitals_only and not (args.audio_port or args.audio_device is not None):
        parser.error("--audio-device (USB) or --audio-port (legacy) is required unless --vitals-only is used")
    if not args.audio_only and not args.vitals_port:
        parser.error("--vitals-port is required unless --audio-only is used")
    if args.debug_audio_interval <= 0:
        parser.error("--debug-audio-interval must be positive")
    if args.audio_port and args.audio_port == args.vitals_port:
        parser.error("audio and vitals require different serial ports")
    if args.audio_only and args.vitals_port:
        parser.error("--audio-only cannot be combined with --vitals-port")

    # Separate sessions even when switching modes more than once per second.
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    session = Path(args.output) / f"session_{stamp}"
    (session / "windows").mkdir(parents=True)

    windows = FiveSecondWindows(
        session,
        require_audio=not args.vitals_only,
        require_vitals=not args.audio_only,
    )
    debug = TerminalDebug(args.debug, args.debug_audio_interval)
    stop = threading.Event()
    threads = []
    errors = []
    if not args.audio_only:
        threads.append(
            threading.Thread(
                target=worker_entry,
                args=(
                    "Vitals",
                    vitals_worker,
                    stop,
                    args.vitals_port,
                    session,
                    windows,
                    stop,
                    debug,
                ),
                daemon=True,
                kwargs={"errors": errors},
            )
        )
    if not args.vitals_only:
        threads.insert(
            0,
            threading.Thread(
                target=worker_entry,
                args=(
                    "Audio",
                    (audio_worker if args.audio_port else
                     lambda *a: usb_audio_worker(*a, rate=args.audio_rate, channels=args.audio_channels)),
                    stop,
                    args.audio_port if args.audio_port else args.audio_device,
                    session,
                    windows,
                    stop,
                    debug,
                ),
                daemon=True,
                kwargs={"errors": errors},
            ),
        )
    for thread in threads:
        thread.start()

    mode = (
        "vitals only" if args.vitals_only
        else "audio only" if args.audio_only
        else "audio + vitals"
    )
    print(f"Recording {mode} into {session}. Press Ctrl+C to stop.")
    try:
        while all(thread.is_alive() for thread in threads):
            time.sleep(0.5)
    except KeyboardInterrupt:
        print("Stopping...")
    finally:
        stop.set()
        for thread in threads:
            thread.join(timeout=2)
        if any(thread.is_alive() for thread in threads):
            print("A worker is still blocked; pending recording windows were not flushed.")
        else:
            windows.flush_all()
    if errors:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
