"""Fit one staging-only causal fall head over a frozen YOLO11n-pose backbone."""

import argparse
from collections import Counter
import json
from pathlib import Path
import time

import cv2
import numpy as np
from scipy.special import expit

from compare_frozen_fall_pipelines import PoseRun, acceptance_samples
from compare_pose_backends import YoloPose
from evaluate_upfall_acceptance import score_recording, sha256
from train_causal_fall import (FEATURE_NAMES, feature_window, fit_logistic,
                               latency_summary, window_label)


CADENCE = .25
BASE_THRESHOLD = .90
JOINTS = ('nose', 'left_eye', 'right_eye', 'left_ear', 'right_ear',
          'left_shoulder', 'right_shoulder', 'left_elbow', 'right_elbow',
          'left_wrist', 'right_wrist', 'left_hip', 'right_hip', 'left_knee',
          'right_knee', 'left_ankle', 'right_ankle')
CANDIDATE_NAMES = (FEATURE_NAMES +
                   tuple(f'observed_mean_confidence_{joint}' for joint in JOINTS) +
                   tuple(f'valid_fraction_{joint}' for joint in JOINTS) +
                   tuple(f'pose_valid_lag_{lag}' for lag in range(8, -1, -1)))
# The three validation thresholds are the only settings selected after fitting.
THRESHOLDS = (.70, .80, .90)


def read_json(path):
    return json.loads(path.read_text())


def write_json(path, value):
    temporary = path.with_suffix(path.suffix + '.part')
    temporary.write_text(json.dumps(value, indent=2, allow_nan=False) + '\n')
    temporary.replace(path)


def locked_rows(package):
    hashes = read_json(package / 'readiness_audit.json')['manifest_hashes']
    seen_subjects, seen_ids, seen_media = set(), set(), set()
    subjects_by_split, rows = {}, []
    for split in ('train', 'validation', 'final_test'):
        filename = split + '.json'
        path = package / 'manifests' / filename
        if sha256(path) != hashes[filename]:
            raise ValueError(f'Locked manifest hash mismatch: {filename}')
        manifest = read_json(path)
        subjects = set(manifest['subject_keys'])
        ids = {row['id'] for row in manifest['recordings']}
        if (not manifest['frozen_before_annotation_and_fitting'] or manifest['split'] != split
                or subjects != {row['subject_key'] for row in manifest['recordings']}
                or len(ids) != len(manifest['recordings'])
                or seen_subjects & subjects or seen_ids & ids):
            raise ValueError(f'Invalid or overlapping locked split: {split}')
        seen_subjects.update(subjects)
        seen_ids.update(ids)
        subjects_by_split[split] = sorted(subjects)
        if split != 'final_test':
            for row in manifest['recordings']:
                if row['split'] != split or row['media_sha256'] in seen_media:
                    raise ValueError(f'Invalid split or duplicate media: {row["id"]}')
                seen_media.add(row['media_sha256'])
                rows.append(row)
    return rows, hashes, subjects_by_split


def pose_arrays(samples, engine):
    runner = PoseRun(engine, 'yolo')
    steps, costs = [], []
    for _, _, frame in samples:
        start = time.perf_counter()
        steps.append(runner.step(frame))
        costs.append(time.perf_counter() - start)
    return dict(timestamps_seconds=np.array([s[0] for s in samples]),
                frame_indices=np.array([s[1] for s in samples]),
                keypoints=np.stack([s['pose'] for s in steps]),
                valid=np.array([s['valid'] for s in steps]),
                tracking_state=np.array([s['tracker'] for s in steps]),
                pose_source=np.array([s['source'] for s in steps]),
                pose_wall_seconds=np.array(costs))


