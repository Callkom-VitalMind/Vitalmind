"""Replay the locked validation videos with one same-person crop retry policy."""

import argparse
from collections import Counter, deque
import csv
from pathlib import Path
import time

import cv2
import numpy as np

from compare_frozen_fall_pipelines import PoseRun
from compare_pose_backends import YoloPose, box_overlap, input_frames
from evaluate_upfall_acceptance import sha256
from fit_two_second_fall_head import fall_score, read_json, write_json
from pose_coverage_experiment import valid_pose
from train_causal_fall import FEATURE_NAMES, feature_window, window_label


THRESHOLD = .90
BOX_AGE_SECONDS = .40
CROP_SCALE = 1.60
MIN_MATCH_IOU = .10
BUDGET_MS = 140
INTERRUPTED = ('Subject14Activity2Trial1', 'Subject16Activity3Trial1')


class OutputTap:
    """Expose predictions already computed by the unmodified ONNX session."""

    def __init__(self, session):
        self.session = session
        self.latest = None

    def run(self, *args, **kwargs):
        result = self.session.run(*args, **kwargs)
        self.latest = result[0][0].T
        return result


def person_boxes(raw, shape, size):
    """Apply the frozen detector's confidence, NMS and letterbox geometry."""
    detections = raw[raw[:, 4] >= .25]
    if not len(detections):
        return np.empty((0, 4))
    wh = detections[:, 2:4]
    top_left = detections[:, :2] - .5 * wh
    keep = cv2.dnn.NMSBoxes(np.column_stack((top_left, wh)).tolist(),
                            detections[:, 4].tolist(), .25, .45)
    keep = np.asarray(keep, dtype=np.int64).reshape(-1)
    height, width = shape[:2]
    ratio = size / max(height, width)
    nw, nh = round(width * ratio), round(height * ratio)
    left, top = (size - nw) // 2, (size - nh) // 2
    boxes = np.column_stack((top_left[keep], (top_left + wh)[keep]))
    return ((boxes - np.array([left, top, left, top], dtype=np.float32)) /
            np.array([nw / width, nh / height, nw / width, nh / height], dtype=np.float32))


def padded_crop(box, shape):
    height, width = shape[:2]
    if not np.isfinite(box).all() or np.any(box[2:] <= box[:2]):
        return None
    cx, cy = (box[:2] + box[2:]) / 2
    radius = CROP_SCALE * max(box[2:] - box[:2]) / 2
    x0, y0 = max(0, int(np.floor(cx - radius))), max(0, int(np.floor(cy - radius)))
    x1, y1 = min(width, int(np.ceil(cx + radius))), min(height, int(np.ceil(cy + radius)))
    if min(x1 - x0, y1 - y0) < 32 or (x1 - x0) * (y1 - y0) >= .85 * width * height:
        return None
    return x0, y0, x1, y1


def nearby_boxes(boxes, anchor, crop):
    x0, y0, x1, y1 = crop
    centers = (boxes[:, :2] + boxes[:, 2:]) / 2
    in_crop = ((centers[:, 0] >= x0) & (centers[:, 0] < x1) &
               (centers[:, 1] >= y0) & (centers[:, 1] < y1))
    return boxes[in_crop | (box_overlap(boxes, anchor) >= MIN_MATCH_IOU)]


