"""WTS/RunAs and in-flight shutdown regressions; all Windows actions mocked."""

from collections import deque
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
import threading
from unittest import TestCase
from unittest.mock import Mock, patch

from ogk_agent.tray import ChildTray
from ogk_agent.windows import lock_workstation, primary_session_sid, validate_companion_process

CHILD = "S-1-5-21-1000"
PARENT = "S-1-5-21-2000"


class PrimarySessionTests(TestCase):
    def session_fixture(self, stack, *, session=1, state=0, user="Parent", domain="Host", sid=PARENT):
        stack.enter_context(patch("ogk_agent.windows.require_windows"))
        stack.enter_context(patch("win32ts.ProcessIdToSessionId", return_value=session))
        query = stack.enter_context(patch("win32ts.WTSQuerySessionInformation", side_effect=lambda server, index, kind: {8: state, 5: user, 7: domain}[kind]))
        lookup = stack.enter_context(patch("win32security.LookupAccountName", return_value=(Mock(), domain, 1)))
        stack.enter_context(patch("win32security.ConvertSidToStringSid", return_value=sid))
        return query, lookup

    def test_primary_owner_comes_from_wts_logon_not_secondary_process_token(self):
        with ExitStack() as stack:
            query, lookup = self.session_fixture(stack)
            token = stack.enter_context(patch("ogk_agent.windows.process_identity", return_value=(CHILD, False)))
            self.assertEqual(primary_session_sid(123), PARENT)
            lookup.assert_called_once_with(None, "Host\\Parent")
            token.assert_not_called()
            self.assertEqual(query.call_count, 3)

    def test_session_zero_disconnected_and_unresolved_owner_are_rejected(self):
        for values in ({"session": 0}, {"state": 4}, {"user": ""}, {"domain": ""}):
            with self.subTest(values=values), ExitStack() as stack:
                self.session_fixture(stack, **values)
                self.assertIsNone(primary_session_sid(123))
        with ExitStack() as stack:
            self.session_fixture(stack)
            import pywintypes
            stack.enter_context(patch("win32security.LookupAccountName", side_effect=pywintypes.error(1332, "LookupAccountName", "No mapping")))
            self.assertIsNone(primary_session_sid(123))
        for value in (0, -1, True, None):
            self.assertIsNone(primary_session_sid(value))

    def test_valid_protected_child_process_still_requires_matching_primary_owner(self):
        expected = Path("C:/Program Files/OpenGuardKids/OpenGuardKids.exe").resolve()
        with ExitStack() as stack:
            stack.enter_context(patch("ogk_agent.windows.process_identity", return_value=(CHILD, False)))
            stack.enter_context(patch("ogk_agent.config.known_folder", return_value=expected.parent.parent))
            process = stack.enter_context(patch("ogk_agent.windows.psutil.Process")).return_value
            process.exe.return_value = str(expected)
            process.cmdline.return_value = [str(expected), "tray"]
            owner = stack.enter_context(patch("ogk_agent.windows.primary_session_sid", return_value=PARENT))
            self.assertFalse(validate_companion_process(123, CHILD, expected))
            owner.return_value = CHILD
            self.assertTrue(validate_companion_process(123, CHILD, expected))
            owner.return_value = None
            self.assertFalse(validate_companion_process(123, CHILD, expected))

    def test_central_lock_wrapper_denies_secondary_identity_without_calling_windows(self):
        with patch("ogk_agent.windows.require_windows"), patch("ogk_agent.windows.current_sid", return_value=CHILD), patch("ogk_agent.windows.primary_session_sid", return_value=PARENT), patch("ctypes.windll.user32.LockWorkStation") as lock:
            with self.assertRaises(PermissionError):
                lock_workstation()
            lock.assert_not_called()

    def test_central_lock_wrapper_preserves_legitimate_owner_lock_behavior(self):
        with patch("ogk_agent.windows.require_windows"), patch("ogk_agent.windows.current_sid", return_value=CHILD), patch("ogk_agent.windows.primary_session_sid", return_value=CHILD), patch("ctypes.windll.user32.LockWorkStation", return_value=True) as lock:
            lock_workstation()
            lock.assert_called_once()


