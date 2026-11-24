"""Versioned, read-only uninstall checks; never executes the registered command.

Inspect before uninstall, then verify after the explicitly authorized ordinary
uninstaller finishes. Registry-command invocation and Settings UI observation
are separate evidence; neither is invented by these filesystem/SCM checks.
"""

from datetime import datetime, timezone
from pathlib import Path
import argparse
import ctypes
from ctypes import wintypes
import json
import re
import sys
import winreg

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "windows-agent"))
UNINSTALL_KEY = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\{6B70D1A5-BDA1-4CC7-972D-DC584CDB3B5F}_is1"


def split_command(command):
    count = ctypes.c_int()
    shell = ctypes.WinDLL("shell32", use_last_error=True)
    function = shell.CommandLineToArgvW
    function.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_int)]
    function.restype = ctypes.POINTER(wintypes.LPWSTR)
    values = function(command, ctypes.byref(count))
    if not values:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return [values[index] for index in range(count.value)]
    finally:
        release = ctypes.WinDLL("kernel32", use_last_error=True).LocalFree
        release.argtypes = [wintypes.HLOCAL]
        release.restype = wintypes.HLOCAL
        release(ctypes.cast(values, wintypes.HLOCAL))


def command_is_canonical(command, installation):
    values = split_command(command)
    if not values or len(values) != 1:
        return False
    actual = Path(values[0])
    return (actual.is_absolute() and not actual.is_symlink() and not actual.is_junction()
            and actual.resolve() == (installation / "unins000.exe").resolve())


def read_registration():
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, UNINSTALL_KEY, access=winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
            return {name: winreg.QueryValueEx(key, name)[0] for name in ("DisplayName", "DisplayVersion", "UninstallString")}
    except FileNotFoundError:
        return None


def dns_rows():
    from ogk_agent.windows import DNSAdapters
    raw = DNSAdapters._powershell("$ErrorActionPreference='Stop'; @(Get-NetAdapter | Where-Object { $_.Status -eq 'Up' -and $_.HardwareInterface } | ForEach-Object { Get-DnsClientServerAddress -InterfaceIndex $_.InterfaceIndex | Select-Object InterfaceIndex,AddressFamily,ServerAddresses }) | ConvertTo-Json -Depth 4 -Compress")
    values = json.loads(raw) if raw else []
    return [] if values is None else values if isinstance(values, list) else [values]


