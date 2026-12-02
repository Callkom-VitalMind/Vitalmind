#!/usr/bin/env python3
"""Serve password-protected VitalMind status and fall advisories over LAN HTTPS."""
import argparse
from datetime import datetime, timezone
import getpass
import hashlib
import hmac
from http.client import HTTPException, HTTPSConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import json
import os
import re
from pathlib import Path
import secrets
import shutil
import sqlite3
import ssl
import subprocess
import threading
import time
from urllib.parse import parse_qs, urlsplit
from urllib.request import ProxyHandler, build_opener

from web_dashboard import WebDashboard

OBSERVER_URL = "http://127.0.0.1:8771/api/status"
DASHBOARD_URL = "http://127.0.0.1:8000/api/live"
SESSION_SECONDS = 12 * 3600
PBKDF2_ITERATIONS = 600_000
MAX_INT = 2**63 - 1
HEARTBEAT_SECONDS = 6
COUGH_SECONDS = 120


def password_digest(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS)


def certificate_fingerprint(path):
    der = ssl.PEM_cert_to_DER_cert(path.read_text())
    return hashlib.sha256(der).hexdigest().upper()


def initialize(directory, address, username):
    if directory.exists():
        raise SystemExit(f"State directory already exists: {directory}")
    password = getpass.getpass("Choose a doctor app password (12 or more characters): ")
    if not 12 <= len(password) <= 256 or password != getpass.getpass("Confirm password: "):
        raise SystemExit("Password requirements or confirmation failed.")
    directory.mkdir(parents=True, mode=0o700)
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-sha256", "-nodes",
         "-days", "365", "-subj", "/CN=VitalMind Alerts",
         "-addext", f"subjectAltName=IP:{address}",
         "-keyout", str(directory / "key.pem"), "-out", str(directory / "cert.pem")],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
    )
    salt = secrets.token_bytes(16)
    config = {"bind": str(address), "username": username, "salt": salt.hex(),
              "password_digest": password_digest(password, salt).hex()}
    (directory / "account.json").write_text(json.dumps(config) + "\n")
    print(f"Gateway address: https://{address}:8443")
    print(f"SHA-256 fingerprint: {certificate_fingerprint(directory / 'cert.pem')}")


def utc_timestamp(value):
    if not isinstance(value, str):
        raise ValueError("Expected a timestamp")
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if stamp.utcoffset() is None:
        raise ValueError("Expected a timestamp with a timezone")
    return stamp.astimezone(timezone.utc)


def project_video(raw, now):
    if not isinstance(raw, dict) or raw.get("schema_version") != "vitalmind.video.finding/1":
        return {"status": "unavailable"}
    try:
        age = (now - utc_timestamp(raw.get("sampled_at_utc"))).total_seconds()
    except (TypeError, ValueError, OverflowError):
        return {"status": "unavailable"}
    if not -0.5 <= age < 3:
        return {"status": "unavailable"}
    video = {"status": "unknown"}
    if raw.get("input_quality_status") == "ready":
        video.update(status="ready", possible_fall=raw.get("possible_fall") is True)
    entry = raw.get("suspected_fall_advisory")
    if isinstance(entry, dict):
        identity = entry.get("id")
        try:
            detected_at = utc_timestamp(entry.get("sampled_at_utc"))
        except (TypeError, ValueError, OverflowError):
            return video
        if not isinstance(identity, str) or not 0 < len(identity) <= 128:
            return video
        video["advisory"] = {"id": identity, "detected_at": detected_at.isoformat()}
    return video


def ranged(value, low, high):
    return type(value) in (int, float) and low <= value <= high


def project_dashboard(raw, now):
    def object_or_empty(value):
        return value if isinstance(value, dict) else {}

    raw = object_or_empty(raw)
    if raw.get("demo") is True:
        raw = {}
    vitals = object_or_empty(raw.get("oximeter_vitals"))
    age = vitals.get("age_s")
    rate, oxygen = vitals.get("heart_rate_bpm"), vitals.get("spo2_percent")
    oximeter = {}
    if (vitals.get("status") == "valid" and vitals.get("connected") is True
            and ranged(age, 0, 3)):
        oximeter = {"age_s": age, "heart_rate_bpm": rate, "spo2_percent": oxygen}
    cough = object_or_empty(raw.get("cough"))
    stamp = cough.get("last_flag_unix_s")
    age = now - stamp if ranged(stamp, now - COUGH_SECONDS, now) else None
    nodes = object_or_empty(raw.get("nodes"))
    audio = object_or_empty(nodes.get("audio"))
    return {
        "oximeter": oximeter,
        "cough": {"age_s": age,
                  "listening": cough.get("status") == "listening" and ranged(audio.get("age_s"), 0, 1)},
    }


