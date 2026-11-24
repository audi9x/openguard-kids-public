"""Recover only the measured hung OpenGuard lab process before normal uninstall."""
from pathlib import Path
import ctypes
import json
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]


def main():
    if not ctypes.windll.shell32.IsUserAnAdmin():
        raise RuntimeError("Administrator required")
    import win32service, psutil
    manager = win32service.OpenSCManager(None, None, win32service.SC_MANAGER_CONNECT)
    service = win32service.OpenService(manager, "OpenGuardKids", win32service.SERVICE_QUERY_STATUS | win32service.SERVICE_QUERY_CONFIG | win32service.SERVICE_CHANGE_CONFIG)
    try:
        status = win32service.QueryServiceStatusEx(service)
        expected = Path(r"C:\Program Files\OpenGuardKids\OpenGuardKidsService.exe")
        if status["CurrentState"] != win32service.SERVICE_STOP_PENDING or status["ProcessId"] != 5084:
            raise RuntimeError("Measured stuck lab service changed; forced cleanup refused")
        process = psutil.Process(5084)
        if Path(process.exe()).resolve() != expected.resolve():
            raise RuntimeError("PID belongs to another executable; no process terminated")
        if Path(r"C:\ProgramData\OpenGuardKids\dns-adapters.json").exists():
            raise RuntimeError("DNS snapshot requires restoration before forced cleanup")
        win32service.ChangeServiceConfig2(service, win32service.SERVICE_CONFIG_FAILURE_ACTIONS,
            {"ResetPeriod": 0, "RebootMsg": "", "Command": "", "Actions": []})
        process.terminate()
        process.wait(timeout=10)
    finally:
        win32service.CloseServiceHandle(service); win32service.CloseServiceHandle(manager)
    result = {"forced_lab_pid": 5084, "image_verified": True, "recovery_disabled_for_cleanup": True,
              "dns_snapshot_absent": True, "reason": "Measured blocking PipeServer.close; not a graceful-stop PASS"}
    (ROOT / "docs/testing/agent-old-build-forced-recovery.json").write_text(json.dumps(result, indent=2))
    script = ROOT / "windows-agent/packaging/test-installer-lab.ps1"
    completed = subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), "-Action", "Uninstall"], capture_output=True, timeout=60)
    if completed.returncode:
        (ROOT / ".tmp/host-lab-forced-cleanup-error.txt").write_bytes(completed.stderr)
    return completed.returncode


if __name__ == "__main__": raise SystemExit(main())
