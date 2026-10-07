"""Receive, validate and save VitalMind Bluetooth SPP sensor streams.

The audio node sends binary stereo packed-int24 packets. The biosignal node
sends newline-delimited JSON containing raw MAX32664/Pulse Express red and IR
PPG counts, raw DS18B20 temperature words, and (when fitted) raw AD8232 ECG
ADC counts. This receiver only parses, timestamps and stores raw data. It does
not calculate HR, SpO2, or temperature in degrees Celsius.

Output is lossless five-second NumPy windows plus the original received
packets. Recording also creates audio_continuous.wav by joining received
samples, without adding timestamp-derived silence. Its playback timeline does
not reconstruct capture gaps; the original packet timestamps remain available.
A later preprocessing/synchronization script can consume the raw arrays.
Use --vitals-only or --audio-only to test either ESP independently.
With neither option, record both synchronized streams together.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import struct
import threading
import time
import wave
from collections import defaultdict
from contextlib import nullcontext
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import serial

AUDIO_MAGIC = b"AUD2"
AUDIO_HEADER = struct.Struct("<IBBBBBBHIQIHH")
AUDIO_SENSOR_TYPE = 1
WINDOW_US = 5_000_000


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
        ppg: np.ndarray,
        ppg_rate_hz: int | None,
        temperature_raw: np.ndarray,
        temperature_valid: np.ndarray,
        temperature_labels: tuple[str, str] | None,
    ) -> None:
        if not self.enabled:
            return

        ppg_text = "PPG_samples=0"
        if len(ppg):
            red_min, ir_min = ppg.min(axis=0)
            red_max, ir_max = ppg.max(axis=0)
            ppg_text = (
                f"PPG_samples={len(ppg)} @ {ppg_rate_hz} Hz "
                f"red_raw=[{int(red_min)}, {int(red_max)}] "
                f"ir_raw=[{int(ir_min)}, {int(ir_max)}]"
            )

        temperature_text = "DS18B20_samples=0"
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

        print(
            "[VITALS] "
            f"pkt={packet.get('packet_number')} "
            f"ts={packet.get('first_sample_timestamp_us')} us | "
            f"ECG_samples={ecg_count} lead_off="
            f"{optional_number(packet.get('lead_off'))} | {ppg_text} | "
            f"{temperature_text} | "
            f"HR={optional_number(packet.get('heart_rate_bpm'))} bpm | "
            f"SpO2={optional_number(packet.get('spo2_percent'))}% | "
            "confidence="
            f"{optional_number(packet.get('spo2_confidence_percent'))}%"
        )

    def record_audio(self, packet: dict, audio: np.ndarray) -> None:
        if not self.enabled or len(audio) == 0:
            return

        if self.latest_audio_packet is None:
            # Clock synchronization may take several seconds. Start the rate
            # timer with the first audio packet, not before opening the port.
            self.last_audio_print = time.monotonic()

        left = audio[:, 0]
        right = audio[:, 1]
        left_min = int(left.min())
        left_max = int(left.max())
        right_min = int(right.min())
        right_max = int(right.max())
        self.left_min = left_min if self.left_min is None else min(self.left_min, left_min)
        self.left_max = left_max if self.left_max is None else max(self.left_max, left_max)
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
            f"left_raw_int24=[{self.left_min}, {self.left_max}] | "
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
                "ppg": [],
                "ppg_timestamps": [],
                "temperature": [],
                "temperature_valid": [],
                "temperature_timestamps": [],
                "vitals": [],
            }
        )
        self.progress: dict[str, int | None] = {"audio": None, "vitals": None}
        self.sample_rates = {
            "audio": 16000,
            "ecg": 500,
            "ppg": 100,
            "temperature": 1,
        }
        self.temperature_labels = ("skin", "ambient")
        self.temperature_rom_hex: tuple[str | None, str | None] = (None, None)
        self.lock = threading.Lock()

    def add_regular_samples(
        self,
        kind: str,
        first_us: int,
        rate_hz: int,
        values: np.ndarray,
    ) -> None:
        if len(values) == 0:
            return
        if rate_hz <= 0:
            raise ValueError(f"{kind} sample rate must be positive, got {rate_hz}")

        timestamps = first_us + (
            np.arange(len(values), dtype=np.int64) * 1_000_000 // rate_hz
        )
        window_starts = timestamps // WINDOW_US * WINDOW_US

        with self.lock:
            self.sample_rates[kind] = int(rate_hz)
            for start in np.unique(window_starts):
                mask = window_starts == start
                self.windows[int(start)][kind].append(values[mask].copy())
                self.windows[int(start)][f"{kind}_timestamps"].append(
                    timestamps[mask].copy()
                )
            self.progress["audio" if kind == "audio" else "vitals"] = int(
                timestamps[-1]
            )
            self._flush_complete_locked()

    def add_vital_reading(
        self,
        timestamp_us: int | None,
        heart_rate,
        spo2,
        confidence,
    ) -> None:
        if timestamp_us is None:
            return
        timestamp_us = int(timestamp_us)
        start = timestamp_us // WINDOW_US * WINDOW_US
        with self.lock:
            self.windows[start]["vitals"].append(
                (timestamp_us, heart_rate, spo2, confidence)
            )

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
            self.sample_rates["temperature"] = int(rate_hz)
            self.temperature_labels = labels
            self.temperature_rom_hex = rom_hex
            self.windows[start]["temperature"].append(raw_1_16_c.reshape(1, 2).copy())
            self.windows[start]["temperature_valid"].append(valid.reshape(1, 2).copy())
            self.windows[start]["temperature_timestamps"].append(
                np.array([timestamp_us], dtype=np.int64)
            )
            self.progress["vitals"] = int(timestamp_us)
            self._flush_complete_locked()

    def advance_vitals(self, timestamp_us: int) -> None:
        with self.lock:
            self.progress["vitals"] = int(timestamp_us)
            self._flush_complete_locked()

    def _flush_complete_locked(self) -> None:
        required_progress = [
            self.progress[kind]
            for kind, required in (
                ("audio", self.require_audio),
                ("vitals", self.require_vitals),
            )
            if required
        ]
        if not required_progress or any(value is None for value in required_progress):
            return
        watermark = min(required_progress)
        for start in sorted(list(self.windows)):
            if start + WINDOW_US <= watermark:
                self._write_locked(start)

    def _write_locked(self, start: int) -> None:
        data = self.windows.pop(start)
        audio = (
            np.concatenate(data["audio"], axis=0)
            if data["audio"]
            else np.empty((0, 2), np.int32)
        )
        ecg = (
            np.concatenate(data["ecg"])
            if data["ecg"]
            else np.empty(0, np.uint16)
        )
        ppg = (
            np.concatenate(data["ppg"], axis=0)
            if data["ppg"]
            else np.empty((0, 2), np.uint32)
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
        ppg_timestamps = (
            np.concatenate(data["ppg_timestamps"])
            if data["ppg_timestamps"]
            else np.empty(0, np.int64)
        )
        temperature_timestamps = (
            np.concatenate(data["temperature_timestamps"])
            if data["temperature_timestamps"]
            else np.empty(0, np.int64)
        )
        vital_rows = data["vitals"]

        np.savez_compressed(
            self.output_dir / "windows" / f"window_{start}.npz",
            window_start_unix_us=np.int64(start),
            window_end_unix_us=np.int64(start + WINDOW_US),
            audio_sample_rate_hz=np.int32(self.sample_rates["audio"]),
            audio_stereo_int24_in_int32=audio,
            audio_timestamp_unix_us=audio_timestamps,
            ecg_sample_rate_hz=np.int32(self.sample_rates["ecg"]),
            ecg_adc_counts=ecg,
            ecg_timestamp_unix_us=ecg_timestamps,
            ppg_sample_rate_hz=np.int32(self.sample_rates["ppg"]),
            ppg_red=ppg[:, 0],
            ppg_ir=ppg[:, 1],
            ppg_timestamp_unix_us=ppg_timestamps,
            ds18b20_sample_rate_hz=np.int32(self.sample_rates["temperature"]),
            ds18b20_sensor_labels=np.asarray(self.temperature_labels, dtype="U16"),
            ds18b20_rom_hex=np.asarray(
                ["" if value is None else value for value in self.temperature_rom_hex],
                dtype="U16",
            ),
            ds18b20_raw_1_16_c=temperature,
            ds18b20_valid=temperature_valid,
            ds18b20_timestamp_unix_us=temperature_timestamps,
            ppg_measurement_timestamp_us=np.array(
                [row[0] for row in vital_rows], dtype=np.int64
            ),
            heart_rate_bpm=np.array(
                [np.nan if row[1] is None else row[1] for row in vital_rows],
                dtype=np.float32,
            ),
            spo2_percent=np.array(
                [np.nan if row[2] is None else row[2] for row in vital_rows],
                dtype=np.float32,
            ),
            spo2_confidence_percent=np.array(
                [np.nan if row[3] is None else row[3] for row in vital_rows],
                dtype=np.float32,
            ),
        )
        print(
            f"Saved window {start}: audio={len(audio)}, ECG={len(ecg)}, "
            f"PPG={len(ppg)}, DS18B20={len(temperature)}, vitals={len(vital_rows)}"
        )

    def flush_all(self) -> None:
        with self.lock:
            for start in sorted(list(self.windows)):
                self._write_locked(start)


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


def parse_raw_ppg(packet: dict) -> tuple[np.ndarray, int | None, int | None]:
    """Validate JSON PPG arrays and return (N, 2) uint32 red/IR samples."""
    red = np.asarray(packet.get("ppg_red", []), dtype=np.uint32)
    ir = np.asarray(packet.get("ppg_ir", []), dtype=np.uint32)
    if len(red) != len(ir):
        raise ValueError(f"red/IR sample count mismatch ({len(red)} != {len(ir)})")
    if not len(red):
        return np.empty((0, 2), dtype=np.uint32), None, None

    rate_hz = int(packet["ppg_sample_rate_hz"])
    first_us = int(
        packet.get("ppg_first_sample_timestamp_us")
        or packet["first_sample_timestamp_us"]
    )
    if rate_hz <= 0:
        raise ValueError(f"invalid PPG sample rate {rate_hz}")
    return np.column_stack((red, ir)), first_us, rate_hz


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
                packet_no = int(packet["packet_number"])
                first_us = int(packet["first_sample_timestamp_us"])
                ecg = np.asarray(packet.get("ecg_samples", []), dtype=np.uint16)
                ppg, ppg_first_us, ppg_rate_hz = parse_raw_ppg(packet)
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

            if previous_packet is not None and packet_no != previous_packet + 1:
                print(
                    f"Vitals packet gap: expected {previous_packet + 1}, "
                    f"received {packet_no}"
                )
            previous_packet = packet_no
            log.write(json.dumps(packet, separators=(",", ":")) + "\n")
            log.flush()

            # Preserve any future valid algorithm values, but raw-only packets
            # have all three fields null and do not create fake vital rows.
            hr = packet.get("heart_rate_bpm")
            spo2 = packet.get("spo2_percent")
            confidence = packet.get("spo2_confidence_percent")
            if hr is not None or spo2 is not None or confidence is not None:
                windows.add_vital_reading(
                    packet.get("ppg_measurement_timestamp_us"), hr, spo2, confidence
                )

            added_regular_samples = False
            if len(ecg):
                ecg_rate_hz = int(packet["ecg_sample_rate_hz"])
                windows.add_regular_samples("ecg", first_us, ecg_rate_hz, ecg)
                added_regular_samples = True
            if len(ppg):
                assert ppg_first_us is not None and ppg_rate_hz is not None
                windows.add_regular_samples("ppg", ppg_first_us, ppg_rate_hz, ppg)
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
            if not added_regular_samples:
                windows.advance_vitals(first_us)

            if live is not None:
                live.vitals(packet, ecg, ppg, temperature_raw, temperature_valid, temperature_labels)
            debug.record_vitals(
                packet,
                len(ecg),
                ppg,
                ppg_rate_hz,
                temperature_raw[0] if len(temperature_raw) else np.empty(0, np.int16),
                temperature_valid[0] if len(temperature_valid) else np.empty(0, np.bool_),
                temperature_labels,
            )


def worker_entry(
    name: str,
    worker,
    stop: threading.Event,
    *worker_args,
) -> None:
    """Turn expected serial/clock failures into one useful terminal message."""
    try:
        worker(*worker_args)
    except (ClockSyncError, serial.SerialException, OSError) as error:
        print(f"\n{name} receiver stopped: {error}")
        stop.set()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--audio-port",
        help="audio Bluetooth SPP port, e.g. COM7 or /dev/rfcomm0",
    )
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
        help="print live raw PPG, ECG and audio diagnostics without changing files",
    )
    parser.add_argument(
        "--debug-audio-interval",
        type=float,
        default=1.0,
        help="seconds between audio debug lines (default: 1.0)",
    )
    args = parser.parse_args()
    if not args.vitals_only and not args.audio_port:
        parser.error("--audio-port is required unless --vitals-only is used")
    if not args.audio_only and not args.vitals_port:
        parser.error("--vitals-port is required unless --audio-only is used")
    if args.debug_audio_interval <= 0:
        parser.error("--debug-audio-interval must be positive")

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
            )
        )
    if not args.vitals_only:
        threads.insert(
            0,
            threading.Thread(
                target=worker_entry,
                args=(
                    "Audio",
                    audio_worker,
                    stop,
                    args.audio_port,
                    session,
                    windows,
                    stop,
                    debug,
                ),
                daemon=True,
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
        windows.flush_all()


if __name__ == "__main__":
    main()
