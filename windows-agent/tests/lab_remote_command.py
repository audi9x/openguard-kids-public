"""Explicit installed-Agent grant/ACK acceptance check; never performs a lock.

Run only after the lab owner coordinates the installed Service and visible Tray.
This is not unittest-discoverable and importing it performs no network/OS action.
The existing Backend allows grants of 15/30 minutes, so this check uses 15.
"""

from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
import argparse
import ctypes
import json
import os
import sqlite3
import sys
import time
import uuid

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "windows-agent"))

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from ogk_agent.config import Config, default_data_dir
from ogk_agent.ipc import request as ipc_request
from ogk_agent.windows import load_cache_key


def read_private(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def parent_request(credentials, method, path, value=None):
    payload = json.dumps(value).encode("utf-8") if value is not None else None
    request = Request(credentials["UI_BASE_URL"] + "/api" + path, data=payload, method=method,
                      headers={"Origin": credentials["UI_BASE_URL"], "Accept": "application/json",
                               "Content-Type": "application/json", "Cookie": credentials["cookie"],
                               "X-CSRF-Token": credentials["csrf"]})
    try:
        with urlopen(request, timeout=15) as response:
            raw = response.read(2_097_153)
            if len(raw) > 2_097_152:
                raise ValueError("Response exceeds the lab size limit.")
            return json.loads(raw)
    except HTTPError as error:
        raise RuntimeError("Lab Parent request returned HTTP " + str(error.code)) from None


class ProtectedCacheReader:
    """SELECT-only access; does not open Cache or change WAL/connection settings."""
    def __init__(self, directory):
        self.path = (directory / "cache.sqlite3").resolve()
        if not self.path.is_file():
            raise RuntimeError("Installed Agent cache is unavailable.")
        self.aes = AESGCM(load_cache_key(directory / "cache-key.dpapi"))

    def decode(self, payload, context):
        return json.loads(self.aes.decrypt(payload[:12], payload[12:], context.encode("utf-8")))

    def select(self, sql, params):
        with sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True, timeout=5) as connection:
            return connection.execute(sql, params).fetchone()

    def setting(self, name):
        row = self.select("SELECT value FROM settings WHERE key=?", (name,))
        return self.decode(row[0], "setting:" + name) if row else None

    def command(self, command_id):
        row = self.select("SELECT status,result FROM commands WHERE id=?", (command_id,))
        return {"status": row[0], "result": self.decode(row[1], "command:" + command_id)} if row else None


