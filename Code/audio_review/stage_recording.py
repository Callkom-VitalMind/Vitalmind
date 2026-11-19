"""One saved Control D/TMP117 window to a validated VitalMind review and audit."""
import argparse
import json
import math
from datetime import timedelta
from pathlib import Path
import sys

import numpy as np

from replay_audio import EPOCH, Yamnet, load_window, replay
from temporal_evidence import EvidenceTime, time_link

AI_DIR = Path(__file__).resolve().parents[2] / "ai_v1"
sys.path.insert(0, str(AI_DIR))
import review_window as contract


def iso(timestamp_us):
    return (EPOCH + timedelta(microseconds=timestamp_us)).isoformat().replace("+00:00", "Z")


def columns(data, names, kinds):
    arrays = [data[name] for name in names]
    if any(array.ndim != 1 or array.dtype.kind not in kind
           for array, kind in zip(arrays, kinds)):
        raise ValueError(f"Invalid NPZ column dimensions/types: {', '.join(names)}")
    if len({len(array) for array in arrays}) != 1:
        raise ValueError(f"Mismatched NPZ columns: {', '.join(names)}")
    return arrays


def measurement(value, unit, source, status, age):
    return dict(value=value if status == "present" else None, unit=unit, source=source,
                status=status, quality="not_assessed", age_s=age)


def latest(rows, window, freshness_s, timing_basis):
    # Keep the latest event even when invalid; an invalid newer frame can
    # indicate contact loss, so don't silently fall back to an older valid one.
    in_window = sorted((row for row in rows if window.start_us <= row[0] < window.end_us),
                       key=lambda row: row[0])
    audit = {"rows": len(rows), "out_of_window": len(rows) - len(in_window),
             "timing_basis": timing_basis, "selected_timestamp_us": None,
             "selected_row": None, "freshness_s": freshness_s}
    if not in_window:
        audit["status"] = "invalid" if rows else "missing"
        return None, audit["status"], None, audit, []
    stamp, valid, values, row_number, identity = in_window[-1]
    age = (window.end_us - stamp) / 1_000_000
    tied = [row for row in in_window if row[0] == stamp]
    conflict = any((row[1], row[2], row[4]) != (valid, values, identity) for row in tied)
    reused_id = identity is not None and any(row[4] == identity and row[0] != stamp for row in rows)
    status = "invalid" if not valid or conflict or reused_id else "stale" if age >= freshness_s else "present"
    audit.update(status=status, latest_event_us=stamp, latest_event_age_s=age)
    if conflict:
        audit["reason"] = "conflicting_latest_events"
    elif reused_id:
        audit["reason"] = "reused_reading_id"
    if status != "present":
        return None, status, age, audit, []

    audit.update(selected_timestamp_us=stamp, selected_row=row_number, reading_id=identity)
    # Provide a receipt-time trace separately from physiological trends. Reset
    # at invalid observations, repeated IDs at different times or source ambiguity.
    trace, previous = [], None
    for t, eligible, vals, _, item_id in in_window:
        if not eligible:
            trace.clear()
            previous = None
            continue
        if previous is not None:
            if (t, item_id, vals) == previous:
                continue
            if t <= previous[0] or (item_id is not None and item_id <= previous[1]):
                trace.clear()
        trace.append({"timestamp_us": t, "values": list(vals)})
        previous = t, item_id, vals
    return values, status, age, audit, trace


def finite(value):
    return float(value) if math.isfinite(value) else None


