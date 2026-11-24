"""Read-only native app identity/flags and optional shortcut-reuse comparison.

The operator opens shortcuts separately. This probe never starts/stops a process,
presses a key, focuses a window, calls an Agent API, or changes Service/DNS/profile.
"""

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sys
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "windows-agent"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from inspect_viewer012 import inspect as basic_inspect

SECURITY_DISABLE_NAMES = frozenset({
    "--no-sandbox", "--disable-setuid-sandbox", "--disable-web-security",
    "--ignore-certificate-errors", "--ignore-certificate-errors-spki-list",
    "--allow-running-insecure-content", "--disable-site-isolation-trials",
    "--disable-extensions", "--disable-component-extensions-with-background-pages",
})


def browser_flags(arguments):
    names = [argument.split("=", 1)[0] for argument in arguments if argument.startswith("--")]
    unsafe = [name for name in names if name in SECURITY_DISABLE_NAMES]
    for argument in arguments:
        if argument.startswith("--disable-features=") and any(
                feature.lower() in {"isolateorigins", "siteperprocess", "sandbox", "safebrowsing"}
                for feature in argument.split("=", 1)[1].split(",")):
            unsafe.append("--disable-features=<security-feature>")
    app = next((argument.split("=", 1)[1] for argument in arguments if argument.startswith("--app=")), None)
    parsed = urlsplit(app or "")
    return {"argument_names": names, "disable_sync": "--disable-sync" in names,
            "security_disable_flags": sorted(set(unsafe)),
            "local_child_app_url": bool(parsed.scheme == "http" and parsed.hostname == "127.0.0.1"
                                        and parsed.path == "/child" and parsed.query == "agent=1"
                                        and not parsed.username and not parsed.password),
            "bridge_origin": f"http://127.0.0.1:{parsed.port}" if parsed.hostname == "127.0.0.1" and parsed.port else None}


def strict_app_id(value):
    return isinstance(value, str) and (".127.0.0.1_/child." in value or value.endswith(".127.0.0.1_/child"))


def compare_receipts(baseline, current):
    previous = baseline.get("strict_app_windows", [])
    present = current.get("strict_app_windows", [])
    before_ids = {(row["hwnd"], row["pid"], row["process_create_time"]) for row in previous}
    now_ids = {(row["hwnd"], row["pid"], row["process_create_time"]) for row in present}
    before_hosts = {row["pid"] for row in baseline.get("hosts", []) if row.get("same_user")}
    now_hosts = {row["pid"] for row in current.get("hosts", []) if row.get("same_user")}
    return {"baseline_present": True,
            "one_app_before_and_after": len(previous) == len(present) == 1,
            "same_app_hwnd_pid_and_creation_time": bool(before_ids and before_ids == now_ids),
            "same_single_host_pid": len(before_hosts) == len(now_hosts) == 1 and before_hosts == now_hosts,
            "currently_foreground_same_app": len(present) == 1 and present[0].get("foreground") is True,
            "note": "The operator performs shortcut actions separately; this compares read-only snapshots only."}


