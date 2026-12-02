"""Test the ward gateway with two simulated Jetsons and the real HTTPS API."""
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
import hashlib
from http.client import HTTPSConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
from pathlib import Path
import secrets
import ssl
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener, urlopen
from urllib.parse import urlencode

import gateway


class MockSources(BaseHTTPRequestHandler):
    def do_GET(self):
        payload = self.server.video if self.path == "/api/status" else self.server.dashboard
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(payload).encode())

    def do_POST(self):
        self.server.dashboard_post = {
            "path": self.path,
            "body": self.rfile.read(int(self.headers["Content-Length"])),
            "cookie": self.headers.get("Cookie"),
        }
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"status":"ok"}')

    def log_message(self, *args):
        pass


def source_payload(now, pulse, oxygen, cough_age):
    return {
        "nodes": {"audio": {"age_s": 0.1}},
        "oximeter_vitals": {
            "connected": True, "age_s": 0.5, "status": "valid",
            "heart_rate_bpm": pulse, "spo2_percent": oxygen,
        },
        # The dashboard's short flag has already cleared. Keep using the actual event time.
        "cough": {"status": "listening", "flag": False, "last_flag_unix_s": now - cough_age},
    }


class StatusProjection(unittest.TestCase):
    def test_freshness_and_cough_window(self):
        now = 1_790_000_000
        raw = source_payload(now, 82, 98, 119)
        report = gateway.project_dashboard(raw, now)
        report["video"] = {"status": "ready"}
        with tempfile.TemporaryDirectory() as work:
            feed = gateway.Feed(Path(work) / "events.sqlite3", {"one": {"patient": "Demo A", "room": "201"}})
            try:
                with patch.object(gateway.time, "monotonic", return_value=50):
                    feed.update("one", gateway.validate_report(report))
                    row = feed.snapshot(0)["patients"][0]
                self.assertIs(row["cough_last_2m"], True)
                self.assertEqual(row["condition"], "monitoring")
                with patch.object(gateway.time, "monotonic", return_value=51):
                    self.assertIs(feed.snapshot(0)["patients"][0]["cough_last_2m"], False)
                with patch.object(gateway.time, "monotonic", return_value=53):
                    row = feed.snapshot(0)["patients"][0]
                self.assertEqual(row["condition"], "waiting_for_data")
                self.assertIsNone(row["heart_rate_bpm"])
                self.assertIsNone(row["spo2_percent"])
                self.assertIsNone(row["cough_last_2m"])
                with patch.object(gateway.time, "monotonic", return_value=56):
                    self.assertEqual(feed.snapshot(0)["patients"][0]["condition"], "offline")
            finally:
                feed.db.close()

        raw["oximeter_vitals"]["connected"] = False
        raw["nodes"]["audio"]["age_s"] = 2
        self.assertEqual(gateway.project_dashboard(raw, now)["oximeter"], {})
        self.assertIs(gateway.project_dashboard(raw, now)["cough"]["listening"], False)
        demo = {**source_payload(now, 82, 98, 1), "demo": True}
        self.assertEqual(gateway.project_dashboard(demo, now),
                         {"oximeter": {}, "cough": {"age_s": None, "listening": False}})

    def test_stale_observer_cannot_create_new_alert(self):
        stamp = datetime.now(timezone.utc)
        raw = {"schema_version": "vitalmind.video.finding/1",
               "sampled_at_utc": (stamp - timedelta(seconds=5)).isoformat(),
               "suspected_fall_advisory": {"id": "old", "sampled_at_utc": stamp.isoformat()}}
        self.assertEqual(gateway.project_video(raw, stamp), {"status": "unavailable"})


