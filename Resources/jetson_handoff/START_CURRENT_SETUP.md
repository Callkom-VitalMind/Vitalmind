# Start the current VitalMind setup

Recorded 1 December 2026. This runbook targets the existing, provisioned Jetson and its deployed integration directory. Read the [implementation and research record](../FINAL_IMPLEMENTATION_AND_RESEARCH.md) for model decisions, benchmarks, and unresolved work.

## 1. Machine and source map

| Item | Recorded location or identity |
| --- | --- |
| Jetson login | `sarcs`; last local Wi-Fi address `10.207.165.206` |
| Jetson VPN address | `100.104.109.66` on the existing Tailscale setup |
| Main project and isolated Ollama store | `/mnt/ssd/vitalmind` |
| Active integrated dashboard, voice and findings code | `/mnt/ssd/vitalmind-staging/findings-integration.q8fK8i` |
| Shared application Python | `/mnt/ssd/vitalmind-staging/plan-smoke-20261112T221033Z/.venv/bin/python` |
| Frozen video observer | `/mnt/ssd/vitalmind-staging/video-prototype-v0.1.2` |
| Video ONNX Runtime module directory | `/mnt/ssd/vitalmind-staging/pose-upgrade-20261121.HZdUq6/ort` |
| ESP32 Bluetooth identity | `VitalMind-Vitals`, `CC:50:E3:BE:D0:0A`, SPP channel 1 |
| Jetson receiver serial device | `/dev/rfcomm0` |
| USB microphone selector | `USB PnP Sound Device`; observed mono 44.1 kHz |
| Brio camera | `/dev/v4l/by-id/usb-046d_Brio_100_2513APY3YDL8-video-index0` |
| Laptop repository | `/home/Rangraj7/callkom/esw-m26-40_callkom` |
| Local LoRA experiment | `/home/Rangraj7/.local/share/vitalmind-medgemma-training` on the laptop |

Addresses, card indexes, and temporary control sockets can change. The SSD should be mounted before launch. The root filesystem was nearly full during earlier work, so application assets and runtime files were placed on SSD.

### Source status before an upgrade

| Source | Status at this handoff |
| --- | --- |
| GitHub `main` before this documentation commit | `3b58a2f`, includes teammate's firmware compatibility update and older deployment export |
| Active integration folder | Includes later audio/video context, Whisper Small selection and fall-score UI changes |
| `handoff/video-v0.1.2`, frozen commit `81ee1d9` | Video observer source, model hashes and replay reports |
| Root laptop `Code/` | Contains later recorder/scheduler/ordering patches tested in isolated Jetson copies |
| LoRA adapter | Laptop experiment; deployment into the live Ollama alias remains pending |

The documentation commit records these differences. A fresh Git clone needs the matching model assets, speech tools, full application source overlay, and video runtime before it can reproduce the provisioned board. Use the existing integration folder for this startup. Preserve its source and inspect diffs before any upgrade. The older root dashboard and the integrated voice dashboard are different source profiles.

The latest user acceptance reported that the combined setup worked. This documentation session could not reach the Jetson, so restart instructions use the previously exercised configuration. Verify every readiness check below on the current board.

## 2. Connect from the laptop

Run the following in a laptop terminal, using the verified current local Wi-Fi IP. Enter passwords in the terminal. Keep it open while using the localhost dashboard.

```bash
ssh -F /dev/null -L 127.0.0.1:18000:127.0.0.1:8000 \
  -L 127.0.0.1:8771:127.0.0.1:8771 \
  -o ExitOnForwardFailure=yes -o ServerAliveInterval=15 \
  sarcs@10.207.165.206
```

The existing laptop known-host entry was also verified under `192.168.55.1` during the USB connection. If that is the established entry and the LAN address has no entry, add `-o HostKeyAlias=192.168.55.1 -o StrictHostKeyChecking=yes` before `sarcs@10.207.165.206` in the SSH command. Check host identity with the owner if SSH reports a different key.

