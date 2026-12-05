"""Startup/shortcut routing regressions; Windows effects are mocked."""

from contextlib import ExitStack
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch

from ogk_agent import launcher
from ogk_agent.enrollment import request_pairing


class LauncherTests(TestCase):
    def test_pairing_uses_windowed_executable_and_requests_uac(self):
        root = Path("C:/Program Files/OpenGuardKids")
        with ExitStack() as stack:
            stack.enter_context(patch("ogk_agent.enrollment.current_sid", return_value="child"))
            stack.enter_context(patch("ogk_agent.enrollment.standard_account"))
            stack.enter_context(patch("ogk_agent.windows.interactive_session_matches", return_value=True))
            stack.enter_context(patch("ogk_agent.enrollment.installed_child_sid", return_value=None))
            stack.enter_context(patch("ogk_agent.launcher.service_start_configuration", return_value=2))
            stack.enter_context(patch("ogk_agent.enrollment.installation_dir", return_value=root))
            uac = stack.enter_context(patch("ctypes.windll.shell32.ShellExecuteW", return_value=33))
            self.assertTrue(request_pairing()["pairing_window_requested"])
            uac.assert_called_once_with(None, "runas", str(root / "OpenGuardKids.exe"), "--pair-device", str(root), 1)

    def test_postinstall_targets_desktop_owner_with_limited_token(self):
        root = Path("C:/Program Files/OpenGuardKids")
        with ExitStack() as stack:
            stack.enter_context(patch("ogk_agent.installation.require_admin"))
            stack.enter_context(patch("ogk_agent.installation.protected_installation", return_value=root))
            stack.enter_context(patch("ogk_agent.launcher.process_session_id", return_value=2))
            owner = stack.enter_context(patch("ogk_agent.windows.primary_session_sid", return_value="child"))
            scheduler = stack.enter_context(patch("win32com.client.Dispatch")).return_value
            with self.assertRaises(launcher.LauncherError):
                launcher.open_interactive_ui("another-user")
            scheduler.Connect.assert_not_called()
            launcher.open_interactive_ui("child")
            folder = scheduler.GetFolder.return_value
            task = scheduler.NewTask.return_value
            self.assertEqual((task.Principal.UserId, task.Principal.LogonType, task.Principal.RunLevel), ("child", 3, 0))
            action = task.Actions.Create.return_value
            self.assertEqual((action.Path, action.Arguments), (str(root / "OpenGuardKids.exe"), "--open-ui"))
            folder.RegisterTaskDefinition.return_value.RunEx.assert_called_once_with(None, 12, 2, "child")
            folder.DeleteTask.assert_called_once()
            owner.side_effect = ["child", "different-session-owner"]
            with self.assertRaises(launcher.LauncherError):
                launcher.open_interactive_ui("child")
            self.assertEqual(folder.RegisterTaskDefinition.return_value.RunEx.call_count, 1)

    def viewer_launch(self, stack):
        stack.enter_context(patch("ctypes.windll.shell32.IsUserAnAdmin", return_value=False))
        stack.enter_context(patch("ogk_agent.windows.current_sid", return_value="S-1-5-21-1-2-3-1000"))
        stack.enter_context(patch("ogk_agent.installation.installed_child_sid", return_value=None))
        stack.enter_context(patch("ogk_agent.launcher.select_mode", return_value="view"))
        stack.enter_context(patch("ogk_agent.launcher.notify_existing", return_value=False))
        handle = Mock()
        stack.enter_context(patch("ogk_agent.enrollment.companion_instance_guard", return_value=(handle, False)))
        return stack.enter_context(patch("ogk_agent.tray.ChildTray")), handle

    def test_unpaired_viewer_opens_ui_without_uac_or_service_start(self):
        with ExitStack() as stack:
            tray, handle = self.viewer_launch(stack)
            service = stack.enter_context(patch("ogk_agent.installation.start_service"))
            uac = stack.enter_context(patch("ctypes.windll.shell32.ShellExecuteW"))
            launcher.launch_gui(["--open-ui"])
            self.assertEqual(tray.call_args.kwargs["mode"], "view")
            self.assertTrue(tray.call_args.kwargs["open_ui"])
            self.assertEqual(tray.call_args.kwargs["port"], 0)
            self.assertIs(tray.call_args.kwargs["on_pair"], request_pairing)
            tray.return_value.run.assert_called_once_with()
            handle.Close.assert_called_once_with()
            service.assert_not_called()
            uac.assert_not_called()

    def test_administrator_membership_routes_to_viewer_without_refusing_ui(self):
        sid = "S-1-5-21-1-2-3-1000"
        with patch("ogk_agent.enrollment.standard_account", side_effect=ValueError("Administrators")), patch("ogk_agent.windows.interactive_session_matches") as session:
            self.assertEqual(launcher.select_mode(sid, sid), "view")
            session.assert_not_called()

    def test_secondary_runas_is_view_only_even_for_enrolled_standard_sid(self):
        sid = "S-1-5-21-1-2-3-1000"
        with patch("ogk_agent.enrollment.standard_account"), patch("ogk_agent.windows.interactive_session_matches", return_value=False):
            self.assertEqual(launcher.select_mode(sid, sid), "view")

    def test_disabled_service_keeps_even_true_child_session_in_non_enforcing_view_mode(self):
        sid = "S-1-5-21-1-2-3-1000"
        with patch("ogk_agent.enrollment.standard_account"), patch("ogk_agent.windows.interactive_session_matches", return_value=True), patch("ogk_agent.launcher.service_start_configuration", return_value=4):
            self.assertEqual(launcher.select_mode(sid, sid), "view")

    def test_explicit_newly_paired_activation_rechecks_eligibility_then_closes_viewer_only(self):
        host = Mock(mode="view")
        host.stopped.is_set.return_value = False
        with patch("ogk_agent.windows.current_sid", return_value="caller"), patch("ogk_agent.installation.installed_child_sid", return_value="caller"), patch("ogk_agent.launcher.select_mode", return_value="child") as choose, patch("ogk_agent.installation.start_service") as start:
            self.assertTrue(launcher.request_child_relaunch(host))
            choose.assert_called_once_with("caller", "caller")
            self.assertIs(host.relaunch_child, True)
            host._close.assert_called_once_with()
            start.assert_not_called()

    def test_explicit_viewer_activation_cannot_promote_unrelated_admin_or_disabled_session(self):
        host = Mock(mode="view")
        host.stopped.is_set.return_value = False
        with patch("ogk_agent.windows.current_sid", return_value="caller"), patch("ogk_agent.installation.installed_child_sid", return_value="child"), patch("ogk_agent.launcher.select_mode", return_value="view"), patch("ogk_agent.installation.start_service") as start:
            self.assertFalse(launcher.request_child_relaunch(host))
            host._close.assert_not_called()
            start.assert_not_called()

    def test_requested_child_relaunch_occurs_after_old_viewer_run_and_instance_guard_release(self):
        order = []
        with ExitStack() as stack:
            tray, handle = self.viewer_launch(stack)
            tray.return_value.relaunch_child = True
            tray.return_value.run.side_effect = lambda: order.append("viewer-closed")
            handle.Close.side_effect = lambda: order.append("guard-released")
            spawn = stack.enter_context(patch("ogk_agent.launcher.spawn_child", side_effect=lambda *args, **kwargs: order.append("new-child-process")))
            launcher.launch_gui(["--open-ui"])
            self.assertEqual(order, ["viewer-closed", "guard-released", "new-child-process"])
            self.assertTrue(spawn.call_args.kwargs["open_ui"])

    def test_unrelated_sid_is_view_only_without_inspecting_child_account(self):
        with patch("ogk_agent.enrollment.standard_account") as standard:
            self.assertEqual(launcher.select_mode("caller", "other-child"), "view")
            standard.assert_not_called()

    def test_shortcut_activates_existing_host_without_duplicate_or_service(self):
        with ExitStack() as stack:
            tray, handle = self.viewer_launch(stack)
            existing = stack.enter_context(patch("ogk_agent.launcher.notify_existing", return_value=True))
            service = stack.enter_context(patch("ogk_agent.installation.start_service"))
            launcher.launch_gui(["--open-ui"])
            existing.assert_called_once()
            tray.assert_not_called()
            handle.Close.assert_not_called()
            service.assert_not_called()

    def test_concurrent_shortcut_waits_for_guard_owner_then_activates_once(self):
        with ExitStack() as stack:
            tray, _ = self.viewer_launch(stack)
            stack.enter_context(patch("ogk_agent.enrollment.companion_instance_guard", return_value=(None, True)))
            existing = stack.enter_context(patch("ogk_agent.launcher.notify_existing", side_effect=[False, True]))
            launcher.launch_gui(["--open-ui"])
            self.assertEqual(existing.call_count, 2)
            self.assertEqual(existing.call_args.kwargs["attempts"], 30)
            tray.assert_not_called()

    def test_child_shortcut_spawns_real_tray_argv_for_kernel_ipc_attestation(self):
        with ExitStack() as stack:
            tray, _ = self.viewer_launch(stack)
            stack.enter_context(patch("ogk_agent.launcher.select_mode", return_value="child"))
            root = Path("C:/Program Files/OpenGuardKids")
            stack.enter_context(patch("ogk_agent.launcher.installation_dir", return_value=root))
            spawn = stack.enter_context(patch("ogk_agent.launcher.subprocess.Popen"))
            service = stack.enter_context(patch("ogk_agent.installation.start_service"))
            launcher.launch_gui(["--open-ui"])
            self.assertEqual(spawn.call_args.args[0][:2], [str(root / "OpenGuardKids.exe"), "tray"])
            self.assertIn("--open-ui", spawn.call_args.args[0])
            tray.assert_not_called()
            service.assert_not_called()

    def test_child_tray_can_open_after_exit_without_starting_service(self):
        with ExitStack() as stack:
            tray, handle = self.viewer_launch(stack)
            stack.enter_context(patch("ogk_agent.launcher.select_mode", return_value="child"))
            service = stack.enter_context(patch("ogk_agent.installation.start_service"))
            launcher.launch_gui(["tray", "--open-ui"])
            tray.return_value.run.assert_called_once_with()
            self.assertEqual(tray.call_args.kwargs["mode"], "child")
            self.assertTrue(tray.call_args.kwargs["open_ui"])
            service.assert_not_called()
            handle.Close.assert_called_once_with()

    def test_viewer_autostart_is_silent_without_ui_or_service(self):
        with ExitStack() as stack:
            tray, handle = self.viewer_launch(stack)
            service = stack.enter_context(patch("ogk_agent.installation.start_service"))
            launcher.launch_gui(["--autostart"])
            tray.assert_not_called()
            service.assert_not_called()
            handle.Close.assert_not_called()

    def test_pairing_is_explicit_and_refuses_disabled_service_before_uac(self):
        sid = "S-1-5-21-1-2-3-1000"
        with patch("ogk_agent.enrollment.current_sid", return_value=sid), patch("ogk_agent.enrollment.standard_account"), patch("ogk_agent.windows.interactive_session_matches", return_value=True), patch("ogk_agent.enrollment.installed_child_sid", return_value=None), patch("ogk_agent.launcher.service_start_configuration", return_value=4), patch("ctypes.windll.shell32.ShellExecuteW") as uac:
            with self.assertRaisesRegex(RuntimeError, "vô hiệu hóa"):
                request_pairing()
            uac.assert_not_called()

    def test_pairing_cannot_target_another_sid_or_secondary_desktop(self):
        with patch("ogk_agent.enrollment.current_sid", return_value="caller"), patch("ogk_agent.enrollment.standard_account"), patch("ogk_agent.windows.interactive_session_matches", return_value=False), patch("ctypes.windll.shell32.ShellExecuteW") as uac:
            with self.assertRaisesRegex(RuntimeError, "Đăng nhập trực tiếp"):
                request_pairing()
            uac.assert_not_called()

    def test_activation_rejects_foreign_executable_even_with_matching_class_sid_session(self):
        sid = "S-1-5-21-1-2-3-1000"
        with patch("ogk_agent.launcher.process_session_id", return_value=1), patch("ogk_agent.launcher.installation_dir", return_value=Path("C:/Program Files/OpenGuardKids")), patch("win32gui.RegisterWindowMessage", return_value=50000), patch("win32gui.EnumWindows", side_effect=lambda callback, _: callback(22, None)), patch("win32gui.GetClassName", return_value=launcher.instance_class_name(sid, 1)), patch("win32process.GetWindowThreadProcessId", return_value=(1, 99)), patch("ogk_agent.windows.process_identity", return_value=(sid, False)), patch("psutil.Process") as process, patch("win32gui.PostMessage") as post:
            process.return_value.exe.return_value = "C:/Users/Public/fake.exe"
            self.assertFalse(launcher.notify_existing(sid))
            post.assert_not_called()

    def test_activation_attests_exact_filtered_admin_viewer_and_grants_only_its_focus(self):
        sid = "S-1-5-21-1-2-3-1000"
        root = Path("C:/Program Files/OpenGuardKids")
        with patch("ogk_agent.launcher.process_session_id", return_value=1), patch("ogk_agent.launcher.installation_dir", return_value=root), patch("win32gui.RegisterWindowMessage", return_value=50000), patch("win32gui.EnumWindows", side_effect=lambda callback, _: callback(22, None)), patch("win32gui.GetClassName", return_value=launcher.instance_class_name(sid, 1)), patch("win32process.GetWindowThreadProcessId", return_value=(1, 99)), patch("ogk_agent.windows.process_identity", return_value=(sid, True)), patch("psutil.Process") as process, patch("win32gui.PostMessage") as post, patch("ctypes.windll.user32.AllowSetForegroundWindow") as allow:
            process.return_value.exe.return_value = str(root / "OpenGuardKids.exe")
            self.assertTrue(launcher.notify_existing(sid))
            allow.assert_called_once_with(99)
            post.assert_called_once_with(22, 50000, 0, 0)
