"""Isolated Windows/network boundary checks; never change host DNS or lock apps."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import Mock, patch
from datetime import datetime, timezone
import copy
import json
import os
import socket
import sys
import time
import uuid

from ogk_agent.dns import DNSProxy, Resolver
from ogk_agent.ipc import PipeServer, pipe_name, request
from ogk_agent.windows import DNSAdapters, DNSRestoreError, ProcessMonitor, current_sid, loopback_client_sid, validate_companion_process
from test_core import policy
from dnslib import A, DNSRecord, QTYPE, RR, RCODE


class DNSControlPlaneTests(TestCase):
    def test_literal_backend_probes_upstream_without_creating_a_dns_exception(self):
        for host, expected in [("192.168.67.1", "example.com"), ("fd00::1", "example.com"),
                               ("project.supabase.co", "project.supabase.co")]:
            with self.subTest(host=host):
                resolver = Resolver(lambda: None, ("192.0.2.1", 53), infrastructure_domains=(host,))
                def answer(query):
                    self.assertEqual(str(query.q.qname), expected + ".")
                    reply = query.reply()
                    reply.add_answer(RR(query.q.qname, QTYPE.A, rdata=A("192.0.2.10")))
                    return reply
                with patch.object(resolver, "forward", side_effect=answer) as forward:
                    proxy = DNSProxy.__new__(DNSProxy)
                    proxy.resolver = resolver
                    proxy.probe_upstream(host)
                    forward.assert_called_once()
                self.assertEqual(resolver.infrastructure_domains, frozenset((host,)) if host == expected else frozenset())

    def test_only_exact_trusted_backend_hostname_bypasses_child_filter_without_event(self):
        snapshot = policy()
        document = copy.deepcopy(snapshot.document)
        document["web"]["rules"] = [{"hostname": name, "enabled": True} for name in (
            "project.supabase.co", "other.supabase.co", "project.supabase.co.evil.example.net")]
        snapshot = policy(document)
        events = []
        resolver = Resolver(lambda: snapshot, ("127.0.0.1", 1), on_query=lambda *args: events.append(args),
                            now=lambda: datetime(2026, 11, 13, 3, tzinfo=timezone.utc), infrastructure_domains=["project.supabase.co"])
        def forward(query, tcp=False):
            reply = query.reply()
            reply.add_answer(RR(query.q.qname, QTYPE.A, ttl=60, rdata=A("192.0.2.10")))
            return reply
        with patch.object(resolver, "forward", side_effect=forward):
            response = DNSRecord.parse(resolver.resolve(DNSRecord.question("project.supabase.co").pack()))
            self.assertEqual(response.header.rcode, RCODE.NOERROR)
            self.assertEqual(events, [])
            for name in ["other.supabase.co", "project.supabase.co.evil.example.net"]:
                response = DNSRecord.parse(resolver.resolve(DNSRecord.question(name).pack()))
                self.assertEqual(response.header.rcode, RCODE.REFUSED)
        self.assertEqual(len(events), 2)


class AdapterSafetyTests(TestCase):
    def fixture(self):
        return [{"InterfaceIndex": 9, "InterfaceGuid": "d718415b-0fc4-49fb-9dbf-4d3c112f03a1",
                 "AddressFamily": 2, "ServerAddresses": ["192.0.2.53"], "Static": False}]

    def test_permission_and_unhealthy_proxy_fail_before_mutation(self):
        with TemporaryDirectory() as temporary:
            adapter = DNSAdapters(Path(temporary) / "dns.json")
            with patch("ogk_agent.windows.require_administrator", side_effect=PermissionError), patch.object(adapter, "_powershell") as powershell:
                with self.assertRaises(PermissionError):
                    adapter.enable([9])
                powershell.assert_not_called()
            with patch("ogk_agent.windows.require_administrator"), patch.object(adapter, "check_proxy_listener", side_effect=OSError), patch.object(adapter, "_powershell") as powershell:
                with self.assertRaises(OSError):
                    adapter.enable([9])
                powershell.assert_not_called()
            self.assertFalse(adapter.snapshot.exists())

    def test_snapshot_is_durable_before_change_and_restores_same_guid_at_new_index(self):
        with TemporaryDirectory() as temporary:
            adapter = DNSAdapters(Path(temporary) / "dns.json")
            calls = []
            changed = False
            def invoke(script):
                nonlocal changed
                calls.append(script)
                if "ResetServerAddresses" in script:
                    changed = False
                    return ""
                if "Get-NetAdapter -IncludeHidden" in script:
                    return "27"
                if "Get-NetAdapter -InterfaceIndex 9" in script:
                    return json.dumps(self.fixture())
                if "Get-NetAdapter -InterfaceIndex 27" in script:
                    row = {**self.fixture()[0], "InterfaceIndex": 27}
                    if changed:
                        row.update(Static=True, ServerAddresses=["127.0.0.1"])
                    return json.dumps([row])
                if "127.0.0.1" in script:
                    self.assertEqual(json.loads(adapter.snapshot.read_text()), self.fixture())
                    changed = True  # Simulate a partial update before the operation fails.
                    raise OSError("controlled adapter failure")
                return ""
            with patch("ogk_agent.windows.require_administrator"), patch.object(adapter, "check_proxy_listener"), patch.object(adapter, "_powershell", side_effect=invoke):
                with self.assertRaises(OSError):
                    adapter.enable([9])
            self.assertTrue(any("InterfaceIndex 27" in value and "ResetServerAddresses" in value for value in calls))
            self.assertFalse(adapter.snapshot.exists())

    def test_unavailable_adapter_or_bad_snapshot_keeps_recovery_file(self):
        with TemporaryDirectory() as temporary:
            adapter = DNSAdapters(Path(temporary) / "dns.json")
            adapter.snapshot.write_text(json.dumps(self.fixture()))
            with patch("ogk_agent.windows.require_administrator"), patch.object(adapter, "_powershell", side_effect=OSError):
                with self.assertRaises(OSError):
                    adapter.restore()
            self.assertTrue(adapter.snapshot.exists())
            invalid = self.fixture()
            invalid[0]["ServerAddresses"] = ["203.0.113.4'; Remove-Item *"]
            adapter.snapshot.write_text(json.dumps(invalid))
            with patch("ogk_agent.windows.require_administrator"), patch.object(adapter, "_powershell") as powershell:
                with self.assertRaises(DNSRestoreError):
                    adapter.restore()
                powershell.assert_not_called()
            self.assertTrue(adapter.snapshot.exists())


class ApplicationBoundaryTests(TestCase):
    def setUp(self):
        self.session = patch("ogk_agent.windows.interactive_session_matches", return_value=True)
        self.session.start()
        self.addCleanup(self.session.stop)

    def process(self, name, pid=23456):
        process = Mock()
        process.pid = pid
        process.info = {"name": name, "exe": "C:/controlled-fixture/" + name, "create_time": 1}
        process.create_time.return_value = 1
        return process

    def test_essential_process_never_reaches_policy_termination(self):
        process = self.process("explorer.exe")
        monitor = ProcessMonitor("S-1-5-21-111")
        block = Mock(return_value=True)
        with patch("ogk_agent.windows.psutil.process_iter", return_value=[process]), patch("ogk_agent.windows.process_identity", return_value=(monitor.child_sid, False)):
            monitor.sample([{"name": "explorer.exe", "sha256": "f" * 64, "allowed": False}], process.pid, 1, block)
        block.assert_not_called()
        process.terminate.assert_not_called()

    def test_renamed_hash_match_and_unconfigured_app_metadata(self):
        process = self.process("renamed-lab.exe")
        monitor = ProcessMonitor("S-1-5-21-111")
        rule = {"name": "Lab executable", "processName": "original.exe", "sha256": "f" * 64, "allowed": False}
        with patch("ogk_agent.windows.psutil.process_iter", return_value=[process]), patch("ogk_agent.windows.process_identity", return_value=(monitor.child_sid, False)), patch.object(monitor.hashes, "digest", return_value="f" * 64):
            monitor.sample([rule], process.pid, 1, lambda *_: True)
        process.terminate.assert_called_once()
        monitor = ProcessMonitor("S-1-5-21-111")
        process = self.process("unconfigured.exe")
        with patch("ogk_agent.windows.psutil.process_iter", return_value=[process]), patch("ogk_agent.windows.process_identity", return_value=(monitor.child_sid, False)), patch.object(monitor.hashes, "digest", return_value="f" * 64):
            started, _ = monitor.sample([], process.pid, 2, lambda *_: False)
        self.assertEqual(started[0]["name"], "unconfigured.exe")
        self.assertEqual(started[0]["seconds"], 2)
        self.assertTrue(started[0]["rule"]["allowed"])
        process.terminate.assert_not_called()

    def test_foreign_or_admin_process_not_observed_or_terminated(self):
        monitor = ProcessMonitor("S-1-5-21-111")
        for identity in [("S-1-5-21-222", False), (monitor.child_sid, True)]:
            process = self.process("lab.exe")
            with patch("ogk_agent.windows.psutil.process_iter", return_value=[process]), patch("ogk_agent.windows.process_identity", return_value=identity):
                self.assertEqual(monitor.sample([], process.pid, 1, lambda *_: True), ([], []))
            process.terminate.assert_not_called()

    @skipUnless(sys.platform == "win32", "Windows executable version information")
    def test_ambiguous_browser_basename_needs_product_metadata_for_report_alias(self):
        for product, expected in [("Cốc Cốc", "Cốc Cốc"), ("Another Browser", "browser.exe")]:
            with self.subTest(product=product):
                process = self.process("browser.exe")
                monitor = ProcessMonitor("S-1-5-21-111")
                with patch("ogk_agent.windows.psutil.process_iter", return_value=[process]), \
                     patch("ogk_agent.windows.process_identity", return_value=(monitor.child_sid, False)), \
                     patch.object(monitor.hashes, "digest", return_value="f" * 64), \
                     patch("win32api.GetFileVersionInfo", side_effect=[[(1033, 1200)], product]):
                    started, _ = monitor.sample([], process.pid, 9, lambda *_: False)
                self.assertEqual(started[0]["name"], expected)
                self.assertEqual(started[0]["rule"]["name"], "browser.exe")
                self.assertEqual(started[0]["seconds"], 9)
                process.terminate.assert_not_called()

    def test_runas_child_in_admin_desktop_is_never_observed_or_terminated(self):
        monitor = ProcessMonitor("S-1-5-21-111")
        process = self.process("lab.exe")
        with patch("ogk_agent.windows.psutil.process_iter", return_value=[process]), patch("ogk_agent.windows.process_identity", return_value=(monitor.child_sid, False)), patch("ogk_agent.windows.interactive_session_matches", return_value=False):
            self.assertEqual(monitor.sample([], process.pid, 1, lambda *_: True), ([], []))
        process.terminate.assert_not_called()

    def test_session_switch_during_policy_evaluation_prevents_termination(self):
        monitor = ProcessMonitor("S-1-5-21-111")
        process = self.process("lab.exe")
        with patch("ogk_agent.windows.psutil.process_iter", return_value=[process]), patch("ogk_agent.windows.process_identity", return_value=(monitor.child_sid, False)), patch("ogk_agent.windows.interactive_session_matches", side_effect=[True, False]), patch.object(monitor.hashes, "digest", return_value="f" * 64):
            monitor.sample([], process.pid, 1, lambda *_: True)
        process.terminate.assert_not_called()


@skipUnless(sys.platform == "win32", "Windows kernel token/pipe evidence")
class RealWindowsIPCChecks(TestCase):
    def test_unavailable_pipe_is_a_recoverable_oserror(self):
        with self.assertRaises(OSError):
            request("OGK-missing-" + uuid.uuid4().hex, {"op": "status"}, timeout_ms=50)

    def test_actual_loopback_owner_sid_and_unknown_tuple(self):
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        client = socket.create_connection(listener.getsockname(), timeout=2)
        accepted, _ = listener.accept()
        try:
            self.assertEqual(loopback_client_sid(client.getsockname()[1], listener.getsockname()[1]), current_sid())
            self.assertIsNone(loopback_client_sid(0, listener.getsockname()[1]))
        finally:
            accepted.close()
            client.close()
            listener.close()

    def test_actual_named_pipe_overwrites_forged_identity_and_closes(self):
        server = PipeServer("OGK-test-" + uuid.uuid4().hex, current_sid(), lambda item: {"pid": item["_ipc_pid"], "sid": item["_ipc_sid"], "operation": item["op"]})
        server.start()
        try:
            self.assertTrue(server.ready.wait(3), server.error)
            answer = request(server.name.rsplit("\\", 1)[-1], {"op": "status", "_ipc_pid": 1, "_ipc_sid": "S-1-5-18"}, timeout_ms=3000)
            self.assertEqual(answer, {"pid": os.getpid(), "sid": current_sid(), "operation": "status"})
            self.assertFalse(validate_companion_process(os.getpid(), current_sid()), "A writable Python interpreter must not impersonate the installed Tray")
        finally:
            server.close()
        self.assertFalse(server.worker.is_alive(), "Stopping IPC must not leave a blocked server thread")

    def test_pipe_name_rejects_path_and_sddl_injection(self):
        for value in ["bad/name", "bad\\name", "", "x" * 101]:
            with self.assertRaises(ValueError):
                pipe_name(value)

    def test_dedicated_pulses_reuse_the_same_listener_without_losing_identity(self):
        name = "OGK-test-" + uuid.uuid4().hex
        server = PipeServer(name, current_sid(), lambda item: {"pid": item["_ipc_pid"], "visible": item["icon_visible"]})
        server.start()
        try:
            self.assertTrue(server.ready.wait(3))
            original_listener = server.handle
            for _ in range(20):
                reply = request(name, {"op": "pulse", "icon_visible": True, "_ipc_pid": 1}, dedicated_pulse=True)
                self.assertEqual(reply, {"pid": os.getpid(), "visible": True})
                self.assertIs(server.handle, original_listener)
        finally:
            server.close()
        self.assertFalse(server.worker.is_alive())

    def test_malformed_pipe_client_does_not_stop_a_healthy_listener(self):
        import pywintypes
        import win32pipe
        server = PipeServer("OGK-test-" + uuid.uuid4().hex, current_sid(), lambda item: {"ok": True})
        server.start()
        try:
            self.assertTrue(server.ready.wait(3))
            with self.assertRaises(pywintypes.error):
                win32pipe.CallNamedPipe(server.name, b"malformed JSON", 1024, 3000)
            answer = request(server.name.rsplit("\\", 1)[-1], {"op": "status"}, timeout_ms=3000)
            self.assertEqual(answer, {"ok": True})
            self.assertIsNone(server.error)
            self.assertEqual(server.last_client_error, "JSONDecodeError")
        finally:
            server.close()

    def test_pending_connect_shutdown_is_bounded_without_a_client(self):
        for _ in range(10):
            server = PipeServer("OGK-test-" + uuid.uuid4().hex, current_sid(), lambda item: {"ok": True})
            server.start()
            self.assertTrue(server.ready.wait(3))
            started = time.monotonic()
            server.close()
            self.assertLess(time.monotonic() - started, 3)
            self.assertFalse(server.worker.is_alive(), "Pending ConnectNamedPipe must be canceled by stop")
            self.assertIsNone(server.handle)

    def test_connected_idle_client_does_not_block_shutdown(self):
        import win32con
        import win32file
        server = PipeServer("OGK-test-" + uuid.uuid4().hex, current_sid(), lambda item: {"ok": True})
        server.start()
        self.assertTrue(server.ready.wait(3))
        client = win32file.CreateFile(server.name, win32con.GENERIC_READ | win32con.GENERIC_WRITE, 0, None, win32con.OPEN_EXISTING, 0, None)
        try:
            time.sleep(0.05)
            started = time.monotonic()
            server.close()
            self.assertLess(time.monotonic() - started, 3)
            self.assertFalse(server.worker.is_alive())
        finally:
            client.Close()
            server.close()

    def test_unread_large_response_does_not_block_shutdown(self):
        import win32con
        import win32file
        reached = __import__("threading").Event()
        def handler(_):
            reached.set()
            return {"data": "x" * (1024 * 1024)}
        server = PipeServer("OGK-test-" + uuid.uuid4().hex, current_sid(), handler)
        server.start()
        self.assertTrue(server.ready.wait(3))
        client = win32file.CreateFile(server.name, win32con.GENERIC_READ | win32con.GENERIC_WRITE, 0, None, win32con.OPEN_EXISTING, 0, None)
        try:
            win32file.WriteFile(client, b'{"op":"status"}')
            self.assertTrue(reached.wait(3))
            started = time.monotonic()
            server.close()
            self.assertLess(time.monotonic() - started, 3)
            self.assertFalse(server.worker.is_alive())
        finally:
            client.Close()
            server.close()
