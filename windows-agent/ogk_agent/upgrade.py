"""Explicit, bounded in-place upgrade with protected backup and repair.

The new installer invokes this module from its ACL-protected extracted payload;
it never invokes the previous uninstaller and never creates a new enrollment.
"""

from pathlib import Path
from contextlib import closing
import hashlib
import json
import shutil
import sqlite3
import time

from .config import Config, installation_dir
from .installation import (CacheGuard, InstallationError, installation_phase,
                           canonical_installation_root, legacy_browser_host_value,
                           mark_child_sid, permit_child_start, prepare_install,
                           register_service, require_admin, retire_browser_host_registration,
                           restore_browser_host_registration, safe_data_dir,
                           service_exists, set_tray_task_enabled, start_service,
                           set_service_start_type,
                           stop_installed_trays, stop_browser_hosts, stop_service, tray_task,
                           validate_service_owner)
from .windows import DNSAdapters, secure_directory

BACKUP_NAME = "upgrade-backup-0.1.1"
SERVICE_READY_SECONDS = 25
SERVICE_DNS_READY_SECONDS = 105


class UpgradeFailure(RuntimeError):
    def __init__(self, code, message, *, dns_status=None):
        self.code = code
        self.dns_status = dns_status
        super().__init__(message)


def installation_target(value):
    return canonical_installation_root(value)


def no_redirects(root):
    if root.is_symlink() or root.is_junction():
        raise RuntimeError("Redirected upgrade storage was refused.")
    for path in root.rglob("*"):
        if path.is_symlink() or path.is_junction():
            raise RuntimeError("Redirected application content was preserved for manual review.")


def backup_directory():
    directory = safe_data_dir() / BACKUP_NAME
    if directory.is_symlink() or directory.is_junction():
        raise RuntimeError("Redirected upgrade backup directory was refused.")
    return directory


def save_state(backup, state):
    temporary = backup / "state.pending.json"
    temporary.write_text(json.dumps(state, indent=2), encoding="utf-8")
    for attempt in range(5):
        try:
            temporary.replace(backup / "state.json")
            return
        except OSError as error:
            if getattr(error, "winerror", None) not in (5, 32) or attempt == 4:
                raise
            time.sleep(.05)


def read_state(backup, root):
    try:
        state = json.loads((backup / "state.json").read_text(encoding="utf-8"))
        valid = (isinstance(state, dict) and state.get("schema") == 1
                 and Path(state.get("installation", "")).resolve() == root
                 and state.get("phase") in {"preparing", "prepared", "committed"}
                 and type(state.get("files_backed_up")) is bool and type(state.get("data_backed_up")) is bool)
    except (OSError, ValueError, TypeError):
        valid = False
    if not valid:
        raise UpgradeFailure("UPGRADE_JOURNAL_INVALID", "Upgrade recovery state does not match this installation.")
    return state


def state_fingerprint(directory):
    """Compare durable enrollment/counter/outboxes without logging their values."""
    result = {}
    for name in ("config.json", "cache-key.dpapi"):
        path = directory / name
        result[name] = hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None
    db = directory / "cache.sqlite3"
    if db.exists():
        with closing(sqlite3.connect(db)) as connection:
            if connection.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise RuntimeError("Existing SQLite integrity check failed; cache was preserved.")
            digest = hashlib.sha256()
            for table in ("settings", "events", "batches", "commands", "request_outbox"):
                if connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
                    digest.update(table.encode())
                    for row in connection.execute(f'SELECT * FROM "{table}" ORDER BY rowid'):
                        digest.update(repr(row).encode())
            result["sqlite_contents"] = digest.hexdigest()
    return result


def service_running(*, strict=False):
    if not service_exists():
        return False
    import win32serviceutil
    import win32service
    state = win32serviceutil.QueryServiceStatus("OpenGuardKids")[1]
    return state == win32service.SERVICE_RUNNING if strict else state != win32service.SERVICE_STOPPED