class CropRetry:
    def __init__(self, engine):
        self.runner = PoseRun(engine, 'yolo')
        self.anchor = None
        self.anchor_time = None

    def step(self, frame, stamp):
        engine = self.runner.engine
        had_box = self.runner.box is not None
        full = self.runner.step(frame)
        status = dict(attempted=False, accepted=False, full_reason=full['reason'], outcome=None)
        if full['valid']:
            self.anchor = self.runner.box.copy()
            self.anchor_time = stamp
            return full, status
        if frame is None or not had_box or self.anchor is None:
            status['outcome'] = 'missing_frame' if frame is None else 'no_active_anchor'
            return full, status
        age = stamp - self.anchor_time
        status['anchor_age_seconds'] = age
        if not 0 < age <= BOX_AGE_SECONDS:
            status['outcome'] = 'stale_anchor'
            return full, status
        crop = padded_crop(self.anchor, frame.shape)
        if crop is None:
            status['outcome'] = 'invalid_crop_size'
            return full, status
        full_boxes = nearby_boxes(person_boxes(engine.model.latest, frame.shape, engine.size),
                                  self.anchor, crop)
        if len(full_boxes) > 1:
            status['outcome'] = 'ambiguous_full_frame'
            return full, status

        x0, y0, x1, y1 = crop
        offset = np.array([x0, y0, x0, y0], dtype=np.float32)
        view = frame[y0:y1, x0:x1]
        status.update(attempted=True, crop_xyxy=crop, anchor_xyxy=self.anchor.tolist())
        pose, box, _, _, source, _ = engine.infer(view, self.anchor - offset, self.runner.misses)
        count = len(person_boxes(engine.model.latest, view.shape, engine.size))
        if count != 1 or box is None or not valid_pose(pose):
            status['outcome'] = ('ambiguous_crop' if count > 1 else 'no_valid_associated_crop_pose')
            return full, status
        box = box + offset
        if len(full_boxes) and box_overlap(full_boxes, box)[0] < MIN_MATCH_IOU:
            status['outcome'] = 'crop_and_full_frame_disagree'
            return full, status
        mapped = pose.copy()
        mapped[:, 0] = (pose[:, 0] * (y1 - y0) + y0) / frame.shape[0]
        mapped[:, 1] = (pose[:, 1] * (x1 - x0) + x0) / frame.shape[1]
        if not valid_pose(mapped):
            raise ValueError('Mapping the crop changed its joint confidence gate')
        self.runner.box, self.runner.misses = box, 0
        status.update(accepted=True, outcome='recovered', person_box_xyxy=box.tolist(),
                      torso_confidences=mapped[[5, 6, 11, 12], 2].tolist())
        return dict(pose=mapped, valid=True, tracker='tracked', source=source, reason=None), status


def replay(engine, frames, indices, times, row, head, enable_retry):
    session = engine.model
    if enable_retry:
        engine.model = OutputTap(session)
        runner = CropRetry(engine)
    else:
        runner = PoseRun(engine, 'yolo')
    history, ticks, streak = deque(maxlen=5), [], 0
    try:
        for index, stamp, frame in zip(indices, times, frames):
            start = time.perf_counter()
            if enable_retry:
                step, status = runner.step(frame, float(stamp))
            else:
                step, status = runner.step(frame), None
            valid = bool(step['valid'])
            history.append((step['pose'], stamp, valid, step['tracker']))
            score = None
            if len(history) < 5:
                reason = 'window_warmup'
            elif index < 0:
                reason = 'missing_current_frame'
            elif not valid:
                reason = 'invalid_current_pose'
            else:
                poses, stamps, valids, tracking = (np.asarray(values) for values in zip(*history))
                score = fall_score(feature_window(poses, stamps, valids, tracking), head)
                reason = 'insufficient_past_pose_coverage' if score is None else None
            streak = streak + 1 if score is not None and score >= THRESHOLD else 0
            elapsed = (time.perf_counter() - start) * 1000
            ticks.append(dict(end_seconds=float(stamp), frame_index=int(index),
                              label=window_label(row, stamp), fall_score=score, fall_probability=None,
                              pose_valid=valid, tracking=step['tracker'], unknown_reason=reason,
                              streak=streak, alert=streak == 2, pose_to_score_ms=elapsed, retry=status))
    finally:
        engine.model = session
    return ticks


def check_baseline(ticks, refs, ident):
    if len(ticks) != len(refs):
        raise ValueError(f'Baseline tick count changed: {ident}')
    for tick, ref in zip(ticks, refs):
        for key in ('end_seconds', 'pose_valid', 'tracking', 'unknown_reason', 'streak'):
            if tick[key] != ref[key]:
                raise ValueError(f'Baseline replay mismatch on {ident} at {tick["end_seconds"]}: {key}')
        score, expected = tick['fall_score'], ref['fall_score']
        if ((score is None) != (expected is None) or
                (score is not None and not np.isclose(score, expected, rtol=0, atol=1e-12))):
            raise ValueError(f'Baseline score changed: {ident} at {tick["end_seconds"]}')


