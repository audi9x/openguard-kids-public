"""Explicit administration commands. Importing this module changes no host settings."""

from pathlib import Path
import argparse
from datetime import datetime, timezone
import getpass
import json
import math
import os
import subprocess
import sys
from uuid import UUID

from .cache import Cache
from .client import ApiClient
from .config import Config, default_data_dir, frontend_dir as bundled_frontend_dir, installation_dir, program_files_dir, public_release
from .windows import load_cache_key, machine_fingerprint, require_windows, secure_directory
from . import __version__


def administrator():
    require_windows()
    import ctypes
    if not ctypes.windll.shell32.IsUserAnAdmin():
        raise RuntimeError("Run this explicit administration command from an elevated terminal.")


def initialize(args):
    administrator()
    from .enrollment import standard_account
    standard_account(args.child_sid)
    if getattr(sys, "frozen", False):
        from .installation import protected_installation, safe_data_dir
        protected_installation()
        directory = safe_data_dir()
        if args.data_dir.resolve() != directory:
            raise RuntimeError("Installed Agent initialization must use its protected ProgramData directory.")
    else:
        directory = args.data_dir.resolve()
    secure_directory(directory)
    config_path = directory / "config.json"
    if config_path.exists():
        raise RuntimeError("An existing configuration was preserved. Use its current enrollment or revoke it first.")
    config = Config(
        supabase_url=args.supabase_url, anon_key=args.anon_key, child_sid=args.child_sid,
        certificate_sha256=args.certificate_sha256, ca_file=args.ca_file,
        insecure_local=args.insecure_local, dns_upstream=args.dns_upstream,
        policy_public_key=args.policy_public_key,
    )
    key = load_cache_key(directory / "cache-key.dpapi", create=True)
    with CacheContext(directory / "cache.sqlite3", key) as cache:
        if args.code_stdin:
            if sys.stdin.isatty():
                raise RuntimeError("--code-stdin requires redirected input; do not put codes in command history.")
            code = sys.stdin.readline(100).strip()
        else:
            code = getpass.getpass("Enrollment code from Parent (8 characters): ")
        value = ApiClient(config, cache).enroll(code, machine_fingerprint(), args.device_name)
        config.write(config_path)
        if getattr(sys, "frozen", False):
            from .installation import finish_enrollment
            finish_enrollment(config, launch=not args.defer_start)
        print("Enrollment succeeded. Device ID:", value["device_id"])
        print("No tokens were printed. Start the visible Tray before enabling management.")


class CacheContext:
    def __init__(self, path, key):
        self.cache = Cache(path, key)

    def __enter__(self):
        return self.cache

    def __exit__(self, *_):
        self.cache.close()


def service(args):
    administrator()
    package = Path(__file__).resolve().parent
    program_files = program_files_dir().resolve()
    if args.action == "install" and not package.is_relative_to(program_files):
        raise RuntimeError("Install the package and interpreter under a protected Program Files folder before registering the SYSTEM service.")
    source = package / "service.py"
    command = [str(installation_dir() / "OpenGuardKidsService.exe")] if getattr(sys, "frozen", False) else [sys.executable, str(source)]
    subprocess.run([*command, "--startup", "auto", args.action], check=True)
    if args.action == "install":
        subprocess.run(["sc.exe", "failure", "OpenGuardKids", "reset=", "86400",
                        "actions=", "restart/1000/restart/10000/restart/30000"], check=True)
        print("Service registered with recovery. It remains stopped until the explicit start command.")


def tray_task(args):
    administrator()
    if getattr(sys, "frozen", False):
        from .installation import tray_task as register_task
        config = None if args.remove else Config.read(args.data_dir / "config.json")
        register_task(config.child_sid if config else "", remove=args.remove)
        return
    import win32com.client
    scheduler = win32com.client.Dispatch("Schedule.Service")
    scheduler.Connect()
    folder = scheduler.GetFolder("\\")
    if args.remove:
        folder.DeleteTask("OpenGuardKidsVisibleTray", 0)
        return
    config = Config.read(args.data_dir / "config.json")
    task = scheduler.NewTask(0)
    task.RegistrationInfo.Description = "Visible OpenGuard Kids companion for the enrolled child session."
    task.Principal.UserId = config.child_sid
    task.Principal.LogonType = 3  # TASK_LOGON_INTERACTIVE_TOKEN
    task.Principal.RunLevel = 0  # Least privilege
    trigger = task.Triggers.Create(9)  # TASK_TRIGGER_LOGON
    trigger.UserId = config.child_sid
    action = task.Actions.Create(0)
    action.Path = str(Path(sys.executable).with_name("pythonw.exe"))
    action.Arguments = subprocess.list2cmdline([
        "-m", "ogk_agent", "tray", "--ipc-name", config.ipc_name,
        "--frontend-dir", str(args.frontend_dir.resolve()),
    ])
    action.WorkingDirectory = str(Path(__file__).resolve().parent.parent)
    task.Settings.StartWhenAvailable = True
    task.Settings.DisallowStartIfOnBatteries = False
    task.Settings.StopIfGoingOnBatteries = False
    task.Settings.ExecutionTimeLimit = "PT0S"
    folder.RegisterTaskDefinition("OpenGuardKidsVisibleTray", task, 6, config.child_sid, None, 3)
    print("Visible Tray task registered for the enrolled user at interactive logon.")


