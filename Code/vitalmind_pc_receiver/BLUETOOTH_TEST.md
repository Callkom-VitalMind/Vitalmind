> USB microphone update: for the current Jetson + mini USB mic setup, follow [USB_MICROPHONE.md](USB_MICROPHONE.md). Audio Bluetooth ports below are legacy ESP32-only instructions. Vitals still use Bluetooth.

# Bluetooth test: Control D + TMP117 and ECG

1. Flash the biosignal firmware with the pinned core/configuration in
   [../CONTROL_D_MIGRATION.md](../CONTROL_D_MIGRATION.md).
2. Turn on the compatible Control D oximeter, put a finger in it, and close its phone app.
3. In the 115200-baud USB monitor, verify the selected oximeter address and notification
   messages. Set `CONTROL_D_BLE_ADDRESS` to bind to a particular unit if necessary.
4. Pair the Jetson/laptop with `VitalMind-Vitals` using its existing SPP setup.
5. From this directory, run:

```bash
python dashboard_server.py --vitals-port /dev/rfcomm0 --debug --record
```

On Windows substitute the outgoing Bluetooth COM port, e.g. `COM8`. Do not run a
second receiver against the same serial port. Open http://127.0.0.1:8000 locally
(or use the existing SSH tunnel for Jetson).

Expect HR/SpO2 to match the oximeter display, the TMP117 temperature card to update, and no
raw red/IR arrays. Remove the finger: values must clear. Power the oximeter off:
status must become disconnected/stale. Power it on: the ESP32 must scan/reconnect.
Keep temperatures streaming while the oximeter is off: they must not keep an old
HR/SpO2 reading alive. A silent connected oximeter triggers reconnect after ten seconds.
Check the NPZ arrays described in the migration guide. Close the dashboard before
reusing its Bluetooth port. If the receiver reports schema/raw-PPG errors, flash
the new firmware; a host-only update is insufficient.
