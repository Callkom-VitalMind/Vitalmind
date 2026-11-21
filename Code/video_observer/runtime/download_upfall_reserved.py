"""Download only the pre-reserved UP-Fall Camera 1 archives from publisher links.

The acceptance manifest must be generated before any media inspection. This
script neither reads annotations nor invokes a model.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from html.parser import HTMLParser
import json
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse
from urllib.request import Request, urlopen
from zipfile import ZipFile


class DriveForm(HTMLParser):
    def __init__(self):
        super().__init__()
        self.action = None
        self.fields = {}

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "form" and attrs.get("id") == "download-form":
            self.action = attrs.get("action")
        elif tag == "input" and attrs.get("name"):
            self.fields[attrs["name"]] = attrs.get("value", "")


def open_publisher_archive(url, expected_id):
    source = urlparse(url)
    assert source.hostname == "drive.google.com"
    assert parse_qs(source.query).get("id") == [expected_id]
    request = Request("https://drive.google.com/uc?" + urlencode({
        "export": "download", "id": expected_id}), headers={"User-Agent": "Mozilla/5.0"})
    response = urlopen(request, timeout=90)
    content_type = response.headers.get_content_type()
    if content_type == "application/octet-stream":
        return response
    if content_type != "text/html":
        response.close()
        raise ValueError("Unexpected Drive response: " + content_type)
    page = response.read(131073)
    response.close()
    if len(page) > 131072:
        raise ValueError("Drive confirmation page unexpectedly large")
    form = DriveForm()
    form.feed(page.decode("utf-8"))
    if form.action != "https://drive.usercontent.google.com/download":
        raise ValueError("No publisher download confirmation form")
    if form.fields.get("id") != expected_id or form.fields.get("confirm") != "t":
        raise ValueError("Drive confirmation file ID mismatch")
    confirmed = form.action + "?" + urlencode(form.fields)
    response = urlopen(Request(confirmed, headers={"User-Agent": "Mozilla/5.0"}), timeout=90)
    if response.headers.get_content_type() != "application/octet-stream":
        response.close()
        raise ValueError("Confirmed URL did not return an archive")
    return response


def validate_archive(path, expected_stem):
    with ZipFile(path) as archive:
        names = [name for name in archive.namelist() if name.lower().endswith(".png")]
        if len(names) < 10:
            raise ValueError("Archive has fewer than ten PNG frames: " + str(path))
        bad = archive.testzip()
        if bad is not None:
            raise ValueError("Corrupt ZIP member: " + bad)
    return len(names)


def download_one(row, folder):
    ident = row["id"]
    path = folder / (ident + "Camera1.zip")
    if path.exists():
        return dict(id=ident, status="already_present", bytes=path.stat().st_size,
                    png_frames=validate_archive(path, ident))
    file_id = parse_qs(urlparse(row["camera1_url"]).query)["id"][0]
    temporary = path.with_suffix(".zip.part")
    with open_publisher_archive(row["camera1_url"], file_id) as response, temporary.open("wb") as output:
        while True:
            chunk = response.read(1024 * 1024)
            if not chunk:
                break
            output.write(chunk)
    frames = validate_archive(temporary, ident)
    temporary.replace(path)
    return dict(id=ident, status="downloaded", bytes=path.stat().st_size, png_frames=frames)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=3)
    args = parser.parse_args()
    if not 1 <= args.workers <= 4:
        parser.error("workers must be 1..4")
    rows = json.loads(args.manifest.read_text())["recordings"]
    assert len(rows) == 55
    assert {(r["subject"], r["activity"], r["trial"], r["camera"]) for r in rows} == {
        (s, a, 1, 1) for s in range(13, 18) for a in range(1, 12)}
    args.output.mkdir(parents=True, exist_ok=True)
    results = []
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        pending = {pool.submit(download_one, row, args.output): row["id"] for row in rows}
        for future in as_completed(pending):
            ident = pending[future]
            try:
                result = future.result()
            except Exception as exc:
                result = dict(id=ident, status="failed", error=f"{type(exc).__name__}: {exc}")
            results.append(result)
            print(json.dumps(result), flush=True)
    (args.output.parent / "download_results.json").write_text(json.dumps(results, indent=2))
    failures = [r for r in results if r["status"] == "failed"]
    print("completed", len(results) - len(failures), "of", len(rows), "archives", flush=True)
    if failures:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
