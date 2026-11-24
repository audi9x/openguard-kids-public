"""Packaging provenance regressions; no installed files or Windows settings touched."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
import importlib.util

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("ogk_package_build", ROOT / "packaging" / "build.py")
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)


class PackagingProvenanceTests(TestCase):
    def test_setup_has_one_required_postinstall_and_no_manual_dns_choice(self):
        setup = (ROOT / "packaging" / "OpenGuardKids.iss").read_text(encoding="utf-8-sig")
        self.assertIn("'post-install', 'post-install.txt'", setup)
        self.assertNotIn("machinedns", setup)
        self.assertNotIn("dns-install-consent", setup)
        self.assertNotIn("network-settings", setup)

    def test_previous_child_bundle_without_safe_viewer_is_rejected(self):
        with TemporaryDirectory(dir=ROOT / ".tmp") as name:
            directory = Path(name)
            javascript = directory / "child.js"
            old_bundle = "\n".join(("child-website-combobox combobox", "Không có gợi ý phù hợp. Con có thể tự nhập.", "Website bị chặn gần đây trên máy này."))
            javascript.write_text(old_bundle, encoding="utf-8")
            css = directory / "child.css"
            css.write_text(".child-website-popup{} :root{--og-field-focus:#248c70;border-radius:inherit}", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "safe_viewer_status_bundle.*safe_viewer_status_css"):
                builder.feature_evidence(directory)
            javascript.write_text(old_bundle + "\nchild-agent-status\nLọc DNS do Service quản lý trên toàn Windows khi được bật.", encoding="utf-8")
            css.write_text(css.read_text(encoding="utf-8") + "\n.child-agent-status-panel{}", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "child_home_loading_bundle.*child_connection_states_bundle.*child_integer_clock_layout_css"):
                builder.feature_evidence(directory)
            javascript.write_text(javascript.read_text(encoding="utf-8") + "\nĐang đọc dữ liệu trên máy\nĐang tải thời gian\nChưa có chính sách của con\nIPC chưa kết nối lại\nCloud chưa xác minh\nTrạng thái ứng dụng", encoding="utf-8")
            css.write_text(css.read_text(encoding="utf-8") + "\n.child-gauge-placeholder{} .child-gauge-reading strong{max-width:114px}", encoding="utf-8")
            self.assertTrue(all(builder.feature_evidence(directory).values()))

    def test_changed_and_stale_frontend_assets_fail_exact_inventory(self):
        with TemporaryDirectory(dir=ROOT / ".tmp") as name:
            directory = Path(name)
            (directory / "index.html").write_text("current", encoding="utf-8")
            manifest = {"files": builder.tree_inventory(directory)}
            self.assertTrue(builder.verify_frontend(directory, manifest))
            (directory / "old-hashed.js").write_text("stale", encoding="utf-8")
            self.assertFalse(builder.verify_frontend(directory, manifest))
            (directory / "old-hashed.js").unlink()
            (directory / "index.html").write_text("changed", encoding="utf-8")
            self.assertFalse(builder.verify_frontend(directory, manifest))

    def test_manifest_cannot_traverse_outside_frontend(self):
        for name in ("../token", "C:/secret", "assets\\wrong.js"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                builder.verify_frontend(ROOT, {"files": [{"path": name}]})

    def test_staging_replacement_removes_stale_asset_only_in_build_tree(self):
        with TemporaryDirectory(dir=ROOT / ".tmp") as name:
            base = Path(name)
            source = base / "dist"
            source.mkdir()
            (source / "current.js").write_text("current", encoding="utf-8")
            build = base / ".build"
            target = build / "frozen/OpenGuardKids/frontend"
            target.mkdir(parents=True)
            (target / "old.js").write_text("old", encoding="utf-8")
            builder.replace_frontend(source, target, build)
            self.assertEqual(builder.tree_inventory(source), builder.tree_inventory(target))
            outside = base / "preserve"
            outside.mkdir()
            with self.assertRaises(ValueError):
                builder.replace_frontend(source, outside, build)
            self.assertTrue(outside.is_dir())

    def test_source_fingerprint_detects_same_sized_ui_change_without_credentials(self):
        with TemporaryDirectory(dir=ROOT / ".tmp") as name:
            repository = Path(name)
            (repository / "src").mkdir()
            field = repository / "src/Child.tsx"
            field.write_text("before", encoding="utf-8")
            (repository / ".env.production").write_text("must-not-inventory", encoding="utf-8")
            before = builder.frontend_inputs(repository)
            field.write_text("after!", encoding="utf-8")
            after = builder.frontend_inputs(repository)
            self.assertNotEqual(builder.fingerprint(before), builder.fingerprint(after))
            self.assertEqual([item["path"] for item in after], ["src/Child.tsx"])
