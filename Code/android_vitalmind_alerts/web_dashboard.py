"""Serve the existing receiver dashboard behind the ward gateway's login."""
from http.client import HTTPConnection, HTTPException
from http.cookies import CookieError, SimpleCookie
import shutil
from urllib.parse import parse_qs, urlsplit

LOGIN_PATH = "/dashboard-login"
COOKIE_NAME = "vitalmind_dashboard"
LOGIN_PAGE = b"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Sign in | VitalMind</title>
<style>
*{box-sizing:border-box}
body{margin:0;min-height:100vh;display:grid;place-items:center;padding:24px;background:#edf4f2;font:1rem system-ui;color:#122b29}
main{background:white;border:1px solid #d0dedb;border-radius:20px;width:min(100%,400px);padding:28px}
h1{margin:0;font-size:2rem}h2{font-size:1.15rem;margin:8px 0 22px}
label{display:block;font-weight:600;margin:14px 0 7px}
input,button{width:100%;padding:12px;border-radius:9px;font:inherit}
input{border:1px solid #9db5af;color:inherit}
button{margin-top:20px;background:#006756;color:white;border:0;font-weight:600;cursor:pointer}
p{color:#84470e;margin-bottom:0}
</style>
</head>
<body><main><h1>VitalMind</h1><h2>Dashboard sign in</h2>
<form method="post" action="/dashboard-login">
<label for="username">Username</label>
<input name="username" id="username" autocomplete="username" maxlength="64" required>
<label for="password">Password</label>
<input type="password" name="password" id="password" autocomplete="current-password" maxlength="256" required>
<button type="submit">Sign in</button>
</form>{{feedback}}</main></body>
</html>"""


class WebDashboard:
    def web_enabled(self):
        return getattr(self.server, "dashboard_port", None) is not None

    def web_response(self, status, data=b"", kind="text/plain; charset=utf-8", headers=()):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        for key, value in headers:
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(data)

    def web_token(self):
        cookies = SimpleCookie()
        try:
            cookies.load(self.headers.get("Cookie", ""))
        except CookieError:
            return ""
        entry = cookies.get(COOKIE_NAME)
        return entry.value if entry else ""

    def web_authenticated(self):
        return self.server.accounts.authorized("Bearer " + self.web_token())

    def web_login(self, status=200, feedback=b""):
        message = b'<p role="alert">' + feedback + b'</p>' if feedback else b""
        self.web_response(status, LOGIN_PAGE.replace(b"{{feedback}}", message), "text/html; charset=utf-8")

    def web_get(self):
        path = urlsplit(self.path).path
        if path == LOGIN_PATH:
            return self.web_login()
        if not self.web_authenticated():
            if path == "/":
                return self.web_response(303, headers=(("Location", LOGIN_PATH),))
            return self.web_response(401, b"Sign in to VitalMind.")
        self.web_proxy()

    def web_post(self):
        origin = self.headers.get("Origin")
        if origin and origin != "https://" + self.headers.get("Host", ""):
            return self.web_response(403, b"Cross-origin request rejected.")
        if urlsplit(self.path).path == LOGIN_PATH:
            try:
                if self.headers.get_content_type() != "application/x-www-form-urlencoded":
                    raise ValueError("Expected a form")
                form = parse_qs(self.web_request_body().decode("ascii"), max_num_fields=2,
                                encoding="utf-8", errors="strict")
                username, password = form["username"][0], form["password"][0]
                if not 0 < len(username) <= 64 or not 0 < len(password) <= 256:
                    raise ValueError("Incorrect sign-in length")
            except (KeyError, ValueError):
                return self.web_login(400, b"Enter your username and password.")
            status, token = self.server.accounts.login(username, password, self.client_address[0])
            if not token:
                message = b"Too many sign-in attempts. Try again later." if status == 429 else b"Incorrect username or password."
                return self.web_login(status, message)
            previous = self.web_token()
            if previous:
                self.server.accounts.logout("Bearer " + previous)
            cookie = f"{COOKIE_NAME}={token}; Path=/; Secure; HttpOnly; SameSite=Strict"
            return self.web_response(303, headers=(("Location", "/"), ("Set-Cookie", cookie)))
        if not self.web_authenticated():
            return self.web_response(401, b"Sign in to VitalMind.")
        self.web_proxy()

    def web_request_body(self):
        length = int(self.headers.get("Content-Length", "0"))
        if not 1 <= length <= 8192:
            raise ValueError("Invalid request length")
        return self.rfile.read(length)

    def web_proxy(self):
        # Only the local dashboard is an upstream. Never forward credentials or client headers.
        if not self.path.startswith("/") or self.path.startswith("//"):
            return self.web_response(400, b"Invalid dashboard path.")
        body = None
        headers = {}
        if self.command == "POST":
            try:
                body = self.web_request_body()
            except ValueError:
                return self.web_response(400, b"Invalid dashboard request.")
            headers["Content-Type"] = self.headers.get("Content-Type", "application/json")
        upstream = HTTPConnection("127.0.0.1", self.server.dashboard_port, timeout=12)
        try:
            try:
                upstream.request(self.command, self.path, body=body, headers=headers)
                response = upstream.getresponse()
            except (OSError, HTTPException):
                return self.web_response(502, b"The local VitalMind dashboard is unavailable.")
            self.send_response(response.status)
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Frame-Options", "DENY")
            for key, value in response.getheaders():
                name = key.lower()
                if name in ("content-type", "content-length", "content-disposition") or name.startswith("x-audio-"):
                    self.send_header(key, value)
            self.end_headers()
            try:
                shutil.copyfileobj(response, self.wfile, length=65536)
            except (OSError, HTTPException):
                self.close_connection = True
        finally:
            upstream.close()
