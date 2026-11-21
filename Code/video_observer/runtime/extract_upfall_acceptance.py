"""Apply the frozen 4 Hz crop/MoveNet preprocessing to reserved UP-Fall RGB.

This is a source-format adapter: it decodes timestamped PNGs and publisher CSV
tags, then uses the frozen analyze_frame/valid_pose functions and sampling rule.
It has no fitting, threshold choice, alert or live notification path.
"""
import argparse
import csv
from datetime import datetime
import hashlib
import io
import json
from pathlib import Path
from zipfile import ZipFile

import cv2
import numpy as np

from pose_coverage_experiment import MoveNet, analyze_frame, valid_pose


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def image_time(name):
    stem = Path(name).stem
    day, clock = stem.split("T", 1)
    return datetime.fromisoformat(day + "T" + clock.replace("_", ":"))


def publisher_labels(archive, row):
    with archive.open(row["label_zip_member"]) as stream:
        data = list(csv.DictReader(io.TextIOWrapper(stream, encoding="utf-8-sig")))
    if len(data) < 2:
        raise ValueError("Insufficient publisher labels")
    for item in data:
        if (int(item["Subject"]), int(item["Activity"]), int(item["Trial"])) != (
                row["subject"], row["activity"], 1):
            raise ValueError("Publisher label identity mismatch")
    times = [datetime.fromisoformat(item["Timestamp"]) for item in data]
    if any(b <= a for a, b in zip(times, times[1:])):
        raise ValueError("Nonmonotonic publisher label timestamps")
    tags = [int(item["Tag"]) for item in data]
    changes = [dict(tag=tag, timestamp=times[i].isoformat())
               for i, tag in enumerate(tags) if i == 0 or tag != tags[i - 1]]
    onset = None
    if row["expected"] == "fall":
        positions = [i for i, tag in enumerate(tags) if tag == row["activity"]]
        if not positions:
            raise ValueError("Fall activity tag absent")
        onset = times[positions[0]]
    return dict(label_rows=len(data), label_first=times[0], label_last=times[-1],
                tag_changes=changes, onset=onset)


def camera_frames(archive):
    names = [name for name in archive.namelist() if name.lower().endswith(".png")]
    if len(names) < 10:
        raise ValueError("Insufficient camera frames")
    frames = sorted((image_time(name), name) for name in names)
    if any(b[0] <= a[0] for a, b in zip(frames, frames[1:])):
        raise ValueError("Nonmonotonic or duplicate camera timestamps")
    return frames