From the Jetson shell, inspect the deployment prerequisites.

```bash
hostname
findmnt /mnt/ssd
df -h / /mnt/ssd
free -h
ls -l /dev/v4l/by-id/
arecord -l
bluetoothctl list
bluetoothctl info CC:50:E3:BE:D0:0A
rfcomm -a
ss -ltn
```

The expected board is a Jetson Orin Nano with approximately 8 GB RAM. Its existing video runtime uses Python 3.10.12, OpenCV 4.5.4, NumPy 1.26.4, SciPy 1.15.3 and ONNX Runtime 1.20.1. Reuse the provisioned environments.

## 3. Power and restore sensors

Power the ESP32 and place the powered Control D nearby with stable finger contact. Close any competing phone oximeter app. The Control D connects to ESP32 over BLE. Jetson connects to ESP32 over Classic Bluetooth SPP.

The TMP117 configuration observed in the running firmware uses SDA GPIO21 and SCL GPIO22 with 3.3 V and ground. The AD8232 uses OUT GPIO32 and LO+/LO− GPIO34/35. Confirm wiring against the installed board and sketch before flashing. Later tests received valid temperature after earlier I²C failures. The precise physical cause of those failures was unresolved.

Restore the binding after reboot if absent.

```bash
if ! test -e /dev/rfcomm0; then
    sudo rfcomm bind 0 CC:50:E3:BE:D0:0A 1
fi
sudo setfacl -m u:sarcs:rw /dev/rfcomm0
ls -l /dev/rfcomm0
rfcomm -a
```

The `rfcomm` state may be closed until the receiver opens it. Ensure a single reader owns the port. The receiver performs PING/PONG/OFFSET clock sync before accepting firmware data. Directly running `cat` on the port does not perform that handshake. The USB cable was used to power/flash/debug the ESP32 from the laptop; runtime acquisition used Bluetooth.

## 4. Start the existing project MedGemma service

```bash
VM_MODEL_ROOT=/mnt/ssd/vitalmind
cd "$VM_MODEL_ROOT"
if curl -fsS --max-time 3 http://127.0.0.1:11435/api/tags; then
    echo 'Project model service is available'
else
    bash tools/start_model.sh
fi
```

The service uses the project model store under `models/ollama`, one parallel model operation, and the alias `vitalmind-medgemma:latest`. Port 11435 is the isolated project service. Check its tags after starting.

```bash
curl -fsS --retry 3 --retry-connrefused --max-time 5 \
  http://127.0.0.1:11435/api/tags
```

If a recorded PID is stale, compare its `/proc/PID/cmdline` and working directory with the project server before changing the PID file or stopping a process. The owner's service on port 11434 is separate. Starting Ollama exposes the model for on-demand inference; the first question may include a cold load.

## 5. Start the camera and frozen fall observer

```bash
VM_VIDEO=/mnt/ssd/vitalmind-staging/video-prototype-v0.1.2
cd "$VM_VIDEO"
sha256sum SHA256SUMS
sha256sum -c --quiet SHA256SUMS
```

The last exercised installed `SHA256SUMS` file had digest `ca7bf54c3fafede0afb4126877ec0346f42ca86c15faf3bb590bae28da63ddf8`. The launcher requires this bundle identity as its second argument. Investigate any difference before using a new bundle.

```bash
if curl -fsS --max-time 3 http://127.0.0.1:8771/api/status; then
    echo 'Video observer is available'
else
    umask 077
    nohup ./jetson-observer.sh start \
      ca7bf54c3fafede0afb4126877ec0346f42ca86c15faf3bb590bae28da63ddf8 \
      >>runs/live-start.log 2>&1 </dev/null &
fi
```

The observer owns the camera. It serves status and frames on Jetson loopback port 8771. Its capture thread, preview and inference rate are independent. A raw preview can work while pose interpretation remains unknown. Stand normally with the full body visible to check tracking. Use prerecorded labelled falls for event evaluation.

