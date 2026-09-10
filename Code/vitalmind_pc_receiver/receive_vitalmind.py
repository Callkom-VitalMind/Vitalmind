# """Receive, parse, validate and align both VitalMind ESP32 streams.

# The output contains lossless five-second NumPy windows for a later
# preprocessing script, plus the original packets for replay/debugging.
# Use --debug to print live vitals and audio diagnostics.
# """
# from __future__ import annotations

# import argparse
# import csv
# import json
# import struct
# import threading
# import time
# from collections import defaultdict
# from datetime import datetime, timezone
# from pathlib import Path

# import numpy as np
# import serial

# AUDIO_MAGIC = b"AUD2"
# AUDIO_HEADER = struct.Struct("<IBBBBBBHIQIHH")
# AUDIO_SENSOR_TYPE = 1
# WINDOW_US = 5_000_000


# def crc16_ccitt(data: bytes, crc: int = 0xFFFF) -> int:
#     for value in data:
#         crc ^= value << 8
#         for _ in range(8):
#             if crc & 0x8000:
#                 crc = ((crc << 1) ^ 0x1021) & 0xFFFF
#             else:
#                 crc = (crc << 1) & 0xFFFF
#     return crc


# def decode_signed_24le(payload: bytes) -> np.ndarray:
#     """Losslessly sign-extend packed signed 24-bit values to int32."""
#     raw = np.frombuffer(payload, dtype=np.uint8).reshape(-1, 3)
#     values = (
#         raw[:, 0].astype(np.int32)
#         | (raw[:, 1].astype(np.int32) << 8)
#         | (raw[:, 2].astype(np.int32) << 16)
#     )
#     values[(values & 0x800000) != 0] -= 1 << 24
#     return values


# class TerminalDebug:
#     """Optional terminal diagnostics; does not alter saved sensor data."""

#     def __init__(self, enabled: bool, audio_interval_s: float):
#         self.enabled = enabled
#         self.audio_interval_s = audio_interval_s
#         self.lock = threading.Lock()

#         self.audio_period_start = time.monotonic()
#         self.audio_packets = 0
#         self.audio_frames = 0
#         self.audio_rate_hz = 0
#         self.left_min: int | None = None
#         self.left_max: int | None = None
#         self.right_min: int | None = None
#         self.right_max: int | None = None

#     @staticmethod
#     def _show(value) -> str:
#         return "null" if value is None else str(value)

#     def record_vitals(self, packet: dict, ecg_count: int) -> None:
#         """Print every received HR/SpO2 reading; normally only a few per second."""
#         if not self.enabled:
#             return

#         with self.lock:
#             print(
#                 "[VITALS] "
#                 f"pkt={packet.get('packet_number')} "
#                 f"ts={packet.get('first_sample_timestamp_us')} us | "
#                 f"ECG_samples={ecg_count} "
#                 f"lead_off={self._show(packet.get('lead_off'))} | "
#                 f"HR={self._show(packet.get('heart_rate_bpm'))} bpm | "
#                 f"SpO2={self._show(packet.get('spo2_percent'))}% | "
#                 f"confidence={self._show(packet.get('spo2_confidence_percent'))}% | "
#                 f"PPG_ts={self._show(packet.get('ppg_measurement_timestamp_us'))} | "
#                 f"dropped_ECG_chunks={self._show(packet.get('dropped_ecg_chunks'))}",
#                 flush=True,
#             )

#     def record_audio(
#         self,
#         packet_no: int,
#         first_us: int,
#         rate_hz: int,
#         audio: np.ndarray,
#     ) -> None:
#         """
#         Print one summary per interval, not every 8 ms audio packet.
#         Sample ranges are raw signed-24-bit values held in int32.
#         """
#         if not self.enabled or len(audio) == 0:
#             return

#         left = audio[:, 0]
#         right = audio[:, 1]

#         with self.lock:
#             self.audio_packets += 1
#             self.audio_frames += len(audio)
#             self.audio_rate_hz = rate_hz

#             self.left_min = (
#                 int(left.min())
#                 if self.left_min is None
#                 else min(self.left_min, int(left.min()))
#             )
#             self.left_max = (
#                 int(left.max())
#                 if self.left_max is None
#                 else max(self.left_max, int(left.max()))
#             )
#             self.right_min = (
#                 int(right.min())
#                 if self.right_min is None
#                 else min(self.right_min, int(right.min()))
#             )
#             self.right_max = (
#                 int(right.max())
#                 if self.right_max is None
#                 else max(self.right_max, int(right.max()))
#             )

