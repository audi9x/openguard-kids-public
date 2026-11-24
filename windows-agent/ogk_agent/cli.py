"""Explicit administration commands. Importing this module changes no host settings."""

from pathlib import Path
import argparse
import getpass
import json
import os
import subprocess
import sys

from .cache import Cache
from .client import ApiClient
from .config import Config, default_data_dir, frontend_dir as bundled_frontend_dir, installation_dir, program_files_dir, public_release
from .windows import DNSAdapters, load_cache_key, machine_fingerprint, require_windows, secure_directory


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
                        "actions=", "restart/60000/restart/120000/restart/300000"], check=True)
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


def main(argv=None):
    parser = argparse.ArgumentParser(description="OpenGuard Kids explicit Windows Agent administration")
    parser.add_argument("--version", action="version", version="OpenGuard Kids 0.1.0")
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
    dns = commands.add_parser("dns-enable", help="Snapshot DNS and point selected adapters at the running proxy")
    dns.add_argument("--interface-index", type=int, nargs="+", required=True)
    commands.add_parser("dns-restore", help="Restore the saved adapter DNS configuration")
    commands.add_parser("post-install", help="Explicit installer setup: protected empty cache and SCM registration, no DNS changes")
    commands.add_parser("uninstall", help="Explicit service/task removal and DNS rollback before erasing this Agent's credentials")
    enroll_ui = commands.add_parser("enroll-ui", help="Visible elevated enrollment for a selected standard Windows user")
    enroll_ui.add_argument("--child-sid", required=True)
    enroll_cli = commands.add_parser("enroll-cli", help="Explicit Administrator pairing with public release configuration; code is never a command-line argument")
    enroll_cli.add_argument("--child-sid", required=True)
    enroll_cli.add_argument("--device-name", required=True)
    enroll_cli.add_argument("--code-stdin", action="store_true", help="Read the eight-character code from redirected stdin for authorized lab automation")
    enroll_cli.add_argument("--defer-start", action="store_true", help="Register the Tray task but wait for the enrolled user's interactive logon")
    commands.add_parser("network-ui", help="Explicit graphical DNS adapter selection and rollback")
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
    elif args.command == "dns-enable":
        administrator()
        from .ipc import request
        config = Config.read(args.data_dir / "config.json")
        status = request(config.ipc_name, {"op": "status"})
        if not status.get("management_active"):
            raise RuntimeError("Visible Tray and healthy Agent are required before changing DNS.")
        DNSAdapters(args.data_dir / "dns-adapters.json").enable(args.interface_index)
        print("Selected DNS adapters now use the local proxy. A rollback snapshot was saved first.")
    elif args.command == "dns-restore":
        administrator()
        DNSAdapters(args.data_dir / "dns-adapters.json").restore()
        print("Saved DNS configuration restored.")
    elif args.command == "post-install":
        from .installation import prepare_install
        prepare_install()
        print("Protected cache and service are prepared. Pairing and visible Tray are required before management.")
    elif args.command == "uninstall":
        from .installation import uninstall
        print(json.dumps(uninstall()))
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
    elif args.command == "network-ui":
        from .network_setup import network_window
        network_window()
    elif args.command == "diagnostics":
        import platform
        release = public_release()
        print(json.dumps({"version": release["version"], "windows": sys.platform == "win32", "architecture": platform.machine(), "python": platform.python_version(), "frozen": bool(getattr(sys, "frozen", False)), "public_config_valid": True, "frontend_present": (bundled_frontend_dir() / "index.html").is_file(), "host_settings_changed": False}))


if __name__ == "__main__":
    main()
