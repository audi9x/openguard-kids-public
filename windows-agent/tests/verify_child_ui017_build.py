"""Inspect 0.1.7 build provenance without executing any packaged executable.

Only reads source/build/release files and writes a JSON receipt in the workspace.
This is not installer extraction, installation, browser or Agent acceptance.
"""

from pathlib import Path
import argparse
from datetime import datetime, timezone
import hashlib
import json
import re

ROOT = Path(__file__).resolve().parents[1]
WORKSPACE = ROOT.parent
VERSION = "0.1.7"
PE_VERSION = VERSION + ".0"


def sha256(path):
    checksum = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            checksum.update(block)
    return checksum.hexdigest()


def inventory(paths, base):
    entries = []
    for path in sorted(set(paths)):
        if path.is_symlink() or getattr(path, "is_junction", lambda: False)():
            raise ValueError("Input inventory must not contain links or junctions.")
        if path.is_file():
            entries.append({"path": path.relative_to(base).as_posix(),
                            "bytes": path.stat().st_size, "sha256": sha256(path)})
    return entries


def tree_inventory(directory):
    if not directory.is_dir():
        raise ValueError("Expected build/release directory is absent: " + directory.name)
    return inventory(directory.rglob("*"), directory)


def fingerprint(entries):
    return hashlib.sha256(json.dumps(entries, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def json_file(path):
    return json.loads(path.read_text(encoding="utf-8"))


def frontend_inputs():
    paths = []
    for name in ("src", "public"):
        paths.extend((WORKSPACE / name).rglob("*"))
    for pattern in ("package.json", "package-lock.json", "index.html", "vite.config.*", "tsconfig*.json"):
        paths.extend(WORKSPACE.glob(pattern))
    return inventory(paths, WORKSPACE)


def agent_inputs():
    paths = list((ROOT / "ogk_agent").rglob("*.py"))
    paths.extend(ROOT / "packaging" / name for name in ("entry.py", "OpenGuardKids.spec", "version.txt"))
    paths.extend((ROOT / "release/public-config.json", ROOT / "requirements.txt"))
    return inventory(paths, ROOT)


def pe_metadata(path):
    # These APIs parse file metadata; they never launch or load this EXE.
    import pefile
    import win32api
    information = win32api.GetFileVersionInfo(str(path), "\\")
    version = ".".join(str(part) for word in (information["FileVersionMS"], information["FileVersionLS"])
                       for part in (word >> 16, word & 0xffff))
    with pefile.PE(str(path), fast_load=True) as executable:
        security = executable.OPTIONAL_HEADER.DATA_DIRECTORY[
            pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_SECURITY"]]
        unsigned = security.VirtualAddress == 0 and security.Size == 0
    return {"version": version, "authenticode_certificate_table_absent": unsigned}


def inspect(args):
    release_dir = ROOT / "dist" / VERSION
    frozen = ROOT / ".build/frozen/OpenGuardKids"
    manifest_path = release_dir / "release-manifest.json"
    asset_path = release_dir / "frontend-asset-manifest.json"
    release = json_file(manifest_path)
    assets = json_file(asset_path)
    results = []

    def check(name, passed, **details):
        results.append({"name": name, "passed": bool(passed), **details})

    check("Release and frontend manifest identify 0.1.7", release.get("version") == assets.get("version") == VERSION)
    check("Frontend manifest SHA-256 matches release metadata", sha256(asset_path) == release.get("frontend_manifest_sha256"))
    check("Staged frontend manifest is byte-identical to the reviewed manifest",
          sha256(frozen / "frontend-asset-manifest.json") == sha256(asset_path))
    source = frontend_inputs()
    check("Every frontend source input matches the captured file SHA-256 and source fingerprint",
          source == assets.get("source_files") and fingerprint(source) == assets.get("source_sha256") == release.get("frontend_source_sha256"))
    critical = ("src/child/presentation.ts", "src/child/ChildData.tsx", "src/child/ChildStartupHome.tsx",
                "src/child/ChildFrame.tsx", "src/pages/Child.tsx", "src/pages/child-pages.css")
    recorded = {item["path"]: item for item in assets.get("source_files", [])}
    check("All six updated Child presentation inputs are present with exact current hashes",
          all(name in recorded and recorded[name]["sha256"] == sha256(WORKSPACE / name) for name in critical))
    expected_files = assets.get("files")
    check("Fresh Vite output has the exact manifest inventory, with no stale extra assets",
          isinstance(expected_files, list) and bool(expected_files) and tree_inventory(WORKSPACE / "dist") == expected_files)
    check("Frozen frontend has the exact same bytes as fresh Vite output and release inventory",
          tree_inventory(frozen / "frontend") == expected_files == release.get("frontend_files"))

    javascript = "\n".join(path.read_text(encoding="utf-8") for path in (frozen / "frontend").rglob("*.js"))
    css = "\n".join(path.read_text(encoding="utf-8") for path in (frozen / "frontend").rglob("*.css"))
    marker_checks = {
        "child_home_loading_bundle": all(text in javascript for text in ("Đang đọc dữ liệu trên máy", "Đang tải thời gian", "Chưa có chính sách của con")),
        "child_connection_states_bundle": all(text in javascript for text in ("IPC chưa kết nối lại", "Cloud chưa xác minh", "Trạng thái ứng dụng")),
        "child_integer_clock_layout_css": all(text in css for text in (".child-gauge-placeholder", ".child-gauge-reading strong", "max-width:114px")),
    }
    check("All three 0.1.7 Child presentation marker groups occur in the actual staged assets",
          all(marker_checks.values()) and all(release.get("child_ui_packaging_markers", {}).get(key) is True
                                             and assets.get("packaging_markers", {}).get(key) is True for key in marker_checks),
          markers=marker_checks)

    current_agent = agent_inputs()
    check("Frozen input record matches all current Python/spec/resource/public-config inputs",
          json_file(ROOT / ".build/frozen-build-inputs.json") == current_agent
          and fingerprint(current_agent) == release.get("agent_source_sha256"))
    baseline = json_file(args.baseline_frozen_inputs)
    old_runtime = {item["path"]: item for item in baseline if item["path"].startswith("ogk_agent/")}
    new_runtime = {item["path"]: item for item in current_agent if item["path"].startswith("ogk_agent/")}
    unchanged = set(old_runtime) == set(new_runtime) and all(old_runtime[name] == new_runtime[name]
                  for name in old_runtime if name != "ogk_agent/__init__.py")
    old_init = (ROOT / "ogk_agent/__init__.py").read_bytes().replace(b'__version__ = "0.1.7"', b'__version__ = "0.1.6"')
    check("All 0.1.6 Agent runtime source is preserved; only __init__ version changes to 0.1.7",
          unchanged and hashlib.sha256(old_init).hexdigest() == old_runtime.get("ogk_agent/__init__.py", {}).get("sha256"))
    runtime_baseline = json_file(args.runtime_source_baseline)
    check("Runtime source remains identical to the captured post-version-bump baseline",
          runtime_baseline == {"windows-agent/" + name: item["sha256"] for name, item in new_runtime.items()})

    binaries = release.get("frozen_executables", [])
    expected_names = {"OpenGuardKids.exe", "OpenGuardKidsAdmin.exe", "OpenGuardKidsService.exe"}
    versions = {}
    binary_hashes_match = len(binaries) == 3 and {item["path"] for item in binaries} == expected_names
    for name in sorted(expected_names):
        item = next((item for item in binaries if item["path"] == name), {})
        path = frozen / name
        versions[name] = pe_metadata(path)
        binary_hashes_match = binary_hashes_match and sha256(path) == item.get("sha256") and path.stat().st_size == item.get("bytes")
    check("All three frozen EXEs match release SHA-256, size and 0.1.7.0 PE versions",
          binary_hashes_match and all(value["version"] == PE_VERSION for value in versions.values()),
          executables=versions)
    installer = release_dir / "OpenGuardKids-Setup.exe"
    installer_pe = pe_metadata(installer)
    installer_sha = sha256(installer)
    check("Installer SHA-256, size and PE version match the reviewed release",
          installer_sha == release.get("sha256") and installer.stat().st_size == release.get("bytes")
          and installer_pe["version"] == release.get("installer_file_version") == PE_VERSION)
    check("Installer is unsigned: no Authenticode certificate table and explicit unsigned release metadata",
          installer_pe["authenticode_certificate_table_absent"] and release.get("code_signing") == "unsigned")
    check("SHA256SUMS identifies the exact installer bytes",
          (release_dir / "SHA256SUMS.txt").read_text(encoding="ascii").strip() == installer_sha + "  OpenGuardKids-Setup.exe")
    check("Staged public configuration matches reviewed release bytes and version",
          sha256(frozen / "public-config.json") == release.get("public_config_sha256")
          and json_file(frozen / "public-config.json").get("version") == VERSION)

    expected_previous = release.get("previous_releases_preserved", {})
    actual_previous = {path.name: fingerprint(tree_inventory(path)) for path in (ROOT / "dist").iterdir()
                       if path.is_dir() and re.fullmatch(r"\d+\.\d+\.\d+", path.name) and path.name != VERSION}
    check("Every previous release inventory, including 0.1.6, matches the build preservation fingerprint",
          "0.1.6" in expected_previous and actual_previous == expected_previous,
          versions=sorted(actual_previous))
    previous = json_file(ROOT / "dist/0.1.6/release-manifest.json")
    previous_installer = ROOT / "dist/0.1.6/OpenGuardKids-Setup.exe"
    check("0.1.6 manifest and installer remain identical to the separately preserved baseline",
          previous == json_file(args.preserved_016_manifest)
          and sha256(previous_installer) == previous.get("sha256")
          and previous_installer.stat().st_size == previous.get("bytes"))
    iss = ROOT / "packaging/OpenGuardKids.iss"
    check("Reviewed Inno source matches compile provenance and recursively packages the frozen payload",
          sha256(iss) == release.get("inno_source_sha256")
          and 'Source: "..\\.build\\frozen\\OpenGuardKids\\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs'
          in iss.read_text(encoding="utf-8"))
    check("The build records three successful frozen diagnostics at version 0.1.7",
          len(release.get("frozen_smoke", [])) == 3 and all(item.get("passed") is True
              and item.get("evidence", {}).get("version") == VERSION for item in release.get("frozen_smoke", [])))
    return {"checked_at": datetime.now(timezone.utc).isoformat(), "version": VERSION,
            "passed": all(item["passed"] for item in results), "results": results,
            "installer_sha256": installer_sha, "installer_bytes": installer.stat().st_size,
            "code_signing": "unsigned", "scope": "Independent static source, staging, PE and compile provenance verification; no EXE executed by this verifier.",
            "installer_extraction": "NOT VERIFIED. Available upstream innoextract support does not establish compatibility with Inno Setup 7.1.1; compiler provenance is used explicitly.",
            "not_verified": ["Direct extraction of payload bytes from the installer", "0.1.7 installation, upgrade or uninstall",
                             "Installed UI, shortcuts, Service, IPC or enforcement behavior"],
            "host_settings_changed": False, "executables_run_by_verifier": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline-frozen-inputs", type=Path, default=WORKSPACE / ".tmp/agent017-previous-frozen-inputs.json")
    parser.add_argument("--runtime-source-baseline", type=Path, default=WORKSPACE / ".tmp/agent017-runtime-source-baseline.json")
    parser.add_argument("--preserved-016-manifest", type=Path, default=WORKSPACE / ".tmp/agent017-preserved016-manifest.json")
    parser.add_argument("--receipt", type=Path, default=WORKSPACE / "docs/testing/agent-0.1.7-static-build-results.json")
    args = parser.parse_args()
    receipt = args.receipt.resolve()
    if WORKSPACE.resolve() not in receipt.parents:
        raise ValueError("Receipt must remain inside the workspace.")
    if receipt.exists():
        raise ValueError("Preserve existing evidence: choose a new receipt filename.")
    try:
        value = inspect(args)
    except (OSError, ValueError, KeyError, TypeError, ImportError) as error:
        value = {"checked_at": datetime.now(timezone.utc).isoformat(), "version": VERSION,
                 "passed": False, "failure_type": type(error).__name__, "message": str(error),
                 "host_settings_changed": False, "executables_run_by_verifier": False}
    receipt.parent.mkdir(parents=True, exist_ok=True)
    receipt.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({"passed": value["passed"], "checks": len(value.get("results", [])), "receipt": str(receipt),
                      "host_settings_changed": False, "executables_run_by_verifier": False}))
    raise SystemExit(0 if value["passed"] else 1)


if __name__ == "__main__":
    main()
