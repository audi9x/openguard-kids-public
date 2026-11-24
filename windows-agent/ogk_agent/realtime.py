"""Authenticated wakeups for durable commands and signed policies."""

from hashlib import sha256
from urllib.parse import urlencode, urlsplit, urlunsplit
import hmac
import json
import ssl
import threading
import time

import websocket


POLICY_EVENT = "policy_changed"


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
            self._join(connection, "realtime:ogk-device-" + credentials["device_id"], "1", credentials["access_token"],
                       postgres_changes=[{"event": "INSERT", "schema": "public", "table": "commands",
                                          "filter": "device_id=eq." + credentials["device_id"]}])
            if credentials.get("child_id"):
                self._join(connection, "realtime:ogk-policy-" + credentials["child_id"], "2", credentials["access_token"],
                           private=True, postgres_changes=[])
            return connection
        except BaseException:
            connection.close()
            raise

    @staticmethod
    def _join(connection, topic, ref, access_token, *, postgres_changes, private=False):
        connection.send(json.dumps({
            "topic": topic, "event": "phx_join", "ref": ref, "join_ref": ref,
            "payload": {
                "access_token": access_token,
                "config": {"broadcast": {"ack": False, "self": False}, "presence": {"enabled": False},
                           "private": private, "postgres_changes": postgres_changes},
            },
        }))

    def _run(self):
        delay = 1
        while not self.stopped.is_set():
            try:
                credentials = self.cache.get("credentials") or {}
                self.socket = self._connect()
                device_id, child_id = credentials["device_id"], credentials.get("child_id")
                command_topic = "realtime:ogk-device-" + device_id
                policy_topic = "realtime:ogk-policy-" + child_id if child_id else None
                last_ping = time.monotonic()
                command_joined = False
                changes_ready = False
                policy_joined = False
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
                        payload = message.get("payload") or {}
                        topic, event = message.get("topic"), message.get("event")
                        if policy_topic and topic == policy_topic:
                            if event == "phx_reply" and message.get("ref") == "2":
                                # A deployment without the notification migration
                                # can reject this topic independently.
                                policy_joined = payload.get("status") == "ok"
                                if policy_joined:
                                    self.wake.set()
                            elif event in ("phx_error", "phx_close"):
                                policy_joined = False
                            elif policy_joined and event == "broadcast" and payload.get("event") == POLICY_EVENT:
                                # The payload is never executed or installed.
                                self.wake.set()
                        event = event if topic == command_topic else None
                        if event == "phx_reply" and message.get("ref") == "1":
                            if payload.get("status") != "ok":
                                raise RuntimeError("Realtime command channel authorization failed.")
                            command_joined = True
                        elif event == "system" and payload.get("extension") == "postgres_changes":
                            if payload.get("status") != "ok":
                                raise RuntimeError("Realtime Postgres subscription was not authorized.")
                            changes_ready = True
                        elif event == "postgres_changes":
                            if self.connected:
                                self.wake.set()
                        elif event in ("phx_error", "phx_close"):
                            break
                        if command_joined and changes_ready and not self.connected:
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
            except (OSError, ValueError, RuntimeError, KeyError, TypeError, AttributeError, websocket.WebSocketException):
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
