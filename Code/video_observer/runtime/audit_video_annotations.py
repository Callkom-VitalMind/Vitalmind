"""Validate timestamp and event-label alignment before causal window training."""
import argparse
import csv
import hashlib
import json
import re
import statistics
from collections import Counter, defaultdict
from pathlib import Path
from zipfile import ZipFile

import cv2


def urfd_labels(path):
    groups = defaultdict(dict)
    with path.open(newline="") as stream:
        for sequence, frame, label, *_ in csv.reader(stream):
            frame, label = int(frame), int(label)
            if frame in groups[sequence]:
                raise ValueError("Duplicate posture label " + sequence)
            groups[sequence][frame] = label
    return groups


def timing_rows(path):
    result = {}
    with path.open(newline="") as stream:
        for frame, milliseconds, *_ in csv.reader(stream):
            frame = int(frame)
            if frame in result:
                raise ValueError("Duplicate timestamp " + str(path))
            result[frame] = int(milliseconds) / 1000
    return result


def gmd_interval(path, filename):
    rows = [line for line in path.read_text(encoding="utf-8-sig").splitlines()[1:]
            if line.split(",", 1)[0].strip() == filename]
    if len(rows) != 1:
        raise ValueError("GMD annotation row absent or duplicated: " + str(path) + " " + filename)
    # Publisher CSV contains unquoted commas in Description; parse its Classes
    # interval from the complete row rather than trusting fixed CSV columns.
    matches = re.findall(r"\b(?:Falling|Fall)\s*(?:\([^]]*?\))?\s*\[\s*([\d.]+)\s*to\s*([\d.]+)\s*\]",
                         rows[0], re.IGNORECASE)
    if len(matches) > 1:
        raise ValueError("Ambiguous GMD fall interval " + filename)
    return tuple(map(float, matches[0])) if matches else None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument("--annotations", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Output already exists")
    labels = {}
    for kind in ("fall", "adl"):
        labels.update(urfd_labels(args.annotations / "urfd" / f"urfall-cam0-{kind}s.csv"))
    urfd = []
    for kind, count in (("fall", 30), ("adl", 40)):
        for i in range(1, count + 1):
            ident = f"{kind}-{i:02d}"
            archive_path = args.project / "training_data/urfd" / (ident + "-cam0-rgb.zip")
            with ZipFile(archive_path) as archive:
                frames = sorted(int(re.search(r"-(\d+)\.png$", name).group(1))
                                for name in archive.namelist() if name.endswith(".png"))
            time_map = timing_rows(args.annotations / "urfd" / (ident + "-data.csv"))
            posture = labels[ident]
            common = sorted(set(frames) & set(time_map) & set(posture))
            pairs = [(frame, time_map[frame], posture[frame]) for frame in common]
            first_transition = next(((f, t) for f, t, label in pairs if label == 0), None)
            first_lying = next(((f, t) for f, t, label in pairs if label == 1), None)
            before_transition = (any(label == -1 for f, _, label in pairs
                                     if first_transition and f < first_transition[0]))
            onset = first_transition if first_transition and before_transition else None
            deltas = [b[1] - a[1] for a, b in zip(pairs, pairs[1:])]
            urfd.append(dict(id=ident, split="test" if i % 5 == 0 else "validation" if i % 5 == 1 else "train",
                             label=int(kind == "fall"), rgb_frames=len(frames), timestamp_rows=len(time_map),
                             posture_rows=len(posture), aligned_frames=len(common),
                             missing_rgb_timing=len(set(frames) - set(time_map)),
                             missing_rgb_posture=len(set(frames) - set(posture)),
                             unique_frame_numbers=len(set(frames)) == len(frames),
                             monotonic_timestamps=all(dt > 0 for dt in deltas),
                             median_frame_interval_seconds=statistics.median(deltas) if deltas else None,
                             duration_seconds=pairs[-1][1] - pairs[0][1] if len(pairs) > 1 else None,
                             posture_counts=dict(Counter(label for _, _, label in pairs)),
                             transition_start_frame=first_transition[0] if first_transition else None,
                             transition_start_seconds=first_transition[1] if first_transition else None,
                             lying_start_frame=first_lying[0] if first_lying else None,
                             lying_start_seconds=first_lying[1] if first_lying else None,
                             usable_onset_seconds=onset[1] if onset else None))
    manifest = json.loads(args.manifest.read_text())
    gmd = []
    for item in manifest["videos"]:
        name = Path(item["path"]).name
        subject = item["subject"]
        kind = "fall" if item["label"] else "adl"
        interval = gmd_interval(args.annotations / "gmdcsa24" / f"subject{subject}_{kind}.csv", name)
        video = args.project / "training_data/gmdcsa24" / (subject + "_" + str(item["label"]) + "_" + name)
        cap = cv2.VideoCapture(str(video))
        fps, count = float(cap.get(cv2.CAP_PROP_FPS)), int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        cap.release()
        if fps <= 0 or count < 2:
            raise ValueError("Invalid GMD video timing " + str(video))
        if item["label"] and interval is None:
            raise ValueError("Fall interval missing " + item["path"])
        if not item["label"] and interval is not None:
            raise ValueError("Unexpected fall interval in ADL " + item["path"])
        gmd.append(dict(id=subject + "_" + str(item["label"]) + "_" + Path(name).stem,
                        path=item["path"], subject=subject, split=item["split"], label=item["label"],
                        frame_count=count, reported_fps=fps, duration_estimate_seconds=count / fps,
                        publisher_interval_seconds=interval,
                        usable_onset_seconds=interval[0] if interval and interval[0] > 0 else None,
                        onset_left_censored=bool(interval and interval[0] == 0)))
    summary = dict(urfd_sequences=len(urfd), urfd_falls_with_usable_transition=sum(
                       r["label"] == 1 and r["usable_onset_seconds"] is not None for r in urfd),
                   urfd_missing_timing=sum(r["missing_rgb_timing"] for r in urfd),
                   urfd_missing_posture=sum(r["missing_rgb_posture"] for r in urfd),
                   urfd_nonmonotonic=sum(not r["monotonic_timestamps"] for r in urfd),
                   gmd_videos=len(gmd), gmd_falls_with_usable_onset=sum(
                       r["label"] == 1 and r["usable_onset_seconds"] is not None for r in gmd),
                   gmd_left_censored_falls=sum(r["onset_left_censored"] for r in gmd))
    report = dict(annotation_manifest_sha256=hashlib.sha256((args.annotations / "source_manifest.json").read_bytes()).hexdigest(),
                  gmd_source_manifest_sha256=hashlib.sha256(args.manifest.read_bytes()).hexdigest(),
                  urfd_label_semantics="-1 nonlying, 0 falling transition, 1 lying; first 0 after -1 is approximate onset",
                  gmd_label_semantics="Publisher Falling/Fall interval start; zero start is left-censored",
                  summary=summary, urfd=urfd, gmd=gmd)
    args.output.write_text(json.dumps(report, indent=2))
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