def finish_stopped_exit(args, root, directory):
    """Verify cleanup for a GUI opened after SCM has already stopped the Agent."""
    from .installation import validate_service_owner
    from .upgrade import service_running
    from .windows import DNSAdapters, current_sid, validate_exit_target

    validate_service_owner(root)
    if service_running() or not validate_exit_target(args.tray_pid, args.tray_created):
        raise PermissionError("Could not verify the stopped Agent and its Exit target; keep Tray running.")
    database, key_file = directory / "cache.sqlite3", directory / "cache-key.dpapi"
    if database.exists() or key_file.exists():
        if not database.is_file() or not key_file.is_file():
            raise OSError("The installed cache cannot be verified; keep Tray running.")
        # Same durable stop state as a Service-authenticated exit. Reopening the
        # Tray or a later SCM automatic start cannot reactivate protection.
        with CacheContext(database, load_cache_key(key_file)) as cache:
            cache.set("admin_protection", {"paused": True, "actor_sid": current_sid(), "reason": "exit",
                                          "changed_at": datetime.now(timezone.utc).isoformat()})
    if service_running():
        raise RuntimeError("Windows Service changed state during Exit; keep Tray running.")
    result = DNSAdapters(directory / "dns-adapters.json").restore(verify_unmanaged_loopback=True)
    if result.get("safe_to_remove_agent") is not True or service_running():
        raise RuntimeError("Could not verify DNS restoration and Service stop; keep Tray running.")


def exit_agent(args):
    """Called via UAC by the visible Tray. Restore DNS before stopping the Service."""
    administrator()
    from .installation import protected_installation, safe_data_dir, stop_service, validate_service_owner
    from .ipc import request
    from .upgrade import service_running

    if args.tray_pid <= 0 or not math.isfinite(args.tray_created) or args.tray_created <= 0:
        raise ValueError("Invalid Exit target.")
    root = protected_installation()
    validate_service_owner(root)
    directory = safe_data_dir()
    if args.data_dir.resolve() != directory:
        raise PermissionError("Exit must use the installed Agent's ProgramData directory.")
    request_id = str(UUID(args.request_id))
    if not service_running():
        finish_stopped_exit(args, root, directory)
        print(json.dumps({"dns_restored": True, "service_stopped": True}))
        return
    try:
        config = Config.read(directory / "config.json")
    except FileNotFoundError:
        ipc_name = "OpenGuardKids"
    else:
        ipc_name = config.ipc_name
    try:
        result = request(ipc_name, {"op": "protection-control", "action": "exit", "request_id": request_id,
                                    "tray_pid": args.tray_pid, "tray_created": args.tray_created})
    except OSError:
        finish_stopped_exit(args, root, directory)
        print(json.dumps({"dns_restored": True, "service_stopped": True}))
        return
    receipt = {"request_id": request_id, "tray_pid": args.tray_pid}
    if result.get("error") or result.get("dns_restored") is not True or result.get("exit_receipt") != receipt:
        raise PermissionError("Service did not verify DNS recovery for this Exit request; keep Tray running.")
    # Revalidate the SCM owner immediately before sending the stop control.
    validate_service_owner(root)
    stop_service()
    print(json.dumps({"dns_restored": True, "service_stopped": True}))