#             elapsed = time.monotonic() - self.audio_period_start
#             if elapsed < self.audio_interval_s:
#                 return

#             observed_rate = self.audio_frames / elapsed
#             expected_rate = self.audio_rate_hz
#             percentage = (
#                 100.0 * observed_rate / expected_rate
#                 if expected_rate
#                 else 0.0
#             )

#             print(
#                 "[AUDIO] "
#                 f"latest_pkt={packet_no} ts={first_us} us | "
#                 f"packets={self.audio_packets} frames={self.audio_frames} | "
#                 f"received_rate={observed_rate:.0f}/{expected_rate} frames/s "
#                 f"({percentage:.1f}%) | "
#                 f"left_raw_int24=[{self.left_min}, {self.left_max}] | "
#                 f"right_raw_int24=[{self.right_min}, {self.right_max}]",
#                 flush=True,
#             )

#             self.audio_period_start = time.monotonic()
#             self.audio_packets = 0
#             self.audio_frames = 0
#             self.left_min = None
#             self.left_max = None
#             self.right_min = None
#             self.right_max = None


# class FiveSecondWindows:
#     """Thread-safe collector that splits samples at exact 5-second boundaries."""

#     def __init__(self, output_dir: Path):
#         self.output_dir = output_dir
#         self.windows: dict[int, dict] = defaultdict(
#             lambda: {
#                 "audio": [],
#                 "audio_timestamps": [],
#                 "ecg": [],
#                 "ecg_timestamps": [],
#                 "vitals": [],
#             }
#         )
#         self.progress: dict[str, int | None] = {
#             "audio": None,
#             "vitals": None,
#         }
#         self.lock = threading.Lock()

#     def add_regular_samples(
#         self,
#         kind: str,
#         first_us: int,
#         rate_hz: int,
#         values: np.ndarray,
#     ) -> None:
#         if len(values) == 0:
#             return

#         timestamps = first_us + (
#             np.arange(len(values), dtype=np.int64) * 1_000_000 // rate_hz
#         )
#         window_starts = timestamps // WINDOW_US * WINDOW_US

#         with self.lock:
#             for start in np.unique(window_starts):
#                 mask = window_starts == start
#                 self.windows[int(start)][kind].append(values[mask].copy())
#                 self.windows[int(start)][f"{kind}_timestamps"].append(
#                     timestamps[mask].copy()
#                 )

#             progress_name = "audio" if kind == "audio" else "vitals"
#             self.progress[progress_name] = int(timestamps[-1])
#             self._flush_complete_locked()

#     def add_vital_reading(
#         self,
#         timestamp_us: int | None,
#         heart_rate,
#         spo2,
#         confidence,
#     ) -> None:
#         if timestamp_us is None:
#             return

#         timestamp_us = int(timestamp_us)
#         start = timestamp_us // WINDOW_US * WINDOW_US

#         with self.lock:
#             self.windows[start]["vitals"].append(
#                 (timestamp_us, heart_rate, spo2, confidence)
#             )

#     def advance_vitals(self, timestamp_us: int) -> None:
#         with self.lock:
#             self.progress["vitals"] = int(timestamp_us)
#             self._flush_complete_locked()

#     def _flush_complete_locked(self) -> None:
#         if self.progress["audio"] is None or self.progress["vitals"] is None:
#             return

#         watermark = min(self.progress["audio"], self.progress["vitals"])
#         for start in sorted(list(self.windows)):
#             if start + WINDOW_US <= watermark:
#                 self._write_locked(start)

#     def _write_locked(self, start: int) -> None:
#         data = self.windows.pop(start)

#         audio = (
#             np.concatenate(data["audio"], axis=0)
#             if data["audio"]
#             else np.empty((0, 2), np.int32)
#         )
#         ecg = (
#             np.concatenate(data["ecg"])
#             if data["ecg"]
#             else np.empty(0, np.uint16)
#         )
#         vital_rows = data["vitals"]

