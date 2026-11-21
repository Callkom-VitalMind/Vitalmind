"""Run the frozen v0.1 crop-retry pipeline through the existing webcam observer."""

import argparse
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
import time

import cv2
import numpy as np

from compare_pose_backends import YoloPose
from evaluate_same_person_crop_retry import CropRetry, OutputTap, THRESHOLD
from fit_two_second_fall_head import fall_score, read_json
from live_causal_observer import run, sha256
from train_causal_fall import FEATURE_NAMES, feature_window


SCHEMA_VERSION = 'vitalmind.video.finding/1'
MODEL_VERSION = '0.1'
PACKAGE = Path(__file__).resolve().parents[1]


@dataclass
class Observation:
    pose: np.ndarray | None
    valid: bool
    tracking: str
    source: str
    box: tuple | None
    retry: dict
    detail: str | None
    window: list
    score: float | None
    status: str
    reasons: list


def check_artifact(path, expected):
    if sha256(path) != expected:
        raise ValueError(f'Frozen artifact SHA-256 mismatch: {path}')


def load_prototype(package=PACKAGE):
    freeze_path = package / 'config/freeze.json'
    freeze = read_json(freeze_path)
    for module, item in freeze['module_sources'].items():
        check_artifact(package / 'runtime' / (module + '.py'), item['sha256'])
    pose_path = package / 'models/yolo11n-pose.onnx'
    head_path = package / 'models/directional_fall_head.npz'
    for name, path in (('pose_weights', pose_path), ('fall_head', head_path)):
        check_artifact(path, freeze['artifacts'][name]['sha256'])
    with np.load(head_path, allow_pickle=False) as saved:
        if (tuple(saved['feature_names']) != FEATURE_NAMES or float(saved['threshold']) != THRESHOLD
                or float(saved['window_seconds']) != 1.0):
            raise ValueError('Frozen classifier feature, threshold or window mismatch')
        head = {name: saved[name] for name in ('weights', 'mean', 'std')}
    return Prototype(YoloPose(pose_path), head, dict(
        freeze=sha256(freeze_path), pose=sha256(pose_path), classifier=sha256(head_path)))


class Prototype:
    def __init__(self, engine, head, hashes):
        self.engine = engine
        self.engine.model = OutputTap(engine.model)
        self.head = head
        self.metadata = dict(model_version=MODEL_VERSION, schema_version=SCHEMA_VERSION, threshold=THRESHOLD,
                             window_seconds=1.0, crop_anchor_max_age_seconds=.40,
                             consecutive_scores=2, hashes=hashes)
        self.utc_offset = time.time() - time.monotonic()
        self.reset()

    def reset(self):
        self.retry = CropRetry(self.engine)
        self.history = deque(maxlen=5)
        self.streak = 0

    def observe(self, frame, stamp, unavailable=None):
        step, retry = self.retry.step(frame, stamp)
        valid = bool(step['valid'])
        self.history.append((stamp, step['pose'], valid, step['tracker']))
        score = None
        reason = unavailable
        if frame is None:
            reason = unavailable or 'missing_current_frame'
        elif not valid:
            reason = 'invalid_current_pose'
        elif len(self.history) < self.history.maxlen:
            reason = 'insufficient_window_history'
        else:
            times, poses, valids, tracking = (np.asarray(values) for values in zip(*self.history))
            score = fall_score(feature_window(poses, times, valids, tracking), self.head)
            if score is None:
                reason = 'insufficient_past_pose_coverage'
        self.streak = self.streak + 1 if score is not None and score >= THRESHOLD else 0
        status = 'unknown' if score is None else 'possible fall' if self.streak >= 2 else 'no fall detected'
        # A failed detector returns placeholder joints. Keep them internal to the frozen window.
        pose = step['pose'] if step['source'] == 'yolo_person' else None
        crop = tuple(retry['crop_xyxy']) if retry['attempted'] else None
        window = list(self.history)
        return Observation(pose, valid, step['tracker'], step['source'], crop, retry, step['reason'],
                           window, score, status, [reason] if reason else [])

    def finding(self, tick, capture, score):
        def to_utc(stamp):
            return (datetime.fromtimestamp(stamp + self.utc_offset, timezone.utc).isoformat()
                    if stamp is not None else None)

        return dict(schema_version=SCHEMA_VERSION, model_version=MODEL_VERSION,
                    observed_at_utc=datetime.now(timezone.utc).isoformat(), sampled_at_utc=to_utc(tick),
                    captured_at_utc=to_utc(capture), possible_fall=None if score is None else self.streak >= 2,
                    possible_fall_onset=score is not None and self.streak == 2, notifications='disabled')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--device', default='/dev/v4l/by-id/usb-046d_Brio_100_2513APY3YDL8-video-index0')
    parser.add_argument('--output', type=Path)
    parser.add_argument('--advisory-state', type=Path, help='Persistent advisory latch for this observer release')
    parser.add_argument('--max-seconds', type=float, default=0, help='Optional bounded observer smoke check')
    parser.add_argument('--verify-only', action='store_true', help='Load verified model and classifier without opening a camera')
    args = parser.parse_args()
    if not args.verify_only and args.output is None:
        parser.error('--output is required when opening the observer')
    cv2.setNumThreads(1)
    prototype = load_prototype()
    if args.verify_only:
        print('Verified frozen v0.1 model, sources and classifier. ONNX tensor contract loaded.')
        return
    args.host, args.port, args.capture_fps = '127.0.0.1', 8771, 30
    args.await_record, args.preview_only, args.audit_frames, args.inject_error_after = False, False, 0, 0
    run(args, prototype)


if __name__ == '__main__':
    main()
