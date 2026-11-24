"""Explicit read-only acceptance of the installed 0.1.0 -> 0.1.1 transition.

Requires administrator to read the protected Agent SQLite/ACL. Never installs,
starts/stops processes or services, changes adapters, enrolls or alters a key.
Private hashes remain in .tmp; public receipts contain only check booleans.
"""

from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
import argparse
import ctypes
import hashlib
import json
import sqlite3
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "windows-agent"))


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def capture():
    import win32security
    import win32serviceutil
    import win32crypt
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from ogk_agent.config import default_data_dir
    from ogk_agent.ipc import request
    directory = default_data_dir()
    key = win32crypt.CryptUnprotectData((directory / "cache-key.dpapi").read_bytes(), None, None, None, 0)[1]
    cipher = AESGCM(key)
    with closing(sqlite3.connect((directory / "cache.sqlite3").as_uri() + "?mode=ro", uri=True)) as db:
        def setting(name, default=None):
            row = db.execute("SELECT value FROM settings WHERE key=?", (name,)).fetchone()
            if row is None:
                return default
            raw = row[0]
            return json.loads(cipher.decrypt(raw[:12], raw[12:], ("setting:" + name).encode()))
        credential = setting("credentials")
        if not credential or not credential.get("device_id"):
            raise RuntimeError("Installed cache has no enrollment; fixture was not replaced or initialized.")
        value = {"device_id": credential["device_id"], "child_id": credential["child_id"],
                 "config_sha256": sha(directory / "config.json"), "dpapi_blob_sha256": sha(directory / "cache-key.dpapi"),
                 "credential_hashes": {key: hashlib.sha256(str(item).encode()).hexdigest() for key, item in credential.items()},
                 "policy_version": setting("policy_version"), "counter": setting("counter", {}),
                 "request_outbox_ids": [row[0] for row in db.execute("SELECT id FROM request_outbox ORDER BY id")],
                 "event_count": db.execute("SELECT count(*) FROM events").fetchone()[0], "sqlite_quick_check": db.execute("PRAGMA quick_check").fetchone()[0],
                 "acl": {}, "service_state": win32serviceutil.QueryServiceStatus("OpenGuardKids")[1]}
    deadline = time.monotonic() + 5
    while True:
        try:
            status = request("OpenGuardKids", {"op": "status"}, timeout_ms=2000)
            break
        except OSError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(.25)
    value["status"] = {key: status.get(key) for key in ("device_id", "child_id", "management_active", "online", "policy_version", "used_seconds")}
    for name in ("config.json", "cache-key.dpapi", "cache.sqlite3"):
        descriptor = win32security.GetFileSecurity(str(directory / name), win32security.DACL_SECURITY_INFORMATION)
        value["acl"][name] = win32security.ConvertSecurityDescriptorToStringSecurityDescriptor(descriptor, 1, win32security.DACL_SECURITY_INFORMATION)
    return value


