#!/usr/bin/env bash
# VitalMind Audio Training Setup — Jetson Orin (ARM64 / JetPack 5+)
# Run once from /mnt/ssd/vitalmind to install training dependencies.
# Usage: bash Code/vitalmind_pc_receiver/setup_audio_training.sh

set -euo pipefail

VENV_DIR="/mnt/ssd/vitalmind/.venv"
PYTHON="${VENV_DIR}/bin/python"
PIP="${VENV_DIR}/bin/pip"

echo "=== VitalMind Audio Training Setup ==="
echo "Python venv: ${VENV_DIR}"

# --- Create venv if missing ---
if [ ! -f "${PYTHON}" ]; then
    echo "[setup] Creating virtual environment …"
    python3 -m venv "${VENV_DIR}"
fi

echo "[setup] Upgrading pip …"
"${PIP}" install --upgrade pip wheel setuptools --quiet

# --- PyTorch for Jetson (JetPack 5.x has torch pre-installed in system) ---
# Try importing first; if missing, install CPU torch as fallback
echo "[setup] Checking PyTorch …"
if "${PYTHON}" -c "import torch; print('torch', torch.__version__, '| CUDA:', torch.cuda.is_available())" 2>/dev/null; then
    echo "[setup] PyTorch already available."
else
    echo "[setup] Installing PyTorch CPU (fallback — JetPack torch should be preferred) …"
    "${PIP}" install torch --index-url https://download.pytorch.org/whl/cpu --quiet
fi

# --- HuggingFace stack ---
echo "[setup] Installing Transformers / Datasets / Evaluate / Accelerate …"
"${PIP}" install \
    "transformers>=4.39.0" \
    "datasets>=2.18.0" \
    "evaluate>=0.4.0" \
    "accelerate>=0.27.0" \
    "jiwer>=3.0.3" \
    --quiet

# --- Audio stack ---
echo "[setup] Installing audio libraries …"
"${PIP}" install \
    soundfile \
    librosa \
    --quiet

# --- Already present but pin versions ---
echo "[setup] Installing project requirements …"
"${PIP}" install -r "/mnt/ssd/vitalmind/Code/vitalmind_pc_receiver/requirements.txt" --quiet 2>/dev/null || true

echo ""
echo "=== Setup complete ==="
"${PYTHON}" -c "
import torch, transformers, datasets, evaluate, jiwer, soundfile, librosa
print('torch:        ', torch.__version__, '| CUDA:', torch.cuda.is_available())
print('transformers: ', transformers.__version__)
print('datasets:     ', datasets.__version__)
print('evaluate:     ', evaluate.__version__)
print('jiwer:        ', jiwer.__version__)
print('soundfile:    ', soundfile.__version__)
print('librosa:      ', librosa.__version__)
print()
print('All packages OK!')
"

echo ""
echo "To start training, from /mnt/ssd/vitalmind run:"
echo "  nohup .venv/bin/python -B Code/vitalmind_pc_receiver/train_whisper.py 2>&1 | tee /mnt/ssd/vitalmind/training_log.txt &"
echo ""
echo "To watch training live:"
echo "  tail -f /mnt/ssd/vitalmind/training_log.txt"