def recordings_for(rows, args, pose_hash):
    caches = {}
    for folder in ('train_yolo', 'selection_yolo', 'evaluation_pose_yolo'):
        path = args.upgrade / folder
        meta = read_json(path / 'summary.json')
        if (meta['backend'] != 'yolo' or meta['weights_sha256'] != pose_hash
                or meta['source_sha256'] != sha256(args.upgrade / 'compare_pose_backends.py')):
            raise ValueError(f'Unexpected pose cache provenance: {path}')
        for row in read_json(path / 'recordings.json'):
            if row['id'] in caches:
                raise ValueError(f'Duplicate cached recording: {row["id"]}')
            caches[row['id']] = (path, row)
    fresh = args.output / 'development_poses'
    fresh.mkdir(exist_ok=True)
    engine, loaded, receipts = None, [], []
    for row in rows:
        ident = row['id']
        media = Path(row['media_path'])
        if sha256(media) != row['media_sha256']:
            raise ValueError(f'Locked media hash mismatch: {ident}')
        if ident in caches:
            folder, prior_row = caches[ident]
            if (prior_row['dataset'] != row['dataset'] or prior_row['label'] != row['label']
                    or str(prior_row['subject']) != str(row['subject'])):
                raise ValueError(f'Cached metadata mismatch: {ident}')
            path = folder / f'{ident}.npz'
        else:
            path = fresh / f'{ident}.npz'
            previous = read_json(args.paired / 'acceptance_results' / f'{ident}.json')['yolo']
            if previous['media_sha256'] != row['media_sha256']:
                raise ValueError(f'Replay media provenance mismatch: {ident}')
            if not path.exists():
                if engine is None:
                    engine = YoloPose(args.upgrade / 'models/yolo11n-pose.onnx')
                _, duration, samples, failures = acceptance_samples(media, CADENCE)
                if (failures != previous['decode_failures']
                        or not np.isclose(duration, row['source_duration_seconds'])):
                    raise ValueError(f'Replay camera timeline mismatch: {ident}')
                arrays = pose_arrays(samples, engine)
                temp = path.with_suffix('.part.npz')
                np.savez_compressed(temp, **arrays)
                temp.replace(path)
                print(f'Extracted frozen pose {ident}: {len(samples)} ticks', flush=True)
        with np.load(path, allow_pickle=False) as saved:
            arrays = dict(saved)
        if ident not in caches:
            timeline = previous['timeline']
            for key, field in (('timestamps_seconds', 'time_seconds'), ('frame_indices', 'source_index'),
                               ('valid', 'valid'), ('tracking_state', 'tracker'), ('pose_source', 'source')):
                np.testing.assert_array_equal(arrays[key], [tick[field] for tick in timeline],
                                              err_msg=ident + ': ' + key)
        times = arrays['timestamps_seconds']
        if not (np.isfinite(times).all() and np.all(np.diff(times) > 0)
                and arrays['keypoints'].shape == (len(times), 17, 3)
                and len(times) == row.get('sampled_frames', len(times))
                and not np.any(arrays['valid'] & (arrays['frame_indices'] < 0))):
            raise ValueError(f'Invalid frozen pose timeline: {ident}')
        loaded.append((dict(row, sampled_frames=len(times), valid_frames=int(arrays['valid'].sum())), arrays))
        receipts.append(dict(id=ident, split=row['split'], media_sha256=row['media_sha256'],
                             poses_sha256=sha256(path), poses_from=path.parent.name, ticks=len(times)))
    write_json(args.output / 'development_pose_receipt.json', receipts)
    return loaded