def has_verified_child_tray(root, child_sid):
    """A viewer process is not evidence that enforcement was previously active."""
    if not child_sid:
        return False
    import psutil
    from .windows import validate_companion_process
    expected = (root / "OpenGuardKids.exe").resolve()
    for process in psutil.process_iter(["exe"]):
        try:
            if process.info["exe"] and Path(process.info["exe"]).resolve() == expected:
                if validate_companion_process(process.pid, child_sid, expected):
                    return True
        except (OSError, ValueError, psutil.Error):
            continue
    return False


def incoming_payload():
    payload = installation_dir()
    return {str(path.relative_to(payload)): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in payload.rglob("*") if path.is_file()}


def clear_old_frontend(root):
    frontend = root / "frontend"
    if frontend.is_dir():
        no_redirects(frontend)
        installation_phase("upgrade-backup", shutil.rmtree, frontend)


def verify_prepared_backup(backup, state):
    no_redirects(backup)
    current_baseline = state.get("backup_fingerprint", state.get("fingerprint"))
    saved_program, saved_data = backup / "program", backup / "data"
    try:
        valid = (isinstance(current_baseline, dict) and saved_data.is_dir()
                 and (saved_program / "OpenGuardKidsService.exe").is_file()
                 and state_fingerprint(saved_data) == current_baseline)
    except (OSError, RuntimeError, sqlite3.Error):
        valid = False
    if not valid:
        raise UpgradeFailure("UPGRADE_JOURNAL_INVALID", "The protected recovery snapshot is incomplete or inconsistent.")
    return current_baseline


def prepare_interrupted_upgrade(root, directory, backup, state):
    """Reuse the original recovery copy without first starting its old Service."""
    baseline = installation_phase("upgrade-validate", verify_prepared_backup, backup, state)
    no_redirects(root)
    installation_phase("service-owner", validate_service_owner, root)
    # From this point a failed retry must not rewind the potentially newer live
    # cache to the snapshot from the first attempt.
    state["backup_fingerprint"] = baseline
    save_state(backup, state)
    installation_phase("service-stop", set_service_start_type, 4)
    installation_phase("tray-stop", set_tray_task_enabled, False)
    installation_phase("service-stop", stop_service)
    installation_phase("tray-stop", stop_installed_trays, root)
    installation_phase("tray-stop", stop_browser_hosts, root)
    dns = installation_phase("dns-restore", DNSAdapters(directory / "dns-adapters.json").restore,
                             verify_unmanaged_loopback=True)
    if not dns.get("safe_to_remove_agent"):
        raise InstallationError("dns-restore", RuntimeError("DNS safety could not be confirmed."))
    try:
        latest = state_fingerprint(directory)
    except (OSError, RuntimeError, sqlite3.Error) as error:
        raise InstallationError("upgrade-validate", UpgradeFailure("UPGRADE_LIVE_CACHE_INVALID", "Cannot verify the live cache.")) from error
    if any(latest[name] != baseline.get(name) for name in ("config.json", "cache-key.dpapi")):
        raise InstallationError("upgrade-validate", UpgradeFailure("UPGRADE_LIVE_DATA_CHANGED", "Enrollment identity changed."))
    if "sqlite_contents" in baseline and "sqlite_contents" not in latest:
        raise InstallationError("upgrade-validate", UpgradeFailure("UPGRADE_LIVE_CACHE_INVALID", "Live cache is missing."))
    state["fingerprint"] = latest
    state["new_payload_files"] = {**state.get("new_payload_files", {}), **incoming_payload()}
    state["dns_restoration"] = dns
    save_state(backup, state)
    clear_old_frontend(root)
    return {"upgrade": True, "existing_recovery_reused": True, "protected_backup_ready": True,
            "enrollment_and_cache_preserved": True, "dns_restoration": dns}


