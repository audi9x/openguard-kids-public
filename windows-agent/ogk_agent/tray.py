"""Visible tray in the enrolled child's interactive Windows session."""

from pathlib import Path
from collections import deque
import ctypes
from ctypes import wintypes
from datetime import datetime, timezone
import json
import threading
import time
import os

from .bridge import ChildBridge
from .child_window import ChildWindowLauncher
from .config import installation_dir, known_folder
from .ipc import request, tray_pulse_pipe
from .windows import current_sid, interactive_session_matches, primary_session_sid, process_identity, process_is_elevated


WINDOWS_NOTICE_TITLES = frozenset({
    "OpenGuard Kids đang hoạt động",
    "Sắp đến giờ nghỉ", "Đã đến giờ nghỉ", "Máy tính cần nghỉ", "Con có thêm thời gian",
    "Phụ huynh đã phản hồi", "Phụ huynh đã cho phép tiếp tục",
})
POPUP_INTERVAL = 15
POPUP_REPEAT_WINDOW = 60
ICON_RETRY_INTERVAL = 5
TASKBAR_STARTUP_ERRORS = {-2147467259, 1400, 1460}


class ChildTray:
    def __init__(self, ipc_name, frontend_dir: Path, port=None, *, mode="child", open_ui=False, on_pair=None):
        import win32api
        import win32con
        import win32gui
        self.api, self.con, self.gui = win32api, win32con, win32gui
        if mode not in ("child", "view"):
            raise ValueError("Invalid Tray mode.")
        self.mode, self.open_ui = mode, open_ui
        self.ipc_name = ipc_name
        self.stopped = threading.Event()
        self.icon_visible = False
        self._closing = False
        self._exit_pending = False
        self._exit_approved = False
        self._icon_registered = False
        self._next_icon_retry = 0.0
        self._timer_active = False
        self._window_destroyed = False
        self._visibility_event = None
        self.pending_notices = deque(maxlen=8)
        self._popup_seen = {}
        self._next_popup_at = 0.0
        self.pending_windows = []
        self.lock = threading.Lock()
        port = (8766 if mode == "child" else 0) if port is None else port
        self.bridge = ChildBridge(ipc_name, frontend_dir, port, mode=mode, on_pair=on_pair)
        self.callback_message = win32con.WM_USER + 20
        self.window_ready_message = win32con.WM_USER + 21
        self.exit_ready_message = win32con.WM_USER + 22
        self.taskbar_created = win32gui.RegisterWindowMessage("TaskbarCreated")
        from .launcher import ACTIVATION_MESSAGE, instance_class_name, process_session_id
        self.activation_message = win32gui.RegisterWindowMessage(ACTIVATION_MESSAGE)
        self.class_name = instance_class_name(current_sid(), process_session_id(os.getpid()))
        instance = win32api.GetModuleHandle(None)
        wc = win32gui.WNDCLASS()
        wc.hInstance = instance
        wc.lpszClassName = self.class_name
        wc.lpfnWndProc = {
            self.callback_message: self._tray_click,
            self.window_ready_message: self._show_child,
            self.exit_ready_message: self._exit_complete,
            self.activation_message: self._activate_ui,
            self.taskbar_created: self._explorer_ready,
            win32con.WM_TIMER: self._timer,
            win32con.WM_CLOSE: self._window_close,
            win32con.WM_DESTROY: self._destroy,
        }
        win32gui.RegisterClass(wc)
        self.hwnd = win32gui.CreateWindow(
            self.class_name, "OpenGuard Kids đồng hành", 0, 0, 0, 0, 0, 0, 0, instance, None,
        )
        icon_file = installation_dir() / "openguard.ico"
        self.icon = win32gui.LoadImage(0, str(icon_file), win32con.IMAGE_ICON, 32, 32, win32con.LR_LOADFROMFILE) if icon_file.is_file() else win32gui.LoadIcon(0, win32con.IDI_INFORMATION)
        self.worker = None
        self.child_window = ChildWindowLauncher(self.bridge.url, self._child_ready, self._child_error, viewer=mode == "view")

    def _activate_ui(self, *_):
        if not self.stopped.is_set():
            if getattr(self, "mode", "child") == "view":
                from .launcher import request_child_relaunch
                if request_child_relaunch(self):
                    return 0
            self.child_window.open()
        return 0

    def _child_ready(self, hwnd):
        if self.stopped.is_set():
            return
        with self.lock:
            self.pending_windows.append(hwnd)
        try:
            self.gui.PostMessage(self.hwnd, self.window_ready_message, 0, 0)
        except Exception as error:
            if not self.stopped.is_set():
                self._cleanup_diagnostic("child-ready-message", error)

    def _child_error(self, message):
        self._queue_popup("Chưa mở được giao diện", message)

    def _show_child(self, *_):
        with self.lock:
            windows, self.pending_windows = self.pending_windows, []
        if not self.stopped.is_set():
            for hwnd in windows[-1:]:
                self.child_window.focus(hwnd)
        return 0

    def _add_icon(self):
        self.gui.Shell_NotifyIcon(self.gui.NIM_ADD, (
            self.hwnd, 0, self.gui.NIF_ICON | self.gui.NIF_MESSAGE | self.gui.NIF_TIP,
            self.callback_message, self.icon, "OpenGuard Kids",
        ))
        self.icon_visible = True
        self._icon_registered = True

    def _explorer_ready(self, *_):
        if not self._closing and not self.stopped.is_set():
            self.icon_visible = False
            self._icon_registered = False
            self._signal_visibility()
            self._next_icon_retry = 0.0
            self._restore_icon(time.monotonic())
        return 0

    def _restore_icon(self, now):
        if not self._icon_registered and now >= self._next_icon_retry:
            self._next_icon_retry = now + ICON_RETRY_INTERVAL
            self._cleanup_phase("explorer-icon-add", self._add_icon)

    def _notify(self, title, message):
        self.gui.Shell_NotifyIcon(self.gui.NIM_MODIFY, (
            self.hwnd, 0, self.gui.NIF_INFO, self.callback_message, self.icon,
            "OpenGuard Kids", message[:255], 8000, title[:63], self.gui.NIIF_INFO,
        ))

    def _queue_popup(self, title, message):
        if not isinstance(title, str) or not isinstance(message, str) or not message:
            return
        key = (title[:63], message[:255])
        now = time.monotonic()
        with self.lock:
            if self.stopped.is_set():
                return
            self._popup_seen = {item: at for item, at in self._popup_seen.items() if now - at < POPUP_REPEAT_WINDOW}
            if key in self._popup_seen or len(self._popup_seen) >= 64:
                return
            self._popup_seen[key] = now
            self.pending_notices.append((now, key))

    def _receive_notices(self, notices):
        if not isinstance(notices, list):
            return
        for notice in notices:
            if isinstance(notice, dict) and isinstance(notice.get("title"), str) and notice["title"] in WINDOWS_NOTICE_TITLES:
                self._queue_popup(notice["title"], notice.get("message"))

    def _timer(self, *_):
        if getattr(self, "_closing", False) or self.stopped.is_set():
            return 0
        now = time.monotonic()
        self._restore_icon(now)
        self._signal_visibility()
        with self.lock:
            while self.pending_notices and now - self.pending_notices[0][0] >= POPUP_REPEAT_WINDOW:
                self.pending_notices.popleft()
            if not self._icon_registered or not self.pending_notices or now < self._next_popup_at:
                return 0
            _, notice = self.pending_notices.popleft()
            self._next_popup_at = now + POPUP_INTERVAL
        self._cleanup_phase("icon-notify", self._notify, *notice)
        return 0

    def _signal_visibility(self):
        event = getattr(self, "_visibility_event", None)
        if event is not None:
            import win32event
            if self.icon_visible and self._icon_registered:
                win32event.SetEvent(event)
            else:
                win32event.ResetEvent(event)

    def _tray_click(self, _hwnd, _message, _wparam, lparam):
        if lparam in (self.con.WM_LBUTTONUP, self.con.WM_LBUTTONDBLCLK):
            self._activate_ui()
        elif lparam == self.con.WM_RBUTTONUP:
            menu = self.gui.CreatePopupMenu()
            self.gui.AppendMenu(menu, self.con.MF_STRING, 1, "Mở giao diện")
            self.gui.AppendMenu(menu, self.con.MF_STRING, 2, "Thoát")
            x, y = self.gui.GetCursorPos()
            self.gui.SetForegroundWindow(self.hwnd)
            try:
                choice = self.gui.TrackPopupMenu(menu, self.con.TPM_RETURNCMD, x, y, 0, self.hwnd, None)
            finally:
                self._cleanup_phase("menu-destroy", self.gui.DestroyMenu, menu, benign_codes=(1401,))
            if choice == 1:
                self._activate_ui()
            elif choice == 2:
                self._request_exit()
        return 0

    def _request_exit(self, *_):
        with self.lock:
            if self.stopped.is_set() or getattr(self, "_exit_pending", False):
                return 0
            self._exit_pending = True
        threading.Thread(target=self._authorize_exit, name="OGK-Exit-UAC", daemon=True).start()
        return 0

    def _authorize_exit(self):
        try:
            from .launcher import request_admin_exit
            approved = request_admin_exit()
            if approved is False:
                with self.lock:
                    self._exit_pending = False
                return
            if approved is not True:
                raise RuntimeError("Exit was not confirmed by the elevated helper.")
            with self.lock:
                if self.stopped.is_set():
                    return
                self._exit_approved = approved is True
            self.gui.PostMessage(self.hwnd, self.exit_ready_message, 0, 0)
        except Exception:
            with self.lock:
                self._exit_pending = False
            self._queue_popup("Chưa thoát OpenGuard Kids", "Chưa xác nhận dừng Service và khôi phục DNS. Mở giao diện để kiểm tra.")

    def _exit_complete(self, *_):
        # A forged window message alone is never authorization to close.
        if getattr(self, "_exit_approved", False):
            return self._close()
        return 0

    def _window_close(self, *_):
        if self.stopped.is_set() or getattr(self, "_exit_approved", False):
            return self._close()
        return self._request_exit()

    def _pulse(self):
        if getattr(self, "mode", "child") != "child":
            return  # Viewer UI cannot activate management, observe apps or lock.
        while not self.stopped.is_set():
            try:
                if self._session_available():
                    message = {"op": "pulse", "icon_visible": self.icon_visible}
                    event = getattr(self, "_visibility_event", None)
                    if event is not None:
                        message["visibility_handle"] = int(event)
                    value = request(tray_pulse_pipe(self.ipc_name), message, timeout_ms=2000, dedicated_pulse=True)
                    # A transient WTS gap can happen while the request is in
                    # flight. Ignore that reply, as with a confirmed SID switch.
                    if not self.stopped.is_set() and self._session_available() and not value.get("error"):
                        self._receive_notices(value.get("notices", []))
            except (OSError, ValueError, RuntimeError):
                pass
            self.stopped.wait(1)

    def _session_available(self):
        owner = primary_session_sid(os.getpid())
        # Locked/disconnected sessions or an unavailable WTS lookup provide
        # no pulse authority and are not evidence of a different account.
        if owner is None:
            return False
        if owner != self.child_sid:
            self._wrong_session()
            return False
        return True

    def _wrong_session(self):
        with self.lock:
            self.icon_visible = False
            self.stopped.set()
        # DestroyWindow must run on the Tray's message thread.
        self.gui.PostMessage(self.hwnd, self.con.WM_CLOSE, 0, 0)

    def _close(self, *_):
        with self.lock:
            if getattr(self, "_closing", False):
                return 0
            self._closing = True
            self.icon_visible = False
            self.stopped.set()
        # Shell_NotifyIcon needs the still-valid owner HWND. Removing it after
        # DestroyWindow caused normal Exit to become a generic startup error.
        self._cleanup_phase("visibility-reset", self._signal_visibility)
        self._cleanup_phase("tray-shell-cleanup", self._remove_icon_and_timer)
        if getattr(self, "mode", "child") == "child":
            try:
                request(tray_pulse_pipe(self.ipc_name), {
                    "op": "pulse", "icon_visible": False,
                }, dedicated_pulse=True)
            except (OSError, ValueError, RuntimeError):
                pass
        self._cleanup_phase("window-cleanup", self._destroy_window)
        return 0

    def _destroy(self, *_):
        self._window_destroyed = True
        self.hwnd = 0
        self.gui.PostQuitMessage(0)
        return 0

    def _cleanup_diagnostic(self, phase, error):
        """Bounded per-user diagnostics; never record tokens, URLs or repr(error)."""
        try:
            directory = known_folder(28) / "OpenGuardKids"
            directory.mkdir(parents=True, exist_ok=True)
            path = directory / "tray-cleanup.log"
            if path.exists() and path.stat().st_size > 65536:
                previous = directory / "tray-cleanup.previous.log"
                previous.unlink(missing_ok=True)
                path.replace(previous)
            code = getattr(error, "winerror", getattr(error, "hresult", None))
            with path.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps({"at": datetime.now(timezone.utc).isoformat(), "phase": phase,
                                         "error_type": type(error).__name__, "windows_error": code}) + "\n")
        except Exception:
            pass  # A cleanup logger must not prevent another resource closing.

    def _cleanup_phase(self, phase, action, *args, benign_codes=(), **kwargs):
        try:
            action(*args, **kwargs)
            return True
        except Exception as error:
            code = getattr(error, "winerror", getattr(error, "hresult", None))
            if code not in benign_codes:
                self._cleanup_diagnostic(phase, error)
            return False

    def _kill_timer(self):
        kill = ctypes.windll.user32.KillTimer
        kill.argtypes = [wintypes.HWND, ctypes.c_size_t]
        kill.restype = wintypes.BOOL
        kill(self.hwnd, 1)

    def _remove_icon_and_timer(self):
        if not getattr(self, "hwnd", 0) or getattr(self, "_window_destroyed", False):
            return
        if not self.gui.IsWindow(self.hwnd):
            self._timer_active = self._icon_registered = False
            return
        if getattr(self, "_timer_active", False):
            self._timer_active = False
            self._cleanup_phase("timer-stop", self._kill_timer, benign_codes=(1400,))
        if getattr(self, "_icon_registered", False):
            self._icon_registered = False
            self._cleanup_phase("icon-delete", self.gui.Shell_NotifyIcon, self.gui.NIM_DELETE,
                                (self.hwnd, 0))

    def _destroy_window(self):
        if not getattr(self, "hwnd", 0) or getattr(self, "_window_destroyed", False):
            return
        hwnd = self.hwnd
        self._window_destroyed = True
        self.hwnd = 0
        destroyed = False
        try:
            if self.gui.IsWindow(hwnd):
                destroyed = self._cleanup_phase("window-destroy", self.gui.DestroyWindow, hwnd, benign_codes=(1400,))
        finally:
            if not destroyed:
                # Failed/already-absent HWND teardown may not deliver WM_DESTROY.
                # Do not leave PumpMessages stuck after a normal explicit Exit.
                self._cleanup_phase("message-loop-stop", self.gui.PostQuitMessage, 0)

    def _cleanup(self):
        with self.lock:
            self._closing = True
            self.icon_visible = False
            self.stopped.set()
        self._cleanup_phase("tray-shell-cleanup", self._remove_icon_and_timer)
        self._cleanup_phase("child-window-close", self.child_window.close)
        self._cleanup_phase("bridge-close", self.bridge.close)
        if self.worker:
            self._cleanup_phase("worker-join", self.worker.join, timeout=3)
        if getattr(self, "_visibility_event", None) is not None:
            self._cleanup_phase("visibility-close", self._visibility_event.Close)
            self._visibility_event = None
        self._cleanup_phase("window-cleanup", self._destroy_window)

    def run(self):
        import pywintypes

        try:
            from .installation import installed_child_sid
            self.child_sid = current_sid()
            mode = getattr(self, "mode", "child")
            if self.child_sid == "S-1-5-18" or process_is_elevated(os.getpid()):
                raise RuntimeError("Mở OpenGuard Kids bình thường trong phiên Windows của bạn. Giao diện không cần quyền quản trị.")
            if mode == "child":
                if (installed_child_sid() != self.child_sid
                        or not interactive_session_matches(os.getpid(), self.child_sid)
                        or process_identity(os.getpid()) != (self.child_sid, False)):
                    raise RuntimeError("Hãy đăng nhập trực tiếp vào tài khoản Windows chuẩn đã ghép của trẻ. Không mở Tray bằng RunAs trong desktop của tài khoản khác.")
            try:
                self._add_icon()
            except pywintypes.error as error:
                if mode != "child" or error.winerror not in TASKBAR_STARTUP_ERRORS:
                    raise
                # Explorer can reject NIM_ADD during logon. Keep the message
                # loop alive so the existing timer can retry registration.
                # No visibility is reported until Shell_NotifyIcon succeeds.
                self._cleanup_diagnostic("startup-icon-add", error)
            self.bridge.start()
            timer = ctypes.windll.user32.SetTimer
            timer.argtypes = [wintypes.HWND, ctypes.c_size_t, wintypes.UINT, ctypes.c_void_p]
            timer.restype = ctypes.c_size_t
            if not timer(self.hwnd, 1, 1000, None):
                raise ctypes.WinError()
            self._timer_active = True
            if mode == "child":
                import win32event
                self._visibility_event = win32event.CreateEvent(None, False, False, None)
                self.worker = threading.Thread(target=self._pulse, daemon=True, name="OGK-Tray-Session")
                self.worker.start()
            if getattr(self, "open_ui", False):
                self.child_window.open()
            self.gui.PumpMessages()
        finally:
            self._cleanup()
