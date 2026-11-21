"""Staging-only Brio 100 preview using the frozen causal fall candidate.

No notification, alarm, deployment write, or raw video recording path exists.
The HTTP preview binds to loopback and is intended for SSH port forwarding.
"""
import argparse
from collections import deque
from contextlib import ExitStack
from datetime import datetime, timezone
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import multiprocessing as mp
from pathlib import Path
import queue
import signal
import socket
import sys
import threading
import time

import cv2
import numpy as np
from scipy.special import expit
from advisory import AdvisoryLatch, VisibilityReadout

# In the repository this is a sibling module; in isolated Jetson staging a
# byte-identical copy of the existing preview module sits beside this script.
if not Path(__file__).with_name("camera_preview.py").exists():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "vitalmind_pc_receiver"))
from camera_preview import CameraPreview
from pose_coverage_experiment import MoveNet, analyze_frame, frame_reason, render_overlay, valid_pose
from train_causal_fall import FEATURE_NAMES, feature_window


MODEL_SHA256 = "cd7cc22fa946e5d146a7b98d496853e1923e22828d3972d579973f27f91bb105"
CONFIG_SHA256 = "32fada649e4af8e7deb5f3c0730bcb5b4532f9ff47dc6cbdb6b62518c7f50522"
POSE_SOURCE_SHA256 = "8cc8f2097229c4383ae39ad0760dae2a8503d251110e86259c81150b56ca1d2b"
HEAD_SHA256 = "2fc650f63dd356b5b5f7e1412e081d028849ffb7631c51751b5a1f04b812dfbe"
TRAINER_SHA256 = "f38e362678e3bc8445f796e21ee14b4cad22bf4c10191497a44d4c99047c44a0"
CADENCE_SECONDS = .25
WIDTH, HEIGHT, CAMERA_FPS = 640, 480, 10
PREVIEW_HEIGHT = HEIGHT + 28 + 136
OBSERVER_VERSION = "0.1.2"
SCORE_HISTORY_SECONDS = 10
STALE_SECONDS = .5
FRAME_DELIVERY_GRACE_SECONDS = .15  # Jetson Brio V4L2 buffer delivery measured at 105–113 ms.
MAX_CAPTURE_GAP_SECONDS = .5  # Existing adjacent-pose limit in feature_window.
CORE = (5, 6, 11, 12)
CORE_NAMES = ("left_shoulder", "right_shoulder", "left_hip", "right_hip")


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def load_frozen(stage, project):
    config_path = stage / "selected_config.json"
    pose_source = stage / "pose_coverage_experiment.py"
    trainer_source = stage / "train_causal_fall.py"
    head_path = stage / "fit_v2/directional_fall_head.npz"
    model_path = project / "models/video/movenet_lightning_int8.tflite"
    expected = ((config_path, CONFIG_SHA256), (pose_source, POSE_SOURCE_SHA256),
                (trainer_source, TRAINER_SHA256),
                (head_path, HEAD_SHA256), (model_path, MODEL_SHA256))
    for path, digest in expected:
        if sha256(path) != digest:
            raise ValueError("Frozen artifact hash mismatch: " + str(path))
    config = json.loads(config_path.read_text())
    protocol = json.loads((stage / "pose_dev/protocol.json").read_text())
    if (float(config["crop_scale"]) != 2.0 or
            float(protocol["cadence_seconds"]) != CADENCE_SECONDS or
            protocol["selected_config_sha256"] != CONFIG_SHA256 or
            protocol["selected_preprocessing_sha256"] != POSE_SOURCE_SHA256 or
            protocol["model_sha256"] != MODEL_SHA256):
        raise ValueError("Frozen pose protocol mismatch")
    with np.load(head_path, allow_pickle=False) as saved:
        if (float(saved["window_seconds"]) != 1.0 or
                tuple(saved["feature_names"].tolist()) != FEATURE_NAMES or
                str(saved["preprocessing_sha256"]) != POSE_SOURCE_SHA256 or
                str(saved["selected_config_sha256"]) != CONFIG_SHA256):
            raise ValueError("Frozen classifier feature/preprocessing mismatch")
        head = dict(weights=saved["weights"].copy(), mean=saved["mean"].copy(),
                    std=saved["std"].copy(), threshold=float(saved["threshold"]),
                    window_seconds=float(saved["window_seconds"]))
    return config, head, model_path


class LatestCapture:
    """A single shared BGR frame, overwritten by the only camera reader."""
    def __init__(self, context):
        self.pixels = context.RawArray("B", HEIGHT * WIDTH * 3)
        self.timing = context.RawArray("d", 3)
        self.condition = context.Condition()

    def publish(self, frame, sequence, stamp, received):
        with self.condition:
            np.copyto(np.frombuffer(self.pixels, np.uint8), frame.reshape(-1))
            self.timing[:] = (sequence, stamp, received)
            self.condition.notify()

    def wait_after(self, sequence, stop):
        with self.condition:
            if not self.condition.wait_for(lambda: self.timing[0] > sequence or stop.is_set(), .2):
                return None
            if stop.is_set():
                return None
            current, stamp, received = self.timing[:]
            frame = np.frombuffer(self.pixels, np.uint8).copy().reshape(HEIGHT, WIDTH, 3)
        return int(current), stamp, received, frame


class RawPreview:
    """One encoded display frame shared by snapshot and streaming clients."""
    def __init__(self):
        self.condition = threading.Condition()
        self.latest = None
        self.samples = deque()
        self.skipped = 0

    def encode(self, captures, stop):
        last = 0
        while not stop.is_set():
            sample = captures.wait_after(last, stop)
            if sample is None:
                continue
            sequence, stamp, received, frame = sample
            skipped = max(0, sequence - last - 1)
            last = sequence
            started = time.monotonic()
            ok, jpeg = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 75])
            if not ok:
                continue
            ready = time.monotonic()
            with self.condition:
                self.skipped += skipped
                self.latest = (sequence, stamp, jpeg.tobytes())
                self.samples.append((ready, (started - received)*1000, (ready - started)*1000,
                                     (received - stamp)*1000, (ready - stamp)*1000))
                while self.samples and self.samples[0][0] < ready - 5:
                    self.samples.popleft()
                self.condition.notify_all()

    def after(self, sequence, stop=None):
        with self.condition:
            if stop is not None:
                self.condition.wait_for(lambda: stop.is_set() or
                                        (self.latest and self.latest[0] > sequence), .5)
            if self.latest and self.latest[0] > sequence and time.monotonic() - self.latest[1] < STALE_SECONDS:
                return self.latest
            return None

    def snapshot(self):
        now = time.monotonic()
        with self.condition:
            samples = [sample for sample in self.samples if sample[0] >= now - 5]
            age = (now - self.latest[1])*1000 if self.latest else None
            median = np.median(samples, axis=0) if samples else None
            return dict(raw_frame_available=age is not None and age < STALE_SECONDS*1000,
                        raw_frame_age_ms=age, preview_fps=(len(samples)-1)/(samples[-1][0]-samples[0][0])
                        if len(samples) > 1 else 0.0, preview_frames_skipped=self.skipped,
                        preview_queue_ms=float(median[1]) if median is not None else None,
                        preview_jpeg_ms=float(median[2]) if median is not None else None,
                        capture_delivery_ms=float(median[3]) if median is not None else None,
                        preview_ready_age_ms=float(median[4]) if median is not None else None)


