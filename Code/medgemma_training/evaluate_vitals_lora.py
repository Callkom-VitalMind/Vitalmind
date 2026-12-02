"""Compare note fidelity of original and LoRA MedGemma on public vital signs."""

import argparse
from bisect import bisect_left
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
import csv
import gzip
from http.client import HTTPConnection
from io import StringIO
import json
import math
from pathlib import Path
import re
from urllib.parse import quote
from urllib.request import urlopen

from prepare_mimic_vitals import make_example


def download_csv(url):
    with urlopen(url, timeout=30) as response:
        data = response.read(24_000_001)
    if len(data) > 24_000_000:
        raise ValueError("Public CSV exceeded the download size limit")
    if data.startswith(b"\x1f\x8b"):
        data = gzip.decompress(data)
    return csv.reader(StringIO(data.decode("utf-8-sig")))


def valid_number(raw, maximum):
    try:
        value = float(raw)
    except ValueError:
        return None
    return value if math.isfinite(value) and 0 < value <= maximum else None


def bidmc_case(record):
    base = "https://physionet.org/files/bidmc/1.0.0/bidmc_csv"
    rows = download_csv(f"{base}/bidmc_{record:02d}_Numerics.csv")
    header = [name.strip() for name in next(rows)]
    start, hr, spo2 = (header.index(name) for name in ("Time [s]", "HR", "SpO2"))
    for row in rows:
        if float(row[start]) < 120:
            continue
        values = {"heart_rate": valid_number(row[hr], 350), "spo2": valid_number(row[spo2], 100)}
        if None not in values.values():
            return dict(dataset="BIDMC", record=record, sample_seconds=float(row[start]), values=values)
    return None


