"""Installer guard regressions; no service, account, adapter or DNS modifications."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import json
import os

from ogk_agent.config import default_data_dir, public_release
from ogk_agent.enrollment import companion_instance_guard, enroll_device, standard_account, start_service_for_companion
from ogk_agent.installation import register_service, uninstall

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
            with patch("ogk_agent.installation.require_admin"), patch("ogk_agent.installation.protected_installation", return_value=directory), patch("ogk_agent.installation.safe_data_dir", return_value=directory), patch("ogk_agent.installation.stop_service"), patch("ogk_agent.installation.DNSAdapters") as adapters, patch("ogk_agent.installation.tray_task") as task:
                adapters.return_value.restore.side_effect = OSError("rollback failed")
                with self.assertRaisesRegex(OSError, "rollback failed"):
                    uninstall()
                task.assert_not_called()
            self.assertEqual((directory / "config.json").read_text(encoding="utf-8"), "preserved")
            self.assertEqual((directory / "cache-key.dpapi").read_bytes(), b"preserved-key")

    def test_another_app_owning_the_service_name_is_preserved(self):
        with TemporaryDirectory(dir=TEST_TEMP) as name:
            root = Path(name)
            (root / "OpenGuardKidsService.exe").write_bytes(b"fixture")
            with patch("ogk_agent.installation.require_admin"), patch("ogk_agent.installation.protected_installation", return_value=root), patch("ogk_agent.installation.service_exists", return_value=True), patch("win32service.OpenSCManager", return_value=1), patch("win32service.OpenService", return_value=2), patch("win32service.CloseServiceHandle"), patch("win32service.QueryServiceConfig", return_value=(0, 0, 0, r"C:\OtherApplication\OtherService.exe")), patch("win32serviceutil.InstallService") as installer:
                with self.assertRaisesRegex(RuntimeError, "Another installation"):
                    register_service()
                installer.assert_not_called()

    def test_unpaired_service_restores_saved_dns_before_returning(self):
        from ogk_agent.service import OpenGuardService
        with TemporaryDirectory(dir=TEST_TEMP) as name:
            directory = Path(name)
            instance = OpenGuardService.__new__(OpenGuardService)
            with patch("ogk_agent.service.default_data_dir", return_value=directory), patch("ogk_agent.service.DNSAdapters") as adapters, patch("ogk_agent.service.servicemanager.LogInfoMsg"), patch("ogk_agent.service.AgentRuntime") as runtime:
                instance.SvcDoRun()
                adapters.assert_called_once_with(directory / "dns-adapters.json")
                adapters.return_value.restore.assert_called_once_with()
                runtime.assert_not_called()
