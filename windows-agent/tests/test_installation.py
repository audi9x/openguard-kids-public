"""Installer guard regressions; no service, account, adapter or DNS modifications."""

from pathlib import Path
from base64 import b64encode
from datetime import datetime, timedelta, timezone
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
import json
import os
import threading

from ogk_agent.config import RELEASE_CA, default_data_dir, public_release
from ogk_agent.enrollment import companion_instance_guard, enroll_device, standard_account, start_service_for_companion
from ogk_agent.installation import (InstallationError, SERVICE_STOP_TIMEOUT_SECONDS, installation_phase,
                                   missing_task_error, prepare_install, register_service, stop_service, uninstall)

TEST_TEMP = Path(__file__).resolve().parent.parent / ".tmp"
TEST_TEMP.mkdir(exist_ok=True)


class InstallationSafetyTests(TestCase):
    def test_standard_user_scm_access_denied_does_not_prevent_visible_ipc_companion(self):
        import pywintypes
        with patch("ogk_agent.enrollment.start_service", side_effect=pywintypes.error(5, "OpenSCManager", "Access denied")):
            self.assertFalse(start_service_for_companion())

    def test_other_service_start_failures_remain_diagnostic(self):
        import pywintypes
        with patch("ogk_agent.enrollment.start_service", side_effect=pywintypes.error(1060, "OpenService", "Service missing")):
            with self.assertRaises(pywintypes.error):
                start_service_for_companion()

    def test_real_profile_file_guard_prevents_duplicate_and_releases_after_close(self):
        from ogk_agent.windows import current_sid
        with TemporaryDirectory(dir=TEST_TEMP) as name, patch("ogk_agent.config.known_folder", return_value=Path(name)):
            first, existed = companion_instance_guard(current_sid())
            try:
                self.assertFalse(existed)
                second, already_running = companion_instance_guard(current_sid())
                self.assertTrue(already_running)
                self.assertIsNone(second)
            finally:
                first.Close()
            third, existed = companion_instance_guard(current_sid())
            try:
                self.assertFalse(existed)
            finally:
                third.Close()

    def test_file_guard_does_not_swallow_permission_errors_as_duplicate(self):
        import pywintypes
        from ogk_agent.windows import current_sid
        with TemporaryDirectory(dir=TEST_TEMP) as name, patch("ogk_agent.config.known_folder", return_value=Path(name)), patch("win32file.CreateFile", side_effect=pywintypes.error(5, "CreateFile", "Access denied")):
            with self.assertRaises(pywintypes.error):
                companion_instance_guard(current_sid())

    def test_public_release_rejects_private_or_unexpected_fields(self):
        with TemporaryDirectory(dir=TEST_TEMP) as name:
            path = Path(name) / "release.json"
            path.write_text(json.dumps({"version": "0.1.0", "service_role_key": "must-not-package"}), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "unsupported fields"):
                public_release(path)

    def test_local_public_release_resolves_only_its_bundled_public_ca(self):
        from cryptography import x509
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from cryptography.hazmat.primitives.serialization import Encoding
        from cryptography.x509.oid import NameOID

        signer = Ed25519PrivateKey.generate()
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Installer test CA")])
        now = datetime.now(timezone.utc)
        builder = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
                   .public_key(signer.public_key()).serial_number(x509.random_serial_number())
                   .not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=1)))
        value = {
            "version": "0.1.8", "supabase_url": "https://192.168.67.1:8443",
            "anon_key": "sb_publishable_fixture", "certificate_sha256": "1" * 64,
            "policy_public_key": b64encode(signer.public_key().public_bytes_raw()).decode(),
        }
        with TemporaryDirectory(dir=TEST_TEMP) as directory:
            config = Path(directory) / "public-config.json"
            bundled = config.with_name(RELEASE_CA)
            ca = builder.add_extension(x509.BasicConstraints(ca=True, path_length=0), True).sign(signer, None).public_bytes(Encoding.PEM)
            leaf = builder.add_extension(x509.BasicConstraints(ca=False, path_length=None), True).sign(signer, None).public_bytes(Encoding.PEM)
            config.write_text(json.dumps(value), encoding="utf-8")
            self.assertNotIn("ca_file", public_release(config))
            bundled.write_bytes(ca)
            config.write_text(json.dumps({**value, "ca_file": RELEASE_CA}), encoding="utf-8")
            self.assertEqual(public_release(config)["ca_file"], str(bundled.resolve()))
            for contents in (ca + ca, ca + b"-----BEGIN PRIVATE KEY-----\n", leaf):
                bundled.write_bytes(contents)
                with self.assertRaises(ValueError):
                    public_release(config)
            bundled.write_bytes(ca)
            for invalid in ("../lan-ca.pem", str(bundled.resolve()), None):
                config.write_text(json.dumps({**value, "ca_file": invalid}), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "bundled lan-ca.pem"):
                    public_release(config)
            config.write_text(json.dumps({**value, "ca_file": RELEASE_CA}), encoding="utf-8")
            bundled.unlink()
            with self.assertRaisesRegex(ValueError, "missing or redirected"):
                public_release(config)

    def test_windows_data_directory_ignores_untrusted_environment_override(self):
        before = default_data_dir()
        with patch.dict(os.environ, {"ProgramData": r"C:\Users\Public\attacker-controlled"}):
            self.assertEqual(default_data_dir(), before)

    def test_existing_enrollment_is_preserved_before_network_or_cache_access(self):
        with TemporaryDirectory(dir=TEST_TEMP) as name:
            directory = Path(name)
            (directory / "config.json").write_text("original-enrollment", encoding="utf-8")
            with patch("ogk_agent.enrollment.require_admin"), patch("ogk_agent.enrollment.protected_installation"), patch("ogk_agent.enrollment.standard_account"), patch("ogk_agent.enrollment.safe_data_dir", return_value=directory), patch("ogk_agent.enrollment.secure_directory"), patch("ogk_agent.enrollment.ApiClient") as client:
                with self.assertRaisesRegex(ValueError, "Thiết bị đã được ghép"):
                    enroll_device("S-1-5-21-1-1-1-1000", "ABCDEFGH", "Test device")
                client.assert_not_called()
            self.assertEqual((directory / "config.json").read_text(encoding="utf-8"), "original-enrollment")

    def test_admin_group_membership_is_rejected_even_if_account_privilege_says_user(self):
        import win32security
        with patch("win32security.LookupAccountSid", return_value=("TestChild", "Lab", win32security.SidTypeUser)), patch("win32net.NetUserGetInfo", return_value={"priv": 1}), patch("win32net.NetUserGetLocalGroups", return_value=["Administrators"]), patch("win32security.LookupAccountName", return_value=(win32security.ConvertStringSidToSid("S-1-5-32-544"), "BUILTIN", 4)):
            with self.assertRaisesRegex(ValueError, "Administrators"):
                standard_account("S-1-5-21-1-1-1-1000")

    def test_local_groups_uses_pywin32_three_argument_signature(self):
        import win32netcon
        import win32security
        with patch("win32security.LookupAccountSid", return_value=("TestChild", "Lab", win32security.SidTypeUser)), patch("win32net.NetUserGetInfo", return_value={"priv": 1}), patch("win32net.NetUserGetLocalGroups", autospec=True, return_value=[]) as groups:
            self.assertEqual(standard_account("S-1-5-21-1-1-1-1000"), "Lab\\TestChild")
            groups.assert_called_once_with(None, "TestChild", win32netcon.LG_INCLUDE_INDIRECT)

    def test_dns_restore_failure_aborts_uninstall_before_erasing_credentials(self):
        with TemporaryDirectory(dir=TEST_TEMP) as name:
            directory = Path(name)
            (directory / "config.json").write_text("preserved", encoding="utf-8")
            (directory / "cache-key.dpapi").write_bytes(b"preserved-key")
            with patch("ogk_agent.installation.require_admin"), patch("ogk_agent.installation.protected_installation", return_value=directory), patch("ogk_agent.installation.safe_data_dir", return_value=directory), patch("ogk_agent.installation.validate_service_owner"), patch("ogk_agent.installation.set_service_start_type"), patch("ogk_agent.installation.set_tray_task_enabled"), patch("ogk_agent.installation.stop_installed_trays"), patch("ogk_agent.installation.stop_service"), patch("ogk_agent.installation.DNSAdapters") as adapters, patch("ogk_agent.installation.tray_task") as task:
                adapters.return_value.restore.side_effect = OSError("rollback failed")
                with self.assertRaises(InstallationError) as failure:
                    uninstall()
                self.assertEqual(failure.exception.phase, "dns-restore")
                self.assertEqual(str(failure.exception.__cause__), "rollback failed")
                task.assert_not_called()
            self.assertEqual((directory / "config.json").read_text(encoding="utf-8"), "preserved")
            self.assertEqual((directory / "cache-key.dpapi").read_bytes(), b"preserved-key")

    def test_actual_missing_task_dispatch_exception_uses_nested_hresult(self):
        import pywintypes
        error = pywintypes.com_error(-2147352567, "Exception occurred", (0, "Schedule.Service", "The system cannot find the file specified", None, 0, -2147024894), None)
        self.assertTrue(missing_task_error(error))
        denied = pywintypes.com_error(-2147352567, "Exception occurred", (0, "Schedule.Service", "Access denied", None, 0, -2147024891), None)
        self.assertFalse(missing_task_error(denied))
        account_missing = pywintypes.com_error(-2147352567, "Exception occurred", (0, "Schedule.Service", "Missing task account information", None, 0, -2147216625), None)
        self.assertFalse(missing_task_error(account_missing))

    def test_absent_tray_task_uninstall_is_idempotent_for_real_com_error_shape(self):
        import pywintypes
        from ogk_agent.installation import _tray_task
        error = pywintypes.com_error(-2147352567, "Exception occurred", (0, "Schedule.Service", "The system cannot find the file specified", None, 0, -2147024894), None)
        with patch("ogk_agent.installation.require_admin"), patch("win32com.client.Dispatch") as dispatch:
            dispatch.return_value.GetFolder.return_value.DeleteTask.side_effect = error
            _tray_task("", remove=True)
            dispatch.return_value.GetFolder.return_value.DeleteTask.assert_called_once_with("OpenGuardKidsVisibleTray", 0)

    def test_absent_tray_task_disable_uses_nested_hresult_without_suppressing_denied(self):
        import pywintypes
        from ogk_agent.installation import set_tray_task_enabled
        missing = pywintypes.com_error(-2147352567, "Exception occurred", (0, "Schedule.Service", "Missing", None, 0, -2147024894), None)
        denied = pywintypes.com_error(-2147352567, "Exception occurred", (0, "Schedule.Service", "Denied", None, 0, -2147024891), None)
        with patch("win32com.client.Dispatch") as dispatch:
            dispatch.return_value.GetFolder.return_value.GetTask.side_effect = missing
            self.assertFalse(set_tray_task_enabled(False))
            dispatch.return_value.GetFolder.return_value.GetTask.side_effect = denied
            with self.assertRaises(pywintypes.com_error):
                set_tray_task_enabled(False)

    def test_already_stop_pending_service_waits_without_invalid_second_stop(self):
        import win32service
        statuses = [{"CurrentState": state} for state in (win32service.SERVICE_STOP_PENDING, win32service.SERVICE_STOPPED)]
        with patch("ogk_agent.installation.require_admin"), patch("ogk_agent.installation.service_exists", return_value=True), patch("win32service.OpenSCManager", return_value=1), patch("win32service.OpenService", return_value=2), patch("win32service.CloseServiceHandle"), patch("win32service.QueryServiceStatusEx", side_effect=statuses), patch("win32service.ControlService") as control, patch("ogk_agent.installation.time.sleep"):
            stop_service()
            control.assert_not_called()

    def test_service_stop_waits_past_old_timeout_for_dns_cleanup(self):
        import win32service
        elapsed = 0.0

        def advance(delay):
            nonlocal elapsed
            elapsed += delay

        def status(_handle):
            if elapsed >= 42:
                state = win32service.SERVICE_STOPPED
            elif elapsed:
                state = win32service.SERVICE_STOP_PENDING
            else:
                state = win32service.SERVICE_RUNNING
            return {"CurrentState": state, "CheckPoint": 1, "WaitHint": 5_000}

        with (patch("ogk_agent.installation.require_admin"), patch("ogk_agent.installation.service_exists", return_value=True),
              patch("win32service.OpenSCManager", return_value=1), patch("win32service.OpenService", return_value=2),
              patch("win32service.CloseServiceHandle"), patch("win32service.QueryServiceStatusEx", side_effect=status),
              patch("win32service.ControlService") as control,
              patch("ogk_agent.installation.time.sleep", side_effect=advance),
              patch("ogk_agent.installation.time.monotonic", side_effect=lambda: elapsed)):
            stop_service()

        self.assertEqual(elapsed, 42)
        control.assert_called_once_with(2, win32service.SERVICE_CONTROL_STOP)

    def test_persistent_stop_pending_surfaces_checkpoint_after_bounded_wait(self):
        import win32service
        elapsed = 0.0

        def advance(delay):
            nonlocal elapsed
            elapsed += delay

        def status(_handle):
            return {"CurrentState": win32service.SERVICE_STOP_PENDING, "CheckPoint": int(elapsed * 2), "WaitHint": 60_000}

        with (patch("ogk_agent.installation.require_admin"), patch("ogk_agent.installation.service_exists", return_value=True),
              patch("win32service.OpenSCManager", return_value=1), patch("win32service.OpenService", return_value=2),
              patch("win32service.CloseServiceHandle"), patch("win32service.QueryServiceStatusEx", side_effect=status),
              patch("win32service.ControlService") as control,
              patch("ogk_agent.installation.time.sleep", side_effect=advance),
              patch("ogk_agent.installation.time.monotonic", side_effect=lambda: elapsed)):
            with self.assertRaises(InstallationError) as failure:
                installation_phase("service-stop", stop_service, timeout=3)

        self.assertEqual(elapsed, 3)
        self.assertEqual(failure.exception.diagnostic_code, "SERVICE_STOP_TIMEOUT")
        self.assertEqual(failure.exception.scm_stop, {"state": win32service.SERVICE_STOP_PENDING,
                                                     "checkpoint": 6, "wait_hint_ms": 60_000})
        control.assert_not_called()

    def test_service_stop_signals_runtime_after_reporting_pending(self):
        import win32service
        from ogk_agent.service import OpenGuardService
        instance = OpenGuardService.__new__(OpenGuardService)
        instance.stop_requested = threading.Event()
        instance.ReportServiceStatus = Mock()
        instance.runtime = Mock()
        calls = Mock()
        calls.attach_mock(instance.ReportServiceStatus, "report")
        calls.attach_mock(instance.runtime.stop, "stop")

        with patch("ogk_agent.service.service_phase") as phase:
            instance.SvcStop()

        self.assertEqual([call[0] for call in calls.mock_calls], ["report", "stop"])
        instance.ReportServiceStatus.assert_called_once_with(win32service.SERVICE_STOP_PENDING,
                                                               waitHint=SERVICE_STOP_TIMEOUT_SECONDS * 1_000)
        self.assertTrue(instance.stop_requested.is_set())
        phase.assert_called_once_with("service-stop-requested")

    def test_another_app_owning_the_service_name_is_preserved(self):
        with TemporaryDirectory(dir=TEST_TEMP) as name:
            root = Path(name)
            (root / "OpenGuardKidsService.exe").write_bytes(b"fixture")
            with patch("ogk_agent.installation.require_admin"), patch("ogk_agent.installation.protected_installation", return_value=root), patch("ogk_agent.installation.service_exists", return_value=True), patch("win32service.OpenSCManager", return_value=1), patch("win32service.OpenService", return_value=2), patch("win32service.CloseServiceHandle"), patch("win32service.QueryServiceConfig", return_value=(0, 0, 0, r"C:\OtherApplication\OtherService.exe")), patch("win32serviceutil.InstallService") as installer:
                with self.assertRaisesRegex(RuntimeError, "Another installation"):
                    register_service()
                installer.assert_not_called()

    def test_setup_starts_and_verifies_unpaired_dns_without_a_checkbox(self):
        with TemporaryDirectory(dir=TEST_TEMP) as name:
            directory = Path(name)
            with (patch("ogk_agent.installation.require_admin"), patch("ogk_agent.installation.protected_installation"),
                  patch("ogk_agent.installation.safe_data_dir", return_value=directory), patch("ogk_agent.installation.secure_directory"),
                  patch("ogk_agent.installation.CacheGuard"), patch("ogk_agent.installation.register_service") as register,
                  patch("ogk_agent.installation.set_service_start_type"),
                  patch("ogk_agent.installation.start_service") as start,
                  patch("ogk_agent.installation.DNSAdapters") as adapters,
                  patch("ogk_agent.upgrade.await_service_ready", return_value={"dns": {"state": "forwarding"}}) as ready):
                adapters.return_value.installation_conflicts.return_value = []
                result = prepare_install()
            register.assert_called_once_with()
            start.assert_called_once_with()
            ready.assert_called_once_with("OpenGuardKids", paired=False, verify_dns=True)
            adapters.return_value.rearm_for_installation.assert_not_called()
            adapters.return_value.restore.assert_not_called()
            self.assertFalse(result["paired"])
            self.assertTrue(result["dns_system_verified"])
            self.assertEqual(result["dns_state"], "forwarding")

    def test_failed_fresh_dns_verification_stops_own_service_and_restores_snapshot(self):
        from ogk_agent.upgrade import UpgradeFailure
        with TemporaryDirectory(dir=TEST_TEMP) as name:
            directory = Path(name)
            with (patch("ogk_agent.installation.require_admin"), patch("ogk_agent.installation.protected_installation"),
                  patch("ogk_agent.installation.safe_data_dir", return_value=directory), patch("ogk_agent.installation.secure_directory"),
                  patch("ogk_agent.installation.CacheGuard"), patch("ogk_agent.installation.register_service"),
                  patch("ogk_agent.installation.set_service_start_type"),
                  patch("ogk_agent.installation.start_service"), patch("ogk_agent.installation.stop_service") as stop,
                  patch("ogk_agent.installation.DNSAdapters") as adapters,
                  patch("ogk_agent.upgrade.await_service_ready", side_effect=UpgradeFailure("SERVICE_DNS_NOT_READY", "test"))):
                adapters.return_value.installation_conflicts.return_value = []
                adapters.return_value.restore.return_value = {"safe_to_remove_agent": True}
                with self.assertRaises(InstallationError) as failure:
                    prepare_install()
            self.assertEqual(failure.exception.diagnostic_code, "SERVICE_DNS_NOT_READY")
            stop.assert_called_once_with()
            adapters.return_value.restore.assert_called_once_with(verify_unmanaged_loopback=True)

    def test_failed_install_restores_previous_dns_holds_only_after_dns_restoration(self):
        from ogk_agent.upgrade import UpgradeFailure
        conflicts = [["00000000-0000-0000-0000-000000000001", 23]]
        with TemporaryDirectory(dir=TEST_TEMP) as name:
            directory = Path(name)
            with (patch("ogk_agent.installation.require_admin"), patch("ogk_agent.installation.protected_installation"),
                  patch("ogk_agent.installation.safe_data_dir", return_value=directory), patch("ogk_agent.installation.secure_directory"),
                  patch("ogk_agent.installation.CacheGuard"), patch("ogk_agent.installation.register_service"),
                  patch("ogk_agent.installation.set_service_start_type"), patch("ogk_agent.installation.stop_service") as stop,
                  patch("ogk_agent.installation.start_service") as start, patch("ogk_agent.installation.DNSAdapters") as adapters,
                  patch("ogk_agent.upgrade.await_service_ready", side_effect=UpgradeFailure("SERVICE_DNS_NOT_READY", "test")) as ready):
                network = adapters.return_value
                network.installation_conflicts.return_value = conflicts
                network.restore.return_value = {"safe_to_remove_agent": True}
                sequence = Mock()
                for name, function in (("stop", stop), ("start", start), ("ready", ready), ("restore", network.restore),
                                       ("rearm", network.rearm_for_installation), ("restore_holds", network.restore_installation_conflicts)):
                    sequence.attach_mock(function, name)
                with self.assertRaises(InstallationError) as failure:
                    prepare_install()
                self.assertEqual(failure.exception.diagnostic_code, "SERVICE_DNS_NOT_READY")
            self.assertEqual([call[0] for call in sequence.mock_calls],
                             ["stop", "restore", "rearm", "start", "ready", "stop", "restore", "restore_holds"])
            network.restore_installation_conflicts.assert_called_once_with(conflicts)

    def test_dns_failure_receipt_keeps_only_safe_fields_after_rollback(self):
        from ogk_agent.installation import administrative_result, installation_phase
        from ogk_agent.upgrade import UpgradeFailure

        def fail():
            status = {"listener_ready": False, "system_path_verified": False, "stage": "binding",
                      "state": "error", "route": "unknown", "reason": "port_unavailable",
                      "unverified_families": ["IPv6", "not-a-public-error", "IPv6"],
                      "error": "not-a-public-error", "bind": {"family": "IPv4", "protocol": "udp", "code": 10013,
                                                                "private_extra": "sensitive-fixture"}}
            raise UpgradeFailure("SERVICE_DNS_NOT_READY", "sensitive-fixture", dns_status=status)

        with TemporaryDirectory(dir=TEST_TEMP) as name:
            directory = Path(name)
            result = directory / "post-install.txt"
            with (patch("ogk_agent.installation.require_admin"),
                  patch("ogk_agent.installation.safe_data_dir", return_value=directory), patch("builtins.print")):
                with self.assertRaises(SystemExit):
                    administrative_result("post-install", lambda: installation_phase("service-ready", fail), result)
                administrative_result("upgrade-rollback", lambda: {"rollback_completed": True})
            message = result.read_text(encoding="utf-8-sig")
            diagnostic = directory / "installer-dns-failure.json"
            receipt = json.loads(diagnostic.read_text(encoding="utf-8"))
            self.assertEqual(json.loads((directory / "installer-status.json").read_text(encoding="utf-8"))["operation"],
                             "upgrade-rollback")
            self.assertEqual(receipt["operation"], "post-install")
            self.assertEqual(receipt["diagnostic_code"], "SERVICE_DNS_NOT_READY")
            self.assertEqual(receipt["dns_status"]["bind"], {"family": "IPv4", "protocol": "UDP", "code": 10013})
            self.assertEqual(receipt["dns_status"]["unverified_families"], ["IPv6"])
            self.assertFalse(receipt["dns_status"]["listener_ready"])
            self.assertIn("UDP/IPv4 (Windows 10013)", message)
            self.assertNotIn("sensitive-fixture", diagnostic.read_text(encoding="utf-8"))
            self.assertNotIn("not-a-public-error", diagnostic.read_text(encoding="utf-8"))

    def test_pre_enrollment_service_accepts_atomic_pairing_without_a_second_process(self):
        from ogk_agent.service import OpenGuardService
        with TemporaryDirectory(dir=TEST_TEMP) as name:
            directory = Path(name)
            config = directory / "config.json"
            instance = OpenGuardService.__new__(OpenGuardService)
            instance.stop_requested = threading.Event()
            instance.runtime = None
            runtime_stopped = threading.Event()
            unpaired = Mock(purged=False, dns_shutdown_restored=True)
            paired = Mock(purged=False, dns_shutdown_restored=False)
            unpaired.stop.side_effect = runtime_stopped.set
            def publish_enrollment():
                (directory / "config.new").write_text("new verified configuration", encoding="utf-8")
                (directory / "config.new").replace(config)
                self.assertTrue(runtime_stopped.wait(2.0))
            unpaired.run.side_effect = publish_enrollment
            with (patch("ogk_agent.service.default_data_dir", return_value=directory),
                  patch("ogk_agent.service.DNSAdapters") as adapters, patch("ogk_agent.service.service_phase"),
                  patch("ogk_agent.service.RotatingFileHandler"), patch("ogk_agent.service.logging.basicConfig"),
                  patch("ogk_agent.service.logging.getLogger") as get_logger,
                  patch("ogk_agent.service.servicemanager.LogInfoMsg"), patch("ogk_agent.service.AgentRuntime", side_effect=[unpaired, paired]) as runtime,
                  patch("ogk_agent.service.Cache"), patch("ogk_agent.service.load_cache_key"), patch("ogk_agent.service.ApiClient") as client,
                  patch("ogk_agent.service.Config.read", return_value=Mock())):
                instance.SvcDoRun()
            self.assertEqual([call.kwargs for call in runtime.call_args_list], [{"pre_enrollment": True}, {"pre_enrollment": False}])
            self.assertIsNone(runtime.call_args_list[0].args[2])
            client.assert_called_once()
            paired.run.assert_called_once_with()
            adapters.return_value.restore.assert_called_once_with(preserve_ownership=True)
            get_logger.assert_called_once_with("openguard")
            from logging import INFO
            get_logger.return_value.setLevel.assert_called_once_with(INFO)
