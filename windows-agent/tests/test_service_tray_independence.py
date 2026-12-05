"""Lifecycle integration with isolated cache/policy; OS enforcement is mocked.

Never installs/starts a service, launches a worker/UAC or changes adapters.
"""

from base64 import b64encode
from contextlib import ExitStack
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch
import json
import os
import time
import uuid

from dnslib import DNSRecord, RCODE
from ogk_agent.dns import Resolver
from ogk_agent.ipc import PipePeer, PipeServer, authorize_message, request
from ogk_agent.runtime import AgentRuntime
from ogk_agent.session_worker import SessionWorker, active_child_session, lock_child_session, spawn_worker
from ogk_agent.windows import current_sid
import test_runtime_recovery as fixtures


class LifecycleTests(TestCase):
    setUp = fixtures.RuntimeRecoveryTests.setUp
    tearDown = fixtures.RuntimeRecoveryTests.tearDown
    reopen = fixtures.RuntimeRecoveryTests.reopen

    def scope(self, stack, session=7):
        stack.enter_context(patch("ogk_agent.runtime.active_child_session", return_value=session))
        stack.enter_context(patch("ogk_agent.runtime.exclusive_child_session", return_value=session is not None))
        stack.enter_context(patch.object(self.runtime.session_worker, "ensure"))
        stack.enter_context(patch.object(self.runtime.session_worker, "accepts", return_value=True))
        stack.enter_context(patch("ogk_agent.windows.validate_companion_process", return_value=True))
        stack.enter_context(patch("ogk_agent.tray_recovery.launch_child_tray", side_effect=AssertionError("Test must not start a Tray")))
        self.runtime.session_id = session
        self.runtime.last_pulse = time.monotonic()
        self.runtime.companion_pid = 42
        self.runtime._refresh_child_session()
        self.runtime.ipc({"op": "session-observation", "idle_seconds": 0, "locked": False, "foreground_pid": 678})

    def install_rules(self):
        envelope = fixtures.signed_policy(2)
        payload = json.loads(envelope["payload"])
        payload["document"]["web"]["rules"] = [{"hostname": "blocked.example.net", "enabled": True, "category": "unclassified"}]
        payload["document"]["apps"] = [{"id": "lab", "name": "Lab.exe", "allowed": False,
                                       "limitMinutes": 30, "scheduleEnabled": False}]
        envelope["payload"] = json.dumps(payload)
        envelope["signature"] = b64encode(fixtures.KEY.sign(envelope["payload"].encode())).decode()
        self.runtime._install_policy(envelope)

    def test_closed_child_window_with_visible_tray_offline_preserves_web_app_quota_and_policy(self):
        self.install_rules()
        self.runtime.counter.used_seconds = 120
        self.runtime.app_seconds = {"lab": 17}
        for tray_exit in ("window_closed",):
            with self.subTest(tray_exit=tray_exit), ExitStack() as stack:
                self.scope(stack)
                stack.enter_context(patch("ogk_agent.windows.validate_companion_process", return_value=True))
                restore = stack.enter_context(patch.object(self.runtime.adapters, "restore"))
                sample = stack.enter_context(patch.object(self.runtime.monitor, "sample", return_value=([], [])))
                policy_bytes = self.cache.get("policy_envelope")
                before = self.runtime.counter.used_seconds
                if tray_exit == "exit":
                    self.runtime.ipc({"op": "pulse", "icon_visible": False, "_ipc_sid": fixtures.SID,
                                      "_ipc_pid": 42, "locked": True, "idle_seconds": 999999})
                elif tray_exit != "window_closed":
                    self.runtime.last_pulse = 0
                    self.runtime.companion_pid = None
                self.assertFalse(self.runtime.online)
                self.runtime.counter.last_monotonic = time.monotonic() - 1
                self.runtime.tick()
                self.assertTrue(self.runtime.management_allowed())
                self.assertGreater(self.runtime.counter.used_seconds, before)
                self.assertEqual(self.runtime.app_seconds["lab"], 17)
                sample.assert_called_once()
                self.assertTrue(self.runtime._block_app(self.runtime.policy.document["apps"][0], {}))
                resolver = Resolver(self.runtime.dns_policy,
                                    ("127.0.0.1", 1), now=self.runtime.counter.trusted_now)
                with patch.object(resolver, "forward", side_effect=AssertionError("Blocked DNS must never forward")):
                    answer = DNSRecord.parse(resolver.resolve(DNSRecord.question("blocked.example.net").pack()))
                self.assertEqual(answer.header.rcode, RCODE.REFUSED)
                self.assertEqual(self.cache.get("policy_envelope"), policy_bytes)
                self.assertEqual(self.cache.get("counter")["used_seconds"], self.runtime.counter.used_seconds)
                self.assertFalse(self.runtime.stopped.is_set())
                restore.assert_not_called()

    def test_quota_expiry_reaches_service_worker_without_tray_enforcement(self):
        with ExitStack() as stack:
            self.scope(stack)
            stack.enter_context(patch.object(self.runtime.monitor, "sample", return_value=([], [])))
            self.runtime.counter.used_seconds = self.runtime.counter.effective_quota(self.runtime.counter.trusted_now())
            self.runtime.counter.grace_deadline = time.monotonic() - 1
            self.runtime.tick()
            response = self.runtime.ipc({"op": "session-observation", "idle_seconds": 0, "locked": False, "foreground_pid": 678})
            self.assertTrue(response["lock_required"])
            self.assertIn("quota", self.runtime.pending_locks)

    def test_tray_cannot_supply_session_measurements_or_forge_worker(self):
        with ExitStack() as stack:
            self.scope(stack)
            stack.enter_context(patch("ogk_agent.windows.validate_companion_process", return_value=True))
            before = self.runtime.session.copy()
            self.runtime.ipc({"op": "pulse", "icon_visible": False, "_ipc_sid": fixtures.SID, "_ipc_pid": 42,
                              "locked": True, "idle_seconds": 99999, "foreground_pid": 0})
            self.assertEqual(self.runtime.session, before)
        with patch.object(self.runtime.session_worker, "accepts", return_value=False), self.assertRaises(PermissionError):
            self.runtime.ipc({"op": "session-observation", "_ipc_sid": "S-1-5-18", "is_admin": True})

    def test_disconnect_preserves_quota_and_does_not_lock_admin_or_restore_dns(self):
        self.runtime.counter.used_seconds = 120
        self.runtime.desired_locked = True
        with patch("ogk_agent.runtime.active_child_session", return_value=None), patch.object(self.runtime.session_worker, "ensure") as worker, patch.object(self.runtime.adapters, "restore") as restore, patch.object(self.runtime.monitor, "sample") as sample:
            self.runtime._refresh_child_session()
            self.runtime.tick()
            self.assertEqual(self.runtime.counter.used_seconds, 120)
            self.assertEqual(self.runtime.management_state(), "child_session_inactive")
            self.assertFalse(self.runtime.management_allowed())
            worker.assert_called_once()
            sample.assert_not_called()
            restore.assert_not_called()

    def test_authorized_exit_is_durable_and_preserves_quota(self):
        self.runtime.counter.used_seconds = 193
        self.runtime.app_seconds = {"lab": 18}
        self.cache.set("counter", self.runtime.counter.snapshot())
        peer = PipePeer(42, "S-1-5-21-999", True)
        message = {"op": "protection-control", "action": "exit", "request_id": str(uuid.uuid4()),
                   "tray_pid": 77, "tray_created": 123.0, "_ipc_peer": peer}
        with (patch("ogk_agent.windows.process_identity", return_value=(peer.sid, True)),
              patch("ogk_agent.windows.process_is_elevated", return_value=True),
              patch("ogk_agent.windows.validate_exit_target", return_value=True),
              patch.object(self.runtime.adapters, "restore", return_value={"safe_to_remove_agent": True}) as restore,
              self.assertLogs("openguard", level="WARNING") as logged):
            response = self.runtime.ipc(message)
        restore.assert_called_once_with(preserve_ownership=False, verify_unmanaged_loopback=True)
        self.assertEqual(response["management_state"], "admin_paused")
        self.assertTrue(response["dns_restored"])
        self.assertIn("authorized OpenGuard Kids Exit", logged.output[0])
        self.reopen()
        with ExitStack() as stack:
            self.scope(stack)
            stack.enter_context(patch.object(self.runtime.monitor, "sample", return_value=([], [])))
            self.runtime.tick()
            self.assertEqual(self.runtime.counter.used_seconds, 193)
            self.assertFalse(self.runtime.management_allowed())
            self.assertFalse(self.runtime.dns_routing_required())

    def test_failed_durable_exit_never_changes_in_memory_authority(self):
        peer = PipePeer(42, "S-1-5-21-999", True)
        with (patch("ogk_agent.windows.process_identity", return_value=(peer.sid, True)),
              patch("ogk_agent.windows.process_is_elevated", return_value=True),
              patch("ogk_agent.windows.validate_exit_target", return_value=True),
              patch.object(self.cache, "set", side_effect=OSError), self.assertRaises(OSError)):
            self.runtime.ipc({"op": "protection-control", "action": "exit", "request_id": str(uuid.uuid4()),
                              "tray_pid": 77, "tray_created": 123.0, "_ipc_peer": peer})
        self.assertFalse(self.runtime.admin_protection["paused"])

    def test_client_admin_flags_and_filtered_tokens_cannot_pause(self):
        for authority in (None, {"elevated_admin": True}, PipePeer(42, fixtures.SID, False)):
            with self.subTest(authority=authority), self.assertRaises(PermissionError):
                self.runtime.ipc({"op": "protection-control", "action": "pause", "is_admin": True, "_ipc_peer": authority})
        for identity, elevated in (((fixtures.SID, False), True), ((fixtures.SID, True), False)):
            with patch("ogk_agent.windows.process_identity", return_value=identity), patch("ogk_agent.windows.process_is_elevated", return_value=elevated), self.assertRaises(PermissionError):
                self.runtime.ipc({"op": "protection-control", "action": "pause", "_ipc_peer": PipePeer(42, fixtures.SID, True)})
        self.assertIsNone(self.cache.get("admin_protection"))

    def test_other_active_session_affects_only_attribution_not_machine_filter(self):
        with ExitStack() as stack:
            self.scope(stack)
            stack.enter_context(patch("ogk_agent.runtime.exclusive_child_session", return_value=False))
            self.assertTrue(self.runtime.management_allowed())
            self.assertTrue(self.runtime.dns_management_allowed())
            with patch.object(self.runtime, "event") as event:
                self.runtime.dns_query("blocked.example.net", False, "matched", self.runtime.policy)
                event.assert_not_called()

    def test_machine_dns_forwards_when_child_disconnected_or_tray_missing(self):
        self.install_rules()
        with ExitStack() as stack:
            self.scope(stack, session=None)
            self.assertFalse(self.runtime.management_allowed())
            resolver = Resolver(self.runtime.dns_policy, ("127.0.0.1", 1), now=self.runtime.counter.trusted_now)
            with patch.object(resolver, "forward", side_effect=lambda query, *_: query.reply()) as forward:
                for session in (None, 7):
                    self.runtime.session_id = session
                    self.runtime.last_pulse = 0
                    self.assertFalse(self.runtime.management_allowed())
                    for name in ("blocked.example.net", "www.blocked.example.net"):
                        reply = DNSRecord.parse(resolver.resolve(DNSRecord.question(name).pack()))
                        self.assertEqual(reply.header.rcode, RCODE.NOERROR)
                self.assertEqual(forward.call_count, 4)

    def test_machine_dns_requires_system_resolver_proof_and_never_notifies_on_dns_refusal(self):
        self.install_rules()
        route = {"state": "configured"}
        proxy = Mock(probe_system_path=Mock(return_value=False))
        with (patch("ogk_agent.runtime.browser_doh_risk", return_value={}), patch("ogk_agent.runtime.flush_dns") as flush,
              patch.object(self.runtime.stopped, "wait", return_value=False),
              patch("ogk_agent.runtime.DNSProxy", return_value=proxy),
              patch.object(self.runtime.adapters, "reconcile", return_value=route) as reconcile,
              patch.object(self.runtime.adapters, "original_resolvers", return_value=("192.0.2.1",)),
              patch.object(self.runtime.adapters, "restore", return_value={"safe_to_remove_agent": True}) as restore):
            self.assertNotEqual(self.runtime.protection_status()["state"], "active")
            self.runtime._maintain_dns()
            self.assertEqual(self.runtime.protection_status()["state"], "bypassed")
            self.assertEqual(self.runtime.protection_status()["stage"], "windows_resolver")
            self.assertEqual(self.runtime.protection_status()["reason"], "not_observed")
            self.assertEqual(proxy.probe_system_path.call_count, 3)
            restore.assert_called_once_with(preserve_ownership=True)
            flush.assert_not_called()
            proxy.probe_system_path.return_value = True
            self.runtime._maintain_dns()
            self.assertEqual(self.runtime.protection_status()["state"], "forwarding")
            self.assertEqual(self.runtime.protection_status()["stage"], "ready")
            flush.assert_called_once()
            with self.assertLogs("openguard", level="WARNING") as record:
                for _ in range(65):
                    self.runtime.dns_query("blocked.example.net", False, "fixture", self.runtime.policy)
            self.assertEqual(len(record.output), 1)
            self.assertFalse(self.runtime.notices)
            self.assertFalse(self.runtime.notice_history)
            self.assertFalse(self.runtime.management_allowed())
            reconcile.return_value = {"state": "bypassed"}
            self.runtime._maintain_dns()
            self.assertEqual(self.runtime.protection_status()["state"], "bypassed")
            self.runtime.admin_protection = {"paused": True}
            self.runtime._maintain_dns()
            self.assertFalse(self.runtime.dns_management_allowed())
            self.assertEqual(self.runtime.protection_status()["state"], "suspended")
            self.assertEqual(restore.call_count, 2)
            restore.assert_called_with(preserve_ownership=False, verify_unmanaged_loopback=True)
            proxy.close.assert_called_once()

    def test_dns_refusal_explains_rule_in_child_ui_without_toast_spam(self):
        self.install_rules()
        with ExitStack() as stack:
            self.scope(stack)
            stack.enter_context(self.assertLogs("openguard", level="WARNING"))
            for _ in range(65):
                self.runtime.dns_query("blocked.example.net", False, "Theo quy tắc website", self.runtime.policy)
            self.assertFalse(self.runtime.notices)
            self.assertEqual(len(self.runtime.notice_history), 1)
            notice = self.runtime.notice_history[0]
            self.assertEqual(notice["blocked_domain"], "example.net")
            self.assertIn("Theo quy tắc website", notice["message"])
            self.assertIn("Người đặt quy tắc", notice["message"])

    def test_uncategorized_refusal_reaches_child_status_with_reason_and_actor(self):
        self.runtime._install_policy(fixtures.signed_policy(2, web={
            "blockedCategories": ["unclassified"],
            "classification": [{"hostname": "school.example.org", "category": "education"}],
        }))
        resolver = Resolver(self.runtime.dns_policy, ("127.0.0.1", 1), self.runtime.dns_query)
        with ExitStack() as stack:
            self.scope(stack)
            stack.enter_context(self.assertLogs("openguard", level="WARNING"))
            for tcp in (False, True):
                reply = DNSRecord.parse(resolver.resolve(DNSRecord.question("www.example.net").pack(), tcp=tcp))
                self.assertEqual(reply.header.rcode, RCODE.REFUSED)
            entries = self.runtime.ipc({"op": "status"})["notice_history"]
            notices = [entry for entry in entries if entry.get("blocked_domain") == "example.net"]
            self.assertEqual(len(notices), 1)
            self.assertIn("Website chưa được phân loại", notices[0]["message"])
            self.assertIn("Phụ huynh kiểm thử", notices[0]["message"])

    def test_service_recovers_when_windows_needs_time_to_accept_adapter_dns(self):
        proxy = Mock(probe_system_path=Mock(side_effect=[False, True]))
        with (patch.object(self.runtime.stopped, "wait", return_value=False),
              patch("ogk_agent.runtime.DNSProxy", return_value=proxy),
              patch("ogk_agent.runtime.browser_doh_risk", return_value={}),
              patch.object(self.runtime.adapters, "original_resolvers", return_value=("192.0.2.1",)),
              patch.object(self.runtime.adapters, "reconcile", return_value={"state": "configured"}) as reconcile,
              patch.object(self.runtime.adapters, "restore") as restore):
            self.runtime._maintain_dns()
        reconcile.assert_called_once_with(port=53)
        self.assertEqual(proxy.probe_system_path.call_count, 2)
        self.assertTrue(self.runtime.protection_status()["system_path_verified"])
        restore.assert_not_called()

    def test_unpaired_service_verifies_system_dns_without_filtering_or_child_controls(self):
        runtime = AgentRuntime(self.config, self.cache, None, self.runtime.data_dir, pre_enrollment=True)
        proxy = Mock(probe_system_path=Mock(return_value=True))
        with (patch("ogk_agent.runtime.DNSProxy", return_value=proxy),
              patch("ogk_agent.runtime.browser_doh_risk", return_value={}),
              patch.object(runtime.adapters, "original_resolvers", return_value=("192.0.2.1",)),
              patch.object(runtime.adapters, "reconcile", return_value={"state": "configured"})):
            runtime._maintain_dns()
        status = runtime.ipc({"op": "status"})
        self.assertIsNone(status["device_id"])
        self.assertEqual(status["management_state"], "pending_enrollment")
        self.assertTrue(status["dns"]["system_path_verified"])
        self.assertEqual(status["dns"]["state"], "forwarding")
        self.assertFalse(runtime.dns_management_allowed())
        self.assertFalse(runtime.management_allowed())


