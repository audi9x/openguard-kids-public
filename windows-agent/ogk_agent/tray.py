"""Visible tray in the enrolled child's interactive Windows session."""

from pathlib import Path
import ctypes
from ctypes import wintypes
import threading
import time
import webbrowser

from .bridge import ChildBridge
from .config import installation_dir
from .ipc import request
from .windows import current_sid, foreground_pid, idle_seconds, lock_workstation, session_locked


class ChildTray:
    def __init__(self, ipc_name, frontend_dir: Path, port=8766):
        import win32api
        import win32con
        import win32gui
        self.api, self.con, self.gui = win32api, win32con, win32gui
        self.ipc_name = ipc_name
        self.stopped = threading.Event()
        self.icon_visible = False
        self.pending_notices = []
        self.lock = threading.Lock()
        self.bridge = ChildBridge(ipc_name, frontend_dir, port)
        self.callback_message = win32con.WM_USER + 20
        self.taskbar_created = win32gui.RegisterWindowMessage("TaskbarCreated")
        self.class_name = "OpenGuardKidsTray_" + str(port)
        instance = win32api.GetModuleHandle(None)
        wc = win32gui.WNDCLASS()
        wc.hInstance = instance
        wc.lpszClassName = self.class_name
        wc.lpfnWndProc = {
            self.callback_message: self._tray_click,
            self.taskbar_created: self._explorer_ready,
            win32con.WM_TIMER: self._timer,
            win32con.WM_CLOSE: self._close,
            win32con.WM_DESTROY: self._destroy,
        }
        win32gui.RegisterClass(wc)
        self.hwnd = win32gui.CreateWindow(
            self.class_name, "OpenGuard Kids đồng hành", 0, 0, 0, 0, 0, 0, 0, instance, None,
        )
        icon_file = installation_dir() / "openguard.ico"
        self.icon = win32gui.LoadImage(0, str(icon_file), win32con.IMAGE_ICON, 32, 32, win32con.LR_LOADFROMFILE) if icon_file.is_file() else win32gui.LoadIcon(0, win32con.IDI_INFORMATION)
        self.worker = None

    def _add_icon(self):
        self.gui.Shell_NotifyIcon(self.gui.NIM_ADD, (
            self.hwnd, 0, self.gui.NIF_ICON | self.gui.NIF_MESSAGE | self.gui.NIF_TIP,
            self.callback_message, self.icon, "OpenGuard Kids đang đồng hành",
        ))
        self.icon_visible = True

    def _explorer_ready(self, *_):
        try:
            self._add_icon()
        except OSError:
            self.icon_visible = False
            self._close()
        return 0

    def _notify(self, title, message):
        self.gui.Shell_NotifyIcon(self.gui.NIM_MODIFY, (
            self.hwnd, 0, self.gui.NIF_INFO, self.callback_message, self.icon,
            "OpenGuard Kids", message[:255], 8000, title[:63], self.gui.NIIF_INFO,
        ))

    def _timer(self, *_):
        with self.lock:
            notices, self.pending_notices = self.pending_notices, []
        for notice in notices[:3]:
            self._notify(notice["title"], notice["message"])
        return 0

    def _tray_click(self, _hwnd, _message, _wparam, lparam):
        if lparam in (self.con.WM_LBUTTONUP, self.con.WM_LBUTTONDBLCLK):
            webbrowser.open(self.bridge.url)
        elif lparam == self.con.WM_RBUTTONUP:
            menu = self.gui.CreatePopupMenu()
            self.gui.AppendMenu(menu, self.con.MF_STRING, 1, "Mở giao diện của con")
            self.gui.AppendMenu(menu, self.con.MF_STRING, 2, "Dừng đồng hành và khôi phục DNS")
            x, y = self.gui.GetCursorPos()
            self.gui.SetForegroundWindow(self.hwnd)
            choice = self.gui.TrackPopupMenu(menu, self.con.TPM_RETURNCMD, x, y, 0, self.hwnd, None)
            self.gui.DestroyMenu(menu)
            if choice == 1:
                webbrowser.open(self.bridge.url)
            elif choice == 2:
                self._close()
        return 0

    def _pulse(self):
        while not self.stopped.is_set():
            try:
                value = request(self.ipc_name, {
                    "op": "pulse", "icon_visible": self.icon_visible,
                    "idle_seconds": idle_seconds(), "locked": session_locked(),
                    "foreground_pid": foreground_pid(),
                }, timeout_ms=2000)
                if value.get("error"):
                    raise RuntimeError("The service could not validate the visible companion.")
                with self.lock:
                    self.pending_notices.extend(value.get("notices", []))
                if value.get("lock_required") and not session_locked():
                    # This call executes in the user desktop, never in the service.
                    lock_workstation()
            except (OSError, ValueError, RuntimeError):
                pass
            self.stopped.wait(1)

    def _close(self, *_):
        self.icon_visible = False
        self.stopped.set()
        try:
            request(self.ipc_name, {
                "op": "pulse", "icon_visible": False, "idle_seconds": 301,
                "locked": session_locked(), "foreground_pid": 0,
            })
        except (OSError, ValueError, RuntimeError):
            pass
        self.gui.DestroyWindow(self.hwnd)
        return 0

    def _destroy(self, *_):
        self.gui.PostQuitMessage(0)
        return 0

    def run(self):
        if current_sid() == "S-1-5-18" or ctypes.windll.shell32.IsUserAnAdmin():
            raise RuntimeError("Tray must run inside the enrolled standard user's desktop.")
        try:
            self._add_icon()
            self.bridge.start()
            self._notify("OpenGuard Kids đã khởi động", "Biểu tượng này cho con biết chương trình đang đồng hành. Nhấn để xem thời gian, quy tắc và gửi yêu cầu.")
            timer = ctypes.windll.user32.SetTimer
            timer.argtypes = [wintypes.HWND, ctypes.c_size_t, wintypes.UINT, ctypes.c_void_p]
            timer.restype = ctypes.c_size_t
            if not timer(self.hwnd, 1, 1000, None):
                raise ctypes.WinError()
            self.worker = threading.Thread(target=self._pulse, daemon=True, name="OGK-Tray-Session")
            self.worker.start()
            self.gui.PumpMessages()
        finally:
            self.icon_visible = False
            self.stopped.set()
            self.bridge.close()
            if self.worker:
                self.worker.join(timeout=3)
            try:
                self.gui.Shell_NotifyIcon(self.gui.NIM_DELETE, (self.hwnd, 0))
            except OSError:
                pass