def match_events(row, ticks):
    onset = row['usable_onset_seconds']
    alerts = [tick['end_seconds'] for tick in ticks if tick['alert']]
    if row['label'] == 1 and onset is None:
        return dict(matched=None, duplicates=[], unmatched_false=[], unadjudicated=alerts, event_ticks=0,
                    event_scoreable=0, delay=None, has_event=False)
    inside = [t for t in alerts if onset is not None and onset <= t <= onset + 2.0]
    event = [t for t in ticks[4:] if onset is not None and onset <= t['end_seconds'] <= onset + 2.0]
    return dict(matched=inside[0] if inside else None, duplicates=inside[1:],
                unmatched_false=[t for t in alerts if t not in inside], unadjudicated=[],
                event_ticks=len(event), event_scoreable=sum(t['fall_score'] is not None for t in event),
                delay=inside[0] - onset if inside else None, has_event=onset is not None)


def distribution(values):
    if not values:
        return dict(count=0)
    return dict(count=len(values), **dict(zip(('min', 'p05', 'p25', 'median', 'p75', 'p95', 'p99', 'max'),
                                             np.quantile(values, [0, .05, .25, .5, .75, .95, .99, 1]).tolist())))


def window_metrics(ticks):
    counts = Counter({key: 0 for key in ('TP', 'FP', 'TN', 'FN', 'unknown_positive', 'unknown_negative',
                                         'scoreable_unlabelled', 'unknown_unlabelled')})
    for tick in ticks:
        label, score = tick['label'], tick['fall_score']
        if label not in ('positive', 'negative'):
            counts['scoreable_unlabelled' if score is not None else 'unknown_unlabelled'] += 1
        elif score is None:
            counts['unknown_' + label] += 1
        else:
            counts[('TP' if score >= THRESHOLD else 'FN') if label == 'positive' else
                   ('FP' if score >= THRESHOLD else 'TN')] += 1
    total = sum(counts[k] for k in ('TP', 'FP', 'TN', 'FN'))
    return dict(counts, labelled_scoreable=total, accuracy=(counts['TP'] + counts['TN']) / total if total else None)


def latency(ticks):
    values = [t['pose_to_score_ms'] for t in ticks]
    return dict(**distribution(values), over_140ms=sum(v > BUDGET_MS for v in values),
                over_250ms=sum(v > 250 for v in values))