def camera_worker(device, requested_fps, frame_queue, status_queue, stop, captured, failures,
                  discarded, capture_fps, raw_capture, sample_epoch, camera_info):
    """Own the V4L2 handle in a killable child, including its release path."""
    # A terminal Ctrl+C reaches the whole foreground process group. Let the
    # parent handle it and request a normal child stop/release.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    capture = None
    frame_queue.cancel_join_thread()
    seq = 0
    recent = deque()
    epoch = None
    last_slot = -1
    try:
        capture = cv2.VideoCapture(device, cv2.CAP_V4L2)
        if not capture.isOpened():
            raise RuntimeError("Could not open capture device " + device)
        capture.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
        capture.set(cv2.CAP_PROP_FRAME_WIDTH, WIDTH)
        capture.set(cv2.CAP_PROP_FRAME_HEIGHT, HEIGHT)
        capture.set(cv2.CAP_PROP_FPS, requested_fps)
        capture.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        actual = (int(capture.get(cv2.CAP_PROP_FRAME_WIDTH)),
                  int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT)))
        if actual != (WIDTH, HEIGHT):
            raise RuntimeError("Unexpected camera size " + str(actual))
        fourcc = int(capture.get(cv2.CAP_PROP_FOURCC))
        pixel_format = "".join(chr((fourcc >> (8 * index)) & 255) for index in range(4))
        driver_fps = float(capture.get(cv2.CAP_PROP_FPS))
        camera_info.value = driver_fps
        status_queue.put_nowait(dict(kind="opened", width=actual[0], height=actual[1],
                                     requested_fps=requested_fps, driver_fps=driver_fps,
                                     pixel_format=pixel_format))
        while not stop.is_set():
            ok, frame = capture.read()
            received = time.monotonic()
            epoch_us = time.time_ns() // 1000
            if not ok or frame is None:
                with failures.get_lock():
                    failures.value += 1
                if stop.wait(.05):
                    break
                continue
            if frame.shape != (HEIGHT, WIDTH, 3) or frame.dtype != np.uint8:
                raise RuntimeError(f"Unexpected decoded BGR frame: {frame.shape}, {frame.dtype}")
            driver_stamp = capture.get(cv2.CAP_PROP_POS_MSEC) / 1000
            # Linux V4L2 usually supplies a buffer timestamp in the monotonic clock.
            if np.isfinite(driver_stamp) and driver_stamp > 0 and 0 <= received - driver_stamp < 10:
                stamp, timestamp_source = driver_stamp, "v4l2_buffer_monotonic"
            else:
                stamp, timestamp_source = received, "host_read_monotonic"
            seq += 1
            with captured.get_lock():
                captured.value = seq
            recent.append(stamp)
            while recent and recent[0] < stamp - 5:
                recent.popleft()
            with capture_fps.get_lock():
                capture_fps.value = ((len(recent) - 1) / (recent[-1] - recent[0])
                                     if len(recent) > 1 else 0.0)
            raw_capture.publish(frame, seq, stamp, received)
            # Keep the first capture in each 4 Hz slot, even at a higher camera rate.
            current_epoch = sample_epoch.value
            if current_epoch != epoch:
                epoch, last_slot = current_epoch, -1
            slot = math.floor((stamp - epoch) / CADENCE_SECONDS)
            if slot <= last_slot:
                continue
            last_slot = slot
            # Inference receives decoded pixels. The display thread alone encodes raw JPEGs.
            item = (seq, stamp, received, epoch_us, timestamp_source, frame)
            try:
                frame_queue.put_nowait(item)
            except queue.Full:
                try:
                    frame_queue.get_nowait()
                    with discarded.get_lock():
                        discarded.value += 1
                except queue.Empty:
                    pass
                try:
                    frame_queue.put_nowait(item)
                except queue.Full:
                    with discarded.get_lock():
                        discarded.value += 1
    except Exception as error:
        try:
            status_queue.put_nowait(dict(kind="error", message=str(error)))
        except queue.Full:
            pass
    finally:
        if capture is not None:
            try:
                capture.release()
                status_queue.put_nowait(dict(kind="released"))
            except Exception as error:
                try:
                    status_queue.put_nowait(dict(kind="release_error", message=str(error)))
                except queue.Full:
                    pass


def stop_camera(process, stop, grace_seconds=3.0):
    """Return how capture ended; force release of the device on a blocked read."""
    stop.set()
    process.join(grace_seconds)
    if not process.is_alive():
        return "graceful"
    process.terminate()
    process.join(2.0)
    if not process.is_alive():
        return "terminated_after_timeout"
    process.kill()
    process.join(2.0)
    if process.is_alive():
        raise RuntimeError("Camera child survived forced stop")
    return "killed_after_timeout"


def score_feature(feature, head):
    normalized = (feature - head["mean"]) / head["std"]
    return float(expit(np.r_[normalized, 1] @ head["weights"]))


def due_tick_after_gaps(next_tick, now, cadence=CADENCE_SECONDS):
    """Return missed ticks and the newest due tick in chronological order."""
    skipped = []
    while next_tick + cadence <= now:
        skipped.append(next_tick)
        next_tick += cadence
    return skipped, next_tick


def observation_status(history, fresh, pose_valid, head, streak, minimum_samples=5):
    """Return display status, score and updated streak, never an alarm action."""
    if not fresh or not pose_valid:
        return "unknown", None, 0, "missing_or_invalid_current_pose"
    if len(history) < minimum_samples:
        return "warming up", None, 0, "past_window_incomplete"
    poses = np.asarray([item[1] for item in history])
    times = np.asarray([item[0] for item in history])
    valid = np.asarray([item[2] for item in history], dtype=bool)
    tracking = np.asarray([item[3] for item in history])
    feature = feature_window(poses, times, valid, tracking)
    if feature is None:
        return "unknown", None, 0, "insufficient_pose_coverage"
    score = score_feature(feature, head)
    if score >= head["threshold"]:
        return "possible fall", score, streak + 1, "above_threshold_observation_only"
    return "no fall detected", score, 0, "below_threshold"


