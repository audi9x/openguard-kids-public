"""DNS policy and route regressions. No queries or settings on the live machine."""

import copy
from contextlib import nullcontext
import errno
from subprocess import CompletedProcess
from unittest import TestCase
from unittest.mock import Mock, patch

from dnslib import DNSRecord, RCODE

from ogk_agent.dns import DNSBindError, DNSProxy, PROXY_HEALTH_NAME, PROXY_PATH_ADDRESS, SYSTEM_PATH_PROBE_NAME, Resolver
from ogk_agent.dns import _query_windows_dns
from ogk_agent.policy import domain_decision
from ogk_agent.windows import browser_doh_risk
from test_core import NOW, policy


class DnsLabPolicyTests(TestCase):
    def test_unavailable_catalog_and_upstream_failure_do_not_become_a_category_denial(self):
        document = copy.deepcopy(policy().document)
        web = document["web"]
        web["blockedCategories"] = ["unclassified"]
        for legacy_catalog in ({}, {"classification": []}):
            web.pop("classification", None)
            web.update(legacy_catalog)
            signed = policy(document)
            result = domain_decision(signed, "lesson.example.org", NOW)
            self.assertTrue(result.allowed)
            self.assertIn("Chưa có danh mục", result.reason)
            resolver = Resolver(lambda: signed, ("127.0.0.1", 1), now=lambda: NOW)
            with patch.object(resolver, "forward", side_effect=OSError("controlled upstream outage")):
                reply = DNSRecord.parse(resolver.resolve(DNSRecord.question("lesson.example.org").pack()))
                self.assertEqual(reply.header.rcode, RCODE.SERVFAIL)
            self.assertFalse(domain_decision(signed, "example.com", NOW).allowed)
        web["classification"] = None
        with self.assertRaisesRegex(ValueError, "classification"):
            policy(document)

    def test_signed_categories_and_parent_exceptions_take_precedence(self):
        document = copy.deepcopy(policy().document)
        document["web"].update(
            blockedCategories=["unclassified", "social"],
            classification=[
                {"hostname": "social.example.net", "category": "social"},
                {"hostname": "help.social.example.net", "category": "education"},
                {"hostname": "unknown.example.org", "category": "unclassified"},
            ],
            approvedDomains=["ALLOWED.social.example.net."],
            rules=[{"hostname": "Example.COM.", "enabled": True}],
        )
        signed = policy(document)
        for name in ("allowed.social.example.net", "help.social.example.net", "school.example.edu"):
            with self.subTest(allowed=name):
                self.assertTrue(domain_decision(signed, name, NOW).allowed)
        for name in ("example.com", "www.example.com", "social.example.net", "chat.social.example.net",
                     "login.example.org", "unknown.example.org", "www.unknown.example.org"):
            with self.subTest(blocked=name):
                self.assertFalse(domain_decision(signed, name, NOW).allowed)

    def test_temporarily_allowed_rule_and_category_limit_cache_without_affecting_other_sites(self):
        document = copy.deepcopy(policy().document)
        document["web"].update(
            enabled=True, includeSubdomains=True,
            rules=[{"hostname": "example.com", "enabled": False}],
            blockedCategories=["games"],
            classification=[{"hostname": "games.example.net", "category": "games"}],
        )
        signed = policy(document)
        rule_paused = domain_decision(signed, "www.example.com", NOW)
        self.assertTrue(rule_paused.allowed)
        self.assertTrue(rule_paused.skip_cache)
        self.assertFalse(domain_decision(signed, "games.example.net", NOW).allowed)
        document["web"]["enabled"] = False
        signed = policy(document)
        self.assertTrue(domain_decision(signed, "play.games.example.net", NOW).skip_cache)
        unrelated = domain_decision(signed, "other.example.org", NOW)
        self.assertTrue(unrelated.allowed)
        self.assertFalse(unrelated.skip_cache)

    def test_route_original_nxdomain_is_never_rewritten_by_public_fallback(self):
        resolver = Resolver(lambda: None, ("1.1.1.1", 53))
        resolver.set_network_upstreams(["127.0.0.1", "::ffff:127.0.0.1", "192.0.2.99"])
        query = DNSRecord.question("unavailable.example.net")
        reply = query.reply()
        reply.header.rcode = RCODE.NXDOMAIN
        with patch.object(resolver, "_forward_to", return_value=reply) as send:
            self.assertEqual(resolver.forward(query).header.rcode, RCODE.NXDOMAIN)
        send.assert_called_once_with(query, ("192.0.2.99", 53), False)

    def test_route_originals_retried_first_if_transport_failed(self):
        resolver = Resolver(lambda: None, ("1.1.1.1", 53))
        resolver.set_network_upstreams(["192.0.2.99", "2001:db8::99"])
        query = DNSRecord.question("service.example.org")
        reply = query.reply()
        with patch.object(resolver, "_forward_to", side_effect=[OSError(), OSError(), reply, reply]) as send:
            self.assertIs(resolver.forward(query), reply)
            self.assertIs(resolver.forward(query), reply)
        self.assertEqual([call.args[1][0] for call in send.call_args_list],
                         ["192.0.2.99", "2001:db8::99", "1.1.1.1", "192.0.2.99"])