#         audio_timestamps = (
#             np.concatenate(data["audio_timestamps"])
#             if data["audio_timestamps"]
#             else np.empty(0, np.int64)
#         )
#         ecg_timestamps = (
#             np.concatenate(data["ecg_timestamps"])
#             if data["ecg_timestamps"]
#             else np.empty(0, np.int64)
#         )

#         np.savez_compressed(
#             self.output_dir / "windows" / f"window_{start}.npz",
#             window_start_unix_us=np.int64(start),
#             window_end_unix_us=np.int64(start + WINDOW_US),
#             audio_sample_rate_hz=np.int32(16000),
#             audio_stereo_int24_in_int32=audio,
#             audio_timestamp_unix_us=audio_timestamps,
#             ecg_sample_rate_hz=np.int32(500),
#             ecg_adc_counts=ecg,
#             ecg_timestamp_unix_us=ecg_timestamps,
#             ppg_measurement_timestamp_us=np.array(
#                 [row[0] for row in vital_rows], dtype=np.int64
#             ),
#             heart_rate_bpm=np.array(
#                 [np.nan if row[1] is None else row[1] for row in vital_rows],
#                 dtype=np.float32,
#             ),
#             spo2_percent=np.array(
#                 [np.nan if row[2] is None else row[2] for row in vital_rows],
#                 dtype=np.float32,
#             ),
#             spo2_confidence_percent=np.array(
#                 [np.nan if row[3] is None else row[3] for row in vital_rows],
#                 dtype=np.float32,
#             ),
#         )

#         print(
#             f"Saved window {start}: audio={len(audio)}, "
#             f"ECG={len(ecg)}, vitals={len(vital_rows)}",
#             flush=True,
#         )

#     def flush_all(self) -> None:
#         with self.lock:
#             for start in sorted(list(self.windows)):
#                 self._write_locked(start)


# def read_exact(
#     port: serial.Serial,
#     size: int,
#     stop: threading.Event,
# ) -> bytes | None:
#     data = bytearray()

#     while len(data) < size and not stop.is_set():
#         chunk = port.read(size - len(data))
#         if chunk:
#             data.extend(chunk)

#     return bytes(data) if len(data) == size else None


# def find_magic(
#     port: serial.Serial,
#     magic: bytes,
#     stop: threading.Event,
# ) -> bool:
#     matched = 0

#     while not stop.is_set():
#         byte = port.read(1)
#         if not byte:
#             continue

#         if byte[0] == magic[matched]:
#             matched += 1
#         else:
#             matched = 1 if byte == magic[:1] else 0

#         if matched == len(magic):
#             return True

#     return False


# def synchronize_clock(port: serial.Serial, trials: int = 7) -> None:
#     """Estimate host-minus-ESP clock offset using the lowest-RTT exchange."""
#     port.reset_input_buffer()
#     best: tuple[int, int] | None = None

#     for _ in range(trials):
#         host_send_us = time.time_ns() // 1000
#         port.write(f"PING,{host_send_us}\n".encode("ascii"))
#         port.flush()

#         response = port.readline()
#         host_receive_us = time.time_ns() // 1000

#         try:
#             label, echoed, esp_receive = response.decode("ascii").strip().split(",")

#             if label != "PONG" or int(echoed) != host_send_us:
#                 continue

#             rtt = host_receive_us - host_send_us
#             offset = (host_send_us + host_receive_us) // 2 - int(esp_receive)

#             if best is None or rtt < best[0]:
#                 best = (rtt, offset)

#         except (UnicodeDecodeError, ValueError):
#             continue

#         time.sleep(0.02)

#     if best is None:
#         raise RuntimeError(f"Clock synchronization failed on {port.port}")

#     port.write(f"OFFSET,{best[1]}\n".encode("ascii"))
#     port.flush()

#     print(
#         f"Synchronized {port.port}; best Bluetooth RTT={best[0]} us",
#         flush=True,
#     )


# def audio_worker(
#     port_name: str,
#     session: Path,
#     windows: FiveSecondWindows,
#     stop: threading.Event,
#     debug: TerminalDebug,
# ) -> None:
#     with (
#         serial.Serial(
#             port_name,
#             115200,
#             timeout=0.2,
#             write_timeout=1,
#         ) as port,
#         (session / "audio_packets.bin").open("ab") as packet_file,
#         (session / "audio_index.csv").open(
#             "a",
#             newline="",
#             encoding="utf-8",
#         ) as index_file,
#     ):
#         writer = csv.writer(index_file)