class WardIntegration(unittest.TestCase):
    def test_status_authentication_and_deduplication_across_two_jetsons(self):
        with tempfile.TemporaryDirectory() as work:
            directory = Path(work) / "gateway-state"
            password = secrets.token_urlsafe(20)
            with patch.object(gateway.getpass, "getpass", return_value=password), redirect_stdout(io.StringIO()):
                gateway.initialize(directory, "127.0.0.1", "doctor")
            config = json.loads((directory / "account.json").read_text())
            self.assertNotIn(password, json.dumps(config))
            tokens = {}
            for node, patient, room in (("one", "Demo A", "201"), ("two", "Demo B", "202")):
                with redirect_stdout(io.StringIO()) as output:
                    gateway.register_node(directory, node, patient, room, False, 19 if node == "one" else None)
                tokens[node] = output.getvalue().splitlines()[1].split()[-1]
            nodes = {path.stem: json.loads(path.read_text()) for path in (directory / "nodes").glob("*.json")}
            for node_id, token in tokens.items():
                self.assertEqual(nodes[node_id]["token_hash"], hashlib.sha256(token.encode()).hexdigest())
                self.assertNotIn(token, json.dumps(nodes))

            client_tls = ssl.create_default_context(cafile=str(directory / "cert.pem"))
            server_tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            server_tls.load_cert_chain(directory / "cert.pem", directory / "key.pem")
            with ThreadingHTTPServer(("127.0.0.1", 0), MockSources) as source, \
                    ThreadingHTTPServer(("127.0.0.1", 0), gateway.Handler) as server:
                server.accounts = gateway.Accounts(config)
                server.feed = gateway.Feed(directory / "events.sqlite3", nodes)
                server.dashboard_port = source.server_port
                server.socket = server_tls.wrap_socket(server.socket, server_side=True, do_handshake_on_connect=False)
                address = f"https://127.0.0.1:{server.server_port}"
                source_address = f"http://127.0.0.1:{source.server_port}"
                threads = [threading.Thread(target=httpd.serve_forever, daemon=True) for httpd in (source, server)]
                for thread in threads:
                    thread.start()

                def request(path, token=None, body=None):
                    data = json.dumps(body).encode() if body is not None else None
                    req = Request(address + path, data=data)
                    if token is not None:
                        req.add_header("Authorization", "Bearer " + token)
                    with urlopen(req, context=client_tls, timeout=3) as response:
                        return json.load(response)

                def collect(pulse, oxygen, cough_age, advisory=None):
                    now = datetime.now(timezone.utc)
                    source.dashboard = source_payload(now.timestamp(), pulse, oxygen, cough_age)
                    source.video = {"schema_version": "vitalmind.video.finding/1",
                                    "sampled_at_utc": now.isoformat(), "input_quality_status": "ready",
                                    "suspected_fall_advisory": advisory}
                    with patch.object(gateway, "DASHBOARD_URL", source_address + "/api/live"), \
                            patch.object(gateway, "OBSERVER_URL", source_address + "/api/status"):
                        return gateway.collect_report(build_opener(ProxyHandler({})))

                def browser(method, path, headers=None, body=None):
                    connection = HTTPSConnection("127.0.0.1", server.server_port, context=client_tls, timeout=3)
                    try:
                        connection.request(method, path, body, headers or {})
                        response = connection.getresponse()
                        return response.status, dict(response.getheaders()), response.read()
                    finally:
                        connection.close()

                try:
                    status, headers, _ = browser("GET", "/")
                    self.assertEqual(status, 303)
                    self.assertEqual(headers["Location"], "/dashboard-login")
                    self.assertIn(b"Dashboard sign in", browser("GET", "/dashboard-login")[2])
                    self.assertEqual(browser("GET", "/api/live")[0], 401)
                    self.assertEqual(browser("GET", "/api/camera/frame")[0], 401)
                    self.assertEqual(browser("POST", "/api/voice/ask", body="{}")[0], 401)
                    source.dashboard = {"status": "private"}
                    form = {"Content-Type": "application/x-www-form-urlencoded"}
                    wrong = urlencode({"username": "doctor", "password": "incorrect"})
                    self.assertEqual(browser("POST", "/dashboard-login", form, wrong)[0], 401)
                    good = urlencode({"username": "doctor", "password": password})
                    status, headers, _ = browser("POST", "/dashboard-login", form, good)
                    self.assertEqual(status, 303)
                    self.assertIn("; Secure; HttpOnly; SameSite=Strict", headers["Set-Cookie"])
                    cookie = {"Cookie": headers["Set-Cookie"].split(";", 1)[0]}
                    self.assertEqual(json.loads(browser("GET", "/api/live", cookie)[2]), {"status": "private"})
                    self.assertEqual(browser("POST", "/api/voice/ask", {**cookie, "Origin": "https://other.invalid"}, "{}")[0], 403)
                    self.assertEqual(browser("POST", "/api/voice/ask", {**cookie, "Origin": address,
                                                                      "Content-Type": "application/json"}, "{}")[0], 200)
                    self.assertEqual(source.dashboard_post,
                                     {"path": "/api/voice/ask", "body": b"{}", "cookie": None})
                    with self.assertRaises(HTTPError) as rejected:
                        request("/v1/login", body={"username": "doctor", "password": "incorrect"})
                    self.assertEqual(rejected.exception.code, 401)
                    rejected.exception.close()
                    login = request("/v1/login", body={"username": "doctor", "password": password})
                    self.assertEqual(login["latest_sequence"], 0)
                    doctor_token = login["token"]
                    with self.assertRaises(HTTPError) as unauthorized:
                        request("/v1/status", token=tokens["one"])
                    self.assertEqual(unauthorized.exception.code, 401)
                    unauthorized.exception.close()
                    self.assertEqual([row["condition"] for row in request("/v1/status", doctor_token)["patients"]],
                                     ["offline", "offline"])
                    a = collect(74, 98, 105)
                    b = collect(86, 96, 121)
                    with self.assertRaises(HTTPError) as unauthorized:
                        request("/v1/report/one", tokens["two"], a)
                    self.assertEqual(unauthorized.exception.code, 401)
                    unauthorized.exception.close()
                    self.assertEqual(request("/v1/report/one", tokens["one"], a)["status"], "accepted")
                    self.assertEqual(request("/v1/report/two", tokens["two"], b)["status"], "accepted")
                    patients = request("/v1/status", doctor_token)["patients"]
                    self.assertEqual(patients[0]["age_years"], 19)
                    self.assertNotIn("age_years", patients[1])
                    self.assertEqual([(row["room"], row["heart_rate_bpm"], row["spo2_percent"],
                                       row["cough_last_2m"], row["condition"]) for row in patients],
                                     [("201", 74, 98, True, "monitoring"), ("202", 86, 96, False, "monitoring")])

                    fall = {"id": "simulated-fall", "sampled_at_utc": datetime.now(timezone.utc).isoformat()}
                    b = collect(86, 96, 121, fall)
                    request("/v1/report/two", tokens["two"], b)
                    request("/v1/report/two", tokens["two"], b)
                    status = request("/v1/status", doctor_token)
                    self.assertEqual(status["patients"][0]["id"], "two")
                    self.assertEqual(status["patients"][0]["condition"], "check_patient")
                    self.assertEqual(len(status["events"]), 1)
                    first = status["events"][0]
                    self.assertEqual((first["patient"], first["room"]), ("Demo B", "202"))
                    self.assertEqual(request(f"/v1/status?after={first['sequence']}", doctor_token)["events"], [])
                    # IDs are scoped to a node. A separate node with the same event ID still alerts.
                    a = collect(74, 98, 105, fall)
                    request("/v1/report/one", tokens["one"], a)
                    events = request("/v1/status", doctor_token)["events"]
                    self.assertEqual([event["patient"] for event in events], ["Demo B", "Demo A"])
                    self.assertEqual(request("/v1/logout", doctor_token, {})["status"], "signed_out")
                    with self.assertRaises(HTTPError) as revoked:
                        request("/v1/status", doctor_token)
                    self.assertEqual(revoked.exception.code, 401)
                    revoked.exception.close()
                finally:
                    source.shutdown()
                    server.shutdown()
                    for thread in threads:
                        thread.join()
                    server.feed.db.close()

            reopened = gateway.Feed(directory / "events.sqlite3", nodes)
            try:
                self.assertEqual(reopened.snapshot(0)["events"], events)
            finally:
                reopened.db.close()


if __name__ == "__main__":
    unittest.main()