def frame_for_tick(frames, pending, tick, last_stamp, stop):
    """Select the first capture in this slot, retaining a future frame for its slot."""
    slot_end = tick + CADENCE_SECONDS
    deadline = slot_end + FRAME_DELIVERY_GRACE_SECONDS
    rejected = None
    while not stop.is_set() and time.monotonic() < deadline:
        if pending is None:
            try:
                pending = frames.get(timeout=min(.05, max(0, deadline - time.monotonic())))
            except queue.Empty:
                continue
        _, stamp, _, _, _, _ = pending
        if stamp >= slot_end:
            break
        item, pending = pending, None
        if time.monotonic() - stamp >= STALE_SECONDS or (last_stamp is not None and stamp <= last_stamp):
            rejected = item
        elif stamp >= tick:
            return item, pending, rejected
    return None, pending, rejected


def torso_discontinuity(previous, current, frame_shape):
    """Flag a possible person switch when the torso jumps more than its own length."""
    scale = np.asarray(frame_shape[:2])
    previous_torso = previous[list(CORE), :2] * scale
    current_torso = current[list(CORE), :2] * scale
    distance = np.linalg.norm(current_torso.mean(axis=0) - previous_torso.mean(axis=0))
    lengths = [np.linalg.norm(torso[:2].mean(axis=0) - torso[2:].mean(axis=0))
               for torso in (previous_torso, current_torso)]
    return bool(distance > max(lengths))


class LiveWindow:
    """Track one continuous pose segment, using actual capture times for features."""
    def __init__(self, head):
        self.head = head
        self.samples = deque(maxlen=round(head["window_seconds"] / CADENCE_SECONDS) + 1)
        self.streak = 0

    def reset(self):
        self.samples.clear()
        self.streak = 0

    def observe(self, stamp, pose, tracking, reasons, seed=False):
        if reasons:
            self.reset()
        if not reasons or seed:
            self.samples.append((stamp, pose, True, tracking))
        window = [sample for sample in self.samples if stamp - sample[0] <= self.head["window_seconds"]] if self.samples else []
        if reasons:
            return "unknown", None, reasons, window
        if len(self.samples) < self.samples.maxlen:
            return "unknown", None, ["insufficient_window_history"], window
        if len(window) < 4:
            return "unknown", None, ["timing_gap", "insufficient_window_history"], window
        status, score, self.streak, reason = observation_status(
            window, True, True, self.head, self.streak, minimum_samples=4)
        return status, score, [] if score is not None else ["insufficient_window_history", reason], window


def quality_fields(status, score, reasons):
    return dict(status=status, reason=reasons[0] if reasons else None,
                input_quality_status="unknown" if reasons else "ready",
                unknown_reasons=reasons, fall_score=score, fall_probability=None)


def draw_preview(frame, pose, box, display):
    # Place labels outside the camera image so all of the frame remains visible.
    camera = frame.copy()
    if pose is not None:
        camera = render_overlay(frame, pose, "", box)
        camera[:28] = frame[:28]
    canvas = cv2.copyMakeBorder(camera, 28, 136, 0, 0, cv2.BORDER_CONSTANT)
    cv2.putText(canvas, "STAGING CAMERA OBSERVATION", (8, 19),
                cv2.FONT_HERSHEY_SIMPLEX, .5, (255, 255, 255), 1, cv2.LINE_AA)
    h, w = canvas.shape[:2]
    lines = (
        f"{display['status'].upper()}  fall score {display['score_text']}  window {display['valid_window']}/5",
        "Input quality: " + (", ".join(display["unknown_reasons"]) or "ready"),
        "  ".join(f"{label} {value:.3f}" if value is not None else f"{label} n/a"
                  for label, value in zip(("L shoulder", "R shoulder", "L hip", "R hip"),
                                          display["joint_confidence"].values())),
        f"tracking {display['tracking']}  pose source {display['source']}",
        f"capture {display['capture_fps']:.1f} fps  processed {display['processing_fps']:.1f} fps",
        f"pose {display['pose_ms']:.1f} ms  prediction latency {display['prediction_ms_text']}  skipped {display['skipped']}",
    )
    for index, line in enumerate(lines):
        color = (0, 180, 255) if index == 0 and display["status"] == "possible fall" else (255, 255, 255)
        cv2.putText(canvas, line[:95], (8, h - 116 + index * 21),
                    cv2.FONT_HERSHEY_SIMPLEX, .5, color, 1, cv2.LINE_AA)
    return canvas


