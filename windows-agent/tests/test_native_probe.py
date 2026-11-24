"""Pure snapshot/flag comparisons; never enumerate or operate host processes."""

from unittest import TestCase

from tests.inspect_viewer015 import browser_flags, compare_receipts, strict_app_id


class NativeProbeTests(TestCase):
    def test_normal_app_flags_keep_sync_privacy_separate_from_security(self):
        value = browser_flags(["chrome.exe", "--app=http://127.0.0.1:1234/child?agent=1",
                               "--user-data-dir=C:/OwnProfile", "--disable-sync", "--no-first-run"])
        self.assertTrue(value["local_child_app_url"])
        self.assertTrue(value["disable_sync"])
        self.assertEqual(value["security_disable_flags"], [])
        self.assertEqual(value["bridge_origin"], "http://127.0.0.1:1234")

    def test_security_disabling_flags_are_reported_instead_of_hidden(self):
        value = browser_flags(["chrome.exe", "--disable-web-security", "--no-sandbox",
                               "--disable-features=IsolateOrigins,Other", "--disable-sync"])
        self.assertEqual(set(value["security_disable_flags"]),
                         {"--disable-web-security", "--no-sandbox", "--disable-features=<security-feature>"})

    def test_strict_app_identity_rejects_browser_model_and_wrong_app(self):
        self.assertTrue(strict_app_id("Chrome.127.0.0.1_/child.ChromeProfile.Default"))
        self.assertFalse(strict_app_id("Chrome.ChromeProfile.Default"))
        self.assertFalse(strict_app_id("Chrome.127.0.0.1_/other.ChromeProfile.Default"))
        self.assertFalse(strict_app_id(None))

    def test_same_hwnd_alone_cannot_pass_reuse_after_pid_recycling(self):
        original = {"strict_app_windows": [{"hwnd": 10, "pid": 100, "process_create_time": 1, "foreground": True}],
                    "hosts": [{"pid": 50, "same_user": True}]}
        self.assertTrue(compare_receipts(original, original)["same_app_hwnd_pid_and_creation_time"])
        changed = {**original, "strict_app_windows": [{**original["strict_app_windows"][0], "process_create_time": 2}]}
        self.assertFalse(compare_receipts(original, changed)["same_app_hwnd_pid_and_creation_time"])
        duplicated = {**original, "strict_app_windows": original["strict_app_windows"] * 2}
        self.assertFalse(compare_receipts(original, duplicated)["one_app_before_and_after"])
