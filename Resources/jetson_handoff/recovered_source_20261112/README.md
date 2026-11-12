# Partial deployed-source recovery — 12 November 2026

These four files are actual bytes exported read-only from `/mnt/ssd/vitalmind` during the afternoon Jetson session. `MANIFEST.json` records their SHA256 hashes. They preserve the deployed dashboard/voice UI, dashboard server, USB microphone capture and LAN launcher for comparison.

**This is an incomplete recovery, not a runnable deployment.** In particular `voice_chat.py`, AI runner/adapter modules, project tests, speech tools and model configuration have not been exported here. Use the complete on-board project when available. Do not launch this directory, install it over `Code/`, or assume the repository's AI handoff ZIP supplies the missing deployed modules.

The root `Code/` now follows upstream commit `f2ec5ce`, which adds an **ESP32-connected** TMP117 path. The captured deployment predates that change and retains the older temperature path plus the newer local voice/review integration. These versions must be deliberately merged and tested, rather than overwriting either with the other.

No new single-temperature UI, direct-Jetson TMP117 driver, camera inference or multimodal pipeline was deployed during this recovery. The user stopped implementation before edits. No credentials, recordings, model weights or conversation content are included.

Next: export the remaining small source/config/test files from the board using [the recovery runbook](../RUN_AND_RECOVER.md), verify hashes, and reconcile temperature wiring and packet schemas before integration. Preserve the complete board report, rollback directories and private evidence locally; publish only reviewed material.