PAGE = b"""<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>VitalMind camera observation</title><style>body{font:16px system-ui;background:#101722;color:#eef3f8;max-width:980px;margin:24px auto;padding:0 16px}h1{font-size:24px}img{width:100%;max-width:960px;background:#000;border:1px solid #657080}button{font:inherit;padding:9px 20px;background:#d44;color:white;border:0;border-radius:6px;cursor:pointer}pre{white-space:pre-wrap;line-height:1.45}strong{color:#ffd37a}</style>
<h1>VitalMind live webcam observation</h1><p><strong>No emergency notifications. This is not a validated fall alarm.</strong></p>
<style>
.views{display:flex;gap:8px;margin:0 0 12px}.views button{background:#243449;color:#eef3f8;border:1px solid #657080}
.views button[aria-pressed="true"]{background:#b6e3f0;color:#172532;border-color:#b6e3f0}
#advisory{border:1px solid #ffd37a;padding:12px;margin:12px 0}#advisory button{background:#243449;border:1px solid #657080}
</style>
<div class="views" role="group" aria-label="Camera view">
  <button type="button" data-view="raw" aria-pressed="true">Raw camera</button>
  <button type="button" data-view="debug" aria-pressed="false">Debug overlay</button>
</div>
<section id="advisory" hidden>
  <strong id="advisory-message" role="alert"></strong>
  <p id="advisory-detail"></p>
  <button type="button" id="clear-advisory">Clear warning</button>
</section>
<img id="frame" alt="Live camera" style="visibility:hidden">
<pre id="state">Connecting...</pre><button id="stop">Stop camera test</button>
<details id="window-history" hidden><summary>Inference windows from the last 10 seconds</summary>
  <pre id="windows"></pre>
</details>
<script>
let active=true;
let refreshing=false;
let view='raw';
const paths={raw:'/api/camera/stream',debug:'/api/camera/frame'};
const image=document.querySelector('#frame');
const state=document.querySelector('#state');
const windowHistory=document.querySelector('#window-history');
const windows=document.querySelector('#windows');
const advisory=document.querySelector('#advisory');
const advisoryMessage=document.querySelector('#advisory-message');
const advisoryDetail=document.querySelector('#advisory-detail');
const clearAdvisory=document.querySelector('#clear-advisory');
const formatScore=score=>score===null?'null':String(score);
const formatTime=stamp=>stamp?new Date(stamp).toLocaleTimeString(undefined,{hour12:false,fractionalSecondDigits:3,hour:'2-digit',minute:'2-digit',second:'2-digit'}):'unavailable';
const formatFinding=item=>item?formatScore(item.fall_score)+' at '+formatTime(item.sampled_at_utc):'none';
let warning=null;
let clearedId=null;
let clearing=false;
function showAdvisory(current){
  const oldId=warning?.id;
  warning=current?.id===clearedId?null:current;
  advisory.hidden=!warning;
  if(!warning){advisoryMessage.textContent='';return;}
  if(oldId!==warning.id)advisoryMessage.textContent=warning.message;
  advisoryDetail.textContent='Since '+formatTime(warning.sampled_at_utc)
    +' | Historical peak '+formatScore(warning.peak_score)+' at '+formatTime(warning.peak_sampled_at_utc)
    +' | Track '+(warning.track_id || 'unavailable');
  clearAdvisory.disabled=clearing;
}
clearAdvisory.onclick=async()=>{
  if(!active || !warning || clearing)return;
  clearing=true;
  clearAdvisory.disabled=true;
  const id=warning.id;
  try{
    const response=await fetch('/api/advisory/clear',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id})});
    if(!response.ok)throw Error('clear status '+response.status);
    clearedId=id;
    if(warning?.id===id)showAdvisory(null);
  }catch(error){
    advisoryDetail.textContent+=' | '+error.message;
  }finally{
    clearing=false;
    clearAdvisory.disabled=!active;
  }
  refresh();
};
function hideFrame(){
  image.style.visibility='hidden';
  image.removeAttribute('src');
}
image.onerror=hideFrame;
image.onload=()=>{
  if(active && image.getAttribute('src')?.startsWith(paths[view]+'?')){
    image.style.visibility='visible';
  }
};
async function refresh(){
  if(!active || refreshing)return;
  refreshing=true;
  try{
    const response=await fetch('/api/status',{cache:'no-store'});
    if(!response.ok)throw Error('status '+response.status);
    const s=await response.json();
    if(!active)return;
    const reason=s.unknown_reasons.join(', ') || s.input_quality_status;
    showAdvisory(s.suspected_fall_advisory || null);
    const score=formatScore(s.fall_score);
    const latency=s.prediction_latency_ms===null?'unavailable':s.prediction_latency_ms.toFixed(1)+' ms';
    const formatAge=age=>age===null?'unavailable':age.toFixed(0)+' ms';
    const age=view==='raw'
      ?'Raw frame age '+formatAge(s.raw_frame_age_ms)
      :'Overlay age '+formatAge(s.overlay_age_ms)+' (matched source frame)';
    const decisions=s.observer_version
      ?`\nThreshold ${s.score_threshold} | Consecutive above threshold ${s.streak}/${s.consecutive_required}\nHighest valid score in last 10 s ${formatFinding(s.peak_score_10s)}\nLast possible-fall event ${formatFinding(s.last_possible_fall_event)}`:'';
    const visibility=s.visibility_status?' | Visibility '+s.visibility_status+' ('+s.visibility_reason+')':'';
    state.textContent=`${s.status} | input quality: ${reason}\nCapture ${s.capture_fps.toFixed(1)} fps | Raw preview ${s.preview_fps.toFixed(1)} fps | Inference ${s.inference_fps.toFixed(1)} fps\n${age} | fall_score=${score} | Prediction latency ${latency}\nPose ${s.valid_window}/5 valid | Tracking ${s.tracking}${visibility} | ${s.notifications}${decisions}`;
    windowHistory.hidden=!s.recent_windows;
    if(s.recent_windows){
      windows.textContent=s.recent_windows.slice().reverse().map(w=>{
        const decision=w.possible_fall_onset?'possible-fall event':w.possible_fall?'active streak':w.reason || 'scored';
        return `${formatTime(w.sampled_at_utc)}  fall_score=${formatScore(w.fall_score)}  ${w.streak}/${s.consecutive_required}  ${decision}`;
      }).join('\\n') || 'No windows in the last 10 seconds.';
    }
    if((view==='debug' && s.unknown_reasons.includes('processing_stale')) || (view==='raw' && !s.raw_frame_available)){
      hideFrame();
    }else if(view==='debug' || !image.getAttribute('src')?.startsWith(paths.raw+'?')){
      image.src=paths[view]+'?t='+Date.now();
      if(view==='raw')image.style.visibility='visible';
    }
  }catch(error){
    hideFrame();
    windowHistory.hidden=true;
    clearAdvisory.disabled=true;
    state.textContent='Preview disconnected or stopping: '+error.message;
  }finally{
    refreshing=false;
  }
}
const buttons=document.querySelectorAll('[data-view]');
buttons.forEach(button=>button.onclick=()=>{
  if(view===button.dataset.view)return;
  hideFrame();
  view=button.dataset.view;
  image.alt=view==='raw'?'Live raw camera':'Live camera with pose and quality overlay';
  buttons.forEach(item=>item.setAttribute('aria-pressed',String(item===button)));
  refresh();
});
setInterval(refresh,250);
refresh();
document.querySelector('#stop').onclick=async()=>{
  active=false;
  hideFrame();
  windowHistory.hidden=true;
  clearAdvisory.disabled=true;
  state.textContent='Stopping camera and closing preview...';
  await fetch('/api/stop',{method:'POST'});
};
</script></html>"""


class FindingReadout:
    """Keep per-run display history separate from the current inference result."""

    def __init__(self, policy):
        self.policy = dict(observer_version=OBSERVER_VERSION, score_threshold=policy["threshold"],
                           consecutive_required=policy["consecutive_scores"])
        self.windows = deque(maxlen=math.ceil(SCORE_HISTORY_SECONDS / CADENCE_SECONDS) + 1)
        self.last_event = None

    def record(self, tick, fields):
        row = {key: fields[key] for key in ("sampled_at_utc", "fall_score", "reason", "streak",
                                            "possible_fall", "possible_fall_onset")}
        self.windows.append((tick, row))
        if row["possible_fall_onset"]:
            self.last_event = self.score_stamp(row)

    @staticmethod
    def score_stamp(row):
        return dict(fall_score=row["fall_score"], sampled_at_utc=row["sampled_at_utc"])

    def fields(self, now, include_windows=False):
        while self.windows and self.windows[0][0] < now - SCORE_HISTORY_SECONDS:
            self.windows.popleft()
        peak = max(((t, row) for t, row in self.windows if row["fall_score"] is not None),
                   key=lambda item: (item[1]["fall_score"], item[0]), default=None)
        data = dict(**self.policy, peak_score_10s=self.score_stamp(peak[1]) if peak else None,
                    last_possible_fall_event=self.last_event)
        if include_windows:
            data["recent_windows"] = [row for _, row in self.windows]
        return data


