"""Explicit real-cloud Agent transport check. No SCM, host DNS or desktop changes."""

from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.error import HTTPError
import base64
import json
import os
import ssl
import sys
import threading
import time
import uuid

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "windows-agent"))
from ogk_agent.cache import Cache
from ogk_agent.client import ApiClient, ApiError
from ogk_agent.config import Config
from ogk_agent.policy import verify_policy
from ogk_agent.realtime import CommandRealtime
from ogk_agent.windows import current_sid, machine_fingerprint


def main():
    if os.environ.get("OGK_AGENT_CLOUD_TEST") != "authorized":
        raise RuntimeError("Explicit Cloud lab authorization is required.")
    credentials = json.loads((ROOT / ".tmp/agent-cloud-credentials.json").read_text())
    public = json.loads((ROOT / "windows-agent/release/public-config.json").read_text())
    if public["supabase_url"] != "https://ihwddyjjivdeaztlhpvx.supabase.co":
        raise RuntimeError("Unexpected project; no request was sent.")
    config = Config(**{key: public[key] for key in (
        "supabase_url", "anon_key", "certificate_sha256", "policy_public_key", "dns_upstream",
    )}, child_sid=current_sid(), dns_port=15353)
    directory = ROOT / "windows-agent/.tmp/cloud-client"
    directory.mkdir(parents=True, exist_ok=True)
    key = os.urandom(32)
    cache = Cache(directory / (str(uuid.uuid4()) + ".db"), key)
    client = ApiClient(config, cache, timeout=15)
    results = []
    observed = {}
    realtime = None

    def parent(path, value):
        request = Request(credentials["UI_BASE_URL"] + "/api" + path,
            data=json.dumps(value).encode(), method="POST", headers={
                "Origin": credentials["UI_BASE_URL"], "Content-Type": "application/json",
                "Cookie": credentials["cookie"], "X-CSRF-Token": credentials["csrf"],
            })
        try:
            with urlopen(request, timeout=20) as response:
                return json.load(response)
        except HTTPError as error:
            raise RuntimeError("Lab Parent request failed with HTTP " + str(error.code)) from None

    def check(name, operation):
        try:
            operation()
            results.append({"name": name, "passed": True})
            print("PASS " + name, flush=True)
        except BaseException as error:
            results.append({"name": name, "passed": False, "error_type": type(error).__name__})
            raise

    try:
        code = parent("/enrollment", {"child_id": credentials["child_id"], "device_name": "Python Agent Cloud lab"})
        enrolled = {}

        def enrollment():
            enrolled.update(client.enroll(code["code"], machine_fingerprint(), "Python Agent Cloud lab"))
            assert enrolled["child_id"] == credentials["child_id"]
            claims = json.loads(base64.urlsafe_b64decode(enrolled["access_token"].split(".")[1] + "=="))
            assert claims["exp"] - claims["iat"] == 900
            assert claims["app_metadata"]["ogk_role"] == "child-view"
            observed["access_token_seconds"] = claims["exp"] - claims["iat"]
            fixture = json.loads((ROOT / ".tmp/agent-cloud-fixtures.json").read_text())
            fixture["device_ids"] = list(set(fixture.get("device_ids", []) + [enrolled["device_id"]]))
            (ROOT / ".tmp/agent-cloud-fixtures.json").write_text(json.dumps(fixture))
        check("Python ApiClient enrolls through pinned TLS and receives a scoped 900-second device JWT", enrollment)

        policy = verify_policy(client.policy(), public["policy_public_key"], credentials["child_id"])
        check("Cloud policy signature verifies against the independently packaged Ed25519 key",
              lambda: assert_true(policy.version >= 1))

        def heartbeat():
            value = client.heartbeat(0, policy.version, 0, False)
            assert value["policy_version"] == policy.version and value["generation"] == 0
        check("Actual Agent heartbeat is accepted by the existing Cloud API", heartbeat)

        def pin_failure():
            wrong = ApiClient(replace(config, certificate_sha256="0" * 64), cache, timeout=10)
            try:
                wrong.policy()
            except ssl.SSLError:
                return
            raise AssertionError("TLS pin mismatch was not rejected")
        check("Mismatched TLS pin fails closed before Agent credentials are transmitted", pin_failure)

        def idempotent_request():
            request_id = str(uuid.uuid4())
            value = {"id": request_id, "kind": "time", "minutes": 15, "note": "Yêu cầu lab Python"}
            first = client.request("POST", "device/requests", value)
            retry = client.request("POST", "device/requests", value)
            assert first["id"] == retry["id"] == request_id
            try:
                client.request("POST", "device/requests", {**value, "minutes": 30})
            except ApiError as error:
                assert error.status == 409
            else:
                raise AssertionError("Changed retry payload was accepted")
        check("Agent request UUID retries return one request and reject changed payloads", idempotent_request)

        wake = threading.Event()
        realtime = CommandRealtime(config, cache, wake)
        realtime.start()
        deadline = time.monotonic() + 20
        while not realtime.connected and time.monotonic() < deadline:
            time.sleep(.1)
        check("Python Agent opens a certificate-pinned authorized Supabase WebSocket",
              lambda: assert_true(realtime.connected))
        wake.clear()
        started = time.monotonic()
        command = parent("/commands", {"device_id": enrolled["device_id"], "kind": "grant_time",
                                      "minutes": 15, "idempotency_key": str(uuid.uuid4())})
        command_id = command.get("id") or command.get("command", {}).get("id")
        check("Persisted Parent command wakes the real Python WebSocket client", lambda: assert_true(wake.wait(8)))
        observed["websocket_wakeup_seconds"] = round(time.monotonic() - started, 3)
        heartbeat_result = client.heartbeat(0, policy.version, 0, False)
        assert any(item["id"] == command_id for item in heartbeat_result["commands"])
        client.acknowledge(command_id, "received", "Cloud transport lab: no Windows operation performed")
        client.acknowledge(command_id, "failed", "Transport-only test; no OS execution was requested")
        observed["windows_command_execution_tested"] = False

        def scoped_report():
            report = client.request("GET", "device/reports?period=today")
            assert report["child_id"] == credentials["child_id"]
        check("Agent reads only its linked child's real Cloud reports", scoped_report)
    except BaseException as error:
        print("Cloud Agent check stopped (" + type(error).__name__ + "); values suppressed.", flush=True)
    finally:
        if realtime:
            realtime.close()
        cache.close()
        output = {"checked_at": datetime.now(timezone.utc).isoformat(), "results": results,
                  "observed": observed, "scope": "Real Python Agent TLS/enrollment/heartbeat/policy/requests/WebSocket against the lab fixture. No SCM, DNS adapter, process termination or desktop lock.",
                  "host_settings_changed": False, "production_fixture_cleanup": "Root lab owner cleans the exact generated family after all installer tests."}
        (ROOT / "docs/testing/agent-cloud-client-results.json").write_text(json.dumps(output, indent=2))
    return 0 if results and all(row["passed"] for row in results) and len(results) == 8 else 1


def assert_true(value):
    assert value


if __name__ == "__main__":
    raise SystemExit(main())
