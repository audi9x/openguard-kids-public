"""Authenticated Postgres Changes wakeups; commands remain durable in PostgreSQL."""

from hashlib import sha256
from urllib.parse import urlencode, urlsplit, urlunsplit
import hmac
import json
import ssl
import threading
import time

import websocket


class CommandRealtime:
    def __init__(self, config, cache, wake: threading.Event):
        self.config = config
        self.cache = cache
        self.wake = wake
        self.stopped = threading.Event()
        self.connected = False
        self.socket = None
        self.worker = None

    def start(self):
        self.worker = threading.Thread(target=self._run, daemon=True, name="OGK-Realtime")
        self.worker.start()

    def _connect(self):
        origin = urlsplit(self.config.supabase_url)
        url = urlunsplit((
            "wss" if origin.scheme == "https" else "ws", origin.netloc,
            "/realtime/v1/websocket", urlencode({"apikey": self.config.anon_key, "vsn": "1.0.0"}), "",
        ))
        options = {"cert_reqs": ssl.CERT_REQUIRED}
        if self.config.ca_file:
            options["ca_certs"] = self.config.ca_file
        context = ssl.create_default_context(cafile=self.config.ca_file)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        options["context"] = context
        connection = websocket.create_connection(url, timeout=3, sslopt=options, enable_multithread=True)
        try:
            if origin.scheme == "https":
                actual = sha256(connection.sock.getpeercert(binary_form=True)).hexdigest()
                if not hmac.compare_digest(actual, self.config.certificate_sha256.lower()):
                    raise ssl.SSLError("Realtime certificate pin mismatch.")
            credentials = self.cache.get("credentials")
            if not credentials:
                raise RuntimeError("Agent is not enrolled.")
            connection.send(json.dumps({
                "topic": "realtime:ogk-device-" + credentials["device_id"],
                "event": "phx_join", "ref": "1", "join_ref": "1",
                "payload": {
                    "access_token": credentials["access_token"],
                    "config": {
                        "broadcast": {"ack": False, "self": False}, "presence": {"enabled": False}, "private": False,
                        "postgres_changes": [{"event": "INSERT", "schema": "public", "table": "commands",
                                              "filter": "device_id=eq." + credentials["device_id"]}],
                    },
                },
            }))
            return connection
        except BaseException:
            connection.close()
            raise

    def _run(self):
        delay = 1
        while not self.stopped.is_set():
            try:
                self.socket = self._connect()
                last_ping = time.monotonic()
                joined = False
                changes_ready = False
                while not self.stopped.is_set():
                    credentials = self.cache.get("credentials", {})
                    if credentials.get("expires_at", 0) <= time.time() + 60:
                        self.wake.set()
                        break
                    try:
                        raw = self.socket.recv()
                    except websocket.WebSocketTimeoutException:
                        raw = None
                    if raw:
                        message = json.loads(raw)
                        if not isinstance(message, dict):
                            raise ValueError("Invalid Realtime protocol message.")
                        if message.get("event") == "phx_reply":
                            if message.get("payload", {}).get("status") == "error":
                                raise RuntimeError("Realtime channel authorization failed.")
                            if message.get("ref") == "1" and message.get("payload", {}).get("status") == "ok":
                                joined = True
                        elif (message.get("event") == "system"
                              and message.get("payload", {}).get("extension") == "postgres_changes"):
                            if message["payload"].get("status") != "ok":
                                raise RuntimeError("Realtime Postgres subscription was not authorized.")
                            changes_ready = True
                        elif message.get("event") == "postgres_changes":
                            self.wake.set()
                        elif message.get("event") in ("phx_error", "phx_close"):
                            break
                        if joined and changes_ready and not self.connected:
                            self.connected = True
                            delay = 1
                            self.wake.set()
                    elif raw == "":
                        break
                    if time.monotonic() - last_ping >= 15:
                        self.socket.send(json.dumps({
                            "topic": "phoenix", "event": "heartbeat", "payload": {},
                            "ref": str(time.monotonic_ns()),
                        }))
                        last_ping = time.monotonic()
            except (OSError, ValueError, RuntimeError, KeyError, TypeError, websocket.WebSocketException):
                self.wake.set()
            finally:
                self.connected = False
                if self.socket is not None:
                    self.socket.close()
                    self.socket = None
            self.stopped.wait(delay)
            delay = min(delay * 2, 60)

    def close(self):
        self.stopped.set()
        if self.socket:
            self.socket.close()
        if self.worker:
            self.worker.join(timeout=5)
