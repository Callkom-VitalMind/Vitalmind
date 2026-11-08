# Recorded checks and their limits

Recorded during 31 October–1 November 2026; documented offline on 8 November. The raw files named below remain on the Jetson and were not retrieved or rerun for this documentation commit. Values and timings below are terminal-session observations, not new measurements today. Example vital values are individual device readings with no identified person; they do not establish accuracy or clinical normality.

## Software checks

| Stage | Recorded result | Scope |
| --- | --- | --- |
| Imported receiver baseline | 42 checks passed | Mocked serial/audio, parsing, storage and local HTTP behavior; not hardware acceptance. |
| Recovered AI baseline | 22 checks passed | Fixtures/mocked model responses. Also five fictional input examples passed schema/semantic validation without inference. |
| Adapter + collector + recovered runner | 36 checks passed | Ten adapter tests, four collector tests, and the same 22 recovered runner tests. |
| Added grounding guard | 39 checks passed | Three additional cases, including the observed invented-symptom failure. |
| Added voice/controller/HTTP | 51 checks passed | Nine voice tests and three HTTP tests: capture bounds, silence, cleanup, concurrency, stale/rate-changed input, model errors and request controls. |
| Sensor-aware conversation | 58 checks passed | Seven context/number tests, including fresh/stale/faulted snapshots, new context per question and equivalent integer/decimal formatting. |
| Reply-format and question-coverage fixes | **66 checks passed** | Eight more regression cases covering prose extraction, duplicate/concatenated JSON, metadata echo, repetition, truncation, correction and qualified interpretation. Last full suite recorded. |
| LAN endpoint discovery | Three checks passed separately | Bind-address selection, loopback fallback and malformed endpoint rejection. Actual bridge read also verified. Not a recorded single 69-test full-suite run. |

The counts are cumulative at several stages and reuse the baseline tests. Do not sum all rows or cite the historical unrecovered adapter's “95 tests” as having passed here.

## Actual local model evaluations

| Input/run | Recorded outcome | Meaning |
| --- | --- | --- |
| Initial automatic GPU offload | CUDA allocation failures before generation | Runtime failures, not factuality scores. Automatic allocation was not reliable. |
| CPU-only all-missing diagnostic | 76.793 seconds; failed a targeted limitations check | A real generated response, retained as a failure. |
| Strict fictional all-missing variant | One attempt, 40.876 seconds; targeted checks passed | Limited missing-evidence smoke test. |
| Captured window with audio available and no oximeter scalar | One attempt, 32.736 seconds; `insufficient_evidence`; targeted checks and added guard passed | Missing values stayed missing. Audio availability was not converted into clinical findings. |
| Fictional 97% / 73 bpm adapter case, original checker | 35.424 seconds; old checker reported PASS but output invented cough/breathlessness | **Rejected on manual/independent acceptance.** Preserved failure exposed a checker gap. |
| Corrected fictional case | One attempt, 29.364 seconds; no fabricated symptoms; targeted checks passed | New narrow guard/prompt exercised; not a general hallucination guarantee. |
| Actual Control D window: 97% SpO₂ / 65 bpm | One attempt, 36.743 seconds; both values and ages traced through producer/audit/input/output | One real interval passed; no clinical/calibration claim. Selected sample age relative to window end was 0.052566 s. |

The actual-window artifacts are under:

- `evidence/window_reviews/0dbf336e96474559a98fd214d277a2fa/` — captured missing-scalar case.
- `evidence/window_reviews/091872c3db684fbab15d2e097ba9e7ed/` — actual valid scalar case.
- `evidence/fictional_adapter_check/` — original fictional response plus independent rejection.
- `evidence/fictional_guarded_review/` — corrected fictional evaluation.

Each reviewed interval's directory can contain `producer_window.json`, `input.json`, `audit.json`, `provenance.json`, `source_manifest.json`, raw runner report and `runner.log`. Inspect the actual directory rather than assuming every earlier run had every later-added provenance field. Some model metadata was explicitly attached after a run and labelled as such.