def upgrade_prepare(installation_root):
    root = installation_target(installation_root)
    directory = safe_data_dir()
    backup = backup_directory()
    if backup.exists():
        state = installation_phase("upgrade-validate", read_state, backup, root)
        if state["phase"] == "prepared" and state.get("files_backed_up") and state.get("data_backed_up"):
            return prepare_interrupted_upgrade(root, directory, backup, state)
        installation_phase("upgrade-rollback", upgrade_rollback, root)
    if not (root / "OpenGuardKidsAdmin.exe").is_file():
        return {"upgrade": False, "existing_enrollment_preserved": True}
    no_redirects(root)
    secure_directory(directory)
    secure_directory(backup)
    state = {"schema": 1, "installation": str(root), "phase": "preparing", "files_backed_up": False,
             "data_backed_up": False, "was_running": service_running(), "had_gui": False,
             "had_child_tray": False,
             "task_enabled": False, "dns_state": [], "service_start_type": None}
    legacy_registration = legacy_browser_host_value()
    state["legacy_browser_registered"] = (
        isinstance(legacy_registration, str) and Path(legacy_registration) == root / "native-host.json"
    )
    save_state(backup, state)
    installation_phase("service-owner", validate_service_owner, root)
    adapters = DNSAdapters(directory / "dns-adapters.json")
    state["dns_state"] = adapters.capture_managed_state()
    save_state(backup, state)
    state["service_start_type"] = installation_phase("service-stop", set_service_start_type, 4)
    save_state(backup, state)
    state["task_enabled"] = installation_phase("tray-stop", set_tray_task_enabled, False)
    save_state(backup, state)
    config_path = directory / "config.json"
    child_sid = Config.read(config_path).child_sid if config_path.exists() else None
    state["had_child_tray"] = has_verified_child_tray(root, child_sid)
    save_state(backup, state)
    # Stop the watchdog before closing companions so it cannot respawn one
    # between process enumeration and replacement of the installed bytes.
    installation_phase("service-stop", stop_service)
    state["had_gui"] = installation_phase("tray-stop", stop_installed_trays, root)
    save_state(backup, state)
    installation_phase("tray-stop", stop_browser_hosts, root)
    dns = installation_phase("dns-restore", adapters.restore, verify_unmanaged_loopback=True)
    if not dns.get("safe_to_remove_agent"):
        raise InstallationError("dns-restore", RuntimeError("DNS safety could not be confirmed."))
    state["dns_restoration"] = dns
    state["fingerprint"] = installation_phase("upgrade-validate", state_fingerprint, directory)
    required = sum(path.stat().st_size for path in root.rglob("*") if path.is_file())
    required += (directory / "cache.sqlite3").stat().st_size if (directory / "cache.sqlite3").exists() else 0
    if shutil.disk_usage(directory).free < required + 100 * 1024 * 1024:
        raise InstallationError("upgrade-backup", OSError("Insufficient free disk space for a protected backup."))
    installation_phase("upgrade-backup", shutil.copytree, root, backup / "program")
    state["files_backed_up"] = True
    state["previous_files"] = [str(path.relative_to(root)) for path in root.rglob("*") if path.is_file()]
    state["new_payload_files"] = incoming_payload()
    save_state(backup, state)
    data = backup / "data"
    secure_directory(data)
    for name in ("config.json", "cache-key.dpapi"):
        if (directory / name).exists():
            installation_phase("upgrade-backup", shutil.copy2, directory / name, data / name)
    if (directory / "cache.sqlite3").exists():
        with closing(sqlite3.connect(directory / "cache.sqlite3")) as original, closing(sqlite3.connect(data / "cache.sqlite3")) as saved:
            original.backup(saved)
    state["data_backed_up"] = True
    state["phase"] = "prepared"
    save_state(backup, state)
    # Only old packaged frontend files are removed before Inno copies the new
    # hashed build; the complete previous folder is protected in the backup.
    clear_old_frontend(root)
    return {"upgrade": True, "protected_backup_ready": True, "enrollment_and_cache_preserved": True,
            "dns_restoration": dns}


