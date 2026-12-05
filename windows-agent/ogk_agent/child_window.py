"""One visible, standard-user browser app window owned by the Child Tray.

The browser keeps its normal sandbox/TLS checks. Only this user's dedicated
profile is reused; an ordinary Edge/Chrome window is never focused or closed.
"""

from datetime import datetime, timezone
from pathlib import Path
import ctypes
from ctypes import wintypes
import hashlib
import json
import os
import re
import subprocess
import threading
import time
from urllib.parse import urlsplit

from .config import known_folder
from .windows import current_sid, process_identity, process_is_elevated

FAILURE_MESSAGE = "Chưa mở được cửa sổ của con. Hãy thử lại. Chẩn đoán khởi chạy đã được lưu trong hồ sơ OpenGuard Kids của con."


def window_bounds(work_area, width=480, height=640, margin=12, anchor=None):
    """Bottom-right of the actual monitor's work area, including side taskbars."""
    left, top, right, bottom = work_area
    width = min(width, max(1, right - left - margin * 2))
    height = min(height, max(1, bottom - top - margin * 2))
    x = left + margin if anchor and anchor[0] < left else right - width - margin
    y = top + margin if anchor and anchor[1] < top else bottom - height - margin
    return max(left, x), max(top, y), width, height


def process_session(pid):
    session = ctypes.c_ulong()
    if not ctypes.windll.kernel32.ProcessIdToSessionId(int(pid), ctypes.byref(session)):
        raise ctypes.WinError()
    return session.value


def get_window_tag(hwnd, name):
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    function = user32.GetPropW
    function.argtypes = [wintypes.HWND, wintypes.LPCWSTR]
    function.restype = wintypes.HANDLE
    return function(hwnd, name)


def set_window_tag(hwnd, name):
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    function = user32.SetPropW
    function.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.HANDLE]
    function.restype = wintypes.BOOL
    if not function(hwnd, name, 1):
        raise ctypes.WinError(ctypes.get_last_error())


def browser_executable():
    # Edge may implicitly sign into a fresh profile using the Windows account.
    # Its documented controls affect the whole browser, not just our profile.
    # Use an already installed Chrome without changing any browser/OS policy.
    for folder in (known_folder(38), known_folder(42), known_folder(28)):
        path = folder / "Google/Chrome/Application/chrome.exe"
        if path.is_file():
            return path.resolve()
    raise FileNotFoundError("Google Chrome is required for this isolated app window; Edge fallback is not enabled.")


def window_app_id(hwnd):
    """Read one owned HWND's app identity; never query personal browser pages."""
    import pythoncom
    import pywintypes
    from win32com.propsys import propsys, pscon
    pythoncom.CoInitialize()
    try:
        value = propsys.SHGetPropertyStoreForWindow(hwnd).GetValue(pscon.PKEY_AppUserModel_ID).GetValue()
        return value if isinstance(value, str) and value else None
    except (OSError, pywintypes.error, pywintypes.com_error, AttributeError):
        return None
    finally:
        pythoncom.CoUninitialize()


def profile_argument(arguments):
    for index, argument in enumerate(arguments):
        if argument.startswith("--user-data-dir="):
            return argument.split("=", 1)[1]
        if argument == "--user-data-dir" and index + 1 < len(arguments):
            return arguments[index + 1]
    return None


