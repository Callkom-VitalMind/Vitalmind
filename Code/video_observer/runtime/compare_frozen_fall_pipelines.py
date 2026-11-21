"""Replay the frozen paired pipelines and render synchronized evidence."""
import argparse
from collections import Counter
import json
from pathlib import Path
import textwrap
from zipfile import ZipFile

import cv2
import numpy as np

from compare_pose_backends import YoloPose, input_frames, load_json, save_json
from evaluate_upfall_acceptance import aggregate, score_recording
from extract_upfall_acceptance import camera_frames, publisher_labels, sha256
from pose_coverage_experiment import CORE, MoveNet, analyze_frame, frame_reason, render_overlay, valid_pose
from retry_paired_acceptance_media import reserved_rows
from train_causal_fall import FEATURE_NAMES


BACKENDS = ("lightning", "yolo")
DEV_FALLS = ("4_1_01", "4_1_02", "4_1_03", "4_1_04")
JOINTS = ("left shoulder", "right shoulder", "left hip", "right hip")


def load_models(baseline, upgrade, protocol):
    prior = baseline / "acceptance_upfall_20261121/frozen"
    light = load_json(prior / "freeze.json")
    yolo = load_json(upgrade / "frozen_yolo/freeze.json")
    model_paths = (prior / "movenet_lightning_int8.tflite", upgrade / "models/yolo11n-pose.onnx")
    head_paths = (prior / "directional_fall_head.npz", upgrade / "frozen_yolo/directional_fall_head.npz")
    checks = {
        model_paths[0]: light["movenet_lightning_sha256"],
        head_paths[0]: light["directional_fall_head_sha256"],
        prior / "pose_coverage_experiment.py": light["selected_preprocessing_source_sha256"],
        prior / "train_causal_fall.py": light["train_causal_fall_source_sha256"],
        prior / "selected_config.json": light["selected_config_sha256"],
        model_paths[1]: yolo["weights_sha256"],
        head_paths[1]: yolo["head_sha256"],
        upgrade / "compare_pose_backends.py": yolo["source_sha256"],
        upgrade / "fit_pose_upgrade_head.py": yolo["head_source_sha256"],
        upgrade / "protocol.json": yolo["protocol_sha256"],
    }
    for path, expected in checks.items():
        if sha256(path) != expected:
            raise ValueError(f"Frozen artifact mismatch: {path}")
    assert float(load_json(prior / "selected_config.json")["crop_scale"]) == 2.0
    heads = {}
    for key, path in zip(BACKENDS, head_paths):
        with np.load(path, allow_pickle=False) as model:
            assert tuple(model["feature_names"]) == FEATURE_NAMES
            assert float(model["window_seconds"]) == protocol["window_seconds"]
            assert np.isclose(float(model["threshold"]), protocol["thresholds"][key], rtol=0, atol=1e-12)
            heads[key] = ({k: model[k].copy() for k in ("weights", "mean", "std")}, float(model["threshold"]))
    return (MoveNet(model_paths[0]), YoloPose(model_paths[1])), heads, checks


class PoseRun:
    def __init__(self, engine, backend):
        self.engine, self.backend = engine, backend
        self.previous_gray = None
        self.box, self.misses = None, 3

    def step(self, image):
        had_track = self.box is not None
        crop = None
        if image is None:
            selected = np.zeros((17, 3), np.float32)
            tracker, source = "timestamp_gap", "none"
            self.misses += 1
            if self.misses >= 3:
                self.previous_gray, self.box = None, None
        elif self.backend == "lightning":
            result = analyze_frame(image, self.previous_gray, self.box, self.misses, self.engine, 2.0)
            self.previous_gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
            self.box, self.misses = result["track_box"], result["track_misses"]
            selected, tracker, source, crop = (
                result["selected"], result["tracking"], result["source"], result["box"])
        else:
            selected, self.box, self.misses, tracker, source, crop = self.engine.infer(image, self.box, self.misses)
        pose = selected.astype(np.float32)
        change = "track_expired" if had_track and self.box is None else (
            "track_seeded" if not had_track and self.box is not None else None)
        reason = ("missing_frame" if image is None else
                  "no_output_pose" if source == "no_detection" else frame_reason(pose))
        return dict(pose=pose, valid=valid_pose(pose), tracker=tracker, source=source, crop=crop,
                    track_change=change, reason=reason,
                    failed_joints=[name for name, idx in zip(JOINTS, CORE) if pose[idx, 2] < .3]
                    if image is not None and source != "no_detection" else [])


