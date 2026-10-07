#!/usr/bin/env bash
# Install OpenCV for the system Python and use it from this folder's venv.
set -euo pipefail
cd "$(dirname "$0")"
sudo apt update
sudo apt install -y python3-venv python3-opencv
/usr/bin/python3 -c 'import cv2; print("System OpenCV:", cv2.__version__)'
/usr/bin/python3 -m venv --system-site-packages .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -c 'import sys, cv2, numpy, serial; print("Dashboard Python:", sys.executable); print("OpenCV:", cv2.__version__)'
printf '\nCamera dependency ready. Run the dashboard with .venv/bin/python.\n'
