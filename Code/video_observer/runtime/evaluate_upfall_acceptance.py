"""One-pass, no-fit evaluation of the frozen candidate on reserved UP-Fall RGB."""
import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
import statistics

import numpy as np
from scipy.special import expit

from train_causal_fall import FEATURE_NAMES, feature_window


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def ratio(a, b):
    return a / b if b else None


def score_recording(row, arrays, head, threshold, cadence):
    times = arrays["timestamps_seconds"]
    valid = arrays["valid"]
    indices = arrays["frame_indices"]
    poses = arrays["keypoints"]
    tracking = arrays["tracking_state"]
    assert len(times) == len(valid) == len(indices) == len(poses) == len(tracking)
    assert np.all(np.diff(times) > 0)
    assert np.isclose(cadence, 0.25)
    windows = []
    streak = 0
    alerts = []
    for index in range(4, len(times)):
        reason = None
        if indices[index] < 0:
            reason = "missing_current_frame"
        elif not valid[index]:
            reason = "invalid_current_pose"
        else:
            sl = slice(index - 4, index + 1)
            feature = feature_window(poses[sl], times[sl], valid[sl], tracking[sl])
            if feature is None:
                reason = "insufficient_past_pose_coverage"
        if reason is not None:
            score = None
            streak = 0
        else:
            score = float(expit(np.r_[((feature - head["mean"]) / head["std"]), 1] @ head["weights"]))
            streak = streak + 1 if score >= threshold else 0
            if streak == 2:
                alerts.append(float(times[index]))
        windows.append(dict(end_seconds=float(times[index]), score=score,
                            unknown_reason=reason, pose_valid=bool(valid[index]),
                            tracking=str(tracking[index]), streak=streak))
    onset = row["usable_onset_seconds"]
    if row["label"] == 1:
        false_alerts = [t for t in alerts if t < onset]
        matches = [t for t in alerts if onset <= t <= onset + 2]
        detected = bool(matches)
        delay = min(matches) - onset if matches else None
        exposure = onset - row["source_start_seconds"]
    else:
        false_alerts = alerts
        detected, delay = None, None
        exposure = row["source_duration_seconds"]
    return dict(id=row["id"], subject=row["subject"], activity=row["activity"],
                expected=row["expected"], processing_status=row["processing_status"],
                fall_detected=detected, detection_delay_seconds=delay,
                false_alert_times_seconds=false_alerts, all_alert_times_seconds=alerts,
                negative_exposure_seconds=exposure,
                sampled_frames=row["sampled_frames"], valid_pose_frames=row["valid_frames"],
                total_windows=len(windows), scoreable_windows=sum(w["score"] is not None for w in windows),
                unknown_windows=sum(w["score"] is None for w in windows),
                unknown_reasons={reason: sum(w["unknown_reason"] == reason for w in windows)
                                 for reason in ("missing_current_frame", "invalid_current_pose",
                                                "insufficient_past_pose_coverage")},
                onset_seconds=onset, source_duration_seconds=row["source_duration_seconds"],
                label_first_to_camera_first_seconds=row["label_first_to_camera_first_seconds"],
                label_last_to_camera_last_seconds=row["label_last_to_camera_last_seconds"],
                decode_failures=row["decode_failures"], tracking_lost_frames=row["tracking_lost_frames"],
                tag_changes=row["tag_changes"], media_sha256=row["media_sha256"],
                windows=windows)


