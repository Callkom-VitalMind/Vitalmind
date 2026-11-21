# Experimental video observer v0.1.2

Independent and clinical validation are pending. This is a loopback-only staging observer with emergency notifications and video and overlay recording disabled.

## Architecture and setup

One V4L2 child reads the camera. The preview encodes a bounded latest-frame buffer. Inference uses decoded BGR frames at 4 Hz, with at most one same-person retry on the current frame using a valid box at most 400 ms old. The frozen YOLO11n-pose model feeds the frozen one-second directional classifier. The observer serves the existing page and API and appends structured records to `runs/<run>/data/events.jsonl` on Jetson. [Frozen pipeline manifest](Code/video_observer/config/freeze.json)

From the repository root in Bash, copy the settings template and edit `VIDEO_JETSON_HOST` and the camera device. An SSH alias may supply its own host, user, port and key. The optional `VIDEO_SSH_CONFIG` and `VIDEO_SSH_IDENTITY` refer to files on the laptop. `VIDEO_REMOTE_DIR` is absolute on Jetson or relative to the SSH login home. `VIDEO_PYTHON`, `VIDEO_ONNX_RUNTIME_PATH` and `VIDEO_CAMERA_DEVICE` also refer to Jetson. `VIDEO_LOCAL_PORT` defaults to 8771. Jetson binds only to `127.0.0.1:8771`. [Settings template](Code/video_observer/observer.env.example)

```bash
cp -n Code/video_observer/observer.env.example Code/video_observer/observer.env
source Code/video_observer/observer.env
```

The tested aarch64 runtime uses Python 3.10.12, system OpenCV 4.5.4 with V4L2 support, NumPy 1.26.4, SciPy 1.15.3 and CPU ONNX Runtime 1.20.1. Use the staged interpreter and ONNX module directory in the settings template where available. For a new environment use the matching JetPack system `cv2`, a venv with `--system-site-packages`, and the pinned Python packages. The launchers require OpenSSH, Bash and GNU tar/coreutils, plus `flock` and `fuser` on Jetson. [Jetson requirements](Code/video_observer/requirements-jetson.txt)

### Required model artifacts

| Artifact | Path required in the checkout | SHA-256 |
|---|---|---|
| Exact exported YOLO11n-pose ONNX | `Code/video_observer/models/yolo11n-pose.onnx` | `807452456b57949e18857ed71f1955b6c758dbb037e0e810867d51f188d058d9` |
| Frozen one-second fall head with feature normalization | `Code/video_observer/models/directional_fall_head.npz` | `a643010b2f1c52f3cefaab9b15dfade458d14c1a18f001b618d997a9bb2c8333` |

The small `.npz` ships in Git. Its original is at `/mnt/ssd/vitalmind-staging/pose-upgrade-20261121.HZdUq6/frozen_yolo/directional_fall_head.npz`. The ONNX is available at `/mnt/ssd/vitalmind-staging/pose-upgrade-20261121.HZdUq6/models/yolo11n-pose.onnx`. Both are also in `/mnt/ssd/vitalmind-staging/video-prototype-v0.1.2/models/` on the staging Jetson. Retrieve the exact ONNX over authorized SSH to that host or obtain the same hashed file from the artifact maintainer. A fresh export is a different artifact unless its SHA-256 matches.

```bash
ssh_args=()
if [[ -n ${VIDEO_SSH_CONFIG:-} ]]; then ssh_args+=(-F "$VIDEO_SSH_CONFIG"); fi
if [[ -n ${VIDEO_SSH_IDENTITY:-} ]]; then ssh_args+=(-i "$VIDEO_SSH_IDENTITY"); fi
scp "${ssh_args[@]}" \
  "$VIDEO_JETSON_HOST:/mnt/ssd/vitalmind-staging/pose-upgrade-20261121.HZdUq6/models/yolo11n-pose.onnx" \
  Code/video_observer/models/yolo11n-pose.onnx
(cd Code/video_observer/models && sha256sum -c SHA256SUMS)
```

### Start, stop and clear

Free the camera and port by stopping any older observer through its own launcher. Start in one laptop terminal and stop from another. The launcher installs into the chosen Jetson staging directory on first use and verifies source and model checksums. It leaves an existing installation in place and requires a fresh `VIDEO_REMOTE_DIR` if the source manifest differs.

```bash
source Code/video_observer/observer.env
bash Code/video_observer/video-prototype.sh start
```

```bash
source Code/video_observer/observer.env
bash Code/video_observer/video-prototype.sh stop
```