def validate_report(body):
    if not isinstance(body, dict):
        raise ValueError("Invalid report")
    oximeter, cough, video = (body.get(key) for key in ("oximeter", "cough", "video"))
    if not all(isinstance(row, dict) for row in (oximeter, cough, video)):
        raise ValueError("Invalid report")
    sensor_age, cough_age = oximeter.get("age_s"), cough.get("age_s")
    pulse, oxygen = oximeter.get("heart_rate_bpm"), oximeter.get("spo2_percent")
    advisory = video.get("advisory")
    if advisory is not None:
        if not isinstance(advisory, dict) or not isinstance(advisory.get("id"), str):
            raise ValueError("Invalid advisory")
        if not 0 < len(advisory["id"]) <= 128:
            raise ValueError("Invalid advisory ID")
        advisory["id"].encode("utf-8")
        stamp = utc_timestamp(advisory.get("detected_at")).isoformat()
        advisory = {"id": advisory["id"], "detected_at": stamp}
    return {
        "vitals_age_s": sensor_age if ranged(sensor_age, 0, 3) else None,
        "heart_rate_bpm": pulse if ranged(pulse, 1, 254) else None,
        "spo2_percent": oxygen if ranged(oxygen, 1, 100) else None,
        "cough_age_s": cough_age if ranged(cough_age, 0, COUGH_SECONDS) else None,
        "listening": cough.get("listening") is True,
        "fall_observer_ready": video.get("status") == "ready",
        "advisory": advisory,
    }


class Feed:
    def __init__(self, path, nodes):
        self.lock = threading.Lock()
        self.nodes = nodes
        self.samples = {}
        self.db = sqlite3.connect(path, check_same_thread=False, timeout=5)
        self.db.row_factory = sqlite3.Row
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS ward_falls (sequence INTEGER PRIMARY KEY AUTOINCREMENT, "
            "node_id TEXT NOT NULL, advisory_id TEXT NOT NULL, detected_at TEXT NOT NULL, "
            "patient TEXT NOT NULL, room TEXT NOT NULL, UNIQUE(node_id, advisory_id))"
        )
        self.db.commit()

    def authorized_node(self, node_id, authorization):
        node = self.nodes.get(node_id)
        if node is None or not authorization.startswith("Bearer "):
            return False
        token = authorization[7:]
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
            return False
        return hmac.compare_digest(hashlib.sha256(token.encode()).hexdigest(), node["token_hash"])

    def update(self, node_id, report):
        with self.lock:
            node = self.nodes[node_id]
            advisory = report["advisory"]
            previous = self.samples.get(node_id)
            if advisory and (previous is None or advisory != previous[1]["advisory"]):
                self.db.execute(
                    "INSERT INTO ward_falls (node_id, advisory_id, detected_at, patient, room) VALUES (?, ?, ?, ?, ?) "
                    "ON CONFLICT(node_id, advisory_id) DO NOTHING",
                    (node_id, advisory["id"], advisory["detected_at"], node["patient"], node["room"]),
                )
                self.db.commit()
            self.samples[node_id] = time.monotonic(), report

    def latest(self):
        with self.lock:
            return self.db.execute("SELECT COALESCE(MAX(sequence), 0) FROM ward_falls").fetchone()[0]

    def patient_status(self, node_id, node, now):
        row = {"id": node_id, "patient": node["patient"], "room": node["room"],
               "condition": "offline", "heart_rate_bpm": None, "spo2_percent": None, "cough_last_2m": None}
        if "age_years" in node:
            row["age_years"] = node["age_years"]
        sample = self.samples.get(node_id)
        if sample is None or now - sample[0] >= HEARTBEAT_SECONDS:
            return row
        received_at, report = sample
        elapsed = now - received_at
        age = report["vitals_age_s"]
        if age is not None and age + elapsed < 3:
            row["heart_rate_bpm"] = report["heart_rate_bpm"]
            row["spo2_percent"] = report["spo2_percent"]
        cough_age = report["cough_age_s"]
        if cough_age is not None and cough_age + elapsed < COUGH_SECONDS:
            row["cough_last_2m"] = True
        elif report["listening"] and elapsed < 3:
            row["cough_last_2m"] = False
        if report["advisory"]:
            row["condition"] = "check_patient"
        elif (row["heart_rate_bpm"] is not None and row["spo2_percent"] is not None
              and report["fall_observer_ready"] and report["listening"] and elapsed < 3):
            row["condition"] = "monitoring"
        else:
            row["condition"] = "waiting_for_data"
        return row

    def snapshot(self, after):
        with self.lock:
            rows = self.db.execute(
                "SELECT sequence, detected_at, patient, room FROM ward_falls "
                "WHERE sequence > ? ORDER BY sequence LIMIT 50", (after,),
            ).fetchall()
            now = time.monotonic()
            patients = [self.patient_status(node_id, node, now) for node_id, node in self.nodes.items()]
            patients.sort(key=lambda row: (row["condition"] != "check_patient", row["condition"] == "offline",
                                           row["room"].casefold(), row["patient"].casefold()))
            return {"patients": patients, "events": [dict(row) for row in rows]}