def candidate_features(arrays, index):
    times = arrays['timestamps_seconds']
    if arrays['frame_indices'][index] < 0:
        return None, 'missing_current_frame'
    if not arrays['valid'][index]:
        return None, 'invalid_current_pose'
    if index < 8:
        return None, 'window_warmup'
    start = max(index - 8, np.searchsorted(times, times[index] - 2.0 - 1e-9))
    recent_tracking = arrays['tracking_state'][start:index + 1]
    time_gaps = np.flatnonzero(np.diff(times[start:index + 1]) > .5) + 1
    reacquisitions = np.flatnonzero(recent_tracking == 'acquired')
    if len(time_gaps) or len(reacquisitions):
        start += max(np.r_[0, time_gaps, reacquisitions])
    sl = slice(start, index + 1)
    valid = arrays['valid'][sl]
    if valid.sum() < 6:
        return None, ('history_since_track_reset_or_gap' if len(reacquisitions) or len(time_gaps)
                      else 'insufficient_past_pose_coverage')
    poses = arrays['keypoints'][sl]
    observed = ((arrays['frame_indices'][sl] >= 0) & (arrays['pose_source'][sl] == 'yolo_person'))
    if not observed[-1] or not observed.any():
        raise ValueError('A valid current YOLO pose must have real predicted joint confidences')
    base = feature_window(poses, times[sl], valid, arrays['tracking_state'][sl])
    if base is None:
        return None, 'insufficient_adjacent_pose_pairs'
    confidence = poses[observed, :, 2]
    # The legacy feature averages placeholder confidence on missing detections.
    # The candidate instead uses confidence only where YOLO returned a person.
    base[FEATURE_NAMES.index('mean_torso_confidence')] = confidence[:, [5, 6, 11, 12]].mean()
    joint_valid = np.isfinite(poses[observed, :, :2]).all(axis=2) & (confidence >= .30)
    observed_confidence = confidence.mean(axis=0)
    joint_valid_fraction = joint_valid.sum(axis=0) / 9
    pose_mask = np.zeros(9, dtype=bool)
    pose_mask[-len(valid):] = valid
    return np.r_[base, observed_confidence, joint_valid_fraction, pose_mask], None


def candidate_windows(recordings):
    groups = []
    for row, arrays in recordings:
        windows = []
        for index, stamp in enumerate(arrays['timestamps_seconds'][4:], start=4):
            feature, reason = candidate_features(arrays, index)
            windows.append(dict(index=index, end_seconds=float(stamp), label=window_label(row, stamp),
                                feature=feature, unknown_reason=reason))
        groups.append((row, arrays, windows))
    return groups


def fall_score(feature, head):
    if feature is None:
        return None
    return float(expit(np.r_[((feature - head['mean']) / head['std']), 1] @ head['weights']))


def candidate_timeline(windows, head, threshold, arrays):
    streak, timeline = 0, []
    for window in windows:
        score = fall_score(window['feature'], head)
        streak = streak + 1 if score is not None and score >= threshold else 0
        timeline.append(dict(end_seconds=window['end_seconds'], score=score, streak=streak,
                             unknown_reason=window['unknown_reason'],
                             pose_valid=bool(arrays['valid'][window['index']]),
                             tracking=str(arrays['tracking_state'][window['index']])))
    return timeline


def baseline_timeline(row, arrays, baseline):
    # Censored clips still have score traces. Score them using the frozen path
    # and apply the censoring only when interpreting the common event metrics.
    view = dict(row, label=row['label'] if row['usable_onset_seconds'] is not None else 0,
                activity=row.get('activity'), expected='fall' if row['label'] else 'ADL',
                processing_status='ok', label_first_to_camera_first_seconds=None,
                label_last_to_camera_last_seconds=None,
                decode_failures=int(np.sum(arrays['frame_indices'] < 0)), tag_changes=None,
                tracking_lost_frames=int(np.isin(arrays['tracking_state'], ('lost', 'timestamp_gap')).sum()))
    return score_recording(view, arrays, baseline, BASE_THRESHOLD, CADENCE)['windows']