#         if index_file.tell() == 0:
#             writer.writerow(
#                 [
#                     "packet_number",
#                     "first_sample_timestamp_us",
#                     "sample_rate_hz",
#                     "frames",
#                     "file_offset",
#                     "packet_bytes",
#                 ]
#             )

#         synchronize_clock(port)
#         previous_packet: int | None = None

#         while not stop.is_set():
#             if not find_magic(port, AUDIO_MAGIC, stop):
#                 break

#             rest = read_exact(port, AUDIO_HEADER.size - 4, stop)
#             if rest is None:
#                 break

#             header_bytes = AUDIO_MAGIC + rest
#             fields = AUDIO_HEADER.unpack(header_bytes)

#             (
#                 _,
#                 version,
#                 sensor_type,
#                 flags,
#                 channels,
#                 width,
#                 _,
#                 frames,
#                 packet_no,
#                 first_us,
#                 rate_hz,
#                 payload_len,
#                 received_crc,
#             ) = fields

#             valid_header = (
#                 version == 1
#                 and sensor_type == AUDIO_SENSOR_TYPE
#                 and channels == 2
#                 and width == 3
#                 and payload_len == frames * channels * width
#                 and payload_len <= 4096
#             )

#             if not valid_header:
#                 print(f"Invalid audio header near packet {packet_no}", flush=True)
#                 continue

#             payload = read_exact(port, payload_len, stop)
#             if payload is None:
#                 break

#             if crc16_ccitt(header_bytes[:-2] + payload) != received_crc:
#                 print(f"Audio CRC failure near packet {packet_no}", flush=True)
#                 continue

#             if (flags & 0x01) == 0:
#                 continue

#             if previous_packet is not None and packet_no != previous_packet + 1:
#                 print(
#                     f"Audio packet gap: expected {previous_packet + 1}, "
#                     f"received {packet_no}",
#                     flush=True,
#                 )

#             previous_packet = packet_no

#             offset = packet_file.tell()
#             packet_file.write(header_bytes + payload)
#             packet_file.flush()

#             writer.writerow(
#                 [
#                     packet_no,
#                     first_us,
#                     rate_hz,
#                     frames,
#                     offset,
#                     len(header_bytes) + len(payload),
#                 ]
#             )
#             index_file.flush()

#             audio = decode_signed_24le(payload).reshape(frames, 2)

#             # Debug only: does not alter any audio samples.
#             debug.record_audio(packet_no, first_us, rate_hz, audio)

#             windows.add_regular_samples(
#                 "audio",
#                 first_us,
#                 rate_hz,
#                 audio,
#             )


# def vitals_worker(
#     port_name: str,
#     session: Path,
#     windows: FiveSecondWindows,
#     stop: threading.Event,
#     debug: TerminalDebug,
# ) -> None:
#     with (
#         serial.Serial(
#             port_name,
#             115200,
#             timeout=0.2,
#             write_timeout=1,
#         ) as port,
#         (session / "vitals.jsonl").open("a", encoding="utf-8") as log,
#     ):
#         synchronize_clock(port)
#         previous_packet: int | None = None

#         while not stop.is_set():
#             line = port.readline()
#             if not line:
#                 continue

#             try:
#                 packet = json.loads(line)
#             except (UnicodeDecodeError, json.JSONDecodeError):
#                 continue

#             if packet.get("sensor_type") != "vitals":
#                 continue

#             packet_no = int(packet["packet_number"])

#             if previous_packet is not None and packet_no != previous_packet + 1:
#                 print(
#                     f"Vitals packet gap: expected {previous_packet + 1}, "
#                     f"received {packet_no}",
#                     flush=True,
#                 )

#             previous_packet = packet_no

#             log.write(json.dumps(packet, separators=(",", ":")) + "\n")
#             log.flush()

#             first_us = int(packet["first_sample_timestamp_us"])
#             ecg = np.asarray(packet.get("ecg_samples", []), dtype=np.uint16)

#             # Debug only: prints sensor values; does not alter stored data.
#             debug.record_vitals(packet, len(ecg))

#             windows.add_vital_reading(
#                 packet.get("ppg_measurement_timestamp_us"),
#                 packet.get("heart_rate_bpm"),
#                 packet.get("spo2_percent"),
#                 packet.get("spo2_confidence_percent"),
#             )

