"""Sample the latest camera JPEG for optional full-body person detection."""
import threading
import time


class PersonDetector:
    def __init__(self):
        import cv2
        self.cv = cv2
        self.model = cv2.HOGDescriptor()
        self.model.setSVMDetector(cv2.HOGDescriptor_getDefaultPeopleDetector())

    def count(self, jpeg):
        import numpy as np
        frame = self.cv.imdecode(np.frombuffer(jpeg, dtype=np.uint8), self.cv.IMREAD_GRAYSCALE)
        if frame is None:
            raise ValueError("Unreadable camera JPEG")
        height, width = frame.shape
        scale = min(1.0, 640 / width, 480 / height)
        size = (round(width * scale), round(height * scale))
        if size[0] < 64 or size[1] < 128:
            raise ValueError("Frame too small for the person detector")
        if scale < 1:
            frame = self.cv.resize(frame, size, interpolation=self.cv.INTER_AREA)
        boxes, _ = self.model.detectMultiScale(frame, winStride=(8, 8), scale=1.05)
        return len(boxes)


class CameraAnalysis:
    def __init__(self):
        self.lock = threading.Lock()
        self.result = dict(status="waiting", detections=None, frame_timestamp_us=None)
        self.received = None

    def publish(self, status, count=None, stamp=None, received=None, error=None):
        with self.lock:
            self.received = received
            self.result = dict(status=status, detections=count, frame_timestamp_us=stamp,
                               model="opencv_hog_default_people", error=error)

    def snapshot(self):
        with self.lock:
            result = dict(self.result)
            if self.received is not None and time.monotonic() - self.received >= 3:
                result.update(status="stale", detections=None)
            return result

    def run(self, camera, stop):
        try:
            detector = PersonDetector()
        except Exception as error:
            self.publish("error", error=str(error))
            return

        previous = None
        while not stop.is_set():
            sample = camera.analysis_sample()
            if sample is None:
                self.publish("unavailable")
                previous = None
            else:
                jpeg, stamp, received = sample
                if received != previous:
                    previous = received
                    try:
                        count = detector.count(jpeg)
                        self.publish("ready", count, stamp, received)
                    except Exception as error:
                        self.publish("error", stamp=stamp, error=str(error))
            stop.wait(1)


def replay(path):
    """Yield one result per sampled second, on a constant-frame-rate clip timeline."""
    import math
    import cv2

    detector = PersonDetector()
    capture = cv2.VideoCapture(str(path))
    try:
        fps = capture.get(cv2.CAP_PROP_FPS)
        if not capture.isOpened() or not math.isfinite(fps) or fps <= 0:
            raise ValueError("Expected a readable constant-frame-rate video")
        index = 0
        next_second = 0
        while capture.grab():
            seconds = index / fps
            if seconds >= next_second:
                ok, frame = capture.retrieve()
                if not ok:
                    raise ValueError(f"Cannot decode frame {index}")
                ok, jpeg = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 70])
                if not ok:
                    raise ValueError(f"Cannot encode frame {index}")
                yield dict(clip_time_s=round(seconds, 3), frame_index=index,
                           model="opencv_hog_default_people", detections=detector.count(jpeg))
                next_second = int(seconds) + 1
            index += 1
        if index == 0:
            raise ValueError("No decodable frames")
    finally:
        capture.release()


if __name__ == "__main__":
    import argparse
    import json

    parser = argparse.ArgumentParser(description="Replay person detection on a local video.")
    parser.add_argument("video", help="Constant-frame-rate video file")
    for result in replay(parser.parse_args().video):
        print(json.dumps(result))
