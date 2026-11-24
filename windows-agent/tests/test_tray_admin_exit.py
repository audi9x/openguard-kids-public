"""Exit/UAC/recovery acceptance at source level; all host actions are mocked."""

from collections import deque
from contextlib import ExitStack, redirect_stdout
from io import StringIO
from pathlib import Path
import threading
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
import uuid

import pywintypes

from ogk_agent.ipc import PipePeer, authorize_message
from ogk_agent.launcher import LauncherError, request_admin_exit
from ogk_agent.tray import ChildTray
from ogk_agent.tray_recovery import TrayRecovery, launch_child_tray
import test_runtime_recovery as fixtures


def tray_fixture():
    tray = ChildTray.__new__(ChildTray)
    tray.mode, tray.ipc_name = "child", "isolated"
    tray.child_sid = fixtures.SID
    tray.lock, tray.stopped = threading.Lock(), threading.Event()
    tray.icon_visible = True
    tray._icon_registered = True
    tray._exit_pending = tray._exit_approved = tray._closing = False
    tray.pending_notices, tray.pending_windows = deque(maxlen=8), []
    tray._popup_seen, tray._next_popup_at = {}, 0
    tray.hwnd, tray.exit_ready_message, tray.window_ready_message = 123, 1046, 1045
    tray.gui, tray._close, tray.child_window = Mock(), Mock(), Mock()
    tray.con = SimpleNamespace(WM_LBUTTONUP=1, WM_LBUTTONDBLCLK=2, WM_RBUTTONUP=3, MF_STRING=0, TPM_RETURNCMD=256)
    return tray


