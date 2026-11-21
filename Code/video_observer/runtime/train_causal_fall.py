"""Staging-only past-window fall classifier with annotated event evaluation.

Uses chronological frozen crop-pose caches. No live alarms or deployment writes.
"""
import argparse
import json
import math
import time
from collections import Counter
from pathlib import Path

import numpy as np
from scipy.optimize import minimize
from scipy.special import expit

GEOMETRY = ("hip_y", "shoulder_y", "width_height", "torso_tilt", "pose_height")
FEATURE_NAMES = (tuple("end_" + name for name in GEOMETRY) +
                 tuple("median_" + name for name in GEOMETRY) +
                 tuple("net_velocity_" + name for name in GEOMETRY) +
                 tuple(f"velocity_q{quantile}_{name}" for quantile in (10, 50, 90) for name in GEOMETRY) +
                 ("valid_fraction", "mean_torso_confidence", "min_valid_torso_confidence",
                  "tracking_failure_fraction", "max_sample_gap_seconds", "last_valid_age_seconds"))
NET_HIP_VELOCITY = FEATURE_NAMES.index("net_velocity_hip_y")


def geometry(pose):
    good = pose[:, 2] >= .3
    shoulder = pose[[5, 6], :2].mean(axis=0)
    hip = pose[[11, 12], :2].mean(axis=0)
    height, width = np.ptp(pose[good, :2], axis=0)
    dy, dx = hip - shoulder
    return np.array((hip[0], shoulder[0], width / max(height, .01),
                     np.arctan2(dx, dy) / np.pi, height), dtype=float)


def feature_window(poses, times, valid, tracking):
    """Return None when a past-only window has insufficient observed poses."""
    n = len(times)
    if n < 4 or valid.sum() < max(3, math.ceil(.6 * n)):
        return None
    adjacent = valid[1:] & valid[:-1]
    delta_t = np.diff(times)
    adjacent &= (delta_t > 0) & (delta_t <= .5)
    if adjacent.sum() < 2:
        return None
    geom = np.array([geometry(poses[i]) for i in np.flatnonzero(valid)])
    valid_times = times[valid]
    # Adjacent pairs only: no interpolation or velocity across tracking gaps.
    all_geom = np.zeros((n, len(GEOMETRY)))
    all_geom[valid] = geom
    velocity = np.diff(all_geom, axis=0)[adjacent] / delta_t[adjacent, None]
    # Integrate observed adjacent motion only. A track gap contributes no
    # inferred displacement; its duration and loss state remain quality inputs.
    observed_dt = delta_t[adjacent]
    net = np.sum(velocity * observed_dt[:, None], axis=0) / observed_dt.sum()
    conf = poses[:, [5, 6, 11, 12], 2]
    failures = np.isin(tracking, ("lost", "temporarily_lost", "timestamp_gap", "untracked"))
    quality = np.array((float(valid.mean()), float(conf.mean()),
                        float(conf[valid].min()), float(failures.mean()),
                        float(delta_t.max()), float(times[-1] - valid_times[-1])))
    features = np.r_[geom[-1], np.median(geom, axis=0), net,
                     np.quantile(velocity, (.1, .5, .9), axis=0).ravel(), quality]
    assert len(features) == len(FEATURE_NAMES) and np.isfinite(features).all()
    return features


def window_label(record, end_time):
    if record["label"] == 0:
        return "negative"
    onset = record.get("usable_onset_seconds")
    if onset is None:
        return "unlabelled_onset"
    if end_time < onset - .05:
        return "negative"
    active_end = onset + 1.0
    if record["dataset"] == "URFD":
        active_end = min(active_end, record["lying_start_seconds"])
    if onset + .25 <= end_time <= active_end:
        return "positive"
    return "ambiguous_transition_or_postfall"


def load_recordings(folder):
    protocol = json.loads((folder / "protocol.json").read_text())
    rows = json.loads((folder / "recordings.json").read_text())
    recordings = []
    for row in rows:
        with np.load(folder / (row["id"] + ".npz"), allow_pickle=False) as data:
            arrays = {name: data[name].copy() for name in data.files}
        recordings.append((row, arrays))
    return protocol, recordings


def build_windows(recordings, length_seconds, cadence_seconds):
    count = round(length_seconds / cadence_seconds) + 1
    results = []
    for row, arrays in recordings:
        times = arrays["timestamps_seconds"]
        windows = []
        for index in range(count - 1, len(times)):
            sl = slice(index - count + 1, index + 1)
            start = time.perf_counter()
            features = feature_window(arrays["keypoints"][sl], times[sl],
                                      arrays["valid"][sl], arrays["tracking_state"][sl])
            cost = time.perf_counter() - start
            windows.append(dict(index=index, end_seconds=float(times[index]),
                                label=window_label(row, float(times[index])),
                                feature=features, feature_seconds=cost))
        results.append((row, arrays, windows))
    return results


