"""Staging-only MoveNet pose-coverage audit. Never runs a fall classifier or alarm.

Reads the same 70 URFD camera-0 archives and pinned 32 GMDCSA24 videos used by
train_urfd.py / train_video_mixed.py. The full-frame path reproduces their 192px
letterbox and confidence gate. The alternate path adds tracked and motion-seeded
person crops; both paths use the same frozen TFLite model.
"""
import argparse
import hashlib
import json
import platform
import resource
import time
from pathlib import Path
from zipfile import ZipFile

import cv2
import numpy as np

MODEL_SHA256 = "cd7cc22fa946e5d146a7b98d496853e1923e22828d3972d579973f27f91bb105"
CORE = (5, 6, 11, 12)
EDGES = ((5, 6), (5, 7), (7, 9), (6, 8), (8, 10), (5, 11), (6, 12),
         (11, 12), (11, 13), (13, 15), (12, 14), (14, 16))


def valid_pose(k):
    good = k[:, 2] >= .3
    return bool(good[list(CORE)].all() and good.sum() >= 6)


def clip_status(poses):
    valid = np.array([valid_pose(k) for k in poses], dtype=bool)
    if valid.mean() < .5 or valid.sum() < 4:
        return "abstained", "Insufficient confident pose coverage", float(valid.mean())
    if (valid[1:] & valid[:-1]).sum() < 2:
        return "abstained", "Insufficient consecutive confident poses", float(valid.mean())
    return "accepted", None, float(valid.mean())


def letterbox(image):
    h, w = image.shape[:2]
    scale = 192 / max(h, w)
    nw, nh = round(w * scale), round(h * scale)
    left, top = (192 - nw) // 2, (192 - nh) // 2
    canvas = np.zeros((192, 192, 3), np.uint8)
    canvas[top:top + nh, left:left + nw] = cv2.resize(
        cv2.cvtColor(image, cv2.COLOR_BGR2RGB), (nw, nh))
    return canvas, (left, top, nw, nh)


def map_pose(k, transform, crop, frame_shape):
    """Map model y,x through letterbox and crop into original-frame fractions."""
    left, top, nw, nh = transform
    x0, y0, x1, y1 = crop
    h, w = frame_shape[:2]
    mapped = k.copy().astype(float)
    mapped[:, 0] = (y0 + (k[:, 0] * 192 - top) * (y1 - y0) / nh) / h
    mapped[:, 1] = (x0 + (k[:, 1] * 192 - left) * (x1 - x0) / nw) / w
    return mapped


def pose_bbox(k, shape, scale):
    h, w = shape[:2]
    good = k[:, 2] >= .20
    if good.sum() < 4:
        return None
    yy = np.clip(k[good, 0], 0, 1) * h
    xx = np.clip(k[good, 1], 0, 1) * w
    if not (np.isfinite(xx).all() and np.isfinite(yy).all()):
        return None
    cx, cy = (xx.max() + xx.min()) / 2, (yy.max() + yy.min()) / 2
    side = max((xx.max() - xx.min()) * scale, (yy.max() - yy.min()) * scale,
               min(w, h) * .25)
    return square_crop(cx, cy, side, shape)


def square_crop(cx, cy, side, shape):
    h, w = shape[:2]
    side = min(max(side, 32), max(w, h))
    x0 = max(0, min(w - side, cx - side / 2))
    y0 = max(0, min(h - side, cy - side / 2))
    x1, y1 = min(w, x0 + side), min(h, y0 + side)
    box = tuple(map(lambda v: int(round(v)), (x0, y0, x1, y1)))
    if box[2] - box[0] < 32 or box[3] - box[1] < 32:
        return None
    return box


def motion_bbox(previous_gray, image, scale):
    if previous_gray is None:
        return None
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    diff = cv2.absdiff(previous_gray, gray)
    # Conservative motion proposal. Its pose must still pass the MoveNet gate.
    threshold = max(18, int(np.median(diff) + 3 * np.median(np.abs(diff.astype(float) - np.median(diff)))))
    mask = np.uint8(diff > threshold) * 255
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
    mask = cv2.dilate(mask, np.ones((9, 9), np.uint8), iterations=2)
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return None
    x, y, ww, hh = cv2.boundingRect(max(contours, key=cv2.contourArea))
    area = ww * hh / (image.shape[0] * image.shape[1])
    if not .001 <= area <= .65:
        return None
    return square_crop(x + ww / 2, y + hh / 2, max(ww, hh) * scale, image.shape)