def await_service_ready(ipc_name, *, paired=True, verify_dns=False):
    """Give DNS its own bounded startup window once SCM and IPC are ready."""
    from .ipc import request

    deadline = time.monotonic() + SERVICE_READY_SECONDS
    ipc_ready = False
    last_dns = None
    while (now := time.monotonic()) < deadline:
        if service_running(strict=True):
            try:
                timeout_ms = max(1, min(1000, int((deadline - now) * 1000)))
                status = request(ipc_name, {"op": "status"}, timeout_ms=timeout_ms)
            except (OSError, ValueError):
                status = None
            if isinstance(status, dict) and type(status.get("management_active")) is bool:
                device_id = status.get("device_id")
                if paired:
                    identity_ready = isinstance(device_id, str) and bool(device_id)
                else:
                    identity_ready = device_id is None and status.get("management_state") == "pending_enrollment"
                if identity_ready and service_running(strict=True):
                    dns = status.get("dns", {})
                    if not verify_dns or (isinstance(dns, dict) and dns.get("listener_ready") is True
                                          and dns.get("route") == "configured" and dns.get("system_path_verified") is True
                                          and dns.get("state") in {"active", "forwarding"}):
                        return status
                    if not ipc_ready:
                        ipc_ready = True
                        deadline = time.monotonic() + SERVICE_DNS_READY_SECONDS
                    if isinstance(dns, dict) and dns:
                        last_dns = dns
        time.sleep(.4)
    if not service_running(strict=True):
        raise UpgradeFailure("SERVICE_NOT_RUNNING", "The Windows Service did not remain running.")
    if ipc_ready and verify_dns:
        raise UpgradeFailure("SERVICE_DNS_NOT_READY", "Proxy and Windows DNS route were not verified.",
                             dns_status=last_dns or {})
    raise UpgradeFailure("SERVICE_IPC_TIMEOUT", "Windows Service did not return a valid authenticated status.")


def resume(root, directory, state, *, pending_dns_via_service=True, activate=False):
    # These helpers run from the installed binary (or after binary rollback).
    register_service(root)
    if activate:
        import win32service
        set_service_start_type(win32service.SERVICE_AUTO_START)
    elif state.get("service_start_type") is not None:
        set_service_start_type(state["service_start_type"])
    config_path = directory / "config.json"
    if not config_path.is_file():
        should_resume = activate or (state.get("was_running") is True and state.get("service_start_type") != 4)
        if not should_resume:
            return {"paired": False, "service_resumed": False, "tray_launch_requested": False}
        installation_phase("service-start", start_service)
        status = installation_phase("service-ready", await_service_ready, "OpenGuardKids", paired=False, verify_dns=activate)
        dns = status.get("dns", {})
        return {"paired": False, "service_resumed": True, "tray_launch_requested": False,
                "dns_system_verified": dns.get("system_path_verified") is True, "dns_state": dns.get("state")}
    config = Config.read(config_path)
    permit_child_start(config.child_sid)
    mark_child_sid(config.child_sid)
    disabled = not activate and state.get("service_start_type") == 4
    # Older recovery state has only had_tray (no proof it was an enforcing
    # companion). Preserve it conservatively; never infer child identity.
    had_child_tray = state.get("had_child_tray") is True
    should_resume = activate or bool(not disabled and (state["was_running"] or had_child_tray))
    from .upgrade_dns import PENDING_NAME, save_pending
    if not pending_dns_via_service:
        save_pending(directory, state["dns_state"])
    else:
        # An older per-session selection did not authorize machine-wide DNS.
        (directory / PENDING_NAME).unlink(missing_ok=True)
    tray_task(config.child_sid, launch=False, installation_root=root, ipc_name=config.ipc_name)
    set_tray_task_enabled(bool(state["task_enabled"]))
    tray_requested = False
    pending_logon = False
    tray_deferred = False
    network_resumed = False
    online = False
    active = False
    management_state = None
    dns = {}
    if should_resume:
        installation_phase("service-start", start_service)
        status = await_service_ready(config.ipc_name, verify_dns=activate)
        management_state = status.get("management_state")
        online, active = bool(status.get("online")), status["management_active"]
        dns = status.get("dns", {})
        network_resumed = dns.get("state") == "active"
        if not pending_dns_via_service:
            if "requested" in dns:
                (directory / PENDING_NAME).unlink(missing_ok=True)
            elif active and state["dns_state"] and (directory / PENDING_NAME).exists():
                # The older Service can also pick up the pending journal once
                # its own legacy DNS conditions are met.
                DNSAdapters(directory / "dns-adapters.json").resume_managed_state(state["dns_state"])
                (directory / PENDING_NAME).unlink(missing_ok=True)
                network_resumed = True
        if had_child_tray and state["task_enabled"] and not active and management_state not in {"admin_paused", "purge_pending"}:
            # Task Scheduler chooses the enrolled standard user's token. A
            # request to launch is not confirmation of enforcement readiness.
            launched = installation_phase("tray-start", tray_task, config.child_sid, launch=True,
                                         installation_root=root, allow_pending_logon=True, ipc_name=config.ipc_name)
            tray_requested = bool(launched["launch_requested"])
            pending_logon = bool(launched["pending_standard_user_logon"])
        tray_deferred = bool(had_child_tray and not active)
    return {"paired": True, "service_resumed": should_resume, "tray_launch_requested": tray_requested,
            "management_active": active, "management_state": management_state, "tray_deferred": tray_deferred,
            "dns_system_verified": dns.get("system_path_verified") is True,
            "cloud_online_observed": online, "dns_filtering_resumed": network_resumed,
            "dns_resume_pending": (directory / PENDING_NAME).exists() or bool(should_resume and dns.get("requested") and not network_resumed),
            "service_disabled_preserved": disabled,
            "pending_standard_user_logon": bool(pending_logon or (should_resume and not had_child_tray and not active))}


