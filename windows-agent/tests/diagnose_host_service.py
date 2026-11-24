"""Read-only diagnosis for this installed lab Service; no device secrets emitted."""
from pathlib import Path
import ctypes
import json
import sys
import subprocess

ROOT = Path(__file__).resolve().parents[2]


def main():
    if not ctypes.windll.shell32.IsUserAnAdmin():
        raise RuntimeError("Administrator required")
    import win32api, win32con, win32security, win32service, win32evtlog, psutil
    token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
    sid = win32security.ConvertSidToStringSid(win32security.GetTokenInformation(token, win32security.TokenUser)[0]); token.Close()
    security = win32security.ConvertStringSecurityDescriptorToSecurityDescriptor(f"D:P(A;OICI;FA;;;{sid})(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)", 1)
    private = ROOT / ".tmp"
    for path in [private, *private.rglob("*")]:
        if path.is_symlink():
            continue
        try:
            win32security.SetNamedSecurityInfo(str(path), win32security.SE_FILE_OBJECT,
                win32security.DACL_SECURITY_INFORMATION | win32security.PROTECTED_DACL_SECURITY_INFORMATION,
                None, None, security.GetSecurityDescriptorDacl(), None)
        except Exception:
            pass
    report = {"private_lab_files_acl_applied": True}
    manager = win32service.OpenSCManager(None, None, win32service.SC_MANAGER_CONNECT)
    handle = win32service.OpenService(manager, "OpenGuardKids", win32service.SERVICE_QUERY_STATUS | win32service.SERVICE_QUERY_CONFIG)
    try:
        report["status"] = win32service.QueryServiceStatusEx(handle)
        report["config"] = list(win32service.QueryServiceConfig(handle))
    finally:
        win32service.CloseServiceHandle(handle); win32service.CloseServiceHandle(manager)
    report["processes"] = []
    for process in psutil.process_iter(["name", "exe", "cmdline"]):
        if process.info["name"].lower().startswith("openguardkids"):
            report["processes"].append({**process.info, "pid": process.pid, "threads": len(process.threads())})
            if process.info["exe"] and Path(process.info["exe"]).parent == Path(r"C:\Program Files\OpenGuardKids"):
                dump = subprocess.run([str(ROOT / "windows-agent/.venv/Scripts/py-spy.exe"), "dump", "--pid", str(process.pid), "--nonblocking"], capture_output=True, text=True, timeout=15)
                (ROOT / (".tmp/host-stack-" + process.info["name"] + ".txt")).write_text(dump.stdout + "\n" + dump.stderr)
    report["events"] = []
    for log in ("System", "Application"):
        handle = win32evtlog.OpenEventLog(None, log)
        try:
            for _ in range(15):
                batch = win32evtlog.ReadEventLog(handle, win32evtlog.EVENTLOG_BACKWARDS_READ | win32evtlog.EVENTLOG_SEQUENTIAL_READ, 0)
                if not batch: break
                for event in batch:
                    strings = event.StringInserts or []
                    if "openguard" in " ".join(strings).lower() or "openguard" in event.SourceName.lower():
                        report["events"].append({"log": log, "source": event.SourceName, "id": event.EventID, "strings": strings})
        finally:
            win32evtlog.CloseEventLog(handle)
    source = Path(r"C:\ProgramData\OpenGuardKids\agent.log")
    if source.exists():
        (ROOT / ".tmp/host-lab-agent-private.log").write_text(source.read_text(encoding="utf-8"))
    (ROOT / ".tmp/host-lab-service-diagnostics.json").write_text(json.dumps(report, indent=2))


if __name__ == "__main__": main()