def collect_report(opener, dashboard_url=None):
    def read(url, size):
        try:
            with opener.open(url, timeout=0.65) as response:
                return json.loads(response.read(size))
        except (OSError, HTTPException, ValueError):
            return None

    observer = read(OBSERVER_URL, 131072)
    raw = read(dashboard_url or DASHBOARD_URL, 2097152)
    report = project_dashboard(raw, time.time())
    report["video"] = project_video(observer, datetime.now(timezone.utc))
    return report


def gateway_address(value):
    url = urlsplit(value)
    if url.scheme != "https" or not url.hostname or url.port is None or url.username is not None:
        raise ValueError("Use the ward gateway HTTPS address and port.")
    ipaddress.IPv4Address(url.hostname)
    if url.path not in ("", "/") or url.query or url.fragment or url.port < 1:
        raise ValueError("Use the ward gateway HTTPS address and port only.")
    return url


def configure_publisher(directory, address, node_id, certificate):
    if directory.exists():
        raise SystemExit(f"Publisher directory already exists: {directory}")
    url = gateway_address(address)
    fingerprint = certificate_fingerprint(certificate)
    print(f"Certificate SHA-256 fingerprint: {fingerprint}")
    expected = input("Enter the fingerprint from the ward gateway terminal: ").strip().replace(":", "").upper()
    if expected != fingerprint:
        raise SystemExit("The fingerprints do not match.")
    token = getpass.getpass("Paste this node's registration token: ")
    if not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
        raise SystemExit("Invalid registration token.")
    directory.mkdir(parents=True, mode=0o700)
    shutil.copyfile(certificate, directory / "gateway-cert.pem")
    (directory / "publisher.json").write_text(json.dumps({
        "address": url.geturl(), "node": node_id, "token": token,
    }) + "\n")


def publish(directory, dashboard_port=None):
    config = json.loads((directory / "publisher.json").read_text())
    url = gateway_address(config["address"])
    context = ssl.create_default_context(cafile=str(directory / "gateway-cert.pem"))
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    path = "/v1/report/" + config["node"]
    headers = {"Content-Type": "application/json", "Authorization": "Bearer " + config["token"]}
    opener = build_opener(ProxyHandler({}))
    dashboard_url = f"http://127.0.0.1:{dashboard_port}/api/live" if dashboard_port else None
    was_connected = None
    try:
        while True:
            report = collect_report(opener, dashboard_url)
            connection = HTTPSConnection(url.hostname, url.port, timeout=2, context=context)
            try:
                connection.request("POST", path, json.dumps(report, allow_nan=False), headers)
                response = connection.getresponse()
                response.read(8192)
                if response.status in (401, 403):
                    raise SystemExit("Gateway rejected the node credentials. Check node registration.")
                if response.status != 200:
                    raise OSError(f"Gateway returned HTTP {response.status}")
                if was_connected is not True:
                    print("Publishing VitalMind status to the ward gateway.", flush=True)
                was_connected = True
            except (OSError, HTTPException) as error:
                if was_connected is not False:
                    print(f"Cannot publish status: {error}. Retrying.", flush=True)
                was_connected = False
            finally:
                connection.close()
            time.sleep(1)
    except KeyboardInterrupt:
        pass


