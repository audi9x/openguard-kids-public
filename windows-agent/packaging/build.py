"""Build the shared Windows installer. Does not install the Agent or alter DNS."""

from pathlib import Path
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone

ASSET_MANIFEST = "frontend-asset-manifest.json"
AGENT_EXECUTABLES = ("OpenGuardKids.exe", "OpenGuardKidsAdmin.exe", "OpenGuardKidsService.exe")
RETIRED_BROWSER_PAYLOAD = ("OpenGuardKidsBrowser.exe", "browser-extension", "native-host.json")


def digest(path):
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024*1024), b""):
            value.update(block)
    return value.hexdigest()


def inventory(paths, base):
    """Hash only explicit build inputs; never discover local credentials or cache."""
    result = []
    for path in sorted(set(paths)):
        if path.is_symlink():
            raise ValueError("Build inputs must not be symbolic links: " + str(path))
        if path.is_file():
            result.append({"path": path.relative_to(base).as_posix(), "bytes": path.stat().st_size, "sha256": digest(path)})
    return result


def tree_inventory(directory):
    return inventory(directory.rglob("*"), directory)


def previous_releases(root, current_version):
    directory = root / "dist"
    if not directory.is_dir():
        return {}
    return {path.name: tree_inventory(path) for path in sorted(directory.iterdir())
            if path.is_dir() and re.fullmatch(r"\d+\.\d+\.\d+", path.name) and path.name != current_version}