## Voice and conversational sensor tests

| Check | Recorded result |
| --- | --- |
| Local speech-model integrity | SHA256 matched upstream LFS metadata; exact hash is in [the file inventory](JETSON_FILES.md). |
| whisper.cpp supplied JFK WAV | Expected “ask not … country” transcription. Audio-file test, not a microphone test. |
| Actual user-operated Record/Stop/Send | 2.52 s utterance; backend reached `replied`, transcript length 6 and reply length 35; model stage 8.015 s. User confirmed completion; no voice/receiver errors at the check. Temporary audio directory was empty. |
| Screenshot heart-rate question with fresh sensors attached | 62 bpm / 99% attached, age 0.249 s; answer preserved 62 bpm; model stage 8.429 s. |
| Explicit question for both readings | 70 bpm / 98% attached, age 0.096 s; reply preserved both; model stage 8.473 s. An earlier rejected state remains as a separate artifact. |
| User-reported raw-JSON echo | Sensor metadata was displayed/repeated until the token limit; correct numbers inside the dump had fooled the earlier check. Preserved as a regression failure. |
| Final echo/coverage replay | 73 bpm / 99% attached, age 0.163 s; concise answer preserved 73 bpm and requested age/activity/symptom context. 15.122 s including any bounded correction. No JSON dump or truncation accepted. |

These timings are individual model-stage/job observations. They are not total speech-to-response latency distributions, throughput guarantees, or speech-recognition accuracy results. Typical tested review calls took roughly 30–37 s; a five-second producer interval does not make five-second inference feasible.

Normal chat text stays in memory. The saved conversation examples listed in the inventory were explicit debugging/development artifacts, not a promise that every regular chat is logged. Do not publish arbitrary user transcripts or recordings when retrieving evidence.

## Hardware/network/process observations

- USB mic: ALSA card 2/device 0 and PortAudio index 24 in the last session; enumerated again and later selected by unique name. Three-second capture returned samples. Native 44.1 kHz worked; forced 16 kHz failed in PortAudio and was removed. ASR performs its own deliberate resampling.
- ESP32: the RFCOMM binding alone initially showed `clean`; opening it in the receiver performed the handshake and produced `connected [tty-attached]` with actual packets. Packet arrival alone did not prove valid pulse/SpO₂. Control D progressed through disconnected/invalid to valid after user physical setup.
- Clock sync completed repeatedly with measured round-trip samples, including 12,310–22,414 microseconds in individual checks. RTT is not established synchronization error, and oximeter internal averaging latency remains unknown.
- Acquisition continued during successful one-window model reviews at specific checks. An extended run later raised `USB microphone timestamps moved backwards/overlapped` and halted acquisition. The fault was saved, not suppressed; capture was restarted and a subsequent short check had no errors. Sustained reliability remains open.
- Direct LAN API access was verified without the laptop SSH tunnel. The user confirmed another same-network device could load the dashboard. Duplicate launcher invocation retained the same receiver PID. Background stdin `/dev/null` and SIGHUP-ignore were checked; boot startup was not implemented.
- On the final shutdown request, project dashboard/receiver and isolated Ollama were terminated; ports 8000 and 11435 were confirmed closed. Shared SSH ended with `exit` and the laptop tunnel was closed.

## Known limitations and next tests

1. Recover the actual deployed source/evidence before reproducing these checks.
2. Characterize the PortAudio timestamp discontinuity under load. Do not relabel bad clocks, silently clamp timestamps, or fabricate fresh readings.
3. Complete finger-removal, stale repeats, reconnect, power/restart, queue/clock and sustained acceptance.
4. Persist and reload a real raw recording; verify measurement/time provenance against that recording.
5. Measure cold/warm latency, RAM/swap, actual GPU offload, thermal behavior and energy before continuous scheduling.
6. Keep clinical validation separate: no patient-cohort, sensor-accuracy, diagnostic, treatment, calibrated-risk or clinical-event study was completed.
