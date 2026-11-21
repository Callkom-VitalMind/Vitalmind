"""Retry only the predeclared untouched UP-Fall subject cohort."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import html
import json
from pathlib import Path
import re
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urlparse
from urllib.request import Request, urlopen

from download_upfall_reserved import DriveForm, download_one
import download_upfall_reserved as downloader


def fetch_archive(url, expected_id):
    source = urlparse(url)
    assert source.hostname == "drive.google.com" and parse_qs(source.query)["id"] == [expected_id]
    initial = "https://drive.google.com/uc?" + urlencode({"export": "download", "id": expected_id})

    def request(address):
        try:
            return urlopen(Request(address, headers={"User-Agent": "Mozilla/5.0"}), timeout=20)
        except HTTPError as error:
            if error.code in (403, 429):
                page = error.read(65536).decode("utf-8", errors="replace")
                detail = rejection(page)
                raise ValueError(f"HTTP {error.code}: {detail}") from error
            raise

    def is_file(response):
        return response.headers.get_content_type() in ("application/octet-stream", "application/zip",
                                                        "application/x-zip-compressed")

    response = request(initial)
    if is_file(response):
        return response
    with response:
        page = response.read(131072).decode("utf-8", errors="replace")
    form = DriveForm()
    form.feed(page)
    if form.action != "https://drive.usercontent.google.com/download":
        raise ValueError(rejection(page))
    if form.fields.get("id") != expected_id or form.fields.get("confirm") != "t":
        raise ValueError("Publisher confirmation does not match requested archive")
    response = request(form.action + "?" + urlencode(form.fields))
    if is_file(response):
        return response
    with response:
        page = response.read(131072).decode("utf-8", errors="replace")
    raise ValueError(rejection(page))


def rejection(page):
    if re.search(r"quota exceeded|too many users have viewed or downloaded", page, re.I):
        return "Publisher Google Drive quota exceeded"
    match = re.search(r"<title[^>]*>([^<]+)</title>", page, re.I)
    return "No ZIP returned" + (": " + html.unescape(match[1]).strip()[:150] if match else "")


def fetch_direct(url, expected_id):
    source = urlparse(url)
    assert source.hostname == "drive.google.com" and parse_qs(source.query)["id"] == [expected_id]
    query = urlencode(dict(id=expected_id, export="download", confirm="t"))
    address = "https://drive.usercontent.google.com/download?" + query
    try:
        response = urlopen(Request(address, headers={"User-Agent": "Mozilla/5.0"}), timeout=25)
    except HTTPError as error:
        page = error.read(65536).decode("utf-8", errors="replace")
        raise ValueError(f"HTTP {error.code}: {rejection(page)}") from error
    if response.headers.get_content_type() in ("application/octet-stream", "application/zip",
                                               "application/x-zip-compressed"):
        return response
    with response:
        raise ValueError(rejection(response.read(131072).decode("utf-8", errors="replace")))


def reserved_rows(manifest, protocol):
    subjects = set(protocol["subjects"])
    activities = set(protocol["activities"])
    assert subjects == {15, 16, 17} and not subjects & set(protocol["excluded_upfall_subjects"])
    rows = [row for row in manifest["recordings"] if row["subject"] in subjects]
    assert len(rows) == protocol["expected_recordings"] == 33
    assert {(row["subject"], row["activity"], row["camera"], row["trial"]) for row in rows} == {
        (subject, activity, protocol["camera"], protocol["trial"])
        for subject in subjects for activity in activities
    }
    assert len({row["camera1_url"] for row in rows}) == len(rows)
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--protocol", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--direct-retry", action="store_true")
    args = parser.parse_args()
    manifest = json.loads(args.manifest.read_text())
    protocol = json.loads(args.protocol.read_text())
    rows = reserved_rows(manifest, protocol)
    downloader.open_publisher_archive = fetch_direct if args.direct_retry else fetch_archive
    media = args.output / "media"
    media.mkdir(parents=True, exist_ok=True)
    existing = {}
    receipt = args.output / "download_results.json"
    if args.direct_retry and receipt.exists():
        existing = {item["id"]: item for item in json.loads(receipt.read_text())
                    if item["status"] != "failed" and (media / (item["id"] + "Camera1.zip")).is_file()}
        assert set(existing) <= {row["id"] for row in rows}
    results = list(existing.values())
    with ThreadPoolExecutor(max_workers=4) as pool:
        tasks = {pool.submit(download_one, row, media): row for row in rows if row["id"] not in existing}
        for task in as_completed(tasks):
            row = tasks[task]
            try:
                result = task.result()
            except Exception as error:
                result = dict(id=row["id"], status="failed", error=f"{type(error).__name__}: {error}")
            results.append(result)
            print(json.dumps(result), flush=True)
    results.sort(key=lambda result: result["id"])
    receipt.write_text(json.dumps(results, indent=2) + "\n")
    successful = sum(result["status"] != "failed" for result in results)
    print(f"Validated {successful}/{len(rows)} publisher archives", flush=True)


if __name__ == "__main__":
    main()