def metrics(records, backend):
    event_rows = [rec[backend]['event'] for rec in records]
    eligible = sum(event['has_event'] for event in event_rows)
    delays = [event['delay'] for event in event_rows if event['matched'] is not None]
    matched = len(delays)
    false = sum(len(event['unmatched_false']) for event in event_rows)
    duplicate = sum(len(event['duplicates']) for event in event_rows)
    outside_preonset_adl = sum(t >= rec['onset_seconds'] for rec in records if rec['onset_seconds'] is not None
                                for t in rec[backend]['event']['unmatched_false'])
    ticks = [tick for rec in records for tick in rec[backend]['ticks'][4:]]
    unknown = Counter(t['unknown_reason'] for t in ticks if t['fall_score'] is None)
    attempted = [tick for rec in records for tick in rec[backend]['ticks']
                 if tick['retry'] and tick['retry']['attempted']]
    outcomes = Counter(t['retry']['outcome'] for rec in records for t in rec[backend]['ticks']
                       if t['retry'] and t['retry']['outcome'] is not None)
    return dict(annotated_falls=eligible, detected_falls=matched, missed_falls=eligible - matched,
                matched_true_alerts=matched, unmatched_false_alerts=false, duplicate_alerts=duplicate,
                negative_exposure_false_alerts=false - outside_preonset_adl,
                post_event_unmatched_false_alerts=outside_preonset_adl,
                unadjudicated_alerts=sum(len(e['unadjudicated']) for e in event_rows),
                precision=matched / (matched + false + duplicate) if matched + false + duplicate else None,
                recall=matched / eligible, f1=2 * matched / (eligible + matched + false + duplicate),
                scoreable_event_ticks=sum(e['event_scoreable'] for e in event_rows),
                total_event_ticks=sum(e['event_ticks'] for e in event_rows),
                unknown_ticks=sum(unknown.values()), eligible_ticks=len(ticks), unknown_reasons=dict(unknown),
                unknown_fraction=sum(unknown.values()) / len(ticks), delay_seconds=distribution(delays),
                delays_seconds=delays, window_accuracy=window_metrics(ticks), pose_to_score_ms=latency(ticks),
                retry_subgroup_ms=latency(attempted), retry_outcomes=dict(outcomes),
                raw_score_distributions={
                    group: distribution([t['fall_score'] for rec in records if rec['label'] == label
                                         for t in rec[backend]['ticks'][4:] if t['fall_score'] is not None])
                    for group, label in (('fall_recordings', 1), ('ordinary_recordings', 0))},
                labelled_score_distributions={label: distribution([t['fall_score'] for t in ticks
                                                                    if t['label'] == label and t['fall_score'] is not None])
                                              for label in ('positive', 'negative')})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('package', 'upgrade', 'project', 'previous', 'output'):
        parser.add_argument('--' + key, required=True, type=Path)
    args = parser.parse_args()
    args.output.mkdir(exist_ok=True)
    cv2.setNumThreads(1)
    prior = read_json(args.previous / 'protocol.json')
    manifest = args.package / 'manifests/validation.json'
    manifest_hash = sha256(manifest)
    pose_path = args.upgrade / 'models/yolo11n-pose.onnx'
    head_path = args.upgrade / 'frozen_yolo/directional_fall_head.npz'
    for current, expected in ((manifest_hash, prior['manifest_hashes']['validation.json']),
                              (sha256(pose_path), prior['pose_sha256']), (sha256(head_path), prior['baseline_sha256'])):
        if current != expected:
            raise ValueError('Frozen input hash mismatch')
    rows = read_json(manifest)['recordings']
    refs = {r['id']: r['ticks'] for r in read_json(args.previous / 'validation_traces.json')['baseline']}
    receipts = {r['id']: r for r in read_json(args.previous / 'development_pose_receipt.json') if r['split'] == 'validation'}
    if (len(rows) != len(refs) or {r['id'] for r in rows} != set(refs) or set(refs) != set(receipts)
            or any(r['split'] != 'validation' for r in rows)):
        raise ValueError('The replay inputs must exactly equal the locked validation recordings')
    protocol = dict(validation_manifest_sha256=manifest_hash, pose_sha256=prior['pose_sha256'],
                    classifier_sha256=prior['baseline_sha256'], replay_source_sha256=sha256(Path(__file__)),
                    validation_ids=[r['id'] for r in rows], cadence_seconds=.25, baseline_window_seconds=1,
                    threshold=THRESHOLD, consecutive_scores=2, one_retry_per_failed_current_frame=True,
                    anchor='Last valid full-frame box from the active track; successful retries never refresh its age',
                    max_anchor_age_seconds=BOX_AGE_SECONDS, crop_side_times_max_box_dimension=CROP_SCALE,
                    min_crop_side_pixels=32, max_crop_frame_area_fraction_exclusive=.85,
                    identity='Frozen tracker overlap gate; at most one nearby full-frame person and exactly one retry person; require .10 IoU with nearby full-frame detection when present',
                    event='First alert in [onset, onset+2] matches one event. Further alerts inside are duplicates. Alerts outside are unmatched false. Censored fall alerts are unadjudicated. Precision counts duplicate and other unmatched alerts as FP.',
                    window='Every tick after the first four counts for coverage. Scoreable positives in [onset+.25, onset+1], negatives are ordinary activity or timestamps before onset-.05. Classify using the score threshold per tick. Unknown and unlabelled ticks are excluded from accuracy.',
                    latency='Decoded frame to pose, retry if required, feature, score and streak. Warm camera preview idle; decode, capture delivery and display excluded.',
                    latency_budget_p95_ms=BUDGET_MS, cadence_deadline_ms=250, final_test_access=False)
    write_json(args.output / 'protocol.json', protocol)
    with np.load(head_path, allow_pickle=False) as saved:
        assert tuple(saved['feature_names']) == FEATURE_NAMES and float(saved['threshold']) == THRESHOLD
        assert float(saved['window_seconds']) == 1
        head = {k: saved[k] for k in ('weights', 'mean', 'std')}
    engine = YoloPose(pose_path)
    records = []
    for number, row in enumerate(rows):
        ident = row['id']
        src = receipts[ident]['poses_from']
        parent = args.previous if src == 'development_poses' else args.upgrade
        path = parent / src / (ident + '.npz')
        if sha256(path) != receipts[ident]['poses_sha256']:
            raise ValueError(f'Pose timing cache hash mismatch: {ident}')
        with np.load(path, allow_pickle=False) as cache:
            timestamps, indices = cache['timestamps_seconds'], cache['frame_indices']
        media_root = Path(row['media_path']).parent.parent
        decoded = dict(input_frames(args.project, media_root, row, indices))
        if set(decoded) != set(indices[indices >= 0].tolist()) or any(frame is None for frame in decoded.values()):
            raise ValueError(f'Replay frames did not match saved ticks: {ident}')
        frames = [decoded.get(i) for i in indices]
        if number == 0:
            for frame in [frame for frame in frames if frame is not None][:8]:
                engine.infer(frame, None, 3)
        onset = row['usable_onset_seconds']
        negative = row['source_duration_seconds'] if row['label'] == 0 else (
            onset - row['source_start_seconds'] if onset is not None else 0)
        record = dict(id=ident, dataset=row['dataset'], subject=row['subject_key'], label=row['label'],
                      onset_seconds=onset, negative_exposure_seconds=negative)
        order = ('baseline', 'retry') if number % 2 == 0 else ('retry', 'baseline')
        for backend in order:
            ticks = replay(engine, frames, indices, timestamps, row, head, backend == 'retry')
            if backend == 'baseline':
                check_baseline(ticks[4:], refs[ident], ident)
            record[backend] = dict(ticks=ticks, event=match_events(row, ticks))
        records.append(record)
        print(f'{number + 1}/{len(rows)} {ident}: verified {len(timestamps)} matched ticks', flush=True)

    summary = dict(recordings=len(records), negative_exposure_seconds=sum(r['negative_exposure_seconds'] for r in records),
                   censored_falls=[r['id'] for r in records if r['label'] and r['onset_seconds'] is None],
                   interrupted_high_score_misses={r['id']: {backend: r[backend]['event'] for backend in ('baseline', 'retry')}
                                                  for r in records if r['id'] in INTERRUPTED},
                   **{backend: metrics(records, backend) for backend in ('baseline', 'retry')})
    for backend in ('baseline', 'retry'):
        common = [pair[0 if backend == 'baseline' else 1] for r in records
                  for pair in zip(r['baseline']['ticks'][4:], r['retry']['ticks'][4:])
                  if all(t['fall_score'] is not None for t in pair)]
        summary[backend]['common_scoreable_window_accuracy'] = window_metrics(common)
    write_json(args.output / 'validation_traces.json', records)
    with (args.output / 'raw_scores.csv').open('w', newline='') as stream:
        fields = ('recording', 'recording_type', 'pipeline', 'end_seconds', 'window_label', 'fall_score',
                  'fall_probability', 'unknown_reason', 'retry_attempted', 'retry_accepted')
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for r in records:
            for backend in ('baseline', 'retry'):
                for tick in r[backend]['ticks'][4:]:
                    status = tick['retry'] or {}
                    writer.writerow(dict(recording=r['id'], recording_type='fall' if r['label'] else 'ordinary',
                                         pipeline=backend, end_seconds=tick['end_seconds'], window_label=tick['label'],
                                         fall_score=tick['fall_score'], fall_probability='null',
                                         unknown_reason=tick['unknown_reason'], retry_attempted=status.get('attempted', False),
                                         retry_accepted=status.get('accepted', False)))
    write_json(args.output / 'summary.json', summary)


if __name__ == '__main__':
    main()
