"""Explicit read-only installed peer probe, not a unittest or enrollment helper.

Run under the standard child's Windows identity for allow, and another local
identity for deny. This script does not start/stop Service, Tray, DNS or apps.
It never prints returned private family data or the bridge cookie/CSRF value.
"""

from datetime import datetime, timezone
from http.client import HTTPConnection
from pathlib import Path
from urllib.parse import urlsplit
import argparse
import json
import os
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bridge-origin", default="http://127.0.0.1:8766")
    parser.add_argument("--expected-child-sid", required=True)
    parser.add_argument("--execute-read-only", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    parsed = urlsplit(args.bridge_origin)
    if parsed.scheme != "http" or parsed.hostname != "127.0.0.1" or parsed.path not in ("", "/") or parsed.username or parsed.password or parsed.query or parsed.fragment:
        parser.error("Use only the installed exact IPv4 loopback bridge origin")
    from ogk_agent.windows import process_identity
    sid, admin = process_identity(os.getpid())
    same_child = sid == args.expected_child_sid
    report = {"checked_at": datetime.now(timezone.utc).isoformat(),
              "scope": "Read-only HTTP user-boundary probe of already-running installed Child bridge",
              "executed": args.execute_read_only, "caller_is_child": same_child,
              "caller_admin_membership": admin, "host_configuration_changed": False, "checks": []}
    if args.execute_read_only:
        connection = HTTPConnection(parsed.hostname, parsed.port or 80, timeout=5)
        try:
            for path in ("/child?agent=1", "/bridge/session"):
                connection.request("GET", path)
                response = connection.getresponse()
                # Discard the body and Set-Cookie without logging credentials.
                response.read()
                expected = 200 if same_child else 403
                report["checks"].append({"path": path, "status": response.status, "expected_status": expected, "passed": response.status == expected})
        except OSError as error:
            report["checks"].append({"name": "installed bridge reachable", "passed": False, "error_type": type(error).__name__})
        finally:
            connection.close()
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report))
    return 0 if all(row["passed"] for row in report["checks"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