class ExitUITests(TestCase):
    def test_exit_menu_asks_authorization_without_closing_icon(self):
        tray = tray_fixture()
        tray.gui.TrackPopupMenu.return_value = 2
        tray.gui.GetCursorPos.return_value = (0, 0)
        with patch("ogk_agent.tray.threading.Thread") as thread:
            tray._tray_click(None, None, None, tray.con.WM_RBUTTONUP)
            tray._request_exit()  # Double click while UAC pending must not spawn twice.
        thread.assert_called_once()
        thread.return_value.start.assert_called_once()
        self.assertEqual([call.args[3] for call in tray.gui.AppendMenu.call_args_list], ["Mở giao diện", "Thoát"])
        self.assertTrue(tray.icon_visible)
        tray._close.assert_not_called()

    def test_denied_or_cancelled_uac_keeps_tray_alive(self):
        for error in (PermissionError("Not elevated"), LauncherError("User cancelled")):
            with self.subTest(error=type(error).__name__):
                tray = tray_fixture()
                tray._exit_pending = True
                with patch("ogk_agent.launcher.request_admin_exit", side_effect=error), patch("ogk_agent.tray.request") as ipc:
                    tray._authorize_exit()
                self.assertFalse(tray.stopped.is_set())
                self.assertTrue(tray.icon_visible)
                self.assertFalse(tray._exit_pending)
                self.assertTrue(tray.pending_notices)
                tray._close.assert_not_called()
                ipc.assert_not_called()

    def test_forged_close_message_does_not_bypass_admin_approval(self):
        tray = tray_fixture()
        tray._exit_complete()
        with patch.object(tray, "_request_exit") as ask:
            tray._window_close()
            ask.assert_called_once()
        tray._close.assert_not_called()

    def test_confirmed_helper_result_closes_on_ui_thread_only(self):
        tray = tray_fixture()
        with patch("ogk_agent.launcher.request_admin_exit", return_value=True):
            tray._authorize_exit()
        self.assertTrue(tray._exit_approved)
        tray._close.assert_not_called()
        tray.gui.PostMessage.assert_called_once_with(123, tray.exit_ready_message, 0, 0)
        tray._exit_complete()
        tray._close.assert_called_once()

    def shell_scope(self, stack):
        stack.enter_context(patch("ogk_agent.installation.protected_installation", return_value=Path("C:/Program Files/OpenGuardKids")))
        stack.enter_context(patch("psutil.Process")).return_value.create_time.return_value = 123.5
        stack.enter_context(patch("pythoncom.CoInitialize"))
        stack.enter_context(patch("pythoncom.CoUninitialize"))
        shell = stack.enter_context(patch("win32com.shell.shell.ShellExecuteEx"))
        wait = stack.enter_context(patch("win32event.WaitForSingleObject", return_value=0))
        code = stack.enter_context(patch("win32process.GetExitCodeProcess", return_value=0))
        handle = Mock()
        shell.return_value = {"hProcess": handle}
        return shell, wait, code, handle

    def test_cancelled_windows_elevation_never_counts_as_approval(self):
        with ExitStack() as stack:
            shell, wait, _, _ = self.shell_scope(stack)
            shell.side_effect = pywintypes.error(1223, "ShellExecuteEx", "Cancelled")
            self.assertFalse(request_admin_exit())
            wait.assert_not_called()

    def test_cancelled_dialog_keeps_tray_visible_without_popup(self):
        tray = tray_fixture()
        tray._exit_pending = True
        with patch("ogk_agent.launcher.request_admin_exit", return_value=False):
            tray._authorize_exit()
        self.assertTrue(tray.icon_visible)
        self.assertFalse(tray._exit_pending)
        self.assertFalse(tray.pending_notices)
        tray.gui.PostMessage.assert_not_called()
        tray._close.assert_not_called()

    def test_windows_popups_ignore_dns_deduplicate_and_rate_limit_important_notices(self):
        tray = tray_fixture()
        tray._notify = Mock()
        with patch("ogk_agent.tray.time.monotonic", return_value=100) as now:
            notices = [{"title": "Website đang được giới hạn", "message": "Domain blocked"}] * 65
            notices += [{"title": "Sắp đến giờ nghỉ", "message": "Còn 5 phút"}] * 20
            notices += [{"title": "Phụ huynh đã phản hồi", "message": "Con có thể tiếp tục"}]
            tray._receive_notices(notices)
            self.assertEqual(len(tray.pending_notices), 2)
            tray._timer()
            now.return_value = 110
            tray._timer()
            tray._notify.assert_called_once_with("Sắp đến giờ nghỉ", "Còn 5 phút")
            now.return_value = 115
            tray._timer()
            self.assertEqual(tray._notify.call_count, 2)
            self.assertEqual(tray._notify.call_args.args, ("Phụ huynh đã phản hồi", "Con có thể tiếp tục"))

    def test_shell_launch_success_alone_is_not_service_approval(self):
        for timeout, exit_code in ((258, 0), (0, 1)):
            with self.subTest(timeout=timeout, exit_code=exit_code), ExitStack() as stack:
                shell, wait, code, handle = self.shell_scope(stack)
                wait.return_value, code.return_value = timeout, exit_code
                with self.assertRaises(LauncherError):
                    request_admin_exit()
                self.assertEqual(shell.call_args.kwargs["lpVerb"], "runas")
                self.assertIn("protection exit --request-id", shell.call_args.kwargs["lpParameters"])
                handle.Close.assert_called_once()

    def test_elevated_helper_must_finish_successfully(self):
        with ExitStack() as stack:
            _, wait, code, handle = self.shell_scope(stack)
            self.assertTrue(request_admin_exit())
            wait.assert_called_once_with(handle, 120_000)
            code.assert_called_once_with(handle)
            handle.Close.assert_called_once()


