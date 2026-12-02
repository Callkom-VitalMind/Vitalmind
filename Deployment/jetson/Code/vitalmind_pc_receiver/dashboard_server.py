"""VitalMind acquisition dashboard: audio playback, camera preview, and metrics."""
import argparse
from collections import deque
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
from pathlib import Path
import threading
import time
from urllib.parse import parse_qs, urlparse
import numpy as np
from audio_preview import AudioPreview, make_wav
from voice_chat import VoiceChat, available_readings
from camera_preview import CameraPreview
from camera_analysis import CameraAnalysis
from vitals_processing import Tmp117Reading, temperature_celsius
from processed_vitals import ProcessedVitals
from usb_audio import AudioTimestampError, add_audio_arguments, validate_audio_arguments, usb_audio_worker


class LiveState:
    def __init__(self, demo=False, audio=False, vitals=False):
        self.lock = threading.Lock()
        self.voice = VoiceChat(Path(__file__).resolve().parents[2], context_provider=self.chat_context)
        self.demo, self.session = demo, None
        self.errors = []
        self.stream_errors = {}
        self.nodes = {name: dict(enabled=enabled or demo, packets=0, gaps=0,
            resets=0, out_of_order=0, previous=None, last=None, started=None,
            frames=0, last_timestamp_us=None, rate_history=deque(), target_rate_hz=None)
            for name, enabled in (("audio", audio), ("vitals", vitals))}
        self.traces = {name: deque(maxlen=1200) for name in ("left", "right", "ecg")}
        self.temperatures, self.lead_off = {}, None
        self.ecg_last_sample_us = None
        self.oximeter = ProcessedVitals()
        self.audio_preview = AudioPreview(5)
        self.audio_levels = None
        self.audio_metadata = dict(source="esp32_bluetooth", channels=2)

    def chat_context(self):
        with self.lock:
            observation=self.oximeter.snapshot()
            now_us=time.time_ns()//1000
            stamp=observation.get("timestamp_us")
            age=observation.get("age_s")
            status = observation.get("status", "missing")
            if self.errors or "vitals" in self.stream_errors:
                status = "acquisition_error"
            elif observation.get("connected") is not True:
                status = "disconnected"
            elif status in {"valid", "partial"} and not (
                    type(stamp) is int and 0 <= (now_us - stamp) / 1e6 < 3
                    and type(age) in (int, float) and 0 <= age < 3):
                status = "stale"
            readings = available_readings(dict(observation, status=status))
            present = sum(value is not None for value in readings.values())
            if status in {"valid", "partial"}:
                status = ("invalid", "partial", "valid")[present]
            return dict(status=status,source="control_d_oximeter",timing_basis="esp32_ble_receive",
                attached_at_unix_us=now_us,measurement_timestamp_us=stamp if present else None,
                age_s_at_send=age if present else None,reading_id=observation.get("reading_id") if present else None,
                freshness_limit_s=3,**readings,
                quality="not_assessed",interpretation_context="Age, activity and symptoms not established")

    def stream_failed(self, name, message):
        if name == "USB audio":
            self.voice.microphone_interrupted()
        with self.lock:
            self.stream_errors[name] = message
            if name == "vitals":
                self.oximeter = ProcessedVitals()
                self.temperatures.clear()
                self.traces["ecg"].clear()
                self.lead_off = None
                self.ecg_last_sample_us = None
                self.nodes["vitals"]["last"] = None
            if name == "USB audio":
                self.nodes["audio"].update(last=None, started=None, previous=None,
                                           last_timestamp_us=None)
                self.nodes["audio"]["rate_history"].clear()
                self.audio_preview = AudioPreview(5)
                self.audio_levels = None
                for channel in ("left", "right"):
                    self.traces[channel].clear()

    def configure_audio(self, metadata):
        with self.lock:
            self.audio_metadata = dict(metadata)

    def _packet(self, node, number, timestamp_us, frames=0, rate=None):
        now = time.monotonic()
        state = self.nodes[node]
        previous = state["previous"]
        if previous is not None:
            if number > previous + 1:
                state["gaps"] += number - previous - 1
            elif number == 0 and previous > 0:
                state["resets"] += 1
            elif number <= previous:
                state["out_of_order"] += 1
        if state["started"] is None:
            state["started"] = now
        state.update(previous=number, last=now, packets=state["packets"] + 1,
                     frames=state["frames"] + frames, last_timestamp_us=int(timestamp_us))
        if rate is not None:
            state["target_rate_hz"] = int(rate)
        state["rate_history"].append((now, frames))
        while state["rate_history"] and state["rate_history"][0][0] < now - 5:
            state["rate_history"].popleft()

    def audio(self, number, first_us, rate, samples):
        samples = np.asarray(samples, dtype=np.int32)
        if len(samples) == 0 or rate <= 0:
            return
        self.voice.feed(rate, samples)
        with self.lock:
            last_us = first_us + int((len(samples)-1) * 1_000_000 / rate)
            self.stream_errors.pop("USB audio", None)
            self._packet("audio", number, last_us, len(samples), rate)
            self.audio_preview.add(first_us, rate, samples)
            levels = samples.astype(np.float64)
            self.audio_levels = dict(peak_raw=np.abs(levels).max(axis=0).tolist(),
                                     rms_raw=np.sqrt((levels**2).mean(axis=0)).tolist())
            step = max(1, math.ceil(len(samples) / 32))
            for i in range(0, len(samples), step):
                stamp = (first_us + i * 1_000_000 / rate) / 1_000_000
                for channel, name in enumerate(("left", "right")[:samples.shape[1]]):
                    self.traces[name].append([stamp, int(samples[i][channel])])

    def vitals(self, packet, ecg, temperature, valid, labels, tmp117=None):
        with self.lock:
            reading = self.oximeter.update(packet)
            self.stream_errors.pop("vitals", None)
            stamp = packet["first_sample_timestamp_us"]
            if len(temperature):
                stamp = max(stamp, packet["ds18b20_sample_timestamp_us"])
            if tmp117 is not None:
                stamp = max(stamp, tmp117.timestamp_us)
            new_reading = reading is not None
            self._packet("vitals", int(packet["packet_number"]), stamp, int(new_reading))
            if len(ecg):
                self.lead_off = packet.get("lead_off")
                rate = packet["ecg_sample_rate_hz"]
                first_us = packet["first_sample_timestamp_us"]
                self.ecg_last_sample_us = first_us + int((len(ecg) - 1) * 1_000_000 / rate)
                if self.lead_off == 0:
                    for i, sample in enumerate(ecg):
                        timestamp = (first_us + i * 1_000_000 / rate) / 1_000_000
                        self.traces["ecg"].append([timestamp, int(sample)])
                else:
                    self.traces["ecg"].clear()
            if len(temperature):
                for i, label in enumerate(labels):
                    self.temperatures[label] = dict(value=temperature_celsius(temperature[0][i], label, valid[0][i]),
                        timestamp_us=int(packet["ds18b20_sample_timestamp_us"]), received=time.monotonic())

            if tmp117 is not None:
                self.temperatures["tmp117"] = dict(
                    value=tmp117.celsius, timestamp_us=tmp117.timestamp_us,
                    received=time.monotonic(),
                )

    def snapshot(self):
        with self.lock:
            now, epoch_us = time.monotonic(), time.time_ns()//1000
            nodes = {}
            for name, v in self.nodes.items():
                elapsed = None if v["started"] is None else now-v["started"]
                age = None if v["last"] is None else now-v["last"]
                current_frames = sum(count for stamp, count in v["rate_history"] if stamp>=now-5)
                received_rate = None if elapsed is None or elapsed<1 else current_frames/min(5, elapsed)
                nodes[name] = dict(enabled=v["enabled"], packets=v["packets"], gaps=v["gaps"],
                    resets=v["resets"], out_of_order=v["out_of_order"], frames=v["frames"],
                    age_s=None if age is None else round(age, 2),
                    received_rate_hz=None if received_rate is None else round(received_rate, 1),
                    target_rate_hz=v["target_rate_hz"], last_timestamp_us=v["last_timestamp_us"],
                    sample_age_s=None if v["last_timestamp_us"] is None else round((epoch_us-v["last_timestamp_us"])/1e6, 3))
            rate, end, chunks = self.audio_preview.snapshot()
            duration = 0 if not chunks else sum(len(samples) for _, samples in chunks)/rate
            return dict(demo=self.demo, session=self.session, errors=[*self.errors, *self.stream_errors.values()], nodes=nodes, voice=self.voice.snapshot(),
                traces={name:list(points) for name, points in self.traces.items()},
                temperatures={name:dict(value=v["value"], age_s=round(now-v["received"],2), timestamp_us=v["timestamp_us"])
                              for name,v in self.temperatures.items()}, lead_off=self.lead_off,
                ecg_sample_age_s=None if self.ecg_last_sample_us is None
                else (epoch_us-self.ecg_last_sample_us)/1e6,
                audio_clip=dict(available=bool(chunks) and nodes["audio"]["age_s"]<3,
                                duration_s=round(duration,2), sample_rate_hz=rate),
                audio_levels=self.audio_levels, audio_input=dict(self.audio_metadata),
                oximeter_vitals=self.oximeter.snapshot())

    def wav(self, channel, normalize):
        with self.lock:
            last = self.nodes["audio"]["last"]
            if last is None or time.monotonic()-last > 3:
                raise ValueError("No fresh audio; check the microphone / audio connection")
            snapshot = self.audio_preview.snapshot()
        return make_wav(snapshot, channel, normalize)


