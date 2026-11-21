"""One USB camera reader; only the latest JPEG is retained in memory."""
from collections import deque
import threading
import time


class CameraPreview:
    def __init__(self, device=None, width=640, height=480, fps=10, demo=False):
        self.device, self.width, self.height, self.target_fps = device, width, height, fps
        self.demo = demo
        self.enabled = device is not None or demo
        self.lock = threading.Lock()
        self.image = None
        self.mime = "image/jpeg"
        self.timestamp_us = None
        self.last_received = None
        self.frames = 0
        self.read_failures = 0
        self.frame_times = deque()
        self.error = None

    def _store(self, image, timestamp_us, width, height, mime="image/jpeg"):
        now = time.monotonic()
        with self.lock:
            self.image, self.mime = image, mime
            self.timestamp_us, self.last_received = timestamp_us, now
            self.width, self.height = width, height
            self.frames += 1
            self.frame_times.append(now)
            while self.frame_times and self.frame_times[0] < now - 5:
                self.frame_times.popleft()
            self.error = None

    def snapshot(self):
        with self.lock:
            times = self.frame_times
            now = time.monotonic()
            recent = [t for t in times if t >= now - 5]
            fps = (len(recent) - 1) / (recent[-1] - recent[0]) if len(recent) > 1 else 0
            return dict(enabled=self.enabled, demo=self.demo, frames=self.frames,
                        width=self.width, height=self.height, target_fps=self.target_fps,
                        actual_fps=round(fps, 2), read_failures=self.read_failures,
                        last_timestamp_us=self.timestamp_us, error=self.error,
                        age_s=None if self.last_received is None else round(now-self.last_received, 2))

    def analysis_sample(self):
        with self.lock:
            if (self.error or self.mime != "image/jpeg" or self.last_received is None
                    or time.monotonic() - self.last_received >= 3):
                return None
            return self.image, self.timestamp_us, self.last_received

    def latest(self):
        with self.lock:
            if self.image is None or time.monotonic() - self.last_received > 3:
                raise ValueError(self.error or "Waiting for a fresh camera frame")
            return self.image, self.mime

    def run(self, stop):
        if self.demo:
            while not stop.is_set():
                stamp = time.time_ns() // 1000
                x = 50 + int(time.monotonic() * 70) % 500
                svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="640" height="480">'
                       f'<rect width="640" height="480" fill="#102339"/>'
                       f'<circle cx="{x}" cy="220" r="35" fill="#2dd4bf"/>'
                       '<text x="30" y="55" fill="white" font-size="25">DEMO CAMERA · simulated frames</text>'
                       f'<text x="30" y="430" fill="white" font-size="16">Host timestamp: {stamp} µs</text></svg>').encode()
                self._store(svg, stamp, 640, 480, "image/svg+xml")
                stop.wait(1/self.target_fps)
            return
        capture = None
        try:
            try:
                import cv2
            except ModuleNotFoundError as error:
                if error.name != "cv2":
                    raise
                raise RuntimeError(
                    "OpenCV is missing from this Python environment. On Jetson run "
                    "bash setup_jetson_camera.sh, then restart using .venv/bin/python."
                ) from error
            source = int(self.device) if str(self.device).isdigit() else self.device
            capture = cv2.VideoCapture(source, cv2.CAP_V4L2)
            if not capture.isOpened():
                raise RuntimeError(f"Cannot open camera {self.device}; close webcam_preview.py and check its device")
            capture.set(cv2.CAP_PROP_FRAME_WIDTH, self.width)
            capture.set(cv2.CAP_PROP_FRAME_HEIGHT, self.height)
            capture.set(cv2.CAP_PROP_FPS, self.target_fps)
            capture.set(cv2.CAP_PROP_BUFFERSIZE, 1)
            while not stop.is_set():
                began = time.monotonic()
                ok, frame = capture.read()
                stamp = time.time_ns() // 1000
                if not ok or frame is None:
                    with self.lock:
                        self.read_failures += 1
                        self.error = "Camera frame read failed; check USB connection"
                    stop.wait(0.2)
                    continue
                ok, jpeg = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 70])
                if not ok:
                    with self.lock:
                        self.read_failures += 1
                        self.error = "Camera JPEG encoding failed"
                    continue
                self._store(jpeg.tobytes(), stamp, frame.shape[1], frame.shape[0])
                stop.wait(max(0, 1/self.target_fps - (time.monotonic() - began)))
        except Exception as error:
            with self.lock:
                self.error = f"Camera: {error}"
        finally:
            if capture is not None:
                capture.release()