class Accounts:
    def __init__(self, config):
        self.username = config["username"].encode("utf-8")
        self.salt = bytes.fromhex(config["salt"])
        self.expected = bytes.fromhex(config["password_digest"])
        self.sessions = {}
        self.failed = {}
        self.lock = threading.Lock()

    def login(self, username, password, peer):
        with self.lock:
            now = time.monotonic()
            self.failed = {ip: row for ip, row in self.failed.items() if row[0] > now}
            until, count = self.failed.get(peer, (now + 60, 0))
            if count >= 6 or (peer not in self.failed and len(self.failed) >= 256):
                return 429, None
            matches_user = hmac.compare_digest(username.encode("utf-8"), self.username)
            matches_password = hmac.compare_digest(password_digest(password, self.salt), self.expected)
            if not (matches_user and matches_password):
                self.failed[peer] = (until, count + 1)
                return 401, None
            self.failed.pop(peer, None)
            self.sessions = {token: expiry for token, expiry in self.sessions.items() if expiry > now}
            if len(self.sessions) >= 64:
                return 429, None
            token = secrets.token_urlsafe(32)
            self.sessions[token] = now + SESSION_SECONDS
            return 200, token

    def authorized(self, authorization):
        if not authorization.startswith("Bearer "):
            return False
        with self.lock:
            return self.sessions.get(authorization[7:], 0) > time.monotonic()

    def logout(self, authorization):
        with self.lock:
            self.sessions.pop(authorization[7:], None)