class SharedState:
    def __init__(self, policy=None, advisory_store=None):
        self.lock = threading.Lock()
        self.last_update = time.monotonic()
        self.readout = FindingReadout(policy) if policy is not None else None
        self.advisory = AdvisoryLatch(policy["threshold"], advisory_store) if policy is not None else None
        self.advisory_clears = deque()
        self.allow_advisory_clear = False
        self.data = dict(**quality_fields("unknown", None, ["insufficient_window_history"]),
                         streak=0, capture_fps=0.0, processing_fps=0.0, prediction_latency_ms=None,
                         valid_window=0, tracking="untracked", read_failures=0,
                         queue_drops=0, skipped_raw_frames=0, sample_age_ms=None,
                         notifications="disabled", overlay_capture_monotonic=None,
                         preview_width=WIDTH, preview_height=PREVIEW_HEIGHT)

    def update(self, *, window_tick=None, **fields):
        with self.lock:
            self.data.update(fields)
            self.last_update = time.monotonic()
            if self.readout is not None and window_tick is not None:
                self.readout.record(window_tick, fields)
                score = fields["fall_score"] if fields["input_quality_status"] == "ready" else None
                onset = self.advisory.observe(score, fields["sampled_at_utc"], fields.get("track_id"))
                self.data["advisory_onset"] = onset
                return dict(**self.readout.fields(self.last_update), advisory_onset=onset,
                            suspected_fall_advisory=self.advisory.warning)
            return {}

    def enable_advisory_clear(self):
        with self.lock:
            self.allow_advisory_clear = self.advisory is not None

    def clear_advisory(self, warning_id):
        with self.lock:
            warning = self.advisory.clear(warning_id) if self.allow_advisory_clear else None
            if warning is None:
                return False
            self.data["advisory_onset"] = False
            self.advisory_clears.append(dict(event="suspected_fall_advisory_cleared", observer_version=OBSERVER_VERSION,
                                             utc=datetime.now(timezone.utc).isoformat(), advisory=warning))
            return True

    def write_advisory_clears(self, events, close=False):
        with self.lock:
            if close:
                self.allow_advisory_clear = False
            while self.advisory_clears:
                write_event(events, self.advisory_clears.popleft())

    def snapshot(self):
        with self.lock:
            data = dict(self.data)
            now = time.monotonic()
            if now - self.last_update >= STALE_SECONDS:
                data.update(quality_fields("unknown", None, ["timing_gap", "processing_stale"]),
                            prediction_latency_ms=None, streak=0)
                if "schema_version" in data:
                    data.update(possible_fall=None, possible_fall_onset=False, captured_at_utc=None,
                                advisory_onset=False, visibility_status="visibility_unknown",
                                visibility_reason="processing_stale", track_id=None,
                                observed_at_utc=datetime.now(timezone.utc).isoformat())
            stamp = data.pop("overlay_capture_monotonic")
            data["overlay_age_ms"] = (now - stamp)*1000 if stamp is not None else None
            if self.readout is not None:
                data.update(self.readout.fields(now, include_windows=True))
                data["suspected_fall_advisory"] = self.advisory.warning
                data.setdefault("advisory_onset", False)
            return data


def make_handler(preview, state, stop, raw_preview, camera_info):
    class Handler(BaseHTTPRequestHandler):
        def reply(self, code, body, kind, headers=()):
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            for name, value in headers:
                self.send_header(name, value)
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def do_GET(self):
            path = self.path.split("?", 1)[0]
            if path == "/":
                self.reply(200, PAGE, "text/html; charset=utf-8")
            elif path == "/api/status":
                data = state.snapshot()
                data.update(raw_preview.snapshot(), driver_capture_fps=camera_info.value,
                            inference_fps=data["processing_fps"])
                self.reply(200, json.dumps(data).encode(), "application/json")
            elif path == "/api/camera/raw":
                item = raw_preview.after(0)
                if item is None:
                    self.reply(503, b"Waiting for a fresh camera frame", "text/plain")
                    return
                seq, stamp, jpeg = item
                self.reply(200, jpeg, "image/jpeg",
                           (("X-Frame-Sequence", str(seq)), ("X-Frame-Age-Ms", f"{(time.monotonic()-stamp)*1000:.2f}")))
            elif path == "/api/camera/stream":
                self.stream()
            elif path == "/api/camera/frame":
                try:
                    snapshot = state.snapshot()
                    if "processing_stale" in snapshot["unknown_reasons"]:
                        raise ValueError("Processing is stale; frame is unknown")
                    data, kind = preview.latest()
                    self.reply(200, data, kind)
                except ValueError as error:
                    self.reply(503, str(error).encode(), "text/plain; charset=utf-8")
            else:
                self.reply(404, b"Not found", "text/plain")

        def stream(self):
            self.connection.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 64 * 1024)
            self.connection.settimeout(.8)
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            sequence = 0
            while not stop.is_set():
                item = raw_preview.after(sequence, stop)
                if item is None:
                    return
                sequence, stamp, jpeg = item
                age = (time.monotonic() - stamp) * 1000
                header = (f"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: {len(jpeg)}\r\n"
                          f"X-Frame-Sequence: {sequence}\r\nX-Frame-Age-Ms: {age:.2f}\r\n\r\n")
                try:
                    self.wfile.write(header.encode() + jpeg + b"\r\n")
                except (ConnectionError, TimeoutError):
                    return

        def do_POST(self):
            if self.path == "/api/stop":
                self.reply(200, b"Camera observation stopping", "text/plain")
                stop.set()
                return
            if self.path == "/api/advisory/clear":
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    if self.headers.get_content_type() != "application/json" or not 0 < length <= 256:
                        raise ValueError("Expected a JSON warning ID")
                    self.connection.settimeout(2)
                    payload = json.loads(self.rfile.read(length))
                    if not isinstance(payload, dict) or not isinstance(payload.get("id"), str):
                        raise ValueError("Expected a JSON warning ID")
                except (ValueError, TimeoutError):
                    self.reply(400, b"Expected a JSON warning ID", "text/plain")
                    return
                if state.clear_advisory(payload["id"]):
                    self.reply(204, b"", "text/plain")
                else:
                    self.reply(409, b"Warning already cleared or changed", "text/plain")
                return
            self.reply(404, b"Not found", "text/plain")

        def log_message(self, *_):
            pass

    return Handler


def write_event(stream, event):
    if stream is None:
        return
    event.setdefault("utc", datetime.now(timezone.utc).isoformat())
    stream.write(json.dumps(event, allow_nan=False) + "\n")
    stream.flush()


