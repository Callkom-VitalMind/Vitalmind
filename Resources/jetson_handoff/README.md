# Continue the VitalMind Jetson work

This handoff was updated on **12 November 2026** after a new hardware session at `/mnt/ssd/vitalmind` on the Jetson Orin Nano. The original 8 November offline account is retained below as historical context.

The dashboard, mono USB microphone, local model and one voice turn were verified on 12 November. A later ESP32 disconnect stopped acquisition; sustained reliability remains unfinished. At handoff preparation the shared session had ended and the board could not be rediscovered on the laptop's changed network. **The complete deployed source and evidence remain unrecovered.** Four actual files with hashes are included in [the partial source recovery](recovered_source_20261112/README.md); it is not runnable by itself.

## What to read

1. [Implementation status and remaining milestones](../../JETSON_IMPLEMENTATION_STATUS.md).
2. [Tests, actual model outputs and known failures](TEST_EVIDENCE.md).
3. [Safe source recovery and restart sequence](RUN_AND_RECOVER.md).
4. [Files to retrieve and what to keep out of Git](JETSON_FILES.md).
5. [Original implementation brief](../../VitalMind_Codex_Implementation_Brief.md), as historical requirements. Its old `/home/sarcs/callkom/...` paths and earlier status do not supersede the SSD deployment or live inspection.

## Last demonstrated result

The team demonstrated real sensor acquisition, bounded summaries, an audited schema adapter, a local MedGemma review of one actual interval, and dashboard display. A user also spoke through the Jetson USB mic, edited the transcript, sent it to local MedGemma and received a text reply. Conversation was subsequently connected to fresh Control D pulse/SpO₂ snapshots, with fixes for raw-JSON echoes and selected unsupported replies.

The last full recorded software suite passed **66 checks**; three LAN-endpoint checks passed separately afterward. There were also earlier receiver/runner baseline checks. These counts are not clinical accuracy scores and should not be added as if every test were independent or run in one final suite.

There is a known long-run microphone timestamp-overlap fault. The complete backup, sustained reliability, live AI scheduling/profile, clinical validation and five research pilots remain unfinished.

## Repository boundary

GitHub was fetched on 8 November before preparing this handoff. Local `main` and `origin/main` were both at `99cdb9d23c0828d8d0c336c816f8b43b804b0f20` (`update audio capture`, 30 October). That baseline has 40 tracked files, including acquisition/firmware, prior documentation and presentations.

This handoff preserves the existing source, presentations and prior commits. It adds the status/runbooks and original brief, plus this index in the root README. It does **not** silently replace the acquisition baseline with guessed or partially reconstructed Jetson code. The supplied ZIP is deliberately not committed: the important current source must be recovered from the board, and duplicate archives are not a substitute.

On 12 November upstream advanced to `f2ec5ce` (ESP32 TMP117); this was pulled before the handoff update. Root `Code/` now follows that version. It still lacks the full SSD voice/review implementation. The user's direct-Jetson TMP117 wiring statement conflicts with the new ESP32 wiring instructions, and direct header probes found no sensor response. No new temperature driver or mono-only UI was deployed.

The next person should obtain the board, export the remaining source into separate staging, and merge the actual voice/review implementation with the upstream temperature migration only after checking hardware and packet schemas. Do not overwrite the SSD deployment from either the partial snapshot or the root acquisition-only source.
