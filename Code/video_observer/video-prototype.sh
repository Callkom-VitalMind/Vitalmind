#!/usr/bin/env bash
set -euo pipefail

bundle=$(cd -- "$(dirname -- "$0")" && pwd)
target=${VIDEO_JETSON_HOST:?Set VIDEO_JETSON_HOST to an SSH alias or user@host}
stage=${VIDEO_REMOTE_DIR:-.local/share/vitalmind/video-observer-v0.1.2}
python=${VIDEO_PYTHON:-python3}
ort=${VIDEO_ONNX_RUNTIME_PATH:-}
device=${VIDEO_CAMERA_DEVICE:-/dev/video0}
local_port=${VIDEO_LOCAL_PORT:-8771}
ssh_opts=(-o BatchMode=yes -o ConnectTimeout=6 -o ServerAliveInterval=5 -o ServerAliveCountMax=2)
if [[ -n ${VIDEO_SSH_CONFIG:-} ]]; then ssh_opts+=(-F "$VIDEO_SSH_CONFIG"); fi
if [[ -n ${VIDEO_SSH_IDENTITY:-} ]]; then ssh_opts+=(-i "$VIDEO_SSH_IDENTITY" -o IdentitiesOnly=yes); fi

quote_remote_args() {
  local arg
  for arg in "$@"; do
    printf "'%s' " "${arg//\'/\'\\\'\'}"
  done
}

remote() {
  ssh "${ssh_opts[@]}" -- "$target" "$(quote_remote_args "$@")"
}

case "${1:-}" in
  start)
    if ! [[ "$local_port" =~ ^[1-9][0-9]{0,4}$ ]] || (( local_port > 65535 )); then
      echo 'VIDEO_LOCAL_PORT must be an integer from 1 to 65535.' >&2
      exit 2
    fi
    (cd "$bundle" && sha256sum -c --quiet SHA256SUMS)
    if ! (cd "$bundle/models" && sha256sum -c --quiet SHA256SUMS); then
      echo 'Provision the exact model files in models/ using HANDOFF_VIDEO_V0.1.2.md.' >&2
      exit 1
    fi
    if remote test -d "$stage"; then
      :
    else
      status=$?
      if [[ "$status" != 1 ]]; then exit "$status"; fi
      tar -C "$bundle" -czf - SHA256SUMS video-prototype.sh jetson-observer.sh runtime config evidence tests \
        requirements-jetson.txt observer.env.example models/SHA256SUMS models/yolo11n-pose.onnx \
        models/directional_fall_head.npz |
        remote bash -c 'set -eu; umask 077; stage=$1; mkdir -p -- "$(dirname -- "$stage")";
          temp=$(mktemp -d -- "${stage}.install.XXXXXX"); tar -xzf - -C "$temp";
          (cd "$temp" && sha256sum -c --quiet SHA256SUMS && cd models && sha256sum -c --quiet SHA256SUMS);
          mv -T -n -- "$temp" "$stage"; test -f "$stage/SHA256SUMS"' bash "$stage"
    fi
    release_hash=$(sha256sum "$bundle/SHA256SUMS")
    command=$(quote_remote_args bash "$stage/jetson-observer.sh" start "${release_hash%% *}" "$python" "$ort" "$device")
    echo "Laptop preview http://127.0.0.1:$local_port/"
    exec ssh -t "${ssh_opts[@]}" -o ExitOnForwardFailure=yes \
      -L "127.0.0.1:$local_port:127.0.0.1:8771" -- "$target" "$command"
    ;;
  stop)
    remote bash -c 'if test -f "$1/jetson-observer.sh"; then
      bash "$1/jetson-observer.sh" stop; else echo "v0.1.2 observer is stopped"; fi' bash "$stage"
    ;;
  *)
    echo "Usage: $0 {start|stop}" >&2
    exit 2
    ;;
esac
