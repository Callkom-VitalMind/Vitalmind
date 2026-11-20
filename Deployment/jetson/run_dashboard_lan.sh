#!/usr/bin/env bash
# Start one Jetson receiver, directly reachable on the current physical LAN.
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
source .venv/bin/activate
mkdir -p runtime evidence
show_existing() {
    local previous_host
    previous_host=$(cat runtime/dashboard_host.txt 2>/dev/null || echo 127.0.0.1)
    echo "Dashboard already running: http://${previous_host}:8000"
}
exec 9>runtime/dashboard_launch.lock
if ! flock -n 9; then show_existing; exit 0; fi
if [[ -r runtime/dashboard_live.pid ]]; then
    dashboard_pid=$(cat runtime/dashboard_live.pid)
    if [[ "$dashboard_pid" =~ ^[0-9]+$ ]] && [[ -r "/proc/$dashboard_pid/cmdline" ]] \
        && [[ "$(readlink "/proc/$dashboard_pid/cwd" 2>/dev/null || true)" == "$PWD" ]] \
        && [[ "$(tr '\0' ' ' <"/proc/$dashboard_pid/cmdline")" == *Code/vitalmind_pc_receiver/dashboard_server.py* ]]; then
        show_existing; exit 0
    fi
fi
dashboard_bind=$(python -B - <<'PY'
import json,subprocess
routes=json.loads(subprocess.check_output(['ip','-j','-4','route','show','default']))
routes=sorted(routes,key=lambda row:row.get('metric',0))
for route in routes:
    dev=route.get('dev','')
    if dev.startswith(('lo','tailscale','docker','br-','tun','wg')):continue
    interfaces=json.loads(subprocess.check_output(['ip','-j','-4','addr','show','dev',dev]))
    for interface in interfaces:
        if 'POINTOPOINT' in interface.get('flags',[]):continue
        addresses=[a['local'] for a in interface.get('addr_info',[]) if a.get('scope')=='global']
        if len(addresses)==1:print(addresses[0]);raise SystemExit(0)
raise SystemExit('No unique physical LAN address found. Check the Jetson Wi-Fi connection.')
PY
)
# Check the port before opening sensor devices.
python -B -c 'import socket,sys;s=socket.socket();s.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1);s.bind((sys.argv[1],8000));s.close()' "$dashboard_bind"
printf '%s\n' "$dashboard_bind" >runtime/dashboard_host.txt
echo "Open on devices on the same Wi-Fi/hotspot: http://${dashboard_bind}:8000"
sensor_args=()
if python -B -c 'import sounddevice as sd; raise SystemExit(not any(d["max_input_channels"] and "USB PnP Sound Device" in d["name"] for d in sd.query_devices()))' 2>/dev/null; then
    sensor_args+=(--audio-device 'USB PnP Sound Device')
fi
if [[ -r /dev/rfcomm0 && -w /dev/rfcomm0 ]]; then
    sensor_args+=(--vitals-port /dev/rfcomm0)
fi
camera_device=${VITALMIND_CAMERA:-/dev/video0}
if [[ -c "$camera_device" && -r "$camera_device" ]]; then
    sensor_args+=(--camera "$camera_device" --camera-people)
fi
if [[ ${#sensor_args[@]} -eq 0 ]]; then
    echo 'No configured sensors detected. Starting typed MedGemma chat.'
    sensor_args+=(--chat-only)
fi
if [[ "${1:-}" == --background ]]; then
    nohup python -u -B Code/vitalmind_pc_receiver/dashboard_server.py \
        "${sensor_args[@]}" --host "$dashboard_bind" \
        >evidence/dashboard_live.log 2>&1 &
    echo "$!" >runtime/dashboard_live.pid
    echo "Running independently of this terminal. Log: evidence/dashboard_live.log"
elif [[ $# == 0 ]]; then
    echo "$$" >runtime/dashboard_live.pid
    exec python -u -B Code/vitalmind_pc_receiver/dashboard_server.py \
        "${sensor_args[@]}" --host "$dashboard_bind"
else
    echo "Usage: $0 [--background]" >&2; exit 2
fi
