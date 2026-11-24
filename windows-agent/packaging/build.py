"""Build the shared Windows installer. Does not install the Agent or alter DNS."""

from pathlib import Path
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone


def digest(path):
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024*1024), b""):
            value.update(block)
    return value.hexdigest()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--skip-freeze", action="store_true", help="Repackage already-frozen unchanged Python binaries after a frontend-only build")
    parser.add_argument("--compiler", type=Path)
    args = parser.parse_args()
    root = Path(__file__).resolve().parent.parent
    if sys.platform != "win32" or sys.maxsize <= 2**32:
        raise SystemExit("Build requires Windows x64 and a 64-bit Python interpreter.")
    sys.path.insert(0, str(root))
    from ogk_agent.config import public_release
    release = public_release()
    version = release["version"]
    compiler = args.compiler or root / ".tools" / "InnoSetup" / "ISCC.exe"
    if not compiler.is_file():
        raise SystemExit("Inno Setup compiler is missing. Install the official compiler and pass --compiler.")
    build = root / ".build"
    frozen = build / "frozen" / "OpenGuardKids"
    frontend = root.parent / "dist"
    if not (frontend / "index.html").is_file():
        raise SystemExit("Build the existing React frontend first with npm run build.")
    build.mkdir(exist_ok=True)
    environment = {**os.environ, "PYTHONUTF8": "1"}
    if not args.skip_freeze:
        subprocess.run([sys.executable, str(root / "packaging" / "create_icon.py")], check=True, env=environment)
        with (build / "pyinstaller.log").open("w", encoding="utf-8") as log:
            result = subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--workpath", str(build / "work"), "--distpath", str(build / "frozen"), str(root / "packaging" / "OpenGuardKids.spec")], cwd=root, env=environment, stdout=log, stderr=subprocess.STDOUT)
        if result.returncode:
            raise SystemExit("PyInstaller failed; inspect .build/pyinstaller.log. No installer was published.")
    for name in ("OpenGuardKids.exe", "OpenGuardKidsAdmin.exe", "OpenGuardKidsService.exe"):
        if not (frozen / name).is_file():
            raise SystemExit("Frozen executable missing: " + name)
    shutil.copytree(frontend, frozen / "frontend", dirs_exist_ok=True)
    for source in (root / "release" / "public-config.json", root / "packaging" / "openguard.ico", root / "packaging" / "install-information.txt", root / "packaging" / "THIRD-PARTY-NOTICES.md"):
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
        outputs.append({"component": name, "passed": True, "evidence": value})
    gui_report = build / "gui-smoke.json"
    result = subprocess.run([str(frozen / "OpenGuardKids.exe"), "--self-test-output", str(gui_report)], cwd=frozen, env=environment, timeout=45)
    if result.returncode or not gui_report.is_file():
        raise SystemExit("GUI frozen smoke failed; no installer was published.")
    gui = json.loads(gui_report.read_text(encoding="utf-8"))
    if not gui.get("public_config_valid") or not gui.get("frontend_present"):
        raise SystemExit("GUI frontend/public config smoke failed.")
    outputs.append({"component": "gui", "passed": True, "evidence": gui})
    subprocess.run([str(compiler), "--quiet-progress", str(root / "packaging" / "OpenGuardKids.iss")], cwd=root / "packaging", check=True, env=environment)
    target = root / "dist" / version / "OpenGuardKids-Setup.exe"
    receipt = {
        "version": version, "filename": target.name, "sha256": digest(target), "bytes": target.stat().st_size,
        "built_at": datetime.now(timezone.utc).isoformat(), "code_signing": "unsigned",
        "frozen_smoke": outputs, "installer_install_uninstall": "not-verified-by-build", "system_settings_changed_by_build": False,
    }
    (target.parent / "release-manifest.json").write_text(json.dumps(receipt, indent=2), encoding="utf-8")
    (target.parent / "SHA256SUMS.txt").write_text(receipt["sha256"] + "  " + target.name + "\n", encoding="ascii")
    print(json.dumps({"installer": str(target), "version": version, "bytes": receipt["bytes"], "sha256": receipt["sha256"], "frozen_smoke": "passed", "install_uninstall": "not-yet-tested", "code_signing": "unsigned"}))


if __name__ == "__main__":
    main()
