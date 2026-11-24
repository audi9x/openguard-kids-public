"""Launcher regressions: no installed browser, foreground or host mutation."""

from contextlib import ExitStack, contextmanager
from io import BufferedReader, BytesIO
import json
from pathlib import Path
import shutil
from uuid import uuid4
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from ogk_agent.child_window import ChildWindowLauncher, FAILURE_MESSAGE, browser_executable, profile_argument, window_app_id, window_bounds

TEST_TEMP = Path(__file__).resolve().parent.parent / ".tmp"
TEST_TEMP.mkdir(exist_ok=True)


@contextmanager
def TemporaryDirectory(dir):
    # Python 3.13's Windows mkdtemp(0700) ACL is inaccessible to this managed
    # test token. Use a normal workspace directory; never change host ACLs.
    path = Path(dir) / ("child-window-" + uuid4().hex)
    path.mkdir()
    try:
        yield str(path)
    finally:
        shutil.rmtree(path)


class ChildWindowTests(TestCase):
    def launcher(self, directory):
        ready, failure = Mock(), Mock()
        launcher = ChildWindowLauncher("http://127.0.0.1:8766/child", ready, failure, startup_timeout=.05)
        launcher.browser = (directory / "msedge.exe").resolve()
        launcher.profile = directory / "EdgeProfile"
        launcher.directory = directory
        launcher.sid, launcher.session = "S-1-5-21-1000", 2
        launcher._cleanup_failed_launch = Mock(return_value=0)
        launcher._is_current_window = Mock(return_value=True)
        launcher._tag_window = Mock()
        launcher._close_stale_windows = Mock()
        launcher._is_app_window = Mock(return_value=True)
        launcher.opening = True
        return launcher, ready, failure

    def fake_browser(self, code=0, stderr=b""):
        return SimpleNamespace(pid=1234, stderr=BufferedReader(BytesIO(stderr)), poll=lambda: code)

    def test_bounds_use_work_area_with_side_and_bottom_taskbars_and_negative_monitor(self):
        self.assertEqual(window_bounds((80, 0, 1920, 1040)), (1428, 388, 480, 640))
        self.assertEqual(window_bounds((-1280, 0, 0, 984)), (-492, 332, 480, 640))
        self.assertEqual(window_bounds((0, 0, 400, 500)), (12, 12, 376, 476))
        self.assertEqual(window_bounds((80, 0, 1920, 1040), anchor=(20, 1000)), (92, 388, 480, 640))
        self.assertEqual(window_bounds((0, 40, 1920, 1080), anchor=(1850, 20)), (1428, 52, 480, 640))

    def test_only_exact_credential_free_local_bridge_url_is_accepted(self):
        ChildWindowLauncher("http://127.0.0.1:8766/child?agent=1", Mock(), Mock())
        for url in ("https://example.com/child", "http://localhost:8766/child", "http://user:pass@127.0.0.1/child", "http://127.0.0.1/child?token=secret"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                ChildWindowLauncher(url, Mock(), Mock())

    def test_profile_argument_accepts_chromium_forms(self):
        self.assertEqual(profile_argument(["edge", "--user-data-dir=C:\\Child Profile"]), r"C:\Child Profile")
        self.assertEqual(profile_argument(["edge", "--user-data-dir", r"C:\Child Profile"]), r"C:\Child Profile")
        self.assertIsNone(profile_argument(["edge", "--app=http://127.0.0.1/child"]))

    def test_existing_owned_window_is_reused_without_starting_browser(self):
        with TemporaryDirectory(dir=TEST_TEMP) as name:
            launcher, ready, failure = self.launcher(Path(name))
            with patch.object(launcher, "_prepare"), patch.object(launcher, "_windows", return_value=[92]), patch("ogk_agent.child_window.subprocess.Popen") as spawn:
                launcher._open()
            ready.assert_called_once_with(92)
            failure.assert_not_called()
            spawn.assert_not_called()
            self.assertFalse(launcher.opening)
            launcher._cleanup_failed_launch.assert_not_called()

    def test_reopen_failure_does_not_close_existing_child_window(self):
        with TemporaryDirectory(dir=TEST_TEMP) as name:
            launcher, ready, failure = self.launcher(Path(name))
            with (patch.object(launcher, "_prepare"),
                  patch.object(launcher, "_windows", side_effect=OSError("Windows enumeration unavailable")),
                  patch("ogk_agent.child_window.subprocess.Popen") as spawn):
                launcher._open()
            ready.assert_not_called()
            failure.assert_called_once()
            spawn.assert_not_called()
            launcher._cleanup_failed_launch.assert_not_called()
            self.assertFalse(launcher.closed.is_set())

    def test_new_app_window_has_private_profile_and_no_security_disable_flags(self):
        with TemporaryDirectory(dir=TEST_TEMP) as name:
            launcher, ready, failure = self.launcher(Path(name))
            process = self.fake_browser()
            with patch.object(launcher, "_prepare"), patch.object(launcher, "_bounds", return_value=(900, 300, 480, 640)), patch.object(launcher, "_windows", side_effect=[[], [93]]), patch("ogk_agent.child_window.subprocess.Popen", return_value=process) as spawn:
                launcher._open()
            arguments = spawn.call_args.args[0]
            self.assertIn("--app=http://127.0.0.1:8766/child", arguments)
            self.assertIn(f"--user-data-dir={launcher.profile}", arguments)
            self.assertIn("--window-position=900,300", arguments)
            self.assertIn("--disable-sync", arguments)
            self.assertFalse(any(flag in " ".join(arguments) for flag in ("--no-sandbox", "--disable-web-security", "--ignore-certificate-errors", "--remote-debugging")))
            ready.assert_called_once_with(93)
            failure.assert_not_called()
            self.assertEqual(json.loads((Path(name) / "child-window-last.json").read_text())["phase"], "window-ready")

    def test_nonzero_startup_exit_records_stderr_and_notifies_without_raising(self):
        with TemporaryDirectory(dir=TEST_TEMP) as name:
            launcher, ready, failure = self.launcher(Path(name))
            process = self.fake_browser(21, b"Failed to create a ProcessSingleton https://127.0.0.1/private?token=hidden " + b"x" * 10000)
            with patch.object(launcher, "_prepare"), patch.object(launcher, "_bounds", return_value=(0, 0, 480, 640)), patch.object(launcher, "_windows", return_value=[]), patch("ogk_agent.child_window.subprocess.Popen", return_value=process):
                launcher._open()
            report = json.loads((Path(name) / "child-window-last.json").read_text())
            self.assertEqual(report["phase"], "browser-exited-before-window")
            self.assertEqual(report["exit_code"], 21)
            self.assertIn("ProcessSingleton", report["startup_stderr"])
            self.assertNotIn("token=hidden", report["startup_stderr"])
            self.assertLessEqual(len(report["startup_stderr"]), 8192)
            launcher._cleanup_failed_launch.assert_called_once()
            failure.assert_called_once()
            self.assertIn("ProcessSingleton", failure.call_args.args[0])
            self.assertIn("21", failure.call_args.args[0])
            ready.assert_not_called()
            self.assertFalse(launcher.opening)

    def test_zero_exit_handoff_waits_for_owned_window(self):
        with TemporaryDirectory(dir=TEST_TEMP) as name:
            launcher, ready, failure = self.launcher(Path(name))
            launcher.startup_timeout = 1
            with patch.object(launcher, "_prepare"), patch.object(launcher, "_bounds", return_value=(0, 0, 480, 640)), patch.object(launcher, "_windows", side_effect=[[], [], [94]]), patch("ogk_agent.child_window.subprocess.Popen", return_value=self.fake_browser(0)):
                launcher._open()
            ready.assert_called_once_with(94)
            failure.assert_not_called()

    def test_missing_window_timeout_is_visible_and_retry_is_possible(self):
        with TemporaryDirectory(dir=TEST_TEMP) as name:
            launcher, ready, failure = self.launcher(Path(name))
            with patch.object(launcher, "_prepare"), patch.object(launcher, "_bounds", return_value=(0, 0, 480, 640)), patch.object(launcher, "_windows", return_value=[]), patch("ogk_agent.child_window.subprocess.Popen", return_value=self.fake_browser(0)):
                launcher._open()
            failure.assert_called_once()
            self.assertFalse(launcher.opening)
            self.assertFalse(launcher.closed.is_set())

    def test_click_burst_only_schedules_one_launcher_worker(self):
        launcher = ChildWindowLauncher("http://127.0.0.1:8766/child", Mock(), Mock())
        with patch("ogk_agent.child_window.threading.Thread") as thread:
            launcher.open()
            launcher.open()
            launcher.open()
        thread.assert_called_once()
        thread.return_value.start.assert_called_once()

    def test_window_ownership_requires_browser_profile_sid_session_and_standard_token(self):
        with TemporaryDirectory(dir=TEST_TEMP) as name, ExitStack() as stack:
            launcher, _, _ = self.launcher(Path(name))
            process = stack.enter_context(patch("psutil.Process")).return_value
            process.exe.return_value = str(launcher.browser)
            process.cmdline.return_value = [str(launcher.browser), f"--user-data-dir={launcher.profile}"]
            identity = stack.enter_context(patch("ogk_agent.child_window.process_identity", return_value=(launcher.sid, False)))
            elevated = stack.enter_context(patch("ogk_agent.child_window.process_is_elevated", return_value=False))
            session = stack.enter_context(patch("ogk_agent.child_window.process_session", return_value=launcher.session))
            self.assertTrue(launcher._owned(15))
            identity.return_value = ("S-1-5-21-other", False)
            self.assertFalse(launcher._owned(15))
            identity.return_value = (launcher.sid, True)
            self.assertTrue(launcher._owned(15), "Filtered Administrator membership may own a viewer browser")
            elevated.return_value = True
            self.assertFalse(launcher._owned(15))
            elevated.return_value = False
            identity.return_value = (launcher.sid, False)
            session.return_value = 99
            self.assertFalse(launcher._owned(15))
            session.return_value = launcher.session
            process.cmdline.return_value = [str(launcher.browser), "--user-data-dir=C:\\OtherProfile"]
            self.assertFalse(launcher._owned(15))
            process.exe.return_value = str(Path(name) / "other.exe")
            self.assertFalse(launcher._owned(15))

    def test_closing_child_window_does_not_stop_tray_or_disable_reopen(self):
        with TemporaryDirectory(dir=TEST_TEMP) as name:
            launcher, ready, _ = self.launcher(Path(name))
            with patch.object(launcher, "_prepare"), patch.object(launcher, "_windows", side_effect=[[95], [96]]):
                launcher._open()
                launcher._open()
            self.assertEqual([call.args[0] for call in ready.call_args_list], [95, 96])
            self.assertFalse(launcher.closed.is_set())

    def test_actual_tray_clicks_route_through_single_launcher(self):
        from ogk_agent.tray import ChildTray
        import win32con
        tray = ChildTray.__new__(ChildTray)
        tray.con = win32con
        tray.child_window = Mock()
        tray.stopped = __import__("threading").Event()
        tray._tray_click(None, None, None, win32con.WM_LBUTTONUP)
        tray._tray_click(None, None, None, win32con.WM_LBUTTONDBLCLK)
        self.assertEqual(tray.child_window.open.call_count, 2)

    def test_failed_tree_cleanup_rechecks_pid_identity_and_never_terminates_other_users(self):
        with TemporaryDirectory(dir=TEST_TEMP) as name, ExitStack() as stack:
            launcher, _, _ = self.launcher(Path(name))
            del launcher._cleanup_failed_launch
            processes = [Mock(pid=pid) for pid in range(100, 105)]
            for process in processes:
                process.is_running.return_value = True
                process.create_time.return_value = 7
                process.exe.return_value = str(launcher.browser)
            processes[1].create_time.return_value = 8  # PID reused after snapshot.
            stack.enter_context(patch.object(launcher, "_owned_tree", return_value=[(p, 7) for p in processes]))
            stack.enter_context(patch.object(launcher, "_windows", return_value=[]))
            stack.enter_context(patch("psutil.wait_procs"))
            stack.enter_context(patch("ogk_agent.child_window.process_identity", side_effect=lambda pid: ("other" if pid == 102 else launcher.sid, pid == 103)))
            stack.enter_context(patch("ogk_agent.child_window.process_is_elevated", side_effect=lambda pid: pid == 103))
            stack.enter_context(patch("ogk_agent.child_window.process_session", side_effect=lambda pid: 99 if pid == 104 else launcher.session))
            self.assertEqual(launcher._cleanup_failed_launch(), 1)
            processes[0].terminate.assert_called_once()
            for process in processes[1:]:
                process.terminate.assert_not_called()

    def test_owned_tree_only_includes_dedicated_root_and_same_browser_child(self):
        with TemporaryDirectory(dir=TEST_TEMP) as name, ExitStack() as stack:
            launcher, _, _ = self.launcher(Path(name))
            root, child, external, ordinary = [Mock(pid=pid) for pid in range(100, 104)]
            root.children.return_value = [child, external]
            for process in (root, child, external, ordinary):
                process.exe.return_value = str(launcher.browser)
                process.create_time.return_value = 7
            external.exe.return_value = str(Path(name) / "unrelated.exe")
            stack.enter_context(patch("psutil.process_iter", return_value=[root, ordinary]))
            stack.enter_context(patch.object(launcher, "_owned", side_effect=lambda pid: pid == root.pid))
            stack.enter_context(patch("ogk_agent.child_window.process_identity", return_value=(launcher.sid, False)))
            stack.enter_context(patch("ogk_agent.child_window.process_is_elevated", return_value=False))
            stack.enter_context(patch("ogk_agent.child_window.process_session", return_value=launcher.session))
            self.assertEqual([process.pid for process, _ in launcher._owned_tree()], [100, 101])
            ordinary.children.assert_not_called()

    def test_focus_positions_actual_owned_window_once_and_keeps_startup_diagnostic(self):
        with TemporaryDirectory(dir=TEST_TEMP) as name, ExitStack() as stack:
            launcher, _, _ = self.launcher(Path(name))
            launcher.placement, launcher.position_pending = (900, 300, 480, 640), True
            launcher._record("window-ready", startup_stderr="retained startup diagnostic", launcher_exit_code=0)
            stack.enter_context(patch.object(launcher, "_owned", return_value=True))
            stack.enter_context(patch("win32gui.IsWindow", return_value=True))
            stack.enter_context(patch("win32gui.IsIconic", return_value=False))
            stack.enter_context(patch("win32gui.ShowWindow"))
            stack.enter_context(patch("win32gui.SetForegroundWindow"))
            stack.enter_context(patch("win32process.GetWindowThreadProcessId", return_value=(20, 100)))
            position = stack.enter_context(patch("win32gui.SetWindowPos"))
            stack.enter_context(patch("win32gui.GetWindowRect", return_value=(900, 300, 1380, 940)))
            self.assertTrue(launcher.focus(95))
            self.assertTrue(launcher.focus(95))
            position.assert_called_once()
            report = json.loads((Path(name) / "child-window-last.json").read_text())
            self.assertEqual(report["rectangle"], [900, 300, 1380, 940])
            self.assertEqual(report["startup_stderr"], "retained startup diagnostic")

    def test_elevated_launch_is_rejected_before_browser_or_profile_access(self):
        launcher = ChildWindowLauncher("http://127.0.0.1:8766/child?agent=1", Mock(), Mock())
        with patch("ctypes.windll.shell32.IsUserAnAdmin", return_value=True), patch("ogk_agent.child_window.browser_executable") as browser:
            with self.assertRaises(PermissionError):
                launcher._prepare()
            browser.assert_not_called()

    def test_stale_bridge_port_window_is_not_focused_and_new_handoff_window_is_tagged(self):
        with TemporaryDirectory(dir=TEST_TEMP) as name:
            launcher, ready, failure = self.launcher(Path(name))
            launcher._is_current_window.return_value = False
            with patch.object(launcher, "_prepare"), patch.object(launcher, "_bounds", return_value=(0, 0, 480, 640)), patch.object(launcher, "_windows", side_effect=[[91], [], [92]]), patch("ogk_agent.child_window.subprocess.Popen", return_value=self.fake_browser(0)) as spawn:
                launcher._open()
            launcher._close_stale_windows.assert_called_once_with([91])
            launcher._tag_window.assert_called_once_with(92)
            ready.assert_called_once_with(92)
            spawn.assert_called_once()
            failure.assert_not_called()

    def test_current_window_reuse_requires_current_bridge_tag_or_exact_app_url(self):
        with TemporaryDirectory(dir=TEST_TEMP) as name, ExitStack() as stack:
            launcher, _, _ = self.launcher(Path(name))
            del launcher._is_current_window
            tag = stack.enter_context(patch("ogk_agent.child_window.get_window_tag", return_value=0))
            stack.enter_context(patch("win32process.GetWindowThreadProcessId", return_value=(1, 100)))
            process = stack.enter_context(patch("psutil.Process")).return_value
            process.cmdline.return_value = ["edge", "--app=http://127.0.0.1:9999/child?agent=1"]
            self.assertFalse(launcher._is_current_window(123))
            process.cmdline.return_value = ["edge", f"--app={launcher.url}"]
            self.assertTrue(launcher._is_current_window(123))
            process.cmdline.return_value = ["edge", "--app=http://127.0.0.1:9999/child?agent=1"]
            tag.return_value = 1
            self.assertTrue(launcher._is_current_window(123), "A new handoff HWND is tagged even if browser root argv is older")

    def test_browser_selection_uses_existing_chrome_and_never_falls_back_to_edge(self):
        with patch("ogk_agent.child_window.known_folder", return_value=Path("C:/Known")), patch.object(Path, "is_file", side_effect=lambda: False):
            with self.assertRaisesRegex(FileNotFoundError, "Edge fallback is not enabled"):
                browser_executable()
        with patch("ogk_agent.child_window.known_folder", return_value=Path("C:/Known")), patch.object(Path, "is_file", return_value=True):
            self.assertEqual(browser_executable().name, "chrome.exe")

    def test_app_model_id_rejects_browser_onboarding_even_with_matching_page_title(self):
        with TemporaryDirectory(dir=TEST_TEMP) as name:
            launcher, _, _ = self.launcher(Path(name))
            del launcher._is_app_window
            with patch("ogk_agent.child_window.window_app_id", return_value="Chrome.ChromeProfile.Default"), patch("win32gui.GetWindowText", return_value="OpenGuard Kids") as title:
                self.assertFalse(launcher._is_app_window(123))
                title.assert_not_called()
            with patch("ogk_agent.child_window.window_app_id", return_value="Chrome.127.0.0.1_/child.ChromeProfile.Default"), patch("win32gui.GetWindowText") as title:
                self.assertTrue(launcher._is_app_window(123))
                title.assert_not_called()

    def test_app_title_fallback_only_accepts_our_fixed_document_not_dialogs(self):
        with TemporaryDirectory(dir=TEST_TEMP) as name:
            launcher, _, _ = self.launcher(Path(name))
            del launcher._is_app_window
            with patch("ogk_agent.child_window.window_app_id", return_value=None), patch("win32gui.GetWindowText") as title:
                for value in ("", "Translate page from Vietnamese?", "The extension is installed.", "Profile settings"):
                    title.return_value = value
                    self.assertFalse(launcher._is_app_window(123))
                title.return_value = "OpenGuard Kids — Gia đình an tâm"
                self.assertTrue(launcher._is_app_window(123))

    def test_property_store_reads_app_id_with_balanced_com_lifetime(self):
        with patch("pythoncom.CoInitialize") as initialize, patch("pythoncom.CoUninitialize") as uninitialize, patch("win32com.propsys.propsys.SHGetPropertyStoreForWindow") as store:
            store.return_value.GetValue.return_value.GetValue.return_value = "Chrome.127.0.0.1_/child.ChromeProfile.Default"
            self.assertIn("127.0.0.1_/child", window_app_id(123))
            initialize.assert_called_once()
            uninitialize.assert_called_once()

    def test_unavailable_property_store_returns_none_for_static_title_fallback(self):
        import pywintypes
        with patch("pythoncom.CoInitialize"), patch("pythoncom.CoUninitialize") as uninitialize, patch("win32com.propsys.propsys.SHGetPropertyStoreForWindow", side_effect=pywintypes.com_error(-2147467259, "Unavailable", None, None)):
            self.assertIsNone(window_app_id(123))
            uninitialize.assert_called_once()
