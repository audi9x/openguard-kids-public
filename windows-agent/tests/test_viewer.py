"""Viewer capability/loopback tests; no Service, browser, UAC or enforcement."""

from contextlib import ExitStack, contextmanager
import http.client
import json
from pathlib import Path
import shutil
import threading
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from ogk_agent.bridge import ChildBridge, NO_TRANSLATE_META, agent_child_html
from ogk_agent.tray import ChildTray
from ogk_agent.viewer_status import public_capabilities, read_only_agent_status, service_state
from ogk_agent.windows import process_is_elevated

TEST_TEMP = Path(__file__).resolve().parent.parent / ".tmp"


class ViewerStatusTests(TestCase):
    def fixture(self, stack, *, admin=False, enrolled=None, owner=True, state="stopped"):
        stack.enter_context(patch("ogk_agent.viewer_status.service_state", return_value=state))
        stack.enter_context(patch("ogk_agent.viewer_status.current_sid", return_value="S-1-5-21-1000"))
        stack.enter_context(patch("ogk_agent.viewer_status.process_identity", return_value=("S-1-5-21-1000", admin)))
        stack.enter_context(patch("ogk_agent.viewer_status.installed_child_sid", return_value=enrolled))
        stack.enter_context(patch("ogk_agent.viewer_status.interactive_session_matches", return_value=owner))

    def test_admin_view_is_available_without_child_data_or_fake_cloud_status(self):
        with ExitStack() as stack:
            self.fixture(stack, admin=True, enrolled="private-child-sid", state="stopped")
            status = read_only_agent_status()
        self.assertEqual(status["reason"], "admin_view")
        self.assertTrue(status["paired"])
        self.assertFalse(status["can_pair"])
        self.assertEqual(set(status), {"version", "service_state", "paired", "can_pair", "reason", "message"})
        self.assertNotIn("private-child-sid", json.dumps(status))
        self.assertNotIn("online", status)

    def test_pair_capability_only_for_unpaired_standard_primary_owner(self):
        for changes, expected, reason in (({}, True, "unpaired"), ({"admin": True}, False, "admin_view"),
                                         ({"owner": False}, False, "wrong_session"),
                                         ({"state": "disabled"}, False, "service_disabled"),
                                         ({"enrolled": "other-sid"}, False, "other_user")):
            with self.subTest(changes=changes), ExitStack() as stack:
                self.fixture(stack, **changes)
                status = read_only_agent_status()
                self.assertEqual(status["can_pair"], expected)
                self.assertEqual(status["reason"], reason)

    def test_public_projection_cannot_leak_private_snapshot_fields(self):
        value = public_capabilities({"version": "0.1.2", "service_state": "running", "paired": True,
                                     "can_pair": False, "reason": "admin_view", "device_id": "secret-device",
                                     "notice_history": ["private"], "message": "private child name"})
        self.assertNotIn("private", json.dumps(value))
        self.assertNotIn("device_id", value)

    def test_service_query_reads_state_without_start_or_reconfiguration(self):
        import win32service
        with patch("winreg.OpenKey"), patch("winreg.QueryValueEx", return_value=(2, 4)), patch("win32service.OpenSCManager", return_value=1), patch("win32service.OpenService", return_value=2), patch("win32service.QueryServiceStatus", return_value=(0, win32service.SERVICE_STOPPED)), patch("win32service.CloseServiceHandle") as close, patch("win32service.StartService") as start, patch("win32service.ChangeServiceConfig") as change:
            self.assertEqual(service_state(), "stopped")
            self.assertEqual(close.call_count, 2)
            start.assert_not_called()
            change.assert_not_called()

    def test_disabled_service_is_reported_and_never_opened_for_start(self):
        with patch("winreg.OpenKey"), patch("winreg.QueryValueEx", return_value=(4, 4)), patch("win32service.OpenSCManager") as manager:
            self.assertEqual(service_state(), "disabled")
            manager.assert_not_called()

    def test_token_elevation_is_not_admin_group_membership(self):
        with patch("ogk_agent.windows.require_windows"), patch("win32api.OpenProcess") as process, patch("win32security.OpenProcessToken") as token, patch("win32security.GetTokenInformation", return_value=0) as info:
            self.assertFalse(process_is_elevated(123))
            info.return_value = 1
            self.assertTrue(process_is_elevated(123))
            self.assertEqual(process.return_value.Close.call_count, 2)
            self.assertEqual(token.return_value.Close.call_count, 2)


