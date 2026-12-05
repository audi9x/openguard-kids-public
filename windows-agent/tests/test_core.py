from base64 import b64encode
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, main
from unittest.mock import patch
import copy
import hashlib
import json
import random
import socket
import ssl
import threading
import uuid

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.asymmetric import rsa
from dnslib import A, DNSRecord, QTYPE, RCODE, RR

from ogk_agent.bridge import ChildBridge
from ogk_agent.cache import Cache
from ogk_agent.client import ApiClient
from ogk_agent.config import Config
from ogk_agent.counter import ScreenCounter
from ogk_agent.dns import DNSProxy, Resolver
from ogk_agent.ipc import pipe_name
from ogk_agent.policy import domain_decision, make_event, registrable_domain, verify_policy
from ogk_agent.runtime import AgentRuntime
from ogk_agent.windows import DNSAdapters, ExecutableHashes

NOW = datetime(2026, 11, 13, 3, tzinfo=timezone.utc)
CHILD = str(uuid.uuid4())
DEVICE = str(uuid.uuid4())
KEY = Ed25519PrivateKey.generate()
PUBLIC = b64encode(KEY.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()


def envelope(document=None, version=1):
    document = document or {
        "timezone": "Asia/Bangkok", "warningsMinutes": [10, 5, 1], "graceSeconds": 60,
        "offlineMaxDays": 7, "expiryMode": "fail-open",
        "time": {"weekdayMinutes": 20, "weekendMinutes": 30, "weeklySlots": [[True] * 48 for _ in range(7)]},
        "web": {"enabled": True, "safeSearch": True, "includeSubdomains": True,
                "blockedCategories": [], "schoolDomains": ["school.example.edu"],
                "approvedDomains": ["lesson.example.com"],
                "rules": [{"hostname": "example.com", "enabled": True}], "classification": []},
        "apps": [],
    }
    payload = json.dumps({
        "child_id": CHILD, "policy_id": str(uuid.uuid4()), "version": version,
        "issued_at": NOW.isoformat(), "expires_at": (NOW + timedelta(days=7)).isoformat(),
        "document": document, "actor_name": "Phụ huynh lab",
    }, ensure_ascii=False)
    return {"payload": payload, "signature": b64encode(KEY.sign(payload.encode())).decode(),
            "public_key": PUBLIC, "key_id": "ogk-policy-1"}


def policy(document=None):
    return verify_policy(envelope(document), PUBLIC, CHILD, now=NOW)


class PolicyTests(TestCase):
    def test_signature_key_child_and_version(self):
        value = envelope()
        self.assertEqual(verify_policy(value, PUBLIC, CHILD, now=NOW).version, 1)
        modified = dict(value, payload=value["payload"].replace("weekdayMinutes", "changedMinutes"))
        with self.assertRaises(InvalidSignature):
            verify_policy(modified, PUBLIC, CHILD, now=NOW)
        for key, child, minimum in [(PUBLIC + "X", CHILD, 0), (PUBLIC, str(uuid.uuid4()), 0), (PUBLIC, CHILD, 2)]:
            with self.assertRaises(ValueError):
                verify_policy(value, key, child, minimum, now=NOW)

    def test_policy_schema_and_expiry(self):
        document = copy.deepcopy(policy().document)
        document["time"]["weeklySlots"][0].pop()
        with self.assertRaises(ValueError):
            verify_policy(envelope(document), PUBLIC, CHILD, now=NOW)
        document = copy.deepcopy(policy().document)
        document["web"]["classification"] = [{"hostname": "example.org", "category": "unknown"}]
        with self.assertRaises(ValueError):
            verify_policy(envelope(document), PUBLIC, CHILD, now=NOW)
        self.assertTrue(domain_decision(policy(), "example.com", NOW + timedelta(days=8)).allowed)

    def test_matching_exemptions_exact_approval_and_suffix(self):
        current = policy()
        for name in ["tongdai111.vn", "help.tongdai111.vn", "school.example.edu", "login.school.example.edu", "lesson.example.com"]:
            self.assertTrue(domain_decision(current, name, NOW).allowed, name)
        for name in ["example.com", "sub.example.com", "sub.lesson.example.com"]:
            self.assertFalse(domain_decision(current, name, NOW).allowed, name)
        self.assertTrue(domain_decision(current, "notexample.com", NOW).allowed)
        self.assertEqual(domain_decision(current, "www.google.com", NOW).safe_search, "forcesafesearch.google.com")

    def test_metadata_subject_minimization(self):
        value = make_event(DEVICE, CHILD, policy().policy_id, "domain_query", "class.school.edu.vn")
        self.assertEqual(value["subject"], "school.edu.vn")
        self.assertEqual(set(value), {"ts", "device_id", "child_id", "type", "subject", "duration_sec", "policy_id"})
        for subject in ["https://school.edu.vn/private?query=secret", r"C:\Users\child\app.exe"]:
            with self.assertRaises(ValueError):
                make_event(DEVICE, CHILD, policy().policy_id, "domain_query", subject)
        with self.assertRaises(ValueError):
            make_event(DEVICE, CHILD, policy().policy_id, "typed_text", "secret")

    def test_approved_www_alias_requires_registered_root_and_subdomain_scope(self):
        document = policy().document
        document["web"]["blockedCategories"] = ["social"]
        document["web"]["classification"] = [
            {"hostname": name, "category": "social"}
            for name in ("example.net", "otherexample.net", "www.lesson.example.net")
        ]
        document["web"]["approvedDomains"] = ["example.net", "lesson.example.net"]
        current = policy(document)
        self.assertTrue(domain_decision(current, "WWW.Example.NET.", NOW).allowed)
        self.assertTrue(domain_decision(current, "lesson.example.net", NOW).allowed)
        for name in ("help.example.net", "www.lesson.example.net", "www.otherexample.net"):
            with self.subTest(hostname=name):
                self.assertFalse(domain_decision(current, name, NOW).allowed)
        document["web"]["includeSubdomains"] = False
        exact = policy(document)
        self.assertTrue(domain_decision(exact, "example.net", NOW).allowed)
        self.assertFalse(domain_decision(exact, "www.example.net", NOW).allowed)

    def test_emergency_domains_override_conflicting_rules_and_categories(self):
        domains = ("canhsatpccc.bocongan.gov.vn", "vmrcc.gov.vn", "tongdai111.vn")
        document = policy().document
        web = document["web"]
        web["blockedCategories"] = ["unclassified", "games"]
        web["rules"] = [{"hostname": name, "enabled": True}
                        for name in (*domains, "www.vmrcc.gov.vn", "vmrcc.gov.vn.example.org")]
        web["classification"] = [{"hostname": name, "category": "games"} for name in domains]
        current = policy(document)
        for name in domains:
            with self.subTest(domain=name):
                self.assertTrue(domain_decision(current, name, NOW).allowed)
                self.assertTrue(domain_decision(current, "www." + name, NOW).allowed)
        self.assertFalse(domain_decision(current, "vmrcc.gov.vn.example.org", NOW).allowed)

    def test_dns_uses_current_private_suffixes_and_excludes_reverse_lookups(self):
        self.assertEqual(make_event(DEVICE, CHILD, policy().policy_id, "domain_query",
                                    "www.school-demo.vercel.app")["subject"], "school-demo.vercel.app")
        for subject in ("jail.local", "vercel.app", "1.0.0.127.in-addr.arpa", "127.0.0.1"):
            with self.subTest(subject=subject), self.assertRaises(ValueError):
                make_event(DEVICE, CHILD, policy().policy_id, "domain_query", subject)

    def test_transport_configuration(self):
        for origin in ["http://example.com", "http://127.0.0.2.evil.example", "ftp://127.0.0.1"]:
            with self.assertRaises(ValueError):
                Config(origin, "public-key", "S-1-5-21-123", insecure_local=True)
        with self.assertRaises(ValueError):
            Config("https://example.com", "public-key", "S-1-5-21-123")
        self.assertTrue(Config("http://127.0.0.1:54321", "public-key", "S-1-5-21-123", insecure_local=True).insecure_local)
        self.assertEqual(pipe_name("OGK"), "\\\\.\\pipe\\OGK")


class CounterTests(TestCase):
    def test_actual_use_locked_idle_and_one_hour_accuracy(self):
        document = copy.deepcopy(policy().document)
        document["time"]["weekdayMinutes"] = 120
        counter = ScreenCounter(policy(document), NOW, 0)
        for second in range(1, 3601):
            counter.tick(NOW + timedelta(seconds=second), second, 0, False)
        self.assertEqual(counter.used_seconds, 3600)
        counter.tick(NOW + timedelta(seconds=3610), 3610, 0, True)
        self.assertEqual(counter.used_seconds, 3600)
        counter.tick(NOW + timedelta(seconds=3620), 3620, 601, False)
        self.assertEqual(counter.used_seconds, 3600)

    def test_warnings_grace_and_restart(self):
        counter = ScreenCounter(policy(), NOW, 0)
        found = []
        for second in range(1, 1201):
            found.extend(counter.tick(NOW + timedelta(seconds=second), second, 0, False).warnings)
        self.assertEqual(found, [10, 5, 1])
        first = counter.tick(NOW + timedelta(seconds=1201), 1201, 0, False)
        self.assertFalse(first.must_lock)
        restored = ScreenCounter(policy(), NOW + timedelta(seconds=1201), 0, counter.snapshot())
        result = restored.tick(NOW + timedelta(seconds=1261), 60, 0, False)
        self.assertTrue(result.must_lock)
        restored.grant(15)
        self.assertFalse(restored.tick(NOW + timedelta(seconds=1262), 61, 0, False).must_lock)

    def test_clock_rollback_cannot_refund_and_weekend(self):
        counter = ScreenCounter(policy(), NOW, 0)
        counter.tick(NOW + timedelta(seconds=120), 120, 0, False)
        changed = counter.tick(NOW - timedelta(hours=3), 121, 0, False)
        self.assertTrue(changed.clock_rollback)
        self.assertEqual(counter.used_seconds, 121)
        reloaded = ScreenCounter(policy(), NOW - timedelta(hours=3), 0, counter.snapshot())
        self.assertEqual(reloaded.used_seconds, 121)
        saturday = NOW + timedelta(days=1)
        weekend = ScreenCounter(policy(), saturday, 0)
        self.assertEqual(weekend.effective_quota(saturday), 1800)

    def test_schedule_and_expiry_fail_open(self):
        document = copy.deepcopy(policy().document)
        document["time"]["weeklySlots"][4][20] = False
        counter = ScreenCounter(policy(document), NOW, 0)
        self.assertTrue(counter.tick(NOW, 1, 0, False).must_lock)
        self.assertFalse(counter.tick(NOW + timedelta(days=8), 2, 0, False).must_lock)


class CacheTests(TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.path = Path(self.temp.name) / "cache.sqlite3"
        self.cache = Cache(self.path, bytes(range(32)))

    def tearDown(self):
        self.cache.close()
        self.temp.cleanup()

    def test_encrypted_stable_batch_retry_and_restart(self):
        secret = "DO-NOT-STORE-IN-CLEARTEXT"
        self.cache.set("credentials", {"refresh_token": secret})
        value = make_event(DEVICE, CHILD, policy().policy_id, "app_stop", "notepad.exe", 60)
        self.cache.enqueue(value, 0)
        batch = self.cache.batch(0)
        self.cache.close()
        self.assertNotIn(secret.encode(), self.path.read_bytes())
        self.cache = Cache(self.path, bytes(range(32)))
        self.assertEqual(self.cache.batch(0), batch)
        self.cache.acknowledge_batch(batch["batch_id"])
        self.assertIsNone(self.cache.batch(0))

    def test_atomic_command_and_purge_fence(self):
        self.cache.complete_command("grant-1", "executed", {"counter": {"extra_seconds": 900}})
        self.assertEqual(self.cache.get("counter")["extra_seconds"], 900)
        self.assertEqual(self.cache.command("grant-1")["status"], "executed")
        self.cache.set("credentials", {"refresh_token": "opaque"})
        self.cache.enqueue(make_event(DEVICE, CHILD, policy().policy_id, "app_stop", "word", 3), 0)
        self.cache.begin_purge(1)
        self.assertIsNone(self.cache.batch(0))
        self.cache.enqueue(make_event(DEVICE, CHILD, policy().policy_id, "app_stop", "word", 3), 1)
        self.assertIsNone(self.cache.batch(1))
        self.cache.finish_purge()
        self.assertIsNone(self.cache.get("credentials"))

    def test_isolates_invalid_legacy_row_without_losing_valid_events(self):
        valid = [make_event(DEVICE, CHILD, policy().policy_id, "app_stop", name, 5, NOW)
                 for name in ("notepad.exe", "chrome.exe")]
        invalid = dict(valid[0], type="domain_query", subject="unregistered.internal")
        for event in (valid[0], invalid, valid[1]):
            self.cache.enqueue(event, 0)
        original = self.cache.batch(0)
        self.assertEqual(self.cache.isolate_rejected_batch(original["batch_id"], "invalid_event_subject"), 3)
        new_batch = self.cache.batch(0)
        self.cache.close()
        self.cache = Cache(self.path, bytes(range(32)))
        self.assertEqual(new_batch, self.cache.batch(0))
        delivered = []
        while batch := self.cache.batch(0):
            self.assertNotEqual(batch["batch_id"], original["batch_id"])
            if invalid in batch["events"]:
                self.cache.isolate_rejected_batch(batch["batch_id"], "invalid_event_subject")
            else:
                delivered.extend(batch["events"])
                self.cache.acknowledge_batch(batch["batch_id"])
        self.assertCountEqual(delivered, valid)
        self.assertEqual(self.cache.db.execute("SELECT reason FROM rejected_events").fetchall(), [("invalid_event_subject",)])
        self.assertNotIn(b"unregistered.internal", self.path.read_bytes())
        self.cache.retain(NOW + timedelta(days=91))
        self.assertEqual(self.cache.db.execute("SELECT count(*) FROM rejected_events").fetchone()[0], 0)

    def test_retention_preserves_stable_batch_contents(self):
        recent = make_event(DEVICE, CHILD, policy().policy_id, "app_stop", "word", 3, NOW)
        old = make_event(DEVICE, CHILD, policy().policy_id, "app_stop", "word", 3, NOW - timedelta(days=91))
        self.cache.enqueue(old, 0)
        self.cache.enqueue(recent, 0)
        self.cache.batch(0)
        self.cache.retain(NOW)
        self.assertIsNone(self.cache.batch(0), "Mixed old batches are discarded atomically so retry bytes cannot change.")

    def test_recent_upload_continues_without_changing_the_assigned_backlog_batch(self):
        old = make_event(DEVICE, CHILD, policy().policy_id, "app_stop", "word.exe", 7, NOW - timedelta(days=1))
        new = make_event(DEVICE, CHILD, policy().policy_id, "app_stop", "notepad.exe", 15, NOW)
        self.cache.enqueue(old, 0)
        backlog = self.cache.batch(0)
        self.cache.enqueue(new, 0)
        current = self.cache.batch(0, since=NOW - timedelta(hours=1))
        self.assertEqual(current["events"], [new])
        self.assertNotEqual(current["batch_id"], backlog["batch_id"])
        self.assertEqual(self.cache.batch(0), backlog)
        self.assertEqual(self.cache.batch(0, since=NOW - timedelta(hours=1)), current)


class DNSNetworkTests(TestCase):
    @staticmethod
    def isolated_proxy(resolver):
        # Automatic ports allocated by one protocol may be reserved for
        # another. Try independent test ports and let the proxy bind all four.
        for attempt in range(20):
            try:
                return DNSProxy(resolver, port=random.randrange(20000, 45000))
            except OSError as error:
                code = getattr(error, "winerror", None) or error.errno
                if code not in (13, 48, 98, 10013, 10048) or attempt == 19:
                    raise

    def setUp(self):
        self.received = []
        received = self.received
        class FixedResolver:
            failures = 0
            def resolve(self, raw, tcp=False):
                query = DNSRecord.parse(raw)
                received.append((str(query.q.qname), tcp))
                response = query.reply()
                if str(query.q.qname) == "truncated.example.org." and not tcp:
                    response.header.tc = 1
                else:
                    response.add_answer(RR(query.q.qname, QTYPE.A, ttl=60, rdata=A("192.0.2.20")))
                return response.pack()
        self.upstream = self.isolated_proxy(FixedResolver())
        self.upstream.start()
        self.addCleanup(self.upstream.close)
        self.proxy = self.isolated_proxy(Resolver(lambda: policy(), ("127.0.0.1", self.upstream.port), now=lambda: NOW))
        self.proxy.start()
        self.addCleanup(self.proxy.close)

    def query(self, name, tcp=False, host="127.0.0.1"):
        return DNSRecord.parse(DNSRecord.question(name).send(host, self.proxy.port, tcp=tcp, timeout=2, ipv6=":" in host))

    def test_real_udp_tcp_block_allow_and_safe_search(self):
        self.assertEqual(self.query("example.com").header.rcode, RCODE.REFUSED)
        self.assertEqual(self.query("sub.example.com", tcp=True).header.rcode, RCODE.REFUSED)
        allowed = self.query("school.example.edu", tcp=True)
        self.assertEqual(allowed.header.rcode, RCODE.NOERROR)
        self.assertEqual(self.query("school.example.edu").header.rcode, RCODE.NOERROR)
        self.assertEqual(self.query("example.org", host="::1").header.rcode, RCODE.NOERROR)
        safe = self.query("www.google.com")
        self.assertEqual(str(safe.rr[0].rdata), "forcesafesearch.google.com.")
        self.assertIn(("forcesafesearch.google.com.", False), self.received)
        self.assertFalse(any(name == "example.com." for name, _ in self.received))
        self.assertEqual(self.query("truncated.example.org").header.rcode, RCODE.NOERROR)
        self.assertIn(("truncated.example.org.", True), self.received)

    def test_uncategorized_toggle_and_precedence_over_udp_and_tcp(self):
        doc = copy.deepcopy(policy().document)
        web = doc["web"]
        web.update(classification=[{"hostname": "games.example.net", "category": "games"},
                                   {"hostname": "study.example.net", "category": "education"},
                                   {"hostname": "pending.example.net", "category": "unclassified"}],
                   approvedDomains=["example.org"], blockedCategories=["games", "unclassified"])
        resolver = self.proxy.resolver
        current = policy(doc)
        resolver.policy_getter = lambda: current
        resolver.infrastructure_domains = frozenset({"sync.example.net"})
        decisions = []
        resolver.on_query = lambda name, allowed, reason, _: decisions.append((name, allowed, reason))
        for tcp in (False, True):
            for name in ("new.example.net", "www.new.example.net", "pending.example.net",
                         "www.games.example.net", "www.example.com"):
                with self.subTest(name=name, tcp=tcp):
                    self.assertEqual(self.query(name, tcp=tcp).header.rcode, RCODE.REFUSED)
            for name in ("study.example.net", "example.org", "www.example.org", "www.tongdai111.vn",
                         "school.example.edu", "sync.example.net", "printer.local", "1.0.0.127.in-addr.arpa"):
                with self.subTest(name=name, tcp=tcp):
                    self.assertEqual(self.query(name, tcp=tcp).header.rcode, RCODE.NOERROR)
            self.assertEqual(str(self.query("www.google.com", tcp=tcp).rr[0].rdata), "forcesafesearch.google.com.")
            self.assertEqual(self.query("forcesafesearch.google.com", tcp=tcp).header.rcode, RCODE.NOERROR)
        self.assertTrue(any(name == "new.example.net" and not allowed and "chưa được phân loại" in reason
                            for name, allowed, reason in decisions))
        self.assertFalse(any(name == "sync.example.net" for name, _, _ in decisions))
        self.assertNotIn(("new.example.net.", False), self.received)
        web["blockedCategories"] = ["games"]
        current = policy(doc)
        for tcp in (False, True):
            self.assertEqual(self.query("new.example.net", tcp=tcp).header.rcode, RCODE.NOERROR)
            self.assertEqual(self.query("pending.example.net", tcp=tcp).header.rcode, RCODE.NOERROR)
            self.assertEqual(self.query("games.example.net", tcp=tcp).header.rcode, RCODE.REFUSED)
            self.assertEqual(self.query("example.com", tcp=tcp).header.rcode, RCODE.REFUSED)

    def test_fixture_fifty_domains_and_twenty_school_exemptions(self):
        # These are controlled reserved-domain fixtures, not measurements against
        # public websites or a configured Windows DNS adapter.
        document = copy.deepcopy(policy().document)
        document["web"]["rules"] = [{"hostname": "blocked.example.net", "enabled": True}]
        document["web"]["schoolDomains"] = [f"school{index}.example.edu" for index in range(20)]
        fixture = policy(document)
        self.proxy.resolver.policy_getter = lambda: fixture
        expected = [(f"case{index}.blocked.example.net", RCODE.REFUSED) for index in range(30)]
        expected += [(f"school{index}.example.edu", RCODE.NOERROR) for index in range(20)]
        results = [self.query(name).header.rcode == answer for name, answer in expected]
        self.assertEqual(sum(results), 50)
        self.assertEqual(sum(self.query(f"school{index}.example.edu").header.rcode != RCODE.NOERROR for index in range(20)), 0)


class BridgeTests(TestCase):
    def test_session_csrf_routes_and_path_boundary(self):
        from http.client import HTTPConnection
        with TemporaryDirectory() as temporary:
            directory = Path(temporary)
            (directory / "index.html").write_text("<h1>Child</h1>", encoding="utf8")
            (directory / "assets").mkdir()
            bridge = ChildBridge("test", directory, port=0, call=lambda item: {"id": "real-request"} if item["op"] == "request" else {"online": True})
            bridge.start()
            connection = HTTPConnection("127.0.0.1", bridge.port, timeout=2)
            try:
                connection.request("GET", "/bridge/status")
                self.assertEqual(connection.getresponse().status, 401)
                connection.close()
                connection.request("GET", "/bridge/session")
                response = connection.getresponse()
                cookie = response.getheader("Set-Cookie").split(";")[0]
                token = json.loads(response.read())["csrf_token"]
                headers = {"Cookie": cookie, "Origin": bridge.origin, "X-CSRF-Token": token, "Content-Type": "application/json"}
                connection.request("POST", "/bridge/requests", json.dumps({"kind": "time", "minutes": 15}), headers)
                response = connection.getresponse()
                self.assertEqual(response.status, 201)
                self.assertEqual(json.loads(response.read())["id"], "real-request")
                connection.request("POST", "/bridge/requests", "{}", {**headers, "Origin": "http://evil.example"})
                response = connection.getresponse()
                self.assertEqual(response.status, 403)
                response.read()
                connection.request("GET", "/assets/%2e%2e/%2e%2e/private")
                response = connection.getresponse()
                self.assertEqual(response.status, 404)
                response.read()
                connection.request("GET", "/parent/overview")
                response = connection.getresponse()
                self.assertEqual(response.status, 404)
                response.read()
            finally:
                connection.close()
                bridge.close()


class WindowsBoundaryTests(TestCase):
    def test_hash_identifies_renamed_executable(self):
        with TemporaryDirectory() as temporary:
            original = Path(temporary) / "notepad.exe"
            original.write_bytes(b"controlled fixture executable bytes")
            renamed = Path(temporary) / "game.exe"
            renamed.write_bytes(original.read_bytes())
            hashes = ExecutableHashes()
            self.assertEqual(hashes.digest(str(original)), hashes.digest(str(renamed)))
            renamed.write_bytes(b"changed bytes")
            self.assertNotEqual(hashes.digest(str(original)), hashes.digest(str(renamed)))

    def test_dns_failure_rolls_back_saved_dhcp_without_host_changes(self):
        with TemporaryDirectory() as temporary:
            adapters = DNSAdapters(Path(temporary) / "dns.json")
            calls = []
            def invoke(script):
                calls.append(script)
                if "Get-NetAdapter -IncludeHidden" in script:
                    return "9"
                if "Get-NetAdapter" in script:
                    return json.dumps([{"InterfaceIndex": 9, "InterfaceGuid": "d718415b-0fc4-49fb-9dbf-4d3c112f03a1", "AddressFamily": 2, "ServerAddresses": ["192.0.2.53"], "Static": False}])
                if "127.0.0.1" in script:
                    raise OSError("controlled adapter failure")
                return ""
            with patch("ogk_agent.windows.require_administrator"), patch.object(adapters, "check_proxy_listener"), patch.object(adapters, "_powershell", side_effect=invoke):
                with self.assertRaises(OSError):
                    adapters.enable([9])
            # The simulated failure occurred before any DNS write, so there
            # is nothing to reset after re-reading the original binding.
            self.assertFalse(any("ResetServerAddresses" in script for script in calls))
            self.assertFalse(adapters.snapshot.exists())


class RuntimeCommandTests(TestCase):
    def test_grant_is_durable_and_idempotent_after_restart(self):
        with TemporaryDirectory() as temporary:
            path = Path(temporary)
            cache = Cache(path / "cache.sqlite3", bytes(range(32)))
            signed = envelope()
            body = json.loads(signed["payload"])
            body["issued_at"] = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
            body["expires_at"] = (datetime.now(timezone.utc) + timedelta(days=6)).isoformat()
            signed["payload"] = json.dumps(body)
            signed["signature"] = b64encode(KEY.sign(signed["payload"].encode())).decode()
            cache.set("credentials", {"device_id": DEVICE, "child_id": CHILD, "policy_public_key": PUBLIC})
            cache.set("policy_envelope", signed)
            config = Config("http://127.0.0.1:54321", "public", "S-1-5-21-123", insecure_local=True)
            try:
                runtime = AgentRuntime(config, cache, None, path)
                command = {"id": str(uuid.uuid4()), "kind": "grant_time", "payload": {"minutes": 15},
                           "expires_at": (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()}
                runtime._command(command)
                self.assertEqual(runtime.counter.extra_seconds, 900)
                runtime._command(command)
                self.assertEqual(runtime.counter.extra_seconds, 900)
                restarted = AgentRuntime(config, cache, None, path)
                restarted._command(command)
                self.assertEqual(restarted.counter.extra_seconds, 900)
                self.assertEqual(cache.command(command["id"])["status"], "executed")
                lock = {**command, "id": str(uuid.uuid4()), "kind": "lock", "payload": {}}
                restarted._command(lock)
                self.assertEqual(cache.command(lock["id"])["status"], "failed", "Invisible Tray must not lock the user.")
            finally:
                cache.close()


class CertificatePinTests(TestCase):
    def test_ca_validation_and_pin_before_sending_authorization(self):
        from cryptography import x509
        from cryptography.x509.oid import NameOID
        from cryptography.hazmat.primitives import hashes
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        import ipaddress
        received = []
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                received.append(self.headers.get("Authorization"))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"ok":true}')
            def log_message(self, *_):
                pass
        with TemporaryDirectory() as temporary:
            directory = Path(temporary)
            key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
            subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "OGK loopback test")])
            certificate = (x509.CertificateBuilder().subject_name(subject).issuer_name(subject)
                           .public_key(key.public_key()).serial_number(x509.random_serial_number())
                           .not_valid_before(datetime.now(timezone.utc) - timedelta(minutes=1))
                           .not_valid_after(datetime.now(timezone.utc) + timedelta(days=1))
                           .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False)
                           .sign(key, hashes.SHA256()))
            cert_path, key_path = directory / "server.pem", directory / "key.pem"
            cert_path.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
            key_path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
            server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.minimum_version = ssl.TLSVersion.TLSv1_2
            context.load_cert_chain(cert_path, key_path)
            server.socket = context.wrap_socket(server.socket, server_side=True)
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            origin = f"https://127.0.0.1:{server.server_address[1]}"
            pin = hashlib.sha256(certificate.public_bytes(serialization.Encoding.DER)).hexdigest()
            try:
                valid = Config(origin, "public", "S-1-5-21-123", certificate_sha256=pin, ca_file=str(cert_path))
                self.assertEqual(ApiClient(valid, None)._send("GET", "test", token="test-token"), {"ok": True})
                invalid = Config(origin, "public", "S-1-5-21-123", certificate_sha256="0" * 64, ca_file=str(cert_path))
                with self.assertRaises(ssl.SSLError):
                    ApiClient(invalid, None)._send("GET", "test", token="must-never-reach-server")
                self.assertEqual(received, ["Bearer test-token"])
            finally:
                server.shutdown()
                server.server_close()
                worker.join(timeout=3)


if __name__ == "__main__":
    main(verbosity=2)
