"""Short 0.1.1 DNS restore/upgrade guards; no host DNS commands are executed."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import copy
import json

from ogk_agent.windows import DNSAdapters, DNSRestoreError


GUID = "57865338-317d-4f11-bb13-8745c274492c"


def binding(*, family=23, static=False, servers=None):
    return {"InterfaceIndex": 13, "InterfaceGuid": GUID, "AddressFamily": family,
            "ServerAddresses": servers if servers is not None else ["fd00:db80::1", "fd00:db80::1"], "Static": static}


class DNSRestore011Tests(TestCase):
    def test_legacy_snapshot_survives_read_and_duplicate_normalization_is_not_raw_pass(self):
        with TemporaryDirectory() as temporary:
            adapter = DNSAdapters(Path(temporary) / "dns-adapters.json")
            saved = binding()
            adapter.snapshot.write_text(json.dumps([saved]))
            original = adapter.snapshot.read_bytes()
            self.assertEqual(adapter.capture_managed_state(), [{"InterfaceGuid": GUID, "InterfaceIndex": 13}])
            self.assertEqual(adapter.snapshot.read_bytes(), original, "Reading an old snapshot must not rewrite it during upgrade")
            actual = binding(servers=["fd00:db80::1"])
            with patch("ogk_agent.windows.require_administrator"), patch.object(adapter, "_index_for_guid", return_value=27), patch.object(adapter, "_read_adapter", return_value=[actual]), patch.object(adapter, "_powershell") as commands:
                result = adapter.restore()
            self.assertTrue(result["safe_to_remove_agent"])
            self.assertTrue(result["source_restored"])
            self.assertTrue(result["effective_endpoints_restored"])
            self.assertFalse(result["raw_dns_list_restored"])
            self.assertTrue(result["duplicate_normalization_observed"])
            self.assertIsNone(result["bindings"][0]["raw_configured_value_restored"])
            commands.assert_not_called()
            self.assertFalse(adapter.snapshot.exists())
            self.assertEqual(json.loads(adapter.result_path.read_text())["raw_dns_list_restored"], False)

    def test_static_snapshot_restores_static_addresses_not_dhcp(self):
        with TemporaryDirectory() as temporary:
            adapter = DNSAdapters(Path(temporary) / "dns-adapters.json")
            original = binding(family=2, static=True, servers=["192.0.2.53", "192.0.2.54"])
            original.update(NameServerRaw="192.0.2.53,192.0.2.54", SourceCaptureVersion=2)
            adapter.snapshot.write_text(json.dumps([original]))
            owned = binding(family=2, static=True, servers=["127.0.0.1"])
            with patch("ogk_agent.windows.require_administrator"), patch.object(adapter, "_index_for_guid", return_value=13), patch.object(adapter, "_read_adapter", side_effect=[[owned], [original]]), patch.object(adapter, "_powershell") as commands:
                result = adapter.restore()
            self.assertTrue(result["raw_dns_list_restored"])
            self.assertTrue(result["bindings"][0]["raw_configured_value_restored"])
            command = commands.call_args[0][0]
            self.assertIn("'192.0.2.53','192.0.2.54'", command)
            self.assertNotIn("ResetServerAddresses", command)

    def test_source_or_remaining_loopback_mismatch_keeps_original_and_structured_error(self):
        for actual in [binding(servers=["::1"]), binding(static=True, servers=["::1", "fd00:db80::1"])]:
            with self.subTest(actual=actual), TemporaryDirectory() as temporary:
                adapter = DNSAdapters(Path(temporary) / "dns-adapters.json")
                adapter.snapshot.write_text(json.dumps([binding()]))
                original = adapter.snapshot.read_bytes()
                with patch("ogk_agent.windows.require_administrator"), patch.object(adapter, "_index_for_guid", return_value=13), patch.object(adapter, "_read_adapter", return_value=[actual]), patch.object(adapter, "_powershell") as commands:
                    with self.assertRaises(DNSRestoreError) as caught:
                        adapter.restore()
                self.assertEqual(caught.exception.code, "DNS_RESTORE_VERIFICATION_FAILED")
                commands.assert_not_called()
                self.assertEqual(adapter.snapshot.read_bytes(), original)
                error = json.loads(adapter.error_path.read_text())
                self.assertFalse(error["safe_to_remove_agent"])
                self.assertTrue(error["snapshot_retained"])
                self.assertEqual(error["stage"], "verify")

    def test_transient_restore_failure_retries_without_overwriting_snapshot(self):
        with TemporaryDirectory() as temporary:
            adapter = DNSAdapters(Path(temporary) / "dns-adapters.json")
            adapter.snapshot.write_text(json.dumps([binding()]))
            original = adapter.snapshot.read_bytes()
            def command(_):
                self.assertEqual(adapter.snapshot.read_bytes(), original)
                if command.calls == 0:
                    command.calls += 1
                    raise OSError("controlled transient adapter error")
                command.calls += 1
            command.calls = 0
            owned = binding(static=True, servers=["::1"])
            with patch("ogk_agent.windows.require_administrator"), patch.object(adapter, "_index_for_guid", return_value=13), patch.object(adapter, "_read_adapter", side_effect=[[owned], [owned], [binding()]]), patch.object(adapter, "_powershell", side_effect=command):
                result = adapter.restore()
            self.assertTrue(result["safe_to_remove_agent"])
            self.assertEqual(command.calls, 2)

    def test_no_snapshot_ambiguous_loopback_aborts_without_public_dns_fallback(self):
        with TemporaryDirectory() as temporary:
            adapter = DNSAdapters(Path(temporary) / "dns-adapters.json")
            raw = json.dumps([{"InterfaceIndex": 13, "AddressFamily": 2, "ServerAddresses": ["127.0.0.1"]}])
            with patch("ogk_agent.windows.require_administrator"), patch.object(adapter, "_powershell", return_value=raw) as commands:
                with self.assertRaises(DNSRestoreError) as caught:
                    adapter.restore(verify_unmanaged_loopback=True)
            self.assertEqual(caught.exception.code, "DNS_SNAPSHOT_MISSING_LOOPBACK")
            self.assertEqual(commands.call_count, 1)
            self.assertNotIn("Set-DnsClientServerAddress", commands.call_args[0][0])

    def test_no_snapshot_safe_review_does_not_modify_other_dns(self):
        with TemporaryDirectory() as temporary:
            adapter = DNSAdapters(Path(temporary) / "dns-adapters.json")
            raw = json.dumps([{"InterfaceIndex": 13, "AddressFamily": 2, "ServerAddresses": ["192.168.1.1"]}])
            with patch("ogk_agent.windows.require_administrator"), patch.object(adapter, "_powershell", return_value=raw) as commands:
                result = adapter.restore(verify_unmanaged_loopback=True)
            self.assertTrue(result["safe_to_remove_agent"])
            self.assertTrue(result["checked_no_managed_loopback"])
            self.assertEqual(commands.call_count, 1)

    def test_upgrade_resume_uses_current_guid_index_without_replacing_other_adapters(self):
        with TemporaryDirectory() as temporary:
            adapter = DNSAdapters(Path(temporary) / "dns-adapters.json")
            state = [{"InterfaceGuid": GUID, "InterfaceIndex": 13}]
            with patch("ogk_agent.windows.require_administrator"), patch.object(adapter, "_index_for_guid", return_value=27) as lookup, patch.object(adapter, "enable", return_value={"enabled": True}) as enable:
                result = adapter.resume_managed_state(state)
            lookup.assert_called_once_with(GUID)
            enable.assert_called_once_with([27])
            self.assertTrue(result["enabled"])

    def test_enable_does_not_overwrite_missing_original_with_current_loopback(self):
        with TemporaryDirectory() as temporary:
            adapter = DNSAdapters(Path(temporary) / "dns-adapters.json")
            with patch("ogk_agent.windows.require_administrator"), patch.object(adapter, "check_proxy_listener"), patch.object(adapter, "_read_adapter", return_value=[binding(servers=["::1"])]) as read:
                with self.assertRaises(DNSRestoreError) as caught:
                    adapter.enable([13])
            self.assertEqual(caught.exception.code, "DNS_ORIGINAL_ALREADY_LOOPBACK")
            self.assertFalse(adapter.snapshot.exists())