The latest live score is uncalibrated. Two consecutive scores at least 0.90 produce a current possible-fall event. A first qualifying score can create a persistent advisory. An old advisory remains visible with its original time until cleared through the observer's operator interface. Camera restart does not erase the latch. [Video semantics and clear action](https://github.com/ESW-M26/esw-m26-40_callkom/blob/81ee1d916ce6ac9fab6177b7c5e552f10779d4ca/HANDOFF_VIDEO_V0.1.2.md)

## 6. Start the combined dashboard and audio workers

The command below is the integrated configuration used for the live checks. Whisper is invoked by push-to-talk; YAMNet monitors the shared microphone buffer. It enables the existing observer integration instead of opening the camera again.

```bash
VM_APP=/mnt/ssd/vitalmind-staging/findings-integration.q8fK8i
VM_PY=/mnt/ssd/vitalmind-staging/plan-smoke-20261112T221033Z/.venv/bin/python
cd "$VM_APP"
mkdir -p runtime evidence
if curl -fsS --max-time 3 http://127.0.0.1:8000/api/live >/dev/null; then
    echo 'Dashboard is already available; inspect its live state'
elif test -r /dev/rfcomm0 && test -w /dev/rfcomm0; then
    test -x "$VM_PY" || exit 1
    umask 077
    nohup flock -F -n runtime/dashboard.lock \
      env OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=2 \
      "$VM_PY" -uB Code/vitalmind_pc_receiver/dashboard_server.py \
      --host 127.0.0.1 --port 8000 --video-observer \
      --vitals-port /dev/rfcomm0 --audio-device 'USB PnP Sound Device' \
      --cough-model models/audio/yamnet.tflite \
      >>evidence/live-session-dashboard.log 2>&1 </dev/null &
    echo "$!" >runtime/live-session-dashboard.pid
else
    echo "Restore the RFCOMM device and permissions before launch" >&2
fi
```

A lock prevents duplicate launch. A launcher can briefly return before its background worker is ready, so inspect its log and confirm the API before declaring success. If a sensor is unavailable, the corresponding state must remain visible as unavailable. Remove a missing hardware argument only for an explicitly reduced test configuration.

The older `launch-dashboard.sh` in this folder was observed without `--vitals-port`. The explicit combined command above restores the ESP32 stream as well as microphone and camera findings. The older `/mnt/ssd/vitalmind/run_dashboard_lan.sh` refers to the baseline source profile and should be compared before using it in place of this integrated command.

## 7. Open on laptop or authorized VPN devices

The laptop browser uses `http://127.0.0.1:18000/` while the SSH terminal from step 2 stays open. The full observer page is at `http://127.0.0.1:8771/` through its additional forward.

For devices authorized to reach the Jetson on the existing Tailscale network, the exercised setup adds a dashboard proxy on the Jetson VPN interface. It uses the already-installed systemd socket proxy.

```bash
cd /mnt/ssd/vitalmind-staging/findings-integration.q8fK8i
VM_VPN_IP=$(tailscale ip -4)
test "$VM_VPN_IP" = 100.104.109.66 || exit 1
if test -z "$(ss -H -ltn "src $VM_VPN_IP and sport = :8000")"; then
    umask 077
    nohup flock -F -n runtime/dashboard-vpn.lock \
      /usr/bin/systemd-socket-activate -l "$VM_VPN_IP:8000" \
      /lib/systemd/systemd-socket-proxyd 127.0.0.1:8000 \
      >>evidence/dashboard-vpn.log 2>&1 </dev/null &
    echo "$!" >runtime/dashboard-vpn.pid
fi
```

Open `http://100.104.109.66:8000/` from an authorized VPN device. The laptop verified page, live API, and camera access over that route. Devices on unrelated VPNs need an allowed route to this address. Existing tailnet membership and access rules determine reachability. This dashboard has no independent login, so VPN authorization controls who can use it. Its proxy and project processes require restarting after reboot.