def score_clip(row, samples, traces, heads):
    times = np.asarray([sample[0] for sample in samples], float)
    indices = np.asarray([sample[1] for sample in samples], int)
    all_results = {}
    for backend in BACKENDS:
        steps = traces[backend]
        arrays = dict(timestamps_seconds=times, frame_indices=indices,
                      keypoints=np.asarray([step["pose"] for step in steps]),
                      valid=np.asarray([step["valid"] for step in steps], bool),
                      tracking_state=np.asarray([step["tracker"] for step in steps]))
        head, threshold = heads[backend]
        result = score_recording(dict(row, valid_frames=int(arrays["valid"].sum()),
                                      sampled_frames=len(samples)), arrays, head, threshold, .25)
        timeline = []
        previous_streak = 0
        for i, step in enumerate(steps):
            shown = {key: value for key, value in step.items() if key != "pose"}
            until = slice(max(0, i-4), i+1)
            valids = arrays["valid"][until]
            gaps = np.diff(times[until])
            shown.update(time_seconds=float(times[i]), source_index=int(indices[i]),
                         history_valid=int(valids.sum()), history_slots=len(valids),
                         history_pairs=int((valids[:-1] & valids[1:] & (gaps <= .5) & (gaps > 0)).sum()))
            score = result["windows"][i-4] if i >= 4 else dict(
                score=None, streak=0, unknown_reason="window_warmup")
            shown.update(score=score["score"], streak=score["streak"], unknown_reason=score["unknown_reason"])
            shown["decision"] = ("alert" if score["streak"] == 2 else
                                 "above_threshold" if score["streak"] else
                                 "unknown" if score["score"] is None else "below_threshold")
            shown["streak_reset"] = ("unknown" if score["score"] is None else "below_threshold"
                                     ) if previous_streak and not score["streak"] else None
            previous_streak = score["streak"]
            timeline.append(shown)
        result["timeline"] = timeline
        all_results[backend] = result
    return all_results


def panel(image, step, info, name):
    canvas = render_overlay(image, step["pose"], name, step["crop"])
    canvas = cv2.resize(canvas, (520, 325))
    canvas = cv2.copyMakeBorder(canvas, 0, 100, 0, 0, cv2.BORDER_CONSTANT)
    score = "unknown" if info["score"] is None else f"{info['score']:.5f}"
    lines = [
        f"Score {score} | streak {info['streak']} | {info['decision']}",
        f"Track {info['tracker']} | {info['track_change'] or 'no track reset'}",
        f"History {info['history_valid']}/{info['history_slots']} valid | {info['history_pairs']} adjacent valid pairs",
        f"Window: {info['unknown_reason'] or 'scoreable'}"
        + (f" | streak reset: {info['streak_reset']}" if info["streak_reset"] else ""),
    ]
    pose = f"Pose: {info['reason'] or 'passes gate'}"
    if info["failed_joints"]:
        pose += " (" + ", ".join(info["failed_joints"]) + ")"
    lines.extend(textwrap.wrap(pose, 75))
    for i, line in enumerate(lines):
        rgb = (75, 230, 75) if i == 0 and info["decision"] == "alert" else (240, 240, 240)
        cv2.putText(canvas, line, (8, 339+15*i), cv2.FONT_HERSHEY_SIMPLEX, .43, rgb, 1, cv2.LINE_AA)
    return canvas


def save_panels(folder, samples, traces, results, onset):
    folder.mkdir()
    for i, (stamp, _, image) in enumerate(samples):
        if image is None:
            image = np.zeros((480, 640, 3), np.uint8)
        panels = [
            panel(image, traces[backend][i], results[backend]["timeline"][i], name)
            for backend, name in zip(BACKENDS, ("Lightning + frozen head", "YOLO + frozen head"))
        ]
        display = cv2.copyMakeBorder(cv2.hconcat(panels), 33, 0, 0, 0, cv2.BORDER_CONSTANT)
        tag = "event interval" if onset <= stamp <= onset + 2 else "pre-onset" if stamp < onset else "post-event"
        title = f"{folder.name} | frame {stamp:.3f} s | publisher onset {onset:.3f} s | {stamp-onset:+.3f} s | {tag}"
        cv2.putText(display, title, (8, 21), cv2.FONT_HERSHEY_SIMPLEX, .52, (240, 240, 240), 1, cv2.LINE_AA)
        if not cv2.imwrite(str(folder / f"tick_{i:03d}.jpg"), display):
            raise RuntimeError(f"Could not write timeline {folder}")


