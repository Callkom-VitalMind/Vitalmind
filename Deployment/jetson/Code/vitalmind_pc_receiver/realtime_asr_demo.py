#!/usr/bin/env python3
"""
VitalMind Real-Time ASR Terminal Demo (ALSA/arecord version)
=============================================================
Works on Jetson Orin without needing sounddevice/pulseaudio setup.
Uses arecord to capture audio in chunks, then runs whisper-small.en for transcription.

Usage:
  cd /mnt/ssd/vitalmind
  python3 Code/vitalmind_pc_receiver/realtime_asr_demo.py

  # With specific mic card (default: card 1 = Brio 100):
  python3 Code/vitalmind_pc_receiver/realtime_asr_demo.py --card 1

  # Use USB PnP mic (card 0, if not busy):
  python3 Code/vitalmind_pc_receiver/realtime_asr_demo.py --card 0

  # Use tiny model (1.3s per chunk, faster):
  python3 Code/vitalmind_pc_receiver/realtime_asr_demo.py --model tiny

  # Use small model (better accuracy):
  python3 Code/vitalmind_pc_receiver/realtime_asr_demo.py --model small

Press Ctrl+C to stop.
"""

import argparse
import os
import sys
import time
import subprocess
import threading
import queue
import shutil
import tempfile
from datetime import datetime

# ─── Paths ────────────────────────────────────────────────────────────────────
WHISPER_CLI = "/mnt/ssd/vitalmind/tools/whisper.cpp/build/bin/whisper-cli"
MODELS_DIR  = "/mnt/ssd/vitalmind/models"

MODEL_FILES = {
    "tiny":  "ggml-tiny.en.bin",
    "small": "ggml-small.en.bin",
    "base":  "ggml-base.en.bin",
}

# ─── Terminal colours ─────────────────────────────────────────────────────────
GREEN  = "\033[92m"
YELLOW = "\033[93m"
CYAN   = "\033[96m"
BOLD   = "\033[1m"
RESET  = "\033[0m"
GRAY   = "\033[90m"
RED    = "\033[91m"


def parse_args():
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--model",   default="small", choices=list(MODEL_FILES.keys()),
                   help="Whisper model (default: small)")
    p.add_argument("--card",    default=1, type=int,
                   help="ALSA card number for microphone (default: 1 = Brio 100)")
    p.add_argument("--device",  default=0, type=int,
                   help="ALSA device number (default: 0)")
    p.add_argument("--rate",    default=16000, type=int,
                   help="Sample rate Hz (default: 16000)")
    p.add_argument("--chunk",   default=5.0, type=float,
                   help="Seconds per transcription chunk (default: 5.0)")
    p.add_argument("--threads", default=6, type=int,
                   help="CPU threads for whisper (default: 6)")
    p.add_argument("--list-cards", action="store_true",
                   help="Show ALSA capture cards and exit")
    return p.parse_args()


def list_alsa_cards():
    r = subprocess.run(["arecord", "-l"], capture_output=True, text=True)
    print(r.stdout or r.stderr)


def banner(model, card, chunk):
    w = 65
    print(f"\n{BOLD}{CYAN}{'━'*w}{RESET}")
    print(f"{BOLD}{CYAN}  🎙  VitalMind  •  Real-Time ASR Demo  •  whisper-{model}  🎙{RESET}")
    print(f"{BOLD}{CYAN}{'━'*w}{RESET}")
    print(f"{YELLOW}  Mic card  : {BOLD}plughw:{card},0{RESET}")
    print(f"{YELLOW}  Model     : {BOLD}whisper-{model}.en{RESET}")
    print(f"{YELLOW}  Chunk size: {chunk}s  |  Press {BOLD}Ctrl+C{RESET}{YELLOW} to stop{RESET}")
    print(f"{CYAN}{'━'*w}{RESET}\n")


def transcribe(wav_path, model_path, threads):
    """Run whisper-cli and return cleaned transcript."""
    cmd = [
        WHISPER_CLI,
        "-m", model_path,
        "-f", wav_path,
        "-t", str(threads),
        "-l", "en",
        "--no-timestamps",
    ]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        lines = []
        for line in r.stdout.splitlines():
            line = line.strip()
            if not line:
                continue
            # skip whisper internal messages
            if any(line.startswith(x) for x in
                   ["whisper_", "main:", "system_info", "read_audio", "ggml_"]):
                continue
            # strip timestamps like [00:00:00.000 --> 00:00:05.000]
            if line.startswith("[") and "-->" in line:
                parts = line.split("]", 1)
                if len(parts) > 1:
                    text = parts[1].strip()
                    if text:
                        lines.append(text)
            else:
                lines.append(line)
        return " ".join(lines).strip()
    except subprocess.TimeoutExpired:
        return "[TIMEOUT — Jetson under load]"
    except Exception as e:
        return f"[ERROR: {e}]"


def record_chunk(card, device, rate, chunk_secs, out_path):
    """Record a WAV chunk using arecord. Returns True on success."""
    cmd = [
        "arecord",
        f"-D", f"plughw:{card},{device}",
        "-f", "S16_LE",
        "-r", str(rate),
        "-c", "1",
        "-d", str(int(chunk_secs)),
        out_path,
    ]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=chunk_secs + 5)
        return r.returncode == 0
    except subprocess.TimeoutExpired:
        return False


