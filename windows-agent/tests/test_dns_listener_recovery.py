"""Unit and loopback component checks. No installed Agent/adapter/browser changes."""
import socket
import threading
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from dnslib import A, DNSRecord, QTYPE, RR

from ogk_agent.cache import Cache
from ogk_agent.runtime import AgentRuntime
from ogk_agent.dns import DNSBindError, DNSProxy
from ogk_agent.policy import make_event
from test_core import NOW, DEVICE, CHILD, policy
import test_core


class LegacyOutboxTests(TestCase):
    def test_pending_website_batch_remains_readable_without_tab_collection(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'usage.sqlite'
            cache = Cache(path, bytes(range(32)))
            # Seed a row from an installed legacy build without enabling its collector.
            event = dict(make_event(DEVICE, CHILD, policy().policy_id, "domain_query", "example.org", 12, NOW),
                         type="website_usage")
            cache.set("website_remainders", {"example.org": .2})
            with patch("ogk_agent.cache.EVENT_TYPES", {"website_usage"}):
                cache.enqueue(event, 0)
            batch = cache.batch(0)
            self.assertEqual(batch["events"], [event])
            cache.close()
            self.assertNotIn(b'example.org', path.read_bytes())
            cache = Cache(path, bytes(range(32)))
            try:
                self.assertAlmostEqual(cache.get('website_remainders')['example.org'], .2)
                self.assertEqual(cache.batch(0), batch)
            finally:
                cache.close()


class ListenerRecoveryTests(TestCase):
    @staticmethod
    def runtime(port, upstream_port=53535):
        runtime = AgentRuntime.__new__(AgentRuntime)
        runtime.data_dir = Path(".")
        runtime.dns = None
        runtime.dns_error = None
        runtime._dns_diagnostic = {}
        runtime.stopped = threading.Event()
        runtime.counter = Mock(trusted_now=Mock(return_value=NOW))
        runtime.config = Mock(dns_upstream="127.0.0.1", dns_upstream_port=upstream_port,
                              dns_port=port, supabase_url="https://example.org", insecure_local=False)
        runtime.dns_management_allowed = Mock(return_value=True)
        runtime.dns_routing_required = Mock(return_value=True)
        runtime._dns_cache_refresh = threading.Event()
        runtime.adapters = Mock()
        runtime.adapters.original_resolvers.return_value = ()
        return runtime

    def test_real_tcp_collision_releases_partial_udp_listener(self):
        fixture = test_core.DNSNetworkTests.isolated_proxy(Mock())
        try:
            # Keep the IPv4 TCP socket, but free UDP so the constructor first
            # opens the IPv4 UDP socket and then encounters the TCP conflict.
            fixture.udp.server_close()
            with self.assertRaises(DNSBindError) as error:
                DNSProxy(Mock(), fixture.port)
            self.assertEqual((error.exception.family, error.exception.transport), ("IPv4", "tcp"))
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
                probe.bind(("127.0.0.1", fixture.port))
        finally:
            fixture.close()

    def test_real_occupied_port_does_not_terminate_service_runtime(self):
        # Use an ephemeral local port, never system port 53 or host adapters.
        upstream = test_core.DNSNetworkTests.isolated_proxy(Mock(failures=0))
        runtime = self.runtime(upstream.port, upstream.port)
        try:
            runtime._maintain_dns()
            self.assertIsNone(runtime.dns)
            self.assertEqual(runtime.dns_error, 'port_unavailable')
            self.assertEqual(runtime._dns_diagnostic["stage"], "binding")
            self.assertEqual(runtime._dns_diagnostic["bind"]["family"], "IPv4")
            self.assertEqual(runtime._dns_diagnostic["bind"]["protocol"], "udp")
            runtime.adapters.restore.assert_called_once_with(preserve_ownership=True)
            runtime.adapters.reconcile.assert_not_called()
        finally:
            upstream.close()
        # Port ownership is retained by its owner; no OS service is stopped.

    def test_recovery_binds_and_probes_before_reconciling_adapters(self):
        class Upstream:
            failures = 0

            def resolve(self, raw, tcp=False):
                query = DNSRecord.parse(raw)
                reply = query.reply()
                reply.add_answer(RR(query.q.qname, QTYPE.A, ttl=60, rdata=A("192.0.2.20")))
                return reply.pack()

        upstream = test_core.DNSNetworkTests.isolated_proxy(Upstream())
        upstream.start()
        self.addCleanup(upstream.close)
        runtime = self.runtime(0, upstream.port)
        runtime.dns_error = 'port_unavailable'
        runtime.adapters.reconcile.return_value = {"state": "configured"}
        with (patch("ogk_agent.runtime.browser_doh_risk", return_value={}),
              patch.object(DNSProxy, "probe_system_path", return_value=True),
              patch("ogk_agent.runtime.DNSProxy", side_effect=lambda resolver, port: test_core.DNSNetworkTests.isolated_proxy(resolver))):
            try:
                runtime._maintain_dns()
                self.assertTrue(runtime.dns.healthy())
                self.assertIsNone(runtime.dns_error)
                runtime.adapters.reconcile.assert_called_once_with(port=0)
                runtime.adapters.restore.assert_not_called()
            finally:
                if runtime.dns:
                    runtime.dns.close()


class NativeHostRemovalTests(TestCase):
    def test_upgrade_removes_owned_browser_payload_only(self):
        from ogk_agent.upgrade import retire_browser_payload
        with (TemporaryDirectory() as temporary,
              patch("ogk_agent.upgrade.retire_browser_host_registration") as retire_registration,
              patch("ogk_agent.upgrade.stop_browser_hosts") as stop_host):
            root = Path(temporary)
            extension = root / "browser-extension"
            extension.mkdir()
            for file in (root / "OpenGuardKidsBrowser.exe", root / "native-host.json", extension / "background.js",
                         extension / "local-notes.txt", root / "OpenGuardKids.exe"):
                file.write_text("fixture", encoding="utf-8")
            retire_browser_payload(root, {"legacy_browser_registered": True, "previous_files": [
                "OpenGuardKidsBrowser.exe", "native-host.json", "browser-extension/background.js",
                "browser-extension/local-notes.txt", "OpenGuardKids.exe",
            ]})
            self.assertFalse((root / "OpenGuardKidsBrowser.exe").exists())
            self.assertFalse((root / "native-host.json").exists())
            self.assertFalse((extension / "background.js").exists())
            self.assertTrue((extension / "local-notes.txt").is_file())
            self.assertTrue((root / "OpenGuardKids.exe").is_file())
            retire_registration.assert_called_once_with(root)
            stop_host.assert_called_once_with(root)

    def test_registration_removal_respects_an_unrelated_target(self):
        from ogk_agent.installation import retire_browser_host_registration
        root = Path("C:/Program Files/OpenGuardKids")
        with (patch("ogk_agent.installation.require_admin"),
              patch("winreg.OpenKey") as open_key,
              patch("winreg.QueryValueEx") as query_value,
              patch("winreg.DeleteValue") as delete_value):
            query_value.return_value = (r"C:\Program Files\OtherHost\manifest.json", 1)
            retire_browser_host_registration(root)
            delete_value.assert_not_called()
            query_value.return_value = (str(root / "native-host.json"), 1)
            retire_browser_host_registration(root)
            delete_value.assert_called_once_with(open_key.return_value.__enter__.return_value, "")

    def test_only_installed_host_is_stopped_never_chrome(self):
        from ogk_agent.installation import stop_browser_hosts
        root = Path('C:/Program Files/OpenGuardKids').resolve()
        host, chrome, foreign = Mock(), Mock(), Mock()
        for process, path in [(host, root / 'OpenGuardKidsBrowser.exe'),
                              (chrome, Path('C:/Program Files/Google/Chrome/Application/chrome.exe')),
                              (foreign, Path('C:/other/OpenGuardKidsBrowser.exe'))]:
            process.info = {'exe': str(path), 'create_time': 1}
            process.create_time.return_value = 1
            process.exe.return_value = str(path)
        with patch('ogk_agent.installation.require_admin'), patch('psutil.process_iter', return_value=[host, chrome, foreign]):
            stop_browser_hosts(root)
        host.terminate.assert_called_once()
        chrome.terminate.assert_not_called()
        foreign.terminate.assert_not_called()
