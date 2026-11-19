"""Generate a fictional recorder NPZ and exercise the real staging command."""
import argparse
from pathlib import Path
import subprocess
import sys

import numpy as np

TOOLS = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS.parent / "vitalmind_pc_receiver"))
from receive_vitalmind import FiveSecondWindows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="New output directory")
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Choose a new output directory.")

    print("Fictional fixture: a generated tone, one fabricated oximeter reading, no classifier.", flush=True)
    session = args.output / "session_synthetic_demo"
    windows = session / "windows"
    windows.mkdir(parents=True)
    start, rate = 1_792_526_400_000_000, 44_100
    writer = FiveSecondWindows(session)
    writer.configure_audio(dict(source="synthetic_test_tone", channels=1, sample_rate_hz=rate,
                                capture_sample_bits=16, timing_basis="synthetic_fixture"))
    tone = np.sin(np.arange(rate * 5) * (2 * np.pi * 440 / rate))
    writer.add_regular_samples("audio", start, rate, (tone * 2000).astype(np.int32)[:, None] << 8)
    writer.add_vital_reading(dict(timestamp_us=start + 4_000_000, reading_id=1,
                                  heart_rate_bpm=73, spo2_percent=98, valid=True, status="valid",
                                  source="control_d", timing_basis="esp32_ble_receive"))
    writer.flush_all()
    sys.stdout.flush()
    return subprocess.call([sys.executable, str(TOOLS / "stage_recording.py"),
                            str(windows / f"window_{start}.npz"),
                            "--output", str(args.output / "staged")])


if __name__ == "__main__":
    sys.exit(main())