def inspect():
    import psutil
    import pywintypes
    import win32api
    import win32gui
    import win32process
    from ogk_agent.child_window import browser_executable, process_session, profile_argument, window_app_id
    from ogk_agent.config import known_folder
    from ogk_agent.windows import current_sid, process_identity, process_is_elevated

    report = basic_inspect()
    sid, session = current_sid(), process_session(os.getpid())
    profiles = {(known_folder(28) / "OpenGuardKids/ChildWindow" / name).resolve(): name
                for name in ("ChromeProfile", "EdgeProfile")}
    processes, strict, fallback, auxiliary = {}, [], [], []
    foreground = win32gui.GetForegroundWindow()

    def observe(hwnd, _):
        try:
            if not win32gui.IsWindowVisible(hwnd) or not win32gui.GetClassName(hwnd).startswith("Chrome_WidgetWin_"):
                return
            pid = win32process.GetWindowThreadProcessId(hwnd)[1]
            process = psutil.Process(pid)
            arguments = process.cmdline()
            profile = profile_argument(arguments)
            if not profile or Path(profile).resolve() not in profiles or process_identity(pid)[0] != sid:
                return
            if process_session(pid) != session or process_is_elevated(pid):
                return
            image = Path(process.exe()).resolve()
            if image.name.lower() not in {"chrome.exe", "msedge.exe"}:
                return
            flags = browser_flags(arguments)
            processes[pid] = {"pid": pid, "browser": image.name, "profile": profiles[Path(profile).resolve()],
                              "same_user_session_unelevated": True, **flags}
            app_id = window_app_id(hwnd)
            row = {"hwnd": hwnd, "pid": pid, "process_create_time": process.create_time(),
                   "browser": image.name, "app_user_model_id": app_id, "foreground": foreground == hwnd,
                   "minimized": bool(win32gui.IsIconic(hwnd)), "owner_window": win32gui.GetWindow(hwnd, 4)}
            if strict_app_id(app_id):
                rectangle = list(win32gui.GetWindowRect(hwnd))
                work = list(win32api.GetMonitorInfo(win32api.MonitorFromWindow(hwnd, 2))["Work"])
                row.update({"bounds": rectangle, "work_area": work,
                            "inside_work_area": rectangle[0] >= work[0] and rectangle[1] >= work[1]
                                                and rectangle[2] <= work[2] and rectangle[3] <= work[3]})
                strict.append(row)
            else:
                title = win32gui.GetWindowText(hwnd)
                if app_id is None and title.startswith("OpenGuard Kids"):
                    row["classification"] = "own-title-fallback-only-not-strict-appid"
                    fallback.append(row)
                else:
                    row["classification"] = "translation" if "translat" in title.lower() else "auxiliary"
                    auxiliary.append(row)
        except (OSError, ValueError, psutil.Error, pywintypes.error, pywintypes.com_error):
            pass

    win32gui.EnumWindows(observe, None)
    try:
        chrome = browser_executable()
        availability = {"existing_chrome_available": chrome.name.lower() == "chrome.exe",
                        "chrome_only_no_edge_fallback": True}
    except FileNotFoundError:
        availability = {"existing_chrome_available": False, "chrome_only_no_edge_fallback": True,
                        "limitation": "No supported app browser. Launcher reports Chrome requirement; Edge-only acceptance is HOLD."}
    report.update({"checked_at": datetime.now(timezone.utc).isoformat(), "strict_app_windows": strict,
                   "title_fallback_windows": fallback, "owned_auxiliary_windows": auxiliary,
                   "owned_browser_processes": list(processes.values()), "browser_availability": availability,
                   "read_only_native_assertions": {
                       "exactly_one_strict_app_window": len(strict) == 1,
                       "strict_app_inside_work_area": len(strict) == 1 and strict[0]["inside_work_area"],
                       "no_owned_translation_windows": not any(row["classification"] == "translation" for row in auxiliary),
                       "no_owned_auxiliary_windows": not auxiliary,
                       "app_uses_chrome": len(strict) == 1 and strict[0]["browser"].lower() == "chrome.exe",
                       "all_owned_browser_processes_disable_sync": bool(processes) and all(row["disable_sync"] for row in processes.values()),
                       "no_browser_security_disable_flags": all(not row["security_disable_flags"] for row in processes.values()),
                       "service_stays_stopped": report["service_state"] == "stopped"},
                   "probe_performed_input_or_process_action": False,
                   "limitations": ["Read-only snapshots cannot establish which shortcut was clicked.",
                                   "Chrome must already exist; no Edge fallback or browser installation is performed.",
                                   "No Standard User enforcement or actual Windows lock is exercised."]})
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--receipt", type=Path, required=True)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--label", default="read-only snapshot")
    args = parser.parse_args()
    target = args.receipt.resolve()
    assert target.is_relative_to((ROOT / "docs/testing").resolve()) and not target.exists(), "Use a NEW receipt in docs/testing"
    value = inspect()
    value["operator_label"] = args.label
    if args.baseline:
        baseline = args.baseline.resolve()
        assert baseline.is_file() and baseline.is_relative_to((ROOT / "docs/testing").resolve()), "Use an existing local testing receipt"
        raw = baseline.read_bytes()
        value["comparison"] = compare_receipts(json.loads(raw), value)
        value["baseline_sha256"] = hashlib.sha256(raw).hexdigest()
    target.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"receipt": str(target), "read_only_native_assertions": value["read_only_native_assertions"],
                      "comparison": value.get("comparison")}, ensure_ascii=True))
