#!/usr/bin/env bash
set -euo pipefail
umask 077

bundle=$(cd -- "$(dirname -- "$0")" && pwd)
observer="$bundle/runtime/video_prototype_v01.py"
pid_file="$bundle/runs/current.pid"

is_observer() {
  local pid=$1
  [[ "$pid" =~ ^[0-9]+$ && -r "/proc/$pid/cmdline" ]] &&
    tr '\0' '\n' < "/proc/$pid/cmdline" | grep -Fxq -- "$observer"
}

case "${1:-}" in
  start)
    expected_hash=${2:?Missing source manifest hash}
    python=${3:-python3}
    ort=${4:-}
    device=${5:-/dev/video0}
    cd "$bundle"
    actual=$(sha256sum SHA256SUMS)
    if [[ "${actual%% *}" != "$expected_hash" ]]; then
      echo 'Jetson release differs from the laptop bundle. Use a fresh VIDEO_REMOTE_DIR.' >&2
      exit 1
    fi
    sha256sum -c --quiet SHA256SUMS
    (cd models && sha256sum -c --quiet SHA256SUMS)
    command -v -- "$python" >/dev/null && command -v fuser >/dev/null && command -v flock >/dev/null && test -c "$device" || {
      echo "Required Jetson Python, fuser, flock or V4L2 camera unavailable ($device)." >&2
      exit 1
    }
    mkdir -p runs
    exec 9>runs/observer.lock
    flock -n 9 || { echo 'The v0.1.2 observer is already running.' >&2; exit 1; }
    if fuser -s "$device"; then
      echo 'Another process holds the camera.' >&2
      exit 1
    fi
    unset PYTHONPATH
    if [[ -n "$ort" ]]; then
      test -d "$ort" || { echo "ONNX Runtime module directory unavailable ($ort)." >&2; exit 1; }
      export PYTHONPATH="$ort"
    fi
    export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=2
    "$python" -B -c 'import cv2, numpy, onnxruntime, scipy, sys; actual = (sys.version.split()[0], cv2.__version__, numpy.__version__, scipy.__version__, onnxruntime.__version__); expected = ("3.10.12", "4.5.4", "1.26.4", "1.15.3", "1.20.1"); sys.exit(0 if actual == expected else f"Frozen Jetson runtime mismatch: {actual}")'
    run=$(mktemp -d "$bundle/runs/$(date -u +%Y%m%dT%H%M%SZ).XXXXXX")
    echo "$$" > "$pid_file"
    echo "Run data $run/data"
    exec "$python" -uB "$observer" --device "$device" --output "$run/data" \
      --advisory-state "$bundle/runs/advisory_warning.json"
    ;;
  stop)
    if [[ ! -f "$pid_file" ]] || ! is_observer "$(cat "$pid_file")"; then
      echo 'v0.1.2 observer is stopped'
      exit 0
    fi
    pid=$(cat "$pid_file")
    kill -TERM "$pid" 2>/dev/null || true
    for _ in $(seq 1 48); do
      if ! is_observer "$pid"; then
        echo 'v0.1.2 observer stopped'
        exit 0
      fi
      sleep .25
    done
    echo "Observer PID $pid is still shutting down." >&2
    exit 1
    ;;
  *)
    echo "Usage: $0 {start|stop}" >&2
    exit 2
    ;;
esac