def evaluate(groups, head, threshold, baseline=False):
    results, unknowns = [], Counter()
    for row, arrays, windows in groups:
        timeline = (baseline_timeline(row, arrays, head) if baseline else
                    candidate_timeline(windows, head, threshold, arrays))
        for tick in timeline:
            tick['fall_score'] = tick.pop('score')
            tick['fall_probability'] = None
        onset = row['usable_onset_seconds']
        alerts = [tick['end_seconds'] for tick in timeline if tick['streak'] == 2]
        event = [tick for tick in timeline if onset is not None and onset <= tick['end_seconds'] <= onset + 2]
        hits = [tick['end_seconds'] for tick in event if tick['streak'] == 2]
        negatives = row['source_duration_seconds'] if row['label'] == 0 else (
            onset - row['source_start_seconds'] if onset is not None else 0.0)
        false = alerts if row['label'] == 0 else [stamp for stamp in alerts if onset is not None and stamp < onset]
        reasons = Counter(tick['unknown_reason'] for tick in timeline if tick['unknown_reason'] is not None)
        unknowns.update(reasons)
        results.append(dict(id=row['id'], dataset=row['dataset'], subject=row['subject_key'],
                            activity=row.get('activity_description'), label=row['label'], onset_seconds=onset,
                            negative_seconds=negatives, alert_times=alerts, false_alert_times=false,
                            detected=bool(hits) if onset is not None else None,
                            delay_seconds=hits[0] - onset if hits else None,
                            event_ticks=len(event), event_scoreable=sum(t['fall_score'] is not None for t in event),
                            unknown_reasons=dict(reasons), ticks=timeline))
    falls = [r for r in results if r['onset_seconds'] is not None]
    hits = [r for r in falls if r['detected']]
    delays = [r['delay_seconds'] for r in hits]
    false = sum(len(r['false_alert_times']) for r in results)
    negatives = sum(r['negative_seconds'] for r in results)
    ticks = sum(len(r['ticks']) for r in results)
    unknown = sum(unknowns.values())
    event_ticks = sum(r['event_ticks'] for r in falls)
    return dict(recordings=len(results), annotated_falls=len(falls), detected_falls=len(hits),
                missed_falls=len(falls) - len(hits), recall=len(hits) / len(falls),
                censored_falls=[r['id'] for r in results if r['label'] == 1 and r['onset_seconds'] is None],
                misses_with_zero_scoreable_event_ticks=[r['id'] for r in falls if not r['detected'] and not r['event_scoreable']],
                event_f1=2 * len(hits) / (len(falls) + len(hits) + false),
                false_alert_episodes=false, adl_false_alert_episodes=sum(len(r['false_alert_times']) for r in results if r['label'] == 0),
                negative_seconds=negatives, adl_negative_seconds=sum(r['negative_seconds'] for r in results if r['label'] == 0),
                false_alerts_per_hour=false * 3600 / negatives,
                common_ticks=ticks, scoreable_ticks=ticks - unknown, unknown_ticks=unknown,
                unknown_fraction=unknown / ticks, unknown_reasons=dict(unknowns),
                event_ticks=event_ticks, event_scoreable_ticks=sum(r['event_scoreable'] for r in falls),
                detection_delays_seconds=delays, median_detection_delay_seconds=float(np.median(delays)) if delays else None), results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('package', 'upgrade', 'paired', 'output'):
        parser.add_argument('--' + name, type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(exist_ok=True)
    cv2.setNumThreads(1)
    rows, manifest_hashes, subjects = locked_rows(args.package)
    pose_path = args.upgrade / 'models/yolo11n-pose.onnx'
    baseline_path = args.upgrade / 'frozen_yolo/directional_fall_head.npz'
    pose_hash, baseline_hash = sha256(pose_path), sha256(baseline_path)
    if (pose_hash != '807452456b57949e18857ed71f1955b6c758dbb037e0e810867d51f188d058d9'
            or baseline_hash != 'a643010b2f1c52f3cefaab9b15dfade458d14c1a18f001b618d997a9bb2c8333'):
        raise ValueError('Frozen YOLO pipeline hashes differ from the recorded baseline')
    protocol = dict(manifest_hashes=manifest_hashes, subjects=subjects,
                    pose_sha256=pose_hash, baseline_sha256=baseline_hash,
                    source_sha256=sha256(Path(__file__)), cadence_seconds=CADENCE,
                    baseline_threshold=BASE_THRESHOLD, baseline_window_seconds=1,
                    candidate=dict(window_seconds=2, nominal_slots=9, min_valid_poses=6,
                                   min_adjacent_pairs=2, max_observed_gap_seconds=.5,
                                   enforce_current_pose_gate=True, reset_on_new_track_or_timing_gap=True,
                                   ordered_feature_names=CANDIDATE_NAMES, regularization=1.0,
                                   tested_thresholds=THRESHOLDS),
                    consecutive_required=2,
                    selection='Highest validation event F1, then fewest false episodes, then higher threshold',
                    event_matching='First alert within [onset, onset+2s]; uncensored fall misses include unknown-only events; negative exposure is ordinary recordings plus annotated pre-onset time; negative exposure includes unknown time',
                    comparison_start_tick=4, final_test_media_read=False, pose_fine_tuned=False)
    protocol_path = args.output / 'protocol.json'
    if protocol_path.exists():
        if read_json(protocol_path) != json.loads(json.dumps(protocol)):
            raise ValueError('Staging protocol differs from the predeclared configuration')
    else:
        write_json(protocol_path, protocol)
    if (args.output / 'freeze.json').exists():
        raise ValueError('A frozen result already exists in this stage')

    recordings = recordings_for(rows, args, pose_hash)
    groups = candidate_windows(recordings)
    validation = [group for group in groups if group[0]['split'] == 'validation']
    with np.load(baseline_path, allow_pickle=False) as frozen:
        assert tuple(frozen['feature_names']) == FEATURE_NAMES
        assert np.isclose(float(frozen['threshold']), BASE_THRESHOLD)
        assert np.isclose(float(frozen['window_seconds']), 1.0)
        baseline_head = {key: frozen[key] for key in ('weights', 'mean', 'std')}
    baseline_metrics, baseline_traces = evaluate(validation, baseline_head, BASE_THRESHOLD, baseline=True)
    head = fit_logistic(groups, regularization=1.0)
    validation_choices = []
    for threshold in THRESHOLDS:
        metrics, traces = evaluate(validation, head, threshold)
        validation_choices.append((threshold, metrics, traces))
    threshold, metrics, traces = max(validation_choices, key=lambda choice:
                                    (choice[1]['event_f1'], -choice[1]['false_alert_episodes'], choice[0]))
    selected = args.output / 'two_second_head.npz'
    temp = selected.with_suffix('.part.npz')
    np.savez_compressed(temp, **head, threshold=threshold, feature_names=CANDIDATE_NAMES,
                        window_seconds=2.0, cadence_seconds=CADENCE)
    temp.replace(selected)
    common = [arrays for _, arrays, _ in validation]
    summary = dict(validation_threshold_trials={str(t): m for t, m, _ in validation_choices},
                   selected_threshold=threshold, candidate=metrics, baseline=baseline_metrics,
                   fit={key: val for key, val in head.items() if np.isscalar(val)},
                   pose_valid_frames=sum(int(arrays['valid'].sum()) for arrays in common),
                   pose_total_frames=sum(len(arrays['valid']) for arrays in common),
                   train_recording_counts=dict(Counter('fall' if r['label'] else 'adl' for r in rows if r['split'] == 'train')),
                   validation_recording_counts=dict(Counter('fall' if r['label'] else 'adl' for r in rows if r['split'] == 'validation')))
    write_json(args.output / 'validation_traces.json', dict(baseline=baseline_traces, candidate=traces))
    write_json(args.output / 'summary.json', summary)
    write_json(args.output / 'freeze.json', dict(candidate_sha256=sha256(selected),
                                               protocol_sha256=sha256(protocol_path),
                                               pose_sha256=pose_hash, baseline_sha256=baseline_hash,
                                               threshold=threshold, consecutive_required=2,
                                               final_test_media_read=False))
    print(json.dumps(summary, indent=2), flush=True)


if __name__ == '__main__':
    main()
