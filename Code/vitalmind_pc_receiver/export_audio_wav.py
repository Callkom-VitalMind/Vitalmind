"""Export received audio consecutively; --preserve-gaps uses raw timestamps."""
import argparse
import json
from pathlib import Path
import wave
import numpy as np


def export_window(source, output, channel="stereo", normalize=False, preserve_gaps=False):
    with np.load(source, allow_pickle=False) as data:
        key = "audio_int24_in_int32" if "audio_int24_in_int32" in data else "audio_stereo_int24_in_int32"
        audio = data[key].astype(np.float64)
        timestamps = data["audio_timestamp_unix_us"].astype(np.int64)
        rate = int(data["audio_sample_rate_hz"])
        start = int(data["window_start_unix_us"])
        end = int(data["window_end_unix_us"])
    if not len(audio):
        return None
    if audio.ndim != 2 or audio.shape[1] not in (1, 2) or len(timestamps) != len(audio):
        raise ValueError("Audio samples/timestamps must match and have one or two channels")
    if channel == "right" and audio.shape[1] < 2:
        raise ValueError("This recording is mono; choose left (channel 1), mix, or stereo (native)")
    if rate <= 0 or end <= start:
        raise ValueError("Invalid sample rate or window duration")
    if channel not in ("stereo", "left", "right", "mix"):
        raise ValueError("Invalid audio channel")
    frame_count = int(round((end - start) * rate / 1_000_000)) if preserve_gaps else len(audio)
    if frame_count > 10_000_000:
        raise ValueError("Window is too large")
    indices = (np.rint((timestamps - start).astype(np.float64) * rate / 1_000_000).astype(np.int64)
               if preserve_gaps else np.arange(len(audio), dtype=np.int64))
    valid = (indices >= 0) & (indices < frame_count)
    if not valid.any():
        return None
    audio = audio[valid]
    audio -= audio.mean(axis=0, keepdims=True)
    timeline = np.zeros((frame_count, audio.shape[1]), dtype=np.float64)
    timeline[indices[valid]] = audio / 256.0  # Signed int24 -> signed int16 scale.
    if channel == "left":
        timeline = timeline[:, :1]
    elif channel == "right":
        timeline = timeline[:, 1:2]
    elif channel == "mix":
        timeline = timeline.mean(axis=1, keepdims=True)
    if normalize:
        peak = float(np.abs(timeline).max())
        if peak > 0:
            timeline *= 0.95 * 32767.0 / peak
    pcm = np.clip(np.rint(timeline), -32768, 32767).astype("<i2")
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(output), "wb") as wav:
        wav.setnchannels(pcm.shape[1])
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(pcm.tobytes())
    received_frames = len(np.unique(indices[valid]))
    metadata = dict(source=str(source), sample_rate_hz=rate, channels=pcm.shape[1],
        duration_s=frame_count / rate, received_frames=received_frames,
        missing_frames=frame_count - received_frames, normalized=normalize,
        window_start_unix_us=start,
        layout="timestamp_gaps" if preserve_gaps else "consecutive_received_samples",
        timestamp_gaps_preserved=preserve_gaps, capture_gaps_reconstructed=False)
    output.with_suffix(".json").write_text(json.dumps(metadata, indent=2))
    return metadata


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("session", type=Path, help="Capture session directory containing windows/")
    parser.add_argument("--output", type=Path, default=Path("wav"))
    parser.add_argument("--channel", choices=("stereo", "left", "right", "mix"), default="stereo")
    parser.add_argument("--normalize", action="store_true", help="Boost playback volume; also boosts noise")
    parser.add_argument("--preserve-gaps", action="store_true", help="Insert silence using raw timestamps; default joins received samples for playback")
    args = parser.parse_args()
    files = sorted((args.session / "windows").glob("window_*.npz"))
    if not files:
        parser.error("No window files found under the selected session/windows")
    count = 0
    for source in files:
        result = export_window(source, args.output / (source.stem + ".wav"), args.channel, args.normalize, args.preserve_gaps)
        if result is not None:
            count += 1
            print(f"{source.stem}.wav: {result['received_frames']} received frames, {result['missing_frames']} silent frames inserted ({result['layout']})")
    print(f"Exported {count} audio windows to {args.output}")


if __name__ == "__main__":
    main()
