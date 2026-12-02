"""Prepare a private, bounded MIMIC-IV vital-value reporting pilot."""

import argparse
from collections import Counter, defaultdict
import csv
import gzip
from hashlib import sha256
from itertools import islice
import json
import math
import os
from pathlib import Path
import tempfile


ITEMS = {
    "220045": ("heart_rate", "Heart Rate", "bpm", 350),
    "220277": ("spo2", "O2 saturation pulseoxymetry", "%", 100),
}
SPLITS = ("train", "validation", "test")
INSTRUCTION = (
    "Write a concise research review note as a JSON object with schema_version, "
    "assessment_state, summary, key_findings, limitations, and follow_up_questions. "
    "Use schema_version 1.0 and assessment_state review_note_generated. Each key finding "
    "has a statement and an evidence_refs list of exact keys from EVIDENCE_INDEX. "
    "Include every supplied value and unit. State which values are unavailable. "
    "Use only supplied observations. Do not infer a diagnosis, trend, or treatment."
)


def stable_hash(*values):
    return sha256(("\0".join(values)).encode()).digest()


def split_for(subject):
    bucket = int.from_bytes(stable_hash("mimic-vitals-split-v1", subject)[:4], "big") % 100
    if bucket < 80:
        return "train"
    return "validation" if bucket < 90 else "test"


def check_item_dictionary(icu):
    with gzip.open(icu / "d_items.csv.gz", "rt", encoding="utf-8", newline="") as stream:
        selected = {row["itemid"]: row for row in csv.DictReader(stream) if row["itemid"] in ITEMS}
    for item, (_, label, unit, _) in ITEMS.items():
        row = selected.get(item, {})
        if (row.get("label"), row.get("unitname"), row.get("linksto")) != (label, unit, "chartevents"):
            raise ValueError(f"Unexpected data dictionary entry for item {item}")


def collect_observations(icu, row_limit):
    groups = defaultdict(dict)
    counts = Counter()
    with gzip.open(icu / "chartevents.csv.gz", "rt", encoding="utf-8", newline="") as stream:
        reader = csv.reader(stream)
        header = next(reader)
        fields = ("subject_id", "stay_id", "charttime", "itemid", "valuenum", "valueuom", "warning")
        subject_col, stay_col, time_col, item_col, value_col, unit_col, warning_col = (
            header.index(name) for name in fields
        )
        for row in islice(reader, row_limit):
            counts["rows_scanned"] += 1
            spec = ITEMS.get(row[item_col])
            if spec is None:
                continue
            name, _, unit, upper = spec
            subject, stay, charttime = row[subject_col], row[stay_col], row[time_col]
            if not (subject and stay and charttime) or row[unit_col] != unit or row[warning_col] == "1":
                counts["excluded_context_unit_or_warning"] += 1
                continue
            try:
                value = float(row[value_col])
            except ValueError:
                counts["excluded_non_numeric"] += 1
                continue
            if not math.isfinite(value) or not 0 < value <= upper:
                counts["excluded_outside_numeric_bounds"] += 1
                continue
            same_time = groups[(subject, stay, charttime)]
            if name in same_time and same_time[name] != value:
                same_time[name] = None
                counts["conflicting_rows"] += 1
            else:
                same_time[name] = value
    return groups, counts


def make_example(values):
    descriptions = (("heart_rate", "Heart rate", "bpm"), ("spo2", "SpO₂", "%"))
    index, findings, observations, missing = {}, [], [], []
    for name, label, unit in descriptions:
        value = values.get(name)
        ref = f"/measurements/{name}"
        index[ref] = {"value": value, "unit": unit, "status": "present" if value is not None else "missing"}
        if value is None:
            missing.append(label)
            continue
        rendered = str(int(value)) if value.is_integer() else repr(value)
        separator = "" if unit == "%" else " "
        statement = f"{label} was charted at {rendered}{separator}{unit}."
        observations.append(statement)
        findings.append({"statement": statement, "evidence_refs": [ref]})
    note = {
        "schema_version": "1.0",
        "assessment_state": "review_note_generated",
        "summary": " ".join(observations),
        "key_findings": findings,
        "limitations": ["This is an ICU chart observation without symptoms or trend context."]
        + (["Unavailable in the supplied observation: " + ", ".join(missing) + "."] if missing else []),
        "follow_up_questions": [],
    }
    prompt = INSTRUCTION + "\nEVIDENCE_INDEX:\n" + json.dumps(index, ensure_ascii=False, separators=(",", ":"))
    return {
        "prompt": [{"role": "user", "content": prompt}],
        "completion": [{"role": "assistant", "content": json.dumps(note, ensure_ascii=False, separators=(",", ":"))}],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mimic-iv", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--max-chart-rows", type=int, default=2_000_000)
    args = parser.parse_args()
    if args.max_chart_rows < 1 or args.output.exists():
        parser.error("Specify a positive row limit and a new output directory")
    os.umask(0o077)
    icu = args.mimic_iv / "icu"
    check_item_dictionary(icu)
    groups, counts = collect_observations(icu, args.max_chart_rows)
    patients = defaultdict(list)
    for (subject, stay, charttime), values in groups.items():
        if any(value is not None for value in values.values()):
            patients[subject].append((stable_hash("mimic-vitals-example-v1", stay, charttime), values))
    if {split_for(subject) for subject in patients} != set(SPLITS):
        raise SystemExit("Pilot has insufficient subject coverage across splits.")

    pending = Path(tempfile.mkdtemp(prefix=args.output.name + ".incoming-", dir=args.output.parent))
    manifest = {
        "dataset": "MIMIC-IV v3.1 ICU chartevents",
        "sampling": "Bounded CSV prefix, up to four stable-hash-selected times per patient",
        "pairing": "Same ICU stay and identical charttime",
        "split": "Fixed subject hash, target 80/10/10; no subject identifiers in prompts",
        "targets": "Deterministic chart-value summaries; no clinician-authored notes or diagnoses",
        "source_counts": dict(counts),
        "splits": {},
    }
    for split in SPLITS:
        examples = Counter()
        subjects = 0
        with (pending / f"{split}.jsonl").open("x", encoding="utf-8") as output:
            for subject in sorted(patients):
                if split_for(subject) != split:
                    continue
                subjects += 1
                for _, values in sorted(patients[subject], key=lambda item: item[0])[:4]:
                    examples["paired" if all(values.get(name) is not None for name in ("heart_rate", "spo2")) else "single"] += 1
                    output.write(json.dumps(make_example(values), ensure_ascii=False) + "\n")
        manifest["splits"][split] = {"patients": subjects, "examples": sum(examples.values()), **examples}
    (pending / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    pending.rename(args.output)
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