class ViewerBridgeTests(TestCase):
    @contextmanager
    def bridge(self, *, on_pair=None, can_pair=False, mode="view"):
        directory = TEST_TEMP / ("viewer-" + uuid4().hex)
        directory.mkdir(parents=True)
        (directory / "index.html").write_text('<!doctype html><html lang="vi"><head><meta charset="UTF-8"><script type="module" src="/assets/app.js"></script></head><body>Trạng thái Agent</body></html>', encoding="utf-8")
        (directory / "assets").mkdir()
        (directory / "assets/app.js").write_bytes(b'const marker = "assets-stay-unchanged";')
        call = Mock(return_value={"device_id": "must-never-leak"})
        status = {"version": "0.1.2", "service_state": "stopped", "paired": False,
                  "can_pair": can_pair, "reason": "unpaired"}
        bridge = ChildBridge("not-a-real-pipe", directory, port=0, call=call, mode=mode,
                             status_provider=lambda: status, on_pair=on_pair)
        bridge.start()
        connection = http.client.HTTPConnection("127.0.0.1", bridge.port, timeout=5)
        try:
            connection.request("GET", "/bridge/session")
            response = connection.getresponse()
            cookie = response.getheader("Set-Cookie").split(";", 1)[0]
            session = json.loads(response.read())
            headers = {"Cookie": cookie, "Origin": bridge.origin, "X-CSRF-Token": session["csrf_token"],
                       "Content-Type": "application/json"}
            yield bridge, connection, session, headers, call
        finally:
            connection.close()
            bridge.close()
            shutil.rmtree(directory)

    def test_real_http_viewer_session_and_status_are_public_projection_only(self):
        with self.bridge() as (_, connection, session, headers, call):
            self.assertEqual(session["mode"], "viewer")
            self.assertEqual(session["agent"]["service_state"], "stopped")
            connection.request("GET", "/bridge/status", headers=headers)
            response = connection.getresponse()
            payload = json.loads(response.read())
            self.assertEqual(response.status, 200)
            self.assertNotIn("device_id", json.dumps(payload))
            call.assert_not_called()

    def test_real_http_agent_html_has_early_notranslate_without_modifying_bundle_or_api(self):
        with self.bridge() as (bridge, connection, _, headers, call):
            original = (bridge.frontend_dir / "index.html").read_bytes()
            for route in ("/", "/child?agent=1", "/child/apps"):
                connection.request("GET", route)
                response = connection.getresponse()
                raw = response.read()
                self.assertEqual(response.status, 200)
                self.assertEqual(len(raw), int(response.getheader("Content-Length")))
                self.assertIn(b'<html lang="vi" translate="no">', raw)
                self.assertIn(NO_TRANSLATE_META, raw)
                self.assertLess(raw.index(NO_TRANSLATE_META), raw.index(b'<script'))
                self.assertIn("Trạng thái Agent".encode(), raw)
            self.assertEqual((bridge.frontend_dir / "index.html").read_bytes(), original)
            self.assertNotIn(NO_TRANSLATE_META, original)
            connection.request("GET", "/assets/app.js")
            response = connection.getresponse()
            self.assertEqual(response.read(), b'const marker = "assets-stay-unchanged";')
            connection.request("GET", "/bridge/status", headers=headers)
            response = connection.getresponse()
            raw = response.read()
            self.assertNotIn(NO_TRANSLATE_META, raw)
            self.assertEqual(json.loads(raw)["mode"], "viewer")
            call.assert_not_called()

    def test_html_translation_hint_is_idempotent_and_preserves_existing_attributes(self):
        original = b'<html lang="vi" translate="yes" data-theme="light"><head></head><body>App</body></html>'
        updated = agent_child_html(original)
        self.assertIn(b'translate="no"', updated)
        self.assertIn(b'data-theme="light"', updated)
        self.assertEqual(updated.count(b'translate="no"'), 1)
        self.assertEqual(updated.count(NO_TRANSLATE_META), 1)
        self.assertEqual(agent_child_html(updated), updated)

    def test_viewer_denies_all_private_reads_and_writes_without_calling_pipe(self):
        with self.bridge() as (_, connection, _, headers, call):
            for endpoint in ("reports", "audit", "rules", "requests", "pulse"):
                connection.request("GET", "/bridge/" + endpoint, headers=headers)
                response = connection.getresponse()
                response.read()
                self.assertEqual(response.status, 403)
            connection.request("POST", "/bridge/requests", body='{}', headers=headers)
            response = connection.getresponse()
            response.read()
            self.assertEqual(response.status, 403)
            call.assert_not_called()

    def test_pairing_requires_explicit_csrf_valid_request_and_capability(self):
        pair = Mock(return_value={"pairing_window_requested": True})
        with self.bridge(on_pair=pair, can_pair=True) as (_, connection, session, headers, call):
            self.assertTrue(session["agent"]["can_pair"])
            pair.assert_not_called()
            invalid = {**headers, "X-CSRF-Token": "wrong"}
            connection.request("POST", "/bridge/pair", body='{}', headers=invalid)
            response = connection.getresponse()
            response.read()
            self.assertEqual(response.status, 403)
            pair.assert_not_called()
            connection.request("POST", "/bridge/pair", body='{}', headers=headers)
            response = connection.getresponse()
            payload = json.loads(response.read())
            self.assertEqual(response.status, 202)
            self.assertTrue(payload["pairing_window_requested"])
            pair.assert_called_once_with()
            call.assert_not_called()

    def test_pairing_without_callback_is_unavailable_not_implicit_uac(self):
        with self.bridge(can_pair=True) as (_, connection, session, headers, call):
            self.assertFalse(session["agent"]["can_pair"])
            connection.request("POST", "/bridge/pair", body='{}', headers=headers)
            response = connection.getresponse()
            response.read()
            self.assertEqual(response.status, 403)
            call.assert_not_called()

    def test_other_local_user_cannot_bootstrap_viewer_cookie(self):
        with self.bridge() as (_, connection, _, _, call):
            with patch("ogk_agent.windows.loopback_client_sid", return_value="other-sid"):
                connection.request("GET", "/bridge/session")
                response = connection.getresponse()
                response.read()
                self.assertEqual(response.status, 403)
                self.assertIsNone(response.getheader("Set-Cookie"))
            call.assert_not_called()

    def test_child_mode_keeps_existing_private_api_for_authenticated_child(self):
        with self.bridge(mode="child") as (_, connection, session, headers, call):
            self.assertEqual(session["mode"], "child")
            connection.request("GET", "/bridge/status", headers=headers)
            response = connection.getresponse()
            payload = json.loads(response.read())
            self.assertEqual(response.status, 200)
            self.assertEqual(payload["device_id"], "must-never-leak")
            call.assert_called_once_with({"op": "status"})
            connection.request("POST", "/bridge/requests", body='{"kind":"time","minutes":15}', headers=headers)
            response = connection.getresponse()
            response.read()
            self.assertEqual(response.status, 201)
            self.assertEqual(call.call_args.args[0]["op"], "request")


