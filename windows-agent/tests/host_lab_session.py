"""Explicit lab only: pair the installed Agent and launch its real standard-user Tray.

Requires elevation and the DPAPI-protected disposable account created by
prepare_host_lab.py. A start is permitted only in that child's actual WTS
interactive session. Secondary RunAs on another user's desktop is refused
before any desktop ACL, service or process action. Management may enforce its
policy after a separately authorized start; do not run deferred lock tests.
"""

from pathlib import Path
from datetime import datetime, timezone
import argparse
import ctypes
from ctypes import wintypes
import json
import os
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "windows-agent"))


def account():
    import win32crypt
    return json.loads(win32crypt.CryptUnprotectData((ROOT / ".tmp/host-lab-credentials.dpapi").read_bytes(), None, None, None, 0)[1])


def require_primary_child_session(child_sid):
    from ogk_agent.windows import primary_session_sid
    if primary_session_sid(os.getpid()) != child_sid:
        raise RuntimeError("Unsafe lab start refused: use the enrolled child's real interactive Windows sign-in. Secondary RunAs on another user's desktop is not permitted.")


def desktop_access(child_sid, restore=False):
    import win32api
    import win32service
    import win32security
    state_path = ROOT / ".tmp/host-lab-desktop-acl.json"
    handles = {"station": win32service.GetProcessWindowStation(),
               "desktop": win32service.GetThreadDesktop(win32api.GetCurrentThreadId())}
    if restore:
        if not state_path.exists():
            return
        state = json.loads(state_path.read_text())
        for name, handle in handles.items():
            descriptor = win32security.ConvertStringSecurityDescriptorToSecurityDescriptor(state[name], 1)
            win32security.SetUserObjectSecurity(handle, win32security.DACL_SECURITY_INFORMATION, descriptor)
        state_path.unlink()
        return
    if state_path.exists():
        return
    state = {}
    for name, handle in handles.items():
        descriptor = win32security.GetUserObjectSecurity(handle, win32security.DACL_SECURITY_INFORMATION)
        state[name] = win32security.ConvertSecurityDescriptorToStringSecurityDescriptor(descriptor, 1, win32security.DACL_SECURITY_INFORMATION)
    state_path.write_text(json.dumps(state))
    for name, handle in handles.items():
        descriptor = win32security.GetUserObjectSecurity(handle, win32security.DACL_SECURITY_INFORMATION)
        acl = descriptor.GetSecurityDescriptorDacl()
        acl.AddAccessAllowedAceEx(win32security.ACL_REVISION, 0, 0x000F037F if name == "station" else 0x000F01FF,
                                 win32security.ConvertStringSidToSid(child_sid))
        descriptor.SetSecurityDescriptorDacl(1, acl, 0)
        win32security.SetUserObjectSecurity(handle, win32security.DACL_SECURITY_INFORMATION, descriptor)


def launch_child(executable, arguments):
    info = account()

    class STARTUPINFO(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("lpReserved", wintypes.LPWSTR), ("lpDesktop", wintypes.LPWSTR),
            ("lpTitle", wintypes.LPWSTR), ("dwX", wintypes.DWORD), ("dwY", wintypes.DWORD),
            ("dwXSize", wintypes.DWORD), ("dwYSize", wintypes.DWORD), ("dwXCountChars", wintypes.DWORD),
            ("dwYCountChars", wintypes.DWORD), ("dwFillAttribute", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
            ("wShowWindow", wintypes.WORD), ("cbReserved2", wintypes.WORD), ("lpReserved2", ctypes.POINTER(ctypes.c_byte)),
            ("hStdInput", wintypes.HANDLE), ("hStdOutput", wintypes.HANDLE), ("hStdError", wintypes.HANDLE)]

    class PROCESSINFO(ctypes.Structure):
        _fields_ = [("hProcess", wintypes.HANDLE), ("hThread", wintypes.HANDLE),
                    ("dwProcessId", wintypes.DWORD), ("dwThreadId", wintypes.DWORD)]

    startup = STARTUPINFO()
    startup.cb = ctypes.sizeof(startup)
    startup.lpDesktop = "winsta0\\default"
    process = PROCESSINFO()
    command = ctypes.create_unicode_buffer(subprocess.list2cmdline([str(executable), *arguments]))
    api = ctypes.WinDLL("advapi32", use_last_error=True)
    function = api.CreateProcessWithLogonW
    function.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
        wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD, wintypes.LPVOID, wintypes.LPCWSTR,
        ctypes.POINTER(STARTUPINFO), ctypes.POINTER(PROCESSINFO)]
    function.restype = wintypes.BOOL
    if not function(info["username"], ".", info["password"], 1, str(executable), command, 0x01000000,
                    None, str(executable.parent), ctypes.byref(startup), ctypes.byref(process)):
        raise ctypes.WinError(ctypes.get_last_error())
    ctypes.windll.kernel32.CloseHandle(process.hThread)
    ctypes.windll.kernel32.CloseHandle(process.hProcess)
    return process.dwProcessId