class WorkerAndAuthorityTests(TestCase):
    def test_wts_selection_excludes_disconnected_admin_and_ambiguous_sessions(self):
        import win32security
        import win32ts
        token = Mock()
        child = win32security.ConvertStringSidToSid(fixtures.SID)
        admin = win32security.ConvertStringSidToSid("S-1-5-32-544")
        sessions = [{"SessionId": 7, "State": win32ts.WTSActive}]
        with patch("win32ts.WTSEnumerateSessions", return_value=sessions), patch("win32ts.WTSQueryUserToken", return_value=token) as query, patch("win32security.GetTokenInformation", side_effect=lambda _, kind: (child, 0) if kind == win32security.TokenUser else []) as info:
            self.assertEqual(active_child_session(fixtures.SID), 7)
            info.side_effect = lambda _, kind: (child, 0) if kind == win32security.TokenUser else [(admin, 16)]  # deny-only filtered admin
            self.assertIsNone(active_child_session(fixtures.SID))
            info.side_effect = lambda _, kind: (child, 0) if kind == win32security.TokenUser else []
            sessions.append({"SessionId": 8, "State": win32ts.WTSActive})
            self.assertIsNone(active_child_session(fixtures.SID))
            sessions[:] = [{"SessionId": 7, "State": win32ts.WTSDisconnected}]
            query.reset_mock()
            self.assertIsNone(active_child_session(fixtures.SID))
            query.assert_not_called()

    def test_worker_spawn_uses_system_token_target_session_and_restricted_process_acl(self):
        import win32con
        import win32security
        root = Path("C:/Program Files/OpenGuardKids")
        original, duplicate, process, thread = Mock(), Mock(), Mock(), Mock()
        with ExitStack() as stack:
            stack.enter_context(patch("ogk_agent.windows.current_sid", return_value="S-1-5-18"))
            stack.enter_context(patch("ogk_agent.session_worker.active_child_session", return_value=7))
            stack.enter_context(patch("ogk_agent.installation.protected_installation", return_value=root))
            stack.enter_context(patch("sys.frozen", True, create=True))
            stack.enter_context(patch("sys.executable", str(root / "OpenGuardKidsService.exe")))
            stack.enter_context(patch("win32security.OpenProcessToken", return_value=original))
            copy = stack.enter_context(patch("win32security.DuplicateTokenEx", return_value=duplicate))
            set_token = stack.enter_context(patch("win32security.SetTokenInformation"))
            create = stack.enter_context(patch("win32process.CreateProcessAsUser", return_value=(process, thread, 987, 123)))
            self.assertEqual(spawn_worker(7, fixtures.SID, "isolated"), (process, 987))
        copy.assert_called_once_with(original, win32security.SecurityImpersonation, win32con.TOKEN_ALL_ACCESS, win32security.TokenPrimary)
        set_token.assert_called_once_with(duplicate, win32security.TokenSessionId, 7)
        args = create.call_args.args
        self.assertIs(args[0], duplicate)
        self.assertFalse(args[5], "No inherited privileged handles")
        self.assertEqual(args[6], win32con.CREATE_NO_WINDOW)
        self.assertEqual(args[9].lpDesktop, "winsta0\\default")
        for attributes in args[3:5]:
            acl = attributes.SECURITY_DESCRIPTOR.GetSecurityDescriptorDacl()
            self.assertEqual({win32security.ConvertSidToStringSid(acl.GetAce(i)[2]) for i in range(acl.GetAceCount())}, {"S-1-5-18", "S-1-5-32-544"})
        original.Close.assert_called_once()
        duplicate.Close.assert_called_once()
        thread.Close.assert_called_once()

    def test_standard_user_service_acl_has_query_only(self):
        import win32con
        import win32security
        import win32service
        from ogk_agent.installation import permit_child_start
        with patch("ogk_agent.installation.require_admin"), patch("win32service.OpenSCManager"), patch("win32service.OpenService"), patch("win32service.CloseServiceHandle"), patch("win32service.SetServiceObjectSecurity") as set_acl:
            permit_child_start(fixtures.SID)
        acl = set_acl.call_args.args[2].GetSecurityDescriptorDacl()
        child_masks = [acl.GetAce(i)[1] for i in range(acl.GetAceCount()) if win32security.ConvertSidToStringSid(acl.GetAce(i)[2]) == fixtures.SID]
        self.assertEqual(child_masks, [win32service.SERVICE_QUERY_STATUS])
        forbidden = (win32service.SERVICE_STOP | win32service.SERVICE_PAUSE_CONTINUE | win32service.SERVICE_CHANGE_CONFIG
                     | win32con.WRITE_DAC | win32con.WRITE_OWNER | win32con.DELETE)
        self.assertFalse(child_masks[0] & forbidden)

    def test_worker_observation_requires_live_owned_pid_system_and_same_session(self):
        worker = SessionWorker(fixtures.SID, "isolated")
        worker.pid, worker.session_id = 987, 7
        with patch.object(worker, "alive", return_value=True) as alive, patch("win32ts.ProcessIdToSessionId", return_value=7), patch("ogk_agent.session_worker.active_child_session", return_value=7) as selected:
            self.assertTrue(worker.accepts(PipePeer(987, "S-1-5-18", True)))
            self.assertFalse(worker.accepts(PipePeer(42, "S-1-5-18", True)))
            self.assertFalse(worker.accepts(PipePeer(987, fixtures.SID, False)))
            selected.return_value = None
            self.assertFalse(worker.accepts(PipePeer(987, "S-1-5-18", True)))
            selected.return_value = 7
            alive.return_value = False
            self.assertFalse(worker.accepts(PipePeer(987, "S-1-5-18", True)))

    def test_standard_user_and_json_authority_rejected_at_pipe_boundary(self):
        for sid in ("S-1-5-21-123", "S-1-5-21-999"):
            message = {"op": "protection-control", "action": "pause", "is_admin": True, "_ipc_peer": {"elevated_admin": True}}
            with self.assertRaises(PermissionError):
                authorize_message(message, PipePeer(123, sid, False), "S-1-5-21-123")

    def test_worker_watchdog_uses_owned_handle_not_tray_pid(self):
        worker = SessionWorker("S-1-5-21-123", "isolated")
        handle = Mock()
        with patch("ogk_agent.session_worker.spawn_worker", return_value=(handle, 987)) as spawn, patch("win32event.WaitForSingleObject", return_value=258), patch("win32process.TerminateProcess") as terminate:
            worker.ensure(7, 100)
            worker.last_observation = 101
            worker.ensure(7, 102)
            spawn.assert_called_once()
            worker.ensure(7, 107)  # A stuck worker is replaced; Tray is irrelevant.
            self.assertEqual(spawn.call_count, 2)
            terminate.assert_called_once_with(handle, 0)
            worker.close()

    def test_spawn_refuses_non_system_before_creating_any_process(self):
        with patch("ogk_agent.windows.current_sid", return_value="S-1-5-21-123"), patch("win32process.CreateProcessAsUser") as create:
            with self.assertRaises(PermissionError):
                spawn_worker(7, "S-1-5-21-123", "isolated")
            create.assert_not_called()

    def test_lock_rechecks_session_and_never_targets_admin(self):
        with patch("ogk_agent.session_worker.worker_session_matches", return_value=False), patch("ctypes.windll.user32.LockWorkStation") as lock:
            with self.assertRaises(PermissionError):
                lock_child_session(7, "S-1-5-21-123")
            lock.assert_not_called()

    def test_legacy_pause_resume_controls_are_refused_even_for_elevated_admin(self):
        admin = PipePeer(91, "S-1-5-21-999", True)
        for action in ("pause", "resume", None):
            with self.subTest(action=action), self.assertRaises(PermissionError):
                authorize_message({"op": "protection-control", "action": action}, admin, fixtures.SID)

    def test_actual_restricted_windows_token_cannot_request_pause_or_exit_over_test_pipe(self):
        # Local ephemeral pipe + impersonated restricted token, no account/SCM changes.
        import win32api
        import win32con
        import win32security
        sid = current_sid()
        handler = Mock(return_value={"unexpected": True})
        server = PipeServer("OGK-lifecycle-test-" + uuid.uuid4().hex, sid, handler)
        server.start()
        token = restricted = None
        try:
            self.assertTrue(server.ready.wait(3), server.error)
            token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_ALL_ACCESS)
            restricted = win32security.CreateRestrictedToken(token, 1, [(win32security.ConvertStringSidToSid("S-1-5-32-544"), 0)], [], [])
            for action in ("pause", "exit"):
                self.assertTrue(server.ready.wait(3), server.error)
                server.ready.clear()  # Wait for the next listener, not the previous instance.
                win32security.ImpersonateLoggedOnUser(restricted)
                try:
                    result = request(server.name.rsplit("\\", 1)[-1], {"op": "protection-control", "action": action, "is_admin": True,
                        "_ipc_sid": "S-1-5-18", "_ipc_peer": {"elevated_admin": True}}, timeout_ms=3000)
                finally:
                    win32security.RevertToSelf()
                self.assertEqual(result["error"]["code"], "PermissionError")
            handler.assert_not_called()
        finally:
            if restricted is not None:
                restricted.Close()
            if token is not None:
                token.Close()
            server.close()