class MoveNet:
    def __init__(self, path):
        from ai_edge_litert.interpreter import Interpreter
        self.model = Interpreter(model_path=str(path), num_threads=2)
        self.model.allocate_tensors()
        self.input = self.model.get_input_details()[0]
        self.output = self.model.get_output_details()[0]
        assert tuple(self.input["shape"]) == (1, 192, 192, 3)
        assert tuple(self.output["shape"]) == (1, 1, 17, 3)

    def pose(self, image, box=None):
        h, w = image.shape[:2]
        box = box or (0, 0, w, h)
        x0, y0, x1, y1 = box
        canvas, transform = letterbox(image[y0:y1, x0:x1])
        self.model.set_tensor(self.input["index"], canvas[None].astype(self.input["dtype"]))
        self.model.invoke()
        raw = self.model.get_tensor(self.output["index"]).reshape(17, 3).copy()
        return map_pose(raw, transform, box, image.shape)


def proposal_score(k):
    return (int(valid_pose(k)), float(k[list(CORE), 2].sum()),
            int((k[:, 2] >= .3).sum()))


def frame_reason(k):
    good = k[:, 2] >= .3
    missing = [i for i in CORE if not good[i]]
    if missing:
        return "low_torso_confidence"
    if good.sum() < 6:
        return "fewer_than_six_keypoints"
    return None


def visible_span(k):
    good = k[:, 2] >= .3
    if good.sum() < 4:
        return None
    return [float(np.ptp(k[good, 0])), float(np.ptp(k[good, 1]))]


def horizontal_torso(k):
    if not (k[list(CORE), 2] >= .3).all():
        return None
    shoulder = k[[5, 6], :2].mean(axis=0)
    hip = k[[11, 12], :2].mean(axis=0)
    dy, dx = hip - shoulder
    return bool(abs(dx) > abs(dy))


def analyze_frame(image, previous_gray, track_box, track_misses, engine, scale):
    t0 = time.perf_counter()
    c0 = time.process_time()
    baseline = engine.pose(image)
    baseline_wall = time.perf_counter() - t0
    baseline_cpu = time.process_time() - c0
    t1 = time.perf_counter()
    c1 = time.process_time()
    candidates = [("full_frame", baseline, None)]
    proposals = []
    if track_box is not None and track_misses < 3:
        proposals.append(("tracked", track_box))
    seed = pose_bbox(baseline, image.shape, scale)
    if seed is not None:
        proposals.append(("pose_seed", seed))
    motion = motion_bbox(previous_gray, image, scale)
    if motion is not None and (track_box is None or track_misses > 0):
        proposals.append(("motion_seed", motion))
    unique = set()
    for source, box in proposals:
        if box in unique or box == (0, 0, image.shape[1], image.shape[0]):
            continue
        unique.add(box)
        candidates.append((source, engine.pose(image, box), box))
    source, selected, box = max(candidates, key=lambda v: proposal_score(v[1]))
    if valid_pose(selected):
        next_box = pose_bbox(selected, image.shape, scale) or box
        next_misses = 0
        tracking = "acquired" if track_box is None else "tracked"
    elif seed is not None:
        next_box, next_misses = seed, 0
        tracking = "partial_pose_seed"
    elif track_box is not None and track_misses < 2:
        next_box, next_misses = track_box, track_misses + 1
        tracking = "temporarily_lost"
    else:
        next_box, next_misses = None, 3
        tracking = "lost" if track_box is not None else "untracked"
    variant_wall = time.perf_counter() - t1 + baseline_wall
    variant_cpu = time.process_time() - c1 + baseline_cpu
    return dict(baseline=baseline, selected=selected, source=source, box=box,
                track_box=next_box, track_misses=next_misses, tracking=tracking,
                baseline_wall=baseline_wall, baseline_cpu=baseline_cpu,
                variant_wall=variant_wall, variant_cpu=variant_cpu)