def main():
    from ogk_agent import __version__
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=["before", "after"])
    parser.add_argument("--version", default=__version__)
    parser.add_argument("--authorize-readonly-host-lab", action="store_true", required=True)
    parser.add_argument("--receipt", type=Path)
    args = parser.parse_args()
    if not ctypes.windll.shell32.IsUserAnAdmin() or not args.authorize_readonly_host_lab:
        raise RuntimeError("Explicit elevated read-only acceptance required.")
    if not re.fullmatch(r"\d+\.\d+\.\d+", args.version):
        raise ValueError("Expected version must have three numeric parts.")
    receipt = (args.receipt or ROOT / f"docs/testing/agent-{args.version}-uninstall-{args.phase}-results.json").resolve()
    if not receipt.is_relative_to((ROOT / "docs/testing").resolve()) or receipt.exists():
        raise RuntimeError("A new versioned receipt inside docs/testing is required; existing evidence is preserved.")
    report = {"checked_at": datetime.now(timezone.utc).isoformat(), "version": args.version,
              "phase": args.phase, "passed": False, "host_settings_changed": False, "results": [],
              "settings_ui_click": "NOT_VERIFIED_BY_THIS_SCRIPT", "uac_observation": "NOT_VERIFIED_BY_THIS_SCRIPT"}
    def check(name, passed):
        report["results"].append({"name": name, "passed": bool(passed)})
    try:
        from ogk_agent.config import known_folder, default_data_dir, program_files_dir
        from ogk_agent.installation import missing_task_error, service_exists
        installation = program_files_dir() / "OpenGuardKids"
        directory = default_data_dir()
        desktop = known_folder(25) / "OpenGuard Kids.lnk"
        menu = known_folder(23) / "OpenGuard Kids"
        shortcuts = [desktop, *(menu / name for name in ("OpenGuard Kids.lnk", "Cấu hình và khôi phục DNS.lnk", "Gỡ OpenGuard Kids.lnk"))]
        registration = read_registration()
        rows = dns_rows()
        # Private adapter details stay in .tmp; public receipt has booleans.
        state_path = ROOT / f".tmp/agent-uninstall-{args.version}-dns-before.json"
        if args.phase == "before":
            check("Registered uninstall belongs to the expected application/version", registration and registration["DisplayName"].startswith("OpenGuard Kids") and registration["DisplayVersion"] == args.version)
            check("Registered command contains only canonical ProgramFiles unins000.exe", registration and command_is_canonical(registration["UninstallString"], installation))
            check("Canonical uninstaller exists", (installation / "unins000.exe").is_file())
            check("Installed Desktop and Start Menu UI shortcuts exist", desktop.is_file() and shortcuts[1].is_file())
            report["registered_uninstall_command"] = registration["UninstallString"] if registration else None
            if state_path.exists():
                raise RuntimeError("DNS baseline already exists; previous evidence preserved.")
            state_path.write_text(json.dumps(rows, indent=2), encoding="utf-8")
        else:
            import pythoncom
            import pywintypes
            import win32com.client
            import psutil
            check("Application uninstall registration removed", registration is None)
            check("SCM Service removed", not service_exists())
            pythoncom.CoInitialize()
            try:
                scheduler = win32com.client.Dispatch("Schedule.Service")
                scheduler.Connect()
                try:
                    scheduler.GetFolder("\\").GetTask("OpenGuardKidsVisibleTray")
                    check("Tray task removed", False)
                except pywintypes.com_error as error:
                    check("Tray task removed", missing_task_error(error))
            finally:
                pythoncom.CoUninitialize()
            check("All installer-created Desktop and Start Menu links removed", not any(path.exists() for path in shortcuts))
            check("Installed executable/uninstaller/frontend files removed", not any((installation / name).exists() for name in ("OpenGuardKids.exe", "OpenGuardKidsAdmin.exe", "OpenGuardKidsService.exe", "unins000.exe", "frontend/index.html", "public-config.json")))
            check("Known device keys, cache, DNS snapshot and upgrade backup removed", not any((directory / name).exists() for name in ("config.json", "cache-key.dpapi", "cache.sqlite3", "cache.sqlite3-wal", "cache.sqlite3-shm", "dns-adapters.json", "upgrade-dns-pending.json", "upgrade-backup-0.1.1")))
            def absent(key_path, name):
                try:
                    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key_path, access=winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
                        winreg.QueryValueEx(key, name)
                        return False
                except FileNotFoundError:
                    return True
            check("Agent Run, enrollment and InstallPath values removed", all(absent(key, name) for key, name in ((r"SOFTWARE\Microsoft\Windows\CurrentVersion\Run", "OpenGuardKids"), (r"SOFTWARE\OpenGuardKids", "ChildSid"), (r"SOFTWARE\OpenGuardKids", "InstallPath"))))
            remaining = []
            for process in psutil.process_iter(["exe"]):
                try:
                    if process.info["exe"] and Path(process.info["exe"]).resolve().parent == installation.resolve():
                        remaining.append(process.pid)
                except (psutil.Error, OSError):
                    continue
            check("No exact installation-folder process remains", not remaining)
            if state_path.exists():
                before = json.loads(state_path.read_text(encoding="utf-8"))
                def normalize(values):
                    return sorted((item["InterfaceIndex"], item["AddressFamily"], tuple(item.get("ServerAddresses", []))) for item in values)
                check("Physical adapter DNS unchanged during this no-DNS-apply regression", normalize(rows) == normalize(before))
            else:
                report["dns_baseline_comparison"] = "NOT_VERIFIED_NO_BASELINE"
        check("No active physical adapter retains 127.0.0.1 or ::1 DNS", all(not(set(item.get("ServerAddresses", [])) & {"127.0.0.1", "::1"}) for item in rows))
        report["passed"] = all(row["passed"] for row in report["results"])
    except Exception as error:
        report["error_type"] = type(error).__name__
        report["error"] = "Read-only check incomplete; no host settings or existing evidence changed."
    receipt.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({"passed": report["passed"], "receipt": str(receipt), "host_settings_changed": False}))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
