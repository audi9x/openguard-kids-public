"""Exit/startup regressions with Win32, browser, IPC and Service fully mocked."""

from collections import deque
from contextlib import ExitStack
import threading
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import pywintypes

from ogk_agent.tray import ChildTray


class TrayLifecycleTests(TestCase):
    def tray(self):
        tray = ChildTray.__new__(ChildTray)
        tray.mode, tray.open_ui = "view", False
        tray.stopped = threading.Event()
        tray.lock = threading.Lock()
        tray.icon_visible = True
        tray._closing = False
        tray._icon_registered = True
        tray._next_icon_retry = 0
        tray._next_popup_at = 0
        tray.pending_notices = deque()
        tray._timer_active = True
        tray._window_destroyed = False
        tray.hwnd = 123
        tray.gui = Mock()
        tray.gui.NIM_DELETE = 2
        tray.con = SimpleNamespace(WM_CLOSE=16)
        tray.child_window, tray.bridge, tray.worker = Mock(), Mock(), Mock()
        tray._kill_timer = Mock()
        tray._cleanup_diagnostic = Mock()
        tray._add_icon = Mock()
        tray._notify = Mock()
        return tray

    def run_guard(self, stack):
        stack.enter_context(patch("ogk_agent.tray.current_sid", return_value="filtered-admin-sid"))
        stack.enter_context(patch("ogk_agent.tray.process_is_elevated", return_value=False))
        stack.enter_context(patch("ctypes.windll.user32.SetTimer", return_value=1))

    def test_exit_deletes_icon_and_timer_before_destroy_and_repeated_close_is_noop(self):
        tray = self.tray()
        order = []
        tray._kill_timer.side_effect = lambda: order.append("timer")
        tray.gui.Shell_NotifyIcon.side_effect = lambda *args: order.append("icon")
        tray.gui.DestroyWindow.side_effect = lambda hwnd: order.append("destroy")
        with patch("ogk_agent.tray.request") as request:
            tray._close()
            tray._close()
            tray._cleanup()
            request.assert_not_called()
        self.assertEqual(order, ["timer", "icon", "destroy"])
        self.assertEqual(tray.hwnd, 0)
        tray._cleanup_diagnostic.assert_not_called()

    def test_actual_notifyicon_pywin_error_cannot_turn_normal_exit_into_startup_failure(self):
        tray = self.tray()
        error = pywintypes.error(-2147467259, "Shell_NotifyIcon", "Unspecified error")
        tray.gui.Shell_NotifyIcon.side_effect = error
        tray.gui.PumpMessages.side_effect = tray._close
        with ExitStack() as stack:
            self.run_guard(stack)
            tray.run()
        tray._cleanup_diagnostic.assert_called_once_with("icon-delete", error)
        tray.gui.DestroyWindow.assert_called_once_with(123)
        tray.child_window.close.assert_called_once()
        tray.bridge.close.assert_called_once()
        tray.worker.join.assert_called_once_with(timeout=3)

    def test_cleanup_failures_are_independent_and_never_skip_other_resources(self):
        tray = self.tray()
        failures = [OSError("private data must not be logged"), RuntimeError("close failure"), pywintypes.error(5, "wait", "denied")]
        tray.child_window.close.side_effect = failures[0]
        tray.bridge.close.side_effect = failures[1]
        tray.worker.join.side_effect = failures[2]
        tray._cleanup()
        self.assertEqual([call.args[0] for call in tray._cleanup_diagnostic.call_args_list],
                         ["child-window-close", "bridge-close", "worker-join"])
        tray.gui.DestroyWindow.assert_called_once_with(123)
        tray.gui.Shell_NotifyIcon.assert_called_once_with(2, (123, 0))

    def test_primary_startup_failure_is_not_replaced_by_cleanup_failure(self):
        tray = self.tray()
        original = RuntimeError("actual startup failure")
        tray._add_icon.side_effect = original
        tray.bridge.close.side_effect = pywintypes.error(5, "bridge", "denied")
        with ExitStack() as stack:
            self.run_guard(stack)
            with self.assertRaises(RuntimeError) as raised:
                tray.run()
        self.assertIs(raised.exception, original)
        tray.child_window.close.assert_called_once()
        tray.worker.join.assert_called_once_with(timeout=3)
        tray.gui.DestroyWindow.assert_called_once()

    def test_already_destroyed_window_does_not_receive_terminal_shell_calls(self):
        tray = self.tray()
        tray._destroy()
        tray._cleanup()
        tray.gui.Shell_NotifyIcon.assert_not_called()
        tray._kill_timer.assert_not_called()
        tray.gui.DestroyWindow.assert_not_called()
        tray.gui.PostQuitMessage.assert_called_once_with(0)

    def test_only_invalid_window_terminal_destroy_is_benign_other_error_is_logged(self):
        tray = self.tray()
        tray.gui.DestroyWindow.side_effect = pywintypes.error(1400, "DestroyWindow", "Invalid window")
        tray._destroy_window()
        tray._cleanup_diagnostic.assert_not_called()
        tray = self.tray()
        denied = pywintypes.error(5, "DestroyWindow", "Denied")
        tray.gui.DestroyWindow.side_effect = denied
        tray._destroy_window()
        tray._cleanup_diagnostic.assert_called_once_with("window-destroy", denied)
        tray.gui.PostQuitMessage.assert_called_once_with(0)

    def test_timer_and_explorer_callbacks_after_close_cannot_recreate_icon(self):
        tray = self.tray()
        tray._close()
        tray.pending_notices = [{"title": "stale", "message": "stale"}]
        tray._timer()
        tray._explorer_ready()
        tray._add_icon.assert_not_called()
        tray._notify.assert_not_called()

    def test_taskbar_restart_retries_icon_without_closing_open_child_window(self):
        tray = self.tray()
        error = pywintypes.error(1400, "Shell_NotifyIcon", "Taskbar restarting")

        def restored():
            tray._icon_registered = tray.icon_visible = True

        tray._add_icon.side_effect = error
        with patch("ogk_agent.tray.time.monotonic", return_value=100) as now:
            tray._explorer_ready()
            self.assertFalse(tray.icon_visible)
            now.return_value = 104
            tray._timer()
            self.assertEqual(tray._add_icon.call_count, 1)
            now.return_value = 105
            tray._add_icon.side_effect = restored
            tray._timer()
            self.assertTrue(tray.icon_visible)
        tray._cleanup_diagnostic.assert_called_once_with("explorer-icon-add", error)
        tray.gui.DestroyWindow.assert_not_called()
        tray.child_window.close.assert_not_called()
        tray.child_window.focus.assert_not_called()
        tray.bridge.close.assert_not_called()
        self.assertFalse(tray.stopped.is_set())

    def test_shell_not_ready_on_child_logon_retries_inside_message_loop(self):
        tray = self.tray()
        tray.mode = "child"
        tray.icon_visible = tray._icon_registered = False
        shell_not_ready = pywintypes.error(-2147467259, "Shell_NotifyIcon", "Explorer not ready")

        def add_icon():
            if tray._add_icon.call_count == 1:
                raise shell_not_ready
            tray.icon_visible = tray._icon_registered = True

        def pump():
            self.assertFalse(tray.icon_visible)
            tray._timer()
            self.assertTrue(tray.icon_visible)

        tray._add_icon.side_effect = add_icon
        tray.gui.PumpMessages.side_effect = pump
        with ExitStack() as stack:
            self.run_guard(stack)
            stack.enter_context(patch("ogk_agent.installation.installed_child_sid", return_value="filtered-admin-sid"))
            stack.enter_context(patch("ogk_agent.tray.interactive_session_matches", return_value=True))
            stack.enter_context(patch("ogk_agent.tray.process_identity", return_value=("filtered-admin-sid", False)))
            stack.enter_context(patch("ogk_agent.tray.threading.Thread", return_value=Mock()))
            tray.run()
        self.assertEqual(tray._add_icon.call_count, 2)
        tray._cleanup_diagnostic.assert_called_once_with("startup-icon-add", shell_not_ready)

    def test_notification_failure_leaves_window_and_bridge_open(self):
        tray = self.tray()
        error = pywintypes.error(1400, "Shell_NotifyIcon", "Notification unavailable")
        tray._notify.side_effect = error
        tray.pending_notices.append((100, ("Sắp đến giờ nghỉ", "Còn 5 phút")))
        with patch("ogk_agent.tray.time.monotonic", return_value=101):
            tray._timer()
            tray._timer()
        tray._notify.assert_called_once_with("Sắp đến giờ nghỉ", "Còn 5 phút")
        tray._cleanup_diagnostic.assert_called_once_with("icon-notify", error)
        tray.gui.DestroyWindow.assert_not_called()
        tray.child_window.close.assert_not_called()
        tray.bridge.close.assert_not_called()
        self.assertFalse(tray.stopped.is_set())

    def test_never_added_icon_is_not_deleted_after_genuine_startup_failure(self):
        tray = self.tray()
        tray._timer_active = tray._icon_registered = False
        original = pywintypes.error(5, "Shell_NotifyIcon", "Denied")
        tray._add_icon.side_effect = original
        with ExitStack() as stack:
            self.run_guard(stack)
            with self.assertRaises(pywintypes.error) as raised:
                tray.run()
        self.assertIs(raised.exception, original)
        tray.gui.Shell_NotifyIcon.assert_not_called()
        tray.bridge.close.assert_called_once()

    def test_not_started_thread_join_does_not_mask_original_startup_failure(self):
        tray = self.tray()
        original = RuntimeError("Actual startup failure")
        tray._add_icon.side_effect = original
        tray.worker.join.side_effect = RuntimeError("cannot join thread before it is started")
        with ExitStack() as stack:
            self.run_guard(stack)
            with self.assertRaises(RuntimeError) as raised:
                tray.run()
        self.assertIs(raised.exception, original)
        tray._cleanup_diagnostic.assert_called_once()
        self.assertEqual(tray._cleanup_diagnostic.call_args.args[0], "worker-join")

    def test_stale_hwnd_is_not_used_for_shell_delete_or_double_destroy(self):
        tray = self.tray()
        tray.gui.IsWindow.return_value = False
        tray._close()
        tray._cleanup()
        tray.gui.Shell_NotifyIcon.assert_not_called()
        tray.gui.DestroyWindow.assert_not_called()

    def test_late_child_callback_after_stop_never_posts_to_destroyed_window(self):
        tray = self.tray()
        tray.pending_windows, tray.pending_notices = [], []
        tray.stopped.set()
        tray._child_ready(999)
        tray._child_error("stale")
        tray.gui.PostMessage.assert_not_called()
        self.assertEqual(tray.pending_notices, [])

    def test_destroy_failure_during_normal_exit_signals_quit_and_finishes_cleanup(self):
        tray = self.tray()
        denied = pywintypes.error(5, "DestroyWindow", "Denied")
        tray.gui.DestroyWindow.side_effect = denied
        tray.gui.PumpMessages.side_effect = tray._close
        with ExitStack() as stack:
            self.run_guard(stack)
            tray.run()
        tray.gui.PostQuitMessage.assert_called_once_with(0)
        tray.bridge.close.assert_called_once()
        tray.child_window.close.assert_called_once()
        self.assertTrue(tray.stopped.is_set())

    def test_window_state_query_failure_cannot_mask_primary_startup_error(self):
        tray = self.tray()
        original = RuntimeError("Original startup error")
        tray._add_icon.side_effect = original
        tray.gui.IsWindow.side_effect = pywintypes.error(5, "IsWindow", "Denied")
        with ExitStack() as stack:
            self.run_guard(stack)
            with self.assertRaises(RuntimeError) as raised:
                tray.run()
        self.assertIs(raised.exception, original)
        tray.bridge.close.assert_called_once()
        tray.child_window.close.assert_called_once()
        tray.worker.join.assert_called_once_with(timeout=3)
        tray.gui.PostQuitMessage.assert_called_once_with(0)