def render_overlay(image, k, title, box=None):
    canvas = image.copy()
    h, w = canvas.shape[:2]
    if box is not None:
        cv2.rectangle(canvas, (box[0], box[1]), (box[2], box[3]), (255, 180, 0), 2)
    for a, b in EDGES:
        if k[a, 2] >= .3 and k[b, 2] >= .3:
            pa = (int(k[a, 1] * w), int(k[a, 0] * h))
            pb = (int(k[b, 1] * w), int(k[b, 0] * h))
            cv2.line(canvas, pa, pb, (0, 220, 0), 2)
    for i, (yy, xx, conf) in enumerate(k):
        if conf >= .1:
            xy = (int(xx * w), int(yy * h))
            cv2.circle(canvas, xy, 3, (0, 255, 0) if conf >= .3 else (0, 0, 255), -1)
            cv2.putText(canvas, f"{i}:{conf:.2f}", (xy[0] + 3, xy[1] - 3),
                        cv2.FONT_HERSHEY_SIMPLEX, .35, (255, 255, 255), 1)
    cv2.rectangle(canvas, (0, 0), (min(w, 700), 28), (0, 0, 0), -1)
    cv2.putText(canvas, title[:100], (5, 19), cv2.FONT_HERSHEY_SIMPLEX,
                .5, (255, 255, 255), 1)
    return canvas


def rows_for(project, manifest, splits):
    rows = []
    for kind, count in (("fall", 30), ("adl", 40)):
        for i in range(1, count + 1):
            split = "test" if i % 5 == 0 else "validation" if i % 5 == 1 else "train"
            if split in splits:
                ident = f"{kind}-{i:02d}"
                rows.append(dict(dataset="URFD", id=ident, label=int(kind == "fall"),
                                 split=split, path=project / "training_data/urfd" / (ident + "-cam0-rgb.zip")))
    for item in json.loads(manifest.read_text())["videos"]:
        if item["split"] in splits:
            path = project / "training_data/gmdcsa24" / (
                item["subject"] + "_" + str(item["label"]) + "_" + Path(item["path"]).name)
            rows.append(dict(dataset="GMDCSA24", id=item["subject"] + "_" + str(item["label"]) + "_" + Path(item["path"]).stem,
                             label=item["label"], split=item["split"], path=path,
                             source_path=item["path"], git_blob_sha1=item["git_blob_sha1"]))
    return rows


def frames_for(row):
    if row["dataset"] == "URFD":
        with ZipFile(row["path"]) as archive:
            names = sorted(n for n in archive.namelist() if n.lower().endswith(".png"))
            indices = np.unique(np.linspace(0, len(names) - 1, min(32, len(names))).astype(int))
            for i in indices:
                image = cv2.imdecode(np.frombuffer(archive.read(names[i]), np.uint8), cv2.IMREAD_COLOR)
                if image is None:
                    raise ValueError("URFD decode failed " + row["id"])
                yield int(i), None, "unavailable", image
    else:
        cap = cv2.VideoCapture(str(row["path"]))
        try:
            count, fps = int(cap.get(cv2.CAP_PROP_FRAME_COUNT)), cap.get(cv2.CAP_PROP_FPS)
            indices = np.unique(np.linspace(0, count - 1, min(32, count)).astype(int))
            for i in indices:
                cap.set(cv2.CAP_PROP_POS_FRAMES, int(i))
                ok, image = cap.read()
                if not ok:
                    raise ValueError("GMD decode failed " + row["id"])
                decoded_ms = cap.get(cv2.CAP_PROP_POS_MSEC)
                if np.isfinite(decoded_ms) and decoded_ms > 0:
                    timestamp, source = float(decoded_ms / 1000), "decoder_pts"
                elif fps > 0:
                    timestamp, source = float(i / fps), "index_divided_by_fps"
                else:
                    timestamp, source = None, "unavailable"
                yield int(i), timestamp, source, image
        finally:
            cap.release()


def summarize(rows):
    summary = {}
    for split in ("train", "validation", "test"):
        selected = [r for r in rows if r["split"] == split]
        if not selected:
            continue
        summary[split] = dict(clips=len(selected), falls=sum(r["label"] for r in selected))
        for mode in ("baseline", "crop"):
            summary[split][mode] = dict(
                accepted=sum(r[mode]["status"] == "accepted" for r in selected),
                rejected_falls=sum(r["label"] == 1 and r[mode]["status"] != "accepted" for r in selected),
                valid_frames=sum(r[mode]["valid_frames"] for r in selected),
                sampled_frames=sum(r[mode]["sampled_frames"] for r in selected))
    return summary