class PreviewWindows:
    """Bounded, memory-only five-second summaries for the next review-pipeline step."""
    WINDOW_US = 5_000_000
    MAX_WINDOWS = 12
    GRACE_US = 3_000_000
    MAX_READINGS = 256

    def __init__(self):
        self.lock = threading.Lock()
        self.windows = {}
        self.audio_rate = None
        self.audio_channels = None
        self.session_id = datetime.now(timezone.utc).strftime("session_%Y%m%dT%H%M%S%fZ")
        self.late_dropped = 0

    def _row(self, start):
        return self.windows.setdefault(start, {
            "window_start_unix_us": int(start),
            "window_end_unix_us": int(start + self.WINDOW_US),
            "audio": {"sample_count": 0, "sum_squares": 0.0, "peak_abs": 0, "clipped_samples": 0},
            "vitals_readings": [],
        })

    def _trim(self):
        for start in sorted(self.windows)[:-self.MAX_WINDOWS]:
            del self.windows[start]

    def configure_audio(self, metadata):
        with self.lock:
            self.audio_rate = int(metadata["sample_rate_hz"])
            self.audio_channels = int(metadata["channels"])

    def add_regular_samples(self, kind, first_us, rate_hz, values):
        if kind != "audio" or not len(values) or rate_hz <= 0:
            return
        values = np.asarray(values)
        timestamps = int(first_us) + np.arange(len(values), dtype=np.int64) * 1_000_000 // int(rate_hz)
        starts = timestamps // self.WINDOW_US * self.WINDOW_US
        with self.lock:
            self.audio_rate = int(rate_hz)
            self.audio_channels = 1 if values.ndim == 1 else int(values.shape[1])
            for start in np.unique(starts):
                if int(start) + self.WINDOW_US + self.GRACE_US <= time.time_ns() // 1000:
                    self.late_dropped += 1
                    continue
                chunk = values[starts == start].astype(np.float64, copy=False)
                flat = np.abs(chunk).reshape(-1)
                audio = self._row(int(start))["audio"]
                audio["sample_count"] += int(len(chunk))
                audio["sum_squares"] += float(np.square(chunk).sum())
                audio["peak_abs"] = max(audio["peak_abs"], int(flat.max(initial=0)))
                audio["clipped_samples"] += int(np.count_nonzero(flat >= 2_147_000_000))
            self._trim()

    def add_vital_reading(self, reading):
        timestamp = int(reading["timestamp_us"])
        start = timestamp // self.WINDOW_US * self.WINDOW_US
        item = {key: reading.get(key) for key in (
            "timestamp_us", "heart_rate_bpm", "spo2_percent", "valid", "status", "source", "reading_id", "timing_basis"
        )}
        with self.lock:
            if start + self.WINDOW_US + self.GRACE_US <= time.time_ns() // 1000:
                self.late_dropped += 1
                return
            rows = self._row(start)["vitals_readings"]
            if any((r["source"], r["reading_id"], r["timestamp_us"]) == (item["source"], item["reading_id"], item["timestamp_us"]) for r in rows):
                return
            if len(rows) < self.MAX_READINGS:
                rows.append(item)
            self._trim()

    def add_temperature_sample(self, *args):
        return None

    def add_tmp117(self, *args):
        return None

    def advance_vitals(self, *args):
        return None

    def snapshot(self):
        with self.lock:
            result = []
            now_us = time.time_ns() // 1000
            for start in sorted(self.windows):
                row = self.windows[start]
                audio = dict(row["audio"])
                count = audio["sample_count"] * max(1, self.audio_channels or 1)
                audio["rms"] = round((audio["sum_squares"] / count) ** 0.5, 3) if count else None
                audio.pop("sum_squares")
                audio["sample_rate_hz"] = self.audio_rate
                audio["channels"] = self.audio_channels
                readings = list(row["vitals_readings"])
                valid = [r for r in readings if r.get("valid") and r.get("status") == "valid"]
                result.append({
                    "schema_version": 1,
                    "session_id": self.session_id,
                    "arrival_grace_us": self.GRACE_US,
                    "late_chunks_dropped_session": self.late_dropped,
                    "window_id": f"unix_us:{start}",
                    "window_start_unix_us": row["window_start_unix_us"],
                    "window_end_unix_us": row["window_end_unix_us"],
                    "time_basis": "unix_us",
                    "alignment": "epoch_aligned_5s; ESP32 host-midpoint PING/PONG clock sync",
                    "cross_stream_precision_validated": False,
                    "complete": row["window_end_unix_us"] + self.GRACE_US <= now_us,
                    "audio": audio,
                    "vitals": {
                        "reading_count": len(readings),
                        "readings": sorted(readings, key=lambda r: r["timestamp_us"]),
                        "overflow": len(readings) >= self.MAX_READINGS,
                        "latest": readings[-1] if readings else None,
                    },
                    "quality_flags": (["audio_missing"] if not audio["sample_count"] else [])
                        + (["vitals_missing"] if not readings else [])
                        + (["vitals_invalid"] if readings and not valid else [])
                        + (["audio_clipping"] if audio["clipped_samples"] else []),
                })
                result[-1]["model_review_eligible"] = (
                    result[-1]["complete"] and not result[-1]["quality_flags"]
                )
            return result

    def flush_all(self):
        return None