def run_clip(row, samples, engines, heads):
    tracks = {backend: PoseRun(engine, backend) for backend, engine in zip(BACKENDS, engines)}
    traces = {backend: [track.step(frame) for _, _, frame in samples] for backend, track in tracks.items()}
    return traces, score_clip(row, samples, traces, heads)


def develop(args, engines, heads):
    cache = args.baseline / "pose_test"
    rows = {row["id"]: row for row in load_json(cache / "recordings.json") if row["id"] in DEV_FALLS}
    old = {backend: {r["id"]: r for r in load_json(args.upgrade / f"end_to_end_{backend}/predictions.json")}
           for backend in BACKENDS}
    args.output.mkdir()
    for ident in DEV_FALLS:
        row = rows[ident]
        with np.load(cache / f"{ident}.npz", allow_pickle=False) as frozen:
            indices, times = frozen["frame_indices"], frozen["timestamps_seconds"]
        images = dict(input_frames(args.project, None, row, indices))
        assert set(images) == {int(i) for i in indices if i >= 0}
        samples = [(float(stamp), int(i), images[int(i)] if i >= 0 else None)
                   for stamp, i in zip(times, indices)]
        metadata = dict(row, activity=None, expected="fall", processing_status="ok",
                        label_first_to_camera_first_seconds=None, label_last_to_camera_last_seconds=None,
                        decode_failures=0, tag_changes=[])
        traces, results = run_clip(metadata, samples, engines, heads)
        for backend in BACKENDS:
            with np.load(args.upgrade / f"evaluation_pose_{backend}/{ident}.npz", allow_pickle=False) as saved:
                np.testing.assert_array_equal([s["pose"] for s in traces[backend]], saved["keypoints"])
                np.testing.assert_array_equal([s["tracker"] for s in traces[backend]], saved["tracking_state"])
            result, earlier = results[backend], old[backend][ident]
            assert result["all_alert_times_seconds"] == earlier["alert_times_seconds"]
            assert result["fall_detected"] == earlier["event_detected"]
            assert len(result["windows"]) == len(earlier["scores"])
            for a, b in zip(result["windows"], earlier["scores"]):
                assert a["end_seconds"] == b["end_seconds"]
                assert a["score"] == b["score"] or (
                    a["score"] is not None and b["score"] is not None and
                    np.isclose(a["score"], b["score"], rtol=0, atol=1e-12))
        save_panels(args.output / ident, samples, traces, results, row["usable_onset_seconds"])
        save_json(args.output / f"{ident}.json", results)
        print(f"{ident}: {len(samples)} matched frames; cached poses, scores and alerts verified", flush=True)


def acceptance_samples(path, cadence):
    samples = []
    failed = 0
    with ZipFile(path) as archive:
        frames = camera_frames(archive)
        start = frames[0][0]
        duration = (frames[-1][0] - start).total_seconds()
        target = 0.0
        for index, (stamp, member) in enumerate(frames):
            elapsed = (stamp - start).total_seconds()
            if elapsed + 1e-9 < target:
                continue
            while elapsed - target > cadence * 1.5:
                samples.append((target, -1, None))
                target += cadence
            image = cv2.imdecode(np.frombuffer(archive.read(member), np.uint8), cv2.IMREAD_COLOR)
            failed += int(image is None)
            samples.append((elapsed, index if image is not None else -1, image))
            target += cadence
    return start, duration, samples, failed