#             if len(ecg):
#                 windows.add_regular_samples(
#                     "ecg",
#                     first_us,
#                     int(packet["ecg_sample_rate_hz"]),
#                     ecg,
#                 )
#             else:
#                 windows.advance_vitals(first_us)


# def main() -> None:
#     parser = argparse.ArgumentParser()

#     parser.add_argument(
#         "--audio-port",
#         required=True,
#         help="e.g. COM7 or /dev/rfcomm0",
#     )
#     parser.add_argument(
#         "--vitals-port",
#         required=True,
#         help="e.g. COM8 or /dev/rfcomm1",
#     )
#     parser.add_argument("--output", default="captures")
#     parser.add_argument(
#         "--debug",
#         action="store_true",
#         help="Print live vitals and once-per-second audio diagnostics.",
#     )
#     parser.add_argument(
#         "--debug-audio-interval",
#         type=float,
#         default=1.0,
#         help="Seconds between audio diagnostic lines; default: 1.0.",
#     )

#     args = parser.parse_args()

#     if args.debug_audio_interval <= 0:
#         parser.error("--debug-audio-interval must be greater than zero")

#     debug = TerminalDebug(args.debug, args.debug_audio_interval)

#     stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
#     session = Path(args.output) / f"session_{stamp}"
#     (session / "windows").mkdir(parents=True)

#     windows = FiveSecondWindows(session)
#     stop = threading.Event()

#     threads = [
#         threading.Thread(
#             target=audio_worker,
#             args=(args.audio_port, session, windows, stop, debug),
#             daemon=True,
#         ),
#         threading.Thread(
#             target=vitals_worker,
#             args=(args.vitals_port, session, windows, stop, debug),
#             daemon=True,
#         ),
#     ]

#     for thread in threads:
#         thread.start()

#     print(f"Recording into {session}. Press Ctrl+C to stop.")

#     try:
#         while all(thread.is_alive() for thread in threads):
#             time.sleep(0.5)

#     except KeyboardInterrupt:
#         print("Stopping...")

#     finally:
#         stop.set()

#         for thread in threads:
#             thread.join(timeout=2)

#         windows.flush_all()


# if __name__ == "__main__":
#     main()

"""Receive, validate and save VitalMind Bluetooth SPP sensor streams.

The audio node sends binary stereo packed-int24 packets. The biosignal node
sends newline-delimited JSON containing raw MAX32664/Pulse Express red and IR
PPG counts, and (when fitted) raw AD8232 ECG ADC counts. This receiver only
parses, timestamps and stores the raw data. It does not calculate HR or SpO2.

Output is lossless five-second NumPy windows plus the original received
packets. A later preprocessing/synchronization script can consume the arrays.
"""
from __future__ import annotations

import argparse
import csv
import json
import struct
import threading
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import serial

AUDIO_MAGIC = b"AUD2"
AUDIO_HEADER = struct.Struct("<IBBBBBBHIQIHH")
AUDIO_SENSOR_TYPE = 1
WINDOW_US = 5_000_000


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

        print(
            "[VITALS] "
            f"pkt={packet.get('packet_number')} "
            f"ts={packet.get('first_sample_timestamp_us')} us | "
            f"ECG_samples={ecg_count} lead_off="
            f"{optional_number(packet.get('lead_off'))} | {ppg_text} | "
            f"HR={optional_number(packet.get('heart_rate_bpm'))} bpm | "
            f"SpO2={optional_number(packet.get('spo2_percent'))}% | "
            "confidence="
            f"{optional_number(packet.get('spo2_confidence_percent'))}%"
        )

    def record_audio(self, packet: dict, audio: np.ndarray) -> None:
        if not self.enabled or len(audio) == 0:
            return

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

    def __init__(self, output_dir: Path):
        self.output_dir = output_dir
        self.windows: dict[int, dict] = defaultdict(
            lambda: {
                "audio": [],
                "audio_timestamps": [],
                "ecg": [],
                "ecg_timestamps": [],
                "ppg": [],
                "ppg_timestamps": [],
                "vitals": [],
            }
        )
        self.progress: dict[str, int | None] = {"audio": None, "vitals": None}
        self.sample_rates = {"audio": 16000, "ecg": 500, "ppg": 100}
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

    def advance_vitals(self, timestamp_us: int) -> None:
        with self.lock:
            self.progress["vitals"] = int(timestamp_us)
            self._flush_complete_locked()

    def _flush_complete_locked(self) -> None:
        if self.progress["audio"] is None or self.progress["vitals"] is None:
            return
        watermark = min(self.progress["audio"], self.progress["vitals"])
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
            f"PPG={len(ppg)}, vitals={len(vital_rows)}"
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


