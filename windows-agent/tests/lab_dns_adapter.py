"""Explicit administrator lab operation: selected adapter DNS plus guaranteed rollback.

Default diagnostics are read-only. `--apply --authorize-host-dns` requires a
healthy installed service with a trusted visible Tray and a live loopback53
proxy. No adapter is selected automatically. The snapshot is restored in finally.
"""

from pathlib import Path
from datetime import datetime, timezone
import argparse
import ctypes
import json
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ogk_agent.config import Config, default_data_dir
from ogk_agent.ipc import request
from ogk_agent.windows import DNSAdapters, current_sid, process_identity, require_administrator


def read_adapters():
    script = "$ErrorActionPreference='Stop'; Get-NetAdapter | ForEach-Object { $a=$_; $d=Get-DnsClientServerAddress -InterfaceIndex $a.InterfaceIndex -ErrorAction SilentlyContinue; [pscustomobject]@{InterfaceIndex=$a.InterfaceIndex;InterfaceGuid=([guid]$a.InterfaceGuid).ToString('D');Status=$a.Status;HardwareInterface=$a.HardwareInterface;Dns=@($d | Select-Object AddressFamily,ServerAddresses)} } | ConvertTo-Json -Depth 6 -Compress"
    result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script], capture_output=True, text=True, check=True, timeout=20)
    values = json.loads(result.stdout)
    return values if isinstance(values, list) else [values]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=default_data_dir())
    parser.add_argument("--interface-index", type=int, action="append")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--authorize-host-dns", action="store_true")
    parser.add_argument("--hold-seconds", type=int, default=3)
    parser.add_argument("--output", type=Path, default=ROOT / "tests/lab-dns-adapter-results.json")
    args = parser.parse_args()
    if args.apply and (not args.authorize_host_dns or not args.interface_index):
        parser.error("Applying DNS requires --authorize-host-dns and explicitly selected --interface-index")
    if not 0 <= args.hold_seconds <= 30:
        parser.error("Lab hold must be between zero and thirty seconds")
    before = read_adapters()
    identity, member_admin = process_identity(__import__("os").getpid())
    report = {"checked_at": datetime.now(timezone.utc).isoformat(), "mode": "apply-and-rollback" if args.apply else "read-only",
              "elevated": bool(ctypes.windll.shell32.IsUserAnAdmin()), "current_sid": identity,
              "current_user_admin_membership": member_admin, "before": before, "host_dns_changed": False,
              "checks": [], "snapshot_retained": False}
    adapter = DNSAdapters(args.data_dir / "dns-adapters.json")
    if args.apply:
        require_administrator()
        config = Config.read(args.data_dir / "config.json")
        status = request(config.ipc_name, {"op": "status"}, timeout_ms=5000)
        if not status.get("management_active"):
            raise RuntimeError("Visible trusted Tray and healthy running Agent are required; DNS was not changed")
        try:
            adapter.enable(args.interface_index)
            report["host_dns_changed"] = True
            report["during"] = read_adapters()
            for index in args.interface_index:
                actual = next(item for item in report["during"] if item["InterfaceIndex"] == index)
                report["checks"].append({"name": "selected adapter points to loopback53", "passed": all((binding["AddressFamily"] == 2 and binding["ServerAddresses"] == ["127.0.0.1"]) or (binding["AddressFamily"] == 23 and binding["ServerAddresses"] == ["::1"]) for binding in actual["Dns"])})
            result = subprocess.run(["nslookup.exe", "-debug", "tongdai111.vn"], capture_output=True, text=True, timeout=15, errors="replace")
            report["nslookup_default_adapter"] = {"return_code": result.returncode, "stdout": result.stdout, "stderr": result.stderr}
            time.sleep(args.hold_seconds)
        except BaseException as error:
            report["checks"].append({"name": "lab operation", "passed": False, "error_type": type(error).__name__})
        finally:
            try:
                adapter.restore()
            except BaseException as error:
                report["checks"].append({"name": "DNS rollback", "passed": False, "error_type": type(error).__name__})
            report["snapshot_retained"] = adapter.snapshot.exists()
            report["after"] = read_adapters()
            selected_guids = {item["InterfaceGuid"] for item in before if item["InterfaceIndex"] in args.interface_index}
            def selected_dns(values):
                return {item["InterfaceGuid"]: item["Dns"] for item in values if item["InterfaceGuid"] in selected_guids}
            report["checks"].append({"name": "exact selected adapter DNS restored", "passed": selected_dns(before) == selected_dns(report["after"]) and not adapter.snapshot.exists()})
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"mode": report["mode"], "elevated": report["elevated"], "admin_member": member_admin,
                      "adapter_count": len(before), "host_dns_changed": report["host_dns_changed"],
                      "passed": all(item["passed"] for item in report["checks"]), "snapshot_retained": report["snapshot_retained"]}))
    return 0 if all(item["passed"] for item in report["checks"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