class RecordingSummary:
    """Fan out receiver callbacks; expose the same review API in record mode."""
    def __init__(self, summary, recorder):
        self.summary, self.recorder = summary, recorder
    def snapshot(self):
        return self.summary.snapshot()
    def __getattr__(self, name):
        if name not in {"configure_audio", "add_regular_samples", "add_vital_reading", "add_temperature_sample", "add_tmp117", "advance_vitals", "flush_all"}:
            raise AttributeError(name)
        def call(*args, **kwargs):
            getattr(self.summary, name)(*args, **kwargs)
            return getattr(self.recorder, name)(*args, **kwargs)
        return call


def demo_worker(state, stop):
    number = 0
    rate, frames = 16000, 1600
    while not stop.is_set():
        first = time.time_ns()//1000 - 100000
        t = np.arange(frames)/rate + number*0.1
        audio = np.column_stack((np.sin(2*np.pi*440*t), np.sin(2*np.pi*550*t))) * 300000
        state.audio(number, first, rate, audio.astype(np.int32))
        packet = dict(schema_version=2, sensor_type="vitals", packet_number=number,
            first_sample_timestamp_us=first, timestamp_clock="unix_us", vitals_source="control_d",
            oximeter_connected=True, oximeter_status="valid", oximeter_reading_id=number+1,
            heart_rate_bpm=72, spo2_percent=98, spo2_confidence_percent=None,
            vitals_measurement_timestamp_us=first, lead_off=None)
        temperature = Tmp117Reading(first, 4320) if number % 10 == 0 else None
        state.vitals(packet, [], [], [], None, temperature)
        number += 1
        stop.wait(0.1)