def fit_logistic(windows, regularization):
    selected = [(row["id"], 1 if window["label"] == "positive" else 0, window["feature"])
                for row, _, group in windows if row["split"] == "train"
                for window in group if window["feature"] is not None and
                window["label"] in ("negative", "positive")]
    x = np.asarray([item[2] for item in selected])
    y = np.asarray([item[1] for item in selected])
    if len(set(y)) != 2:
        raise ValueError("No trainable windows in both classes")
    mean = x.mean(axis=0)
    std = np.maximum(x.std(axis=0), 1e-4)
    design = np.column_stack(((x - mean) / std, np.ones(len(x))))
    counts = Counter((ident, label) for ident, label, _ in selected)
    weights = np.asarray([1 / counts[(ident, label)] for ident, label, _ in selected])
    for label in (0, 1):
        weights[y == label] *= .5 / weights[y == label].sum()
    weights *= len(weights)

    def objective(params):
        z = design @ params
        loss = np.mean(weights * (np.logaddexp(0, z) - y * z))
        grad = design.T @ (weights * (expit(z) - y)) / len(y)
        loss += .5 * regularization * np.dot(params[:-1], params[:-1])
        grad[:-1] += regularization * params[:-1]
        return loss, grad

    fit = minimize(objective, np.zeros(design.shape[1]), jac=True,
                   method="L-BFGS-B", options={"maxiter": 500})
    if not fit.success:
        raise RuntimeError("Logistic fit failed: " + fit.message)
    return dict(weights=fit.x, mean=mean, std=std,
                train_windows=len(y), positive_train_windows=int(y.sum()),
                negative_train_windows=int(len(y) - y.sum()),
                training_recordings=len({ident for ident, _, _ in selected}))


def score_group(row, arrays, windows, model, threshold, measure_latency=False):
    scores = []
    costs = []
    for window in windows:
        if window["feature"] is None:
            scores.append(None)
            costs.append(window["feature_seconds"])
            continue
        start = time.perf_counter()
        x = (window["feature"] - model["mean"]) / model["std"]
        score = float(expit(np.r_[x, 1] @ model["weights"]))
        costs.append(window["feature_seconds"] + time.perf_counter() - start)
        scores.append(score)
    # Two consecutive scored windows above threshold, with a fresh streak
    # required before another episode. Unknown windows reset the streak.
    streak = 0
    alerts = []
    for window, score in zip(windows, scores):
        streak = streak + 1 if score is not None and score >= threshold else 0
        if streak == 2:
            alerts.append(window["end_seconds"])
    onset = row.get("usable_onset_seconds")
    if row["label"] == 0:
        false = alerts
        detected, delay = False, None
        exposure = row["source_duration_seconds"]
    elif onset is None:
        false = []
        detected, delay = None, None
        exposure = 0.0
    else:
        false = [t for t in alerts if t < onset]
        event = [t for t in alerts if onset <= t <= onset + 2.0]
        detected = bool(event)
        delay = min(event) - onset if event else None
        exposure = max(0.0, onset - row["source_start_seconds"])
    result = dict(id=row["id"], dataset=row["dataset"], split=row["split"],
                  label=row["label"], subject=row.get("subject"),
                  onset_seconds=onset, pose_frames=row["sampled_frames"],
                  valid_pose_frames=row["valid_frames"], scoreable_windows=sum(s is not None for s in scores),
                  total_windows=len(windows), unknown_windows=sum(s is None for s in scores),
                  alert_times_seconds=alerts, false_alert_times_seconds=false,
                  event_detected=detected, event_delay_seconds=delay,
                  negative_exposure_seconds=exposure)
    if measure_latency:
        result["scores"] = [dict(end_seconds=w["end_seconds"], score=s, label=w["label"])
                            for w, s in zip(windows, scores)]
    return result, costs


def evaluate(windows, model, threshold, measure_latency=False):
    results, costs, pose_costs = [], [], []
    for row, arrays, group in windows:
        result, group_costs = score_group(row, arrays, group, model, threshold, measure_latency)
        results.append(result)
        costs.extend(group_costs)
        pose_costs.extend(arrays["pose_wall_seconds"][arrays["frame_indices"] >= 0].tolist())
    eligible_falls = [r for r in results if r["label"] == 1 and r["event_detected"] is not None]
    detected = sum(r["event_detected"] for r in eligible_falls)
    false_alerts = sum(len(r["false_alert_times_seconds"]) for r in results)
    exposure = sum(r["negative_exposure_seconds"] for r in results)
    delays = [r["event_delay_seconds"] for r in eligible_falls if r["event_detected"]]
    scoreable = sum(r["scoreable_windows"] for r in results)
    all_windows = sum(r["total_windows"] for r in results)
    metric = dict(recordings=len(results), annotated_falls=len(eligible_falls),
                  left_censored_falls=sum(r["label"] == 1 and r["event_detected"] is None for r in results),
                  detected_falls=detected, missed_falls=len(eligible_falls) - detected,
                  fall_recall=detected / len(eligible_falls) if eligible_falls else None,
                  false_alert_episodes=false_alerts,
                  alert_precision=detected / (detected + false_alerts) if detected + false_alerts else None,
                  negative_exposure_seconds=exposure,
                  false_alerts_per_hour=false_alerts * 3600 / exposure if exposure > 0 else None,
                  scoreable_windows=scoreable, total_windows=all_windows,
                  window_coverage=scoreable / all_windows if all_windows else None,
                  recordings_with_scoreable_window=sum(r["scoreable_windows"] > 0 for r in results),
                  valid_pose_frames=sum(r["valid_pose_frames"] for r in results),
                  total_pose_frames=sum(r["pose_frames"] for r in results),
                  detected_event_delay_seconds=delays)
    if measure_latency:
        metric["pose_processing_ms"] = latency_summary(pose_costs)
        metric["feature_and_score_ms"] = latency_summary(costs)
    return metric, results