Open `http://127.0.0.1:8771/` with the default forward. Use **Clear warning** on the page. An operator can also clear the exact displayed advisory ID from the terminal. The server returns `204` on success, `409` for an absent, stale or already cleared ID, and `400` for a malformed request. This action clears only the latch and emits a `suspected_fall_advisory_cleared` record.

```bash
api="http://127.0.0.1:${VIDEO_LOCAL_PORT:-8771}/api"
warning_id=$(curl -fsS "$api/status" | python3 -c 'import json,sys; w=json.load(sys.stdin)["suspected_fall_advisory"]; sys.exit("No warning to clear") if w is None else print(w["id"])')
curl -fsS -X POST -H 'Content-Type: application/json' \
  --data "{\"id\":\"$warning_id\"}" "$api/advisory/clear"
```

## API and event semantics

`GET /api/status` returns JSON with `schema_version="vitalmind.video.finding/1"`, `model_version="0.1"` and `observer_version="0.1.2"`. `observed_at_utc`, `sampled_at_utc` and `captured_at_utc` are ISO 8601 UTC strings. Sample and capture timestamps may be null. Sample and capture times map the session's monotonic clock to UTC. The page also uses the existing raw MJPEG and debug JPEG routes. [Runtime observer](Code/video_observer/runtime/live_causal_observer.py)

| Fields | Type and meaning |
|---|---|
| `status`, `input_quality_status`, `reason`, `unknown_reasons` | Current display state, `ready` or `unknown`, a nullable primary reason and an array of reason strings. |
| `fall_score`, `fall_probability` | Raw numeric score for a valid window, null on invalid or stale input. Probability is always null. |
| `score_threshold`, `streak`, `consecutive_required` | Number `0.90`, current integer streak and integer `2`. |
| `possible_fall`, `possible_fall_onset` | Current two-score finding, with `possible_fall=null` if unknown. `possible_fall_onset` is true only when the streak first reaches two. |
| `suspected_fall_advisory`, `advisory_onset` | Nullable warning object and one-tick Boolean for creation at the first valid score ≥0.90 when unlatched. |
| `visibility_status`, `visibility_reason`, `track_id` | Visibility state and evidence string, with nullable session-scoped tracker ID. |
| `peak_score_10s`, `last_possible_fall_event` | Nullable historical objects containing `fall_score` and `sampled_at_utc`. |
| `recent_windows` | Array of recent ticks with `sampled_at_utc`, `fall_score`, `reason`, `streak`, `possible_fall` and `possible_fall_onset`. |
| `notifications` | String `disabled`. |

The endpoint also returns preview and timing diagnostics such as `capture_fps`, `driver_capture_fps`, `preview_fps`, `inference_fps`, `raw_frame_age_ms`, `overlay_age_ms` and `prediction_latency_ms`. The JSONL carries timestamps, model/version and quality fields for `sample` and `missed_tick` records, along with per-sample tracking and crop-retry diagnostics. Clear events have their own type and the cleared advisory object.

Example consumer projection after the first above-threshold tick:

```json
{
  "schema_version": "vitalmind.video.finding/1",
  "model_version": "0.1",
  "observer_version": "0.1.2",
  "observed_at_utc": "2026-11-22T00:00:00.120000+00:00",
  "sampled_at_utc": "2026-11-22T00:00:00+00:00",
  "captured_at_utc": "2026-11-22T00:00:00.018000+00:00",
  "fall_score": 0.9518592750169068,
  "fall_probability": null,
  "input_quality_status": "ready",
  "reason": null,
  "unknown_reasons": [],
  "score_threshold": 0.9,
  "streak": 1,
  "consecutive_required": 2,
  "possible_fall": false,
  "possible_fall_onset": false,
  "advisory_onset": true,
  "visibility_status": "tracked",
  "visibility_reason": "current_valid_pose_within_frame_boundary",
  "track_id": "20261122T000000Z.example:track-1",
  "suspected_fall_advisory": {
    "id": "0123456789abcdef0123456789abcdef",
    "message": "Suspected fall—check person.",
    "sampled_at_utc": "2026-11-22T00:00:00+00:00",
    "initial_score": 0.9518592750169068,
    "peak_score": 0.9518592750169068,
    "peak_sampled_at_utc": "2026-11-22T00:00:00+00:00",
    "track_id": "20261122T000000Z.example:track-1"
  },
  "notifications": "disabled"
}
```

An invalid tick with a persisted advisory has a projection like this:

