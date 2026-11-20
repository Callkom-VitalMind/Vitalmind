#!/usr/bin/env python3
"""
VitalMind Health Sound Classifier
===================================
Detects coughs, sneezes, wheezes, and speech from audio.
Uses MFCC features + lightweight neural network (numpy only, no PyTorch needed).
Trained on ESC-50 health sounds + COUGHVID cough dataset.

Usage:
  cd /mnt/ssd/vitalmind

  # Download datasets and train (run once, ~10-20 min):
  python3 Code/vitalmind_pc_receiver/health_sound_classifier.py --train

  # Test on a WAV file:
  python3 Code/vitalmind_pc_receiver/health_sound_classifier.py --test /tmp/cough_test.wav

  # Live microphone mode (Ctrl+C to stop):
  python3 Code/vitalmind_pc_receiver/health_sound_classifier.py --live --card 1
"""

import argparse
import os
import sys
import json
import time
import wave
import struct
import math
import pickle
import subprocess
import tempfile
import shutil
import threading
import queue
from datetime import datetime
from pathlib import Path

# ─── Paths ───────────────────────────────────────────────────────────────────
PROJECT_ROOT   = "/mnt/ssd/vitalmind"
DATA_DIR       = os.path.join(PROJECT_ROOT, "training_data", "health_sounds")
MODEL_PATH     = os.path.join(PROJECT_ROOT, "models", "health_sound_model.pkl")
WHISPER_CLI    = os.path.join(PROJECT_ROOT, "tools/whisper.cpp/build/bin/whisper-cli")
WHISPER_MODEL  = os.path.join(PROJECT_ROOT, "models/ggml-small.en.bin")

# ─── Classes ──────────────────────────────────────────────────────────────────
# Maps dataset labels → our health event classes
CLASSES = ["cough", "sneeze", "wheeze", "breathing", "speech", "silence", "other"]

# ESC-50 category → our class
ESC50_MAP = {
    "coughing":          "cough",
    "sneezing":          "sneeze",
    "breathing":         "breathing",
    "snoring":           "breathing",
    "crying_baby":       "other",
    "clapping":          "other",
    "laughing":          "speech",
    "brushing_teeth":    "other",
}

# ─── Terminal colours ─────────────────────────────────────────────────────────
GREEN  = "\033[92m"
YELLOW = "\033[93m"
CYAN   = "\033[96m"
BOLD   = "\033[1m"
RESET  = "\033[0m"
GRAY   = "\033[90m"
RED    = "\033[91m"
MAGENTA = "\033[95m"


# ═══════════════════════════════════════════════════════════════════════════════
# AUDIO FEATURES
# ═══════════════════════════════════════════════════════════════════════════════

