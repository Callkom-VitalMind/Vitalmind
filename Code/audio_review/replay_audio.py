"""Stage audio findings for one saved VitalMind window; no live devices or network."""
import argparse
import copy
import hashlib
import json
import math
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from zipfile import ZipFile

import numpy as np

MODEL_RATE = 16_000
BLOCK_FRAMES = 15_600
HOP_FRAMES = 7_680
PCM_LIMIT = 2**23
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


@dataclass
class AudioWindow:
    start_us: int
    end_us: int
    rate: int
    source: str
    timing_basis: str
    samples: np.ndarray
    times_us: np.ndarray
    session_id: str
    close_reason: str


def load_window(path):
    path = Path(path)
    if path.parent.name != "windows" or not path.parent.parent.name.startswith("session_"):
        raise ValueError("Keep the recording in its original session_*/windows/ directory.")
    with np.load(path, allow_pickle=False) as data:
        def scalar(key, default=None):
            return data[key].item() if key in data else default

        key = "audio_int24_in_int32"
        if key not in data:
            key = "audio_stereo_int24_in_int32"
        audio = data[key]
        times = data["audio_timestamp_unix_us"]
        start = scalar("window_start_unix_us")
        end = scalar("window_end_unix_us")
        rate = scalar("audio_sample_rate_hz")
        source = scalar("audio_source", "recorded_microphone_unspecified")
        timing = scalar("audio_timing_basis", "unknown")
        channels = scalar("audio_channels")
        stored_session = scalar("capture_session_id", path.parent.parent.name)
        close_reason = scalar("window_close_reason", "legacy_unknown")
    if stored_session != path.parent.parent.name:
        raise ValueError("Recording directory does not match the stored capture session ID.")
    if close_reason not in {"watermark", "pending_limit", "shutdown", "legacy_unknown"}:
        raise ValueError("Unrecognized recording close reason.")
    if (type(start) is not int or type(end) is not int or start < 0
            or end - start != 5_000_000 or start % 5_000_000):
        raise ValueError("Expected a five-second, epoch-aligned recorder window.")
    if path.name != f"window_{start}.npz":
        raise ValueError("Recording filename does not match its window start.")
    if (audio.ndim != 2 or audio.shape[1] not in (1, 2)
            or audio.dtype.kind != "i" or audio.dtype.itemsize != 4
            or times.shape != (len(audio),) or times.dtype.kind != "i"
            or times.dtype.itemsize != 8):
        raise ValueError("Expected signed int24-in-int32 frames and one int64 timestamp per frame.")
    if channels is not None and channels != audio.shape[1]:
        raise ValueError("Recorded channel count does not match the sample array.")
    if (type(rate) is not int or not 1 <= rate <= 192_000
            or len(audio) > rate * 6):
        raise ValueError("Invalid sample rate or unexpectedly large recording.")
    if not all(isinstance(x, str) and x.strip() for x in (source, timing)):
        raise ValueError("Invalid audio source or timing metadata.")
    if len(times) and (times.min() < start or times.max() >= end):
        raise ValueError("Some audio samples are outside the recorded window.")
    if len(audio) and (audio.min() < -PCM_LIMIT or audio.max() >= PCM_LIMIT):
        raise ValueError("Sample values do not fit the recorded signed 24-bit scale.")
    return AudioWindow(start, end, rate, source, timing, audio, times,
                       stored_session, close_reason)


class Yamnet:
    """Adapter for Google's float32 MediaPipe YAMNet Lite artifact."""
    def __init__(self, model, threads=2):
        from ai_edge_litert.interpreter import Interpreter

        self.digest = hashlib.sha256(model.read_bytes()).hexdigest()
        self.processor_id = "yamnet_lite_sha256:" + self.digest
        # Use labels embedded in the actual artifact, not a guessed class index.
        with ZipFile(model) as metadata:
            maps = []
            for member in metadata.infolist():
                if member.file_size > 100_000 or not member.filename.endswith(".txt"):
                    continue
                labels = metadata.read(member).decode("utf-8").splitlines()
                cough = [i for i, v in enumerate(labels) if v.strip().casefold() == "cough"]
                if len(labels) == 521 and len(cough) == 1:
                    maps.append(cough[0])
        if len(set(maps)) != 1:
            raise ValueError("YAMNet artifact has no unambiguous embedded Cough label map.")
        self.cough_index = maps[0]
        self.model = Interpreter(model_path=str(model), num_threads=threads)
        self.model.allocate_tensors()
        inputs = self.model.get_input_details()
        outputs = self.model.get_output_details()
        if (len(inputs) != 1 or inputs[0]["dtype"] != np.float32
                or tuple(inputs[0]["shape"]) not in {(BLOCK_FRAMES,), (1, BLOCK_FRAMES)}):
            raise ValueError("Expected a single float32 input of 15,600 audio samples.")
        matches = [o for o in outputs if o["dtype"] == np.float32
                   and tuple(o["shape"]) in {(521,), (1, 521)}]
        if len(matches) != 1:
            raise ValueError("Expected a unique float32 YAMNet scores output of size 521.")
        self.input, self.output = inputs[0], matches[0]

    def score(self, mono):
        self.model.set_tensor(self.input["index"], mono.reshape(self.input["shape"]))
        self.model.invoke()
        return float(self.model.get_tensor(self.output["index"]).reshape(-1)[self.cough_index])