def aggregate(results):
    falls = [r for r in results if r["expected"] == "fall"]
    adls = [r for r in results if r["expected"] == "ADL"]
    processed = [r for r in results if r["processing_status"] == "ok"]
    media_unavailable = [r for r in results if r["processing_status"] == "media_unavailable"]
    processing_failed = [r for r in results if r["processing_status"] == "processing_failed"]
    complete_observation = not media_unavailable and not processing_failed
    falls_with_media = [r for r in falls if r["processing_status"] != "media_unavailable"]
    detected = [r for r in falls if r["fall_detected"]]
    false_episodes = sum(len(r["false_alert_times_seconds"]) for r in processed)
    negative_seconds = sum(r["negative_exposure_seconds"] for r in processed)
    scoreable = sum(r["scoreable_windows"] for r in processed)
    windows = sum(r["total_windows"] for r in processed)
    valid = sum(r["valid_pose_frames"] for r in processed)
    poses = sum(r["sampled_frames"] for r in processed)
    delays = [r["detection_delay_seconds"] for r in detected]
    return dict(reserved_recordings=len(results), fall_recordings=len(falls),
                adl_recordings=len(adls), processed_recordings=len(processed),
                media_unavailable=[r["id"] for r in media_unavailable],
                processing_failures=[r["id"] for r in processing_failed],
                complete_reserved_media=not media_unavailable,
                falls_detected_on_available_media=len(detected),
                falls_missed_including_processing_failures_on_available_media=len(falls_with_media)-len(detected),
                fall_recordings_without_media=sum(r["expected"] == "fall" for r in media_unavailable),
                complete_set_fall_recall=ratio(len(detected), len(falls)) if not media_unavailable else None,
                partial_available_media_fall_recall=ratio(len(detected), len(falls_with_media)),
                adl_recordings_without_alert=sum(r["processing_status"] == "ok" and
                                                not r["false_alert_times_seconds"] for r in adls),
                adl_recordings_with_false_alert=sum(r["processing_status"] == "ok" and
                                               bool(r["false_alert_times_seconds"]) for r in adls),
                observed_media_false_alert_episodes=false_episodes,
                observed_media_negative_exposure_seconds=negative_seconds,
                observed_media_false_alerts_per_hour=ratio(false_episodes * 3600, negative_seconds),
                complete_set_false_alerts_per_hour=(ratio(false_episodes * 3600, negative_seconds)
                                                    if complete_observation else None),
                observed_media_alert_precision=ratio(len(detected), len(detected) + false_episodes),
                valid_pose_frames=valid, sampled_frames=poses, pose_coverage=ratio(valid, poses),
                scoreable_windows=scoreable, total_windows=windows,
                unknown_windows=windows-scoreable, scoreable_coverage=ratio(scoreable, windows),
                complete_set_scoreable_coverage=ratio(scoreable, windows) if complete_observation else None,
                all_unknown_recordings=[r["id"] for r in processed if r["scoreable_windows"] == 0],
                detection_delays_seconds=delays,
                median_detection_delay_seconds=statistics.median(delays) if delays else None)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--acceptance", type=Path, required=True)
    parser.add_argument("--poses", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--allow-smoke", action="store_true", help="Only for adapter check, never final results")
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Output must be new")
    freeze = json.loads((args.acceptance / "frozen/freeze.json").read_text())
    frozen = args.acceptance / "frozen"
    if sha256(frozen / "directional_fall_head.npz") != freeze["directional_fall_head_sha256"]:
        raise ValueError("Frozen head differs")
    if sha256(frozen / "train_causal_fall.py") != freeze["train_causal_fall_source_sha256"]:
        raise ValueError("Frozen features differ")
    protocol = json.loads((args.poses / "protocol.json").read_text())
    if protocol["cadence_seconds"] != .25 or protocol["selected_config_sha256"] != freeze["selected_config_sha256"]:
        raise ValueError("Frozen pose protocol differs")
    if protocol["smoke_limit"] is not None and not args.allow_smoke:
        raise ValueError("Cannot report a smoke subset as complete acceptance")
    rows = json.loads((args.poses / "recordings.json").read_text())
    if not args.allow_smoke and len(rows) != 55:
        raise ValueError("Incomplete reserved acceptance set")
    with np.load(frozen / "directional_fall_head.npz", allow_pickle=False) as saved:
        if tuple(saved["feature_names"].tolist()) != FEATURE_NAMES or float(saved["window_seconds"]) != 1.0:
            raise ValueError("Frozen feature schema/window mismatch")
        threshold = float(saved["threshold"])
        head = {name: saved[name].copy() for name in ("mean", "std", "weights")}
    if not math.isclose(threshold, freeze["protocol"]["score_threshold"], abs_tol=1e-12):
        raise ValueError("Frozen alert threshold differs")
    results = []
    for row in rows:
        if row["processing_status"] != "ok":
            results.append(dict(id=row["id"], subject=row["subject"], activity=row["activity"],
                                expected=row["expected"], processing_status=row["processing_status"],
                                processing_error=row["processing_error"],
                                fall_detected=(False if row["label"] and row["processing_status"] == "processing_failed"
                                               else None),
                                detection_delay_seconds=None, false_alert_times_seconds=[], all_alert_times_seconds=[],
                                negative_exposure_seconds=None, sampled_frames=0, valid_pose_frames=0,
                                total_windows=0, scoreable_windows=0, unknown_windows=0,
                                onset_seconds=None, source_duration_seconds=None, windows=[]))
            continue
        with np.load(args.poses / (row["id"] + ".npz"), allow_pickle=False) as saved:
            arrays = {name: saved[name].copy() for name in saved.files}
        results.append(score_recording(row, arrays, head, threshold, protocol["cadence_seconds"]))
    summary = aggregate(results)
    args.output.mkdir(parents=True)
    (args.output / "summary.json").write_text(json.dumps(dict(
        state=("smoke_only" if args.allow_smoke else
               "blocked_incomplete_reserved_media" if not summary["complete_reserved_media"] else
               "independent_acceptance_with_processing_failures" if summary["processing_failures"] else
               "independent_reserved_acceptance"),
        frozen_sha256=freeze["directional_fall_head_sha256"],
        selected_config_sha256=freeze["selected_config_sha256"],
        alert_rule="two consecutive scores >= 0.90; missing or invalid current pose unknown",
        annotation_onset="first activity Tag matching the fall type in publisher labels.zip",
        metrics=summary), indent=2))
    with (args.output / "per_recording.csv").open("w", newline="") as stream:
        fields = ("id", "subject", "activity", "expected", "processing_status", "processing_error",
                  "fall_detected", "detection_delay_seconds", "false_alert_times_seconds",
                  "all_alert_times_seconds", "negative_exposure_seconds", "sampled_frames",
                  "valid_pose_frames", "total_windows", "scoreable_windows", "unknown_windows",
                  "onset_seconds", "source_duration_seconds", "label_first_to_camera_first_seconds",
                  "label_last_to_camera_last_seconds", "decode_failures", "tracking_lost_frames",
                  "unknown_reasons", "media_sha256")
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for row in results:
            writer.writerow({name: json.dumps(row[name]) if isinstance(row.get(name), (list, dict)) else row.get(name)
                             for name in fields})
    with (args.output / "per_window.jsonl").open("w") as stream:
        for row in results:
            for window in row["windows"]:
                stream.write(json.dumps(dict(id=row["id"], **window)) + "\n")
    print(json.dumps(summary, indent=2), flush=True)


if __name__ == "__main__":
    main()
