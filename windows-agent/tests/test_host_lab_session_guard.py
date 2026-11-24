"""Regression for the secondary-RunAs lab incident; no host APIs are mutated."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from unittest.mock import Mock
import json
import host_lab_session
import lab_service_lifecycle

TEST_TEMP = Path(__file__).resolve().parent.parent / ".tmp"
TEST_TEMP.mkdir(exist_ok=True)


class HostLabSessionGuardTests(TestCase):
    def test_mismatched_primary_session_cannot_start_service_launch_or_change_desktop_acl(self):
        with TemporaryDirectory(dir=TEST_TEMP) as name:
            root = Path(name)
            (root / "docs/testing").mkdir(parents=True)
            with patch("host_lab_session.ROOT", root), patch("sys.argv", ["host_lab_session.py", "start"]), patch("ctypes.windll.shell32.IsUserAnAdmin", return_value=True), patch("host_lab_session.account", return_value={"sid": "S-1-5-21-1-2-3-1008"}), patch("ogk_agent.windows.primary_session_sid", return_value="S-1-5-21-1-2-3-1001", create=True), patch("host_lab_session.desktop_access") as desktop, patch("host_lab_session.launch_child") as launch, patch("win32serviceutil.StartService") as start:
                self.assertEqual(host_lab_session.main(), 1)
                desktop.assert_not_called()
                launch.assert_not_called()
                start.assert_not_called()
            receipt = json.loads((root / "docs/testing/agent-host-start-results.json").read_text())
            self.assertFalse(receipt["passed"])
            self.assertIn("Secondary RunAs", receipt["error"])

    def test_unknown_primary_session_fails_closed(self):
        with patch("ogk_agent.windows.primary_session_sid", return_value=None, create=True):
            with self.assertRaisesRegex(RuntimeError, "Unsafe lab start refused"):
                host_lab_session.require_primary_child_session("S-1-5-21-1-2-3-1008")

    def test_actual_matching_primary_session_passes_only_the_readonly_preflight(self):
        with patch("ogk_agent.windows.primary_session_sid", return_value="S-1-5-21-1-2-3-1008", create=True):
            host_lab_session.require_primary_child_session("S-1-5-21-1-2-3-1008")

    def test_restart_refuses_wrong_primary_session_before_any_scm_stop_start_or_ipc(self):
        with TemporaryDirectory(dir=TEST_TEMP) as name:
            root = Path(name)
            sid = "S-1-5-21-1-2-3-1008"
            with patch("sys.argv", ["lab_service_lifecycle.py", "restart", "--authorize-host-lab"]), patch("ctypes.windll.shell32.IsUserAnAdmin", return_value=True), patch("ogk_agent.config.default_data_dir", return_value=root), patch("ogk_agent.config.Config.read", return_value=Mock(child_sid=sid)), patch("host_lab_session.account", return_value={"sid": sid}), patch("ogk_agent.windows.primary_session_sid", return_value="S-1-5-21-1-2-3-1001"), patch("win32serviceutil.StopService") as stop, patch("win32serviceutil.StartService") as start, patch("ogk_agent.ipc.request") as ipc:
                with self.assertRaisesRegex(RuntimeError, "Secondary RunAs"):
                    lab_service_lifecycle.main()
                stop.assert_not_called()
                start.assert_not_called()
                ipc.assert_not_called()
