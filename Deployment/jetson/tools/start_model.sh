#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p runtime/tmp runtime/cache runtime/cuda models/ollama evidence
if [ -f runtime/ollama.pid ] && kill -0 "$(cat runtime/ollama.pid)" 2>/dev/null; then
  echo "Project model server already running"; exit 0
fi
# Avoid creating a new SSH-style Ollama identity outside the project.
test -f /home/sarcs/.ollama/id_ed25519
.venv/bin/python -B -c 'import socket; s=socket.socket(); assert s.connect_ex(("127.0.0.1",11435)) != 0, "Port 11435 already occupied"; s.close()'
nohup env OLLAMA_HOST=127.0.0.1:11435 OLLAMA_MODELS="$PWD/models/ollama" OLLAMA_NO_CLOUD=1 OLLAMA_NUM_PARALLEL=1 OLLAMA_MAX_LOADED_MODELS=1 OLLAMA_MAX_QUEUE=4 TMPDIR="$PWD/runtime/tmp" XDG_CACHE_HOME="$PWD/runtime/cache" CUDA_CACHE_PATH="$PWD/runtime/cuda" ollama serve >> evidence/ollama_server.log 2>&1 < /dev/null &
echo "$!" > runtime/ollama.pid
echo "Project Ollama PID $(cat runtime/ollama.pid), loopback port 11435"