class ServiceExitRecoveryTests(TestCase):
    def setUp(self):
        self.now = 100.0
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch("ogk_agent.runtime.time.monotonic", side_effect=lambda: self.now))
        fixtures.RuntimeRecoveryTests.setUp(self)
        self.addCleanup(lambda: fixtures.RuntimeRecoveryTests.tearDown(self))
        self.selected = self.stack.enter_context(patch("ogk_agent.runtime.active_child_session", return_value=7))
        self.visible = self.stack.enter_context(patch("ogk_agent.windows.validate_companion_process", return_value=True))
        self.spawn = self.stack.enter_context(patch("ogk_agent.tray_recovery.launch_child_tray", side_effect=OSError("Controlled launch failure")))
        self.worker = self.stack.enter_context(patch.object(self.runtime.session_worker, "ensure"))
        self.stack.enter_context(patch("ogk_agent.runtime.exclusive_child_session", return_value=True))
        self.restore = self.stack.enter_context(patch.object(self.runtime.adapters, "restore", return_value={"safe_to_remove_agent": True}))
        self.sample = self.stack.enter_context(patch.object(self.runtime.monitor, "sample", return_value=([], [])))
        self.runtime.session_id = 7
        self.runtime.last_pulse, self.runtime.companion_pid = self.now, 42
        self.runtime._refresh_child_session()
        self.runtime.session = {"idle_seconds": 0, "locked": False, "foreground_pid": 678}
        self.runtime.session_worker.last_observation = self.now
        self.runtime.counter.used_seconds = 120

    def admin_scope(self):
        peer = PipePeer(900, "S-1-5-21-999", True)
        self.stack.enter_context(patch("ogk_agent.windows.process_identity", return_value=(peer.sid, True)))
        self.stack.enter_context(patch("ogk_agent.windows.process_is_elevated", return_value=True))
        self.target = self.stack.enter_context(patch("ogk_agent.windows.validate_exit_target", return_value=True))
        return peer

    def exit_cli_scope(self, stack):
        directory = self.runtime.data_dir.resolve()
        stack.enter_context(patch("ogk_agent.cli.administrator"))
        stack.enter_context(patch("ogk_agent.cli.default_data_dir", return_value=directory))
        stack.enter_context(patch("ogk_agent.installation.safe_data_dir", return_value=directory))
        stack.enter_context(patch("ogk_agent.installation.protected_installation", return_value=Path("C:/Program Files/OpenGuardKids")))
        stack.enter_context(patch("ogk_agent.installation.validate_service_owner"))
        stack.enter_context(patch("ogk_agent.cli.Config.read", return_value=self.config))
        stack.enter_context(patch("ogk_agent.upgrade.service_running", return_value=True))
        return stack.enter_context(patch("ogk_agent.installation.stop_service"))

    def test_close_child_ui_window_keeps_tray_worker_and_policy(self):
        from ogk_agent.child_window import ChildWindowLauncher
        tray = tray_fixture()
        window = ChildWindowLauncher("http://127.0.0.1:1/child", tray._child_ready, tray._child_error)
        with patch.object(window, "_prepare"), patch.object(window, "_record"), patch.object(window, "_windows", side_effect=[[11], [12]]), patch.object(window, "_is_current_window", return_value=True):
            window._open()  # Existing Child UI.
            window._open()  # After its X, a new child window can be focused.
        self.now += 1
        self.runtime.tick()
        self.assertTrue(tray.icon_visible)
        self.assertFalse(tray.stopped.is_set())
        tray._close.assert_not_called()
        self.assertEqual(self.runtime.counter.used_seconds, 121)
        self.assertTrue(self.runtime.management_allowed())
        self.sample.assert_called_once()
        self.restore.assert_not_called()

    def test_standard_user_cannot_authorize_exit_via_ipc(self):
        for peer in (PipePeer(42, fixtures.SID, False), PipePeer(42, "S-1-5-21-999", False)):
            with self.assertRaises(PermissionError):
                message = authorize_message({"op": "protection-control", "action": "exit", "is_admin": True}, peer, fixtures.SID)
                self.runtime.ipc(message)
        self.assertFalse(self.runtime.admin_protection["paused"])
        self.assertTrue(self.runtime.management_allowed())

    def test_elevated_exit_restores_dns_before_stopping_service_and_retains_data(self):
        from ogk_agent.cli import main
        peer = self.admin_scope()
        request_id = str(uuid.uuid4())
        def ipc(_name, message):
            return self.runtime.ipc(authorize_message(message, peer, fixtures.SID))
        with ExitStack() as stack:
            stop = self.exit_cli_scope(stack)
            stop.side_effect = lambda: self.restore.assert_called_once_with(preserve_ownership=False, verify_unmanaged_loopback=True)
            with patch("ogk_agent.ipc.request", side_effect=ipc), redirect_stdout(StringIO()), self.assertLogs("openguard", level="WARNING") as logs:
                main(["protection", "exit", "--request-id", request_id, "--tray-pid", "42", "--tray-created", "123.5"])
            stop.assert_called_once_with()
        self.assertTrue(self.runtime.admin_protection["paused"])
        self.assertEqual(self.cache.get("admin_protection")["reason"], "exit")
        self.assertIn("authorized OpenGuard Kids Exit", logs.output[0])
        self.assertFalse(self.runtime.management_allowed())
        self.runtime.last_pulse = 0
        self.runtime._refresh_child_session()
        self.spawn.assert_not_called()
        self.restore.assert_called_once()
        self.assertEqual(self.runtime.counter.used_seconds, 120)

    def test_exit_refuses_replaced_pid_or_wrong_session_without_pausing(self):
        peer = self.admin_scope()
        self.target.return_value = False
        with self.assertRaises(PermissionError):
            self.runtime.ipc({"op": "protection-control", "action": "exit", "_ipc_peer": peer,
                              "request_id": str(uuid.uuid4()), "tray_pid": 42, "tray_created": 123.5})
        self.assertFalse(self.runtime.admin_protection["paused"])

    def test_exit_cli_does_not_report_success_for_missing_or_mismatched_receipt(self):
        from ogk_agent.cli import main
        request_id = str(uuid.uuid4())
        for reply in ({}, {"dns_restored": True, "exit_receipt": {"request_id": "different", "tray_pid": 42}},
                      {"dns_restored": False, "exit_receipt": {"request_id": request_id, "tray_pid": 42}}):
            with ExitStack() as stack:
                stop = self.exit_cli_scope(stack)
                with patch("ogk_agent.ipc.request", return_value=reply), self.assertRaises(PermissionError):
                    main(["protection", "exit", "--request-id", request_id, "--tray-pid", "42", "--tray-created", "123.5"])
                stop.assert_not_called()
        self.assertFalse(self.runtime.admin_protection["paused"])

    def test_failed_dns_recovery_keeps_service_and_forwarding_listener_running(self):
        from ogk_agent.cli import main
        peer = self.admin_scope()
        self.runtime.dns = Mock()
        self.restore.side_effect = OSError("controlled adapter failure")
        def ipc(_name, message):
            return self.runtime.ipc(authorize_message(message, peer, fixtures.SID))
        with ExitStack() as stack:
            stop = self.exit_cli_scope(stack)
            with patch("ogk_agent.ipc.request", side_effect=ipc), self.assertRaises(PermissionError):
                main(["protection", "exit", "--request-id", str(uuid.uuid4()), "--tray-pid", "42", "--tray-created", "123.5"])
            stop.assert_not_called()
        self.assertTrue(self.runtime.admin_protection["paused"])
        self.assertEqual(self.runtime.dns_error, "restore_failed")
        self.assertFalse(self.runtime.stopped.is_set())
        self.runtime.dns.close.assert_not_called()

    def test_killed_tray_requests_same_child_session_then_visible_recovery_restores_protection(self):
        self.visible.return_value = False
        before_policy = self.cache.get("policy_envelope")
        self.now += 1
        self.runtime._refresh_child_session()
        self.spawn.assert_called_once_with(7, fixtures.SID, self.config.ipc_name)
        self.assertEqual(self.runtime.management_state(), "tray_recovering")
        self.assertFalse(self.runtime.management_allowed())
        self.runtime.tick()
        self.assertEqual(self.runtime.counter.used_seconds, 120)
        self.assertFalse(self.runtime.stopped.is_set())
        self.assertEqual(self.cache.get("policy_envelope"), before_policy)
        self.visible.return_value = True
        self.runtime.ipc({"op": "pulse", "icon_visible": True, "_ipc_pid": 99, "_ipc_sid": fixtures.SID})
        self.runtime._refresh_child_session()
        self.assertTrue(self.runtime.management_allowed())
        self.assertEqual(self.runtime.tray_recovery.attempts, 1)
        self.assertGreaterEqual(self.worker.call_count, 3)
        self.restore.assert_not_called()

    def test_recovery_exhausted_stops_enforcement_but_keeps_dns_forwarding(self):
        self.runtime.last_pulse = 0
        self.runtime.desired_locked = True
        with self.assertLogs("openguard", level="ERROR") as logs:
            for step in range(10):
                self.now = 110 + step * 10
                self.runtime._refresh_child_session()
                self.runtime.tick()
        self.assertEqual(self.spawn.call_count, 3)
        self.assertEqual(self.runtime.management_state(), "tray_unavailable")
        self.assertFalse(self.runtime.management_allowed())
        self.assertTrue(self.runtime.dns_routing_required())
        self.assertFalse(self.runtime.dns_management_allowed())
        self.sample.assert_not_called()
        self.assertEqual(self.runtime.counter.used_seconds, 120)
        self.assertTrue(any("unavailable" in line for line in logs.output))
        self.assertTrue(self.runtime.notice_history)
        self.restore.assert_not_called()
        with patch.object(self.runtime.session_worker, "accepts", return_value=True):
            response = self.runtime.ipc({"op": "session-observation", "idle_seconds": 0, "locked": False, "foreground_pid": 678})
        self.assertFalse(response["lock_required"])
        recovered = TrayRecovery(fixtures.SID, self.config.ipc_name, self.cache)
        self.assertEqual(recovered.update(7, True, False, self.now + 10), "unavailable")
        self.assertEqual(self.spawn.call_count, 3)

    def test_session_switch_never_launches_in_admin_desktop(self):
        self.selected.return_value = None
        self.runtime._refresh_child_session()
        self.assertFalse(self.runtime.management_allowed())
        self.assertEqual(self.runtime.management_state(), "child_session_inactive")
        self.spawn.assert_not_called()
        self.worker.assert_called_with(None, self.now)
        self.restore.assert_not_called()


