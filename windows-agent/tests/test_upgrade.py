"""In-place upgrade data/rollback regressions without host SCM, account or DNS changes."""

from contextlib import ExitStack
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from unittest.mock import Mock
import json
import threading

from ogk_agent.cache import Cache
from ogk_agent import upgrade

TEST_TEMP = Path(__file__).resolve().parent.parent / ".tmp"
TEST_TEMP.mkdir(exist_ok=True)


class UpgradeSafetyTests(TestCase):
    def fixture(self, parent):
        root, data, payload = parent / "program", parent / "data", parent / "payload"
        for directory in (root, data, payload):
            directory.mkdir()
        (root / "OpenGuardKidsAdmin.exe").write_bytes(b"old-admin")
        (root / "OpenGuardKidsService.exe").write_bytes(b"old-service")
        (root / "frontend" / "assets").mkdir(parents=True)
        (root / "frontend" / "assets" / "old.js").write_bytes(b"old-child-ui")
        (payload / "OpenGuardKidsAdmin.exe").write_bytes(b"new-admin")
        (payload / "frontend" / "assets").mkdir(parents=True)
        (payload / "frontend" / "assets" / "new.js").write_bytes(b"new-child-ui")
        (data / "config.json").write_text("enrollment-must-remain-byte-identical")
        (data / "cache-key.dpapi").write_bytes(b"unchanged-dpapi-blob")
        with closing(Cache(data / "cache.sqlite3", b"x" * 32)) as cache:
            cache.set_many({"credentials": {"device_id": "fixture-device"}, "counter": {"used_seconds": 123}, "policy_version": 7})
            cache.enqueue_request({"kind": "time", "minutes": 15})
        return root, data, payload

    def guard(self, stack, root, data, payload):
        def secure(path):
            path.mkdir(parents=True, exist_ok=True)
        stack.enter_context(patch("ogk_agent.upgrade.installation_target", return_value=root.resolve()))
        stack.enter_context(patch("ogk_agent.upgrade.safe_data_dir", return_value=data))
        stack.enter_context(patch("ogk_agent.upgrade.secure_directory", side_effect=secure))
        stack.enter_context(patch("ogk_agent.upgrade.installation_dir", return_value=payload))
        stack.enter_context(patch("ogk_agent.upgrade.service_running", return_value=True))
        stack.enter_context(patch("ogk_agent.upgrade.validate_service_owner"))
        stack.enter_context(patch("ogk_agent.upgrade.set_service_start_type", return_value=2))
        stack.enter_context(patch("ogk_agent.upgrade.set_tray_task_enabled", return_value=True))
        stack.enter_context(patch("ogk_agent.upgrade.stop_installed_trays", return_value=True))
        stack.enter_context(patch("ogk_agent.upgrade.Config.read", return_value=Mock(child_sid="fixture-sid")))
        stack.enter_context(patch("ogk_agent.upgrade.has_verified_child_tray", return_value=True))
        stack.enter_context(patch("ogk_agent.upgrade.stop_service"))
        stack.enter_context(patch("ogk_agent.upgrade.stop_browser_hosts"))
        stack.enter_context(patch("ogk_agent.upgrade.legacy_browser_host_value", return_value=None))
        network = stack.enter_context(patch("ogk_agent.upgrade.DNSAdapters"))
        network.return_value.capture_managed_state.return_value = [{"InterfaceGuid": "fixture", "InterfaceIndex": 13}]
        network.return_value.restore.return_value = {"safe_to_remove_agent": True, "had_snapshot": True}
        network.return_value.installation_conflicts.return_value = []
        return network

    def test_prepare_preserves_enrollment_counter_outbox_and_protects_previous_ui_backup(self):
        with TemporaryDirectory(dir=TEST_TEMP) as name, ExitStack() as stack:
            root, data, payload = self.fixture(Path(name))
            network = self.guard(stack, root, data, payload)
            before = upgrade.state_fingerprint(data)
            result = upgrade.upgrade_prepare(root)
            self.assertTrue(result["protected_backup_ready"])
            self.assertEqual(upgrade.state_fingerprint(data), before)
            backup = data / upgrade.BACKUP_NAME
            self.assertEqual((backup / "program/frontend/assets/old.js").read_bytes(), b"old-child-ui")
            self.assertFalse((root / "frontend").exists())
            self.assertEqual(upgrade.state_fingerprint(backup / "data"), before)
            state = json.loads((backup / "state.json").read_text())
            self.assertEqual(state["phase"], "prepared")
            self.assertTrue(state["was_running"] and state["had_gui"] and state["had_child_tray"])
            network.return_value.restore.assert_called_once_with(verify_unmanaged_loopback=True)

    def test_upgrade_stops_service_watchdog_before_stopping_tray(self):
        with TemporaryDirectory(dir=TEST_TEMP) as name, ExitStack() as stack:
            root, data, payload = self.fixture(Path(name))
            self.guard(stack, root, data, payload)
            stopped = []
            upgrade.stop_service.side_effect = lambda: stopped.append("service")
            upgrade.stop_installed_trays.side_effect = lambda _root: stopped.append("tray") or True
            upgrade.upgrade_prepare(root)
            self.assertEqual(stopped, ["service", "tray"])

    def test_rollback_restores_program_and_durable_state_without_enrollment_network_call(self):
        with TemporaryDirectory(dir=TEST_TEMP) as name, ExitStack() as stack:
            root, data, payload = self.fixture(Path(name))
            self.guard(stack, root, data, payload)
            before = upgrade.state_fingerprint(data)
            upgrade.upgrade_prepare(root)
            (root / "OpenGuardKidsAdmin.exe").write_bytes(b"new-admin")
            (root / "frontend/assets").mkdir(parents=True)
            (root / "frontend/assets/new.js").write_bytes(b"new-child-ui")
            (data / "config.json").write_text("partial-failed-replacement")
            resume = stack.enter_context(patch("ogk_agent.upgrade.resume", return_value={"paired": True}))
            result = upgrade.upgrade_rollback(root)
            self.assertTrue(result["rollback_completed"])
            self.assertEqual((root / "OpenGuardKidsAdmin.exe").read_bytes(), b"old-admin")
            self.assertEqual((root / "frontend/assets/old.js").read_bytes(), b"old-child-ui")
            self.assertFalse((root / "frontend/assets/new.js").exists())
            self.assertEqual(upgrade.state_fingerprint(data), before)
            self.assertFalse((data / upgrade.BACKUP_NAME).exists())
            resume.assert_called_once()
            self.assertEqual(upgrade.upgrade_rollback(root), {"rollback_needed": False})
            resume.assert_called_once()

    def test_rollback_restarts_unpaired_service_that_was_running_before_upgrade(self):
        with TemporaryDirectory(dir=TEST_TEMP) as name, ExitStack() as stack:
            directory = Path(name)
            register = stack.enter_context(patch("ogk_agent.upgrade.register_service"))
            start_type = stack.enter_context(patch("ogk_agent.upgrade.set_service_start_type"))
            start = stack.enter_context(patch("ogk_agent.upgrade.start_service"))
            ready = stack.enter_context(patch("ogk_agent.upgrade.await_service_ready", return_value={
                "management_state": "pending_enrollment", "dns": {"state": "checking"},
            }))
            previous = {"was_running": True, "service_start_type": 2}
            result = upgrade.resume(directory, directory, previous, pending_dns_via_service=False)
            self.assertTrue(result["service_resumed"])
            self.assertFalse(result["paired"])
            self.assertFalse(result["dns_system_verified"])
            register.assert_called_once_with(directory)
            start_type.assert_called_once_with(2)
            start.assert_called_once_with()
            ready.assert_called_once_with("OpenGuardKids", paired=False, verify_dns=False)

    def test_rollback_preserves_unpaired_service_that_was_stopped_or_disabled(self):
        with TemporaryDirectory(dir=TEST_TEMP) as name, ExitStack() as stack:
            directory = Path(name)
            stack.enter_context(patch("ogk_agent.upgrade.register_service"))
            stack.enter_context(patch("ogk_agent.upgrade.set_service_start_type"))
            start = stack.enter_context(patch("ogk_agent.upgrade.start_service"))
            for previous in ({"was_running": False, "service_start_type": 2},
                             {"was_running": True, "service_start_type": 4}):
                result = upgrade.resume(directory, directory, previous, pending_dns_via_service=False)
                self.assertFalse(result["service_resumed"])
            start.assert_not_called()

    def test_retry_prepared_journal_without_starting_old_service_or_rewinding_live_cache(self):
        with TemporaryDirectory(dir=TEST_TEMP) as name, ExitStack() as stack:
            root, data, payload = self.fixture(Path(name))
            network = self.guard(stack, root, data, payload)
            stack.enter_context(patch("ogk_agent.upgrade.start_service", side_effect=AssertionError("Never start old Service during retry")))
            rollback_impl = upgrade.upgrade_rollback
            rollback = stack.enter_context(patch("ogk_agent.upgrade.upgrade_rollback", side_effect=AssertionError("Do not require old rollback")))
            upgrade.upgrade_prepare(root)
            backup = data / upgrade.BACKUP_NAME
            original = upgrade.state_fingerprint(backup / "data")
            with closing(Cache(data / "cache.sqlite3", b"x" * 32)) as cache:
                cache.set_many({"counter": {"used_seconds": 411}, "admin_protection": {"paused": True}})
                cache.enqueue_request({"kind": "time", "minutes": 10})
            latest = upgrade.state_fingerprint(data)
            self.assertNotEqual(latest, original)
            (payload / "frontend/assets/retry.js").write_bytes(b"retry-child-ui")
            result = upgrade.upgrade_prepare(root)
            self.assertTrue(result["existing_recovery_reused"])
            rollback.assert_not_called()
            self.assertEqual(upgrade.state_fingerprint(data), latest)
            self.assertEqual(upgrade.state_fingerprint(backup / "data"), original)
            state = json.loads((backup / "state.json").read_text())
            self.assertEqual(state["fingerprint"], latest)
            self.assertEqual(state["backup_fingerprint"], original)
            self.assertEqual(state["service_start_type"], 2)
            self.assertTrue(state["had_child_tray"] and state["task_enabled"])
            self.assertIn(str(Path("frontend/assets/retry.js")), state["new_payload_files"])
            self.assertEqual(network.return_value.restore.call_count, 2)

            stack.enter_context(patch("ogk_agent.upgrade.resume", return_value={"paired": True, "management_state": "admin_paused"}))
            rollback_impl(root)
            self.assertEqual(upgrade.state_fingerprint(data), latest)

    def test_failed_dns_restore_keeps_credentials_and_aborts_before_binary_backup_or_replacement(self):
        with TemporaryDirectory(dir=TEST_TEMP) as name, ExitStack() as stack:
            root, data, payload = self.fixture(Path(name))
            network = self.guard(stack, root, data, payload)
            network.return_value.restore.side_effect = OSError("fixture rollback failure")
            before = upgrade.state_fingerprint(data)
            with self.assertRaisesRegex(OSError, "DNS"):
                upgrade.upgrade_prepare(root)
            self.assertEqual(upgrade.state_fingerprint(data), before)
            self.assertTrue((root / "frontend/assets/old.js").exists())
            self.assertFalse((data / upgrade.BACKUP_NAME / "program").exists())

    def test_corrupt_cache_is_not_replaced_or_reinitialized(self):
        with TemporaryDirectory(dir=TEST_TEMP) as name, ExitStack() as stack:
            root, data, payload = self.fixture(Path(name))
            self.guard(stack, root, data, payload)
            (data / "cache.sqlite3").write_bytes(b"not-a-sqlite-database")
            with self.assertRaises(OSError):
                upgrade.upgrade_prepare(root)
            self.assertEqual((data / "cache.sqlite3").read_bytes(), b"not-a-sqlite-database")
            self.assertEqual((root / "OpenGuardKidsAdmin.exe").read_bytes(), b"old-admin")

    def test_commit_preserves_durable_state_and_removes_only_own_backup_after_resume(self):
        with TemporaryDirectory(dir=TEST_TEMP) as name, ExitStack() as stack:
            root, data, payload = self.fixture(Path(name))
            self.guard(stack, root, data, payload)
            before = upgrade.state_fingerprint(data)
            upgrade.upgrade_prepare(root)
            stack.enter_context(patch("ogk_agent.upgrade.require_admin"))
            stack.enter_context(patch("ogk_agent.installation.protected_installation", return_value=root.resolve()))
            stack.enter_context(patch("ogk_agent.upgrade.CacheGuard"))
            resume = stack.enter_context(patch("ogk_agent.upgrade.resume", return_value={"paired": True, "cloud_online_observed": False, "pending_standard_user_logon": True}))
            result = upgrade.upgrade_commit()
            self.assertTrue(result["enrollment_and_cache_preserved"])
            self.assertFalse(result["cloud_online_observed"])
            self.assertEqual(upgrade.state_fingerprint(data), before)
            self.assertFalse((data / upgrade.BACKUP_NAME).exists())
            self.assertIs(resume.call_args.kwargs["activate"], True)

    def test_failed_dns_verification_rolls_back_only_the_authorized_reactivation(self):
        with TemporaryDirectory(dir=TEST_TEMP) as name, ExitStack() as stack:
            root, data, payload = self.fixture(Path(name))
            self.guard(stack, root, data, payload)
            previous_pause = {"paused": True, "reason": "exit", "actor_sid": "fixture"}
            def local_cache(_directory):
                return closing(Cache(data / "cache.sqlite3", b"x" * 32))
            with local_cache(data) as cache:
                cache.set("admin_protection", previous_pause)
            upgrade.upgrade_prepare(root)
            stack.enter_context(patch("ogk_agent.upgrade.require_admin"))
            stack.enter_context(patch("ogk_agent.installation.protected_installation", return_value=root.resolve()))
            stack.enter_context(patch("ogk_agent.upgrade.CacheGuard", side_effect=local_cache))
            resume = stack.enter_context(patch("ogk_agent.upgrade.resume"))
            resume.side_effect = upgrade.UpgradeFailure("SERVICE_DNS_NOT_READY", "test")
            with self.assertRaises(upgrade.InstallationError):
                upgrade.upgrade_commit()
            with local_cache(data) as cache:
                self.assertFalse(cache.get("admin_protection")["paused"])
                self.assertEqual(cache.get("credentials"), {"device_id": "fixture-device"})
            resume.side_effect = None
            resume.return_value = {"paired": True, "service_resumed": True, "management_state": "admin_paused"}
            upgrade.upgrade_rollback(root)
            with local_cache(data) as cache:
                self.assertEqual(cache.get("admin_protection"), previous_pause)
                self.assertEqual(cache.get("counter"), {"used_seconds": 123})
            self.assertFalse((data / upgrade.BACKUP_NAME).exists())

    def test_interrupted_install_retries_dns_holds_without_discarding_rollback_baseline(self):
        with TemporaryDirectory(dir=TEST_TEMP) as name, ExitStack() as stack:
            root, data, payload = self.fixture(Path(name))
            network = self.guard(stack, root, data, payload).return_value
            stack.enter_context(patch("ogk_agent.upgrade.require_admin"))
            stack.enter_context(patch("ogk_agent.installation.protected_installation", return_value=root.resolve()))
            stack.enter_context(patch("ogk_agent.upgrade.CacheGuard"))
            upgrade.upgrade_prepare(root)
            journal = data / upgrade.BACKUP_NAME / "state.json"
            original = [["00000000-0000-0000-0000-000000000001", 23]]
            network.installation_conflicts.return_value = original

            def check_journal():
                state = json.loads(journal.read_text(encoding="utf-8"))
                self.assertEqual(state["phase"], "prepared")
                self.assertEqual(state["installation_dns_conflicts"], original)

            network.rearm_for_installation.side_effect = check_journal
            failure = upgrade.UpgradeFailure("SERVICE_DNS_NOT_READY", "fixture")
            resume = stack.enter_context(patch("ogk_agent.upgrade.resume", side_effect=failure))
            with self.assertRaises(upgrade.InstallationError):
                upgrade.upgrade_commit()
            self.assertTrue(upgrade.upgrade_prepare(root)["existing_recovery_reused"])
            network.installation_conflicts.return_value = [["00000000-0000-0000-0000-000000000002", 23]]
            with self.assertRaises(upgrade.InstallationError):
                upgrade.upgrade_commit()
            self.assertEqual(network.rearm_for_installation.call_count, 2)
            network.restore_installation_conflicts.assert_not_called()

            # Refuse to release recovery or resume old SCM while its DNS
            # snapshot is unresolved. The same journal can be retried safely.
            network.restore.return_value = {"safe_to_remove_agent": False}
            with self.assertRaises(upgrade.InstallationError):
                upgrade.upgrade_rollback(root)
            self.assertEqual(resume.call_count, 2)
            check_journal()
            network.restore_installation_conflicts.assert_not_called()

            network.restore.return_value = {"safe_to_remove_agent": True}

            def verify_restore_preceded_resume(*_, **__):
                network.restore_installation_conflicts.assert_called_once_with(original)
                return {"service_resumed": True}

            resume.side_effect = verify_restore_preceded_resume
            self.assertTrue(upgrade.upgrade_rollback(root)["rollback_completed"])
            self.assertFalse(journal.exists())

    def test_pending_dns_requires_trusted_runtime_readiness_and_uses_shared_shutdown_lock(self):
        from ogk_agent.upgrade_dns import PENDING_NAME, resume_once, save_pending
        with TemporaryDirectory(dir=TEST_TEMP) as name:
            data = Path(name)
            save_pending(data, [{"InterfaceGuid": "fixture-guid", "InterfaceIndex": 13}])
            runtime = Mock()
            runtime.adapters._lock = threading.RLock()
            runtime.stopped = threading.Event()
            runtime.dns_management_allowed.return_value = False
            self.assertFalse(resume_once(runtime, data))
            runtime.adapters.resume_managed_state.assert_not_called()
            self.assertTrue((data / PENDING_NAME).exists())
            runtime.dns_management_allowed.return_value = True
            runtime.stopped.set()
            self.assertFalse(resume_once(runtime, data))
            runtime.adapters.resume_managed_state.assert_not_called()
            runtime.stopped.clear()
            self.assertTrue(resume_once(runtime, data))
            runtime.adapters.resume_managed_state.assert_called_once_with([{"InterfaceGuid": "fixture-guid", "InterfaceIndex": 13}])
            self.assertFalse((data / PENDING_NAME).exists())

    def test_resume_does_not_accept_started_service_without_any_valid_status(self):
        with TemporaryDirectory(dir=TEST_TEMP) as name, ExitStack() as stack:
            directory = Path(name)
            (directory / "config.json").write_text("fixture")
            stack.enter_context(patch("ogk_agent.upgrade.Config.read", return_value=Mock(child_sid="fixture-sid", ipc_name="fixture")))
            for method in ("register_service", "set_service_start_type", "permit_child_start", "mark_child_sid", "set_tray_task_enabled", "start_service"):
                stack.enter_context(patch("ogk_agent.upgrade." + method))
            stack.enter_context(patch("ogk_agent.upgrade.tray_task", return_value={"launch_requested": True, "pending_standard_user_logon": False}))
            stack.enter_context(patch("ogk_agent.upgrade.service_running", return_value=True))
            stack.enter_context(patch("ogk_agent.upgrade.time.monotonic", side_effect=[0, upgrade.SERVICE_READY_SECONDS + 1]))
            with self.assertRaisesRegex(upgrade.UpgradeFailure, "valid authenticated status") as caught:
                upgrade.resume(directory, directory, {"was_running": True, "had_gui": True, "had_child_tray": True, "task_enabled": True, "dns_state": [], "service_start_type": 2})
            self.assertEqual(caught.exception.code, "SERVICE_IPC_TIMEOUT")

    def test_resume_accepts_real_local_readiness_offline_but_refuses_crashed_scm(self):
        with TemporaryDirectory(dir=TEST_TEMP) as name, ExitStack() as stack:
            directory = Path(name)
            (directory / "config.json").write_text("fixture")
            stack.enter_context(patch("ogk_agent.upgrade.Config.read", return_value=Mock(child_sid="fixture-sid", ipc_name="fixture")))
            for method in ("register_service", "set_service_start_type", "permit_child_start", "mark_child_sid", "set_tray_task_enabled", "start_service"):
                stack.enter_context(patch("ogk_agent.upgrade." + method))
            stack.enter_context(patch("ogk_agent.upgrade.tray_task", return_value={"launch_requested": True, "pending_standard_user_logon": False}))
            scm = stack.enter_context(patch("ogk_agent.upgrade.service_running", return_value=True))
            stack.enter_context(patch("ogk_agent.ipc.request", return_value={"device_id": "same-fixture-device", "management_active": True, "online": False}))
            state = {"was_running": True, "had_gui": True, "had_child_tray": True, "task_enabled": True, "dns_state": [], "service_start_type": 2}
            result = upgrade.resume(directory, directory, state)
            self.assertTrue(result["management_active"])
            self.assertFalse(result["cloud_online_observed"])
            scm.return_value = False
            with patch("ogk_agent.upgrade.time.monotonic", side_effect=[0, upgrade.SERVICE_READY_SECONDS + 1]), self.assertRaisesRegex(upgrade.UpgradeFailure, "remain running") as caught:
                upgrade.resume(directory, directory, state)
            self.assertEqual(caught.exception.code, "SERVICE_NOT_RUNNING")

    def test_paused_service_is_ready_for_both_upgrade_and_rollback_without_launching_tray(self):
        with TemporaryDirectory(dir=TEST_TEMP) as name, ExitStack() as stack:
            directory = Path(name)
            (directory / "config.json").write_text("fixture")
            stack.enter_context(patch("ogk_agent.upgrade.Config.read", return_value=Mock(child_sid="fixture-sid", ipc_name="fixture")))
            for method in ("register_service", "set_service_start_type", "permit_child_start", "mark_child_sid", "set_tray_task_enabled", "start_service"):
                stack.enter_context(patch("ogk_agent.upgrade." + method))
            tray = stack.enter_context(patch("ogk_agent.upgrade.tray_task"))
            stack.enter_context(patch("ogk_agent.upgrade.service_running", return_value=True))
            stack.enter_context(patch("ogk_agent.ipc.request", return_value={"device_id": "existing", "management_active": False,
                                      "management_state": "admin_paused", "online": True, "dns": {"requested": True, "state": "suspended"}}))
            state = {"was_running": True, "had_child_tray": True, "task_enabled": True, "dns_state": [], "service_start_type": 2}
            for pending_dns_via_service in (True, False):
                with self.subTest(pending_dns_via_service=pending_dns_via_service):
                    result = upgrade.resume(directory, directory, state, pending_dns_via_service=pending_dns_via_service)
                    self.assertTrue(result["service_resumed"])
                    self.assertFalse(result["management_active"])
                    self.assertEqual(result["management_state"], "admin_paused")
                    self.assertTrue(result["tray_deferred"])
            self.assertTrue(all(call.kwargs["launch"] is False for call in tray.call_args_list))

    def test_dns_readiness_uses_proxy_and_system_path_without_tray_or_cloud(self):
        status = {"device_id": None, "management_state": "pending_enrollment", "management_active": False, "online": False,
                  "dns": {"stage": "windows_resolver", "state": "bypassed", "listener_ready": True, "route": "configured",
                          "system_path_verified": False, "reason": "not_observed"}}
        with (patch("ogk_agent.upgrade.service_running", return_value=True), patch("ogk_agent.ipc.request", return_value=status) as ipc,
              patch("ogk_agent.upgrade.time.sleep")):
            with (patch("ogk_agent.upgrade.time.monotonic", side_effect=[0, 1, 1, upgrade.SERVICE_DNS_READY_SECONDS + 2]),
                  self.assertRaises(upgrade.UpgradeFailure) as error):
                upgrade.await_service_ready("OpenGuardKids", paired=False, verify_dns=True)
            self.assertEqual(error.exception.code, "SERVICE_DNS_NOT_READY")
            self.assertEqual(error.exception.dns_status, status["dns"])
            status["dns"]["system_path_verified"] = True
            status["dns"]["state"] = "forwarding"
            self.assertEqual(upgrade.await_service_ready("OpenGuardKids", paired=False, verify_dns=True), status)
            self.assertEqual(ipc.call_count, 2)

    def test_slow_system_dns_readiness_has_its_own_deadline_after_authenticated_ipc(self):
        status = {"device_id": "fixture-device", "management_active": False, "online": False}
        binding = {**status, "dns": {"stage": "binding", "state": "checking", "listener_ready": False}}
        configured = {**status, "dns": {"stage": "windows_resolver", "state": "checking", "listener_ready": True,
                                       "route": "configured", "system_path_verified": False}}
        ready = {**status, "dns": {**configured["dns"], "stage": "ready", "state": "forwarding",
                                  "system_path_verified": True}}
        late_ipc = upgrade.SERVICE_READY_SECONDS - 1
        late_proof = late_ipc + upgrade.SERVICE_DNS_READY_SECONDS - 1
        with (patch("ogk_agent.upgrade.service_running", return_value=True),
              patch("ogk_agent.ipc.request", side_effect=[OSError("pipe race"), binding, configured, ready]) as ipc,
              patch("ogk_agent.upgrade.time.monotonic", side_effect=[0, 1, late_ipc, late_ipc, 30, late_proof]),
              patch("ogk_agent.upgrade.time.sleep")):
            self.assertEqual(upgrade.await_service_ready("fixture", verify_dns=True), ready)
        self.assertEqual(ipc.call_count, 4)

    def test_repeated_bypass_cannot_extend_dns_deadline(self):
        status = {"device_id": "fixture-device", "management_active": False,
                  "dns": {"stage": "binding", "state": "error", "error": "port_unavailable", "listener_ready": False,
                          "bind": {"family": "IPv4", "protocol": "UDP", "code": 10013}}}
        last_attempt = upgrade.SERVICE_DNS_READY_SECONDS - 1
        with (patch("ogk_agent.upgrade.service_running", return_value=True),
              patch("ogk_agent.ipc.request", return_value=status) as ipc,
              patch("ogk_agent.upgrade.time.monotonic", side_effect=[0, 1, 1, last_attempt, upgrade.SERVICE_DNS_READY_SECONDS + 2]),
              patch("ogk_agent.upgrade.time.sleep"), self.assertRaises(upgrade.UpgradeFailure) as error):
            upgrade.await_service_ready("fixture", verify_dns=True)
        self.assertEqual(error.exception.code, "SERVICE_DNS_NOT_READY")
        self.assertEqual(error.exception.dns_status["bind"], status["dns"]["bind"])
        self.assertEqual(ipc.call_count, 2)

    def test_stopped_paired_viewer_or_unproven_legacy_tray_cannot_start_service_or_enable_task(self):
        with TemporaryDirectory(dir=TEST_TEMP) as name, ExitStack() as stack:
            directory = Path(name)
            (directory / "config.json").write_text("fixture")
            stack.enter_context(patch("ogk_agent.upgrade.Config.read", return_value=Mock(child_sid="fixture-sid", ipc_name="fixture")))
            for method in ("register_service", "permit_child_start", "mark_child_sid"):
                stack.enter_context(patch("ogk_agent.upgrade." + method))
            start_type = stack.enter_context(patch("ogk_agent.upgrade.set_service_start_type"))
            enabled = stack.enter_context(patch("ogk_agent.upgrade.set_tray_task_enabled"))
            start = stack.enter_context(patch("ogk_agent.upgrade.start_service"))
            task = stack.enter_context(patch("ogk_agent.upgrade.tray_task"))
            ipc = stack.enter_context(patch("ogk_agent.ipc.request"))
            for previous in ({"had_gui": True, "had_child_tray": False}, {"had_tray": True}):
                state = {"was_running": False, "task_enabled": False, "dns_state": [], "service_start_type": 2, **previous}
                result = upgrade.resume(directory, directory, state)
                self.assertFalse(result["service_resumed"])
                self.assertFalse(result["management_active"])
                self.assertFalse(result["tray_launch_requested"])
            start.assert_not_called()
            ipc.assert_not_called()
            self.assertTrue(all(call.args == (False,) for call in enabled.call_args_list))
            self.assertTrue(all(call.kwargs["launch"] is False for call in task.call_args_list))
            self.assertTrue(all(call.args == (2,) for call in start_type.call_args_list))

    def test_disabled_service_is_preserved_even_with_previous_child_or_running_flag(self):
        with TemporaryDirectory(dir=TEST_TEMP) as name, ExitStack() as stack:
            directory = Path(name)
            (directory / "config.json").write_text("fixture")
            stack.enter_context(patch("ogk_agent.upgrade.Config.read", return_value=Mock(child_sid="fixture-sid", ipc_name="fixture")))
            for method in ("register_service", "permit_child_start", "mark_child_sid"):
                stack.enter_context(patch("ogk_agent.upgrade." + method))
            start_type = stack.enter_context(patch("ogk_agent.upgrade.set_service_start_type"))
            enabled = stack.enter_context(patch("ogk_agent.upgrade.set_tray_task_enabled"))
            start = stack.enter_context(patch("ogk_agent.upgrade.start_service"))
            task = stack.enter_context(patch("ogk_agent.upgrade.tray_task"))
            ipc = stack.enter_context(patch("ogk_agent.ipc.request"))
            for had_child in (True, False):
                result = upgrade.resume(directory, directory, {"was_running": True, "had_gui": True, "had_child_tray": had_child,
                    "task_enabled": False, "dns_state": [], "service_start_type": 4})
                self.assertTrue(result["service_disabled_preserved"])
                self.assertFalse(result["service_resumed"])
                self.assertFalse(result["management_active"])
            start.assert_not_called()
            ipc.assert_not_called()
            self.assertTrue(all(call.args == (4,) for call in start_type.call_args_list))
            self.assertTrue(all(call.args == (False,) for call in enabled.call_args_list))
            self.assertTrue(all(call.kwargs["launch"] is False for call in task.call_args_list))