def extract_one(row, media, labels, engine, crop_scale, cadence):
    source = media / (row["id"] + "Camera1.zip")
    if not source.exists():
        raise FileNotFoundError(source)
    label = publisher_labels(labels, row)
    with ZipFile(source) as archive:
        frames = camera_frames(archive)
        start_time = frames[0][0]
        source_end = (frames[-1][0] - start_time).total_seconds()
        onset = ((label["onset"] - start_time).total_seconds()
                 if label["onset"] is not None else None)
        if onset is not None and not 0 <= onset <= source_end:
            raise ValueError("Fall onset lies outside Camera 1 recording")
        poses, times, indices, states, sources, time_sources, latencies = [], [], [], [], [], [], []
        previous_gray, track_box, misses = None, None, 3
        next_due = 0.0
        decode_failures = 0
        for index, (absolute_time, name) in enumerate(frames):
            timestamp = (absolute_time - start_time).total_seconds()
            if timestamp + 1e-9 < next_due:
                continue
            # Same fixed-cadence rule and track expiry as frozen extract_causal_poses.py.
            while timestamp - next_due > cadence * 1.5:
                poses.append(np.zeros((17, 3), dtype=np.float32))
                times.append(next_due)
                indices.append(-1)
                states.append("timestamp_gap")
                sources.append("none")
                time_sources.append("missing")
                latencies.append(0.0)
                misses += 1
                if misses >= 3:
                    track_box, previous_gray = None, None
                next_due += cadence
            data = archive.read(name)
            image = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
            if image is None:
                decode_failures += 1
                poses.append(np.zeros((17, 3), dtype=np.float32))
                times.append(timestamp)
                indices.append(-1)
                states.append("timestamp_gap")
                sources.append("none")
                time_sources.append("decode_failed")
                latencies.append(0.0)
                misses += 1
                if misses >= 3:
                    track_box, previous_gray = None, None
                next_due += cadence
                continue
            info = analyze_frame(image, previous_gray, track_box, misses, engine, crop_scale)
            previous_gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
            track_box, misses = info["track_box"], info["track_misses"]
            poses.append(info["selected"].astype(np.float32))
            times.append(timestamp)
            indices.append(index)
            states.append(info["tracking"])
            sources.append(info["source"])
            time_sources.append("publisher_camera_filename")
            latencies.append(info["variant_wall"])
            next_due += cadence
    if not poses:
        raise ValueError("No sampled camera frames")
    pose_array = np.asarray(poses)
    valid = np.array([valid_pose(pose) for pose in pose_array], dtype=bool)
    metadata = dict(row, dataset="UPFALL", split="acceptance", label=int(row["expected"] == "fall"),
                    media_path=str(source), media_sha256=sha256(source),
                    source_start_seconds=0.0, source_end_seconds=source_end,
                    source_duration_seconds=source_end,
                    sampled_frames=len(poses), observed_frames=sum(i >= 0 for i in indices),
                    valid_frames=int(valid.sum()), pose_coverage=float(valid.mean()),
                    tracking_lost_frames=sum(s in ("lost", "timestamp_gap") for s in states),
                    decode_failures=decode_failures, frame_count=len(frames),
                    label_rows=label["label_rows"], tag_changes=label["tag_changes"],
                    usable_onset_seconds=onset, onset_seconds=onset,
                    label_first_to_camera_first_seconds=(label["label_first"] - start_time).total_seconds(),
                    label_last_to_camera_last_seconds=(label["label_last"] - frames[-1][0]).total_seconds(),
                    processing_status="ok")
    arrays = dict(keypoints=pose_array, timestamps_seconds=np.asarray(times, dtype=np.float64),
                  frame_indices=np.asarray(indices, dtype=np.int32), valid=valid,
                  tracking_state=np.asarray(states), pose_source=np.asarray(sources),
                  timestamp_source=np.asarray(time_sources), pose_wall_seconds=np.asarray(latencies))
    return metadata, arrays


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--acceptance", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--limit", type=int, help="Smoke-test only; final evaluation omits this")
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Output directory must be new")
    freeze = json.loads((args.acceptance / "frozen/freeze.json").read_text())
    frozen = args.acceptance / "frozen"
    for filename, key in (("selected_config.json", "selected_config_sha256"),
                          ("movenet_lightning_int8.tflite", "movenet_lightning_sha256"),
                          ("directional_fall_head.npz", "directional_fall_head_sha256"),
                          ("pose_coverage_experiment.py", "selected_preprocessing_source_sha256"),
                          ("train_causal_fall.py", "train_causal_fall_source_sha256")):
        if sha256(frozen / filename) != freeze[key]:
            raise ValueError("Frozen artifact mismatch: " + filename)
    config = json.loads((frozen / "selected_config.json").read_text())
    if config["crop_scale"] != freeze["crop_scale"]:
        raise ValueError("Frozen crop scale mismatch")
    rows = json.loads((args.acceptance / "media_manifest.json").read_text())["recordings"]
    if len(rows) != 55 or {(r["subject"], r["activity"], r["trial"], r["camera"]) for r in rows} != {
            (s, a, 1, 1) for s in range(13, 18) for a in range(1, 12)}:
        raise ValueError("Acceptance manifest is incomplete")
    if args.limit is not None:
        rows = rows[:args.limit]
    args.output.mkdir(parents=True)
    (args.output / "protocol.json").write_text(json.dumps(dict(
        dataset="UPFALL", split="acceptance", cadence_seconds=freeze["protocol"]["cadence_seconds"],
        selected_preprocessing_sha256=freeze["selected_preprocessing_source_sha256"],
        selected_config_sha256=freeze["selected_config_sha256"],
        model_sha256=freeze["movenet_lightning_sha256"], crop_scale=config["crop_scale"],
        frame_sampling="chronological first frame at or after each fixed time tick; missing ticks unknown",
        onset_source="first matching activity Tag in publisher labels.zip",
        no_training=True, no_tuning=True, no_live_alarm=True, smoke_limit=args.limit), indent=2))
    engine = MoveNet(frozen / "movenet_lightning_int8.tflite")
    records = []
    with ZipFile(args.acceptance / "labels.zip") as labels:
        for row in rows:
            try:
                metadata, arrays = extract_one(row, args.acceptance / "media", labels,
                                               engine, config["crop_scale"],
                                               freeze["protocol"]["cadence_seconds"])
                np.savez_compressed(args.output / (row["id"] + ".npz"), **arrays)
            except FileNotFoundError as exc:
                metadata = dict(row, dataset="UPFALL", split="acceptance",
                                label=int(row["expected"] == "fall"),
                                processing_status="media_unavailable", processing_error=str(exc),
                                sampled_frames=0, valid_frames=0, observed_frames=0,
                                source_duration_seconds=None, usable_onset_seconds=None)
            except Exception as exc:
                metadata = dict(row, dataset="UPFALL", split="acceptance",
                                label=int(row["expected"] == "fall"),
                                processing_status="processing_failed", processing_error=f"{type(exc).__name__}: {exc}",
                                sampled_frames=0, valid_frames=0, observed_frames=0,
                                source_duration_seconds=None, usable_onset_seconds=None)
            records.append(metadata)
            print(row["id"], metadata["processing_status"],
                  metadata["valid_frames"], metadata["sampled_frames"], flush=True)
    (args.output / "recordings.json").write_text(json.dumps(records, indent=2))
    print("processed", sum(r["processing_status"] == "ok" for r in records),
          "of", len(records), "recordings; media unavailable",
          sum(r["processing_status"] == "media_unavailable" for r in records),
          "processing failures", sum(r["processing_status"] == "processing_failed" for r in records),
          flush=True)


if __name__ == "__main__":
    main()