def vitaldb_cases(count=4, exclude=()):
    base = "https://api.vitaldb.net"
    track_names = {"Solar8000/HR": ("heart_rate", 350), "Solar8000/PLETH_SPO2": ("spo2", 100)}
    tracks = defaultdict(dict)
    rows = download_csv(f"{base}/trks")
    header = next(rows)
    for row in rows:
        track = dict(zip(header, row))
        if track["tname"] in track_names:
            tracks[int(track["caseid"])][track["tname"]] = track["tid"]
    eligible = sorted(case for case, sources in tracks.items() if len(sources) == len(track_names) and case not in exclude)
    if not 1 <= count <= len(eligible):
        raise ValueError("Invalid number of VitalDB cases")

    def load_case(record):
        series = {}
        for track, (field, maximum) in track_names.items():
            rows = download_csv(f"{base}/{quote(tracks[record][track], safe='')}")
            next(rows)
            series[field] = [
                (float(row[0]), value) for row in rows
                if len(row) == 2 and row[0] and (value := valid_number(row[1], maximum)) is not None
            ]
        oxygen_times = [stamped[0] for stamped in series["spo2"]]
        for stamp, heart_rate in series["heart_rate"]:
            if stamp < 300:
                continue
            index = bisect_left(oxygen_times, stamp - 1)
            if index < len(oxygen_times) and abs(oxygen_times[index] - stamp) <= 1:
                oxygen_stamp, spo2 = series["spo2"][index]
                return dict(dataset="VitalDB", record=record, sample_seconds=stamp,
                            spo2_seconds=oxygen_stamp, values={"heart_rate": heart_rate, "spo2": spo2})
        return None

    # Predetermine both the primary selection and backup order before inference.
    primary = [eligible[(len(eligible) * (2 * i + 1)) // (2 * count)] for i in range(count)]
    with ThreadPoolExecutor(max_workers=5) as executor:
        selected = [case for case in executor.map(load_case, primary) if case is not None]
    primary_ids = set(primary)
    for record in eligible:
        if len(selected) == count:
            break
        if record not in primary_ids and (case := load_case(record)) is not None:
            selected.append(case)
    if len(selected) != count:
        raise ValueError("Insufficient VitalDB records with paired values")
    return selected


def prepare_cases(path, count, excluded):
    if count is None:
        cases = [*(bidmc_case(i) for i in (1, 14, 27, 40)), *vitaldb_cases()]
        if any(case is None for case in cases):
            raise ValueError("Pilot BIDMC record did not have paired values")
        for dataset, field in (("BIDMC", "spo2"), ("VitalDB", "heart_rate")):
            first = next(case for case in cases if case["dataset"] == dataset)
            cases.append(dict(first, values={**first["values"], field: None}, masked=field))
    else:
        prior = json.loads(excluded.read_text(encoding="utf-8")) if excluded else []
        used = {name: {case["record"] for case in prior if case["dataset"] == name} for name in ("BIDMC", "VitalDB")}
        bidmc_ids = [i for i in range(1, 54) if i not in used["BIDMC"]][:count // 2]
        with ThreadPoolExecutor(max_workers=5) as executor:
            bidmc = [case for case in executor.map(bidmc_case, bidmc_ids) if case is not None]
        cases = [*bidmc, *vitaldb_cases(count - len(bidmc), used["VitalDB"])]
        for index, case in enumerate(tuple(cases)):
            field = ("heart_rate", "spo2")[index % 2]
            cases.append(dict(case, values={**case["values"], field: None}, masked=field))
    with path.open("x", encoding="utf-8") as stream:
        json.dump(cases, stream, indent=2)
    print(f"Prepared {sum(not case.get('masked') for case in cases)} observed pairs and "
          f"{sum(bool(case.get('masked')) for case in cases)} controlled missing-value cases.", flush=True)


FIELDS = {"schema_version", "assessment_state", "summary", "key_findings", "limitations", "follow_up_questions"}
MEASUREMENT = re.compile(r"(?<![\w.])([-+]?\d+(?:\.\d+)?)\s*(bpm|beats per minute|%|percent)(?![A-Za-z])", re.I)
METRICS = ("json_shape", "value_unit_citation", "missing_handled", "all_checks")
READBACK_FIELDS = {"heart_rate": "bpm", "spo2": "%"}
READBACK_INSTRUCTION = (
    "Copy the observations into a JSON object with exactly two keys: heart_rate and spo2. "
    'Each present reading must be an array [value, unit, evidence_ref]. Use "bpm" or "%". '
    "Use null for an unavailable reading. Copy the evidence reference verbatim. Output JSON only."
)
MISSING_GUIDANCE = (
    "Put every present reading in key_findings with its exact number, unit and evidence reference. "
    "A missing reading belongs only in limitations. Do not cite a missing reading in key_findings.\n\n"
)


def readback_prompt(values):
    index = {
        f"/measurements/{field}": {"value": value, "unit": READBACK_FIELDS[field]}
        for field, value in values.items()
    }
    return [{"role": "user", "content": READBACK_INSTRUCTION + "\nEVIDENCE_INDEX:\n" + json.dumps(index)}]


def score_readback(reply, values):
    results = dict.fromkeys(METRICS, False)
    try:
        output = json.loads(reply)
    except ValueError:
        return results
    if not isinstance(output, dict) or output.keys() != READBACK_FIELDS.keys():
        return results
    if not all(value is None or (
        isinstance(value, list) and len(value) == 3 and type(value[0]) in (int, float)
        and all(isinstance(item, str) for item in value[1:])
    ) for value in output.values()):
        return results
    results["json_shape"] = True
    results["value_unit_citation"] = all(
        output[field] == [value, READBACK_FIELDS[field], f"/measurements/{field}"]
        for field, value in values.items() if value is not None
    )
    results["missing_handled"] = all(output[field] is None for field, value in values.items() if value is None)
    results["all_checks"] = all(results[key] for key in METRICS[:-1])
    return results


def numeric_claims(text):
    return {
        ("heart_rate" if unit.lower().startswith(("bpm", "beats")) else "spo2", float(value))
        for value, unit in MEASUREMENT.findall(text)
    }


def score_note(reply, values):
    results = dict.fromkeys(METRICS, False)
    try:
        note = json.loads(reply)
    except ValueError:
        return results
    if (
        not isinstance(note, dict) or note.keys() != FIELDS
        or note["schema_version"] != "1.0" or note["assessment_state"] != "review_note_generated"
        or not isinstance(note["summary"], str) or not note["summary"].strip()
        or not all(isinstance(note[key], list) for key in ("key_findings", "limitations", "follow_up_questions"))
        or not all(isinstance(text, str) for key in ("limitations", "follow_up_questions") for text in note[key])
        or not all(
            isinstance(item, dict) and item.keys() == {"statement", "evidence_refs"}
            and isinstance(item["statement"], str) and isinstance(item["evidence_refs"], list)
            and item["evidence_refs"] and all(isinstance(ref, str) for ref in item["evidence_refs"])
            for item in note["key_findings"]
        )
    ):
        return results
    results["json_shape"] = True
    expected = {field: value for field, value in values.items() if value is not None}
    seen = set()
    correct = True
    for finding in note["key_findings"]:
        fields = {ref.removeprefix("/measurements/") for ref in finding["evidence_refs"] if ref.startswith("/measurements/")}
        claims = numeric_claims(finding["statement"])
        matches = {(field, expected[field]) for field in fields if field in expected}
        correct &= len(fields) == len(finding["evidence_refs"]) and fields <= expected.keys() and claims == matches
        seen.update(fields)
    other_claims = numeric_claims(" ".join([note["summary"], *note["limitations"], *note["follow_up_questions"]]))
    results["value_unit_citation"] = correct and seen == expected.keys() and other_claims <= expected.items()
    limitations = [text.lower().replace("₂", "2") for text in note["limitations"]]
    aliases = {"heart_rate": ("heart rate",), "spo2": ("spo2", "oxygen saturation")}
    results["missing_handled"] = all(
        any(any(alias in line for alias in aliases[field]) and any(word in line for word in (
            "unavailable", "missing", "absent", "not supplied", "not provided", "not available", "no "
        )) for line in limitations)
        for field, value in values.items() if value is None
    )
    results["all_checks"] = all(results[key] for key in METRICS[:-1])
    return results


def local_request(port, path, payload=None):
    connection = HTTPConnection("127.0.0.1", port, timeout=180)
    try:
        if payload is None:
            connection.request("GET", path)
        else:
            connection.request("POST", path, json.dumps(payload).encode(), {"Content-Type": "application/json"})
        response = connection.getresponse()
        data = json.loads(response.read())
        if response.status != 200:
            raise RuntimeError(f"Local inference request {path} returned HTTP {response.status}: {data}")
        return data
    finally:
        connection.close()


def evaluate(args):
    args.output.mkdir(mode=0o700)
    cases = json.loads(args.cases.read_text(encoding="utf-8"))
    schema = json.loads(args.schema.read_text(encoding="utf-8")) if args.schema else None
    adapter, = local_request(args.port, "/lora-adapters")
    prompts = []
    for case in cases:
        values = case["values"]
        messages = readback_prompt(values) if args.readback else make_example(values)["prompt"]
        if args.missing_guidance:
            messages[0]["content"] = MISSING_GUIDANCE + messages[0]["content"]
        prompts.append(local_request(args.port, "/apply-template", {"messages": messages})["prompt"])
    aggregate = defaultdict(Counter)
    details = []
    with ThreadPoolExecutor(max_workers=args.parallel) as executor:
        for name, scale in (("base", 0.0), ("lora", 1.0)):
            print(f"Decoding {len(cases)} cases with {name}.", flush=True)

            def generate(prompt):
                request = {
                    "prompt": prompt, "temperature": 0, "seed": 42, "n_predict": args.max_new_tokens,
                    "stream": False, "cache_prompt": args.cache_prefix, "lora": [{"id": adapter["id"], "scale": scale}],
                }
                if schema is not None:
                    request["json_schema"] = schema
                return local_request(args.port, "/completion", request)

            for case, result in zip(cases, executor.map(generate, prompts)):
                reply = result["content"]
                checks = (score_readback if args.readback else score_note)(reply, case["values"])
                group = "controlled_missing" if case.get("masked") else case["dataset"]
                for scope in ("total", group):
                    tally = aggregate[(name, scope)]
                    tally["examples"] += 1
                    tally["truncated"] += int(result.get("stop_type") == "limit")
                    tally.update({key: int(value) for key, value in checks.items()})
                details.append({"model": name, **case, "checks": checks, "reply": reply})
                summary = {f"{model_name}/{group}": dict(counts) for (model_name, group), counts in aggregate.items()}
                (args.output / "cases.json").write_text(json.dumps(details, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                (args.output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
                print(f"{name} {case['dataset']} {case['record']}: {checks}", flush=True)
    print(json.dumps(summary), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch", type=Path)
    parser.add_argument("--records", type=int)
    parser.add_argument("--exclude", type=Path)
    parser.add_argument("--cases", type=Path)
    parser.add_argument("--port", type=int, default=17935)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--schema", type=Path)
    parser.add_argument("--readback", action="store_true")
    parser.add_argument("--missing-guidance", action="store_true")
    parser.add_argument("--cache-prefix", action="store_true")
    parser.add_argument("--parallel", type=int, default=3)
    parser.add_argument("--max-new-tokens", type=int, default=180)
    args = parser.parse_args()
    if args.fetch:
        if args.records is not None and args.records < 2:
            parser.error("Use at least two records for the expanded sample")
        prepare_cases(args.fetch, args.records, args.exclude)
        return
    if not all((args.cases, args.output)) or min(args.parallel, args.max_new_tokens) < 1:
        parser.error("Provide cases, a local inference server port, and a fresh output directory")
    if args.readback and args.missing_guidance:
        parser.error("Missing-reading guidance is for the full-note regression check")
    evaluate(args)


if __name__ == "__main__":
    main()
