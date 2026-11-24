"""Explicit disposable Windows application enforcement lab; default is diagnostics.

--prepare only compiles a harmless self-closing WinForms executable in ignored
workspace storage. --authorize-host-app requires an elevated coordinated lab
window, installs copies in a dedicated lab folder and changes only the known
disposable child's policy. It never targets existing user/system applications.
"""

from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import argparse
import copy
import ctypes
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import uuid

ROOT = Path(__file__).resolve().parents[2]
AGENT = ROOT / "windows-agent"
sys.path.insert(0, str(AGENT))


def prepare():
    compiler = Path(r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe")
    if not compiler.is_file():
        raise RuntimeError("The Windows .NET Framework C# compiler is unavailable")
    folder = AGENT / ".tmp/lab-application"
    folder.mkdir(parents=True, exist_ok=True)
    source = folder / "OGKLabApp.cs"
    source.write_text(r'''using System;
using System.Windows.Forms;
class OGKLabApp {
    [STAThread] static void Main() {
        Application.EnableVisualStyles();
        var form = new Form { Text="OpenGuard Kids disposable lab app", Width=460, Height=140 };
        form.Controls.Add(new Label { Text="OpenGuard Kids: harmless lab window.\nCloses automatically after 20 seconds.", AutoSize=true, Left=20, Top=20 });
        var timer = new System.Windows.Forms.Timer { Interval=20000 };
        timer.Tick += delegate { timer.Stop(); form.Close(); };
        timer.Start();
        Application.Run(form);
    }
}''', encoding="utf-8")
    binary = folder / "OGKLabApp.exe"
    result = subprocess.run([str(compiler), "/nologo", "/target:winexe", "/platform:x64", "/optimize+",
                             "/reference:System.Windows.Forms.dll", "/reference:System.Drawing.dll", "/out:" + str(binary), str(source)],
                            capture_output=True, text=True, timeout=30)
    if result.returncode or not binary.is_file():
        raise RuntimeError("The harmless lab sample did not compile")
    return binary


def parent_request(credentials, path, payload=None):
    headers = {"Origin": credentials["UI_BASE_URL"], "Accept": "application/json",
               "Cookie": credentials["cookie"], "X-CSRF-Token": credentials["csrf"]}
    if payload is not None:
        headers["Content-Type"] = "application/json"
    message = Request(credentials["UI_BASE_URL"] + "/api" + path,
                      data=None if payload is None else json.dumps(payload).encode(),
                      method="GET" if payload is None else "POST", headers=headers)
    try:
        with urlopen(message, timeout=20) as response:
            return json.load(response)
    except HTTPError as error:
        raise RuntimeError("Disposable lab Parent API returned HTTP " + str(error.code)) from None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prepare", action="store_true")
    parser.add_argument("--authorize-host-app", action="store_true")
    parser.add_argument("--max-policy-wait-seconds", type=int, default=75)
    parser.add_argument("--output", type=Path, default=ROOT / "docs/testing/agent-host-application-results.json")
    args = parser.parse_args()
    if not 5 <= args.max_policy_wait_seconds <= 120:
        parser.error("Policy wait must be between 5 and 120 seconds")
    from ogk_agent.config import default_data_dir, installation_dir, program_files_dir
    from ogk_agent.ipc import request
    from ogk_agent.windows import current_sid, process_identity, require_administrator
    sample = AGENT / ".tmp/lab-application/OGKLabApp.exe"
    if args.prepare or args.authorize_host_app:
        sample = prepare()
    report = {"checked_at": datetime.now(timezone.utc).isoformat(),
              "scope": "Disposable harmless WinForms application under the dedicated standard lab account; no existing applications targeted",
              "authorized_execution": args.authorize_host_app, "prepared": sample.is_file(),
              "compiled_sample_sha256": hashlib.sha256(sample.read_bytes()).hexdigest() if sample.is_file() else None,
              "host_applications_changed": False, "checks": [], "observed_processes": [], "cleanup": []}
    if not args.authorize_host_app:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(json.dumps({"executed": False, "prepared": report["prepared"], "host_changed": False}))
        return 0

    require_administrator()
    from host_lab_session import account, launch_child
    import psutil
    import win32con
    import win32gui
    import win32process
    info = account()
    credentials = json.loads((ROOT / ".tmp/agent-cloud-credentials.json").read_text())
    fixture = json.loads((ROOT / ".tmp/agent-cloud-fixtures.json").read_text())
    if credentials["UI_BASE_URL"] != "https://mmt-ogk.vercel.app" or credentials["API_URL"] != "https://ihwddyjjivdeaztlhpvx.supabase.co" or credentials["parent_id"] != fixture["parent_id"] or fixture.get("cleaned"):
        raise RuntimeError("Disposable fixture identity is not valid; no policy change made")
    status = request("OpenGuardKids", {"op": "status"}, timeout_ms=5000)
    if not status.get("management_active") or status.get("child_id") != credentials["child_id"] or status.get("device_id") != credentials["installed_device_id"]:
        raise RuntimeError("Trusted installed Tray and the exact disposable device must be active")
    from ogk_agent.config import Config
    if Config.read(default_data_dir() / "config.json").child_sid != info["sid"]:
        raise RuntimeError("Installed child SID differs from the disposable Windows lab identity")
    folder = (program_files_dir() / "OpenGuardKids/lab-sample").resolve()
    if folder.parent != (program_files_dir() / "OpenGuardKids").resolve():
        raise RuntimeError("Unexpected lab application folder")
    if folder.exists():
        raise RuntimeError("A prior lab application folder exists; refusing to overwrite it")
    folder.mkdir()
    import win32security
    security = win32security.ConvertStringSecurityDescriptorToSecurityDescriptor(
        "D:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;GRGX;;;BU)", 1,
    )
    win32security.SetNamedSecurityInfo(str(folder), win32security.SE_FILE_OBJECT,
        win32security.DACL_SECURITY_INFORMATION | win32security.PROTECTED_DACL_SECURITY_INFORMATION,
        None, None, security.GetSecurityDescriptorDacl(), None)
    marker = folder / "ogk-disposable-lab.json"
    run_id = str(uuid.uuid4())
    marker.write_text(json.dumps({"run": run_id, "only_disposable_files": True}))
    binaries = [folder / "OGKLabApp.exe", folder / "OGKRenamed.exe"]
    for binary in binaries:
        shutil.copyfile(sample, binary)
    rule_id = "ogk-lab-" + run_id
    app_name = "OpenGuard disposable lab " + run_id[:8]
    changed_policy = False
    launched = []
    try:
        family = parent_request(credentials, "/family")
        if family["parent"]["id"] != credentials["parent_id"]:
            raise RuntimeError("Parent session is not the recorded disposable account")
        policy = next(row for row in family["policies"] if row["child_id"] == credentials["child_id"])
        document = copy.deepcopy(policy["document"])
        if len(document["apps"]) >= 500:
            raise RuntimeError("The disposable policy has no room for the lab rule")
        document["apps"].append({"id": rule_id, "name": app_name, "processName": "OGKLabApp.exe",
                                 "sha256": report["compiled_sample_sha256"], "allowed": False, "limitMinutes": 120,
                                 "scheduleEnabled": False, "schedule": {"start": "08:00", "end": "20:00"}})
        saved = parent_request(credentials, "/policy", {"child_id": credentials["child_id"], "expected_version": policy["version"], "document": document})
        changed_policy = True
        expected_version = saved["policy"]["version"]
        deadline = time.monotonic() + args.max_policy_wait_seconds
        while time.monotonic() < deadline:
            status = request("OpenGuardKids", {"op": "status"}, timeout_ms=5000)
            if status.get("management_active") and status.get("policy_version", 0) >= expected_version:
                break
            time.sleep(1)
        else:
            raise RuntimeError("Installed Agent did not receive the disposable blocking policy in time")
        report["checks"].append({"name": "Installed Agent receives signed blocking policy", "passed": True})
        report["host_applications_changed"] = True
        for binary in binaries:
            started = time.monotonic()
            pid = launch_child(binary, [])
            process = psutil.Process(pid)
            created = process.create_time()
            launched.append({"pid": pid, "created": created, "binary": binary})
            identity = process_identity(pid)
            if identity != (info["sid"], False):
                raise RuntimeError("The disposable sample did not run as the standard lab user")
            deadline = started + 8
            while process.is_running() and time.monotonic() < deadline:
                time.sleep(0.05)
            exited = not process.is_running()
            report["observed_processes"].append({"sample": binary.name, "standard_child_identity": True,
                                                   "exited_before_self_close": exited, "elapsed_seconds": round(time.monotonic() - started, 3)})
            report["checks"].append({"name": "Policy stops " + binary.name + " before its 20-second self-close", "passed": exited})
        status = request("OpenGuardKids", {"op": "status"}, timeout_ms=5000)
        notice = any(app_name in row.get("message", "") and "Người đặt quy tắc" in row.get("message", "") for row in status.get("notice_history", []))
        report["checks"].append({"name": "Child notice explains the blocked application and rule actor", "passed": notice})
        deadline = time.monotonic() + args.max_policy_wait_seconds
        matched = []
        while time.monotonic() < deadline:
            usage = parent_request(credentials, "/reports?child_id=" + credentials["child_id"] + "&period=today")
            matched = [row for row in usage["events"] if row["type"] == "blocked_app" and row["subject"] == app_name]
            if len(matched) >= 2:
                break
            time.sleep(2)
        report["checks"].append({"name": "Cloud reports contain actual Agent blocked_app events for both launches", "passed": len(matched) >= 2})
        report["blocked_app_events_observed"] = len(matched)
    except BaseException as error:
        report["checks"].append({"name": "Application lab completion", "passed": False, "error_type": type(error).__name__})
    finally:
        for item in launched:
            try:
                process = psutil.Process(item["pid"])
                if process.create_time() == item["created"] and Path(process.exe()).resolve() == item["binary"] and process_identity(item["pid"])[0] == info["sid"]:
                    process.terminate()
                    process.wait(timeout=5)
                report["cleanup"].append({"name": "Only generated sample process cleanup", "passed": True})
            except psutil.NoSuchProcess:
                report["cleanup"].append({"name": "Generated sample already exited", "passed": True})
            except BaseException as error:
                report["cleanup"].append({"name": "Generated sample cleanup", "passed": False, "error_type": type(error).__name__})
        if changed_policy:
            try:
                current = parent_request(credentials, "/family")
                policy = next(row for row in current["policies"] if row["child_id"] == credentials["child_id"])
                document = copy.deepcopy(policy["document"])
                document["apps"] = [rule for rule in document["apps"] if rule["id"] != rule_id]
                parent_request(credentials, "/policy", {"child_id": credentials["child_id"], "expected_version": policy["version"], "document": document})
                report["cleanup"].append({"name": "Remove only this run's temporary blocking rule", "passed": True})
            except BaseException as error:
                report["cleanup"].append({"name": "Temporary rule removal", "passed": False, "error_type": type(error).__name__})
        try:
            if json.loads(marker.read_text())["run"] != run_id:
                raise RuntimeError("Lab marker changed")
            for path in binaries + [marker]:
                path.unlink()
            folder.rmdir()
            report["cleanup"].append({"name": "Remove only generated lab sample files", "passed": True})
        except BaseException as error:
            report["cleanup"].append({"name": "Lab file removal", "passed": False, "error_type": type(error).__name__})
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    passed = all(row["passed"] for row in report["checks"] + report["cleanup"])
    print(json.dumps({"executed": True, "passed": passed, "checks": len(report["checks"]), "cleanup_passed": all(row["passed"] for row in report["cleanup"])}))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
