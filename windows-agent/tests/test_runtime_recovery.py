"""Deterministic Agent regressions; no SCM, adapter, desktop or Cloud changes."""

from base64 import b64encode
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
import copy
import json
import os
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


def signed_policy(version=1, *, web=None, time_policy=None):
    now = datetime.now(timezone.utc)
    document = {
        "timezone": "Asia/Bangkok", "warningsMinutes": [10, 5, 1], "graceSeconds": 60,
        "offlineMaxDays": 7, "expiryMode": "fail-open",
        "time": {"weekdayMinutes": 20, "weekendMinutes": 30, "weeklySlots": [[True] * 48 for _ in range(7)]},
        "web": {"enabled": True, "safeSearch": True, "includeSubdomains": True,
                "blockedCategories": [], "schoolDomains": [], "approvedDomains": [],
                "rules": [], "classification": []}, "apps": [],
    }
    if web:
        document["web"].update(web)
    if time_policy:
        document["time"].update(time_policy)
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

    def test_display_names_persist_without_changing_signed_policy_or_enrollment(self):
        policy = self.cache.get("policy_envelope")
        credentials = self.cache.get("credentials")
        names = {"parent_name": "Phụ huynh An", "child_name": "An", "device_name": "Máy tính của An"}
        self.runtime._update_display_names(names)
        self.runtime._update_display_names({"device_name": "Thiếu tên"})
        self.reopen()
        self.assertEqual(self.runtime.actor(), names["parent_name"])
        self.assertEqual(self.runtime.ipc({"op": "status"})["device_name"], names["device_name"])
        self.assertEqual(self.runtime.ipc({"op": "status"})["child_name"], names["child_name"])
        self.assertEqual(self.cache.get("policy_envelope"), policy)
        self.assertEqual(self.cache.get("policy_version"), 1)
        self.assertEqual(self.cache.get("credentials"), credentials)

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

    def test_signed_weekly_quota_update_keeps_consumption_bonus_and_all_slots(self):
        runtime = self.runtime
        runtime._install_policy(signed_policy(2, time_policy={"weekdayMinutes": 180, "weekendMinutes": 210}))
        slots = copy.deepcopy(runtime.policy.document["time"]["weeklySlots"])
        runtime.counter.used_seconds = 735
        runtime.counter.grant(15)
        previous = runtime.counter.snapshot()
        runtime._install_policy(signed_policy(3, time_policy={"weekdayMinutes": 120, "weekendMinutes": 240}))
        self.assertEqual(self.cache.get("policy_version"), 3)
        self.assertEqual(runtime.counter.snapshot(), previous)
        self.assertEqual(runtime.counter.policy.document["time"]["weeklySlots"], slots)
        monday = datetime(2026, 11, 16, 5, tzinfo=timezone.utc)
        self.assertEqual(runtime.counter.effective_quota(monday), (120 + 15) * 60)
        self.assertEqual(runtime.counter.effective_quota(monday + timedelta(days=5)), (240 + 15) * 60)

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
        self.assertIsNone(self.cache.get("policy_applied_at"))

    def test_signed_web_toggle_on_off_on_uses_same_udp_and_tcp_listeners(self):
        from dnslib import A, AAAA, DNSRecord, RCODE, RR
        from ogk_agent.dns import Resolver
        from test_core import DNSNetworkTests

        domains = ("facebook.com", "instagram.com", "pinterest.com")
        rules = [{"hostname": host, "enabled": True} for host in domains]
        resolver = Resolver(self.runtime.dns_policy, ("127.0.0.1", 1), self.runtime.dns_query)

        def forward(query, tcp=False):
            reply = query.reply()
            address = AAAA("2001:db8::10") if tcp else A("192.0.2.10")
            reply.add_answer(RR(query.q.qname, query.q.qtype, ttl=300, rdata=address))
            return reply

        proxy = DNSNetworkTests.isolated_proxy(resolver)
        proxy.start()
        self.addCleanup(proxy.close)
        self.runtime.dns = proxy
        self.runtime.dns_route = {"state": "configured"}
        self.runtime.session_id = 7
        self.runtime.session_checked_at = time.monotonic()
        self.runtime.last_pulse = time.monotonic()
        self.runtime.tray_recovery.state = "visible"
        self.runtime._dns_verified_at = time.monotonic()
        with (patch.object(resolver, "forward", side_effect=forward),
              patch("ogk_agent.runtime.flush_dns") as flush,
              self.assertLogs("openguard", level="INFO") as logs):
            for version, enabled in ((2, True), (3, False), (4, True)):
                self.runtime._install_policy(signed_policy(version, web={
                    "enabled": enabled, "includeSubdomains": True, "rules": rules,
                    "blockedCategories": ["unclassified"],
                }))
                status = self.runtime.ipc({"op": "status"})
                self.assertEqual(status["policy_version"], version)
                self.assertEqual(status["dns"]["policy_version"], version)
                self.assertEqual(status["policy_applied_at"], self.cache.get("policy_applied_at"))
                self.assertIsNotNone(status["policy_applied_at"])
                for domain in (*domains, *("www." + host for host in domains), "school.example.edu", "facebook.com.example.net"):
                    for tcp in (False, True):
                        with self.subTest(version=version, domain=domain, tcp=tcp):
                            query = DNSRecord.question(domain, "AAAA" if tcp else "A")
                            result = DNSRecord.parse(query.send("127.0.0.1", proxy.port, tcp=tcp, timeout=2))
                            managed = domain in domains or (domain.startswith("www.") and domain[4:] in domains)
                            self.assertEqual(result.header.rcode, RCODE.REFUSED if enabled and managed else RCODE.NOERROR)
                            if not enabled or not managed:
                                self.assertEqual(result.rr[0].ttl, 0 if managed else 300)
        self.assertEqual(flush.call_count, 3)
        self.assertEqual(len([line for line in logs.output if "DNS refused" in line]), 6)
        for domain in domains:
            for version in (2, 4):
                self.assertTrue(any(f"domain={domain} policy_version={version}" in line for line in logs.output))
        self.assertFalse(self.runtime.notices)

    def test_guarded_policy_apply_rejects_a_revision_older_than_cloud_advertised(self):
        with self.assertRaisesRegex(ValueError, "rollback"):
            self.runtime._install_policy(signed_policy(2), minimum_version=3)
        self.assertEqual(self.runtime.policy.version, 1)
        self.assertIsNone(self.cache.get("policy_applied_at"))

    def test_approved_site_and_www_are_allowed_until_signed_revocation_over_udp_and_tcp(self):
        from dnslib import A, DNSRecord, RCODE, RR
        from ogk_agent.dns import Resolver
        from test_core import DNSNetworkTests

        web = {
            "blockedCategories": ["social"],
            "classification": [{"hostname": domain, "category": "social"}
                               for domain in ("example.com", "example.net")],
            "rules": [{"hostname": "www.example.com", "enabled": True}],
        }
        resolver = Resolver(self.runtime.dns_policy, ("127.0.0.1", 1))
        proxy = DNSNetworkTests.isolated_proxy(resolver)
        proxy.start()
        self.addCleanup(proxy.close)
        self.runtime.dns = proxy

        def forward(query, tcp=False):
            reply = query.reply()
            reply.add_answer(RR(query.q.qname, ttl=300, rdata=A("192.0.2.10")))
            return reply

        with (patch.object(self.runtime, "visible_child_session", return_value=True),
              patch.object(resolver, "forward", side_effect=forward)):
            for version, approvals in ((2, []), (3, ["example.com"]), (4, [])):
                self.runtime._install_policy(signed_policy(version, web={**web, "approvedDomains": approvals}))
                self.assertEqual(self.runtime.ipc({"op": "rules"})["document"]["web"]["approvedDomains"], approvals)
                self.assertEqual(self.runtime.ipc({"op": "status"})["dns"]["policy_version"], version)
                for tcp in (False, True):
                    for name in ("example.com", "www.example.com", "help.example.com", "www.example.net"):
                        with self.subTest(version=version, tcp=tcp, hostname=name):
                            allowed = bool(approvals) and name in ("example.com", "www.example.com")
                            query = DNSRecord.question(name)
                            reply = DNSRecord.parse(query.send("127.0.0.1", proxy.port, tcp=tcp, timeout=2))
                            self.assertEqual(reply.header.rcode, RCODE.NOERROR if allowed else RCODE.REFUSED)
                            if allowed:
                                self.assertEqual(reply.rr[0].ttl, 0)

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
            self.assertFalse(result["lock_required"], "Tray no longer performs enforcement")
            self.assertEqual(len(result["notices"]), 1)
            subsequent = self.runtime.ipc(identified)
            self.assertEqual(subsequent["notices"], [])
            self.assertEqual(len(subsequent["notice_history"]), 1)
            hidden = self.runtime.ipc({**identified, "icon_visible": False})
            self.assertFalse(hidden["lock_required"])
            self.assertFalse(hidden["management_active"])

    def test_dedicated_tray_pulse_does_not_read_status_or_accept_other_operations(self):
        verified = {"op": "pulse", "icon_visible": True, "_ipc_sid": SID, "_ipc_pid": 42}
        with (patch("ogk_agent.windows.validate_companion_process", return_value=True),
              patch.object(self.runtime, "_snapshot", side_effect=AssertionError("Status must stay off the pulse pipe"))):
            self.assertEqual(self.runtime._tray_pulse(verified), {"notices": [], "lock_required": False})
            with self.assertRaises(PermissionError):
                self.runtime._tray_pulse({**verified, "op": "protection-control"})
        self.assertEqual(self.runtime.companion_pid, 42)
        self.assertGreater(self.runtime.last_pulse, 0)

    def test_native_tray_event_keeps_visibility_during_ipc_silence_then_expires(self):
        import win32event

        runtime = self.runtime
        runtime.session_id, runtime.enforcement_ready = 7, True
        event = win32event.CreateEvent(None, False, False, None)
        self.addCleanup(event.Close)
        self.addCleanup(runtime._close_tray_visibility)
        pulse = {"op": "pulse", "icon_visible": True, "_ipc_sid": SID, "_ipc_pid": os.getpid(),
                 "visibility_handle": int(event)}
        with (patch("ogk_agent.windows.process_session_matches", return_value=True),
              patch("ogk_agent.windows.validate_companion_process", return_value=True) as identity,
              patch("ogk_agent.runtime.time.monotonic", return_value=100) as clock):
            self.assertEqual(runtime._tray_pulse({**pulse, "icon_visible": False})["notices"], [])
            first = runtime._tray_pulse(pulse)["notices"]
            self.assertEqual([notice["title"] for notice in first], ["OpenGuard Kids đang hoạt động"])
            self.assertEqual(runtime._tray_pulse(pulse)["notices"], [])
            self.assertEqual(list(runtime.notice_history), first)
            self.assertEqual(runtime.last_pulse, 0, "Registration alone is not a visible Tray")
            self.assertFalse(runtime.tray_visibility.consume())
            for at in (100, 110, 120, 130):
                clock.return_value = at
                runtime.session_checked_at = at
                win32event.SetEvent(event)
                runtime._refresh_tray()
                self.assertTrue(runtime.management_allowed())
            clock.return_value = runtime.session_checked_at = 143
            self.assertEqual(runtime._tray_pulse(pulse)["notices"], [])
            with patch("ogk_agent.tray_recovery.launch_child_tray") as recover:
                runtime._refresh_tray()
                recover.assert_called_once_with(7, SID, runtime.config.ipc_name)
            self.assertFalse(runtime.management_allowed())
            identity.assert_called_once_with(os.getpid(), SID)

    def test_tray_event_rejects_foreign_session_and_clears_on_session_change(self):
        import win32event

        runtime = self.runtime
        runtime.session_id = 7
        event = win32event.CreateEvent(None, False, False, None)
        self.addCleanup(event.Close)
        self.addCleanup(runtime._close_tray_visibility)
        pulse = {"op": "pulse", "icon_visible": True, "_ipc_sid": SID, "_ipc_pid": os.getpid(),
                 "visibility_handle": int(event)}
        with patch("ogk_agent.windows.process_session_matches", return_value=False), self.assertRaises(PermissionError):
            runtime._tray_pulse(pulse)
        with self.assertRaises(PermissionError):
            runtime._tray_pulse({**pulse, "_ipc_sid": "S-1-5-18"})
        with (patch("ogk_agent.windows.process_session_matches", return_value=True),
              patch("ogk_agent.windows.validate_companion_process", return_value=True)):
            runtime._tray_pulse(pulse)
        with (patch("ogk_agent.runtime.active_child_session", return_value=None),
              patch.object(runtime.session_worker, "ensure")):
            runtime._refresh_child_session()
        self.assertIsNone(runtime.tray_visibility)
        self.assertEqual(runtime.last_pulse, 0)
        self.assertFalse(runtime.management_allowed())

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

    def test_sync_publishes_granted_quota_before_executed_ack_once(self):
        command = {"id": str(uuid.uuid4()), "kind": "grant_time", "payload": {"minutes": 15},
                   "expires_at": (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()}
        before = self.runtime._snapshot()["effective_limit_seconds"]
        order = []
        self.transport.offline = False
        self.transport.purge_status = Mock(return_value=None)
        self.transport.upload = Mock()

        def heartbeat(_used, _version, _generation, _locked, quota):
            order.append(("heartbeat", quota))
            return {"generation": 0, "policy_version": 1, "commands": [command]}

        def acknowledge(_command, status, _result):
            order.append(("ack", status))
            if status == "executed":
                self.runtime.stopped.set()

        self.transport.heartbeat = heartbeat
        self.transport.acknowledge = acknowledge
        self.runtime._sync()
        self.assertEqual(order, [
            ("heartbeat", before), ("ack", "received"),
            ("heartbeat", before + 900), ("ack", "executed"),
        ])
        self.runtime._command(command)
        self.assertEqual(self.runtime._snapshot()["effective_limit_seconds"], before + 900)

    def test_sync_publishes_observed_windows_lock_before_executed_ack(self):
        self.runtime.session_id = 2
        self.runtime.session["locked"] = False
        self.transport.offline = False
        self.transport.purge_status = Mock(return_value=None)
        self.transport.upload = Mock()
        order = []

        def heartbeat(_used, _version, _generation, locked, _quota):
            order.append(locked)
            if not locked:
                self.runtime.session_changed(1, True)
                self.runtime.session_changed(2, True)
                with patch("ogk_agent.runtime.active_child_session", return_value=2):
                    self.runtime._observe_session_changes()
                self.runtime.acknowledgments.put((str(uuid.uuid4()), "executed", "Verified Windows lock"))
            return {"generation": 0, "policy_version": 1, "commands": []}

        def acknowledge(_command, status, _result):
            order.append(status)
            self.runtime.stopped.set()

        self.transport.heartbeat = heartbeat
        self.transport.acknowledge = acknowledge
        self.runtime._sync()
        self.assertEqual(order, [False, True, "executed"])

    def test_cloud_remains_connected_after_verified_heartbeat_when_activity_upload_fails(self):
        from ogk_agent.client import ApiError

        self.transport.offline = False
        self.transport.purge_status = Mock(return_value=None)
        self.transport.heartbeat = Mock(return_value={"generation": 0, "policy_version": 1, "commands": []})
        self.transport.upload = Mock(side_effect=ApiError(422, {}))
        self.runtime.event("blocked_domain", "example.org")

        def wait(timeout):
            if timeout:
                self.runtime.stopped.set()

        with patch("ogk_agent.runtime.time.monotonic", return_value=100), patch.object(self.runtime.wake, "wait", side_effect=wait):
            with self.assertLogs("openguard", level="WARNING") as logs:
                self.runtime._sync()
        self.assertTrue(self.runtime.online)
        self.assertIsNotNone(self.runtime.last_sync)
        self.assertIsNotNone(self.cache.batch(0))
        self.assertIn("activity_upload failed (ApiError, HTTP 422)", logs.output[0])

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

    def test_lost_tray_suspends_transparently_without_stopping_service_or_resetting_counter(self):
        self.runtime.session_id = 7
        self.runtime.session_checked_at = time.monotonic()
        self.runtime.enforcement_ready = True
        self.runtime.tray_recovery.state = "visible"
        pulse = {"op": "pulse", "idle_seconds": 0, "locked": False, "foreground_pid": 0,
                 "icon_visible": True, "_ipc_pid": 42, "_ipc_sid": SID}
        with patch("ogk_agent.windows.validate_companion_process", return_value=True):
            self.runtime.ipc(pulse)
            self.assertTrue(self.runtime.management_allowed())
            self.runtime.ipc({**pulse, "icon_visible": False})
        self.assertFalse(self.runtime.management_allowed())
        self.assertFalse(self.runtime.stopped.is_set(), "Tray absence must not terminate Cloud synchronization")
        now = self.runtime.counter.trusted_now()
        monotonic = self.runtime.counter.last_monotonic
        charged = self.runtime.counter.tick(now + timedelta(seconds=20), monotonic + 20, 0, False, management_allowed=False)
        self.assertEqual(charged.charged_seconds, 0)
        self.assertFalse(charged.must_lock)

    def test_exhausted_tray_stops_service_only_after_original_dns_is_verified(self):
        runtime = self.runtime
        runtime.session_id = 7
        runtime.tray_recovery.session_id = 7
        runtime.tray_recovery.state = "unavailable"
        runtime.tray_recovery.exhausted = True
        runtime._tray_stop_after = 100
        with (patch("ogk_agent.runtime.time.monotonic", return_value=99) as clock,
              patch("ogk_agent.runtime.active_child_session", return_value=7),
              patch.object(runtime, "_restore_dns", side_effect=[False, True]) as restore):
            runtime._stop_for_invisible_tray()
            restore.assert_not_called()
            clock.return_value = 100
            runtime._stop_for_invisible_tray()
            self.assertFalse(runtime.stopped.is_set(), "Forwarding remains alive while DNS restoration fails")
            clock.return_value = 110
            runtime._stop_for_invisible_tray()
            self.assertEqual(restore.call_count, 1)
            clock.return_value = 116
            runtime._stop_for_invisible_tray()
        self.assertTrue(runtime.dns_shutdown_restored)
        self.assertTrue(runtime.stopped.is_set())
        restore.assert_called_with(preserve_ownership=True, verify_unmanaged_loopback=True)

    def test_new_logon_has_its_own_tray_grace(self):
        from ogk_agent.runtime import TRAY_STARTUP_GRACE_SECONDS
        runtime = self.runtime
        runtime.session_id = 7
        runtime._tray_stop_after = 0
        with (patch("ogk_agent.runtime.active_child_session", return_value=8),
              patch("ogk_agent.runtime.time.monotonic", return_value=1000) as clock,
              patch("ogk_agent.tray_recovery.launch_child_tray"),
              patch.object(runtime.session_worker, "ensure"),
              patch.object(runtime, "_restore_dns") as restore):
            runtime._refresh_child_session()
            clock.return_value += 45
            runtime.tray_recovery.exhausted = True
            runtime._refresh_child_session()
            runtime._stop_for_invisible_tray()
            self.assertEqual(runtime._tray_stop_after, 1000 + TRAY_STARTUP_GRACE_SECONDS)
            self.assertFalse(runtime.management_allowed())
            self.assertFalse(runtime.stopped.is_set())
            restore.assert_not_called()

    def test_tray_reappearing_during_dns_restore_keeps_service_alive(self):
        runtime = self.runtime
        runtime.session_id = runtime.tray_recovery.session_id = 7
        runtime.tray_recovery.state = "unavailable"
        runtime.tray_recovery.exhausted = True
        runtime._tray_stop_after = 0
        def restore(**kwargs):
            runtime.tray_visibility = Mock()
            runtime.tray_visibility.alive.return_value = True
            runtime.tray_visibility.consume.return_value = True
            return True
        with (patch("ogk_agent.runtime.active_child_session", return_value=7),
              patch.object(runtime, "_restore_dns", side_effect=restore) as restoring):
            runtime._stop_for_invisible_tray()
        restoring.assert_called_once()
        self.assertEqual(runtime.tray_recovery.state, "visible")
        self.assertFalse(runtime.stopped.is_set())
        self.assertFalse(runtime.dns_shutdown_restored)
        self.assertTrue(runtime._dns_wake.is_set())

    def test_missing_tray_before_child_logon_never_stops_service(self):
        runtime = self.runtime
        runtime.tray_recovery.state = "unavailable"
        runtime.tray_recovery.exhausted = True
        runtime._tray_stop_after = 0
        with patch.object(runtime, "_restore_dns") as restore:
            runtime._stop_for_invisible_tray()
        self.assertFalse(runtime.stopped.is_set())
        restore.assert_not_called()

    def test_disconnected_wts_session_suspends_accounting_without_stopping_cloud(self):
        self.runtime.last_pulse = time.monotonic()
        self.runtime.companion_pid = 42
        self.runtime.enforcement_ready = True
        with patch('ogk_agent.runtime.active_child_session', return_value=None), patch.object(self.runtime.session_worker, 'ensure'), patch.object(self.runtime.adapters, 'restore') as restore, patch.object(self.runtime.monitor, 'sample') as sample:
            self.runtime._refresh_child_session()
            self.runtime.tick()
            self.assertFalse(self.runtime.management_allowed())
            self.assertFalse(self.runtime.stopped.is_set())
            restore.assert_not_called()
            sample.assert_not_called()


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


def realtime_frame(event, payload, **extra):
    return {"topic": "realtime:ogk-device-" + DEVICE, "event": event, "payload": payload, **extra}


def realtime_join():
    subscriptions = [{"table": "commands", "id": 10, "event": "INSERT", "schema": "public"}]
    return realtime_frame("phx_reply", {"status": "ok", "response": {"postgres_changes": subscriptions}}, ref="1")


def realtime_system(status="ok"):
    return realtime_frame("system", {"extension": "postgres_changes", "status": status})


def realtime_insert():
    data = {"type": "INSERT", "schema": "public", "table": "commands", "record": {"device_id": DEVICE}}
    return realtime_frame("postgres_changes", {"ids": [10], "data": data})


def policy_topic(event, payload, **extra):
    return realtime_frame(event, payload, **{"topic": "realtime:ogk-policy-" + CHILD, **extra})


def policy_join(status="ok"):
    return policy_topic("phx_reply", {"status": status, "response": {}}, ref="2")


def policy_broadcast(*, version=2, event="policy_changed", **extra):
    return policy_topic("broadcast", {"type": "broadcast", "event": event, "payload": {"version": version}}, **extra)


class RealtimeHandshakeTests(TestCase):
    def client(self):
        config = Config("http://127.0.0.1:54321", "public", SID, insecure_local=True)
        cache = Mock()
        cache.get.return_value = {"device_id": DEVICE, "child_id": CHILD, "access_token": "opaque-test-access", "expires_at": time.time() + 900}
        wake = Mock(spec=threading.Event)
        return CommandRealtime(config, cache, wake), wake

    def test_join_subscribes_to_commands_and_private_policy_broadcast_on_one_websocket(self):
        client, _ = self.client()
        connection = Mock()
        with patch("ogk_agent.realtime.websocket.create_connection", return_value=connection):
            client._connect()
        commands, policies = [json.loads(call.args[0]) for call in connection.send.call_args_list]
        self.assertEqual(commands["ref"], commands["join_ref"])
        self.assertEqual(policies["ref"], policies["join_ref"])
        self.assertFalse(commands["payload"]["config"]["private"])
        self.assertEqual(commands["payload"]["config"]["postgres_changes"], [
            {"event": "INSERT", "schema": "public", "table": "commands", "filter": "device_id=eq." + DEVICE},
        ])
        self.assertTrue(policies["payload"]["config"]["private"])
        self.assertEqual(policies["topic"], "realtime:ogk-policy-" + CHILD)
        self.assertEqual(policies["payload"]["config"]["postgres_changes"], [])

    def test_connected_waits_for_postgres_subscription_ack(self):
        client, wake = self.client()
        frames = [realtime_join(), realtime_system(), realtime_insert()]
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
        frames = [realtime_join(), realtime_system(status="error")]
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

    def test_policy_broadcast_wakes_only_for_the_acknowledged_private_topic(self):
        client, wake = self.client()
        frames = [realtime_join(), realtime_system(), policy_broadcast(), policy_join(),
                  policy_broadcast(topic="realtime:ogk-policy-" + str(uuid.uuid4())), policy_broadcast(event="other"),
                  policy_broadcast(), policy_topic("phx_close", {}), policy_broadcast()]
        socket = Mock()
        socket.recv.side_effect = [*(json.dumps(frame) for frame in frames), ""]
        socket.close.side_effect = client.stopped.set
        with patch.object(client, "_connect", return_value=socket):
            client._run()
        self.assertEqual(wake.set.call_count, 3)

    def test_old_backend_keeps_command_wakeups_when_policy_join_is_rejected(self):
        client, wake = self.client()
        commands_only = Mock()
        commands_only.recv.side_effect = [json.dumps(frame) for frame in
                                          (policy_join(status="error"), realtime_join(), realtime_system(),
                                           policy_broadcast(), realtime_insert())] + [""]
        commands_only.close.side_effect = client.stopped.set
        with patch.object(client, "_connect", return_value=commands_only) as connect:
            client._run()
        connect.assert_called_once_with()
        self.assertEqual(wake.set.call_count, 2)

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
