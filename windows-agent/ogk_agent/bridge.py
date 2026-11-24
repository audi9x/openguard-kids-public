"""Same-origin Child web bridge. Device tokens remain inside the Windows service."""

from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit
import hmac
import json
import mimetypes
import secrets
import sys
import threading

from .ipc import request as pipe_request

MAX_BODY = 8192


class ChildBridge:
    def __init__(self, ipc_name, frontend_dir: Path, port=8766, call=None):
        self.frontend_dir = frontend_dir.resolve()
        self.call = call or (lambda message: pipe_request(ipc_name, message, timeout_ms=12000))
        self.session = secrets.token_urlsafe(32)
        self.csrf = secrets.token_urlsafe(32)
        # Loopback alone is not a Windows user boundary: another local account
        # must not bootstrap its own cookie through this child's trusted pipe.
        self.expected_sid = None
        if sys.platform == "win32":
            from .windows import current_sid
            self.expected_sid = current_sid()
        bridge = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def send_json(self, status, value, cookie=False):
                raw = json.dumps(value, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'")
                if cookie:
                    self.send_header("Set-Cookie", f"ogk_child={bridge.session}; HttpOnly; SameSite=Strict; Path=/")
                self.end_headers()
                self.wfile.write(raw)

            def authorized(self):
                try:
                    cookie = SimpleCookie(self.headers.get("Cookie", ""))
                    return hmac.compare_digest(cookie["ogk_child"].value, bridge.session)
                except (KeyError, ValueError):
                    return False

            def valid_host(self):
                return self.headers.get("Host") == f"127.0.0.1:{bridge.port}"

            def valid_peer(self):
                if bridge.expected_sid is None:
                    return True
                from .windows import loopback_client_sid
                actual = loopback_client_sid(self.client_address[1], bridge.port)
                return bool(actual and hmac.compare_digest(actual, bridge.expected_sid))

            def do_GET(self):
                if not self.valid_host() or not self.valid_peer():
                    return self.send_json(403, {"error": {"code": "invalid_host"}})
                path = urlsplit(self.path).path
                if path == "/bridge/session":
                    # Cross-origin scripts cannot read this response, and Strict cookies
                    # are never sent by cross-site writes. No CORS headers are emitted.
                    origin = self.headers.get("Origin")
                    if origin and origin != bridge.origin:
                        return self.send_json(403, {"error": {"code": "invalid_origin"}})
                    return self.send_json(200, {"csrf_token": bridge.csrf}, cookie=True)
                if path.startswith("/bridge/"):
                    if not self.authorized():
                        return self.send_json(401, {"error": {"code": "session_required"}})
                    allowed = {"status", "reports", "audit", "requests", "rules"}
                    operation = path.removeprefix("/bridge/")
                    if operation not in allowed:
                        return self.send_json(404, {"error": {"code": "not_found"}})
                    try:
                        value = bridge.call({"op": operation})
                        return self.send_json(503 if "error" in value else 200, value)
                    except (OSError, RuntimeError, ValueError):
                        return self.send_json(503, {"error": {"code": "service_unavailable", "message": "Chưa kết nối được Windows Service."}})
                if path not in {"/", "/child"} and not path.startswith(("/assets/", "/child/")):
                    return self.send_json(404, {"error": {"code": "not_found"}})
                relative = "index.html" if path == "/" or path.startswith("/child") else unquote(path).lstrip("/")
                target = (bridge.frontend_dir / relative).resolve()
                if not target.is_relative_to(bridge.frontend_dir) or not target.is_file():
                    return self.send_json(404, {"error": {"code": "frontend_unavailable", "message": "Chạy npm run build để chuẩn bị giao diện của con."}})
                raw = target.read_bytes()
                self.send_response(200)
                mime = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Cache-Control", "no-store" if relative == "index.html" else "public, max-age=3600")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Content-Security-Policy", "frame-ancestors 'none'; base-uri 'self'; object-src 'none'")
                self.end_headers()
                self.wfile.write(raw)

            def do_POST(self):
                if not self.valid_host() or not self.valid_peer() or self.headers.get("Origin") != bridge.origin:
                    return self.send_json(403, {"error": {"code": "invalid_origin"}})
                csrf = self.headers.get("X-CSRF-Token", "")
                if not self.authorized() or not hmac.compare_digest(csrf, bridge.csrf):
                    return self.send_json(403, {"error": {"code": "csrf_required"}})
                if urlsplit(self.path).path != "/bridge/requests":
                    return self.send_json(404, {"error": {"code": "not_found"}})
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    if not 0 < length <= MAX_BODY or not self.headers.get("Content-Type", "").startswith("application/json"):
                        return self.send_json(400, {"error": {"code": "invalid_body"}})
                    value = json.loads(self.rfile.read(length))
                    if not isinstance(value, dict):
                        raise ValueError()
                    result = bridge.call({"op": "request", "request": value})
                    return self.send_json(503 if "error" in result else 201, result)
                except (ValueError, OSError, RuntimeError):
                    return self.send_json(503, {"error": {"code": "request_failed", "message": "Chưa gửi được yêu cầu tới phụ huynh."}})

        self.server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        self.origin = f"http://127.0.0.1:{self.port}"
        self.worker = None

    @property
    def url(self):
        return self.origin + "/child?agent=1"

    def start(self):
        self.worker = threading.Thread(target=self.server.serve_forever, daemon=True, name="OGK-Child-Web")
        self.worker.start()

    def close(self):
        if self.worker:
            self.server.shutdown()
            self.worker.join(timeout=4)
        self.server.server_close()