def fingerprint(items):
    return hashlib.sha256(json.dumps(items, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def frontend_inputs(repository):
    paths = []
    for directory in ("src", "public"):
        paths.extend((repository / directory).rglob("*"))
    for pattern in ("package.json", "package-lock.json", "index.html", "vite.config.*", "tsconfig*.json"):
        paths.extend(repository.glob(pattern))
    return inventory(paths, repository)


def agent_inputs(root):
    paths = list((root / "ogk_agent").rglob("*.py"))
    paths.append(root / "ogk_agent" / "public_suffix_list.dat")
    paths.extend(root / "packaging" / name for name in ("entry.py", "OpenGuardKids.spec", "version.txt"))
    paths.extend((root / "release" / "public-config.json", root / "requirements.txt"))
    return inventory(paths, root)


def verify_frontend(directory, manifest):
    """Exact installed-byte comparison, including detection of stale extra assets."""
    expected = manifest.get("files")
    if not isinstance(expected, list) or not expected:
        raise ValueError("Frontend manifest has no file inventory.")
    for item in expected:
        path = Path(item["path"])
        if path.is_absolute() or ".." in path.parts or "\\" in item["path"]:
            raise ValueError("Frontend manifest contains an unsafe path.")
    actual = tree_inventory(directory)
    return actual == expected


def replace_frontend(source, target, build):
    # Recursive deletion is restricted to this one resolved build output, never
    # the installed Program Files payload or a caller-selected path.
    resolved = target.resolve()
    expected = (build / "frozen" / "OpenGuardKids" / "frontend").resolve()
    if resolved != expected or build.resolve() not in resolved.parents or target.is_symlink() or getattr(target, "is_junction", lambda: False)():
        raise ValueError("Frontend staging target must stay inside the build workspace.")
    if target.exists():
        shutil.rmtree(resolved)
    shutil.copytree(source, target)


def feature_evidence(frontend):
    """Packaging evidence only; does not claim browser behavior or identity tests."""
    javascript = "\n".join(path.read_text(encoding="utf-8") for path in frontend.rglob("*.js"))
    css = "\n".join(path.read_text(encoding="utf-8") for path in frontend.rglob("*.css"))
    checks = {
        "website_combobox_bundle": "child-website-combobox" in javascript and "combobox" in javascript,
        "manual_domain_input_bundle": "Không có gợi ý phù hợp. Con có thể tự nhập." in javascript,
        "device_scoped_copy_bundle": "Website bị chặn gần đây trên máy này." in javascript,
        "website_combobox_css": ".child-website-popup" in css,
        "unified_field_focus_css": "--og-field-focus" in css and "border-radius:inherit" in css,
        "safe_viewer_status_bundle": "child-agent-status" in javascript and "Lọc DNS do Service quản lý trên toàn Windows khi được bật." in javascript,
        "safe_viewer_status_css": ".child-agent-status-panel" in css,
        "child_home_loading_bundle": "Đang đọc dữ liệu trên máy" in javascript and "Đang tải thời gian" in javascript and "Chưa có chính sách của con" in javascript,
        "child_connection_states_bundle": "IPC chưa kết nối lại" in javascript and "Cloud chưa xác minh" in javascript and "Trạng thái ứng dụng" in javascript,
        "child_integer_clock_layout_css": ".child-gauge-placeholder" in css and ".child-gauge-reading strong" in css and "max-width:114px" in css,
    }
    if not all(checks.values()):
        raise ValueError("Latest Child UI packaging markers are missing: " + ", ".join(key for key, value in checks.items() if not value))
    return checks


def validate_versions(root, version):
    from ogk_agent import __version__
    if version != __version__:
        raise ValueError("Agent source and public release versions differ.")
    resource = (root / "packaging" / "version.txt").read_text(encoding="utf-8")
    inno = (root / "packaging" / "OpenGuardKids.iss").read_text(encoding="utf-8")
    strings_match = all(re.search(r"StringStruct\('" + key + r"',\s*'" + re.escape(version) + "'\\)", resource) for key in ("FileVersion", "ProductVersion"))
    if not strings_match or not re.search(r'#define\s+AppVersion\s+"' + re.escape(version) + '"', inno):
        raise ValueError("Windows resource or Inno Setup version differs from the release version.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--skip-freeze", action="store_true", help="Repackage already-frozen unchanged Python binaries after a frontend-only build")
    parser.add_argument("--compiler", type=Path)
    parser.add_argument("--candidate", action="store_true", help="Write a local verification build outside the existing release folder")
    parser.add_argument("--public-config", type=Path, help="Package a separate public configuration and bundled CA in a Local candidate")
    args = parser.parse_args()
    if args.public_config and not args.candidate:
        parser.error("--public-config requires --candidate")
    root = Path(__file__).resolve().parent.parent
    if sys.platform != "win32" or sys.maxsize <= 2**32:
        raise SystemExit("Build requires Windows x64 and a 64-bit Python interpreter.")
    sys.path.insert(0, str(root))
    from ogk_agent.config import RELEASE_CA, public_release
    public_config = args.public_config or root / "release" / "public-config.json"
    if public_config.is_symlink() or public_config.is_junction():
        raise SystemExit("Public release configuration must be an ordinary file.")
    release = public_release(public_config)
    ca = Path(release["ca_file"]) if "ca_file" in release else None
    if args.public_config and not ca:
        raise SystemExit("A Local distribution requires its bundled public CA.")
    config_digest = digest(public_config)
    ca_digest = digest(ca) if ca else None
    version = release["version"]
    preserved_releases = previous_releases(root, version)
    validate_versions(root, version)
    compiler = args.compiler or root / ".tools" / "InnoSetup" / "ISCC.exe"
    if not compiler.is_file():
        raise SystemExit("Inno Setup compiler is missing. Install the official compiler and pass --compiler.")
    build = root / ".build" / "local-lan" if args.public_config else root / ".build"
    frozen = build / "frozen" / "OpenGuardKids"
    frontend = root.parent / "dist"
    if (root / ".build").is_symlink() or (root / ".build").is_junction():
        raise SystemExit("Build output must stay within the workspace.")
    build.mkdir(parents=True, exist_ok=True)
    if build.is_symlink() or getattr(build, "is_junction", lambda: False)():
        raise SystemExit("Build output must be an ordinary directory in the workspace.")
    output = root / "dist" / version
    if args.candidate:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        output = build / f"candidate-{version}-{stamp}"
        output.mkdir()
    environment = {**os.environ, "PYTHONUTF8": "1"}
    # A successful previous Vercel build is not evidence of the bytes in this
    # installer. Build the current local source and preserve its exact inventory.
    frontend_source = frontend_inputs(root.parent)
    frozen_source = agent_inputs(root)
    with (build / "frontend.log").open("w", encoding="utf-8") as log:
        result = subprocess.run(["npm.cmd", "run", "build"], cwd=root.parent, env=environment, stdout=log, stderr=subprocess.STDOUT)
    if result.returncode or not (frontend / "index.html").is_file():
        raise SystemExit("Current React build failed; inspect .build/frontend.log. No installer was published.")
    if frontend_inputs(root.parent) != frontend_source:
        raise SystemExit("Frontend source changed during build. Freeze source and rebuild.")
    markers = feature_evidence(frontend)
    frozen_record = build / "frozen-build-inputs.json"
    if args.skip_freeze and (not frozen_record.is_file() or json.loads(frozen_record.read_text(encoding="utf-8")) != frozen_source):
        raise SystemExit("Frozen binaries do not match current Agent source. Rebuild without --skip-freeze.")
    if not args.skip_freeze:
        subprocess.run([sys.executable, str(root / "packaging" / "create_icon.py")], check=True, env=environment)
        with (build / "pyinstaller.log").open("w", encoding="utf-8") as log:
            result = subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--workpath", str(build / "work"), "--distpath", str(build / "frozen"), str(root / "packaging" / "OpenGuardKids.spec")], cwd=root, env=environment, stdout=log, stderr=subprocess.STDOUT)
        if result.returncode:
            raise SystemExit("PyInstaller failed; inspect .build/pyinstaller.log. No installer was published.")
        if agent_inputs(root) != frozen_source:
            raise SystemExit("Agent source changed during freeze. Freeze source and rebuild.")
        frozen_record.write_text(json.dumps(frozen_source, indent=2), encoding="utf-8")
    if any((frozen / name).exists() for name in RETIRED_BROWSER_PAYLOAD):
        raise SystemExit("Stale browser payload present. Rebuild without --skip-freeze.")
    import win32api
    executables = []
    for name in AGENT_EXECUTABLES:
        path = frozen / name
        if not path.is_file():
            raise SystemExit("Frozen executable missing: " + name)
        info = win32api.GetFileVersionInfo(str(path), "\\")
        actual_version = ".".join(str(item) for value in (info["FileVersionMS"], info["FileVersionLS"]) for item in (value >> 16, value & 0xffff))
        if actual_version != version + ".0":
            raise SystemExit("Frozen executable version differs from release: " + name)
        executables.append({"path": name, "bytes": path.stat().st_size, "sha256": digest(path), "file_version": actual_version})
    replace_frontend(frontend, frozen / "frontend", build)
    asset_manifest = {
        "schema": 1, "version": version, "source_sha256": fingerprint(frontend_source),
        "source_files": frontend_source, "files": tree_inventory(frontend),
        "packaging_markers": markers, "browser_acceptance": "not-verified-by-build",
    }
    if not verify_frontend(frozen / "frontend", asset_manifest):
        raise SystemExit("Staged frontend differs from the fresh React build.")
    (frozen / ASSET_MANIFEST).write_text(json.dumps(asset_manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    shutil.copy2(public_config, frozen / "public-config.json")
    if ca:
        shutil.copy2(ca, frozen / RELEASE_CA)
    for source in (root / "packaging" / "openguard.ico", root / "packaging" / "install-information.txt", root / "packaging" / "THIRD-PARTY-NOTICES.md"):
        shutil.copy2(source, frozen / source.name)

    # Real frozen-process smoke tests, with no Service registration or network writes.
    outputs = []
    for name, command in [
        ("admin", [str(frozen / "OpenGuardKidsAdmin.exe"), "diagnostics"]),
        ("service", [str(frozen / "OpenGuardKidsService.exe"), "--self-test"]),
    ]:
        result = subprocess.run(command, cwd=frozen, capture_output=True, text=True, encoding="utf-8", env=environment, timeout=45)
        if result.returncode:
            raise SystemExit(name + " frozen smoke failed; no installer was published.")
        value = json.loads(result.stdout)
        if value.get("version") != version:
            raise SystemExit(name + " frozen smoke returned a stale version.")
        if name == "service" and value.get("service_module_loaded") is not True:
            raise SystemExit("The real Windows Service module could not load in the packaged executable.")
        if name == "service" and value.get("public_suffix_bundle_loaded") is not True:
            raise SystemExit("The frozen Service could not load the reviewed Public Suffix List.")
        outputs.append({"component": name, "passed": True, "evidence": value})
    gui_report = build / "gui-smoke.json"
    gui_report.unlink(missing_ok=True)
    result = subprocess.run([str(frozen / "OpenGuardKids.exe"), "--self-test-output", str(gui_report)], cwd=frozen, env=environment, timeout=45)
    if result.returncode or not gui_report.is_file():
        raise SystemExit("GUI frozen smoke failed; no installer was published.")
    gui = json.loads(gui_report.read_text(encoding="utf-8"))
    if gui.get("version") != version or not gui.get("public_config_valid") or not gui.get("frontend_present"):
        raise SystemExit("GUI frontend/public config smoke failed.")
    outputs.append({"component": "gui", "passed": True, "evidence": gui})
    inno_source = digest(root / "packaging" / "OpenGuardKids.iss")
    # Inno's resource writer can fail on the workspace volume (Win32 error 110).
    # Complete compilation in a fresh temporary directory before copying the EXE.
    with tempfile.TemporaryDirectory(prefix="ogk-inno-") as staging:
        subprocess.run([str(compiler.resolve()), "--quiet-progress", "/O" + staging,
                        "/DPayloadDirectory=" + str(frozen),
                        str(root / "packaging" / "OpenGuardKids.iss")],
                       cwd=root / "packaging", check=True, env=environment)
        output.mkdir(parents=True, exist_ok=True)
        shutil.copy2(Path(staging) / "OpenGuardKids-Setup.exe", output / "OpenGuardKids-Setup.exe")
    if agent_inputs(root) != frozen_source or frontend_inputs(root.parent) != frontend_source or digest(root / "packaging" / "OpenGuardKids.iss") != inno_source or not verify_frontend(frozen / "frontend", asset_manifest):
        raise SystemExit("Build inputs changed during compilation. Artifact is not verified; freeze source and rebuild.")
    if previous_releases(root, version) != preserved_releases:
        raise SystemExit("A previous release directory changed during build. Artifact is not verified.")
    if digest(frozen / "public-config.json") != config_digest or digest(public_config) != config_digest:
        raise SystemExit("Public release configuration changed during the build.")
    if (frozen / RELEASE_CA).exists() != bool(ca) or (ca and (digest(frozen / RELEASE_CA) != ca_digest or digest(ca) != ca_digest)):
        raise SystemExit("Packaged public CA does not match the reviewed build inputs.")
    target = output / "OpenGuardKids-Setup.exe"
    setup_info = win32api.GetFileVersionInfo(str(target), "\\")
    setup_version = ".".join(str(item) for value in (setup_info["FileVersionMS"], setup_info["FileVersionLS"]) for item in (value >> 16, value & 0xffff))
    if setup_version != version + ".0":
        raise SystemExit("Compiled installer version differs from the reviewed release.")
    receipt = {
        "version": version, "filename": target.name, "sha256": digest(target), "bytes": target.stat().st_size,
        "built_at": datetime.now(timezone.utc).isoformat(), "code_signing": "unsigned",
        "frozen_smoke": outputs, "installer_install_uninstall": "not-verified-by-build", "system_settings_changed_by_build": False,
        "frontend_manifest": ASSET_MANIFEST, "frontend_manifest_sha256": digest(frozen / ASSET_MANIFEST),
        "frontend_source_sha256": asset_manifest["source_sha256"], "frontend_files": asset_manifest["files"],
        "child_ui_packaging_markers": markers, "installed_frontend_verification": "not-verified-by-build",
        "agent_source_sha256": fingerprint(frozen_source), "inno_source_sha256": inno_source,
        "frozen_executables": executables,
        "browser_payload_excluded": True,
        "installer_file_version": setup_version,
        "public_config_sha256": config_digest,
        **({"public_ca_sha256": ca_digest} if ca else {}),
        "previous_releases_preserved": {key: fingerprint(value) for key, value in preserved_releases.items()},
    }
    shutil.copy2(frozen / ASSET_MANIFEST, target.parent / ASSET_MANIFEST)
    (target.parent / "release-manifest.json").write_text(json.dumps(receipt, indent=2), encoding="utf-8")
    (target.parent / "SHA256SUMS.txt").write_text(receipt["sha256"] + "  " + target.name + "\n", encoding="ascii")
    print(json.dumps({"installer": str(target), "version": version, "bytes": receipt["bytes"], "sha256": receipt["sha256"], "frozen_smoke": "passed", "install_uninstall": "not-yet-tested", "code_signing": "unsigned"}))


if __name__ == "__main__":
    main()