def main(argv=None):
    parser = argparse.ArgumentParser(description="OpenGuard Kids explicit Windows Agent administration")
    parser.add_argument("--version", action="version", version="OpenGuard Kids " + __version__)
    parser.add_argument("--data-dir", type=Path, default=default_data_dir())
    commands = parser.add_subparsers(dest="command", required=True)
    init = commands.add_parser("init", help="Initialize protected cache and enroll after explicit consent")
    init.add_argument("--supabase-url", required=True)
    init.add_argument("--anon-key", required=True)
    init.add_argument("--child-sid", required=True)
    init.add_argument("--device-name", required=True)
    init.add_argument("--certificate-sha256", default="")
    init.add_argument("--policy-public-key", default="")
    init.add_argument("--ca-file")
    init.add_argument("--insecure-local", action="store_true")
    init.add_argument("--dns-upstream", default="1.1.1.1")
    init.add_argument("--code-stdin", action="store_true", help="Read pairing code from redirected stdin for explicit authorized lab setup")
    init.add_argument("--defer-start", action="store_true", help="Wait for enrolled user's interactive session before starting Tray")
    commands.add_parser("run", help="Run management in this elevated process for an authorized lab")
    tray = commands.add_parser("tray", help="Run the visible companion in the enrolled user's session")
    tray.add_argument("--ipc-name", default="OpenGuardKids")
    tray.add_argument("--frontend-dir", type=Path, required=True)
    tray.add_argument("--port", type=int, default=8766)
    scm = commands.add_parser("service", help="Explicit SCM operation")
    scm.add_argument("action", choices=["install", "start", "stop", "remove"])
    task = commands.add_parser("tray-task", help="Explicit visible user-logon task registration")
    task.add_argument("--frontend-dir", type=Path, default=Path("../dist"))
    task.add_argument("--remove", action="store_true")
    for operation, help_text in (("post-install", "Prepare new installation or commit an existing protected in-place upgrade"),
                                 ("uninstall", "Explicit service/task removal and verified DNS rollback before erasing credentials"),
                                 ("upgrade-prepare", "Quiesce the existing canonical installation and retain a protected rollback backup"),
                                 ("upgrade-rollback", "Repair an interrupted upgrade using the protected previous binaries and durable cache")):
        command = commands.add_parser(operation, help=help_text)
        command.add_argument("--result-file", type=Path, help="Installer-owned safe phase/error message, never credentials")
        if operation.startswith("upgrade-"):
            command.add_argument("--installation-root", type=Path, required=True)
    enroll_ui = commands.add_parser("enroll-ui", help="Visible elevated enrollment for a selected standard Windows user")
    enroll_ui.add_argument("--child-sid", required=True)
    enroll_cli = commands.add_parser("enroll-cli", help="Explicit Administrator pairing with public release configuration; code is never a command-line argument")
    enroll_cli.add_argument("--child-sid", required=True)
    enroll_cli.add_argument("--device-name", required=True)
    enroll_cli.add_argument("--code-stdin", action="store_true", help="Read the eight-character code from redirected stdin for authorized lab automation")
    enroll_cli.add_argument("--defer-start", action="store_true", help="Register the Tray task but wait for the enrolled user's interactive logon")
    protection = commands.add_parser("protection", help="Internal UAC helper for the Tray's Exit operation")
    protection.add_argument("action", choices=["exit"])
    protection.add_argument("--request-id", required=True)
    protection.add_argument("--tray-pid", type=int, required=True)
    protection.add_argument("--tray-created", type=float, required=True)
    commands.add_parser("diagnostics", help="Read-only build and Windows diagnostics, without secrets")
    args = parser.parse_args(argv)
    if args.command == "init":
        initialize(args)
    elif args.command == "service":
        service(args)
    elif args.command == "tray-task":
        tray_task(args)
    elif args.command == "tray":
        from .tray import ChildTray
        ChildTray(args.ipc_name, args.frontend_dir, args.port).run()
    elif args.command == "run":
        administrator()
        from .runtime import AgentRuntime
        config = Config.read(args.data_dir / "config.json")
        with CacheContext(args.data_dir / "cache.sqlite3", load_cache_key(args.data_dir / "cache-key.dpapi")) as cache:
            runtime = AgentRuntime(config, cache, ApiClient(config, cache), args.data_dir)
            try:
                runtime.run()
            except KeyboardInterrupt:
                runtime.stop()
    elif args.command == "post-install":
        from .installation import administrative_result
        from .upgrade import upgrade_commit
        administrative_result(args.command, upgrade_commit, args.result_file)
    elif args.command == "uninstall":
        from .installation import administrative_result, uninstall
        administrative_result(args.command, uninstall, args.result_file)
    elif args.command in ("upgrade-prepare", "upgrade-rollback"):
        from .installation import administrative_result
        from .upgrade import upgrade_prepare, upgrade_rollback
        action = upgrade_prepare if args.command == "upgrade-prepare" else upgrade_rollback
        administrative_result(args.command, lambda: action(args.installation_root), args.result_file)
    elif args.command == "enroll-ui":
        from .enrollment import enrollment_window
        enrollment_window(args.child_sid)
    elif args.command == "enroll-cli":
        administrator()
        from .enrollment import enroll_device
        if args.code_stdin:
            if sys.stdin.isatty():
                raise RuntimeError("--code-stdin requires redirected input; do not place a pairing code in command history.")
            code = sys.stdin.readline(100).strip()
        else:
            code = getpass.getpass("Enrollment code from Parent (8 characters): ")
        enroll_device(args.child_sid, code, args.device_name, launch=not args.defer_start)
        print(json.dumps({"enrolled": True, "credentials_printed": False, "start_deferred": args.defer_start}))
    elif args.command == "protection":
        exit_agent(args)
    elif args.command == "diagnostics":
        import platform
        release = public_release()
        print(json.dumps({"version": release["version"], "windows": sys.platform == "win32", "architecture": platform.machine(), "python": platform.python_version(), "frozen": bool(getattr(sys, "frozen", False)), "public_config_valid": True, "frontend_present": (bundled_frontend_dir() / "index.html").is_file(), "host_settings_changed": False}))


if __name__ == "__main__":
    main()
