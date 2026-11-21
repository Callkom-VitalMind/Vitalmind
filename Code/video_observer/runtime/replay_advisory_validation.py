"""Apply the v0.1.2 advisory to the existing frozen validation replay scores."""

import argparse
import hashlib
import json
from pathlib import Path

from advisory import AdvisoryLatch
from evaluate_same_person_crop_retry import match_events


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def replay_record(record, row, threshold, required):
    latch = AdvisoryLatch(threshold)
    advisory_ticks = []
    streak, track_number, active_track = 0, 0, None
    ticks = record['retry']['ticks']
    for tick in ticks:
        score = tick['fall_score']
        if (score is None) != (tick['unknown_reason'] is not None) or tick['fall_probability'] is not None:
            raise ValueError(f'Invalid score and quality trace: {row["id"]}')
        streak = streak + 1 if score is not None and score >= threshold else 0
        if tick['streak'] != streak or tick['alert'] != (streak == required):
            raise ValueError(f'Frozen two-score decision mismatch: {row["id"]}')
        tracking = tick['tracking']
        if tick['pose_valid'] and (tracking == 'acquired' or active_track is None):
            track_number += 1
            active_track = f'track-{track_number}'
        elif tracking in ('lost', 'untracked'):
            active_track = None
        fired = latch.observe(score, tick['end_seconds'], active_track)
        advisory_ticks.append(dict(tick, alert=fired))
    two_score = match_events(row, ticks)
    if two_score != record['retry']['event']:
        raise ValueError(f'Frozen two-score event matching changed: {row["id"]}')
    return dict(recording=row['id'], onset_seconds=row['usable_onset_seconds'],
                negative_exposure_seconds=record['negative_exposure_seconds'],
                two_score_event=two_score, immediate_warning_event=match_events(row, advisory_ticks),
                immediate_warning_seconds=[t['end_seconds'] for t in advisory_ticks if t['alert']],
                immediate_warning_initial_score=latch.warning['initial_score'] if latch.warning else None,
                immediate_warning_peak_score=latch.warning['peak_score'] if latch.warning else None,
                verified_ticks=len(ticks))


def summarize(records, key):
    events = [row[key] for row in records]
    eligible = sum(e['has_event'] for e in events)
    true = sum(e['matched'] is not None for e in events)
    false = sum(len(e['unmatched_false']) for e in events)
    duplicates = sum(len(e['duplicates']) for e in events)
    negative_false = sum(t < row['onset_seconds'] if row['onset_seconds'] is not None else True
                         for row in records for t in row[key]['unmatched_false'])
    return dict(annotated_falls=eligible, matched_true_events=true, missed_falls=eligible-true,
                unmatched_false_events=false, false_events_in_negative_exposure=negative_false,
                false_events_after_match_window=false-negative_false, duplicate_events=duplicates,
                unadjudicated_events=sum(len(e['unadjudicated']) for e in events),
                event_precision=true/(true+false+duplicates) if true+false+duplicates else None,
                event_recall=true/eligible if eligible else None,
                event_f1=2*true/(eligible+true+false+duplicates) if eligible else None,
                matched_delays_seconds=[e['delay'] for e in events if e['delay'] is not None])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('freeze', 'validation-manifest', 'traces', 'output'):
        parser.add_argument('--' + arg, type=Path, required=True)
    args = parser.parse_args()
    freeze = json.loads(args.freeze.read_text())
    if sha(args.validation_manifest) != freeze['artifacts']['validation_manifest']['sha256']:
        raise ValueError('Validation manifest hash mismatch')
    manifest = json.loads(args.validation_manifest.read_text())
    traces = json.loads(args.traces.read_text())
    originals = {r['id']: r for r in traces}
    rows = manifest['recordings']
    if (manifest['split'] != 'validation' or len(rows) != len(traces) or len(traces) != len(originals)
            or any(r['split'] != 'validation' for r in rows) or {r['id'] for r in rows} != set(originals)):
        raise ValueError('Replay inputs do not match the locked validation cohort')
    threshold = freeze['pipeline']['fall_score_threshold_inclusive']
    required = freeze['pipeline']['consecutive_scores_to_alert']
    records = []
    for row in rows:
        original = originals[row['id']]
        if (original['label'], original['subject'], original['onset_seconds']) != (
                row['label'], row['subject_key'], row['usable_onset_seconds']):
            raise ValueError(f'Locked validation labels differ from replay: {row["id"]}')
        records.append(replay_record(original, row, threshold, required))
    report = dict(cohort='locked development validation', recordings=len(records),
                  negative_exposure_seconds=sum(r['negative_exposure_seconds'] for r in records),
                  source='Existing complete per-recording frozen crop-retry inference traces',
                  validation_manifest_sha256=sha(args.validation_manifest), traces_sha256=sha(args.traces),
                  freeze_sha256=sha(args.freeze), threshold=threshold, consecutive_required=required,
                  manual_clear_protocol='Each independent recording starts unlatched. No manual clear during any recording.',
                  matching='First event in inclusive [onset,onset+2 s] matches the fall. Further events there are duplicates. Outside events are unmatched. Onset-censored events are unadjudicated.',
                  verified_ticks=sum(r['verified_ticks'] for r in records),
                  immediate_warning=summarize(records, 'immediate_warning_event'),
                  unchanged_two_score=summarize(records, 'two_score_event'), per_recording=records)
    args.output.write_text(json.dumps(report, indent=2, allow_nan=False) + '\n')


if __name__ == '__main__':
    main()
