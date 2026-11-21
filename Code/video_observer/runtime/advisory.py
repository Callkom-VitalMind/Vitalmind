"""Advisory and visibility readouts. Neither participates in fall inference."""

from collections import deque
import json
from math import isfinite
from uuid import uuid4


MESSAGE = 'Suspected fall—check person.'
BOUNDARY_FRACTION = .03
MIN_OUTWARD_FRACTION = .035
MAX_BOUNDARY_PAIR_SECONDS = .50
MAX_EXIT_AGE_SECONDS = .75
RECENT_TRACK_SECONDS = 1.0


class AdvisoryLatch:
    def __init__(self, threshold, store=None):
        self.threshold = threshold
        self.store = store
        self.warning = json.loads(store.read_text()) if store is not None and store.exists() else None
        self.was_high = False

    def save(self, warning):
        if self.store is not None:
            temporary = self.store.with_suffix('.tmp')
            temporary.write_text(json.dumps(warning, ensure_ascii=False, allow_nan=False) + '\n')
            temporary.replace(self.store)
        self.warning = warning

    def observe(self, score, sampled_at_utc, track_id):
        high = score is not None and score >= self.threshold
        first_high = high and not self.was_high
        self.was_high = high
        if first_high and self.warning is None:
            self.save(dict(id=uuid4().hex, message=MESSAGE, sampled_at_utc=sampled_at_utc,
                           initial_score=score, peak_score=score, peak_sampled_at_utc=sampled_at_utc,
                           track_id=track_id))
            return True
        if (high and self.warning is not None and track_id is not None
                and track_id == self.warning['track_id'] and score > self.warning['peak_score']):
            self.save(dict(self.warning, peak_score=score, peak_sampled_at_utc=sampled_at_utc))
        return False

    def clear(self, warning_id):
        if self.warning is None or self.warning['id'] != warning_id:
            return None
        cleared = self.warning
        self.save(None)
        # A clear during a continuous high stretch waits for a fresh crossing.
        return cleared


class VisibilityReadout:
    def __init__(self, session_id):
        self.session_id = session_id
        self.serial = 0
        self.track_id = None
        self.recent = deque(maxlen=2)

    def status(self, value, reason):
        return dict(visibility_status=value, visibility_reason=reason, track_id=self.track_id)

    def observe(self, stamp, frame_shape, pose_valid, tracking, source, box, clock_changed=False):
        if clock_changed:
            self.track_id = None
            self.recent.clear()
        if box is None:
            self.track_id = None
        if frame_shape is None:
            return self.status('visibility_unknown', 'no_current_camera_frame')
        if pose_valid and box is not None:
            if self.track_id is None or tracking == 'acquired':
                self.serial += 1
                self.track_id = f'{self.session_id}:track-{self.serial}'
                self.recent.clear()
            height, width = frame_shape[:2]
            x0, y0, x1, y1 = (float(v) / dim for v, dim in zip(box, (width, height, width, height)))
            if not all(isfinite(v) for v in (x0, y0, x1, y1)) or x1 <= x0 or y1 <= y0:
                self.recent.clear()
                return self.status('visibility_unknown', 'invalid_current_person_box')
            self.recent.append((stamp, (x0, y0, x1, y1)))
            if min(x0, y0) < -.003 or max(x1, y1) > 1.003:
                return self.status('partially_visible', 'current_person_box_clipped_by_frame_boundary')
            return self.status('tracked', 'current_valid_pose_within_frame_boundary')
        edge = self.exit_edge(stamp) if source == 'no_detection' else None
        if edge:
            return self.status('likely_out_of_frame', 'recent_outward_motion_at_' + edge)
        recent = self.recent and 0 <= stamp - self.recent[-1][0] <= RECENT_TRACK_SECONDS
        if tracking in ('temporarily_lost', 'lost') or recent:
            return self.status('tracking_lost', 'recent_track_without_current_valid_pose')
        return self.status('visibility_unknown', 'no_recent_associated_pose')

    def exit_edge(self, stamp):
        if len(self.recent) < 2:
            return None
        (before, old), (after, new) = self.recent
        if not (0 < after - before <= MAX_BOUNDARY_PAIR_SECONDS and 0 <= stamp - after <= MAX_EXIT_AGE_SECONDS):
            return None
        dx = ((new[0] + new[2]) - (old[0] + old[2])) / 2
        dy = ((new[1] + new[3]) - (old[1] + old[3])) / 2
        for edge, distance, outward in (('left', new[0], -dx), ('right', 1-new[2], dx),
                                        ('top', new[1], -dy), ('bottom', 1-new[3], dy)):
            if distance <= BOUNDARY_FRACTION and outward >= MIN_OUTWARD_FRACTION:
                return edge
        return None