class TraySessionSafetyTests(TestCase):
    def tray(self):
        tray = ChildTray.__new__(ChildTray)
        tray.child_sid = CHILD
        tray.ipc_name = "mock-session-safety"
        tray.icon_visible = True
        tray.stopped = threading.Event()
        tray.lock = threading.Lock()
        tray.pending_notices = deque(maxlen=8)
        tray._popup_seen = {}
        tray.gui = Mock()
        tray.con = SimpleNamespace(WM_CLOSE=16)
        tray.hwnd = 123
        tray.worker = None
        tray.bridge = Mock()
        tray.child_window = Mock()
        return tray

    def pulse_fixture(self, stack):
        locked = Mock(return_value=False)
        owner = stack.enter_context(patch("ogk_agent.tray.primary_session_sid", return_value=CHILD))
        request = stack.enter_context(patch("ogk_agent.tray.request", return_value={"lock_required": True}))
        lock = stack.enter_context(patch("ctypes.windll.user32.LockWorkStation"))
        return owner, request, lock, locked

    def test_secondary_logon_tray_never_sends_health_pulse_or_locks(self):
        tray = self.tray()
        with ExitStack() as stack:
            owner, request, lock, _ = self.pulse_fixture(stack)
            owner.return_value = PARENT
            tray._pulse()
            request.assert_not_called()
            lock.assert_not_called()
        self.assertTrue(tray.stopped.is_set())
        self.assertFalse(tray.icon_visible)
        tray.gui.PostMessage.assert_called_once_with(tray.hwnd, 16, 0, 0)

    def test_shutdown_during_pipe_request_discards_inflight_lock_response(self):
        tray = self.tray()
        with ExitStack() as stack:
            _, request, lock, _ = self.pulse_fixture(stack)
            def response(*args, **kwargs):
                tray.stopped.set()
                return {"lock_required": True, "notices": [{"title": "stale"}]}
            request.side_effect = response
            tray._pulse()
            lock.assert_not_called()
        self.assertFalse(tray.pending_notices)

    def test_primary_owner_switch_during_request_discards_response_and_closes_tray(self):
        tray = self.tray()
        with ExitStack() as stack:
            owner, request, lock, _ = self.pulse_fixture(stack)
            owner.side_effect = [CHILD, PARENT]
            tray._pulse()
            request.assert_called_once()
            lock.assert_not_called()
        self.assertTrue(tray.stopped.is_set())
        tray.gui.PostMessage.assert_called_once()

    def test_unavailable_wts_owner_retries_without_closing_child_window(self):
        tray = self.tray()
        with ExitStack() as stack:
            owner, request, lock, _ = self.pulse_fixture(stack)
            owner.side_effect = [None, CHILD, CHILD]
            observations = []

            def check_iteration(_):
                observations.append(request.call_count)
                if len(observations) == 2:
                    tray.stopped.set()

            tray.stopped.wait = Mock(side_effect=check_iteration)
            tray._pulse()
            lock.assert_not_called()
        self.assertEqual(observations, [0, 1])
        self.assertTrue(tray.icon_visible)
        tray.gui.PostMessage.assert_not_called()
        tray.child_window.close.assert_not_called()
        tray.child_window.focus.assert_not_called()

    def test_unverified_session_during_pulse_ignores_notice_without_closing_window(self):
        tray = self.tray()
        with ExitStack() as stack:
            owner, request, lock, _ = self.pulse_fixture(stack)
            owner.side_effect = [CHILD, None]
            request.return_value = {"notices": [{"title": "Sắp đến giờ nghỉ", "message": "Còn 5 phút"}]}
            tray.stopped.wait = Mock(side_effect=lambda _: tray.stopped.set())
            tray._pulse()
            lock.assert_not_called()
        self.assertFalse(tray.pending_notices)
        self.assertTrue(tray.icon_visible)
        tray.gui.PostMessage.assert_not_called()
        tray.child_window.close.assert_not_called()

    def test_tray_ignores_lock_response_and_never_calls_os_lock(self):
        tray = self.tray()
        with ExitStack() as stack:
            owner, request, lock, _ = self.pulse_fixture(stack)
            tray.stopped.wait = Mock(side_effect=lambda _: tray.stopped.set())
            tray._pulse()
            self.assertEqual(owner.call_count, 2)
            request.assert_called_once()
            lock.assert_not_called()
        self.assertTrue(tray.stopped.is_set())

    def test_tray_sends_no_enforcement_measurements(self):
        tray = self.tray()
        with ExitStack() as stack:
            _, request, lock, _ = self.pulse_fixture(stack)
            tray.stopped.wait = Mock(side_effect=lambda _: tray.stopped.set())
            tray._pulse()
            self.assertEqual(request.call_args.args[1], {"op": "pulse", "icon_visible": True})
            lock.assert_not_called()

    def test_child_tray_keeps_notices_without_acting_on_lock_response(self):
        tray = self.tray()
        with ExitStack() as stack:
            owner, request, lock, _ = self.pulse_fixture(stack)
            request.return_value = {"lock_required": True, "notices": [{"title": "Sắp đến giờ nghỉ", "message": "Còn 5 phút"}]}
            tray.stopped.wait = Mock(side_effect=lambda _: tray.stopped.set())
            tray._pulse()
            self.assertEqual(owner.call_count, 2)
            request.assert_called_once()
            lock.assert_not_called()
            self.assertEqual([content for _, content in tray.pending_notices], [("Sắp đến giờ nghỉ", "Còn 5 phút")])

    def test_run_rejects_wts_owner_mismatch_before_icon_bridge_or_worker(self):
        tray = self.tray()
        tray._add_icon = Mock()
        with patch("ogk_agent.tray.current_sid", return_value=CHILD), patch("ogk_agent.installation.installed_child_sid", return_value=CHILD), patch("ogk_agent.tray.process_is_elevated", return_value=False), patch("ogk_agent.tray.interactive_session_matches", return_value=False):
            with self.assertRaisesRegex(RuntimeError, "RunAs"):
                tray.run()
        tray._add_icon.assert_not_called()
        tray.bridge.start.assert_not_called()
        tray.bridge.close.assert_called_once()
        self.assertIsNone(tray.worker)