def latency_summary(values):
    return dict(median=float(np.median(values) * 1000), p95=float(np.quantile(values, .95) * 1000),
                samples=len(values)) if values else None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phase", choices=("fit", "evaluate"), required=True)
    parser.add_argument("--poses", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--model", type=Path)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Output must be new")
    protocol, recordings = load_recordings(args.poses)
    if args.phase == "fit":
        if set(protocol["splits"]) != {"train", "validation"}:
            raise ValueError("Fit requires only train and validation recordings")
        candidates = []
        for length in (1.0, 1.5):
            windows = build_windows(recordings, length, protocol["cadence_seconds"])
            validation = [item for item in windows if item[0]["split"] == "validation"]
            for regularization in (.1, 1.0, 10.0):
                model = fit_logistic(windows, regularization)
                for threshold in np.arange(.2, .91, .05):
                    metric, _ = evaluate(validation, model, float(threshold))
                    f1 = 2 * metric["detected_falls"] / max(1, 2 * metric["detected_falls"] +
                                                            metric["missed_falls"] + metric["false_alert_episodes"])
                    rank = (f1, metric["fall_recall"], -metric["false_alert_episodes"],
                            float(threshold), -regularization)
                    candidates.append((rank, length, regularization, float(threshold), model, metric))
        best = max(candidates, key=lambda candidate: candidate[0])
        _, length, regularization, threshold, model, validation_metric = best
        windows = build_windows(recordings, length, protocol["cadence_seconds"])
        train_metric, train_results = evaluate([w for w in windows if w[0]["split"] == "train"],
                                               model, threshold)
        validation_metric, val_results = evaluate([w for w in windows if w[0]["split"] == "validation"],
                                                  model, threshold)
        args.output.mkdir(parents=True)
        np.savez(args.output / "directional_fall_head.npz", weights=model["weights"],
                 mean=model["mean"], std=model["std"], threshold=threshold,
                 window_seconds=length, regularization=regularization,
                 feature_names=np.asarray(FEATURE_NAMES),
                 preprocessing_sha256=np.asarray(protocol["selected_preprocessing_sha256"]),
                 selected_config_sha256=np.asarray(protocol["selected_config_sha256"]))
        report = dict(state="staging_only_not_live", selected_window_seconds=length,
                      selected_regularization=regularization, selected_threshold=threshold,
                      selection="validation event F1, then recall, false episodes, threshold; all settings prelisted",
                      training_windows=model["train_windows"],
                      positive_training_windows=model["positive_train_windows"],
                      negative_training_windows=model["negative_train_windows"],
                      train=train_metric, validation=validation_metric,
                      candidates=[dict(window_seconds=c[1], regularization=c[2], threshold=c[3],
                                       validation=c[5]) for c in candidates])
        (args.output / "fit_report.json").write_text(json.dumps(report, indent=2))
        (args.output / "development_predictions.json").write_text(json.dumps(train_results + val_results, indent=2))
        print(json.dumps({k: report[k] for k in ("selected_window_seconds", "selected_regularization",
                                                "selected_threshold", "train", "validation")}, indent=2))
    else:
        if set(protocol["splits"]) != {"test"} or args.model is None:
            raise ValueError("Evaluation requires only test recordings and a frozen model")
        with np.load(args.model, allow_pickle=False) as saved:
            if str(saved["preprocessing_sha256"]) != protocol["selected_preprocessing_sha256"]:
                raise ValueError("Preprocessing hash mismatch")
            if str(saved["selected_config_sha256"]) != protocol["selected_config_sha256"]:
                raise ValueError("Selected config hash mismatch")
            if tuple(saved["feature_names"].tolist()) != FEATURE_NAMES:
                raise ValueError("Feature schema mismatch")
            model = dict(weights=saved["weights"], mean=saved["mean"], std=saved["std"])
            threshold = float(saved["threshold"])
            length = float(saved["window_seconds"])
        windows = build_windows(recordings, length, protocol["cadence_seconds"])
        metric, results = evaluate(windows, model, threshold, measure_latency=True)
        args.output.mkdir(parents=True)
        (args.output / "test_report.json").write_text(json.dumps(dict(
            state="staging_only_exposed_development_clips", window_seconds=length,
            threshold=threshold, metrics=metric), indent=2))
        (args.output / "test_predictions.json").write_text(json.dumps(results, indent=2))
        print(json.dumps(metric, indent=2))


if __name__ == "__main__":
    main()