def synchronize_clock(port: serial.Serial, trials: int = 7) -> None:
    """Estimate host-minus-ESP clock offset using the lowest-RTT exchange."""
    port.reset_input_buffer()
    best: tuple[int, int] | None = None

    for _ in range(trials):
        host_send_us = time.time_ns() // 1000
        port.write(f"PING,{host_send_us}\n".encode("ascii"))
        port.flush()
        response = port.readline()
        host_receive_us = time.time_ns() // 1000
        try:
            label, echoed, esp_receive = response.decode("ascii").strip().split(",")
            if label != "PONG" or int(echoed) != host_send_us:
                continue
            rtt = host_receive_us - host_send_us
            offset = (host_send_us + host_receive_us) // 2 - int(esp_receive)
            if best is None or rtt < best[0]:
                best = (rtt, offset)
        except (UnicodeDecodeError, ValueError):
            continue
        time.sleep(0.02)

    if best is None:
        raise RuntimeError(f"Clock synchronization failed on {port.port}")
    port.write(f"OFFSET,{best[1]}\n".encode("ascii"))
    port.flush()
    print(f"Synchronized {port.port}; best Bluetooth RTT={best[0]} us")


def audio_worker(
    port_name: str,
    session: Path,
    windows: FiveSecondWindows,
    stop: threading.Event,
    debug: TerminalDebug,
) -> None:
    with (
        serial.Serial(port_name, 115200, timeout=0.2, write_timeout=1) as port,
        (session / "audio_packets.bin").open("ab") as packet_file,
        (session / "audio_index.csv").open("a", newline="", encoding="utf-8") as index_file,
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
            windows.add_regular_samples("audio", first_us, rate_hz, audio)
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


def vitals_worker(
    port_name: str,
    session: Path,
    windows: FiveSecondWindows,
    stop: threading.Event,
    debug: TerminalDebug,
) -> None:
    with (
        serial.Serial(port_name, 115200, timeout=0.2, write_timeout=1) as port,
        (session / "vitals.jsonl").open("a", encoding="utf-8") as log,
    ):
        synchronize_clock(port)
        previous_packet: int | None = None

        while not stop.is_set():
            line = port.readline()
            if not line:
                continue
            try:
                packet = json.loads(line)
            except (UnicodeDecodeError, json.JSONDecodeError):
                continue
            if packet.get("sensor_type") != "vitals":
                continue

            try:
                packet_no = int(packet["packet_number"])
                first_us = int(packet["first_sample_timestamp_us"])
                ecg = np.asarray(packet.get("ecg_samples", []), dtype=np.uint16)
                ppg, ppg_first_us, ppg_rate_hz = parse_raw_ppg(packet)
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
            if not added_regular_samples:
                windows.advance_vitals(first_us)

            debug.record_vitals(packet, len(ecg), ppg, ppg_rate_hz)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--audio-port", required=True, help="e.g. COM7 or /dev/rfcomm0")
    parser.add_argument("--vitals-port", required=True, help="e.g. COM8 or /dev/rfcomm1")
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
    if args.debug_audio_interval <= 0:
        parser.error("--debug-audio-interval must be positive")

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    session = Path(args.output) / f"session_{stamp}"
    (session / "windows").mkdir(parents=True)

    windows = FiveSecondWindows(session)
    debug = TerminalDebug(args.debug, args.debug_audio_interval)
    stop = threading.Event()
    threads = [
        threading.Thread(
            target=audio_worker,
            args=(args.audio_port, session, windows, stop, debug),
            daemon=True,
        ),
        threading.Thread(
            target=vitals_worker,
            args=(args.vitals_port, session, windows, stop, debug),
            daemon=True,
        ),
    ]
    for thread in threads:
        thread.start()

    print(f"Recording into {session}. Press Ctrl+C to stop.")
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