def remove_backup(backup):
    expected = safe_data_dir() / BACKUP_NAME
    if backup.resolve() != expected.resolve() or backup.name != BACKUP_NAME:
        raise RuntimeError("Unsafe upgrade cleanup path was refused.")
    no_redirects(backup)
    shutil.rmtree(backup)


def upgrade_commit():
    require_admin()
    from .installation import protected_installation
    root = protected_installation()
    directory, backup = safe_data_dir(), backup_directory()
    if not backup.exists():
        ready = prepare_install()
        return {"upgrade": False, "fresh_install": True, **ready}
    state = installation_phase("upgrade-validate", read_state, backup, root)
    if state["phase"] != "prepared" or not state["data_backed_up"] or not state["files_backed_up"]:
        raise InstallationError("upgrade-validate", RuntimeError("Upgrade backup is incomplete; repair is required."))
    if state_fingerprint(directory) != state["fingerprint"]:
        raise InstallationError("upgrade-validate", RuntimeError("Enrollment/cache changed during replacement."))
    adapters = DNSAdapters(directory / "dns-adapters.json")
    conflicts = installation_phase("dns-rearm", adapters.installation_conflicts)
    if conflicts:
        # Prepare already stopped the old service and verified its DNS restore.
        # Keep the original holds across interrupted upgrade attempts.
        if "installation_dns_conflicts" not in state:
            state["installation_dns_conflicts"] = conflicts
            save_state(backup, state)
        installation_phase("dns-rearm", adapters.rearm_for_installation)
    with CacheGuard(directory) as cache:
        pause = cache.get("admin_protection")
        if isinstance(pause, dict) and pause.get("paused") is True:
            # UAC authorized this installation to start protection. Journal the
            # previous pause before changing its one persisted flag.
            state["restore_admin_pause_on_rollback"] = True
            save_state(backup, state)
            cache.set("admin_protection", {**pause, "paused": False})
    result = installation_phase("upgrade-resume", resume, root, directory, state, activate=True)
    installation_phase("upgrade-validate", retire_browser_payload, root, state)
    state["phase"] = "committed"
    save_state(backup, state)
    remove_backup(backup)
    return {"upgrade": True, "enrollment_and_cache_preserved": True, **result}


