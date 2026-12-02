# VitalMind Alerts for Android

One phone can monitor multiple Jetsons on the same Wi-Fi. Each registered Jetson has one patient label and a room. The doctor signs in once and sees heart rate, SpO₂, the two-minute cough flag, and the monitoring condition for every assigned patient. A new fall advisory plays the phone's notification sound and identifies the patient and room.

## Install and pair the phone

Install `build/VitalMindAlerts.apk` on Android 8 or newer. To update an existing install, sign the APK with the same key as the previous build. A clean checkout generates its own local development key on the first build.

1. Put the phone on the same Wi-Fi as the ward gateway.
2. On the sign-in screen, open **Settings** once. Save the HTTPS address and certificate fingerprint shown in the gateway terminal. Use **Test phone notification** to check the alert sound and allow notifications.
3. Return to sign-in. Use the configured doctor's username and password. Tap **Start monitoring** if monitoring does not start automatically.

Sign in again after a gateway restart or when the 12-hour session expires. Android notification permissions, sound volume, Do Not Disturb, and Wi-Fi availability affect alerts. Viewing and alerts require a running monitoring session.

## Start the ward gateway

Choose one Jetson to serve as the ward gateway. It can also publish data for its own patient. Use its current Wi-Fi IPv4 address and a network that allows devices to reach one another on TCP 8443. Copy `gateway.py` and `web_dashboard.py` into a `doctor-alerts` directory on the gateway. They use Python 3.8 or newer with SQLite, plus OpenSSL for initial setup.

Run this on the gateway and replace `192.168.1.50` with its Wi-Fi IP. Initialization prompts for a password and shows the address and fingerprint. If you already initialized a gateway with the previous app, keep its existing state directory and start at registration with the updated script.

```bash
python3 gateway.py --state-dir gateway-state init --bind 192.168.1.50 --username doctor
python3 gateway.py --state-dir gateway-state register-node --node jetson-a --patient "Patient A" --room "201"
python3 gateway.py --state-dir gateway-state register-node --node jetson-b --patient "Patient B" --room "202"
python3 gateway.py --state-dir gateway-state serve
```

Register each Jetson with a unique node ID. Keep each displayed registration token private and give it only to its matching publisher. To redisplay the fingerprint, run `python3 gateway.py --state-dir gateway-state fingerprint`. Restart the gateway to load new registrations. For a patient or room reassignment, clear any previous patient's advisory in the observer, then register the node with `--replace` and set up its publisher with the new token in a fresh private state directory. Keep the gateway state private. It contains the TLS private key, account hash, and fall records.

## Start each Jetson publisher

Start the local dashboard and video observer using the [Jetson runbook](../../Resources/jetson_handoff/START_CURRENT_SETUP.md). Copy `gateway.py`, `web_dashboard.py`, and the gateway's public `gateway-state/cert.pem` to each Jetson's `doctor-alerts` directory. Copy the public certificate through an authenticated connection. Run these commands separately on each Jetson with that device's ID. Use a second terminal for the publisher on the host that also runs the gateway.

```bash
python3 gateway.py --state-dir publisher-state configure-publisher --node jetson-a \
  --gateway https://192.168.1.50:8443 --ca-file ./cert.pem
python3 gateway.py --state-dir publisher-state publish
```

The setup prompts for the trusted gateway fingerprint and this node's registration token. The publisher reads `http://127.0.0.1:8000/api/live` for Control D vitals and cough events and `http://127.0.0.1:8771/api/status` for falls. It sends readings and event flags over HTTPS. Stop the publisher or gateway with Ctrl+C. A fixed Wi-Fi IP or DHCP reservation avoids re-pairing if the address changes.

## Enable password login for the browser dashboard

On the gateway Jetson, preserve the current dashboard launch command and its sensor and model settings. Start the existing dashboard with `--host 127.0.0.1 --port 18001` and keep the video observer on loopback. Remove any existing LAN or VPN forward that exposes the unprotected dashboard or observer. Check the listening interfaces with `ss -lnt`. This keeps dashboard API, audio, and camera access behind the HTTPS login.

Stop the gateway and its local publisher if they are already running, then restart them with these commands in separate terminals:

```bash
python3 gateway.py --state-dir gateway-state serve --dashboard-port 18001
python3 gateway.py --state-dir publisher-state publish --dashboard-port 18001
```

Open `https://<gateway-wifi-ip>:8443/` in the browser. Verify the self-signed certificate against the gateway fingerprint before trusting it. Use the same doctor account as in the app. Check that unauthenticated requests to `/api/live` and `/api/camera/frame` on the gateway return HTTP 401, and verify that the previous LAN dashboard URL no longer serves the dashboard. The browser dashboard continues to use the original local receiver.

## What the doctor sees

- **Heart rate and SpO₂** show the latest fresh values from the Control D oximeter. Missing, stale and demo readings appear blank.
- **Cough** shows whether the detector flagged a cough in the last 120 seconds. When audio is missing, a recent positive flag can still display until it expires. With no recent positive and no active audio, the field says **Unavailable**.
- **Condition** says **Monitoring**, **Waiting for sensor data**, **Jetson offline**, or **Check patient · Possible fall**. These indicate the state of the feeds and any active fall advisory. The room is the Jetson's configured assignment.
- **Fall notification** fires once per observer advisory ID and node. The first sign-in shows an active advisory on its patient card. Returning sessions can catch up on new events that the gateway recorded while the phone disconnected. The gateway can only catch events received during operation. For an end-to-end demo, use a prerecorded fall clip and clear the previous advisory in the observer UI before the replay.

## Build and test

Install Android SDK Platform 35, Build-Tools 35.0.1, a JDK, and `zip`. From this directory:

```bash
ANDROID_SDK_ROOT=/path/to/android-sdk ./build-apk.sh
python3 -B -m unittest discover -p test_gateway.py
```

The tests check the two-minute cough boundary, stale readings, two simulated Jetsons over real HTTPS, role separation, fall alert attribution and deduplication, and password protection for the dashboard and its APIs. Use the phone's test button for sound. Verify the live Jetson-to-phone path separately.
