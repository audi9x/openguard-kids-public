"""Read-only 0.1.1 uninstall acceptance after Windows Settings finishes removal.

Never invokes the uninstaller, terminates processes, alters adapters or deletes
any file. A preceding DNS baseline is optional; missing evidence stays explicit.
"""

from datetime import datetime, timezone
from pathlib import Path
import argparse
import ctypes
import json
import sys
import winreg

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "windows-agent"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--authorize-readonly-host-lab", action="store_true", required=True)
    parser.add_argument("--receipt", type=Path, default=ROOT / "docs/testing/agent-0.1.1-uninstall-results.json")
    args = parser.parse_args()
    if not args.authorize_readonly_host_lab or not ctypes.windll.shell32.IsUserAnAdmin():
        raise RuntimeError("Explicit elevated read-only lab verification required.")
    receipt = args.receipt.resolve()
    if not receipt.is_relative_to((ROOT / "docs/testing").resolve()) or receipt.exists():
        raise RuntimeError("Use a new versioned receipt under docs/testing; previous evidence is preserved.")
    report = {"checked_at": datetime.now(timezone.utc).isoformat(), "passed": False, "host_settings_changed": False,
              "scope": "Read-only checks after actual Settings-driven uninstall. UAC/click path must be separately observed.", "results": []}
    def check(name, passed):
        report["results"].append({"name": name, "passed": bool(passed)})
    try:
        import pythoncom
        import pywintypes
        import win32com.client
        import psutil
        from ogk_agent.config import default_data_dir, program_files_dir
        from ogk_agent.installation import missing_task_error, service_exists
        from ogk_agent.windows import DNSAdapters
        check("SCM Service removed", not service_exists())
        pythoncom.CoInitialize()
        try:
            scheduler = win32com.client.Dispatch("Schedule.Service")
            scheduler.Connect()
            try:
                scheduler.GetFolder("\\").GetTask("OpenGuardKidsVisibleTray")
                check("Tray startup task removed", False)
            except pywintypes.com_error as error:
                check("Tray startup task removed", missing_task_error(error))
        finally:
            pythoncom.CoUninitialize()
        installation = program_files_dir() / "OpenGuardKids"
        data = default_data_dir()
        check("Installed GUI/Admin/Service/uninstaller files removed", not any((installation / name).exists() for name in ("OpenGuardKids.exe", "OpenGuardKidsAdmin.exe", "OpenGuardKidsService.exe", "unins000.exe")))
        check("Enrollment/key/cache and pending DNS selection removed", not any((data / name).exists() for name in ("config.json", "cache-key.dpapi", "cache.sqlite3", "cache.sqlite3-wal", "cache.sqlite3-shm", "dns-adapters.json", "upgrade-dns-pending.json", "upgrade-backup-0.1.1")))
        def registry_absent(subkey, name):
            try:
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, subkey, access=winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
                    winreg.QueryValueEx(key, name)
                    return False
            except FileNotFoundError:
                return True
        check("Agent logon/enrollment/install registry values removed", all(registry_absent(key, name) for key, name in ((r"SOFTWARE\Microsoft\Windows\CurrentVersion\Run", "OpenGuardKids"), (r"SOFTWARE\OpenGuardKids", "ChildSid"), (r"SOFTWARE\OpenGuardKids", "InstallPath"))))
        leftovers = []
        for process in psutil.process_iter(["exe"]):
            try:
                if process.info["exe"] and Path(process.info["exe"]).resolve().parent == installation.resolve():
                    leftovers.append(process.pid)
            except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
                continue
        check("No process remains from exact installed Agent folder", not leftovers)
        # Capture is read-only. Do not call restore() here: acceptance must not
        # repair the tested uninstaller or fabricate success by mutating DNS.
        raw = DNSAdapters._powershell("$ErrorActionPreference='Stop'; @(Get-NetAdapter | Where-Object { $_.Status -eq 'Up' -and $_.HardwareInterface } | ForEach-Object { Get-DnsClientServerAddress -InterfaceIndex $_.InterfaceIndex | Select-Object InterfaceIndex,AddressFamily,ServerAddresses }) | ConvertTo-Json -Depth 4 -Compress")
        adapters = json.loads(raw) if raw else []
        adapters = [] if adapters is None else adapters if isinstance(adapters, list) else [adapters]
        loopbacks = {"127.0.0.1", "::1"}
        check("Active physical adapter DNS has no abandoned Agent loopback", all(not (set(item.get("ServerAddresses", [])) & loopbacks) for item in adapters))
        report["passed"] = all(value["passed"] for value in report["results"])
    except Exception as error:
        report["error_type"] = type(error).__name__
        report["error"] = "Read-only uninstall acceptance could not complete; no host settings were changed."
    receipt.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({"passed": report["passed"], "receipt": str(receipt), "host_settings_changed": False}))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
