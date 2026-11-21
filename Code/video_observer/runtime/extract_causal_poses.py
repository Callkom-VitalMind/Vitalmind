"""Chronological fixed-cadence MoveNet crop-pose extraction in isolated staging."""
import argparse
import hashlib
import json
import re
from pathlib import Path
from zipfile import ZipFile

import cv2
import numpy as np

from audit_video_annotations import timing_rows
from pose_coverage_experiment import MoveNet, analyze_frame, media_hashes, valid_pose


def urfd_frames(row, project, annotations):
    archive_path = project / "training_data/urfd" / (row["id"] + "-cam0-rgb.zip")
    times = timing_rows(annotations / "urfd" / (row["id"] + "-data.csv"))
    with ZipFile(archive_path) as archive:
        names = sorted((int(re.search(r"-(\d+)\.png$", name).group(1)), name)
                       for name in archive.namelist() if name.endswith(".png"))
        for index, name in names:
            if index not in times:
                continue
            def decode(name=name):
                image = cv2.imdecode(np.frombuffer(archive.read(name), np.uint8), cv2.IMREAD_COLOR)
                if image is None:
                    raise ValueError("URFD decode failed " + name)
                return image
            yield index, times[index], "publisher_sync_csv", decode


def gmd_frames(row, project):
    source = project / "training_data/gmdcsa24" / (
        row["subject"] + "_" + str(row["label"]) + "_" + Path(row["path"]).name)
    cap = cv2.VideoCapture(str(source))
    fps = float(cap.get(cv2.CAP_PROP_FPS))
    if fps <= 0:
        raise ValueError("Invalid GMD FPS " + str(source))
    try:
        index = 0
        previous = -1.0
        while True:
            ok, image = cap.read()
            if not ok:
                break
            decoded = cap.get(cv2.CAP_PROP_POS_MSEC) / 1000
            fallback = index / fps
            if np.isfinite(decoded) and decoded > previous and (index == 0 or decoded > 0):
                timestamp, source_name = float(decoded), "decoder_pts"
            else:
                timestamp, source_name = float(fallback), "index_divided_by_fps"
            if timestamp <= previous:
                raise ValueError("Nonmonotonic GMD frame timestamps " + str(source))
            previous = timestamp
            yield index, timestamp, source_name, lambda image=image: image
            index += 1
    finally:
        cap.release()


def extract_recording(row, project, annotations, engine, scale, cadence):
    if row["dataset"] == "URFD":
        source = project / "training_data/urfd" / (row["id"] + "-cam0-rgb.zip")
        iterator = urfd_frames(row, project, annotations)
    else:
        source = project / "training_data/gmdcsa24" / (
            row["subject"] + "_" + str(row["label"]) + "_" + Path(row["path"]).name)
        iterator = gmd_frames(row, project)
    sha = media_hashes(source)
    poses, times, indices, states, sources, time_sources, latencies = [], [], [], [], [], [], []
    previous_gray, track_box, misses = None, None, 3
    next_due = 0.0
    first_source_time, last_source_time = None, None
    for index, timestamp, time_source, decode in iterator:
        if first_source_time is None:
            first_source_time = timestamp
            next_due = timestamp
        last_source_time = timestamp
        if timestamp + 1e-9 < next_due:
            continue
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
        image = decode()
        info = analyze_frame(image, previous_gray, track_box, misses, engine, scale)
        previous_gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        track_box, misses = info["track_box"], info["track_misses"]
        poses.append(info["selected"].astype(np.float32))
        times.append(timestamp)
        indices.append(index)
        states.append(info["tracking"])
        sources.append(info["source"])
        time_sources.append(time_source)
        latencies.append(info["variant_wall"])
        next_due += cadence
    if not poses:
        raise ValueError("No sampled frames " + row["id"])
    pose_array = np.asarray(poses)
    valid = np.array([valid_pose(pose) for pose in pose_array], dtype=bool)
    metadata = dict(row, dataset=row["dataset"], media_path=str(source), media_sha256=sha,
                    source_start_seconds=first_source_time, source_end_seconds=last_source_time,
                    source_duration_seconds=last_source_time - first_source_time,
                    sampled_frames=len(poses), observed_frames=sum(i >= 0 for i in indices),
                    valid_frames=int(valid.sum()), pose_coverage=float(valid.mean()),
                    tracking_lost_frames=sum(state in ("lost", "timestamp_gap") for state in states))
    arrays = dict(keypoints=pose_array, timestamps_seconds=np.asarray(times, dtype=np.float64),
                  frame_indices=np.asarray(indices, dtype=np.int32), valid=valid,
                  tracking_state=np.asarray(states), pose_source=np.asarray(sources),
                  timestamp_source=np.asarray(time_sources), pose_wall_seconds=np.asarray(latencies))
    return metadata, arrays


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument("--annotations", type=Path, required=True)
    parser.add_argument("--timing-audit", type=Path, required=True)
    parser.add_argument("--selection", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--splits", nargs="+", choices=("train", "validation", "test"), required=True)
    parser.add_argument("--cadence-seconds", type=float, default=.25)
    args = parser.parse_args()
    if args.output.exists() or not .1 <= args.cadence_seconds <= .5:
        parser.error("Output must be new and cadence must be between 0.1 and 0.5 seconds")
    selection = json.loads(args.selection.read_text())
    pose_source_sha = hashlib.sha256(Path(__file__).with_name("pose_coverage_experiment.py").read_bytes()).hexdigest()
    if pose_source_sha != selection["source_sha256"]:
        raise ValueError("Frozen crop preprocessing differs from selected experiment")
    model = args.project / "models/video/movenet_lightning_int8.tflite"
    if hashlib.sha256(model.read_bytes()).hexdigest() != selection["model_sha256"]:
        raise ValueError("Frozen MoveNet differs from selected experiment")
    timing = json.loads(args.timing_audit.read_text())
    if timing["gmd_source_manifest_sha256"] != selection["manifest_sha256"]:
        raise ValueError("GMD source manifest differs from selected experiment")
    rows = [dict(row, dataset=dataset) for dataset, source in
            (("URFD", timing["urfd"]), ("GMDCSA24", timing["gmd"]))
            for row in source if row["split"] in args.splits]
    args.output.mkdir(parents=True)
    protocol = dict(splits=args.splits, cadence_seconds=args.cadence_seconds,
                    selected_preprocessing_sha256=pose_source_sha,
                    selected_config_sha256=hashlib.sha256(args.selection.read_bytes()).hexdigest(),
                    timing_audit_sha256=hashlib.sha256(args.timing_audit.read_bytes()).hexdigest(),
                    model_sha256=selection["model_sha256"], crop_scale=selection["crop_scale"],
                    frame_sampling="chronological first frame at or after each fixed time tick; missing ticks unknown",
                    no_classifier=True, no_live_alarm=True)
    (args.output / "protocol.json").write_text(json.dumps(protocol, indent=2))
    engine = MoveNet(model)
    records = []
    for row in rows:
        metadata, arrays = extract_recording(row, args.project, args.annotations,
                                             engine, selection["crop_scale"], args.cadence_seconds)
        np.savez_compressed(args.output / (row["id"] + ".npz"), **arrays)
        records.append(metadata)
        print(row["id"], metadata["valid_frames"], metadata["sampled_frames"], flush=True)
    (args.output / "recordings.json").write_text(json.dumps(records, indent=2))
    print("prepared", len(records), "recordings", flush=True)


if __name__ == "__main__":
    main()