def percentile(values):
    return dict(median_ms=float(np.median(values) * 1000), p95_ms=float(np.quantile(values, .95) * 1000))


def media_hashes(path, git_blob_sha1=None):
    sha256 = hashlib.sha256()
    sha1 = hashlib.sha1()
    if git_blob_sha1 is not None:
        sha1.update(("blob " + str(path.stat().st_size) + "\0").encode())
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            sha256.update(chunk)
            if git_blob_sha1 is not None:
                sha1.update(chunk)
    if git_blob_sha1 is not None and sha1.hexdigest() != git_blob_sha1:
        raise ValueError("Pinned GMD source hash mismatch: " + str(path))
    return sha256.hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--splits", nargs="+", choices=("train", "validation", "test"), required=True)
    parser.add_argument("--crop-scale", type=float, default=2.2)
    parser.add_argument("--selection", type=Path,
                        help="Frozen development selection JSON; required when evaluating test")
    args = parser.parse_args()
    selection = None
    if args.selection:
        selection = json.loads(args.selection.read_text())
        args.crop_scale = selection["crop_scale"]
    if "test" in args.splits and selection is None:
        parser.error("Test evaluation requires --selection from training/validation runs")
    if not 1.3 <= args.crop_scale <= 3.5:
        parser.error("--crop-scale must be between 1.3 and 3.5")
    model = args.project / "models/video/movenet_lightning_int8.tflite"
    model_sha = hashlib.sha256(model.read_bytes()).hexdigest()
    if model_sha != MODEL_SHA256:
        raise ValueError("MoveNet hash differs from frozen baseline")
    if selection and selection["model_sha256"] != model_sha:
        raise ValueError("Selection was made with a different MoveNet model")
    manifest_sha = hashlib.sha256(args.manifest.read_bytes()).hexdigest()
    source_sha = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    if selection and (selection["manifest_sha256"] != manifest_sha or
                      selection["source_sha256"] != source_sha):
        raise ValueError("Selection was made with different manifest or source")
    rows = rows_for(args.project, args.manifest, set(args.splits))
    missing = [str(r["path"]) for r in rows if not r["path"].is_file()]
    if missing:
        raise FileNotFoundError("Missing cached media: " + ", ".join(missing[:5]))
    args.output.mkdir(parents=True, exist_ok=False)
    (args.output / "overlays").mkdir()
    protocol = dict(model_sha256=model_sha, source_sha256=source_sha,
                    manifest_sha256=manifest_sha,
                    project=str(args.project), splits=args.splits, crop_scale=args.crop_scale,
                    selection_file=str(args.selection) if args.selection else None,
                    samples_per_clip=32, confidence=.3, min_coverage=.5,
                    timestamp_policy="GMD decoder PTS if available, else index/FPS approximation; URFD PNG has no verified FPS, so timestamp null",
                    selection="Best valid pose among unchanged full frame and tracked, partial-pose, motion crop proposals",
                    no_classifier=True, no_live_alarm=True, platform=platform.platform(), cv2=cv2.__version__,
                    numpy=np.__version__)
    (args.output / "protocol.json").write_text(json.dumps(protocol, indent=2))
    engine = MoveNet(model)
    results, baseline_times, variant_times, baseline_cpu, variant_cpu = [], [], [], [], []
    for row in rows:
        media_sha256 = media_hashes(row["path"], row.get("git_blob_sha1"))
        previous_gray, track_box, misses = None, None, 3
        baseline_poses, crop_poses, frames = [], [], []
        image_candidates = []
        for frame_index, timestamp, timestamp_source, image in frames_for(row):
            info = analyze_frame(image, previous_gray, track_box, misses, engine, args.crop_scale)
            previous_gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
            track_box, misses = info["track_box"], info["track_misses"]
            baseline_poses.append(info["baseline"])
            crop_poses.append(info["selected"])
            baseline_times.append(info["baseline_wall"])
            variant_times.append(info["variant_wall"])
            baseline_cpu.append(info["baseline_cpu"])
            variant_cpu.append(info["variant_cpu"])
            frame = dict(index=frame_index, timestamp_seconds=timestamp, timestamp_source=timestamp_source,
                         baseline_valid=valid_pose(info["baseline"]), crop_valid=valid_pose(info["selected"]),
                         baseline_reason=frame_reason(info["baseline"]), crop_reason=frame_reason(info["selected"]),
                         baseline_visible_span=visible_span(info["baseline"]),
                         crop_visible_span=visible_span(info["selected"]),
                         baseline_horizontal_torso=horizontal_torso(info["baseline"]),
                         crop_horizontal_torso=horizontal_torso(info["selected"]),
                         letterbox_content_fraction=(round(image.shape[0] * 192 / max(image.shape[:2])) *
                                                     round(image.shape[1] * 192 / max(image.shape[:2]))) / 192**2,
                         baseline_confidence=np.round(info["baseline"][:, 2], 3).tolist(),
                         crop_confidence=np.round(info["selected"][:, 2], 3).tolist(),
                         source=info["source"], crop_box_px=info["box"], tracking=info["tracking"])
            frames.append(frame)
            image_candidates.append((image, info, frame))
        baseline_poses = np.asarray(baseline_poses)
        crop_poses = np.asarray(crop_poses)
        np.savez_compressed(args.output / (row["id"] + "_poses.npz"),
                            baseline=baseline_poses, crop=crop_poses,
                            frame_indices=np.array([f["index"] for f in frames]),
                            timestamps_seconds=np.array([np.nan if f["timestamp_seconds"] is None else f["timestamp_seconds"] for f in frames]))
        result = {k: str(v) if isinstance(v, Path) else v for k, v in row.items()}
        result["media_sha256"] = media_sha256
        result["frames"] = frames
        for name, poses in (("baseline", baseline_poses), ("crop", crop_poses)):
            status, reason, coverage = clip_status(poses)
            result[name] = dict(status=status, reason=reason, coverage=coverage,
                                valid_frames=sum(valid_pose(k) for k in poses), sampled_frames=len(poses),
                                frame_reasons={cause: sum(f[name + "_reason"] == cause for f in frames)
                                               for cause in ("low_torso_confidence", "fewer_than_six_keypoints")})
        # Every rejected fall receives baseline and crop overlays. Other clips get
        # a representative low-confidence frame and strongest crop gain.
        priority = sorted(range(len(frames)), key=lambda i: (
            int(frames[i]["baseline_valid"] is False),
            int(frames[i]["crop_valid"] and not frames[i]["baseline_valid"]),
            -sum(frames[i]["baseline_confidence"][j] for j in CORE)), reverse=True)
        count = 4 if row["label"] == 1 and (result["baseline"]["status"] != "accepted" or result["crop"]["status"] != "accepted") else 2
        result["overlays"] = []
        for i in priority[:count]:
            image, info, frame = image_candidates[i]
            for mode, pose in (("baseline", info["baseline"]), ("crop", info["selected"])):
                filename = f"{row['id']}_{frame['index']:06d}_{mode}.jpg"
                title = f"{row['id']} frame {frame['index']} {mode} {frame['source']} {frame['tracking']}"
                overlay = render_overlay(image, pose, title, info["box"] if mode == "crop" else None)
                if not cv2.imwrite(str(args.output / "overlays" / filename), overlay):
                    raise IOError("Cannot save overlay " + filename)
                result["overlays"].append("overlays/" + filename)
        results.append(result)
        print(row["id"], result["baseline"]["coverage"], result["crop"]["coverage"], flush=True)
    (args.output / "clip_audit.json").write_text(json.dumps(results, indent=2))
    benchmark = dict(baseline_wall=percentile(baseline_times), crop_wall=percentile(variant_times),
                     baseline_cpu=percentile(baseline_cpu), crop_cpu=percentile(variant_cpu),
                     process_max_rss_kb=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                     total_frames=len(baseline_times))
    (args.output / "summary.json").write_text(json.dumps(dict(coverage=summarize(results), benchmark=benchmark), indent=2))


if __name__ == "__main__":
    main()