def parent(path, value):
    from urllib.request import Request, urlopen
    credential = json.loads((ROOT / ".tmp/agent-cloud-credentials.json").read_text())
    request = Request(credential["UI_BASE_URL"] + "/api" + path, method="POST", data=json.dumps(value).encode(), headers={
        "Origin": credential["UI_BASE_URL"], "Content-Type": "application/json",
        "Cookie": credential["cookie"], "X-CSRF-Token": credential["csrf"],
    })
    with urlopen(request, timeout=20) as response:
        return json.load(response)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["enroll", "start", "inspect", "close-tray", "restore-desktop", "browser"])
    args = parser.parse_args()
    if not ctypes.windll.shell32.IsUserAnAdmin():
        raise RuntimeError("Explicit elevated lab action required")
    installed = Path(r"C:\Program Files\OpenGuardKids")
    report = {"checked_at": datetime.now(timezone.utc).isoformat(), "action": args.action, "passed": False,
              "scope": "Authorized standard-account process on the current interactive lab desktop; not a separate Windows logon session."}
    info = account()
    try:
        if args.action == "enroll":
            code = parent("/enrollment", {"child_id": json.loads((ROOT / ".tmp/agent-cloud-credentials.json").read_text())["child_id"],
                                          "device_name": "Installed Windows lab Agent"})
            command = [str(installed / "OpenGuardKidsAdmin.exe"), "enroll-cli", "--child-sid", info["sid"],
                       "--device-name", "Installed Windows lab Agent", "--code-stdin", "--defer-start"]
            completed = subprocess.run(command, input=code["code"] + "\n", text=True, capture_output=True, timeout=50)
            report["enrollment_exit_code"] = completed.returncode
            if completed.returncode:
                # Keep diagnostics private. Never forward request/code/token output.
                (ROOT / ".tmp/host-lab-enroll-error.txt").write_text(completed.stderr)
                raise RuntimeError("Installed enrollment CLI failed")
            report["paired_standard_user"] = True
        elif args.action == "start":
            require_primary_child_session(info["sid"])
            desktop_access(info["sid"])
            import win32serviceutil
            try:
                win32serviceutil.StartService("OpenGuardKids")
                report["service_start_requested"] = True
            except Exception as error:
                if getattr(error, "winerror", None) != 1056:
                    report["service_start_error_code"] = getattr(error, "winerror", None)
                    raise
            pid = launch_child(installed / "OpenGuardKids.exe", ["tray", "--frontend-dir", str(installed / "frontend")])
            (ROOT / ".tmp/host-lab-tray.json").write_text(json.dumps({"pid": pid, "sid": info["sid"]}))
            report["tray_pid"] = pid
            import psutil
            from ogk_agent.windows import process_identity
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                if not psutil.pid_exists(pid):
                    raise RuntimeError("Installed Tray exited before readiness")
                time.sleep(1)
            report["identity"] = process_identity(pid)
            if process_identity(pid) != (info["sid"], False):
                raise RuntimeError("Tray is not running as the disposable standard child")
        elif args.action == "browser":
            profile = Path(r"C:\Users") / info["username"] / "AppData/Local/OpenGuardKids/BrowserLab"
            pid = launch_child(Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
                ["--user-data-dir=" + str(profile), "--no-first-run", "--no-default-browser-check",
                 "--remote-debugging-address=127.0.0.1", "--remote-debugging-port=8767",
                 "--window-size=480,600", "http://127.0.0.1:8766/child?agent=1"])
            (ROOT / ".tmp/host-lab-browser.json").write_text(json.dumps({"pid": pid, "sid": info["sid"]}))
            report["browser_pid"] = pid
        elif args.action == "inspect":
            import win32serviceutil
            import win32service
            report["service_state"] = win32serviceutil.QueryServiceStatus("OpenGuardKids")[1]
            import psutil
            report["agent_processes"] = [{"name": process.info["name"], "pid": process.pid}
                for process in psutil.process_iter(["name"]) if process.info["name"].lower().startswith("openguardkids")]
            diagnostic = Path(r"C:\ProgramData\OpenGuardKids\agent.log")
            if diagnostic.exists():
                (ROOT / ".tmp/host-lab-agent-private.log").write_text(diagnostic.read_text(encoding="utf-8"))
            child_log = Path(r"C:\Users") / info["username"] / "AppData/Local/OpenGuardKids/companion-error.log"
            if child_log.exists():
                (ROOT / ".tmp/host-lab-companion-error.log").write_text(child_log.read_text(encoding="utf-8"))
            bootstrap = Path(r"C:\ProgramData\OpenGuardKids\service-bootstrap.log")
            if bootstrap.exists():
                (ROOT / ".tmp/host-lab-bootstrap.log").write_text(bootstrap.read_text(encoding="utf-8"))
            import win32evtlog
            handle = win32evtlog.OpenEventLog(None, "Application")
            try:
                events = win32evtlog.ReadEventLog(handle, win32evtlog.EVENTLOG_BACKWARDS_READ | win32evtlog.EVENTLOG_SEQUENTIAL_READ, 0)
                messages = []
                for event in events:
                    if event.SourceName in ("OpenGuardKids", "Python Service", "Application Error"):
                        messages.append({"source": event.SourceName, "id": event.EventID, "strings": event.StringInserts})
                (ROOT / ".tmp/host-lab-events.json").write_text(json.dumps(messages))
            finally:
                win32evtlog.CloseEventLog(handle)
            from ogk_agent.ipc import request
            # Administrator reads do not impersonate a child's pulse.
            status = request("OpenGuardKids", {"op": "status"}, timeout_ms=5000)
            report["status"] = {key: status.get(key) for key in ("online", "policy_version", "management_active", "used_seconds", "locked", "last_sync", "network_error")}
            if report["service_state"] != win32service.SERVICE_RUNNING:
                raise RuntimeError("Installed Service is not running")
        elif args.action == "close-tray":
            import win32gui
            import win32con
            import win32process
            expected = json.loads((ROOT / ".tmp/host-lab-tray.json").read_text())["pid"]
            windows = []
            win32gui.EnumWindows(lambda hwnd, _: windows.append(hwnd) if win32process.GetWindowThreadProcessId(hwnd)[1] == expected else None, None)
            if not windows:
                raise RuntimeError("Expected Tray window not found")
            for hwnd in windows:
                win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
            report["close_requested"] = True
        elif args.action == "restore-desktop":
            desktop_access(info["sid"], restore=True)
            report["desktop_acl_restored"] = True
        report["passed"] = True
    except BaseException as error:
        report["error_type"] = type(error).__name__
        # Only predefined generic messages are emitted; credentials remain private.
        report["error"] = str(error) if isinstance(error, RuntimeError) else "Windows lab action failed; private diagnostics retained"
    path = ROOT / ("docs/testing/agent-host-" + args.action + "-results.json")
    path.write_text(json.dumps(report, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