def replay(window, scorer=None, threshold=None):
    """Return schema-compatible audio facts and a separate debug audit."""
    if scorer is not None and (threshold is None or not math.isfinite(threshold)
                               or not 0 < threshold <= 1):
        raise ValueError("Use an explicit detector score threshold in (0, 1].")
    frames = len(window.samples)
    signal = {
        "source": window.source, "available": bool(frames), "quality": "not_assessed",
        "sample_rate_hz": window.rate if frames else None, "coverage_fraction": None,
        "channels": window.samples.shape[1] if frames else None,
        "processing_status": "not_run", "processor_id": None,
        # Overlapping classification blocks do not establish a distinct cough count.
        "features": {"cough_event_count": None}, "findings": [],
    }
    audit = {
        "capture_session_id": window.session_id,
        "window_start_unix_us": window.start_us, "window_end_unix_us": window.end_us,
        "window_close_reason": window.close_reason,
        "timing_basis": window.timing_basis, "cross_stream_alignment": "unverified",
        "recorded_frames": frames, "threshold": threshold, "scored_blocks": [],
    }
    if not frames:
        audit["reason"] = "audio_missing"
        return signal, audit
    period = 1_000_000 / window.rate
    steps = np.diff(window.times_us)
    if np.any(steps < period / 2):
        audit["reason"] = "timestamp_overlap_or_nonmonotonic"
        signal.update(quality="poor", processing_status="insufficient_signal")
        return signal, audit
    # Split rather than pad or join across missing samples.
    edges = np.r_[0, np.flatnonzero(steps > period * 1.5) + 1, frames]
    spans = list(zip(edges[:-1], edges[1:]))
    covered = sum(min(window.end_us, float(window.times_us[b - 1]) + period)
                  - float(window.times_us[a]) for a, b in spans)
    signal["coverage_fraction"] = min(1.0, covered / (window.end_us - window.start_us))
    audit["continuous_spans"] = len(spans)
    # Engineering clipping screen only; this does not establish clinical quality.
    clipped = np.count_nonzero((window.samples <= -PCM_LIMIT + 256)
                               | (window.samples >= PCM_LIMIT - 256))
    audit["near_full_scale_fraction"] = clipped / window.samples.size
    if audit["near_full_scale_fraction"] > 0.01:
        audit["reason"] = "too_many_near_full_scale_samples"
        signal.update(quality="poor", processing_status="insufficient_signal")
        return signal, audit
    if scorer is None:
        audit["reason"] = "detector_not_requested"
        return signal, audit

    from scipy.signal import resample_poly

    # Sample-rate conversion changes the model copy only. Score complete blocks
    # inside one continuous span, with timing derived from the raw timestamps.
    factor = math.gcd(MODEL_RATE, window.rate)
    for a, b in spans:
        full_frames = (b - a) * MODEL_RATE // window.rate
        if full_frames < BLOCK_FRAMES:
            continue
        mono = window.samples[a:b].mean(axis=1, dtype=np.float32) / PCM_LIMIT
        mono = np.clip(resample_poly(mono, MODEL_RATE // factor, window.rate // factor),
                       -1.0, 1.0).astype(np.float32, copy=False)
        for pos in range(0, full_frames - BLOCK_FRAMES + 1, HOP_FRAMES):
            start_idx = a + pos * window.rate // MODEL_RATE
            stop_idx = a + ((pos + BLOCK_FRAMES) * window.rate - 1) // MODEL_RATE
            start_us = int(window.times_us[start_idx])
            end_us = min(window.end_us, int(window.times_us[stop_idx]) + math.ceil(period))
            score = float(scorer.score(mono[pos:pos + BLOCK_FRAMES]))
            if not math.isfinite(score) or not 0 <= score <= 1:
                raise ValueError("Detector returned a score outside [0, 1].")
            audit["scored_blocks"].append({
                "start_unix_us": start_us, "end_unix_us": end_us,
                "cough_like_score": score, "flagged": score >= threshold,
            })

    if not audit["scored_blocks"]:
        audit["reason"] = "no_complete_classifier_block"
        signal.update(processing_status="insufficient_signal")
        return signal, audit
    analyzed_us, last_end = 0, window.start_us
    for block in audit["scored_blocks"]:
        end = block["end_unix_us"]
        analyzed_us += max(0, end - max(last_end, block["start_unix_us"]))
        last_end = max(last_end, end)
    audit["analyzed_coverage_fraction"] = analyzed_us / (window.end_us - window.start_us)
    audit["processor_id"] = scorer.processor_id
    flagged = any(block["flagged"] for block in audit["scored_blocks"])
    signal.update(processing_status="processed", processor_id=scorer.processor_id)
    if flagged:
        signal["findings"] = [
            "Experimental audio detector flagged a cough-like sound in analyzed audio. "
            "Timing relative to vitals is unverified."
        ]
    else:
        signal["findings"] = [
            "No analyzed audio block crossed the experimental cough-like sound threshold."
        ]
    return signal, audit


def verify_snapshot(snapshot, window, review_session):
    """Bind separately minted recorder/preview IDs using a saved live snapshot."""
    session = snapshot.get("session")
    if snapshot.get("demo") is not False or not session or Path(session).name != window.session_id:
        raise ValueError("Live snapshot does not identify this recording session.")
    rows = [row for row in snapshot.get("review_windows", [])
            if row["session_id"] == review_session
            and row["window_start_unix_us"] == window.start_us
            and row["window_end_unix_us"] == window.end_us and row["complete"] is True]
    if len(rows) != 1:
        raise ValueError("Live snapshot does not contain the matching finalized review window.")
    audio = rows[0]["audio"]
    if audio["sample_count"] != len(window.samples):
        raise ValueError("Recorded and preview audio frame counts differ.")
    if len(window.samples) and (audio["sample_rate_hz"] != window.rate
                                or audio["channels"] != window.samples.shape[1]):
        raise ValueError("Recorded and preview audio formats differ.")


def attach_audio(record, window, audio, snapshot=None):
    """Only attach to the same window and session; never rewrite vitals."""
    info = record["window"]
    stamp = datetime.fromisoformat(info["end_time_utc"].replace("Z", "+00:00"))
    if stamp.utcoffset() != timezone.utc.utcoffset(None):
        raise ValueError("Review input must use UTC window timing.")
    delta = stamp - EPOCH
    end = (delta.days * 86400 + delta.seconds) * 1_000_000 + delta.microseconds
    if end != window.end_us or info["duration_s"] * 1_000_000 != window.end_us - window.start_us:
        raise ValueError("NPZ and review input are for different time intervals.")
    if snapshot is not None:
        verify_snapshot(snapshot, window, info["session_id"])
    elif info["session_id"] != window.session_id:
        raise ValueError("Recording and review session IDs differ; provide the matching saved live snapshot.")
    if record["signals"]["audio"]["processing_status"] == "processed":
        raise ValueError("Refusing to replace already-processed audio evidence.")
    enriched = copy.deepcopy(record)
    enriched["signals"]["audio"] = audio
    return enriched


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--window", required=True, type=Path, help="Recorded window_*.npz")
    parser.add_argument("--output", required=True, type=Path, help="New output directory")
    parser.add_argument("--model", type=Path, help="Local official float32 YAMNet Lite artifact")
    parser.add_argument("--threshold", type=float, help="Explicit experimental score threshold")
    parser.add_argument("--input", type=Path, help="Matching adapter-generated review input")
    parser.add_argument("--schema", type=Path, help="Existing AI-v1 schema, required with --input")
    parser.add_argument("--snapshot", type=Path, help="Saved /api/live response tying recorder and preview sessions")
    args = parser.parse_args()
    if bool(args.input) != bool(args.schema) or bool(args.model) != (args.threshold is not None):
        parser.error("Use --input with --schema, and --model with --threshold.")
    if args.snapshot and not args.input:
        parser.error("--snapshot requires --input and --schema.")
    if args.output.exists():
        parser.error("Choose a new output directory.")
    try:
        window = load_window(args.window)
        snapshot = json.loads(args.snapshot.read_text()) if args.snapshot else None
        if args.input:
            from jsonschema import Draft202012Validator
            validator = Draft202012Validator(json.loads(args.schema.read_text()))
            record = json.loads(args.input.read_text())
            validator.validate(record)
            # Verify pairing before spending time on inference.
            attach_audio(record, window, record["signals"]["audio"], snapshot)
        scorer = Yamnet(args.model) if args.model and len(window.samples) else None
        signal, audit = replay(window, scorer, args.threshold)
        outputs = {"audio_signal.json": signal, "audio_audit.json": audit}
        if args.input:
            enriched = attach_audio(record, window, signal, snapshot)
            validator.validate(enriched)
            audit["review_session_id"] = record["window"]["session_id"]
            audit["review_window_id"] = record["window"]["id"]
            audit["session_binding"] = "finalized_live_snapshot" if snapshot else "matching_session_id"
            outputs["review_input.json"] = enriched
        encoded = {name: json.dumps(value, indent=2, allow_nan=False) + "\n"
                   for name, value in outputs.items()}
        args.output.mkdir(parents=True, exist_ok=False)
        for name, content in encoded.items():
            (args.output / name).write_text(content)
    except Exception as exc:
        parser.exit(2, f"Audio replay failed: {exc}\n")
    print(f"Audio: {signal['processing_status']}; "
          f"{len(audit['scored_blocks'])} scored block(s). Wrote {args.output}")
    print("Cross-stream timing unverified. No MedGemma inference was requested.")


if __name__ == "__main__":
    main()