def stage(path, scorer=None, threshold=None, *, forearm_skin=False, freshness_s=3.0):
    if not math.isfinite(freshness_s) or freshness_s <= 0:
        raise ValueError("Freshness must be positive and finite.")
    window = load_window(path)
    with np.load(path, allow_pickle=False) as data:
        if data["schema_version"].item() != 2:
            raise ValueError("Expected Control D recorder schema v2.")
        ts, ids, flags, status, source, basis, spo2, hr = columns(data, (
            "vitals_measurement_timestamp_us", "oximeter_reading_id", "oximeter_valid",
            "oximeter_status", "vitals_source", "vitals_timing_basis", "spo2_percent",
            "heart_rate_bpm"), ("i", "iu", "b", "U", "U", "U", "f", "f"))
        rows = []
        for i, (stamp, identity, flag, state, src, timing, oxygen, pulse) in enumerate(
                zip(ts, ids, flags, status, source, basis, spo2, hr)):
            values = (finite(oxygen), finite(pulse))
            good = (flag and state == "valid" and src == "control_d" and identity > 0
                    and timing == "esp32_ble_receive"
                    and values[0] is not None and 1 <= values[0] <= 100
                    and values[1] is not None and 1 <= values[1] <= 254)
            rows.append((int(stamp), bool(good), values, i, int(identity)))
        values, ox_status, age, ox_audit, trace = latest(rows, window, freshness_s, "esp32_ble_receive")

        temp_keys = ("tmp117_timestamp_unix_us", "tmp117_valid", "tmp117_raw_1_128_c")
        present_keys = [key in data for key in temp_keys]
        if any(present_keys) and not all(present_keys):
            raise ValueError("Incomplete TMP117 column group.")
        temp_rows = []
        if all(present_keys):
            stamps, valid, raw = columns(data, temp_keys, ("i", "b", "i"))
            temp_rows = [(int(t), bool(ok and -32767 <= v <= 32767), (int(v) / 128.0,), i, None)
                         for i, (t, ok, v) in enumerate(zip(stamps, valid, raw))]
        temp, temp_status, temp_age, temp_audit, _ = latest(
            temp_rows if forearm_skin else [], window, freshness_s, "tmp117_register_read")
        if not forearm_skin and temp_rows:
            temp_audit.update(reason="forearm_site_not_confirmed", rows=len(temp_rows))

        ecg_times, ecg_values = columns(data, ("ecg_timestamp_unix_us", "ecg_adc_counts"), ("i", "iu"))
        has_ecg = len(ecg_values) > 0
        rate = int(data["ecg_sample_rate_hz"]) if has_ecg else None
        ecg_ok = (not has_ecg or (rate > 0 and np.all(np.diff(ecg_times) > 0)
                                  and window.start_us <= int(ecg_times[0])
                                  and int(ecg_times[-1]) < window.end_us))
        ecg = dict(source="AD8232", available=has_ecg,
                   quality="not_assessed" if ecg_ok else "poor",
                   sample_rate_hz=rate if rate and rate > 0 else None, coverage_fraction=None,
                   processing_status="not_run", processor_id=None,
                   features={"heart_rate_bpm": None, "detected_beats": None}, findings=[],
                   leads_off=None)

    audio, audio_audit = replay(window, scorer, threshold)
    oximeter_source = "control_d_oximeter_esp32_ble_receive"
    record = dict(
        schema_version="1.0",
        window=dict(id=f"unix_us:{window.start_us}", session_id=window.session_id,
                    end_time_utc=iso(window.end_us), duration_s=(window.end_us-window.start_us)/1_000_000),
        context=dict(age_years=None, symptoms=None, known_conditions=None,
                     on_supplemental_oxygen=None, source=None),
        measurements=dict(
            spo2=measurement(values[0] if values else None, "percent", oximeter_source, ox_status, age),
            pulse_rate=measurement(values[1] if values else None, "bpm", oximeter_source, ox_status, age),
            skin_temperature=dict(measurement(temp[0] if temp else None, "degC", "TMP117",
                                             temp_status, temp_age), site="forearm_skin")),
        signals=dict(
            ecg=ecg, audio=audio,
            ppg=dict(source="not_captured_with_control_d", available=False, quality="not_assessed",
                     sample_rate_hz=None, coverage_fraction=None, processing_status="not_run",
                     processor_id=None, features={"pulse_rate_bpm": None}, findings=[]),
            camera=dict(source="camera_preview_only", available=False, quality="not_assessed",
                        frames_available=None, processing_status="not_run")),
        history=dict(available_duration_s=0, trends=[]))
    # This capture cannot bound optical acquisition latency or audio/oximeter
    # clock error. A matching five-second bucket never overrides that limitation.
    stamp = ox_audit["selected_timestamp_us"]
    ox_time = EvidenceTime(window.session_id, "reported_unix_us", stamp, stamp, None) if stamp is not None else None
    timing = [
        {"audio_block": i, "relative_to": "/measurements/spo2",
         "verdict": time_link(EvidenceTime(window.session_id, "reported_unix_us", block["start_unix_us"],
                                          block["end_unix_us"], None), ox_time, 500_000)}
        for i, block in enumerate(audio_audit["scored_blocks"]) if block["flagged"]
    ]
    audit = dict(
        window=record["window"], window_close_reason=window.close_reason,
        oximeter=ox_audit, oximeter_receipt_time_trace=trace, tmp117=temp_audit,
        ecg=dict(recorded_samples=len(ecg_values), usable_timing=bool(ecg_ok), analyzed=False),
        audio=audio_audit, experimental_link_tolerance_us=500_000, audio_spo2_timing=timing)
    input_schema, _ = contract.load_schemas()
    contract.validate_input(record, input_schema)
    return record, audit


