"""Bounded offline pose replay on subject-disjoint development recordings."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import resource
import time
from zipfile import ZipFile

import cv2
import numpy as np

from extract_causal_poses import gmd_frames
from extract_upfall_acceptance import camera_frames, sha256
from pose_coverage_experiment import (
    MoveNet, analyze_frame, frame_reason, map_pose, render_overlay, valid_pose,
)
from train_causal_fall import feature_window


def load_json(path):
    return json.loads(path.read_text())


def save_json(path, value):
    path.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n")


class Thunder:
    size = 256

    def __init__(self, path):
        from ai_edge_litert.interpreter import Interpreter

        self.model = Interpreter(model_path=str(path), num_threads=2)
        self.model.allocate_tensors()
        self.input, = self.model.get_input_details()
        self.output, = self.model.get_output_details()
        assert tuple(self.input["shape"]) == (1, self.size, self.size, 3)
        assert self.input["dtype"] == np.uint8 and self.output["dtype"] == np.float32
        assert tuple(self.output["shape"]) == (1, 1, 17, 3)
        assert not len(self.input["quantization_parameters"]["scales"])
        assert not len(self.output["quantization_parameters"]["scales"])

    def pose(self, frame, box=None):
        h, w = frame.shape[:2]
        x0, y0, x1, y1 = box or (0, 0, w, h)
        crop = frame[y0:y1, x0:x1]
        ch, cw = crop.shape[:2]
        scale = self.size / max(cw, ch)
        nw, nh = round(cw * scale), round(ch * scale)
        left, top = (self.size - nw) // 2, (self.size - nh) // 2
        image = np.zeros((1, self.size, self.size, 3), dtype=np.uint8)
        image[0, top:top+nh, left:left+nw] = cv2.resize(cv2.cvtColor(crop, cv2.COLOR_BGR2RGB), (nw, nh))
        self.model.set_tensor(self.input["index"], image)
        self.model.invoke()
        raw = self.model.get_tensor(self.output["index"]).reshape(17, 3)
        # The frozen inverse uses a 192 pixel model canvas. Convert Thunder
        # letterbox dimensions to that unit without changing normalized joints.
        transform = tuple(value * 192 / self.size for value in (left, top, nw, nh))
        return map_pose(raw, transform, (x0, y0, x1, y1), frame.shape)


def box_overlap(boxes, track_box):
    intersection_wh = np.maximum(0, np.minimum(boxes[:, 2:], track_box[2:]) -
                                 np.maximum(boxes[:, :2], track_box[:2]))
    intersection = intersection_wh.prod(axis=1)
    union = (boxes[:, 2:] - boxes[:, :2]).prod(axis=1) + (
        track_box[2:] - track_box[:2]).prod() - intersection
    return intersection / np.maximum(union, 1e-9)


class YoloPose:
    size = 320

    def __init__(self, path):
        import onnxruntime as ort

        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        self.model = ort.InferenceSession(str(path), sess_options=options, providers=["CPUExecutionProvider"])
        self.input, = self.model.get_inputs()
        output, = self.model.get_outputs()
        assert self.input.shape == [1, 3, self.size, self.size]
        assert output.shape == [1, 56, 2100]

    def infer(self, bgr, previous_box, misses):
        h, w = bgr.shape[:2]
        ratio = self.size / max(h, w)
        nw, nh = round(w * ratio), round(h * ratio)
        left, top = (self.size - nw) // 2, (self.size - nh) // 2
        rgb = cv2.cvtColor(cv2.resize(bgr, (nw, nh)), cv2.COLOR_BGR2RGB)
        padded = np.full((self.size, self.size, 3), 114, np.uint8)
        padded[top:top+nh, left:left+nw] = rgb
        tensor = np.ascontiguousarray(padded.transpose(2, 0, 1)[None], dtype=np.float32) / np.float32(255)
        raw = self.model.run(None, {self.input.name: tensor})[0][0].T
        detections = raw[raw[:, 4] >= .25]
        if len(detections):
            sizes = detections[:, 2:4]
            corners = detections[:, :2] - sizes * .5
            keep = cv2.dnn.NMSBoxes(np.column_stack((corners, sizes)).tolist(),
                                    detections[:, 4].tolist(), .25, .45)
            kept = np.asarray(keep, dtype=np.int64).reshape(-1)
            detections = detections[kept]
            boxes = np.column_stack((corners[kept], (corners + sizes)[kept]))
            offset = np.array([left, top], dtype=np.float32)
            scale = np.array([nw / w, nh / h], dtype=np.float32)
            boxes = (boxes - np.tile(offset, 2)) / np.tile(scale, 2)
            if len(boxes):
                best = int(np.argmax(detections[:, 4]))
                matched = previous_box is not None
                if matched:
                    overlap = box_overlap(boxes, previous_box)
                    best = int(np.argmax(overlap))
                    matched = overlap[best] >= .1
                if matched or previous_box is None:
                    pose = detections[best, 5:].reshape(17, 3).copy()
                    pose[:, :2] = (pose[:, :2] - offset) / (nw, nh)
                    pose = pose[:, [1, 0, 2]]
                    if valid_pose(pose):
                        state = "tracked" if matched else "acquired"
                        return pose, boxes[best], 0, state, "yolo_person", None
                    misses += 1
                    return (pose, previous_box if misses < 3 else None, misses,
                            "temporarily_lost" if matched and misses < 3 else "untracked",
                            "yolo_person", None)
        misses += 1
        state = ("temporarily_lost" if misses < 3 else "lost") if previous_box is not None else "untracked"
        return np.zeros((17, 3), np.float32), previous_box if misses < 3 else None, misses, state, "no_detection", None


def input_frames(project, acceptance, row, indices):
    expected = {int(i) for i in indices if i >= 0}
    if row["dataset"] == "UPFALL":
        archive_path = acceptance / "media" / (row["id"] + "Camera1.zip")
        assert sha256(archive_path) == row["media_sha256"]
        with ZipFile(archive_path) as archive:
            for index, (_, name) in enumerate(camera_frames(archive)):
                if index in expected:
                    data = np.frombuffer(archive.read(name), np.uint8)
                    yield index, cv2.imdecode(data, cv2.IMREAD_COLOR)
    else:
        archive_path = project / "training_data/gmdcsa24" / (
            row["subject"] + "_" + str(row["label"]) + "_" + Path(row["path"]).name)
        assert sha256(archive_path) == row["media_sha256"]
        for index, _, _, decode in gmd_frames(row, project):
            if index in expected:
                yield index, decode()
                expected.remove(index)
                if not expected:
                    break


def review_ticks(row, times, indices):
    onset = row.get("usable_onset_seconds")
    if onset is None:
        targets = (times[len(times) // 4], times[len(times) // 2], times[3 * len(times) // 4])
    else:
        targets = (max(0, onset - .5), onset + .25, onset + .75, onset + 1.25)
    eligible = np.flatnonzero(indices >= 0)
    return {int(eligible[np.argmin(np.abs(times[eligible] - target))]) for target in targets}


def replay(args, row, frozen, acceptance, engine, review, warm):
    indices, times = frozen["frame_indices"], frozen["timestamps_seconds"]
    source = iter(input_frames(args.project, acceptance, row, indices))
    pose = np.zeros((len(times), 17, 3), np.float32)
    tracking, sources = [], []
    costs = np.zeros(len(times), float)
    valid = np.zeros(len(times), bool)
    previous_gray, box, misses = None, None, 3
    review_indices = review_ticks(row, times, indices) if review else set()
    views = []
    for tick, index in enumerate(indices):
        if index < 0:
            tracking.append("timestamp_gap")
            sources.append("none")
            misses += 1
            if misses >= 3:
                box, previous_gray = None, None
            continue
        source_idx, frame = next(source)
        if source_idx != index or frame is None:
            raise ValueError(f"Could not replay {row['id']} at index {index}")
        if not warm:
            for _ in range(5):
                if args.backend == "yolo":
                    engine.infer(frame, None, 3)
                else:
                    engine.pose(frame)
            warm = True
        start = time.perf_counter()
        if args.backend == "yolo":
            selected, box, misses, state, kind, crop = engine.infer(frame, box, misses)
        else:
            info = analyze_frame(frame, previous_gray, box, misses, engine, 2.0)
            selected, box, misses = info["selected"], info["track_box"], info["track_misses"]
            state, kind, crop = info["tracking"], info["source"], info["box"]
            previous_gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        pose[tick] = selected
        valid[tick] = valid_pose(pose[tick])
        costs[tick] = time.perf_counter() - start
        tracking.append(state)
        sources.append(kind)
        if tick in review_indices:
            name = f"{row['id']}_{tick:03d}.jpg"
            reason = frame_reason(pose[tick]) or "passes gate"
            if kind == "no_detection":
                reason = "no person detection"
            image = render_overlay(frame, pose[tick], f"{row['id']} {times[tick]:.2f}s | {reason}", crop)
            output = args.output / "overlays" / name
            if not cv2.imwrite(str(output), image, [cv2.IMWRITE_JPEG_QUALITY, 89]):
                raise RuntimeError(f"Could not save {output}")
            views.append(dict(file=name, tick=tick, time_seconds=float(times[tick]),
                              decoded_sha256=hashlib.sha256(frame.tobytes()).hexdigest(),
                              valid=bool(valid[tick]), reason=reason,
                              torso=pose[tick, [5, 6, 11, 12]].tolist()))
    if args.backend == "lightning":
        np.testing.assert_array_equal(pose, frozen["keypoints"])
        np.testing.assert_array_equal(tracking, frozen["tracking_state"])
        np.testing.assert_array_equal(sources, frozen["pose_source"])
    arrays = dict(keypoints=pose, timestamps_seconds=times, frame_indices=indices,
                  valid=valid, tracking_state=np.asarray(tracking), pose_source=np.asarray(sources),
                  pose_wall_seconds=costs)
    onset = row.get("usable_onset_seconds") if row["label"] else None
    event_ticks, event_valid = 0, 0
    gates = Counter()
    for tick in range(4, len(times)):
        in_event = onset is not None and onset <= times[tick] <= onset + 2
        sl = slice(tick-4, tick+1)
        if not valid[tick]:
            reason = "missing_current_frame" if indices[tick] < 0 else "invalid_current_pose"
        elif feature_window(pose[sl], times[sl], valid[sl], arrays["tracking_state"][sl]) is None:
            reason = "insufficient_history"
        else:
            reason = "scoreable"
        gates[reason] += 1
        if in_event:
            event_ticks += 1
            event_valid += int(reason == "scoreable")
    meta = dict(row, valid_frames=int(valid.sum()), pose_coverage=float(valid.mean()),
                scoreability=dict(gates), event_ticks=event_ticks, event_scoreable=event_valid)
    return meta, arrays, views


def job_rows(args, protocol, acceptance):
    gmd_subjects = {"selection": {"3"}, "train": {"1", "2"}, "evaluation": {"4"}}
    cache = args.baseline / ("pose_test" if args.phase == "evaluation" else "pose_dev")
    result = [(row, cache) for row in load_json(cache / "recordings.json")
              if row["dataset"] == "GMDCSA24" and row["subject"] in gmd_subjects[args.phase]]
    if args.phase == "selection":
        allowlist = set(protocol["upfall_development_ids"])
        cache = acceptance / "pose_available_20261121"
        upfall = [row for row in load_json(cache / "recordings.json") if row["id"] in allowlist]
        assert {row["id"] for row in upfall} == allowlist
        result += [(row, cache) for row in upfall]
    counts = {"selection": 13, "train": 16, "evaluation": 8}
    assert len(result) == counts[args.phase] and len({row["id"] for row, _ in result}) == len(result)
    return result


def run(args):
    cv2.setNumThreads(1)
    protocol = load_json(args.protocol)
    args.output.mkdir()
    selection = args.phase == "selection"
    if selection:
        (args.output / "overlays").mkdir()
    acceptance = args.baseline / "acceptance_upfall_20261121"
    packages = dict(lightning=MoveNet, thunder=Thunder, yolo=YoloPose)
    marker = dict(backend=args.backend, weights_sha256=sha256(args.weights), weights_bytes=args.weights.stat().st_size,
                  phase=args.phase, protocol_sha256=sha256(args.protocol),
                  source_sha256=sha256(Path(__file__)), deploy=False)
    save_json(args.output / "start.json", marker)
    engine = packages[args.backend](args.weights)
    rows, views, costs = [], {}, []
    for row, cache in job_rows(args, protocol, acceptance):
        keys = ("frame_indices", "timestamps_seconds", "keypoints", "tracking_state", "pose_source")
        with np.load(cache / f"{row['id']}.npz", allow_pickle=False) as data:
            frozen = {key: data[key] for key in keys}
        meta, arrays, overlays = replay(args, row, frozen, acceptance, engine, selection, warm=bool(rows))
        costs.extend(arrays["pose_wall_seconds"][arrays["frame_indices"] >= 0].tolist())
        rows.append(meta)
        views[row["id"]] = overlays
        np.savez_compressed(args.output / f"{row['id']}.npz", **arrays)
    save_json(args.output / "recordings.json", rows)
    if selection:
        save_json(args.output / "overlay_index.json", views)
    summary = dict(**marker, n_frames=len(costs), peak_process_rss_mib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1024,
                   extractions_ms=dict(zip(("median", "p95", "max"), (np.quantile(costs, [.5, .95, 1]) * 1000).tolist())),
                   cohorts={})
    for dataset in sorted({r["dataset"] for r in rows}):
        clips = [row for row in rows if row["dataset"] == dataset]
        summary["cohorts"][dataset] = dict(recordings=len(clips), valid_poses=sum(r["valid_frames"] for r in clips),
            sampled_frames=sum(r["sampled_frames"] for r in clips),
            scoreable_windows=sum(r["scoreability"].get("scoreable", 0) for r in clips),
            windows=sum(sum(r["scoreability"].values()) for r in clips),
            event_scoreable=sum(r["event_scoreable"] for r in clips), event_ticks=sum(r["event_ticks"] for r in clips))
    save_json(args.output / "summary.json", summary)
    print(json.dumps(summary), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", choices=("lightning", "thunder", "yolo"), required=True)
    parser.add_argument("--phase", choices=("selection", "train", "evaluation"), required=True)
    for name in ("project", "baseline", "weights", "protocol", "output"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    run(parser.parse_args())