def run(args, prototype=None):
    stage = Path(__file__).resolve().parent
    if prototype is None:
        config, head, model_path = load_frozen(stage, args.project)
        engine = MoveNet(model_path)
        from webcam_preprocessing_audit import tensor_contract
        pipeline = dict(window_seconds=head["window_seconds"], threshold=head["threshold"],
                        crop_scale=config["crop_scale"], tensor_contract=tensor_contract(engine),
                        hashes=dict(movenet=MODEL_SHA256, crop_source=POSE_SOURCE_SHA256,
                                    crop_config=CONFIG_SHA256, classifier=HEAD_SHA256))
    else:
        pipeline = dict(**prototype.metadata, observer_version=OBSERVER_VERSION)
    if args.output.exists():
        raise ValueError("Output directory must be new: " + str(args.output))
    args.output.mkdir(parents=True)
    (args.output / "run.json").write_text(json.dumps(dict(
        mode="staging_observation_only", notifications="disabled", raw_video_saved=False,
        device=args.device, width=WIDTH, height=HEIGHT, camera_fps=args.capture_fps,
        sample_cadence_seconds=CADENCE_SECONDS,
        frame_delivery_grace_seconds=FRAME_DELIVERY_GRACE_SECONDS,
        stale_after_seconds=STALE_SECONDS, max_adjacent_capture_gap_seconds=MAX_CAPTURE_GAP_SECONDS,
        **pipeline), indent=2))
    preview = CameraPreview(args.device, WIDTH, HEIGHT, fps=1 / CADENCE_SECONDS)
    raw_preview = RawPreview()
    state = SharedState(prototype.metadata if prototype is not None else None,
                        args.advisory_state if prototype is not None else None)
    if prototype is not None:
        visibility = VisibilityReadout(args.output.parent.name)
        state.update(**prototype.finding(None, None, None),
                     **visibility.status("visibility_unknown", "no_current_camera_frame"))
    record_request = threading.Event() if args.await_record else None
    recording_state = "preview" if args.await_record or args.preview_only else "observation"
    state.update(recording_state=recording_state)
    stop = threading.Event()
    context = mp.get_context("spawn")
    camera_info = context.Value("d", 0.0)
    server = ThreadingHTTPServer((args.host, args.port), make_handler(preview, state, stop, raw_preview, camera_info))
    server.daemon_threads = True
    server_thread = threading.Thread(target=server.serve_forever, kwargs=dict(poll_interval=.1), daemon=True)
    raw_capture = LatestCapture(context)
    encoder_thread = threading.Thread(target=raw_preview.encode, args=(raw_capture, stop), daemon=True)
    frame_queue = context.Queue(maxsize=2)
    status_queue = context.Queue(maxsize=16)
    child_stop = context.Event()
    captured = context.Value("i", 0)
    failures = context.Value("i", 0)
    discarded = context.Value("i", 0)
    capture_fps = context.Value("d", 0.0)
    sample_epoch = context.Value("d", time.monotonic())
    child = context.Process(target=camera_worker, args=(args.device, args.capture_fps, frame_queue, status_queue,
                            child_stop, captured, failures, discarded, capture_fps, raw_capture, sample_epoch,
                            camera_info), daemon=False)
    previous_signal = {}
    def signal_stop(_signum, _frame):
        stop.set()
    stop_signals = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP) if prototype else (signal.SIGINT, signal.SIGTERM)
    for signum in stop_signals:
        previous_signal[signum] = signal.getsignal(signum)
        signal.signal(signum, signal_stop)
    if record_request is not None:
        previous_signal[signal.SIGUSR1] = signal.getsignal(signal.SIGUSR1)
        signal.signal(signal.SIGUSR1, lambda _signum, _frame: record_request.set())
    summary = dict(samples=0, valid_poses=0, unknown_samples=0, possible_fall_samples=0,
                   skipped_raw_frames=0, sample_ticks_missed=0)
    cleanup = "not_started"
    try:
        server_thread.start()
        encoder_thread.start()
        child.start()
        print(f"READY http://{args.host}:{args.port}/ pid={__import__('os').getpid()} camera_child={child.pid}", flush=True)
        next_tick = sample_epoch.value
        start = next_tick
        window_state = LiveWindow(head) if prototype is None else prototype
        previous_gray, track_box, misses = None, None, 3
        last_stamp, previous_source, pending = None, None, None
        last_seq = 0
        processing_times = deque()
        camera_error = None
        camera_opened = None
        snapshots = []
        next_snapshot_tick = start
        started_recording = None
        with ExitStack() as files:
            events = None if record_request or args.preview_only else files.enter_context(
                (args.output / "events.jsonl").open("w", buffering=1))
            if prototype is not None and events is not None:
                state.enable_advisory_clear()
                files.callback(state.write_advisory_clears, events, close=True)
            overlay_dir = args.output / "overlays"
            while not stop.is_set():
                if prototype is not None:
                    state.write_advisory_clears(events)
                if args.preview_only and time.monotonic() - start >= args.preview_timeout:
                    break
                if record_request and started_recording is None:
                    if record_request.is_set():
                        started_recording = time.monotonic()
                        next_tick = started_recording
                        sample_epoch.value = started_recording
                        window_state.reset()
                        previous_gray, track_box, misses = None, None, 3
                        last_stamp, previous_source = None, None
                        last_seq = captured.value
                        processing_times.clear()
                        summary.update(dict.fromkeys(summary, 0))
                        recording_state = "recording"
                        overlay_dir.mkdir()
                        events = files.enter_context((args.output / "events.jsonl").open("w", buffering=1))
                        write_event(events, dict(event="recording_started",
                                                 tick_monotonic=started_recording,
                                                 duration_seconds=args.max_seconds))
                        if camera_opened:
                            write_event(events, camera_opened.copy())
                        print("RECORDING", started_recording, flush=True)
                    elif time.monotonic() - start >= args.preview_timeout:
                        break
                if record_request and started_recording is not None and next_tick >= started_recording + args.max_seconds:
                    stop.set()
                    break
                if not record_request and args.max_seconds and time.monotonic() - start >= args.max_seconds:
                    stop.set()
                    break
                delay = next_tick + FRAME_DELIVERY_GRACE_SECONDS - time.monotonic()
                if delay > 0 and stop.wait(delay):
                    break
                skipped_ticks, next_tick = due_tick_after_gaps(
                    next_tick, time.monotonic() - FRAME_DELIVERY_GRACE_SECONDS)
                if started_recording is not None:
                    end = started_recording + args.max_seconds
                    skipped_ticks = [skipped for skipped in skipped_ticks if skipped < end]
                for skipped_tick in skipped_ticks:
                    extra = {}
                    quality = quality_fields("unknown", None, ["timing_gap"])
                    if prototype is not None:
                        missing = prototype.observe(None, skipped_tick, "timing_gap")
                        extra = prototype.finding(skipped_tick, None, None)
                        extra.update(streak=0, tracking=missing.tracking, pose_valid=False,
                                     history_reset=None, crop_retry=missing.retry)
                        extra.update(visibility.observe(skipped_tick, None, False, missing.tracking,
                                                        missing.source, prototype.retry.runner.box))
                        extra.update(state.update(window_tick=skipped_tick, **quality, **extra,
                                                  overlay_capture_monotonic=None, prediction_latency_ms=None,
                                                  valid_window=sum(sample[2] for sample in missing.window),
                                                  joint_confidence=dict.fromkeys(CORE_NAMES)))
                    write_event(events, dict(event="missed_tick", tick_monotonic=skipped_tick,
                                             **quality, **extra))
                if skipped_ticks:
                    summary["sample_ticks_missed"] += len(skipped_ticks)
                    if prototype is None:
                        window_state.reset()
                    track_box, previous_gray, misses = None, None, 3
                if started_recording is not None and next_tick >= end:
                    break
                tick = next_tick
                next_tick += CADENCE_SECONDS
                while True:
                    try:
                        message = status_queue.get_nowait()
                    except queue.Empty:
                        break
                    camera_event = dict(event="camera_" + message["kind"], **message)
                    if message["kind"] == "opened":
                        camera_opened = camera_event
                    write_event(events, camera_event)
                    if message["kind"] in ("error", "release_error"):
                        camera_error = message.get("message")
                selected, pending, rejected = frame_for_tick(frame_queue, pending, tick, last_stamp, stop)
                if stop.is_set():
                    break
                frame, pose, info = None, None, None
                capture_stamp, capture_epoch_us, received, seq, timestamp_source = (None,) * 5
                fresh = selected is not None
                pose_valid = False
                tracking, source, box, pose_ms = "timestamp_gap", "none", None, None
                skipped = 0
                reasons = ["timing_gap"] if skipped_ticks else []
                reset_reason = "missed_tick" if skipped_ticks else None
                detail = camera_error
                finding = {}
                retry_status = None
                visibility_fields = {}
                clock_changed = False
                if fresh:
                    seq, capture_stamp, received, capture_epoch_us, timestamp_source, frame = selected
                    skipped = max(0, seq - last_seq - 1)
                    summary["skipped_raw_frames"] += skipped
                    last_seq = seq
                    clock_changed = last_stamp is not None and timestamp_source != previous_source
                    if last_stamp is not None and (capture_stamp - last_stamp > MAX_CAPTURE_GAP_SECONDS or clock_changed):
                        if "timing_gap" not in reasons:
                            reasons.append("timing_gap")
                        reset_reason = "capture_interval_or_clock_change"
                        track_box, previous_gray, misses = None, None, 3
                    last_stamp, previous_source = capture_stamp, timestamp_source
                if prototype is not None:
                    reset_reason = None
                    if clock_changed:
                        prototype.reset()
                        reset_reason = "capture_clock_change"
                    unavailable = ("camera_error" if camera_error else "stale_or_nonmonotonic_frame" if rejected is not None and not fresh
                                   else "missing_current_frame" if not fresh else None)
                    before_pose = time.monotonic()
                    result = prototype.observe(frame if unavailable is None else None,
                                               capture_stamp if unavailable is None else tick, unavailable)
                    pose_ms = (time.monotonic() - before_pose) * 1000
                    pose, pose_valid, tracking, source, box = (
                        result.pose, result.valid, result.tracking, result.source, result.box)
                    status, score, reasons, window = result.status, result.score, result.reasons, result.window
                    retry_status = result.retry
                    detail = camera_error or result.detail
                    finding = prototype.finding(tick, capture_stamp if fresh else None, score)
                    visibility_fields = visibility.observe(
                        capture_stamp if unavailable is None else tick, frame.shape if unavailable is None else None,
                        pose_valid, tracking, source, prototype.retry.runner.box, clock_changed=clock_changed)
                elif fresh:
                    info = analyze_frame(frame, previous_gray, track_box, misses,
                                         engine, float(config["crop_scale"]))
                    pose = info["selected"].astype(np.float32)
                    pose_valid = valid_pose(pose)
                    previous_gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
                    track_box, misses = info["track_box"], info["track_misses"]
                    tracking, source, box = info["tracking"], info["source"], info["box"]
                    pose_ms = info["variant_wall"] * 1000
                    if not pose_valid:
                        reasons.append("low_joint_confidence")
                        detail = frame_reason(pose)
                        if window_state.samples or tracking in ("temporarily_lost", "lost"):
                            reasons.append("tracking_loss")
                            reset_reason = "tracking_loss"
                            track_box, previous_gray, misses = None, None, 3
                    elif (not reasons and window_state.samples and
                          torso_discontinuity(window_state.samples[-1][1], pose, frame.shape)):
                        reasons.append("tracking_switch")
                        reset_reason = "possible_person_switch"
                        tracking = "possible_switch"
                        track_box, previous_gray, misses = None, None, 3
                else:
                    reasons.append("missing_frame")
                    if rejected is not None:
                        seq, capture_stamp, received, capture_epoch_us, timestamp_source, _ = rejected
                        reasons.append("stale_or_nonmonotonic_frame")
                        if "timing_gap" not in reasons:
                            reasons.append("timing_gap")
                    reset_reason = reset_reason or "missing_frame"
                    track_box, previous_gray, misses = None, None, 3
                if prototype is None:
                    if camera_error:
                        reasons.append("camera_error")
                        detail = camera_error
                    status, score, reasons, window = window_state.observe(
                        capture_stamp, pose, tracking, reasons,
                        seed=pose_valid and not camera_error and "timing_gap" in reasons)
                quality = quality_fields(status, score, reasons)
                finished = time.monotonic()
                if fresh:
                    processing_times.append(finished)
                while processing_times and processing_times[0] < finished - 5:
                    processing_times.popleft()
                processing_fps = ((len(processing_times) - 1) / (processing_times[-1] - processing_times[0])
                                  if len(processing_times) > 1 else 0.0)
                with capture_fps.get_lock():
                    raw_fps = capture_fps.value
                with failures.get_lock():
                    read_failures = failures.value
                with discarded.get_lock():
                    queue_drops = discarded.value
                capture_age_ms = ((finished - capture_stamp) * 1000 if capture_stamp is not None else None)
                prediction_ms = capture_age_ms if fresh and score is not None else None
                confidence = dict(zip(CORE_NAMES, [float(pose[i, 2]) if pose is not None else None for i in CORE]))
                joint_count = int((pose[:, 2] >= .3).sum()) if pose is not None else None
                torso_min = min(confidence.values()) if pose is not None else None
                valid_window = len(window) if prototype is None else sum(sample[2] for sample in window)
                display = dict(status=status, score_text="unknown" if score is None else f"{score:.3f}",
                               unknown_reasons=reasons, joint_confidence=confidence,
                               valid_window=valid_window, tracking=tracking, source=source,
                               capture_fps=raw_fps, processing_fps=processing_fps,
                               pose_ms=pose_ms or 0.0, prediction_ms_text="unknown" if prediction_ms is None else f"{prediction_ms:.1f} ms",
                               skipped=summary["skipped_raw_frames"])
                shown = frame if frame is not None else np.zeros((HEIGHT, WIDTH, 3), np.uint8)
                overlay = draw_preview(shown, pose, box, display)
                encoded, jpeg = cv2.imencode(".jpg", overlay, [cv2.IMWRITE_JPEG_QUALITY, 75])
                if not encoded:
                    raise RuntimeError("Preview JPEG encoding failed")
                preview._store(jpeg.tobytes(), time.time_ns() // 1000, overlay.shape[1], overlay.shape[0])
                readout = state.update(window_tick=tick, **quality, **finding, **visibility_fields,
                             streak=window_state.streak, joint_confidence=confidence,
                             recording_state=recording_state, overlay_capture_monotonic=capture_stamp if fresh else None,
                             capture_fps=raw_fps, processing_fps=processing_fps,
                             prediction_latency_ms=prediction_ms, valid_window=valid_window,
                             tracking=tracking, read_failures=read_failures,
                             queue_drops=queue_drops,
                             skipped_raw_frames=summary["skipped_raw_frames"],
                             sample_age_ms=capture_age_ms)
                summary["samples"] += 1
                summary["valid_poses"] += int(pose_valid)
                summary["unknown_samples"] += int(status == "unknown")
                summary["possible_fall_samples"] += int(status == "possible fall")
                overlay_file = None
                if started_recording is not None:
                    slot = round((tick - started_recording) / CADENCE_SECONDS)
                    path = overlay_dir / f"tick_{slot:04d}.jpg"
                    path.write_bytes(jpeg.tobytes())
                    overlay_file = str(path.relative_to(args.output))
                write_event(events, dict(event="sample", tick_monotonic=tick,
                         overlay_file=overlay_file,
                         capture_monotonic=capture_stamp, frame_received_epoch_us=capture_epoch_us,
                         frame_received_monotonic=received, timestamp_source=timestamp_source,
                         finished_monotonic=finished,
                         rejected_stale_or_nonmonotonic_sequence=rejected[0] if rejected else None,
                         capture_sequence=seq, capture_age_ms=capture_age_ms,
                         **quality, **finding, **readout, **visibility_fields,
                         detail=detail, streak=window_state.streak, history_reset=reset_reason,
                         crop_retry=retry_status,
                         window_capture_monotonic=[sample[0] for sample in window],
                         pose_valid=pose_valid, confident_joints=joint_count,
                         min_torso_confidence=torso_min, joint_confidence=confidence, valid_window=valid_window,
                         tracking=tracking, pose_source=source,
                         crop_box_px=(box or (0, 0, WIDTH, HEIGHT)) if fresh else None,
                         capture_fps=raw_fps, processing_fps=processing_fps,
                         pose_processing_ms=pose_ms, prediction_latency_ms=prediction_ms,
                         camera_read_failures=read_failures, camera_queue_drops=queue_drops,
                         raw_frames_skipped_since_sample=skipped,
                         raw_frames_skipped_total=summary["skipped_raw_frames"],
                         sample_ticks_missed_total=summary["sample_ticks_missed"]))
                if fresh and args.audit_frames and tick >= next_snapshot_tick and len(snapshots) < args.audit_frames:
                    snapshots.append((seq, frame, info, jpeg.tobytes(), quality))
                    next_snapshot_tick = tick + max(CADENCE_SECONDS, args.max_seconds / args.audit_frames)
                if args.inject_error_after and summary["samples"] >= args.inject_error_after:
                    raise RuntimeError("Injected staging processing error for cleanup check")
    except BaseException as error:
        summary["fatal_error"] = repr(error)
        raise
    finally:
        stop.set()
        try:
            if child.pid is not None:
                cleanup = stop_camera(child, child_stop)
        finally:
            server.shutdown()
            server.server_close()
            server_thread.join(timeout=3)
            encoder_thread.join(timeout=1)
            frame_queue.close()
            status_queue.close()
            for signum, previous in previous_signal.items():
                signal.signal(signum, previous)
            summary.update(camera_cleanup=cleanup, camera_child_exit_code=child.exitcode,
                           stopped_utc=datetime.now(timezone.utc).isoformat())
            (args.output / "run_summary.json").write_text(json.dumps(summary, indent=2))
            print("STOPPED", json.dumps(summary), flush=True)
    if args.audit_frames:
        from webcam_preprocessing_audit import save_comparison
        save_comparison(args.output, engine, snapshots)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, default=Path("/mnt/ssd/vitalmind"))
    parser.add_argument("--device", default="/dev/video0")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--capture-fps", type=float, default=CAMERA_FPS,
                        help="Requested camera FPS, independent of 4 Hz inference")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--max-seconds", type=float, default=0, help="Finite smoke-test duration")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--await-record", action="store_true",
                       help="Preview in memory, then record for --max-seconds after SIGUSR1")
    modes.add_argument("--preview-only", action="store_true", help="Preview in memory with recording disabled")
    parser.add_argument("--preview-timeout", type=float, default=600)
    parser.add_argument("--audit-frames", type=int, default=0, help="Save representative comparison overlays")
    parser.add_argument("--inject-error-after", type=int, default=0,
                        help="Staging-only fatal-error cleanup check after N samples")
    args = parser.parse_args()
    if args.host != "127.0.0.1":
        parser.error("Preview must bind to 127.0.0.1 and use SSH forwarding")
    if not 0 < args.capture_fps <= 60:
        parser.error("Capture rate must be between 0 and 60 fps")
    if not 0 <= args.audit_frames <= 40 or (args.audit_frames and args.max_seconds <= 0):
        parser.error("Audit overlays require a finite duration and a frame limit from 1 to 40")
    if args.await_record and (not 0 < args.max_seconds <= 300 or args.audit_frames
                              or args.preview_timeout <= 0):
        parser.error("Confirmed recording requires a duration up to 300 seconds and a preview timeout")
    if args.preview_only and (args.max_seconds or args.audit_frames or args.preview_timeout <= 0):
        parser.error("Preview-only mode uses --preview-timeout and cannot record")
    run(args)


if __name__ == "__main__":
    main()