def seconds_between(start, end):
    if not start or not end:
        return None
    return round((datetime.fromisoformat(end.replace("Z", "+00:00"))
                  - datetime.fromisoformat(start.replace("Z", "+00:00"))).total_seconds(), 3)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--timeout", type=float, default=20)
    parser.add_argument("--output", type=Path, default=ROOT / "docs/testing/agent-remote-command-results.json")
    args = parser.parse_args(argv)
    if os.environ.get("OGK_AGENT_REMOTE_LAB") != "authorized":
        raise RuntimeError("Set OGK_AGENT_REMOTE_LAB=authorized after the lab owner coordinates this real command.")
    if os.name != "nt" or not ctypes.windll.shell32.IsUserAnAdmin():
        raise RuntimeError("Run this explicit lab check elevated; it reads the protected installed cache.")
    if not 5 <= args.timeout <= 90:
        raise ValueError("Timeout must be between 5 and 90 seconds.")
    output = args.output.resolve()
    if not output.is_relative_to((ROOT / "docs/testing").resolve()):
        raise ValueError("Output must remain inside the project's docs/testing directory.")

    evidence = {
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "scope": "Real installed Windows Agent grant_time execution, durable encrypted cache and server ACK; no test-generated ACK, desktop lock, DNS or process termination.",
        "passed": False, "under_five_seconds": False, "lock_execution_tested": False,
        "grant_minutes": 15, "command_sent": False,
        "data_cleanup": "Lab owner retains the exact generated family for coordinated tests and removes it afterward; this helper never deletes users/devices or rolls back another command.",
    }
    try:
        credentials = read_private(ROOT / ".tmp/agent-cloud-credentials.json")
        fixture = read_private(ROOT / ".tmp/agent-cloud-fixtures.json")
        if (credentials.get("UI_BASE_URL") != "https://mmt-ogk.vercel.app"
                or credentials.get("API_URL") != "https://ihwddyjjivdeaztlhpvx.supabase.co"
                or fixture.get("project_ref") != "ihwddyjjivdeaztlhpvx"
                or fixture.get("parent_id") != credentials.get("parent_id") or fixture.get("cleaned")):
            raise ValueError("Only the active exact lab fixture may receive a command.")
        device_id = str(uuid.UUID(credentials["installed_device_id"]))
        child_id = str(uuid.UUID(credentials["child_id"]))
        directory = default_data_dir().resolve()
        config = Config.read(directory / "config.json")
        if config.supabase_url != credentials["API_URL"]:
            raise ValueError("Installed Agent belongs to another Backend.")
        cache = ProtectedCacheReader(directory)
        installed = cache.setting("credentials") or {}
        if installed.get("device_id") != device_id or installed.get("child_id") != child_id:
            raise ValueError("Installed device is not the generated lab device; no command was sent.")
        before = ipc_request(config.ipc_name, {"op": "status"}, timeout_ms=3000)
        if (before.get("device_id") != device_id or before.get("child_id") != child_id
                or before.get("purge_pending") or not before.get("management_active")):
            raise RuntimeError("The correct installed Agent and authenticated visible Tray must be active before the lab command.")
        before_counter = cache.setting("counter") or {}
        if "extra_seconds" not in before_counter or not before_counter.get("day"):
            raise RuntimeError("Installed counter has not been persisted yet.")
        family = parent_request(credentials, "GET", "/family")
        if (family.get("parent", {}).get("id") != credentials["parent_id"]
                or not any(row["id"] == device_id and row["child_id"] == child_id for row in family.get("devices", []))):
            raise ValueError("Parent ownership verification failed; no command was sent.")

        idempotency = str(uuid.uuid4())
        started = time.perf_counter()
        reply = parent_request(credentials, "POST", "/commands", {
            "device_id": device_id, "kind": "grant_time", "minutes": 15, "idempotency_key": idempotency,
        })
        command = reply.get("command", reply)
        command_id = str(uuid.UUID(command["id"]))
        evidence["command_sent"] = True
        # An interrupted test can be reconciled by the lab owner without issuing
        # a fresh grant. The journal contains identifiers, never credentials.
        (ROOT / ".tmp/agent-remote-command-journal.json").write_text(json.dumps({
            "parent_id": credentials["parent_id"], "child_id": child_id, "device_id": device_id,
            "command_id": command_id, "idempotency_key": idempotency,
        }), encoding="utf-8")

        transitions = [{"status": command.get("status", "pending"), "observed_after_seconds": round(time.perf_counter() - started, 3)}]
        terminal = None
        while time.perf_counter() - started < args.timeout:
            response = parent_request(credentials, "GET", "/commands?" + urlencode({"device_id": device_id}))
            found = next((row for row in response.get("commands", []) if row["id"] == command_id), None)
            if found:
                command = found
                if transitions[-1]["status"] != command["status"]:
                    transitions.append({"status": command["status"], "observed_after_seconds": round(time.perf_counter() - started, 3)})
                if command["status"] in {"executed", "failed"}:
                    terminal = command["status"]
                    break
            time.sleep(.1)
        elapsed = round(time.perf_counter() - started, 3)
        after = ipc_request(config.ipc_name, {"op": "status"}, timeout_ms=3000)
        after_counter = cache.setting("counter") or {}
        receipt = cache.command(command_id)
        extra_delta = after_counter.get("extra_seconds", 0) - before_counter["extra_seconds"]
        evidence.update({
            "server_status": terminal or command.get("status"), "server_received_at_present": bool(command.get("received_at")),
            "server_executed_at_present": bool(command.get("executed_at")),
            "server_created_to_received_seconds": seconds_between(command.get("created_at"), command.get("received_at")),
            "server_created_to_executed_seconds": seconds_between(command.get("created_at"), command.get("executed_at")),
            "end_to_end_observed_ack_seconds": elapsed, "observed_status_transitions": transitions,
            "local_command_receipt_status": receipt.get("status") if receipt else None,
            "local_extra_seconds_delta": extra_delta,
            "local_effective_quota_seconds_delta": after.get("effective_limit_seconds", 0) - before.get("effective_limit_seconds", 0),
            "same_accounting_day": after_counter.get("day") == before_counter["day"],
            "management_active_after": bool(after.get("management_active")),
            "remote_ack_written_by_test": False,
        })
        functional = (terminal == "executed" and command.get("received_at") and command.get("executed_at")
                      and receipt and receipt["status"] == "executed" and extra_delta == 900
                      and evidence["same_accounting_day"] and after.get("device_id") == device_id)
        evidence["passed"] = bool(functional)
        evidence["under_five_seconds"] = bool(functional and elapsed < 5)
        evidence["latency_acceptance"] = "PASS" if evidence["under_five_seconds"] else "FAIL"
        if not functional:
            raise RuntimeError("Installed Agent execution, durable counter or received/executed ACK verification failed.")
    except BaseException as error:
        evidence["error_type"] = type(error).__name__
        # Messages may originate in urllib, DPAPI or native IPC. Never emit a
        # traceback/body that could contain cookie, token or paired identifiers.
        print("Installed Agent command lab stopped (" + type(error).__name__ + "); private values suppressed.", flush=True)
    finally:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(evidence, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(json.dumps({"execution_passed": evidence["passed"],
                          "latency_under_five_seconds": evidence["under_five_seconds"],
                          "command_sent": evidence["command_sent"], "lock_tested": False}), flush=True)
    return 0 if evidence["passed"] and evidence["under_five_seconds"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