## 8. Confirm readiness

From the Jetson shell, print acquisition and model status without starting another hardware reader.

```bash
curl -fsS --max-time 5 http://127.0.0.1:8000/api/live | python3 -c '
import json,sys
s=json.load(sys.stdin)
print("Errors",s["errors"])
print("Temperatures",s["temperatures"])
print("Oximeter",s["oximeter_vitals"])
print("Inputs",{k:(v["enabled"],v["age_s"],v["packets"]) for k,v in s["nodes"].items()})
print("Camera",s["camera"])
print("Cough",s.get("cough"))
print("Video",s.get("video_fall"))
print("Voice",{k:s["voice"].get(k) for k in ("available","state","error")})
'
curl -fsS --max-time 5 -o /dev/null -w 'Camera HTTP %{http_code}\n' \
  http://127.0.0.1:8000/api/camera/frame
curl -fsS --max-time 5 http://127.0.0.1:11435/api/tags
```

Confirm the following in the browser.

- TMP117 shows a fresh value and updates. Record its measurement location before interpreting it as body temperature.
- Pulse and SpO₂ appear when the Control D is connected and clear after its reading expires. ECG samples require a separate lead/contact and waveform-quality check.
- Microphone wave and playback update. Record a short phrase, inspect Whisper's text, edit if needed, and click Send.
- A MedGemma reply uses exactly the sensor snapshot attached to that question. Check its observation time because model completion occurs later.
- A cough produces a tentative flag, while the fall panel shows current pose readiness and historical advisory times separately.
- The camera endpoint supplies a fresh JPEG. Full-body tracking should become ready after enough valid pose history.

The recent live check saw roughly 44,000 microphone frames/s, 10–15 camera FPS and approximately 4 observer inference ticks/s. These values are historical references for diagnosis, not fixed throughput guarantees.

## 9. Common failures and recovery

| Symptom | Check | Recovery supported by prior work |
| --- | --- | --- |
| Dashboard unavailable only on laptop | SSH tunnel terminal and local port 18000 | Reopen the tunnel and keep its terminal open |
| All USB inputs and Bluetooth vanish | `lsusb -t`, `bluetoothctl list`, `journalctl -k -n 100 --no-pager` | If kernel reports xHCI/HC died, coordinate reboot or graceful power cycle, then restore binding and services |
| Fresh ESP32 packets but blank temperature | TMP117 event validity and USB debug at 115200 baud | Check module power, GPIO21/22 and device identity. The firmware later observed at runtime checked `0x48`; an expanded-address diagnostic build was tested separately |
| No ESP32 packets after reboot | `/dev/rfcomm0`, ACL and paired identity | Restore binding/ACL, allow clock sync, verify a single reader |
| Oximeter disconnected | Actual oximeter display, finger contact, competing BLE phone connection | Power it, place it near ESP32 and wait for a new valid reading |
| Webcam detected but times out | Observer log and raw frame endpoint | Restart the observer once; a physical camera reconnect restored delivery in a prior session |
| Preview too dark | `v4l2-ctl -d /dev/video0 --list-ctrls-menus` | Tested setting `brightness=152` while keeping `auto_exposure=3`; compare a current frame |
| Fall status unknown with working preview | Current pose, body framing and history | Keep full body visible; wait for valid history and inspect the reason |
| Tiny gives poor transcript | Selected model file and mic placement | The patched `voice_chat.py` prefers existing `ggml-small.en.bin`, retaining Tiny fallback |
| Review held or rejected | Observation age, input audit and output checks | Capture a fresh window and retain the reason. Treat a deterministic fallback as a rejected model reply |

Avoid opening a competing RFCOMM receiver or V4L2 capture while the dashboard/observer owns those devices. Hardware-debug USB reads from the laptop are separate from the Jetson's Bluetooth acquisition.

## 10. Review and training paths