class Handler(WebDashboard, BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(4)
        super().setup()

    def log_message(self, *args):
        pass

    def reply(self, status, payload):
        data = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def authorized(self):
        return self.server.accounts.authorized(self.headers.get("Authorization", ""))

    def read_body(self):
        length = int(self.headers.get("Content-Length", "0"))
        if not 1 <= length <= 8192:
            raise ValueError("Invalid request length")
        return json.loads(self.rfile.read(length))

    def do_POST(self):
        if self.web_enabled() and not urlsplit(self.path).path.startswith("/v1/"):
            return self.web_post()
        report_root = "/v1/report/"
        if self.path.startswith(report_root):
            node_id = self.path[len(report_root):]
            feed = self.server.feed
            if not feed.authorized_node(node_id, self.headers.get("Authorization", "")):
                return self.reply(401, {"error": "Unregistered node or invalid token"})
            try:
                report = validate_report(self.read_body())
            except (ValueError, OverflowError):
                return self.reply(400, {"error": "Invalid node report"})
            feed.update(node_id, report)
            return self.reply(200, {"status": "accepted"})
        if self.path == "/v1/logout":
            if not self.authorized():
                return self.reply(401, {"error": "Sign in again"})
            self.server.accounts.logout(self.headers["Authorization"])
            return self.reply(200, {"status": "signed_out"})
        if self.path != "/v1/login":
            return self.reply(404, {"error": "Unknown endpoint"})
        try:
            body = self.read_body()
            username, password = body["username"], body["password"]
            if (not isinstance(username, str) or not 0 < len(username) <= 64
                    or not isinstance(password, str) or not 0 < len(password) <= 256):
                raise ValueError("Invalid credentials")
            username.encode("utf-8")
            password.encode("utf-8")
        except (ValueError, TypeError, KeyError):
            return self.reply(400, {"error": "Invalid login request"})
        status, token = self.server.accounts.login(username, password, self.client_address[0])
        if token:
            return self.reply(200, {"token": token, "latest_sequence": self.server.feed.latest()})
        return self.reply(status, {"error": "Try again in a minute" if status == 429 else "Invalid login"})

    def do_GET(self):
        url = urlsplit(self.path)
        if url.path != "/v1/status":
            if self.web_enabled() and not url.path.startswith("/v1/"):
                return self.web_get()
            return self.reply(404, {"error": "Unknown endpoint"})
        if not self.authorized():
            return self.reply(401, {"error": "Sign in again"})
        try:
            after = int(parse_qs(url.query, max_num_fields=4).get("after", ["0"])[0])
            if not 0 <= after <= MAX_INT:
                raise ValueError("Invalid cursor")
        except ValueError:
            return self.reply(400, {"error": "Invalid event cursor"})
        return self.reply(200, self.server.feed.snapshot(after))


def register_node(directory, node_id, patient, room, replace, age=None):
    if not (directory / "account.json").is_file():
        raise SystemExit("Initialize the ward gateway first.")
    nodes = directory / "nodes"
    nodes.mkdir(mode=0o700, exist_ok=True)
    path = nodes / (node_id + ".json")
    if path.exists() and not replace:
        raise SystemExit("Node is already registered. Use --replace to reassign it and rotate its token.")
    if not path.exists() and len(list(nodes.glob("*.json"))) >= 64:
        raise SystemExit("The ward gateway supports up to 64 node registrations.")
    token = secrets.token_urlsafe(32)
    config = {"patient": patient, "room": room, "token_hash": hashlib.sha256(token.encode()).hexdigest()}
    if age is not None:
        config["age_years"] = age
    temporary = path.with_suffix(".new")
    temporary.write_text(json.dumps(config) + "\n")
    temporary.replace(path)
    print(f"Node ID: {node_id}")
    print(f"Registration token: {token}")
    print("Restart the ward gateway after registering or reassigning nodes.")


def serve(directory, port, dashboard_port=None):
    config = json.loads((directory / "account.json").read_text())
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(str(directory / "cert.pem"), str(directory / "key.pem"))
    nodes = {path.stem: json.loads(path.read_text()) for path in (directory / "nodes").glob("*.json")}
    with ThreadingHTTPServer((config["bind"], port), Handler) as server:
        server.dashboard_port = dashboard_port
        server.feed = Feed(directory / "events.sqlite3", nodes)
        server.accounts = Accounts(config)
        # Handshake in worker threads so an idle client cannot hold up accept().
        server.socket = context.wrap_socket(server.socket, server_side=True, do_handshake_on_connect=False)
        try:
            print(f"VitalMind ward gateway listening on https://{config['bind']}:{port}", flush=True)
            server.serve_forever()
        except KeyboardInterrupt:
            pass


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", type=Path, required=True)
    commands = parser.add_subparsers(dest="command", required=True)
    setup = commands.add_parser("init")
    setup.add_argument("--bind", type=ipaddress.IPv4Address, required=True)
    setup.add_argument("--username", default="doctor")
    start = commands.add_parser("serve")
    start.add_argument("--port", type=int, default=8443)
    start.add_argument("--dashboard-port", type=int, help="Private loopback dashboard port to serve behind login")
    commands.add_parser("fingerprint")
    register = commands.add_parser("register-node")
    register.add_argument("--node", required=True)
    register.add_argument("--patient", required=True)
    register.add_argument("--age", type=int, help="Optional patient age in years")
    register.add_argument("--room", required=True)
    register.add_argument("--replace", action="store_true")
    publisher = commands.add_parser("configure-publisher")
    publisher.add_argument("--node", required=True)
    publisher.add_argument("--gateway", required=True)
    publisher.add_argument("--ca-file", type=Path, required=True)
    publish_cmd = commands.add_parser("publish")
    publish_cmd.add_argument("--dashboard-port", type=int, help="Local dashboard port if different from 8000")
    args = parser.parse_args()
    dashboard_port = getattr(args, "dashboard_port", None)
    if dashboard_port is not None and not 1 <= dashboard_port <= 65535:
        parser.error("Use a valid loopback dashboard port.")
    if args.command in ("register-node", "configure-publisher") and not re.fullmatch(
            r"[A-Za-z0-9_-]{1,32}", args.node):
        parser.error("Use 1 to 32 letters, numbers, dashes, or underscores for the node ID.")
    if args.command == "init":
        if args.bind.is_unspecified or args.bind.is_multicast or not 0 < len(args.username) <= 64:
            parser.error("Use a specific LAN IPv4 address and a username of up to 64 characters.")
        initialize(args.state_dir, args.bind, args.username)
    elif args.command == "serve":
        serve(args.state_dir, args.port, dashboard_port)
    elif args.command == "register-node":
        if not all(0 < len(label.strip()) <= 64 for label in (args.patient, args.room)):
            parser.error("Use a patient label and room of up to 64 characters.")
        if args.age is not None and not 0 <= args.age <= 130:
            parser.error("Enter an age from 0 to 130 years.")
        register_node(args.state_dir, args.node, args.patient.strip(), args.room.strip(), args.replace, args.age)
    elif args.command == "configure-publisher":
        configure_publisher(args.state_dir, args.gateway, args.node, args.ca_file)
    elif args.command == "publish":
        publish(args.state_dir, dashboard_port)
    else:
        print(certificate_fingerprint(args.state_dir / "cert.pem"))


if __name__ == "__main__":
    main()
