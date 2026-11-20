#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
sudo apt update
sudo apt install -y bluez python3-venv python3-pip python3-opencv acl v4l-utils rfkill libportaudio2 alsa-utils
/usr/bin/python3 -m venv --system-site-packages .venv
. .venv/bin/activate
python -m pip install --no-cache-dir -r requirements.txt
python - <<'PY'
import sys, numpy, serial, cv2, sounddevice
print('Python:', sys.version.split()[0])
print('NumPy:', numpy.__version__, 'pyserial:', serial.VERSION, 'OpenCV:', cv2.__version__)
print('PortAudio:', sounddevice.get_portaudio_version())
PY
sudo systemctl start bluetooth
printf '\nSetup complete. Next: source .venv/bin/activate\n'