def chunk_worker(card, device, rate, chunk_secs, audio_q, stop_evt):
    """Producer: records chunks and puts WAV paths into the queue."""
    tmpdir = tempfile.mkdtemp(prefix="vitalmind_asr_")
    n = 0
    try:
        while not stop_evt.is_set():
            n += 1
            wav_path = os.path.join(tmpdir, f"chunk_{n:04d}.wav")
            ok = record_chunk(card, device, rate, chunk_secs, wav_path)
            if ok and os.path.isfile(wav_path) and os.path.getsize(wav_path) > 1000:
                try:
                    audio_q.put_nowait((wav_path, time.time()))
                except queue.Full:
                    # Jetson busy — discard oldest
                    try:
                        old_path, _ = audio_q.get_nowait()
                        try:
                            os.unlink(old_path)
                        except OSError:
                            pass
                    except queue.Empty:
                        pass
                    try:
                        audio_q.put_nowait((wav_path, time.time()))
                    except queue.Full:
                        try:
                            os.unlink(wav_path)
                        except OSError:
                            pass
            elif os.path.isfile(wav_path):
                try:
                    os.unlink(wav_path)
                except OSError:
                    pass
            if stop_evt.is_set():
                break
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def inference_worker(audio_q, model_path, threads, stop_evt):
    """Consumer: takes WAV paths, transcribes, prints results."""
    chunk_num = 0
    while not stop_evt.is_set():
        try:
            wav_path, capture_ts = audio_q.get(timeout=1.0)
        except queue.Empty:
            continue

        chunk_num += 1
        ts = datetime.fromtimestamp(capture_ts).strftime("%H:%M:%S")

        t0 = time.time()
        print(f"  {GRAY}[{ts}] #{chunk_num:03d} ⏳ transcribing…{RESET}",
              end="\r", flush=True)

        text = transcribe(wav_path, model_path, threads)
        elapsed = time.time() - t0

        try:
            os.unlink(wav_path)
        except OSError:
            pass

        # Print result
        if text and not text.startswith("["):
            print(f"  {GREEN}[{ts}]{RESET} {BOLD}{text}{RESET}"
                  f"  {GRAY}({elapsed:.1f}s){RESET}        ", flush=True)
        elif "(no speech" in text.lower() or not text:
            print(f"  {GRAY}[{ts}] #{chunk_num:03d} 🔇 no speech  ({elapsed:.1f}s){RESET}        ",
                  flush=True)
        else:
            print(f"  {YELLOW}[{ts}] #{chunk_num:03d} {text}{RESET}  {GRAY}({elapsed:.1f}s){RESET}        ",
                  flush=True)


def warmup(model_path, threads):
    """Warm up whisper on a silent clip to load the model into memory."""
    print(f"  {YELLOW}⚙  Loading whisper model… (first load ~0.3s){RESET}", flush=True)
    # Create a 1s silent WAV
    import struct
    import wave
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
        warmup_path = tf.name
    with wave.open(warmup_path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(struct.pack("<16000h", *([0]*16000)))
    t0 = time.time()
    text = transcribe(warmup_path, model_path, threads)
    os.unlink(warmup_path)
    print(f"  {GREEN}✓  Model ready in {time.time()-t0:.2f}s{RESET}", flush=True)


def main():
    args = parse_args()

    if args.list_cards:
        list_alsa_cards()
        return

    model_fname = MODEL_FILES.get(args.model)
    model_path  = os.path.join(MODELS_DIR, model_fname)

    if not os.path.isfile(WHISPER_CLI):
        print(f"{RED}[ERROR] whisper-cli not found: {WHISPER_CLI}{RESET}")
        sys.exit(1)
    if not os.path.isfile(model_path):
        print(f"{RED}[ERROR] Model not found: {model_path}{RESET}")
        sys.exit(1)

    banner(args.model, args.card, args.chunk)
    warmup(model_path, args.threads)

    print(f"  {CYAN}🎙  Listening… (speak into the microphone now){RESET}\n", flush=True)

    audio_q  = queue.Queue(maxsize=3)
    stop_evt = threading.Event()

    rec_thread = threading.Thread(
        target=chunk_worker,
        args=(args.card, args.device, args.rate, args.chunk, audio_q, stop_evt),
        daemon=True,
    )
    inf_thread = threading.Thread(
        target=inference_worker,
        args=(audio_q, model_path, args.threads, stop_evt),
        daemon=True,
    )

    rec_thread.start()
    inf_thread.start()

    try:
        while True:
            time.sleep(0.1)
    except KeyboardInterrupt:
        print(f"\n\n  {YELLOW}⏹  Stopping…{RESET}", flush=True)
    finally:
        stop_evt.set()
        rec_thread.join(timeout=8)
        inf_thread.join(timeout=5)
        print(f"  {GREEN}✓  VitalMind ASR demo stopped cleanly.{RESET}\n", flush=True)


if __name__ == "__main__":
    main()