def acceptance(args, protocol, engines, heads):
    reserved = args.baseline / "acceptance_upfall_20261121"
    rows = reserved_rows(load_json(reserved / "media_manifest.json"), protocol)
    if args.media_checkpoint:
        checkpoint = load_json(args.media_checkpoint)
        available = {item["id"]: item for item in checkpoint["validated"]}
        missing = {item["id"]: item for item in checkpoint["missing_or_invalid"]}
        assert not set(available) & set(missing)
        assert set(available) | set(missing) == {row["id"] for row in rows}
        assert checkpoint["automatic_download_retries_stopped"]
    else:
        acquisition = load_json(args.acquisition / "download_results.json")
        available = {row["id"]: row for row in acquisition}
        missing = {}
        assert set(available) == {row["id"] for row in rows}
        assert all(row["status"] in ("downloaded", "already_present") for row in acquisition)
    args.output.mkdir(exist_ok=True)
    reports = {backend: [] for backend in BACKENDS}
    measured = []
    with ZipFile(reserved / "labels.zip") as labels:
        for row in rows:
            if row["id"] in missing:
                for backend in BACKENDS:
                    reports[backend].append(dict(id=row["id"], expected=row["expected"],
                        processing_status="media_unavailable", fall_detected=None))
                continue
            path = args.acquisition / "media" / (row["id"] + "Camera1.zip")
            assert path.stat().st_size == available[row["id"]]["bytes"]
            digest = sha256(path)
            result_path = args.output / f"{row['id']}.json"
            if result_path.exists():
                results = load_json(result_path)
                assert all(result["media_sha256"] == digest for result in results.values())
            else:
                start, duration, samples, failed = acceptance_samples(path, protocol["cadence_seconds"])
                label = publisher_labels(labels, row)
                onset = (label["onset"] - start).total_seconds() if label["onset"] is not None else None
                assert onset is None or 0 <= onset <= duration
                metadata = dict(row, label=int(onset is not None), usable_onset_seconds=onset,
                                processing_status="ok", media_sha256=digest,
                                source_start_seconds=0.0, source_duration_seconds=duration,
                                label_first_to_camera_first_seconds=(label["label_first"]-start).total_seconds(),
                                label_last_to_camera_last_seconds=(label["label_last"]-start).total_seconds()-duration,
                                decode_failures=failed, tag_changes=label["tag_changes"],
                                tracking_lost_frames=0)
                _, results = run_clip(metadata, samples, engines, heads)
                for backend in BACKENDS:
                    result = results[backend]
                    result["tracking_lost_frames"] = sum(t["tracker"] in ("lost", "timestamp_gap") for t in result["timeline"])
                    result["post_event_alerts"] = [
                        stamp for stamp in result["all_alert_times_seconds"] if onset is not None and stamp > onset+2]
                temp = result_path.with_suffix(".json.part")
                save_json(temp, results)
                temp.replace(result_path)
            measured.append(dict(id=row["id"], subject=row["subject"], activity=row["activity"],
                                 expected=row["expected"], duration_seconds=results["lightning"]["source_duration_seconds"],
                                 negative_seconds=results["lightning"]["negative_exposure_seconds"]))
            for backend in BACKENDS:
                reports[backend].append(results[backend])
            print(f"Paired result saved {row['id']} ({len(measured)}/{len(available)})", flush=True)
    counts = {backend: aggregate(reports[backend]) for backend in BACKENDS}
    save_json(args.output / "summary.json", dict(
        status="PARTIAL acceptance evidence" if missing else "complete reserved cohort",
        evaluated=measured, missing=list(missing), models=counts))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phase", choices=("development", "acceptance"), required=True)
    for name in ("baseline", "upgrade", "protocol", "project", "output"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--acquisition", type=Path)
    parser.add_argument("--media-checkpoint", type=Path,
                        help="Explicitly evaluate only the validated snapshot after downloads were stopped")
    args = parser.parse_args()
    protocol = load_json(args.protocol)
    if args.phase == "acceptance" and not args.media_checkpoint:
        attempt = load_json(args.acquisition / "download_results.json")
        if len(attempt) != protocol["expected_recordings"] or any(r["status"] == "failed" for r in attempt):
            raise SystemExit("Acceptance blocked before inference: full publisher cohort unavailable")
    cv2.setNumThreads(1)
    engines, heads, checks = load_models(args.baseline, args.upgrade, protocol)
    if args.phase == "development":
        develop(args, engines, heads)
    else:
        freeze_path = args.output / "frozen_artifact_checks.json"
        artifact_hashes = {str(path): value for path, value in checks.items()}
        if freeze_path.exists():
            assert load_json(freeze_path) == artifact_hashes
        else:
            args.output.mkdir(parents=True, exist_ok=True)
            assert not list(args.output.glob("Subject*.json"))
            save_json(freeze_path, artifact_hashes)
        acceptance(args, protocol, engines, heads)
    assert all(sha256(path) == expected for path, expected in checks.items())
    save_json(args.output / "frozen_artifact_checks.json", {str(path): value for path, value in checks.items()})
