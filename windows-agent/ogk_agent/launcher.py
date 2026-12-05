"""Unelevated UI entry and per-user/session activation, independent of enforcement."""

from hashlib import sha256
from pathlib import Path
import argparse
import ctypes
from ctypes import wintypes
import json
import os
import subprocess
import time

from .config import frontend_dir, installation_dir, public_release

ACTIVATION_MESSAGE = "OpenGuardKids.OpenUI.v1"


class LauncherError(RuntimeError):
    """Only predefined user-facing startup messages, with no backend payload."""


def process_session_id(pid):
    session = wintypes.DWORD()
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    function = kernel.ProcessIdToSessionId
    function.argtypes = [wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    function.restype = wintypes.BOOL
    if not function(int(pid), ctypes.byref(session)):
        raise ctypes.WinError(ctypes.get_last_error())
    return session.value


def instance_class_name(sid, session_id):
    return f"OpenGuardKidsHost_{sha256(sid.encode()).hexdigest()[:24]}_{int(session_id)}"


def notify_existing(sid, *, attempts=1):
    """An untrusted window cannot acquire credentials or activate enforcement."""
    import pywintypes
    import win32gui
    import win32process
    import psutil
    from .windows import process_identity
    session = process_session_id(os.getpid())
    expected = (installation_dir() / "OpenGuardKids.exe").resolve()
    name = instance_class_name(sid, session)
    message = win32gui.RegisterWindowMessage(ACTIVATION_MESSAGE)
    for attempt in range(attempts):
        handles = []
        def inspect(hwnd, _):
            try:
                if win32gui.GetClassName(hwnd) == name:
                    handles.append(hwnd)
            except (OSError, pywintypes.error):
                pass
        win32gui.EnumWindows(inspect, None)
        for hwnd in handles:
            try:
                pid = win32process.GetWindowThreadProcessId(hwnd)[1]
                if (process_identity(pid)[0] != sid or process_session_id(pid) != session
                        or Path(psutil.Process(pid).exe()).resolve() != expected):
                    continue
                # GUI opens/focuses its own dedicated browser profile. This
                # message carries no data and can never send a pulse or lock.
                # Transfer this explicit shortcut click's foreground permission
                # to that one verified host, respecting Windows' focus rules.
                ctypes.windll.user32.AllowSetForegroundWindow(pid)
                win32gui.PostMessage(hwnd, message, 0, 0)
                return True
            except (OSError, ValueError, psutil.Error, pywintypes.error):
                continue
        if attempt + 1 < attempts:
            time.sleep(.1)
    return False


def select_mode(sid, enrolled):
    from .enrollment import standard_account
    from .windows import interactive_session_matches
    if enrolled != sid:
        return "view"
    try:
        standard_account(sid)
    except ValueError:
        return "view"
    return "child" if (interactive_session_matches(os.getpid(), sid)
                        and service_start_configuration() != 4) else "view"


def open_interactive_ui(expected_sid=None):
    """Open the installed shortcut with the desktop owner's limited token after UAC."""
    import pythoncom
    import win32com.client
    from uuid import uuid4
    from .installation import protected_installation, require_admin
    from .windows import primary_session_sid
    require_admin()
    root = protected_installation()
    pid = os.getpid()
    session = process_session_id(pid)
    sid = primary_session_sid(pid)
    if not sid or session <= 0 or (expected_sid is not None and sid != expected_sid):
        raise LauncherError("Chưa xác định được phiên Windows đang mở. Hãy mở OpenGuard Kids từ desktop của con.")
    # Setup can itself have been started with an administrator's credentials.
    # The WTS desktop owner, not Setup's original token, owns the visible UI.
    pythoncom.CoInitialize()
    try:
        scheduler = win32com.client.Dispatch("Schedule.Service")
        scheduler.Connect()
        folder = scheduler.GetFolder("\\")
        task = scheduler.NewTask(0)
        task.Principal.UserId = sid
        task.Principal.LogonType = 3  # Interactive token, no stored password
        task.Principal.RunLevel = 0  # Least privilege
        task.Settings.DisallowStartIfOnBatteries = False
        task.Settings.StopIfGoingOnBatteries = False
        task.Settings.ExecutionTimeLimit = "PT0S"
        action = task.Actions.Create(0)
        action.Path = str(root / "OpenGuardKids.exe")
        action.Arguments = "--open-ui"
        action.WorkingDirectory = str(root)
        name = "OpenGuardKids-Open-" + uuid4().hex
        registered = folder.RegisterTaskDefinition(name, task, 2, sid, None, 3)
        try:
            if primary_session_sid(pid) != sid:
                raise LauncherError("Phiên Windows đã thay đổi. Hãy mở OpenGuard Kids từ desktop của con.")
            registered.RunEx(None, 0x4 | 0x8, session, sid)
        finally:
            folder.DeleteTask(name, 0)
    finally:
        pythoncom.CoUninitialize()


def request_child_relaunch(host):
    """Only an explicit activation may leave a newly paired viewer for child mode."""
    if host.mode != "view" or host.stopped.is_set():
        return False
    from .installation import installed_child_sid
    from .windows import current_sid
    if select_mode(current_sid(), installed_child_sid()) != "child":
        return False
    host.relaunch_child = True
    host._close()
    return True


def spawn_child(ipc_name, frontend, *, open_ui):
    # The IPC service attests the actual OS argv; use a fresh real tray command.
    command = [str(installation_dir() / "OpenGuardKids.exe"), "tray", "--ipc-name", ipc_name,
               "--frontend-dir", str(frontend)]
    if open_ui:
        command.append("--open-ui")
    subprocess.Popen(command, cwd=installation_dir(), close_fds=True)


def service_start_configuration():
    """Read-only HKLM Start; do not demand child SERVICE_QUERY_CONFIG rights."""
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Services\OpenGuardKids",
                            access=winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
            return winreg.QueryValueEx(key, "Start")[0]
    except OSError:
        return None


def request_admin_exit():
    """A successful helper exit confirms verified DNS restoration and Service stop.

    Called on a background thread so UAC never blocks Tray pulses or its icon.
    """
    import psutil
    import pywintypes
    import pythoncom
    import subprocess
    import uuid
    import win32con
    import win32event
    import win32process
    from win32com.shell import shell, shellcon
    from .installation import protected_installation
    root = protected_installation()
    request_id = str(uuid.uuid4())
    pid = os.getpid()
    created = psutil.Process(pid).create_time()
    arguments = ["protection", "exit", "--request-id", request_id,
                 "--tray-pid", str(pid), "--tray-created", str(created)]
    handle = None
    pythoncom.CoInitialize()
    try:
        # pywin32 exposes SEE_MASK_NOASYNC under its original DDEWAIT name.
        launched = shell.ShellExecuteEx(fMask=shellcon.SEE_MASK_NOCLOSEPROCESS | shellcon.SEE_MASK_FLAG_DDEWAIT,
            lpVerb="runas", lpFile=str(root / "OpenGuardKidsAdmin.exe"),
            lpParameters=subprocess.list2cmdline(arguments), lpDirectory=str(root), nShow=win32con.SW_HIDE)
        handle = launched.get("hProcess")
        if handle is None or win32event.WaitForSingleObject(handle, 120_000) != win32event.WAIT_OBJECT_0:
            raise LauncherError("Chưa nhận được xác nhận từ Service. Tray vẫn đang hoạt động.")
        if win32process.GetExitCodeProcess(handle) != 0:
            raise LauncherError("Administrator chưa xác nhận hoặc Service từ chối thao tác. Tray vẫn đang hoạt động.")
        return True
    except pywintypes.error as error:
        if error.winerror == 1223:  # ERROR_CANCELLED from the Windows UAC dialog.
            return False
        raise LauncherError("Chưa thoát: cần Administrator chấp thuận qua Windows UAC.") from error
    finally:
        if handle is not None:
            handle.Close()
        pythoncom.CoUninitialize()


def launch_gui(argv=None):
    parser = argparse.ArgumentParser(description="OpenGuard Kids visible Windows UI")
    parser.add_argument("command", nargs="?", choices=["tray"])
    parser.add_argument("--ipc-name", default="OpenGuardKids")
    parser.add_argument("--frontend-dir", type=Path, default=frontend_dir())
    parser.add_argument("--autostart", action="store_true")
    parser.add_argument("--open-ui", action="store_true")
    parser.add_argument("--self-test-output", type=Path)
    args = parser.parse_args(argv)
    if args.self_test_output:
        release = public_release()
        args.self_test_output.write_text(json.dumps({"version": release["version"], "public_config_valid": True,
            "frontend_present": (args.frontend_dir / "index.html").is_file(), "mode": "frozen-smoke-no-host-changes"}), encoding="utf-8")
        return
    # Membership in Administrators does not imply an elevated launch. Normal
    # filtered-token administrator users may open the viewer without UAC.
    if ctypes.windll.shell32.IsUserAnAdmin():
        raise LauncherError("Mở OpenGuard Kids bình thường, không chọn Run as administrator. Giao diện không cần quyền quản trị.")
    from .installation import installed_child_sid
    from .windows import current_sid
    from .enrollment import companion_instance_guard
    sid = current_sid()
    mode = select_mode(sid, installed_child_sid())
    if args.autostart and mode != "child":
        return
    open_ui = args.open_ui or (not args.autostart and args.command is None)
    if open_ui and notify_existing(sid):
        return
    if mode == "child" and args.command != "tray":
        spawn_child(args.ipc_name, args.frontend_dir, open_ui=open_ui)
        return
    guard, already_running = companion_instance_guard(sid)
    host = None
    try:
        if already_running:
            if open_ui and not notify_existing(sid, attempts=30):
                raise LauncherError("Giao diện đang khởi động. Hãy thử lại shortcut sau vài giây; không có tiến trình đồng hành trùng được tạo.")
            return
        from .tray import ChildTray
        from .enrollment import request_pairing
        host = ChildTray(args.ipc_name, args.frontend_dir, mode=mode, open_ui=open_ui,
                         port=8766 if mode == "child" else 0, on_pair=request_pairing if mode == "view" else None)
        host.run()
    finally:
        if guard is not None:
            guard.Close()
    # The old viewer's browser/bridge and per-session instance guard are fully
    # released before the requested child process can acquire the guard.
    if host is not None and getattr(host, "relaunch_child", False) is True:
        spawn_child(args.ipc_name, args.frontend_dir, open_ui=True)