def handler_for(state, camera, page, windows, analysis=None):
    class Handler(BaseHTTPRequestHandler):
        def respond(self, status, data, kind, headers=None):
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            for key, value in (headers or {}).items(): self.send_header(key, str(value))
            self.end_headers()
            try: self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError): pass

        def do_POST(self):
            if urlparse(self.path).path not in {"/api/voice/start", "/api/voice/stop", "/api/voice/ask", "/api/voice/clear"}:
                self.respond(404, b"Not found", "text/plain");return
            origin=self.headers.get("Origin")
            if origin and urlparse(origin).netloc != self.headers.get("Host"):
                self.respond(403,b"Cross-origin request rejected","text/plain");return
            try:
                length=int(self.headers.get("Content-Length","0"))
                if not 0 < length <= 8192 or self.headers.get("Content-Type","").split(";")[0] != "application/json":
                    raise ValueError("Expected a bounded JSON request")
                body=json.loads(self.rfile.read(length))
                if not isinstance(body,dict):raise ValueError("Expected a JSON object")
                action=urlparse(self.path).path.rsplit("/",1)[1]
                if action=="start":state.voice.start()
                elif action=="stop":state.voice.stop()
                elif action=="clear":state.voice.clear()
                elif action=="ask":state.voice.ask(body.get("text"))
                data=state.voice.snapshot()
                self.respond(200,json.dumps(data,allow_nan=False).encode(),"application/json")
            except (ValueError,TypeError) as error:
                self.respond(400,json.dumps({"error":str(error)}).encode(),"application/json")

        def do_GET(self):
            url = urlparse(self.path)
            if url.path == "/":
                self.respond(200, page, "text/html; charset=utf-8")
            elif url.path == "/api/live":
                data=state.snapshot(); data["camera"]=camera.snapshot(); data["review_windows"]=windows.snapshot()
                review_path=Path(__file__).resolve().parents[2]/"evidence/latest_review.json"
                try:
                    data["ai_review"]=json.loads(review_path.read_text())
                except FileNotFoundError:
                    data["ai_review"]={"state":"not_run"}
                except (OSError, ValueError):
                    data["ai_review"]={"state":"unavailable", "reason":"Cannot read review status"}
                if analysis is not None:
                    data["camera"]["analysis"] = analysis.snapshot()
                self.respond(200, json.dumps(data, allow_nan=False).encode(), "application/json")
            elif url.path == "/api/audio/latest.wav":
                query=parse_qs(url.query)
                try:
                    wav, meta=state.wav(query.get("channel",["stereo"])[0], query.get("normalize",["0"])[0]=="1")
                    self.respond(200, wav, "audio/wav", {"X-Audio-Duration":meta["duration_s"],
                        "X-Audio-Missing-Frames":meta["missing_frames"], "X-Audio-Received-Frames":meta["received_frames"],
                        "X-Audio-Layout":meta["layout"],
                        "Content-Disposition":'inline; filename="vitalmind_latest.wav"'})
                except ValueError as error:
                    self.respond(503, str(error).encode(), "text/plain; charset=utf-8")
            elif url.path == "/api/camera/frame":
                try:
                    frame, kind=camera.latest(); self.respond(200, frame, kind)
                except ValueError as error:
                    self.respond(503, str(error).encode(), "text/plain; charset=utf-8")
            else:
                self.respond(404, b"Not found", "text/plain")

        def log_message(self, *args): pass
    return Handler