def load_wav_mono16k(path):
    """Load WAV, convert to mono float32 at 16 kHz."""
    with wave.open(path) as wf:
        rate    = wf.getframerate()
        chans   = wf.getnchannels()
        n       = wf.getnframes()
        raw     = wf.readframes(n)
    # Convert to float [-1, 1]
    samples = [s / 32768.0 for s in struct.unpack(f"<{n}h", raw)]
    # Mix to mono
    if chans > 1:
        samples = [sum(samples[i*chans:(i+1)*chans]) / chans
                   for i in range(len(samples) // chans)]
    # Resample to 16 kHz using simple linear interpolation
    if rate != 16000:
        ratio = 16000 / rate
        new_n = int(len(samples) * ratio)
        resampled = []
        for i in range(new_n):
            src = i / ratio
            lo  = int(src)
            hi  = min(lo + 1, len(samples) - 1)
            frac = src - lo
            resampled.append(samples[lo] * (1 - frac) + samples[hi] * frac)
        samples = resampled
    return samples


def framesig(sig, frame_len, frame_step):
    """Split signal into overlapping frames."""
    slen  = len(sig)
    nframes = 1 + (slen - frame_len) // frame_step
    frames = []
    for i in range(nframes):
        frames.append(sig[i*frame_step : i*frame_step + frame_len])
    return frames


def hamming(n):
    return [0.54 - 0.46 * math.cos(2 * math.pi * i / (n - 1)) for i in range(n)]


def fft_magnitude(frame):
    """Simple DFT magnitude (only positive frequencies)."""
    n = len(frame)
    # Zero-pad to next power of 2 for speed
    nfft = 1
    while nfft < n:
        nfft <<= 1
    # Apply hamming window
    h = hamming(n)
    x = [frame[i] * h[i] for i in range(n)] + [0.0] * (nfft - n)
    # Cooley-Tukey FFT
    def _fft(a):
        n = len(a)
        if n <= 1:
            return a
        even = _fft(a[0::2])
        odd  = _fft(a[1::2])
        T    = [math.e ** (complex(0, -2 * math.pi * k / n)) * odd[k] for k in range(n//2)]
        return [even[k] + T[k] for k in range(n//2)] + \
               [even[k] - T[k] for k in range(n//2)]
    X = _fft([complex(v) for v in x])
    return [abs(X[i]) for i in range(nfft // 2 + 1)]


def mel_filterbank(n_filters, n_fft, sr, fmin=0, fmax=None):
    """Compute triangular mel filterbank."""
    if fmax is None:
        fmax = sr / 2
    def hz2mel(f): return 2595 * math.log10(1 + f / 700)
    def mel2hz(m): return 700 * (10 ** (m / 2595) - 1)
    mel_lo = hz2mel(fmin)
    mel_hi = hz2mel(fmax)
    mel_pts = [mel_lo + i * (mel_hi - mel_lo) / (n_filters + 1)
               for i in range(n_filters + 2)]
    hz_pts = [mel2hz(m) for m in mel_pts]
    bin_pts = [int(h * (n_fft // 2 + 1) / (sr / 2) + 0.5) for h in hz_pts]
    fb = []
    for m in range(1, n_filters + 1):
        f = [0.0] * (n_fft // 2 + 1)
        for k in range(bin_pts[m-1], bin_pts[m]):
            f[k] = (k - bin_pts[m-1]) / (bin_pts[m] - bin_pts[m-1] + 1e-8)
        for k in range(bin_pts[m], bin_pts[m+1]):
            f[k] = (bin_pts[m+1] - k) / (bin_pts[m+1] - bin_pts[m] + 1e-8)
        fb.append(f)
    return fb


_MEL_CACHE = {}

def extract_mfcc(samples, sr=16000, n_mfcc=20, n_filters=40, frame_ms=25, step_ms=10):
    """Extract MFCC features, return mean and std over frames (40-dim vector)."""
    frame_len = int(sr * frame_ms / 1000)
    frame_step = int(sr * step_ms / 1000)
    # Pad if too short
    if len(samples) < frame_len:
        samples = samples + [0.0] * (frame_len - len(samples))
    frames = framesig(samples, frame_len, frame_step)
    if not frames:
        return [0.0] * (n_mfcc * 2)

    # Mel filterbank (cache for speed)
    cache_key = (n_filters, frame_len, sr)
    if cache_key not in _MEL_CACHE:
        _MEL_CACHE[cache_key] = mel_filterbank(n_filters, frame_len * 2, sr)
    fb = _MEL_CACHE[cache_key]

    mfcc_frames = []
    for frame in frames:
        mag = fft_magnitude(frame)
        # Mel energy
        mel_e = []
        for filt in fb:
            e = sum(filt[k] * mag[k] for k in range(min(len(filt), len(mag))))
            mel_e.append(math.log(e + 1e-10))
        # DCT
        n_mel = len(mel_e)
        coeffs = []
        for i in range(n_mfcc):
            c = sum(mel_e[j] * math.cos(math.pi * i * (j + 0.5) / n_mel)
                    for j in range(n_mel))
            coeffs.append(c)
        mfcc_frames.append(coeffs)

    # Compute mean and std over time frames
    n_frames = len(mfcc_frames)
    means = [sum(mfcc_frames[f][i] for f in range(n_frames)) / n_frames
             for i in range(n_mfcc)]
    stds  = [math.sqrt(sum((mfcc_frames[f][i] - means[i])**2
                           for f in range(n_frames)) / (n_frames + 1e-8))
             for i in range(n_mfcc)]
    return means + stds  # 40-dim


def extract_features(samples, sr=16000):
    """Full feature vector: MFCC + RMS + ZCR + spectral centroid."""
    # 1. MFCC (40 features)
    mfcc = extract_mfcc(samples, sr)

    # 2. RMS energy
    rms = math.sqrt(sum(s*s for s in samples) / (len(samples) + 1e-8))

    # 3. Zero crossing rate
    zcr = sum(1 for i in range(1, len(samples))
              if samples[i-1] * samples[i] < 0) / (len(samples) + 1e-8)

    # 4. Spectral centroid (using simple FFT)
    if len(samples) >= 512:
        frame = samples[:512]
        mag   = fft_magnitude(frame)
        total = sum(mag) + 1e-8
        centroid = sum(i * mag[i] for i in range(len(mag))) / total / len(mag)
    else:
        centroid = 0.5

    # 5. High-frequency energy ratio (coughs have lots of high-freq energy)
    if len(samples) >= 512:
        hf_e = sum(mag[len(mag)//2:]) / (sum(mag) + 1e-8)
    else:
        hf_e = 0.5

    return mfcc + [rms, zcr, centroid, hf_e]  # 44 features total


# ═══════════════════════════════════════════════════════════════════════════════
# LIGHTWEIGHT NEURAL NETWORK (pure numpy)
# ═══════════════════════════════════════════════════════════════════════════════

class MLP:
    """2-layer neural network, numpy only."""

    def __init__(self, n_in, n_hidden, n_out):
        import numpy as np
        scale = math.sqrt(2.0 / n_in)
        self.W1 = np.random.randn(n_in, n_hidden) * scale
        self.b1 = np.zeros(n_hidden)
        self.W2 = np.random.randn(n_hidden, n_out) * scale
        self.b2 = np.zeros(n_out)

    def relu(self, x):
        import numpy as np
        return np.maximum(0, x)

    def softmax(self, x):
        import numpy as np
        e = np.exp(x - x.max(axis=-1, keepdims=True))
        return e / e.sum(axis=-1, keepdims=True)

    def forward(self, X):
        import numpy as np
        self.X = X
        self.h = self.relu(X @ self.W1 + self.b1)
        self.out = self.softmax(self.h @ self.W2 + self.b2)
        return self.out

    def predict(self, X):
        import numpy as np
        return self.forward(np.array(X)).argmax(axis=-1)

    def predict_proba(self, X):
        import numpy as np
        return self.forward(np.array(X))

    def train(self, X, y, lr=0.01, epochs=200, batch=64):
        import numpy as np
        n = len(X)
        for epoch in range(epochs):
            idx = np.random.permutation(n)
            total_loss = 0
            for i in range(0, n, batch):
                xb = X[idx[i:i+batch]]
                yb = y[idx[i:i+batch]]
                # Forward
                out = self.forward(xb)
                # Cross-entropy loss
                loss = -np.log(out[np.arange(len(yb)), yb] + 1e-8).mean()
                total_loss += loss
                # Backward
                dout = out.copy()
                dout[np.arange(len(yb)), yb] -= 1
                dout /= len(yb)
                dW2 = self.h.T @ dout
                db2 = dout.sum(axis=0)
                dh  = dout @ self.W2.T * (self.h > 0)
                dW1 = self.X.T @ dh
                db1 = dh.sum(axis=0)
                # Update
                self.W2 -= lr * dW2
                self.b2 -= lr * db2
                self.W1 -= lr * dW1
                self.b1 -= lr * db1
            if epoch % 50 == 0 or epoch == epochs - 1:
                preds = self.predict(X)
                acc = (preds == y).mean() * 100
                print(f"  epoch {epoch+1:4d}/{epochs}  loss={total_loss/(n//batch+1):.4f}  acc={acc:.1f}%",
                      flush=True)


# ═══════════════════════════════════════════════════════════════════════════════
# DATASET DOWNLOAD & PREPARATION
# ═══════════════════════════════════════════════════════════════════════════════

def download_esc50(data_dir):
    """Download ESC-50 dataset (2000 audio clips, 50 classes)."""
    esc50_dir = os.path.join(data_dir, "ESC-50")
    if os.path.isdir(os.path.join(esc50_dir, "audio")):
        print(f"  [data] ESC-50 already downloaded.")
        return esc50_dir
    os.makedirs(esc50_dir, exist_ok=True)
    print(f"  [data] Downloading ESC-50 dataset (~600 MB)…")
    url = "https://github.com/karoldvl/ESC-50/archive/master.zip"
    zip_path = os.path.join(esc50_dir, "esc50.zip")
    r = subprocess.run(
        ["curl", "-fL", "--progress-bar", "-o", zip_path, url],
        timeout=600
    )
    if r.returncode != 0:
        raise RuntimeError("ESC-50 download failed")
    print("  [data] Extracting ESC-50…")
    subprocess.run(["unzip", "-q", zip_path, "-d", esc50_dir], timeout=120)
    # Flatten: move audio + meta into esc50_dir
    extracted = os.path.join(esc50_dir, "ESC-50-master")
    if os.path.isdir(extracted):
        shutil.move(os.path.join(extracted, "audio"), os.path.join(esc50_dir, "audio"))
        shutil.move(os.path.join(extracted, "meta"),  os.path.join(esc50_dir, "meta"))
        shutil.rmtree(extracted)
    os.unlink(zip_path)
    print("  [data] ESC-50 ready.")
    return esc50_dir


def download_coughvid(data_dir):
    """Download COUGHVID public subset (cough recordings with metadata)."""
    cv_dir = os.path.join(data_dir, "coughvid")
    if os.path.isdir(cv_dir) and len(os.listdir(cv_dir)) > 10:
        print("  [data] COUGHVID already downloaded.")
        return cv_dir
    os.makedirs(cv_dir, exist_ok=True)
    print("  [data] Downloading COUGHVID dataset from Zenodo (~1 GB)…")
    # Public Zenodo release (v3, 20k cough clips)
    url = "https://zenodo.org/record/7024894/files/public_dataset.zip"
    zip_path = os.path.join(cv_dir, "coughvid.zip")
    r = subprocess.run(
        ["curl", "-fL", "--progress-bar", "-o", zip_path, url],
        timeout=1800
    )
    if r.returncode != 0:
        print("  [warn] COUGHVID download failed — using ESC-50 only.")
        return None
    print("  [data] Extracting COUGHVID…")
    subprocess.run(["unzip", "-q", zip_path, "-d", cv_dir], timeout=300)
    os.unlink(zip_path)
    print("  [data] COUGHVID ready.")
    return cv_dir


def load_esc50_samples(esc50_dir, max_per_class=200):
    """Load ESC-50 health sound samples and extract features."""
    import csv
    meta_path = os.path.join(esc50_dir, "meta", "esc50.csv")
    audio_dir  = os.path.join(esc50_dir, "audio")
    if not os.path.isfile(meta_path):
        print(f"  [warn] ESC-50 meta not found: {meta_path}")
        return [], []

    # Build category → our class mapping
    rows = []
    with open(meta_path) as f:
        reader = csv.DictReader(f)
        for row in reader:
            cat = row["category"]
            if cat in ESC50_MAP:
                rows.append((row["filename"], ESC50_MAP[cat]))

    # Balance classes
    from collections import defaultdict
    by_class = defaultdict(list)
    for fname, cls in rows:
        by_class[cls].append(fname)

    X, y = [], []
    for cls, fnames in by_class.items():
        cls_idx = CLASSES.index(cls) if cls in CLASSES else CLASSES.index("other")
        count = 0
        for fname in fnames[:max_per_class]:
            path = os.path.join(audio_dir, fname)
            if not os.path.isfile(path):
                continue
            try:
                samples = load_wav_mono16k(path)
                feats   = extract_features(samples)
                X.append(feats)
                y.append(cls_idx)
                count += 1
            except Exception as e:
                pass
        print(f"  [data] ESC-50 {cls}: {count} samples")
    return X, y


def load_coughvid_samples(cv_dir, max_samples=2000):
    """Load COUGHVID cough samples."""
    if cv_dir is None or not os.path.isdir(cv_dir):
        return [], []
    cough_idx = CLASSES.index("cough")
    X, y = [], []
    # Find all webm/wav/ogg files
    audio_exts = {".wav", ".webm", ".ogg", ".flac"}
    for root, _, files in os.walk(cv_dir):
        for f in files:
            if Path(f).suffix.lower() in audio_exts and len(X) < max_samples:
                path = os.path.join(root, f)
                try:
                    # Convert non-WAV with ffmpeg if available
                    if not f.endswith(".wav"):
                        tmp = tempfile.mktemp(suffix=".wav")
                        r = subprocess.run(
                            ["ffmpeg", "-i", path, "-ar", "16000", "-ac", "1", "-f", "wav", tmp, "-y"],
                            capture_output=True, timeout=10
                        )
                        if r.returncode != 0:
                            continue
                        path = tmp
                    samples = load_wav_mono16k(path)
                    feats   = extract_features(samples)
                    X.append(feats)
                    y.append(cough_idx)
                    if path.endswith(".wav") and "tmp" in path:
                        try: os.unlink(path)
                        except: pass
                except Exception:
                    pass
    print(f"  [data] COUGHVID: {len(X)} cough samples")
    return X, y


def generate_synthetic_samples():
    """Generate synthetic silence and simple noise samples to pad training set."""
    import math, random
    X, y = [], []
    silence_idx = CLASSES.index("silence")
    # Silence: very low amplitude noise
    for _ in range(100):
        samples = [random.gauss(0, 0.001) for _ in range(16000 * 2)]
        X.append(extract_features(samples))
        y.append(silence_idx)
    print(f"  [data] Synthetic silence: 100 samples")
    return X, y


# ═══════════════════════════════════════════════════════════════════════════════
# TRAINING
# ═══════════════════════════════════════════════════════════════════════════════

def train_model(data_dir, model_path):
    import numpy as np
    import random

    print(f"\n{BOLD}{CYAN}=== VitalMind Health Sound Classifier Training ==={RESET}")
    os.makedirs(data_dir, exist_ok=True)

    # 1. Download datasets
    print(f"\n{YELLOW}[1/4] Downloading datasets…{RESET}")
    esc50_dir = download_esc50(data_dir)
    cv_dir    = download_coughvid(data_dir)

    # 2. Extract features
    print(f"\n{YELLOW}[2/4] Extracting audio features…{RESET}")
    X_esc, y_esc = load_esc50_samples(esc50_dir)
    X_cv,  y_cv  = load_coughvid_samples(cv_dir)
    X_syn, y_syn = generate_synthetic_samples()

    X_all = X_esc + X_cv + X_syn
    y_all = y_esc + y_cv + y_syn

    if len(X_all) < 10:
        print(f"{RED}[ERROR] Not enough training samples ({len(X_all)}). Check downloads.{RESET}")
        sys.exit(1)

    X = np.array(X_all, dtype=np.float32)
    y = np.array(y_all, dtype=np.int32)
    print(f"\n  Total samples: {len(X)}")
    for i, cls in enumerate(CLASSES):
        n = (y == i).sum()
        print(f"    {cls}: {n}")

    # 3. Normalize features
    print(f"\n{YELLOW}[3/4] Normalizing features…{RESET}")
    mean = X.mean(axis=0)
    std  = X.std(axis=0) + 1e-8
    X_norm = (X - mean) / std

    # Train/val split
    idx = np.random.permutation(len(X_norm))
    split = int(len(idx) * 0.85)
    X_train, X_val = X_norm[idx[:split]], X_norm[idx[split:]]
    y_train, y_val = y[idx[:split]], y[idx[split:]]

    # 4. Train MLP
    print(f"\n{YELLOW}[4/4] Training neural network…{RESET}")
    n_in     = X_train.shape[1]  # 44
    n_hidden = 128
    n_out    = len(CLASSES)      # 7
    print(f"  Architecture: {n_in} → {n_hidden} → {n_out}")
    print(f"  Train: {len(X_train)}  Val: {len(X_val)}\n")

    mlp = MLP(n_in, n_hidden, n_out)
    mlp.train(X_train, y_train, lr=0.005, epochs=300, batch=64)

    # Evaluate
    val_preds = mlp.predict(X_val)
    val_acc   = (val_preds == y_val).mean() * 100
    print(f"\n{GREEN}  Val accuracy: {val_acc:.1f}%{RESET}")

    # Per-class accuracy
    for i, cls in enumerate(CLASSES):
        mask = y_val == i
        if mask.sum() > 0:
            cls_acc = (val_preds[mask] == y_val[mask]).mean() * 100
            print(f"    {cls}: {cls_acc:.1f}% ({mask.sum()} samples)")

    # Save model
    os.makedirs(os.path.dirname(model_path), exist_ok=True)
    with open(model_path, "wb") as f:
        pickle.dump({
            "mlp":    mlp,
            "mean":   mean,
            "std":    std,
            "classes": CLASSES,
            "val_acc": val_acc,
        }, f)
    print(f"\n{GREEN}✓ Model saved → {model_path}{RESET}")
    return mlp, mean, std


# ═══════════════════════════════════════════════════════════════════════════════
# INFERENCE
# ═══════════════════════════════════════════════════════════════════════════════

def load_model(model_path):
    if not os.path.isfile(model_path):
        print(f"{RED}[ERROR] Model not found: {model_path}{RESET}")
        print(f"  Run with --train first to train the model.")
        sys.exit(1)
    with open(model_path, "rb") as f:
        data = pickle.load(f)
    return data["mlp"], data["mean"], data["std"], data.get("classes", CLASSES)


def classify_wav(wav_path, mlp, mean, std, classes):
    """Classify a WAV file, return (class, confidence, all_probs)."""
    import numpy as np
    samples = load_wav_mono16k(wav_path)
    feats   = np.array([extract_features(samples)], dtype=np.float32)
    feats_n = (feats - mean) / (std + 1e-8)
    probs   = mlp.predict_proba(feats_n)[0]
    pred    = probs.argmax()
    return classes[pred], float(probs[pred]), {c: float(p) for c, p in zip(classes, probs)}


def classify_samples(samples, mlp, mean, std, classes):
    """Classify raw float samples directly."""
    import numpy as np
    feats   = np.array([extract_features(samples)], dtype=np.float32)
    feats_n = (feats - mean) / (std + 1e-8)
    probs   = mlp.predict_proba(feats_n)[0]
    pred    = probs.argmax()
    return classes[pred], float(probs[pred]), {c: float(p) for c, p in zip(classes, probs)}


EVENT_EMOJI = {
    "cough":     "🤧",
    "sneeze":    "🤧",
    "wheeze":    "😮‍💨",
    "breathing": "💨",
    "speech":    "🗣️",
    "silence":   "🔇",
    "other":     "🔊",
}

ALERT_CLASSES = {"cough", "sneeze", "wheeze"}


def format_probs(probs):
    bars = []
    for cls, p in sorted(probs.items(), key=lambda x: -x[1]):
        bar = "█" * int(p * 20)
        bars.append(f"    {cls:12s} {bar:20s} {p*100:5.1f}%")
    return "\n".join(bars)


# ═══════════════════════════════════════════════════════════════════════════════
# LIVE MICROPHONE MODE
# ═══════════════════════════════════════════════════════════════════════════════

def record_chunk_alsa(card, device, rate, chunk_secs, out_path):
    cmd = ["arecord", f"-D", f"plughw:{card},{device}",
           "-f", "S16_LE", "-r", str(rate), "-c", "1",
           "-d", str(int(chunk_secs)), out_path]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=chunk_secs + 5)
        return r.returncode == 0
    except subprocess.TimeoutExpired:
        return False


def live_mode(card, device, rate, chunk_secs, mlp, mean, std, classes, with_whisper):
    w = 65
    print(f"\n{BOLD}{CYAN}{'━'*w}{RESET}")
    print(f"{BOLD}{CYAN}  🎙  VitalMind Health Sound Classifier  •  LIVE MODE  🎙{RESET}")
    print(f"{BOLD}{CYAN}{'━'*w}{RESET}")
    print(f"{YELLOW}  Mic: plughw:{card},{device}  |  Chunk: {chunk_secs}s  |  Ctrl+C to stop{RESET}")
    print(f"{CYAN}{'━'*w}{RESET}\n")
    print(f"  {CYAN}🎙  Listening… (make a sound or speak){RESET}\n", flush=True)

    tmpdir = tempfile.mkdtemp(prefix="vitalmind_cls_")
    n = 0
    try:
        while True:
            n += 1
            wav_path = os.path.join(tmpdir, f"chunk_{n:04d}.wav")
            ok = record_chunk_alsa(card, device, rate, chunk_secs, wav_path)
            if not ok or not os.path.isfile(wav_path):
                print(f"  {RED}[MIC] Recording error{RESET}", flush=True)
                continue

            ts = datetime.now().strftime("%H:%M:%S")
            t0 = time.time()
            cls, conf, probs = classify_wav(wav_path, mlp, mean, std, classes)
            elapsed = time.time() - t0

            emoji = EVENT_EMOJI.get(cls, "🔊")
            alert = f"{RED}{BOLD} ⚠ HEALTH EVENT DETECTED{RESET}" if cls in ALERT_CLASSES else ""
            conf_pct = conf * 100

            print(f"  {GREEN}[{ts}]{RESET} {BOLD}{emoji} {cls.upper()}{RESET}"
                  f"  {YELLOW}{conf_pct:.1f}%{RESET}{alert}"
                  f"  {GRAY}({elapsed:.2f}s){RESET}", flush=True)

            # Show confidence bars for top events
            if cls in ALERT_CLASSES or conf < 0.6:
                print(format_probs(probs), flush=True)
                print("", flush=True)

            # Optional: also run Whisper if speech detected
            if with_whisper and cls == "speech" and conf > 0.5:
                if os.path.isfile(WHISPER_CLI) and os.path.isfile(WHISPER_MODEL):
                    result = subprocess.run(
                        [WHISPER_CLI, "-m", WHISPER_MODEL, "-f", wav_path, "-t", "6", "-nt"],
                        capture_output=True, text=True, timeout=20
                    )
                    text = " ".join(
                        line.strip() for line in result.stdout.splitlines()
                        if line.strip() and not line.startswith(("whisper_", "main:", "system_info", "read_audio", "[00:0"))
                    ).strip()
                    if text:
                        print(f"    {CYAN}🗣️  Whisper: {BOLD}{text}{RESET}", flush=True)

            try:
                os.unlink(wav_path)
            except OSError:
                pass

    except KeyboardInterrupt:
        print(f"\n\n  {YELLOW}⏹  Stopping…{RESET}", flush=True)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
        print(f"  {GREEN}✓  Classifier stopped.{RESET}\n", flush=True)


# ═══════════════════════════════════════════════════════════════════════════════
# MAIN
# ═══════════════════════════════════════════════════════════════════════════════

def parse_args():
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--train",   action="store_true", help="Download data and train model")
    mode.add_argument("--test",    metavar="WAV",       help="Classify a WAV file")
    mode.add_argument("--live",    action="store_true", help="Live microphone classification")
    mode.add_argument("--record-and-classify", action="store_true",
                      help="Record one chunk and classify it immediately")
    p.add_argument("--card",    default=1, type=int,  help="ALSA card number (default: 1)")
    p.add_argument("--device",  default=0, type=int,  help="ALSA device number (default: 0)")
    p.add_argument("--rate",    default=16000, type=int)
    p.add_argument("--chunk",   default=3.0, type=float, help="Chunk size in seconds (default: 3)")
    p.add_argument("--model-path", default=MODEL_PATH)
    p.add_argument("--data-dir",   default=DATA_DIR)
    p.add_argument("--with-whisper", action="store_true",
                   help="Also run Whisper on detected speech chunks")
    return p.parse_args()


def main():
    args = parse_args()

    if args.train:
        train_model(args.data_dir, args.model_path)
        return

    if args.test:
        mlp, mean, std, classes = load_model(args.model_path)
        cls, conf, probs = classify_wav(args.test, mlp, mean, std, classes)
        emoji = EVENT_EMOJI.get(cls, "🔊")
        print(f"\n{BOLD}{emoji} Detected: {cls.upper()}  ({conf*100:.1f}% confidence){RESET}\n")
        print(format_probs(probs))
        print()
        return

    if args.record_and_classify:
        mlp, mean, std, classes = load_model(args.model_path)
        tmpdir = tempfile.mkdtemp()
        wav_path = os.path.join(tmpdir, "sample.wav")
        print(f"\n  {YELLOW}🎙  Recording {args.chunk}s… make a sound!{RESET}", flush=True)
        ok = record_chunk_alsa(args.card, args.device, args.rate, args.chunk, wav_path)
        if ok:
            cls, conf, probs = classify_wav(wav_path, mlp, mean, std, classes)
            emoji = EVENT_EMOJI.get(cls, "🔊")
            print(f"\n{BOLD}{emoji} Detected: {cls.upper()}  ({conf*100:.1f}% confidence){RESET}\n")
            print(format_probs(probs))
            print()
        else:
            print(f"  {RED}Recording failed{RESET}")
        shutil.rmtree(tmpdir, ignore_errors=True)
        return

    if args.live:
        mlp, mean, std, classes = load_model(args.model_path)
        live_mode(args.card, args.device, args.rate, args.chunk,
                  mlp, mean, std, classes, args.with_whisper)


if __name__ == "__main__":
    main()