class ViewerTrayTests(TestCase):
    def test_filtered_admin_view_run_starts_ui_without_pulse_worker_or_child_checks(self):
        tray = ChildTray.__new__(ChildTray)
        tray.mode, tray.open_ui = "view", True
        tray.stopped = threading.Event()
        tray.lock = threading.Lock()
        tray.gui, tray.hwnd = Mock(), 123
        tray.worker = None
        tray.bridge, tray.child_window = Mock(), Mock()
        tray._add_icon, tray._notify = Mock(), Mock()
        with patch("ogk_agent.tray.current_sid", return_value="admin-sid"), patch("ogk_agent.tray.process_is_elevated", return_value=False), patch("ogk_agent.tray.process_identity") as child_identity, patch("ogk_agent.tray.interactive_session_matches") as child_session, patch("ctypes.windll.user32.SetTimer", return_value=1), patch("ogk_agent.tray.threading.Thread") as worker, patch("ogk_agent.tray.request") as request:
            tray.run()
            child_identity.assert_not_called()
            child_session.assert_not_called()
            worker.assert_not_called()
            request.assert_not_called()
        tray.bridge.start.assert_called_once()
        tray.child_window.open.assert_called_once()
        tray.child_window.close.assert_called_once()

    def test_viewer_pulse_and_close_never_contact_child_service_or_lock(self):
        tray = ChildTray.__new__(ChildTray)
        tray.mode = "view"
        tray.stopped = threading.Event()
        tray.lock = threading.Lock()
        tray.gui, tray.hwnd = Mock(), 123
        with patch("ogk_agent.tray.request") as request, patch("ctypes.windll.user32.LockWorkStation") as lock:
            tray._pulse()
            tray._close()
            request.assert_not_called()
            lock.assert_not_called()

    def test_activation_message_only_opens_local_owned_ui(self):
        tray = ChildTray.__new__(ChildTray)
        tray.stopped = threading.Event()
        tray.child_window = Mock()
        with patch("ogk_agent.tray.request") as request:
            tray._activate_ui()
            tray.child_window.open.assert_called_once()
            tray.stopped.set()
            tray._activate_ui()
            self.assertEqual(tray.child_window.open.call_count, 1)
            request.assert_not_called()

    def test_viewer_relaunch_check_only_runs_on_explicit_activation(self):
        tray = ChildTray.__new__(ChildTray)
        tray.mode = "view"
        tray.stopped = threading.Event()
        tray.child_window = Mock()
        with patch("ogk_agent.launcher.request_child_relaunch", return_value=False, create=True) as promote:
            tray._activate_ui()
            promote.assert_called_once_with(tray)
            tray.child_window.open.assert_called_once()
            promote.return_value = True
            tray._activate_ui()
            self.assertEqual(promote.call_count, 2)
            self.assertEqual(tray.child_window.open.call_count, 1)
