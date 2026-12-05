"""Read-only comparison of installed Agent/Child bytes with the reviewed release.

Does not install, launch the browser, enroll, start/stop services, or change DNS.
HTML/CSS/JS equality is packaging evidence, not browser acceptance.
"""

from pathlib import Path
import argparse
import importlib.util
import json
import sys
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parents[1]
WORKSPACE = ROOT.parent
sys.path.insert(0, str(ROOT))
from ogk_agent import __version__
spec = importlib.util.spec_from_file_location("ogk_package_build", ROOT / "packaging" / "build.py")
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)


def inspect(installation, release_directory):
    release = json.loads((release_directory / "release-manifest.json").read_text(encoding="utf-8"))
    expected_path = release_directory / builder.ASSET_MANIFEST
    if builder.digest(expected_path) != release.get("frontend_manifest_sha256"):
        raise ValueError("Reviewed release/frontend manifest digest differs.")
    expected = json.loads(expected_path.read_text(encoding="utf-8"))
    results = []
    installed_manifest = installation / builder.ASSET_MANIFEST
    results.append({"name": "Installed frontend manifest is byte-identical to the reviewed release", "passed": installed_manifest.is_file() and builder.digest(installed_manifest) == release["frontend_manifest_sha256"]})
    results.append({"name": "All installed frontend files match exact latest build hashes, with no stale extra assets", "passed": builder.verify_frontend(installation / "frontend", expected)})
    config = json.loads((installation / "public-config.json").read_text(encoding="utf-8"))
    results.append({"name": "Installed public config bytes and asset manifest match the reviewed release/version", "passed": config.get("version") == expected.get("version") == release.get("version") and builder.digest(installation / "public-config.json") == release.get("public_config_sha256")})
    if "public_ca_sha256" in release:
        from ogk_agent.config import public_release
        ca = Path(public_release(installation / "public-config.json")["ca_file"])
        results.append({"name": "Packaged public CA matches the reviewed release", "passed": builder.digest(ca) == release["public_ca_sha256"]})
    binaries = release.get("frozen_executables", [])
    expected_names = set(builder.AGENT_EXECUTABLES)
    if release.get("extension_id"):
        expected_names.add("OpenGuardKidsBrowser.exe")
        results.append({"name": "Extension files and native host manifest match the build", "passed": builder.tree_inventory(installation / "browser-extension") == release.get("extension_files") and builder.digest(installation / "native-host.json") == release.get("native_host_manifest_sha256")})
    if release.get("browser_payload_excluded"):
        results.append({"name": "No extension or native host in the installed payload", "passed": all(not (installation / name).exists() for name in builder.RETIRED_BROWSER_PAYLOAD)})
    results.append({"name": "All packaged executables match the reviewed frozen binaries", "passed": {item['path'] for item in binaries} == expected_names and all((installation / item["path"]).is_file() and builder.digest(installation / item["path"]) == item["sha256"] for item in binaries)})
    results.append({"name": "Latest Child combobox, field-focus and safe viewer packaging markers present", "passed": all(builder.feature_evidence(installation / "frontend").values())})
    return {"checked_at": datetime.now(timezone.utc).isoformat(), "version": release.get("version"), "installer_sha256": release.get("sha256"), "frontend_source_sha256": expected.get("source_sha256"), "results": results, "passed": all(item["passed"] for item in results), "scope": "Read-only exact installed payload hashes; no browser rendering or Windows runtime acceptance claimed.", "host_settings_changed": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--installation-root", type=Path)
    parser.add_argument("--release-directory", type=Path, default=ROOT / "dist" / __version__)
    parser.add_argument("--receipt", type=Path, default=WORKSPACE / ("docs/testing/agent-" + __version__ + "-installed-payload-results.json"))
    args = parser.parse_args()
    receipt = args.receipt.resolve()
    if WORKSPACE.resolve() not in receipt.parents:
        raise ValueError("Receipt must remain inside the project workspace.")
    if args.installation_root is None:
        from ogk_agent.config import known_folder
        args.installation_root = known_folder(38) / "OpenGuardKids"
    try:
        value = inspect(args.installation_root, args.release_directory)
    except (OSError, ValueError, KeyError) as error:
        value = {"checked_at": datetime.now(timezone.utc).isoformat(), "passed": False, "error": str(error), "scope": "Installed payload comparison failed; no browser/runtime acceptance claimed.", "host_settings_changed": False}
    receipt.parent.mkdir(parents=True, exist_ok=True)
    receipt.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({"passed": value["passed"], "receipt": str(receipt), "host_settings_changed": False}))
    raise SystemExit(0 if value["passed"] else 1)


if __name__ == "__main__":
    main()