def retire_browser_payload(root, state):
    """Retire backed-up browser files from the protected installation only."""
    no_redirects(root)
    if state.get("legacy_browser_registered"):
        retire_browser_host_registration(root)
    stop_browser_hosts(root)
    extension_subdirectory = Path("browser-extension")
    shipped = {Path("OpenGuardKidsBrowser.exe"), Path("native-host.json")}
    shipped.update(extension_subdirectory / name for name in (
        "README.md", "background.js", "blocked.html", "manifest.json",
        "policy.mjs", "popup.html", "popup.js", "style.css",
    ))
    backed_up = {Path(name) for name in state.get("previous_files", [])}
    for entry in shipped & backed_up:
        (root / entry).unlink(missing_ok=True)
    extension = root / extension_subdirectory
    if extension.is_dir() and not any(extension.iterdir()):
        extension.rmdir()


def upgrade_rollback(installation_root):
    root = installation_target(installation_root)
    directory, backup = safe_data_dir(), backup_directory()
    if not backup.exists():
        return {"rollback_needed": False}
    state = installation_phase("upgrade-rollback", read_state, backup, root)
    if state["phase"] == "committed":
        remove_backup(backup)
        return {"rollback_needed": False, "already_committed": True}
    baseline = installation_phase("upgrade-validate", verify_prepared_backup, backup, state) if state["data_backed_up"] else None
    installation_phase("service-owner", validate_service_owner, root)
    installation_phase("service-stop", stop_service)
    installation_phase("tray-stop", stop_installed_trays, root)
    installation_phase("tray-stop", stop_browser_hosts, root)
    adapters = DNSAdapters(directory / "dns-adapters.json")
    dns = installation_phase("dns-restore", adapters.restore, verify_unmanaged_loopback=True)
    if not dns.get("safe_to_remove_agent"):
        raise InstallationError("upgrade-rollback", RuntimeError("DNS safety not confirmed."))
    if "installation_dns_conflicts" in state:
        installation_phase("dns-restore", adapters.restore_installation_conflicts, state["installation_dns_conflicts"])
    if state["files_backed_up"]:
        no_redirects(backup / "program")
        no_redirects(root)
        for relative, digest in state.get("new_payload_files", {}).items():
            candidate = root / relative
            if (relative not in state.get("previous_files", []) and candidate.is_file()
                    and candidate.resolve().is_relative_to(root)
                    and hashlib.sha256(candidate.read_bytes()).hexdigest() == digest):
                candidate.unlink()
        installation_phase("upgrade-rollback", shutil.copytree, backup / "program", root, dirs_exist_ok=True)
        if state.get("legacy_browser_registered"):
            installation_phase("upgrade-rollback", restore_browser_host_registration, root)
    if baseline is not None:
        try:
            live = state_fingerprint(directory)
        except (OSError, RuntimeError, sqlite3.Error):
            live = {}
        same_enrollment = all(live.get(name) == baseline.get(name) for name in ("config.json", "cache-key.dpapi"))
        healthy_cache = "sqlite_contents" not in baseline or "sqlite_contents" in live
    else:
        same_enrollment = healthy_cache = True
    if not (same_enrollment and healthy_cache):
        if "backup_fingerprint" in state:
            raise InstallationError("upgrade-rollback", UpgradeFailure(
                "UPGRADE_LIVE_CACHE_INVALID" if not healthy_cache else "UPGRADE_LIVE_DATA_CHANGED",
                "The interrupted upgrade snapshot is older; the live data was preserved."))
        for name in ("config.json", "cache-key.dpapi", "cache.sqlite3"):
            if (backup / "data" / name).exists():
                installation_phase("upgrade-rollback", shutil.copy2, backup / "data" / name, directory / name)
        for sidecar in ("cache.sqlite3-wal", "cache.sqlite3-shm"):
            (directory / sidecar).unlink(missing_ok=True)
    if state.get("restore_admin_pause_on_rollback") is True:
        with CacheGuard(directory) as cache:
            pause = cache.get("admin_protection")
            if isinstance(pause, dict) and pause.get("paused") is False:
                cache.set("admin_protection", {**pause, "paused": True})
    result = installation_phase("upgrade-rollback", resume, root, directory, state, pending_dns_via_service=False)
    remove_backup(backup)
    return {"rollback_completed": True, "enrollment_and_cache_preserved": True, **result}