The live dashboard asks MedGemma on Send. A cough or fall flag does not automatically request a language-model review. The opt-in continuous bridge supplies bounded window reviews and has a separate startup command.

```bash
cd /mnt/ssd/vitalmind-staging/findings-integration.q8fK8i
/mnt/ssd/vitalmind-staging/plan-smoke-20261112T221033Z/.venv/bin/python -B review_live_window.py
```

Add `--infer` only for an intended model review. Check the installed file's `--help` before relying on the later `--max-age-s` option. New freshness, fallback, recorder, and scheduler changes were tested in staging folders such as `freshness-verify.oqzwzA`, `vitals-ordering.m7XXGN`, and `window-sync.pyiIMj`. Their presence in a test folder does not establish deployment into the active application.

The LoRA pilot files live on the laptop under `~/.local/share/vitalmind-medgemma-training/`. Its source is in the working repository's `Code/medgemma_training/`. The documentation push contains aggregate evidence only. The original trainable checkpoint and MIMIC-derived data require their existing authorized access. The Jetson's live Ollama tag remains the original quantized MedGemma. Start neither a training run nor adapter conversion as part of dashboard startup.

Model inventory for the active integration includes `models/audio/yamnet.tflite`, `models/ggml-small.en.bin` and `models/ggml-tiny.en.bin`, the speech executable `tools/whisper.cpp/build/bin/whisper-cli`, and its linked local model endpoint. The frozen video bundle carries `models/yolo11n-pose.onnx` and `models/directional_fall_head.npz`; their published hashes are in the [video handoff](https://github.com/ESW-M26/esw-m26-40_callkom/blob/81ee1d916ce6ac9fab6177b7c5e552f10779d4ca/HANDOFF_VIDEO_V0.1.2.md).

## 11. Stop and rollback

Stop the observer through its launcher.

```bash
bash /mnt/ssd/vitalmind-staging/video-prototype-v0.1.2/jetson-observer.sh stop
```

Dashboard and proxy PID files are `runtime/live-session-dashboard.pid` and `runtime/dashboard-vpn.pid` in the integration folder. Inspect `ps -p PID -o pid,args` and `/proc/PID/cwd` before sending SIGTERM to the matching project processes. The isolated model PID file is `/mnt/ssd/vitalmind/runtime/ollama.pid`. Use its process command line to distinguish it from other services. Close the SSH shell with `exit` after project shutdown when requested.

Rollback copies for the live voice change and score panel are in `runtime/whisper-small-test/voice_chat.before.py` and `/mnt/ssd/vitalmind-staging/fall-score.3LpmXo/before/`. Historical firmware rollback images/builds were saved under laptop `/tmp/vitalmind-fw.qPe3Tm` and `/tmp/vitalmind-temp-fw.Snkufc/rollback`. `/tmp` is temporary storage. Recheck those paths and retain needed recovery assets in owner-approved persistent storage before relying on them.

## 12. Handoff prompt for another assistant

> Continue VitalMind on the existing Jetson. Read `Resources/FINAL_IMPLEMENTATION_AND_RESEARCH.md`, this runbook, `JETSON_IMPLEMENTATION_STATUS.md`, and the frozen video handoff at commit `81ee1d9` first. Verify the current local SSH address and use password entry in a visible terminal. Inspect active services and hardware before launch. The active integrated app, main model store, video bundle and Python environment have different SSD paths listed above. Start the existing dashboard, isolated MedGemma, YAMNet, Whisper Small, and camera observer using the runbook. Restore `/dev/rfcomm0` with user-entered sudo when necessary. Verify fresh TMP117, Control D and microphone packets plus camera preview. Treat stale and missing values explicitly. Existing source profiles differ, and some fixes were tested only in staging. Preserve current work and rollback copies when reconciling them. The LoRA adapter is an offline candidate. Do not assume it is deployed or start training during startup. Keep credentials, MIMIC data, model weights, raw recordings, and private user text out of Git. Report actual checks and blockers with their scope.
