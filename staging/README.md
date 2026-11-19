# Staging-only candidates

These patches are review artifacts from the previous isolated Jetson work. They are not active in the receiver or firmware build.

- `usb_clock_candidate/Code/vitalmind_pc_receiver/usb_audio.py` and its tests preserve the final frame-clock candidate. It uses frame count for sample continuity, records ADC drift and bounded gaps, and rejects large discontinuities. The longer capture reached 172.649 ms ADC/frame-clock difference over about 60 seconds; cross-device timing is unvalidated. Review its diff against the integrated `Code/vitalmind_pc_receiver/usb_audio.py` and test on the board before enabling it.
The proposed TMP117/AD8232 firmware file is byte-identical to the repository's existing firmware, so no firmware patch is included. Confirm wiring, placement and installed firmware before any flash.

The handoff report records prior tests and remaining gates. Do not count these patches as deployed behavior.