class WindowsResolverPathTests(TestCase):
    def setUp(self):
        self.proxy = DNSProxy.__new__(DNSProxy)
        self.proxy.resolver = Resolver(lambda: None, ("192.0.2.10", 53), Mock())

    def test_system_and_proxy_must_agree_on_the_unique_query(self):
        mock_calls = []

        def system(name):
            mock_calls.append(name)
            req = DNSRecord.question(name)
            reply = DNSRecord.parse(self.proxy.resolver.resolve(req.pack()))
            self.assertEqual(str(reply.rr[0].rdata), PROXY_PATH_ADDRESS)
            self.assertEqual(reply.rr[0].ttl, 0)
            return True

        with patch("ogk_agent.dns._query_windows_dns", side_effect=system):
            self.assertTrue(self.proxy.probe_system_path())
            self.assertTrue(self.proxy.probe_system_path())
        self.assertNotEqual(*mock_calls)
        self.assertTrue(all(name.endswith("." + SYSTEM_PATH_PROBE_NAME) for name in mock_calls))
        self.assertEqual(self.proxy.last_system_probe_status, "verified")
        self.assertIsNone(self.proxy.resolver._system_probe)
        self.proxy.resolver.on_query.assert_not_called()

    def test_live_listener_or_positive_system_response_alone_is_not_proof(self):
        with patch("ogk_agent.dns._query_windows_dns", return_value=True):
            self.assertFalse(self.proxy.probe_system_path())
        self.assertEqual(self.proxy.last_system_probe_status, "not_observed")
        self.assertIsNone(self.proxy.resolver._system_probe)

    def test_proxy_receipt_alone_is_not_proof(self):
        def system(name):
            self.proxy.resolver.resolve(DNSRecord.question(name).pack())
            return False

        with patch("ogk_agent.dns._query_windows_dns", side_effect=system):
            self.assertFalse(self.proxy.probe_system_path())
        self.assertEqual(self.proxy.last_system_probe_status, "answer_mismatch")
        self.assertIsNone(self.proxy.resolver._system_probe)

    def test_expired_nonce_is_not_forwarded(self):
        for name in (PROXY_HEALTH_NAME, f"old.{SYSTEM_PATH_PROBE_NAME}"):
            with self.subTest(name=name), patch.object(self.proxy.resolver, "forward") as forward:
                reply = DNSRecord.parse(self.proxy.resolver.resolve(DNSRecord.question(name).pack()))
                self.assertEqual(reply.header.rcode, RCODE.NXDOMAIN)
                forward.assert_not_called()

    def test_windows_queries_absolute_name_using_configured_servers(self):
        name = f"unique.{SYSTEM_PATH_PROBE_NAME}"
        with patch("ogk_agent.dns.subprocess.run", return_value=CompletedProcess([], 0, PROXY_PATH_ADDRESS + "\r\n")) as run:
            self.assertTrue(_query_windows_dns(name))
        script = run.call_args.args[0][-1]
        self.assertIn(f"-Name '{name}.' -Type A -DnsOnly -NoHostsFile", script)
        self.assertNotIn("-Server", script)

    def test_windows_output_must_contain_only_the_expected_address(self):
        name = f"unique.{SYSTEM_PATH_PROBE_NAME}"
        for stdout, code in ((PROXY_PATH_ADDRESS + " 192.0.2.54", 0), (PROXY_PATH_ADDRESS, 1), ("", 0)):
            with (self.subTest(stdout=stdout, code=code),
                  patch("ogk_agent.dns.subprocess.run", return_value=CompletedProcess([], code, stdout))):
                self.assertFalse(_query_windows_dns(name))

    def test_partial_bind_releases_every_previous_transport(self):
        udp4 = Mock(server_address=("127.0.0.1", 53535))
        tcp4 = Mock(server_address=udp4.server_address)
        udp6 = Mock(server_address=("::1", 53535))
        collision = OSError(errno.EADDRINUSE, "fixture IPv6 TCP collision")

        with (patch("ogk_agent.dns._UDPServer", return_value=udp4),
              patch("ogk_agent.dns._TCPServer", return_value=tcp4),
              patch("ogk_agent.dns._UDP6Server", return_value=udp6),
              patch("ogk_agent.dns._TCP6Server", side_effect=collision),
              self.assertRaises(DNSBindError) as failure):
            DNSProxy(self.proxy.resolver, port=0)
        self.assertEqual(failure.exception.family, "IPv6")
        self.assertEqual(failure.exception.transport, "tcp")
        self.assertEqual(failure.exception.errno, errno.EADDRINUSE)
        for server in (udp4, tcp4, udp6):
            server.server_close.assert_called_once_with()

    def test_browser_policy_is_only_a_risk_hint(self):
        import winreg

        def open_key(root, path, reserved, access):
            return nullcontext(path)

        def read(path, name):
            if path.endswith("Google\\Chrome") and name == "DnsOverHttpsMode":
                return "off", winreg.REG_SZ
            if path.endswith("Firefox\\DNSOverHTTPS") and name == "Enabled":
                return 1, winreg.REG_DWORD
            raise FileNotFoundError(path)

        with patch.object(winreg, "OpenKey", side_effect=open_key), patch.object(winreg, "QueryValueEx", side_effect=read):
            self.assertEqual(browser_doh_risk(), {"chrome": "policy_off", "edge": "unverified",
                                                   "coccoc": "unverified", "firefox": "possible"})