def baseline_review(record):
    """Render a reproducible reference note without calling a language model."""
    findings = []
    names = {"spo2": ("Control D reported SpO₂", "%"), "pulse_rate": ("Control D reported pulse", " bpm"),
             "skin_temperature": ("TMP117 forearm skin temperature", " °C")}
    missing = []
    for key, value in record["measurements"].items():
        label, unit = names[key]
        if value["status"] == "present":
            findings.append(dict(statement=f"{label}: {value['value']}{unit}.",
                                 evidence_refs=[f"/measurements/{key}"]))
        else:
            missing.append(f"{key}: {value['status']}")
    limitations = ["; ".join(missing) + "."] if missing else []
    audio = record["signals"]["audio"]
    if audio["findings"]:
        findings.extend(dict(statement=text, evidence_refs=["/signals/audio"]) for text in audio["findings"])
    else:
        limitations.append("Audio has no processed findings.")
    limitations.append("No ECG interpretation or verified cross-sensor timing.")
    if record["measurements"]["spo2"]["status"] == "present":
        limitations.append("Oximeter timing is BLE receipt time.")
    return dict(schema_version="1.0", assessment_state="review_note_generated" if findings else "insufficient_evidence",
                summary=" ".join(f["statement"] for f in findings) or "No usable findings in this saved window.",
                key_findings=findings, limitations=limitations, follow_up_questions=[])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("window", type=Path)
    parser.add_argument("--output", type=Path, required=True, help="New output directory")
    parser.add_argument("--tmp117-forearm", action="store_true",
                        help="Use TMP117 only if the recording is confirmed to be from the forearm.")
    parser.add_argument("--freshness-s", type=float, default=3.0)
    parser.add_argument("--model", type=Path, help="Local YAMNet Lite artifact (optional)")
    parser.add_argument("--threshold", type=float, help="Explicit experimental score threshold")
    args = parser.parse_args()
    if bool(args.model) != (args.threshold is not None):
        parser.error("Use --model with --threshold.")
    if args.output.exists():
        parser.error("Choose a new output directory.")
    try:
        scorer = Yamnet(args.model) if args.model else None
        record, audit = stage(args.window, scorer, args.threshold, forearm_skin=args.tmp117_forearm,
                              freshness_s=args.freshness_s)
        note = baseline_review(record)
        _, output_schema = contract.load_schemas()
        if errors := contract.validate_output(note, record, output_schema):
            raise ValueError("; ".join(errors))
        payloads = {"input.json": record, "audit.json": audit, "baseline_review.json": note}
        encoded = {name: json.dumps(obj, indent=2, allow_nan=False) + "\n" for name, obj in payloads.items()}
        args.output.mkdir(parents=True, exist_ok=False)
        for name, body in encoded.items():
            (args.output / name).write_text(body, encoding="utf-8")
    except Exception as exc:
        parser.exit(2, f"Recording staging failed: {exc}\n")
    print(f"Validated input, audit and deterministic review saved to {args.output}.")
    print("No MedGemma call; cross-stream alignment remains unverified.")


if __name__ == "__main__":
    main()
