#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p models evidence
file=models/medgemma-1.5-4b-it.Q4_K_M.gguf
expected=ee5121f1b6ffda000f65bcf14b86a653f1beae2438663381f61980e3cf639454
if [ ! -f "$file" ]; then
 curl -fL --connect-timeout 20 --max-time 900 --retry 1 -C - -o "$file.partial" https://huggingface.co/mradermacher/medgemma-1.5-4b-it-GGUF/resolve/main/medgemma-1.5-4b-it.Q4_K_M.gguf
 printf '%s  %s\n' "$expected" "$file.partial" | sha256sum -c -
 mv "$file.partial" "$file"
fi
printf '%s  %s\n' "$expected" "$file" | sha256sum -c - > evidence/model_sha256_check.txt
bash tools/start_model.sh
for i in $(seq 1 30); do
 if curl -fsS http://127.0.0.1:11435/api/version > evidence/ollama_version.json; then break; fi
 sleep 1
done
OLLAMA_HOST=127.0.0.1:11435 ollama create vitalmind-medgemma -f models/Modelfile
OLLAMA_HOST=127.0.0.1:11435 ollama show --modelfile vitalmind-medgemma > evidence/model_effective.Modelfile
curl -fsS http://127.0.0.1:11435/api/tags > evidence/project_model_tags.json
.venv/bin/python -B run_review.py --check > evidence/model_environment_check.log 2>&1
echo MODEL_SETUP_VERIFIED