def run_input(name, worker, port, session, windows, stop, debug, state, record):
    """Reconnect interrupted preview inputs. Stop recording on a capture fault."""
    from receive_vitalmind import ClockSyncError
    from serial import SerialException

    while not stop.is_set():
        try:
            worker(port, session, windows, stop, debug, state, record=record)
            return
        except Exception as error:
            retry = not record and (
                (name == "vitals" and isinstance(error, (SerialException, ClockSyncError)))
                or (name == "USB audio" and isinstance(error, AudioTimestampError))
            )
            message = f"{name}: {error}"
            message += " (reconnecting)" if retry else ""
            print(message, flush=True)
            state.stream_failed(name, message)
            if record:
                stop.set()
            if not retry or stop.wait(3):
                return


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--demo",action="store_true")
    parser.add_argument("--chat-only", action="store_true", help="Run typed chat without attached sensors")
    add_audio_arguments(parser)
    parser.add_argument("--vitals-port")
    parser.add_argument("--camera", help="USB camera index (0) or device path (/dev/video0)")
    parser.add_argument("--camera-people", action="store_true", help="Sample camera frames for full-body person detections")
    parser.add_argument("--camera-width",type=int,default=640)
    parser.add_argument("--camera-height",type=int,default=480)
    parser.add_argument("--camera-fps",type=float,default=10)
    parser.add_argument("--host",default="127.0.0.1")
    parser.add_argument("--port",type=int,default=8000)
    parser.add_argument("--record",action="store_true",help="Save sensor packets and processed vitals/windows; default is memory-only preview")
    parser.add_argument("--output",default="captures")
    parser.add_argument("--debug",action="store_true")
    args=parser.parse_args()
    if not validate_audio_arguments(parser, args):
        return
    audio_enabled = bool(args.audio_port) or args.audio_device is not None
    if args.demo and (audio_enabled or args.vitals_port or args.camera or args.record):
        parser.error("--demo cannot be combined with hardware ports, --camera, or --record")
    if args.chat_only and (args.demo or audio_enabled or args.vitals_port or args.camera or args.record):
        parser.error("--chat-only cannot be combined with hardware inputs, --demo or --record")
    if not (args.demo or args.chat_only or audio_enabled or args.vitals_port or args.camera):
        parser.error("provide a hardware input or select --demo or --chat-only")
    if args.audio_port and args.audio_port==args.vitals_port:
        parser.error("audio and vitals require different serial ports")
    if not(1<=args.camera_fps<=30 and 1<=args.camera_width<=1920 and 1<=args.camera_height<=1080):
        parser.error("camera FPS must be 1–30 and resolution at most 1920×1080")
    if args.camera_people and args.camera is None:
        parser.error("--camera-people requires --camera")
    analysis = CameraAnalysis() if args.camera_people else None
    state=LiveState(args.demo,audio_enabled,bool(args.vitals_port))
    camera=CameraPreview(args.camera,args.camera_width,args.camera_height,args.camera_fps,args.demo)
    stop=threading.Event(); threads=[]; windows=PreviewWindows()
    if args.demo:
        threads.append(threading.Thread(target=demo_worker,args=(state,stop),daemon=True))
    elif audio_enabled or args.vitals_port:
        import receive_vitalmind as receiver
        session=Path(args.output)/("session_"+datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ"))
        if args.record:
            (session/"windows").mkdir(parents=True)
            state.session=str(session.resolve())
            recorder=receiver.FiveSecondWindows(session,require_audio=audio_enabled,require_vitals=bool(args.vitals_port))
            windows=RecordingSummary(windows, recorder)
        debug=receiver.TerminalDebug(args.debug,1)
        def run(name,worker,port):
            run_input(name, worker, port, session, windows, stop, debug, state, args.record)
        for name,worker,port in (("audio",receiver.audio_worker,args.audio_port),("vitals",receiver.vitals_worker,args.vitals_port)):
            if port: threads.append(threading.Thread(target=run,args=(name,worker,port),daemon=True))
        if args.audio_device is not None:
            def usb_worker(*a, **kw):
                usb_audio_worker(*a, **kw, rate=args.audio_rate, channels=args.audio_channels)
            threads.append(threading.Thread(target=run,args=("USB audio",usb_worker,args.audio_device),daemon=True))
    if camera.enabled:
        threads.append(threading.Thread(target=camera.run,args=(stop,),daemon=True))
    if analysis is not None:
        threads.append(threading.Thread(target=analysis.run, args=(camera, stop), daemon=True))
    page=Path(__file__).with_name("dashboard.html").read_bytes()
    server=ThreadingHTTPServer((args.host,args.port),handler_for(state,camera,page,windows,analysis))
    server.daemon_threads=True
    try:
        for thread in threads:thread.start()
        print(f"VitalMind dashboard: http://{args.host}:{args.port}",flush=True)
        print("DEMO: simulated data" if args.demo else ("Recording enabled" if args.record else "Preview only: no sensor recordings saved"),flush=True)
        server.serve_forever()
    except KeyboardInterrupt: pass
    finally:
        stop.set();server.server_close()
        for thread in threads:thread.join(timeout=15)
        # Never flush a collector while an acquisition thread can still mutate it.
        if any(thread.is_alive() for thread in threads):
            print("A worker is still blocked; pending recording windows were not flushed.")
        else: windows.flush_all()


if __name__=="__main__": main()
