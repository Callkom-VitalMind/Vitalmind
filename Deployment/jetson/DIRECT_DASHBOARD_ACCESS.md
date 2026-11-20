# Direct Jetson dashboard access

The dashboard can run entirely on the Jetson. Other devices on the same Wi-Fi/hotspot open the Jetson's network URL; a laptop SSH tunnel is not required.

From a Jetson terminal:

```sh
cd /mnt/ssd/vitalmind
./run_dashboard_lan.sh --background
```

The script activates the project .venv, detects the current physical LAN IP and prints the URL. It uses the USB microphone by name and the existing `/dev/rfcomm0` binding, launches one receiver, and keeps logs/PID under the project. The background process continues when the starting terminal or laptop SSH session closes. Omit `--background` for foreground operation and Ctrl+C shutdown.

An already-running managed receiver is reported instead of starting a competing serial/audio reader. The LAN interface is used specifically; the existing Tailscale address/account and system firewall are not changed. This is the existing prototype HTTP dashboard, now reachable by devices on that LAN, so use a trusted network.

Current verified address: `http://10.132.21.206:8000`. DHCP may change it after a network change or reboot; rerun the script and use the printed address. The Jetson terminal/browser uses that same address. A laptop or phone's `localhost` refers to itself.

The Jetson must stay powered, connected to that Wi-Fi and running the receiver. Wi-Fi client isolation can block direct device access; sharing an internet provider without sharing an accessible LAN is not sufficient. Access from an unrelated network needs a separately configured remote-access method. This does not configure public internet hosting or boot startup.

The existing serial binding/permissions and working audio hardware are still prerequisites. No firmware or system services are changed by the launcher. Launch state is in `runtime/dashboard_live.pid`, `runtime/dashboard_host.txt`; logs are in `evidence/dashboard_live.log`.

To return to the earlier loopback setup, stop only the verified project PID, then launch the receiver from .venv with `--host 127.0.0.1`. Saved rollback state is recorded in JETSON_IMPLEMENTATION_STATUS.md. The laptop's old loopback-target SSH tunnel is unnecessary while using the direct LAN URL.
