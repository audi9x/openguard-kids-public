"""Machine DNS ownership and rollback tests with an in-memory adapter model."""

from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import copy
import json

from ogk_agent.windows import DNSAdapters, DNSRestoreError


ETHERNET = "d718415b-0fc4-49fb-9dbf-4d3c112f03a1"
WIFI = "57865338-317d-4f11-bb13-8745c274492c"


def binding(guid=ETHERNET, index=9, family=2, servers=None, static=False, automatic=True):
    if servers is None:
        servers = ["192.0.2.53"] if family == 2 else ["2001:db8::53"]
    return {"InterfaceIndex": index, "InterfaceGuid": guid, "AddressFamily": family,
            "ServerAddresses": servers, "Static": static, "AutoClaimable": automatic}


class MachineDnsAdapterTests(TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        directory = Path(stack.enter_context(TemporaryDirectory()))
        self.dns = DNSAdapters(directory / "dns-adapters.json")
        self.v4 = binding()
        self.v6 = binding(family=23)
        self.live = {self.key(row): copy.deepcopy(row) for row in (self.v4, self.v6)}
        self.original = copy.deepcopy(self.live)
        self.writes = []
        self.failures = set()
        stack.enter_context(patch("ogk_agent.windows.require_administrator"))
        self.listener = stack.enter_context(patch.object(self.dns, "check_proxy_listener"))
        stack.enter_context(patch.object(self.dns, "_active_bindings", side_effect=lambda: copy.deepcopy(list(self.live.values()))))
        stack.enter_context(patch.object(self.dns, "_current_binding", side_effect=self.current))
        stack.enter_context(patch.object(self.dns, "_set_binding", side_effect=self.write))

    def key(self, row):
        return self.dns._binding_key(row)

    def current(self, row):
        key = self.key(row)
        if key not in self.live:
            raise OSError("fixture adapter missing")
        return copy.deepcopy(self.live[key])

    def write(self, row, *, servers):
        key = self.key(row)
        self.assertEqual(row, self.live[key], "writes are conditional on the latest observed configuration")
        original = next(value for value in json.loads(self.dns.snapshot.read_text(encoding="utf-8")) if self.key(value) == key)
        self.assertEqual(original["ServerAddresses"], self.original[key]["ServerAddresses"], "original was durable before write")
        self.writes.append((key, servers))
        if key in self.failures:
            raise OSError("fixture mutation failed")
        if servers is None:
            self.live[key]["Static"] = False
            self.live[key]["ServerAddresses"] = self.original[key]["ServerAddresses"][:]
        else:
            self.live[key]["Static"] = True
            self.live[key]["ServerAddresses"] = servers[:]

    def test_both_families_and_new_adapter_reconciled_then_restored(self):
        self.assertEqual(self.dns.reconcile()["state"], "configured")
        self.assertEqual(self.live[self.key(self.v4)]["ServerAddresses"], ["127.0.0.1"])
        self.assertEqual(self.live[self.key(self.v6)]["ServerAddresses"], ["::1"])
        extra = binding(guid=WIFI, index=21, servers=["198.51.100.53"])
        self.live[self.key(extra)] = copy.deepcopy(extra)
        self.original[self.key(extra)] = copy.deepcopy(extra)
        self.assertEqual(self.dns.reconcile()["verified_bindings"], 3)
        self.assertEqual(len(self.writes), 3, "already owned bindings are not edited on polling")
        self.assertTrue(self.dns.restore()["safe_to_remove_agent"])
        self.assertEqual(self.live, self.original)
        self.assertFalse(self.dns.snapshot.exists())

    def test_unhealthy_listener_leaves_no_snapshot_and_no_mutation(self):
        self.listener.side_effect = OSError("listener unavailable")
        with self.assertRaises(OSError):
            self.dns.reconcile()
        self.assertEqual(self.writes, [])
        self.assertFalse(self.dns.snapshot.exists())

    def test_static_physical_is_managed_and_virtual_is_preserved(self):
        self.live[self.key(self.v4)]["Static"] = self.original[self.key(self.v4)]["Static"] = True
        self.live[self.key(self.v6)]["AutoClaimable"] = self.original[self.key(self.v6)]["AutoClaimable"] = False
        result = self.dns.reconcile()
        self.assertEqual(result["state"], "bypassed")
        self.assertEqual(result["observed_bindings"], 2)
        self.assertEqual(self.writes, [(self.key(self.v4), ["127.0.0.1"])])
        self.assertTrue(self.dns.restore()["safe_to_remove_agent"])
        self.assertEqual(self.live, self.original)
        self.assertFalse(self.dns.snapshot.exists())

    def test_original_dns_uses_route_priority_and_never_loops_to_proxy(self):
        self.live[self.key(self.v4)]["RouteMetric"] = 12
        self.live[self.key(self.v6)].update(RouteMetric=20, ServerAddresses=["fe80::53", "fec0:0:0:ffff::1"])
        self.original = copy.deepcopy(self.live)
        expected = ("192.0.2.53", "fe80::53%9")
        self.assertEqual(self.dns.original_resolvers(), expected)
        self.dns.reconcile()
        self.assertEqual(self.dns.original_resolvers(), expected)

    def test_external_change_cannot_be_reclaimed_after_stop_or_restart(self):
        self.dns.reconcile()
        key = self.key(self.v4)
        self.live[key] = binding(servers=["203.0.113.42"], static=True)
        self.assertEqual(self.dns.reconcile()["state"], "bypassed")
        result = self.dns.restore(preserve_ownership=True)
        self.assertTrue(result["safe_to_remove_agent"])
        self.assertTrue(any(row["external_configuration_preserved"] for row in result["bindings"]))
        self.assertEqual(self.live[key]["ServerAddresses"], ["203.0.113.42"])
        self.live[key]["Static"] = False  # Even an external reset is not a new grant to own it.
        self.assertEqual(self.dns.reconcile()["state"], "bypassed")
        self.assertEqual([row for row in self.writes if row[0] == key], [(key, ["127.0.0.1"])])

    def test_elevated_upgrade_recaptures_ordinary_ipv6_after_persistent_conflict(self):
        ipv6_key = self.key(self.v6)
        self.dns._write_json(self.dns.conflict_path, [ipv6_key])
        first = self.dns.reconcile()
        self.assertEqual(first["state"], "bypassed")
        self.assertEqual(first["verified_bindings"], 1)
        self.assertEqual(first["observed_bindings"], 2)
        self.assertTrue(first["ownership_conflict"])
        self.assertEqual(first["unverified_families"], ["IPv6"])
        self.assertTrue(self.dns.restore(verify_unmanaged_loopback=True)["safe_to_remove_agent"])

        before_install = self.dns.installation_conflicts()
        self.dns.rearm_for_installation()
        self.assertEqual(self.live, self.original)
        self.assertEqual(self.dns.installation_conflicts(), [])
        self.assertEqual(self.dns.reconcile()["state"], "configured")
        self.assertEqual(self.live[ipv6_key]["ServerAddresses"], ["::1"])
        self.assertTrue(self.dns.restore(verify_unmanaged_loopback=True)["safe_to_remove_agent"])
        self.assertEqual(self.live, self.original)
        self.dns._write_json(self.dns.conflict_path, [self.key(self.v4)])
        self.dns.restore_installation_conflicts(before_install)
        self.assertEqual(self.dns._conflicts(), {self.key(self.v4), ipv6_key})

    def test_elevated_upgrade_preserves_unresolved_snapshot_and_foreign_bindings(self):
        self.dns._write_json(self.dns.snapshot, [self.v4])
        self.dns._write_json(self.dns.conflict_path, [self.key(self.v4), self.key(self.v6)])
        with self.assertRaisesRegex(DNSRestoreError, "Restore the saved DNS"):
            self.dns.rearm_for_installation()
        self.assertTrue(self.dns.snapshot.exists())
        self.dns.snapshot.unlink()
        self.live[self.key(self.v4)]["ServerAddresses"] = ["127.0.0.2"]
        self.live[self.key(self.v6)]["AutoClaimable"] = False
        self.dns.rearm_for_installation()
        self.assertEqual(self.dns._conflicts(), {self.key(self.v4), self.key(self.v6)})
        self.assertEqual(self.writes, [])

    def test_clean_stop_can_rearm_normal_dhcp_changes(self):
        self.dns.reconcile()
        self.assertTrue(self.dns.restore(preserve_ownership=True)["safe_to_remove_agent"])
        self.assertEqual(self.live, self.original)
        self.assertTrue(self.dns.snapshot.exists())
        self.live[self.key(self.v4)]["ServerAddresses"] = ["192.0.2.54"]
        self.assertEqual(self.dns.reconcile()["state"], "configured")
        self.assertEqual(self.live[self.key(self.v4)]["ServerAddresses"], ["127.0.0.1"])

    def test_partial_mutation_failure_recovers_first_binding(self):
        self.failures.add(self.key(self.v6))
        with self.assertRaises(OSError):
            self.dns.reconcile()
        self.assertEqual(self.live, self.original)
        self.assertTrue(all(row["Rearm"] for row in json.loads(self.dns.snapshot.read_text(encoding="utf-8"))))

    def test_missing_adapter_does_not_prevent_other_restores(self):
        self.dns.reconcile()
        self.live.pop(self.key(self.v4))
        with self.assertRaises(DNSRestoreError):
            self.dns.restore()
        saved = json.loads(self.dns.snapshot.read_text(encoding="utf-8"))
        self.assertEqual([self.key(row) for row in saved], [self.key(self.v4)])
        self.assertEqual(self.live[self.key(self.v6)], self.original[self.key(self.v6)])

    def test_ambiguous_remaining_loopback_keeps_recovery_snapshot(self):
        self.dns.reconcile()
        self.live[self.key(self.v4)]["ServerAddresses"] = ["127.0.0.1", "203.0.113.42"]
        with self.assertRaises(DNSRestoreError):
            self.dns.restore()
        self.assertEqual(self.live[self.key(self.v4)]["ServerAddresses"], ["127.0.0.1", "203.0.113.42"])
        self.assertTrue(self.dns.snapshot.exists())