```json
{
  "sampled_at_utc": "2026-11-22T00:00:00.250000+00:00",
  "fall_score": null,
  "fall_probability": null,
  "input_quality_status": "unknown",
  "reason": "invalid_current_pose",
  "unknown_reasons": ["invalid_current_pose"],
  "streak": 0,
  "possible_fall": null,
  "possible_fall_onset": false,
  "advisory_onset": false,
  "visibility_status": "tracking_lost"
}
```

The second projection omits the same `suspected_fall_advisory` object for brevity. The latch is persisted in `runs/advisory_warning.json` per installed directory. Its timestamp and originating track stay fixed. A higher score may update its historical peak for that same track. The warning survives low scores, tracking loss and observer restarts. After a manual clear during continuous high scores, a new advisory requires a fresh crossing. The two-score rule still resets its streak on a low or unknown current score.

Visibility is a separate heuristic. `partially_visible` requires a current valid pose and a clipped box. `likely_out_of_frame` requires two recent associated boxes moving outward near the same boundary and a present frame with no current detection. The thresholds are a 3% edge zone, at least 3.5% outward displacement, a 0.50 s pair limit and 0.75 s expiry. Other losses are `tracking_lost` or `visibility_unknown`. A track ID is an estimated association within one session. Disappearance supplies no fall or normal-activity finding.

## Validation and limits

The advisory policy replay used cached per-tick scores from 17 locked development recordings, verified all 881 frozen decisions, and started each recording unlatched with no manual clear. The first event within the inclusive two seconds after annotated onset matched that fall. One censored fall lacked a usable onset, so its advisory was unadjudicated. There were 145.9 seconds of ordinary and pre-onset negative exposure. [Per-recording advisory replay](Code/video_observer/evidence/advisory_validation_replay.json)

| Metric | Immediate advisory | Unchanged two-score event |
|---|---:|---:|
| Matched / missed falls | 8 / 1 | 7 / 2 |
| Unmatched false / duplicate / unadjudicated | 1 / 0 / 1 | 1 / 0 / 0 |
| Event precision / recall / F1 | 88.9% / 88.9% / 88.9% | 87.5% / 77.8% / 82.4% |
| Median delay among matched falls | 0.84 s | 1.09 s |

Both false events occurred in the same ordinary picking-up clip. For the unchanged inference path, 248/813 ticks were unknown (30.5%). Jetson replay measured decoded-frame-to-score p95 of 75.1 ms overall and 148.0 ms on the 34 retry ticks. All retry ticks exceeded the 140 ms compute allowance. All replay ticks stayed under the 250 ms cadence deadline. Camera delivery, decode, display and MedGemma were outside that timing. The independent holdout of UP-Fall subjects 10–12 and 17 remains incomplete at 1/44 validated archives. [Frozen validation metrics](Code/video_observer/evidence/validation_summary.json)

## Asynchronous MedGemma integration

1. Run a separate local consumer. Tail complete JSONL lines and persist a per-run read offset for durable event delivery. Use `/api/status` for the latest UI view. Polling alone can miss a one-tick onset. Validate `schema_version` and carry the observer and model versions with every input.
2. Deduplicate advisory creations by `suspected_fall_advisory.id` and two-score onsets by run and `sampled_at_utc`. Store advisory clears as operator actions. Keep the two event types distinct, including when both describe the same short interval.
3. Queue a bounded structured summary with event type, timestamps, raw score, null probability, quality reason, visibility evidence and scoped track ID. Preserve null and stale values. Send scores and evidence without camera frames. A review worker can join contemporaneous sensor evidence by UTC and call the existing isolated MedGemma service through its review adapter. Use separate timeouts and a bounded queue so review cannot delay the 4 Hz observer. [Existing review entry point](Deployment/jetson/run_review_strict.py)
4. Render the returned review as an asynchronous note with its source timestamps and result status. The operator retains responsibility for checking the person and clearing the advisory. Review responses have no route into the detector, thresholds, warning latch or notification system.

## Short checks

```bash
PYTHONPATH=Code/video_observer/runtime python3 -B -m unittest discover -s Code/video_observer/tests
(cd Code/video_observer && sha256sum -c SHA256SUMS)
python3 -B Code/video_observer/runtime/video_prototype_v01.py --verify-only
git diff --check
```

The camera-free model check requires the provisioned ONNX. The tests use fixtures. Validation replay inputs remain at `/mnt/ssd/vitalmind-staging/yolo-training-prep-20261121.w34oOI/package_ready/manifests/validation.json` and `/mnt/ssd/vitalmind-staging/same-person-crop-retry-20261121/validation_traces.json` on Jetson. Their hashes are recorded in the advisory replay report. The offline replay entry point accepts `--freeze`, `--validation-manifest`, `--traces` and `--output`. The handoff uses saved results, with no final-test media access.
