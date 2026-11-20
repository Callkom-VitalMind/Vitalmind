# VitalMind on Jetson
Project root: /mnt/ssd/vitalmind. Imported acquisition baseline: Code/vitalmind_pc_receiver.
Viva log: JETSON_IMPLEMENTATION_STATUS.md. Logs and tests: evidence/.
Python: .venv/bin/python (ARM environment; do not copy laptop virtual environments).

## Receiver
List microphones: .venv/bin/python Code/vitalmind_pc_receiver/receive_vitalmind.py --list-audio-devices
Run from this project root so captures stay here:
.venv/bin/python Code/vitalmind_pc_receiver/dashboard_server.py --audio-device DEVICE --vitals-port /dev/rfcomm0 --record --output captures --debug
Replace DEVICE with a verified input name/index. Port binding and ESP32 power still require physical/system setup. Do not run competing serial readers.
Dashboard is local at http://127.0.0.1:8000; laptop access requires an SSH tunnel.

## AI
bash tools/setup_model.sh downloads a hash-verified model, starts an isolated local server and registers vitalmind-medgemma.
Models: models/. Server: 127.0.0.1:11435. PID: runtime/ollama.pid. No changes to the previous team's 11434 service.
.venv/bin/python -B run_review.py --input ai_v1/examples/all_missing.json --max-attempts 1
Results remain in results/reviews_v1/. Fictional inputs only until real adapter integration is verified.
No training or weight modification is performed. Model checks do not establish clinical validation.

## Rollback
Stop our model process using the PID in runtime/ollama.pid after checking its command line.
Original imported source remains in handoff/project/ai_v1 and the laptop repository.
Do not delete previous-team projects. Do not flash ESP32 firmware without a verified hardware plan.

## Verified checkpoint
42 receiver software tests and 22 AI fixture tests passed; all five schema examples passed. No hardware acquisition acceptance yet.
Baseline model output failures are preserved. Experimental contract variant: run_review_strict.py.
Example: .venv/bin/python -B run_review_strict.py --input ai_v1/examples/all_missing.json --max-attempts 1
Launcher defaults to 8 requested GPU layers (one short inference configuration tested); VITALMIND_NUM_GPU=0 selects CPU. No sustained throughput claim.
Strict all-missing case passed targeted checks once in 40.876 seconds; no clinical validation.