class RecoveryBoundaryTests(TestCase):
    def test_exit_target_requires_matching_gui_process_lifetime_and_primary_session(self):
        from ogk_agent.windows import validate_exit_target
        root = Path("C:/Program Files/OpenGuardKids")
        with ExitStack() as stack:
            stack.enter_context(patch("ogk_agent.installation.protected_installation", return_value=root))
            stack.enter_context(patch("ogk_agent.windows.process_identity", return_value=(fixtures.SID, False)))
            stack.enter_context(patch("ogk_agent.windows.process_is_elevated", return_value=False))
            session = stack.enter_context(patch("ogk_agent.windows.interactive_session_matches", return_value=True))
            process = stack.enter_context(patch("ogk_agent.windows.psutil.Process")).return_value
            process.create_time.return_value = 123.5
            process.exe.return_value = str(root / "OpenGuardKids.exe")
            self.assertTrue(validate_exit_target(42, 123.5))
            self.assertFalse(validate_exit_target(42, 123.4))
            session.return_value = False
            self.assertFalse(validate_exit_target(42, 123.5))
            session.return_value = True
            process.exe.return_value = "C:/Users/child/Downloads/OpenGuardKids.exe"
            self.assertFalse(validate_exit_target(42, 123.5))

    def test_launcher_requires_system_and_active_enrolled_child_before_scheduling(self):
        for caller, selected in ((fixtures.SID, 7), ("S-1-5-18", None), ("S-1-5-18", 8)):
            with patch("ogk_agent.windows.current_sid", return_value=caller), patch(
                "ogk_agent.session_worker.active_child_session", return_value=selected
            ), patch("win32com.client.Dispatch") as dispatch:
                with self.assertRaises(PermissionError):
                    launch_child_tray(7, fixtures.SID, "isolated")
                dispatch.assert_not_called()

    def scheduled_task(self, stack):
        from ogk_agent.installation import tray_task_arguments
        root = Path("C:/Program Files/OpenGuardKids")
        stack.enter_context(patch("ogk_agent.windows.current_sid", return_value="S-1-5-18"))
        select = stack.enter_context(patch("ogk_agent.session_worker.active_child_session", return_value=7))
        stack.enter_context(patch("ogk_agent.installation.protected_installation", return_value=root))
        scheduler = stack.enter_context(patch("win32com.client.Dispatch")).return_value
        get_task = scheduler.GetFolder.return_value.GetTask
        task = get_task.return_value
        task.Enabled = True
        task.Definition.Principal.UserId = fixtures.SID
        task.Definition.Principal.LogonType = 3
        task.Definition.Principal.RunLevel = 0
        task.Definition.Settings.AllowDemandStart = True
        task.Definition.Settings.MultipleInstances = 2
        task.Definition.Actions.Count = 1
        action = task.Definition.Actions.Item.return_value
        action.Type = 0
        action.Path = str(root / "OpenGuardKids.exe")
        action.WorkingDirectory = str(root)
        action.Arguments = tray_task_arguments(root, "isolated")
        return get_task, task, action, select

    def test_recovery_requests_the_interactive_task_for_exact_child_sid_and_session(self):
        import win32security
        with ExitStack() as stack:
            get_task, task, _, _ = self.scheduled_task(stack)
            task.Definition.Principal.UserId = r"LAB\child"
            sid = win32security.ConvertStringSidToSid(fixtures.SID)
            lookup = stack.enter_context(patch("win32security.LookupAccountName", return_value=(sid, "LAB", 1)))
            launch_child_tray(7, fixtures.SID, "isolated")
            lookup.assert_called_once_with(None, r"LAB\child")
            get_task.assert_called_once_with("OpenGuardKidsVisibleTray")
            task.RunEx.assert_called_once_with(None, 0xC, 7, fixtures.SID)

    def test_recovery_refuses_tampered_task_or_session_switch(self):
        for changed in ("wrong_user", "elevated", "other_action", "disabled", "allow_duplicates", "session_switch"):
            with self.subTest(changed=changed), ExitStack() as stack:
                _, task, action, select = self.scheduled_task(stack)
                if changed == "wrong_user":
                    task.Definition.Principal.UserId = "S-1-5-18"
                elif changed == "elevated":
                    task.Definition.Principal.RunLevel = 1
                elif changed == "other_action":
                    action.Arguments = "viewer"
                elif changed == "disabled":
                    task.Enabled = False
                elif changed == "allow_duplicates":
                    task.Definition.Settings.MultipleInstances = 0
                else:
                    select.side_effect = [7, 8]
                with self.assertRaises(PermissionError):
                    launch_child_tray(7, fixtures.SID, "isolated")
                task.RunEx.assert_not_called()

    def test_accepted_scheduler_request_without_a_visible_tray_exhausts_budget(self):
        cache = Mock()
        cache.get.return_value = {}
        recovery = TrayRecovery(fixtures.SID, "isolated", cache)
        with patch("ogk_agent.tray_recovery.launch_child_tray") as launch:
            for now in (100, 104, 111, 122):
                self.assertEqual(recovery.update(7, True, False, now), "recovering")
            self.assertEqual(recovery.update(7, True, False, 200), "unavailable")
            self.assertEqual(recovery.update(7, True, False, 210), "unavailable")
            self.assertEqual(launch.call_count, 3)
            self.assertEqual(recovery.attempts, 3)
            self.assertTrue(recovery.exhausted)

    def test_retry_budget_rearms_only_after_a_minute_of_continuous_visibility(self):
        cache = Mock()
        cache.get.return_value = {"session_id": 7, "attempts": 3, "exhausted": True}
        recovery = TrayRecovery(fixtures.SID, "isolated", cache)
        with patch("ogk_agent.tray_recovery.launch_child_tray", return_value=Mock()) as launch:
            recovery.update(7, True, True, 100)
            recovery.update(7, True, True, 159)
            self.assertEqual(recovery.update(7, True, False, 160), "unavailable")
            self.assertTrue(recovery.exhausted)
            launch.assert_not_called()
            recovery.update(7, True, True, 170)
            recovery.update(7, True, True, 230)
            self.assertFalse(recovery.exhausted)
            self.assertEqual(recovery.update(7, True, False, 231), "recovering")
            launch.assert_called_once_with(7, fixtures.SID, "isolated")