def inspect_host(after, before):
    import psutil
    import pythoncom
    import win32api
    import win32com.client
    from ogk_agent.config import program_files_dir, default_data_dir
    from ogk_agent.windows import process_identity
    from host_lab_session import account
    installation = program_files_dir() / "OpenGuardKids"
    sid = account()["sid"]
    results = []
    def check(name, passed, **details):
        results.append({"name": name, "passed": bool(passed), **details})
    check("Same Cloud device and child identity", after["device_id"] == before["device_id"] and after["child_id"] == before["child_id"])
    check("Enrollment config and DPAPI key bytes preserved", all(after[field] == before[field] for field in ("config_sha256", "dpapi_blob_sha256")))
    # Supabase access/refresh tokens can legitimately rotate after reconnect.
    stable = ("device_id", "child_id", "policy_public_key", "purge_token")
    check("Stable device credential fields preserved; session refresh allowed", all(after["credential_hashes"].get(field) == before["credential_hashes"].get(field) for field in stable))
    check("Protected config/key/SQLite DACLs preserved", after["acl"] == before["acl"])
    same_day = after["counter"].get("day") == before["counter"].get("day")
    check("Same-day durable used counter and granted extra time preserved", same_day and after["counter"].get("used_seconds", -1) >= before["counter"].get("used_seconds", 0) and after["counter"].get("extra_seconds") == before["counter"].get("extra_seconds"))
    check("Valid SQLite and retained policy version", after["sqlite_quick_check"] == "ok" and after["policy_version"] >= before["policy_version"])
    missing = set(before["request_outbox_ids"]) - set(after["request_outbox_ids"])
    check("Prior queued request IDs remain pending (or require separate Cloud ACK evidence)", not missing, queued_before=len(before["request_outbox_ids"]), queued_after=len(after["request_outbox_ids"]), missing_count=len(missing))
    versions = []
    for name in ("OpenGuardKids.exe", "OpenGuardKidsAdmin.exe", "OpenGuardKidsService.exe"):
        version = win32api.GetFileVersionInfo(str(installation / name), "\\")
        versions.append((version["FileVersionMS"] >> 16, version["FileVersionMS"] & 0xFFFF, version["FileVersionLS"] >> 16, version["FileVersionLS"] & 0xFFFF))
    check("All installed binary resources are 0.1.1.0", all(value == (0, 1, 1, 0) for value in versions))
    check("Installed Service running with authenticated visible Tray and Cloud online", after["service_state"] == 4 and after["status"].get("management_active") and after["status"].get("online"))
    pythoncom.CoInitialize()
    try:
        wmi = win32com.client.GetObject("winmgmts:")
        services = list(wmi.ExecQuery("SELECT Name,PathName,StartName,State FROM Win32_Service WHERE Name='OpenGuardKids'"))
        check("Single canonical LocalSystem Service", len(services) == 1 and services[0].StartName == "LocalSystem" and Path(str(services[0].PathName).strip('"')).resolve() == (installation / "OpenGuardKidsService.exe").resolve())
        scheduler = win32com.client.Dispatch("Schedule.Service")
        scheduler.Connect()
        tasks = [task for task in scheduler.GetFolder("\\").GetTasks(1) if task.Name == "OpenGuardKidsVisibleTray"]
        check("Single standard-user Tray task retains exact enrolled lab SID", len(tasks) == 1 and tasks[0].Definition.Principal.UserId == sid and tasks[0].Definition.Principal.RunLevel == 0)
    finally:
        pythoncom.CoUninitialize()
    trays = []
    session_owners = []
    expected = (installation / "OpenGuardKids.exe").resolve()
    for process in psutil.process_iter(["exe"]):
        try:
            if process.info["exe"] and Path(process.info["exe"]).resolve() == expected:
                trays.append(process_identity(process.pid))
                import win32security
                import win32ts
                from ctypes import wintypes
                session = wintypes.DWORD()
                if not ctypes.windll.kernel32.ProcessIdToSessionId(process.pid, ctypes.byref(session)):
                    raise ctypes.WinError()
                username = win32ts.WTSQuerySessionInformation(None, session.value, win32ts.WTSUserName)
                domain = win32ts.WTSQuerySessionInformation(None, session.value, win32ts.WTSDomainName)
                if not username:
                    raise RuntimeError("Tray has no primary interactive Windows user.")
                owner = win32security.LookupAccountName(None, (domain + "\\" if domain else "") + username)[0]
                session_owners.append(win32security.ConvertSidToStringSid(owner))
        except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
            continue
    check("Exactly one installed Tray process belongs to the standard lab user", trays == [(sid, False)])
    check("Actual WTS primary session owner is the enrolled child; secondary RunAs is rejected", session_owners == [sid])
    status_path = default_data_dir() / "installer-status.json"
    if status_path.is_file():
        status = json.loads(status_path.read_text(encoding="utf-8"))
        details = status.get("result", {})
        check("Installer reports actual upgrade, exact quiesced preservation and no pending recovery", status.get("passed") and details.get("upgrade") is True and details.get("enrollment_and_cache_preserved") and not details.get("pending_standard_user_logon"))
    else:
        check("Installer safe phase result exists", False)
    check("Protected rollback transaction completed", not (default_data_dir() / "upgrade-backup-0.1.1").exists())
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--authorize-readonly-host-lab", action="store_true", required=True)
    parser.add_argument("--receipt", type=Path, default=ROOT / "docs/testing/agent-0.1.1-upgrade-results.json")
    args = parser.parse_args()
    if not args.authorize_readonly_host_lab or not ctypes.windll.shell32.IsUserAnAdmin():
        raise RuntimeError("Explicit elevated read-only lab verification required.")
    receipt = args.receipt.resolve()
    if not receipt.is_relative_to((ROOT / "docs/testing").resolve()) or receipt.exists():
        raise RuntimeError("Use a new versioned receipt path under docs/testing; previous evidence is never overwritten.")
    report = {"checked_at": datetime.now(timezone.utc).isoformat(), "passed": False, "host_settings_changed": False,
              "scope": "Actual installed upgrade read-only acceptance; no reboot/quota/lock or long offline tests", "results": []}
    try:
        before = json.loads((ROOT / ".tmp/agent011-state-before.json").read_text(encoding="utf-8-sig"))
        after = capture()
        (ROOT / ".tmp/agent011-state-after.json").write_text(json.dumps(after, indent=2), encoding="utf-8")
        report["results"] = inspect_host(after, before)
        report["passed"] = all(row["passed"] for row in report["results"])
    except Exception as error:
        report["error_type"] = type(error).__name__
        report["error"] = "Read-only upgrade validation failed; private state retained in .tmp; no credentials emitted."
    receipt.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"passed": report["passed"], "receipt": str(receipt), "host_settings_changed": False}))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
