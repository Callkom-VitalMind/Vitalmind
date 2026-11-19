"""Independent adapter v0.1 for the deployed five-second summary, not recovered historical code."""
import copy
import datetime as dt
import json
import math
from pathlib import Path
from ai_v1 import review_window as core

VERSION = "summary_adapter_0.1"
ROOT = Path(__file__).resolve().parent

def number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)

def audited(row):
    return {k: ("nonfinite:"+str(v) if isinstance(v, float) and not math.isfinite(v) else v)
            for k,v in row.items()}

def adapt(window, freshness_s=3.0):
    if not number(freshness_s) or freshness_s <= 0:
        raise ValueError("freshness_s must be positive")
    start, end = window["window_start_unix_us"], window["window_end_unix_us"]
    if not all(isinstance(x, int) and not isinstance(x, bool) for x in (start, end)) or end-start != 5_000_000:
        raise ValueError("Expected an exact five-second Unix-microsecond interval")
    if window.get("time_basis") != "unix_us" or window.get("complete") is not True:
        raise ValueError("Only completed Unix-time windows may be adapted")
    if not window.get("session_id"):
        raise ValueError("Missing producer session identity")
    record = json.loads((ROOT/"ai_v1/examples/all_missing.json").read_text())
    record["window"] = dict(id=window["window_id"], session_id=window["session_id"],
        end_time_utc=dt.datetime.fromtimestamp(end/1e6, dt.timezone.utc).isoformat().replace("+00:00", "Z"), duration_s=5)
    audit = dict(adapter_version=VERSION, freshness_s=freshness_s,
        freshness_policy="Engineering default; sensor latency/calibration not validated",
        timing_basis="esp32_ble_receive; oximeter internal averaging latency unknown",
        cross_stream_precision_validated=False, decisions=[], selected={},
        producer_flags=window.get("quality_flags", []), audio_diagnostics=copy.deepcopy(window["audio"]))
    rows = window["vitals"].get("readings")
    if not isinstance(rows, list):
        raise ValueError("Producer must export all readings, not only latest")
    if window["vitals"].get("overflow"):
        raise ValueError("Producer reading buffer overflow; window cannot be audited completely")
    candidates, seen = [], set()
    for row in rows:
        reason = None
        stamp, identity = row.get("timestamp_us"), row.get("reading_id")
        if not isinstance(stamp, int) or isinstance(stamp, bool) or not start <= stamp < end:
            reason = "outside_interval_or_unknown_timestamp"
        elif row.get("source") != "control_d" or row.get("timing_basis") != "esp32_ble_receive":
            reason = "unsupported_source_or_timing"
        elif not isinstance(identity, int) or isinstance(identity, bool) or identity < 1:
            reason = "invalid_reading_id"
        elif identity in seen:
            reason = "duplicate_reading_id"
        else:
            seen.add(identity)
            if row.get("valid") is not True or row.get("status") != "valid":
                reason = "device_invalid"
            elif not all(number(row.get(k)) and lo <= row[k] <= hi for k,lo,hi in
                         (("spo2_percent",1,100),("heart_rate_bpm",1,254))):
                reason = "invalid_scalar"
            elif (end-stamp)/1e6 > freshness_s:
                reason = "stale_at_window_end"
        audit["decisions"].append(dict(reading=audited(row), decision=reason or "eligible"))
        if reason is None:
            candidates.append(row)
    if candidates:
        selected = max(candidates, key=lambda row: row["timestamp_us"])
        for name,key in (("spo2","spo2_percent"),("pulse_rate","heart_rate_bpm")):
            record["measurements"][name].update(value=selected[key], status="present",
                quality="not_assessed", age_s=(end-selected["timestamp_us"])/1e6)
            audit["selected"][name] = copy.deepcopy(selected)
    elif rows:
        reasons = {x["decision"] for x in audit["decisions"]}
        status = "stale" if "stale_at_window_end" in reasons else "invalid"
        for name in ("spo2", "pulse_rate"):
            record["measurements"][name]["status"] = status
    audio = window["audio"]
    count, rate, channels = audio.get("sample_count"), audio.get("sample_rate_hz"), audio.get("channels")
    if not isinstance(count, int) or isinstance(count, bool) or count < 0:
        raise ValueError("Invalid audio sample count")
    if count:
        if not number(rate) or rate <= 0 or channels not in (1,2):
            raise ValueError("Captured audio needs actual rate and channel metadata")
        record["signals"]["audio"].update(available=True, sample_rate_hz=rate, channels=channels,
            quality="poor" if audio.get("clipped_samples",0) else "not_assessed")
    # Counts alone do not establish temporal coverage; RMS/peak are engineering diagnostics,
    # not cough/clinical findings. Unsupported modalities and features remain null/not_run.
    audit["omitted"] = ["Temperature source/site not verified", "No ECG/PPG processor",
        "No cough/audio interpretation processor", "No history/trend calculation"]
    schema,_ = core.load_schemas()
    core.validate_input(record, schema)
    return record, audit
