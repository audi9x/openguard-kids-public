"""Deterministic Agent regressions; no SCM, adapter, desktop or Cloud changes."""

from base64 import b64encode
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
import copy
import json
import threading
import time
import uuid

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from ogk_agent.cache import Cache
from ogk_agent.client import ApiClient, ApiError
from ogk_agent.config import Config
from ogk_agent.counter import ScreenCounter
from ogk_agent.runtime import AgentRuntime
from ogk_agent.realtime import CommandRealtime


KEY = Ed25519PrivateKey.generate()
PUBLIC = b64encode(KEY.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()
DEVICE, CHILD = str(uuid.uuid4()), str(uuid.uuid4())
SID = "S-1-5-21-123"


def signed_policy(version=1):
    now = datetime.now(timezone.utc)
    document = {
        "timezone": "Asia/Bangkok", "warningsMinutes": [10, 5, 1], "graceSeconds": 60,
        "offlineMaxDays": 7, "expiryMode": "fail-open",
        "time": {"weekdayMinutes": 20, "weekendMinutes": 30, "weeklySlots": [[True] * 48 for _ in range(7)]},
        "web": {"enabled": True, "safeSearch": True, "includeSubdomains": True,
                "blockedCategories": [], "schoolDomains": [], "approvedDomains": [],
                "rules": [], "classification": []}, "apps": [],
    }
    payload = json.dumps({"child_id": CHILD, "policy_id": str(uuid.uuid4()), "version": version,
                          "issued_at": now.isoformat(), "expires_at": (now + timedelta(days=7)).isoformat(),
                          "document": document, "actor_name": "Phụ huynh kiểm thử"})
    return {"key_id": "ogk-policy-1", "public_key": PUBLIC, "payload": payload,
            "signature": b64encode(KEY.sign(payload.encode())).decode()}


class RequestTransport:
    def __init__(self):
        self.offline = True
        self.uncertain_once = False
        self.accepted = {}

    def request(self, method, route, payload=None):
        if self.offline:
            raise OSError("Controlled offline transport")
        if route == "device/requests" and method == "POST":
            self.accepted.setdefault(payload["id"], {**payload, "child_id": CHILD, "device_id": DEVICE,
                                                    "status": "pending", "created_at": datetime.now(timezone.utc).isoformat()})
            if self.uncertain_once:
                self.uncertain_once = False
                raise OSError("Controlled lost HTTP response after acceptance")
            return self.accepted[payload["id"]]
        return {"requests": []} if route.endswith("requests") else {"entries": []}


class RuntimeRecoveryTests(TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.directory = Path(self.temporary.name)
        self.path = self.directory / "cache.sqlite3"
        self.key = bytes(range(32))
        self.cache = Cache(self.path, self.key)
        self.cache.set_many({
            "credentials": {"device_id": DEVICE, "child_id": CHILD, "policy_public_key": PUBLIC,
                            "access_token": "opaque-test-access", "refresh_token": "opaque-test-refresh",
                            "purge_token": "opaque-test-purge"},
            "policy_envelope": signed_policy(), "policy_version": 1, "generation": 0,
        })
        self.config = Config("http://127.0.0.1:54321", "public", SID, insecure_local=True)
        self.transport = RequestTransport()
        self.runtime = AgentRuntime(self.config, self.cache, self.transport, self.directory)

    def tearDown(self):
        self.cache.close()
        self.temporary.cleanup()

    def reopen(self):
        self.cache.close()
        self.cache = Cache(self.path, self.key)
        self.runtime = AgentRuntime(self.config, self.cache, self.transport, self.directory)

    def test_offline_child_request_is_encrypted_durable_and_explicitly_queued(self):
        note = "Private fixture request that must remain encrypted"
        result = self.runtime.ipc({"op": "request", "request": {"kind": "website", "website": "school.example.org", "note": note}})
        self.assertEqual(result["delivery"], "queued")
        self.assertEqual((result["device_id"], result["child_id"]), (DEVICE, CHILD))
        self.cache.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        self.assertNotIn(note.encode(), self.path.read_bytes())
        self.reopen()
        record = self.runtime.ipc({"op": "requests"})["data"]["requests"][0]
        self.assertEqual(record["id"], result["id"])
        self.assertEqual(record["note"], note)
        self.transport.offline = False
        self.assertEqual(self.runtime._deliver_request(record)["id"], record["id"])
        self.assertEqual(self.cache.queued_requests(), [])

    def test_uncertain_http_response_retries_same_request_id(self):
        self.transport.offline = False
        self.transport.uncertain_once = True
        result = self.runtime.ipc({"op": "request", "request": {"kind": "time", "minutes": 15}})
        self.assertEqual(result["delivery"], "queued")
        self.reopen()
        record = self.cache.queued_requests()[0]
        self.runtime._deliver_request(record)
        self.assertEqual(len(self.transport.accepted), 1)
        self.assertEqual(list(self.transport.accepted), [result["id"]])
        self.assertEqual(self.cache.queued_requests(), [])

    def test_server_rejection_remains_visible_without_endless_retry(self):
        self.transport.request = Mock(side_effect=ApiError(400, {"error": {"code": "invalid_request"}}))
        result = self.runtime.ipc({"op": "request", "request": {"kind": "time", "minutes": 15}})
        self.assertEqual(result["delivery"], "failed")
        self.assertEqual(result["delivery_error"], "invalid_request")
        self.assertEqual(self.cache.queued_requests(include_failed=False), [])
        self.assertEqual(len(self.runtime.ipc({"op": "requests"})["data"]["requests"]), 1)

    def test_invalid_request_never_enters_outbox(self):
        invalid = [{"kind": "time", "minutes": True}, {"kind": "time", "minutes": 16},
                   {"kind": "website", "website": "https://example.org/private"},
                   {"kind": "app", "app_id": "unconfigured"}, {"kind": "time", "minutes": 15, "note": "x" * 161}]
        for request in invalid:
            with self.subTest(kind=request["kind"]), self.assertRaises(ValueError):
                self.runtime.ipc({"op": "request", "request": request})
        self.assertEqual(self.cache.queued_requests(), [])

    def test_pending_purge_restarts_without_policy_or_native_auth_tokens(self):
        self.runtime.notice("Old child notice", "Deleted metadata")
        self.runtime.ipc({"op": "request", "request": {"kind": "time", "minutes": 15}})
        with patch.object(self.runtime.adapters, "restore"):
            self.runtime._begin_purge(4)
        self.assertIsNone(self.cache.get("policy_envelope"))
        self.assertEqual(set(self.cache.get("credentials")), {"device_id", "purge_token"})
        self.reopen()
        self.assertTrue(self.runtime.recovery_only)
        self.assertFalse(self.runtime.management_allowed())
        self.assertEqual(self.runtime.ipc({"op": "status"})["notice_history"], [])
        self.assertEqual(self.runtime.ipc({"op": "requests"})["data"]["requests"], [])
        self.transport.purge_acknowledge = Mock(return_value={"purged": True})
        with patch.object(self.runtime.adapters, "restore") as restored:
            self.runtime._sync()
        restored.assert_called_once()
        self.transport.purge_acknowledge.assert_called_once_with(4)
        self.assertTrue(self.runtime.purged)
        self.assertIsNone(self.cache.get("credentials"))

    def test_grant_memory_rolls_back_if_durable_commit_fails(self):
        command = {"id": str(uuid.uuid4()), "kind": "grant_time", "payload": {"minutes": 15},
                   "expires_at": (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()}
        with patch.object(self.cache, "complete_command", side_effect=OSError("Controlled failed storage")):
            with self.assertRaises(OSError):
                self.runtime._command(command)
        self.assertEqual(self.runtime.counter.extra_seconds, 0)
        self.runtime._command(command)
        self.runtime._command(command)
        self.assertEqual(self.runtime.counter.extra_seconds, 900)

    def test_policy_pair_update_is_atomic_when_encoding_fails(self):
        before = self.cache.get("policy_envelope")
        encode = self.cache._encode
        def fail(value, context):
            if context == "setting:policy_version":
                raise OSError("Controlled encoding/storage failure")
            return encode(value, context)
        with patch.object(self.cache, "_encode", side_effect=fail), self.assertRaises(OSError):
            self.runtime._install_policy(signed_policy(2))
        self.assertEqual(self.cache.get("policy_envelope"), before)
        self.assertEqual(self.cache.get("policy_version"), 1)
        self.assertEqual(self.runtime.policy.version, 1)

    def test_pulse_requires_kernel_peer_and_protected_companion(self):
        pulse = {"op": "pulse", "idle_seconds": 0, "locked": False, "foreground_pid": 0, "icon_visible": True}
        with self.assertRaises(PermissionError):
            self.runtime.ipc(pulse)
        identified = {**pulse, "_ipc_pid": 42, "_ipc_sid": SID}
        with patch("ogk_agent.windows.validate_companion_process", return_value=False), self.assertRaises(PermissionError):
            self.runtime.ipc(identified)
        self.runtime.enforcement_ready = True
        self.runtime.desired_locked = True
        self.runtime.notice("Visible notice", "Message")
        with patch("ogk_agent.windows.validate_companion_process", return_value=True):
            result = self.runtime.ipc(identified)
            self.assertTrue(result["lock_required"])
            self.assertEqual(len(result["notices"]), 1)
            subsequent = self.runtime.ipc(identified)
            self.assertEqual(subsequent["notices"], [])
            self.assertEqual(len(subsequent["notice_history"]), 1)
            hidden = self.runtime.ipc({**identified, "icon_visible": False})
            self.assertFalse(hidden["lock_required"])
            self.assertFalse(hidden["management_active"])

    def test_notice_history_is_bounded_and_has_no_runtime_credentials(self):
        for index in range(60):
            self.runtime.notice("Notice " + str(index), "Controlled notice")
        snapshot = self.runtime._snapshot()
        self.assertEqual(len(snapshot["notice_history"]), 50)
        self.assertEqual(snapshot["notice_history"][0]["title"], "Notice 10")
        serialized = json.dumps(snapshot)
        self.assertNotIn("opaque-test-access", serialized)
        self.assertNotIn("opaque-test-refresh", serialized)
        self.assertNotIn("opaque-test-purge", serialized)

    def test_reloaded_cache_preserves_last_successful_sync_time(self):
        at = datetime.now(timezone.utc).isoformat()
        self.cache.set("last_sync", at)
        self.reopen()
        self.assertEqual(self.runtime._snapshot()["last_sync"], at)
        self.assertFalse(self.runtime._snapshot()["online"])

    def test_sync_schedules_heartbeat_at_sixty_seconds(self):
        self.transport.offline = False
        self.transport.purge_status = Mock(return_value=None)
        self.transport.heartbeat = Mock(return_value={"generation": 0, "policy_version": 1, "commands": []})
        waits = []
        def wait(timeout):
            waits.append(timeout)
            if timeout:
                self.runtime.stopped.set()
        with patch("ogk_agent.runtime.time.monotonic", return_value=100), patch.object(self.runtime.wake, "wait", side_effect=wait):
            self.runtime._sync()
        self.assertEqual(waits, [0, 60])
        self.transport.heartbeat.assert_called_once()

    def test_daily_rollover_happens_before_first_remote_grant(self):
        now = datetime.now(timezone.utc)
        old = ScreenCounter(self.runtime.policy, now - timedelta(days=1), 100)
        old.used_seconds = 500
        saved = old.snapshot()
        restored = ScreenCounter(self.runtime.policy, now, 200, saved)
        self.assertEqual(restored.used_seconds, 0)
        restored.grant(15)
        restored.tick(now + timedelta(seconds=1), 201, 0, False)
        self.assertEqual(restored.extra_seconds, 900)

    def test_closing_visible_tray_stops_management_and_hidden_time_accounting(self):
        self.runtime._check_companion_visibility()
        pulse = {"op": "pulse", "idle_seconds": 0, "locked": False, "foreground_pid": 0,
                 "icon_visible": True, "_ipc_pid": 42, "_ipc_sid": SID}
        with patch("ogk_agent.windows.validate_companion_process", return_value=True):
            self.runtime.ipc(pulse)
            self.runtime._check_companion_visibility()
            self.assertTrue(self.runtime.management_allowed())
            self.runtime.ipc({**pulse, "icon_visible": False})
        with self.assertRaises(RuntimeError):
            self.runtime._check_companion_visibility()
        now = self.runtime.counter.trusted_now()
        monotonic = self.runtime.counter.last_monotonic
        charged = self.runtime.counter.tick(now + timedelta(seconds=20), monotonic + 20, 0, False, management_allowed=False)
        self.assertEqual(charged.charged_seconds, 0)
        self.assertFalse(charged.must_lock)


class EnrollmentBoundaryTests(TestCase):
    def test_https_enrollment_requires_independent_policy_pin_before_network(self):
        with TemporaryDirectory() as temporary:
            cache = Cache(Path(temporary) / "cache.sqlite3", bytes(range(32)))
            try:
                config = Config("https://example.org", "public", SID, certificate_sha256="0" * 64)
                client = ApiClient(config, cache)
                with patch.object(client, "_send") as send, self.assertRaises(ValueError):
                    client.enroll("ABCD2345", "controlled-fingerprint", "Lab")
                send.assert_not_called()
            finally:
                cache.close()


class RealtimeHandshakeTests(TestCase):
    def client(self):
        config = Config("http://127.0.0.1:54321", "public", SID, insecure_local=True)
        cache = Mock()
        cache.get.return_value = {"device_id": DEVICE, "access_token": "opaque-test-access", "expires_at": time.time() + 900}
        wake = Mock(spec=threading.Event)
        return CommandRealtime(config, cache, wake), wake

    def test_join_payload_uses_registered_insert_channel(self):
        client, _ = self.client()
        connection = Mock()
        with patch("ogk_agent.realtime.websocket.create_connection", return_value=connection):
            client._connect()
        payload = json.loads(connection.send.call_args.args[0])
        self.assertEqual(payload["ref"], payload["join_ref"])
        self.assertFalse(payload["payload"]["config"]["private"])
        self.assertEqual(payload["payload"]["config"]["postgres_changes"][0]["event"], "INSERT")

    def test_connected_waits_for_postgres_subscription_ack(self):
        client, wake = self.client()
        frames = [
            {"event": "phx_reply", "ref": "1", "payload": {"status": "ok"}},
            {"event": "system", "payload": {"extension": "postgres_changes", "status": "ok"}},
            {"event": "postgres_changes", "payload": {"data": {"type": "INSERT"}}},
        ]
        observed = []
        socket = Mock()
        def receive():
            observed.append(client.connected)
            return json.dumps(frames.pop(0)) if frames else ""
        socket.recv.side_effect = receive
        socket.close.side_effect = client.stopped.set
        with patch.object(client, "_connect", return_value=socket):
            client._run()
        self.assertEqual(observed, [False, False, True, True])
        self.assertEqual(wake.set.call_count, 2, "Only subscription readiness and the INSERT wake synchronization.")
        self.assertFalse(client.connected)

    def test_subscription_rejection_does_not_claim_connected(self):
        client, _ = self.client()
        frames = [{"event": "phx_reply", "ref": "1", "payload": {"status": "ok"}},
                  {"event": "system", "payload": {"extension": "postgres_changes", "status": "error"}}]
        observed = []
        socket = Mock()
        def receive():
            observed.append(client.connected)
            return json.dumps(frames.pop(0))
        socket.recv.side_effect = receive
        socket.close.side_effect = client.stopped.set
        with patch.object(client, "_connect", return_value=socket):
            client._run()
        self.assertEqual(observed, [False, False])
        self.assertFalse(client.connected)

    def test_existing_enrollment_cannot_be_silently_replaced(self):
        with TemporaryDirectory() as temporary:
            cache = Cache(Path(temporary) / "cache.sqlite3", bytes(range(32)))
            try:
                cache.set("credentials", {"device_id": DEVICE})
                config = Config("http://127.0.0.1:54321", "public", SID, insecure_local=True)
                client = ApiClient(config, cache)
                with patch.object(client, "_send") as send, self.assertRaises(RuntimeError):
                    client.enroll("ABCD2345", "controlled-fingerprint", "Lab")
                send.assert_not_called()
                self.assertEqual(cache.get("credentials"), {"device_id": DEVICE})
            finally:
                cache.close()

    def test_refresh_cannot_change_device_binding_or_extend_lifetime(self):
        with TemporaryDirectory() as temporary:
            cache = Cache(Path(temporary) / "cache.sqlite3", bytes(range(32)))
            try:
                cache.set("credentials", {"device_id": DEVICE, "child_id": CHILD})
                config = Config("http://127.0.0.1:54321", "public", SID, insecure_local=True)
                client = ApiClient(config, cache)
                for changed in ({"device_id": str(uuid.uuid4()), "expires_in": 900},
                                {"child_id": str(uuid.uuid4()), "expires_in": 900}, {"expires_in": 3600}):
                    with self.subTest(fields=list(changed)), self.assertRaises(ValueError):
                        client._save_credentials(changed)
                self.assertEqual(cache.get("credentials"), {"device_id": DEVICE, "child_id": CHILD})
            finally:
                cache.close()

    def test_explicit_uninstall_signout_uses_only_native_device_session(self):
        with TemporaryDirectory() as temporary:
            cache = Cache(Path(temporary) / "cache.sqlite3", bytes(range(32)))
            try:
                import time
                cache.set("credentials", {"device_id": DEVICE, "access_token": "opaque-device-access",
                                          "expires_at": time.time() + 600})
                config = Config("http://127.0.0.1:54321", "public", SID, insecure_local=True)
                client = ApiClient(config, cache)
                with patch.object(client, "_send_path", return_value={}) as transport:
                    self.assertTrue(client.sign_out_device())
                transport.assert_called_once_with("POST", "/auth/v1/logout?scope=local", {}, "opaque-device-access")
                cache.set("credentials", {"device_id": DEVICE, "purge_token": "opaque-recovery"})
                self.assertFalse(client.sign_out_device())
            finally:
                cache.close()