class ChildWindowLauncher:
    def __init__(self, url, on_ready, on_error, *, startup_timeout=12, viewer=False):
        parsed = urlsplit(url)
        if (parsed.scheme != "http" or parsed.hostname != "127.0.0.1" or parsed.username or parsed.password
                or parsed.path != "/child" or parsed.query not in ("", "agent=1") or parsed.fragment):
            raise ValueError("Child window requires the local bridge URL without credentials.")
        self.url, self.on_ready, self.on_error = url, on_ready, on_error
        self.window_tag = "OpenGuardKids.ChildWindow." + hashlib.sha256(url.encode()).hexdigest()[:24]
        self.startup_timeout = startup_timeout
        self.profile_name = "ChromeProfileViewer" if viewer else "ChromeProfile"
        self.closed = threading.Event()
        self.guard = threading.Lock()
        self.opening = False
        self.browser = None
        self.profile = None
        self.directory = None
        self.sid = None
        self.session = None
        self.placement = None
        self.position_pending = False
        self.diagnostic_guard = threading.Lock()
        self.diagnostic = {}

    def open(self):
        """Keep browser startup off the Tray message loop; coalesce click bursts."""
        with self.guard:
            if self.opening or self.closed.is_set():
                return
            self.opening = True
        threading.Thread(target=self._open, name="OGK-Child-Window", daemon=True).start()

    def _prepare(self):
        if ctypes.windll.shell32.IsUserAnAdmin():
            raise PermissionError("Child windows must not run elevated.")
        self.sid = current_sid()
        if self.sid == "S-1-5-18":
            raise PermissionError("Child windows require the interactive child account.")
        self.session = process_session(os.getpid())
        self.directory = known_folder(28) / "OpenGuardKids" / "ChildWindow"
        # A user profile is writable by that user. Do not follow a redirected
        # application/profile directory or delete another browser's lock files.
        for directory in (self.directory.parent, self.directory):
            if directory.is_symlink() or directory.is_junction():
                raise OSError("Redirected Child browser storage was refused.")
            directory.mkdir(exist_ok=True)
        self.browser = browser_executable()
        self.profile = self.directory / self.profile_name
        if self.profile.is_symlink() or self.profile.is_junction():
            raise OSError("Redirected Child browser storage was refused.")
        self.profile.mkdir(exist_ok=True)

    def _owned(self, pid):
        import psutil
        import pywintypes
        try:
            process = psutil.Process(pid)
            if Path(process.exe()).resolve() != self.browser:
                return False
            profile = profile_argument(process.cmdline())
            if not profile or Path(profile).resolve() != self.profile.resolve():
                return False
            sid, _ = process_identity(pid)
            return sid == self.sid and not process_is_elevated(pid) and process_session(pid) == self.session
        except (OSError, RuntimeError, ValueError, psutil.Error, pywintypes.error):
            return False

    def _windows(self):
        import pywintypes
        import win32gui
        import win32process
        windows = []
        def inspect(hwnd, _):
            try:
                if win32gui.IsWindowVisible(hwnd) and win32gui.GetClassName(hwnd).startswith("Chrome_WidgetWin_"):
                    if (self._owned(win32process.GetWindowThreadProcessId(hwnd)[1])
                            and self._is_app_window(hwnd)):
                        windows.append(hwnd)
            except (OSError, pywintypes.error):
                pass  # A window can close while the desktop is being enumerated.
        win32gui.EnumWindows(inspect, None)
        return windows

    def _is_app_window(self, hwnd):
        import win32gui
        # Chromium's --app identity is generated from {host}_{path}. Normal
        # browser onboarding and extension pages use the browser model ID.
        # Read this only AFTER executable/profile/SID/session ownership checks.
        app_id = window_app_id(hwnd)
        if app_id is not None:
            parsed = urlsplit(self.url)
            component = "." + parsed.hostname + "_" + parsed.path
            return component + "." in app_id or app_id.endswith(component)
        # Older/unavailable property stores may fall back only to our fixed
        # document title, never a generic empty Chrome dialog/window.
        return win32gui.GetWindowText(hwnd).startswith("OpenGuard Kids")

    def _is_current_window(self, hwnd):
        import psutil
        import pywintypes
        import win32gui
        import win32process
        try:
            if get_window_tag(hwnd, self.window_tag) == 1:
                return True
            pid = win32process.GetWindowThreadProcessId(hwnd)[1]
            return f"--app={self.url}" in psutil.Process(pid).cmdline()
        except (OSError, ValueError, psutil.Error, pywintypes.error):
            return False

    def _tag_window(self, hwnd):
        set_window_tag(hwnd, self.window_tag)

    def _close_stale_windows(self, windows):
        import pywintypes
        import win32con
        import win32gui
        import win32process
        for hwnd in windows:
            try:
                if self._owned(win32process.GetWindowThreadProcessId(hwnd)[1]):
                    win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
            except (OSError, pywintypes.error):
                pass
        deadline = time.monotonic() + .6
        while not self.closed.is_set() and time.monotonic() < deadline and any(win32gui.IsWindow(hwnd) for hwnd in windows):
            self.closed.wait(.05)

    def focus(self, hwnd):
        """Called from the interactive Tray message thread after an explicit click."""
        import win32con
        import win32gui
        import win32process
        import pywintypes
        try:
            if (not win32gui.IsWindow(hwnd)
                    or not self._owned(win32process.GetWindowThreadProcessId(hwnd)[1])
                    or not self._is_app_window(hwnd)):
                return False
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE if win32gui.IsIconic(hwnd) else win32con.SW_SHOW)
            if self.position_pending and self.placement:
                x, y, width, height = self.placement
                win32gui.SetWindowPos(hwnd, 0, x, y, width, height,
                                     win32con.SWP_NOZORDER | win32con.SWP_NOACTIVATE)
                self.position_pending = False
            self._record("window-visible", rectangle=list(win32gui.GetWindowRect(hwnd)), browser=self.browser.name)
            try:
                win32gui.SetForegroundWindow(hwnd)
            except (OSError, pywintypes.error):
                # Respect Windows' foreground restrictions instead of attaching
                # input threads or stealing focus from unrelated applications.
                win32gui.FlashWindow(hwnd, True)
            return True
        except (OSError, pywintypes.error):
            return False

    def _bounds(self):
        import win32api
        cursor = win32api.GetCursorPos()
        monitor = win32api.MonitorFromPoint(cursor, 2)
        return window_bounds(win32api.GetMonitorInfo(monitor)["Work"], anchor=cursor)

    def _owned_tree(self):
        """Snapshot only dedicated-profile roots and their same-browser children."""
        import psutil
        import pywintypes
        found = {}
        for root in psutil.process_iter(["pid"]):
            if not self._owned(root.pid):
                continue
            try:
                for process in [root, *root.children(recursive=True)]:
                    if Path(process.exe()).resolve() != self.browser:
                        continue
                    sid, _ = process_identity(process.pid)
                    if sid == self.sid and not process_is_elevated(process.pid) and process_session(process.pid) == self.session:
                        found[process.pid] = (process, process.create_time())
            except (OSError, RuntimeError, ValueError, psutil.Error, pywintypes.error):
                continue
        return list(found.values())

    def _cleanup_failed_launch(self):
        """Never touch the user's ordinary browser or another user's processes."""
        import psutil
        import pywintypes
        import win32con
        import win32gui
        try:
            owned = self._owned_tree()
            for hwnd in self._windows():
                win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
            psutil.wait_procs([process for process, _ in owned], timeout=.6)
            stopped = 0
            for process, created in reversed(owned):
                try:
                    if not process.is_running() or process.create_time() != created or Path(process.exe()).resolve() != self.browser:
                        continue
                    sid, _ = process_identity(process.pid)
                    if sid != self.sid or process_is_elevated(process.pid) or process_session(process.pid) != self.session:
                        continue
                    process.terminate()
                    stopped += 1
                except (OSError, RuntimeError, ValueError, psutil.Error, pywintypes.error):
                    continue
            psutil.wait_procs([process for process, _ in owned], timeout=.6)
            return stopped
        except (OSError, RuntimeError, ValueError, psutil.Error, pywintypes.error):
            return 0

    def _record(self, phase, **details):
        if self.directory is None:
            return
        try:
            with self.diagnostic_guard:
                path = self.directory / "child-window-last.json"
                temporary = self.directory / "child-window-last.pending"
                self.diagnostic.update({"at": datetime.now(timezone.utc).isoformat(), "phase": phase, **details})
                temporary.write_text(json.dumps(self.diagnostic, ensure_ascii=False, indent=2), encoding="utf-8")
                temporary.replace(path)
        except OSError:
            pass

    def _open(self):
        process = None
        stderr = bytearray()
        stderr_guard = threading.Lock()
        def captured():
            with stderr_guard:
                value = bytes(stderr).decode("utf-8", errors="replace")
            # Retain startup errors, not full browser URLs or query strings.
            return re.sub(r"https?://[^\s<>\"']+", "[URL]", value)
        try:
            with self.diagnostic_guard:
                self.diagnostic = {}
            self._prepare()
            if self.closed.is_set():
                return
            windows = self._windows()
            current = [hwnd for hwnd in windows if self._is_current_window(hwnd)]
            if current:
                self.on_ready(current[0])
                self._record("existing-window-focused")
                return
            before_launch = set()
            if windows:
                # A prior host may have crashed while its app window still
                # points to a now-closed ephemeral bridge port. Close only those
                # owned HWNDs, not the whole browser or a personal profile.
                self._close_stale_windows(windows)
                before_launch = set(self._windows())
            x, y, width, height = self._bounds()
            self.placement = x, y, width, height
            self.position_pending = True
            arguments = [str(self.browser), f"--app={self.url}", f"--user-data-dir={self.profile}",
                         f"--window-size={width},{height}", f"--window-position={x},{y}",
                         "--no-first-run", "--no-default-browser-check", "--disable-sync"]
            process = subprocess.Popen(arguments, cwd=self.browser.parent, stdin=subprocess.DEVNULL,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                       creationflags=subprocess.CREATE_NO_WINDOW, close_fds=True)
            def drain():
                try:
                    while chunk := process.stderr.read1(1024):
                        with stderr_guard:
                            stderr.extend(chunk[:max(0, 8192 - len(stderr))])
                except (OSError, ValueError):
                    pass
                finally:
                    process.stderr.close()
            reader = threading.Thread(target=drain, name="OGK-Child-Startup-Stderr", daemon=True)
            reader.start()
            self._record("browser-started", browser=self.browser.name, pid=process.pid)
            deadline = time.monotonic() + self.startup_timeout
            while not self.closed.is_set() and time.monotonic() < deadline:
                windows = self._windows()
                current = [hwnd for hwnd in windows if hwnd not in before_launch or self._is_current_window(hwnd)]
                if current:
                    self._tag_window(current[0])
                    self._record("window-ready", browser=self.browser.name, pid=process.pid,
                                 launcher_exit_code=process.poll(), startup_stderr=captured())
                    self.on_ready(current[0])
                    return
                # A launcher can hand off to a dedicated-profile browser process
                # and exit 0 before its window exists. Wait for that window.
                code = process.poll()
                if code is not None and code != 0:
                    reader.join(timeout=.3)
                    cleaned = self._cleanup_failed_launch()
                    self._record("browser-exited-before-window", browser=self.browser.name,
                                 exit_code=code, startup_stderr=captured(), owned_processes_stopped=cleaned)
                    if "ProcessSingleton" in captured():
                        self.on_error(f"Trình duyệt báo lỗi ProcessSingleton khi mở hồ sơ riêng (mã {code}). Hãy thử lại. Chi tiết đã lưu trong child-window-last.json.")
                    else:
                        self.on_error(f"Trình duyệt dừng trước khi mở cửa sổ OpenGuard Kids (mã {code}). Hãy thử lại. Chi tiết đã lưu trong child-window-last.json.")
                    return
                self.closed.wait(.1)
            if not self.closed.is_set():
                cleaned = self._cleanup_failed_launch()
                reader.join(timeout=.3)
                self._record("window-startup-timeout", browser=self.browser.name,
                             launcher_exit_code=process.poll(), startup_stderr=captured(), owned_processes_stopped=cleaned)
                self.on_error("Trình duyệt chưa tạo được cửa sổ OpenGuard Kids. Hãy thử lại. Chi tiết khởi chạy đã lưu trong child-window-last.json.")
        except Exception as error:
            # Launch failures must never tear down the Tray, bridge, or Service.
            # An explicit reopen can fail before starting a browser. Do not
            # close an already open Child window in that case.
            cleaned = self._cleanup_failed_launch() if process is not None else 0
            self._record("launch-failed", error_type=type(error).__name__, owned_processes_stopped=cleaned,
                         windows_error=getattr(error, "winerror", None), startup_stderr=captured())
            if not self.closed.is_set():
                if isinstance(error, FileNotFoundError):
                    self.on_error("Chưa tìm thấy Google Chrome. Cửa sổ biệt lập hiện cần Chrome; Agent không tự dùng Edge hoặc đổi chính sách trình duyệt.")
                elif isinstance(error, PermissionError):
                    self.on_error("Chưa mở được cửa sổ bằng quyền hiện tại. Mở shortcut OpenGuard Kids bình thường, không chọn Run as administrator.")
                else:
                    self.on_error(FAILURE_MESSAGE)
        finally:
            if self.closed.is_set() and self.browser is not None and self.profile is not None:
                self._cleanup_failed_launch()
            with self.guard:
                self.opening = False

    def close(self):
        self.closed.set()
        if self.browser is None or self.profile is None:
            return
        self._cleanup_failed_launch()
