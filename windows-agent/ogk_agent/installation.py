"""Explicit installer/enrollment operations. Imports never alter Windows."""

from pathlib import Path
import ctypes
import os
import subprocess
import sys
import time

from .cache import Cache
from .config import Config, default_data_dir, frontend_dir, installation_dir, known_folder, program_files_dir
from .windows import DNSAdapters, load_cache_key, require_windows, secure_directory

SERVICE = "OpenGuardKids"
TASK = "OpenGuardKidsVisibleTray"
REGISTRY = r"SOFTWARE\OpenGuardKids"


def require_admin():
    require_windows()
    if not ctypes.windll.shell32.IsUserAnAdmin():
        raise RuntimeError("This explicit installation operation requires Administrator permission.")


def protected_installation() -> Path:
    root = installation_dir().resolve()
    expected = (program_files_dir() / "OpenGuardKids").resolve()
    if root != expected:
        raise RuntimeError("Install the shared Agent under Program Files\\OpenGuardKids before registering privileged components.")
    return root


def installed_child_sid() -> str | None:
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, REGISTRY, access=winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
            return winreg.QueryValueEx(key, "ChildSid")[0]
    except FileNotFoundError:
        return None


def mark_child_sid(sid: str):
    require_admin()
    import winreg
    with winreg.CreateKeyEx(winreg.HKEY_LOCAL_MACHINE, REGISTRY, access=winreg.KEY_WRITE | winreg.KEY_WOW64_64KEY) as key:
        winreg.SetValueEx(key, "ChildSid", 0, winreg.REG_SZ, sid)


def clear_child_sid():
    require_admin()
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, REGISTRY, access=winreg.KEY_WRITE | winreg.KEY_WOW64_64KEY) as key:
            winreg.DeleteValue(key, "ChildSid")
    except FileNotFoundError:
        pass


def service_exists() -> bool:
    import pywintypes
    import win32service
    manager = win32service.OpenSCManager(None, None, win32service.SC_MANAGER_CONNECT)
    try:
        try:
            handle = win32service.OpenService(manager, SERVICE, win32service.SERVICE_QUERY_STATUS)
        except pywintypes.error as error:
            if error.winerror == 1060:
                return False
            raise
        win32service.CloseServiceHandle(handle)
        return True
    finally:
        win32service.CloseServiceHandle(manager)


def start_service():
    """The enrolled standard user receives start/query permission, never reconfiguration."""
    import pywintypes
    import win32service
    manager = win32service.OpenSCManager(None, None, win32service.SC_MANAGER_CONNECT)
    try:
        handle = win32service.OpenService(manager, SERVICE, win32service.SERVICE_START | win32service.SERVICE_QUERY_STATUS)
        try:
            state = win32service.QueryServiceStatus(handle)[1]
            if state == win32service.SERVICE_STOPPED:
                try:
                    win32service.StartService(handle, None)
                except pywintypes.error as error:
                    if error.winerror != 1056:
                        raise
        finally:
            win32service.CloseServiceHandle(handle)
    finally:
        win32service.CloseServiceHandle(manager)


def stop_service(timeout=30):
    require_admin()
    import pywintypes
    import win32service
    if not service_exists():
        return
    manager = win32service.OpenSCManager(None, None, win32service.SC_MANAGER_CONNECT)
    try:
        handle = win32service.OpenService(manager, SERVICE, win32service.SERVICE_STOP | win32service.SERVICE_QUERY_STATUS)
        try:
            if win32service.QueryServiceStatus(handle)[1] == win32service.SERVICE_STOPPED:
                return
            try:
                win32service.ControlService(handle, win32service.SERVICE_CONTROL_STOP)
            except pywintypes.error as error:
                if error.winerror != 1062:
                    raise
            deadline = time.monotonic() + timeout
            while win32service.QueryServiceStatus(handle)[1] != win32service.SERVICE_STOPPED:
                if time.monotonic() >= deadline:
                    raise RuntimeError("The Agent service did not stop; saved DNS configuration was preserved.")
                time.sleep(.2)
        finally:
            win32service.CloseServiceHandle(handle)
    finally:
        win32service.CloseServiceHandle(manager)


def register_service():
    require_admin()
    root = protected_installation()
    executable = root / "OpenGuardKidsService.exe"
    if not executable.is_file():
        raise RuntimeError("The build layout is incomplete: service executable missing.")
    import win32service
    import win32serviceutil
    if service_exists():
        manager = win32service.OpenSCManager(None, None, win32service.SC_MANAGER_CONNECT)
        try:
            handle = win32service.OpenService(manager, SERVICE, win32service.SERVICE_QUERY_CONFIG)
            try:
                existing = win32service.QueryServiceConfig(handle)[3].strip('"')
                if Path(existing).resolve() != executable.resolve():
                    raise RuntimeError("Another installation owns this service name; it was preserved.")
            finally:
                win32service.CloseServiceHandle(handle)
        finally:
            win32service.CloseServiceHandle(manager)
        return
    win32serviceutil.InstallService(
        "ogk_agent.service.OpenGuardService", SERVICE, "OpenGuard Kids Companion Service",
        startType=win32service.SERVICE_AUTO_START, exeName=str(executable),
        description="Visible child-session companion; management waits for the enrolled user's Tray.",
        delayedstart=True,
    )
    subprocess.run(["sc.exe", "failure", SERVICE, "reset=", "86400", "actions=", "restart/60000/restart/120000/restart/300000"], check=True, capture_output=True)


def permit_child_start(sid: str):
    require_admin()
    import win32service
    import win32security
    import win32con
    descriptor = win32security.ConvertStringSecurityDescriptorToSecurityDescriptor(
        f"D:(A;;GA;;;SY)(A;;GA;;;BA)(A;;LCRP;;;{sid})", 1,
    )
    manager = win32service.OpenSCManager(None, None, win32service.SC_MANAGER_CONNECT)
    try:
        handle = win32service.OpenService(manager, SERVICE, win32con.WRITE_DAC)
        try:
            win32service.SetServiceObjectSecurity(handle, win32security.DACL_SECURITY_INFORMATION, descriptor)
        finally:
            win32service.CloseServiceHandle(handle)
    finally:
        win32service.CloseServiceHandle(manager)


def tray_task(sid: str, *, remove=False, launch=False):
    import pythoncom
    pythoncom.CoInitialize()
    try:
        return _tray_task(sid, remove=remove, launch=launch)
    finally:
        pythoncom.CoUninitialize()


def _tray_task(sid: str, *, remove=False, launch=False):
    require_admin()
    import pywintypes
    import win32com.client
    scheduler = win32com.client.Dispatch("Schedule.Service")
    scheduler.Connect()
    folder = scheduler.GetFolder("\\")
    if remove:
        try:
            folder.DeleteTask(TASK, 0)
        except pywintypes.com_error as error:
            if error.hresult not in (-2147024894, -2147216625):
                raise
        return
    root = protected_installation()
    task = scheduler.NewTask(0)
    task.RegistrationInfo.Description = "Visible OpenGuard Kids companion in the enrolled child's standard-user desktop."
    task.Principal.UserId = sid
    task.Principal.LogonType = 3
    task.Principal.RunLevel = 0
    trigger = task.Triggers.Create(9)
    trigger.UserId = sid
    action = task.Actions.Create(0)
    action.Path = str(root / "OpenGuardKids.exe")
    action.Arguments = subprocess.list2cmdline(["tray", "--ipc-name", "OpenGuardKids", "--frontend-dir", str(root / "frontend")])
    action.WorkingDirectory = str(root)
    task.Settings.StartWhenAvailable = True
    task.Settings.DisallowStartIfOnBatteries = False
    task.Settings.StopIfGoingOnBatteries = False
    task.Settings.ExecutionTimeLimit = "PT0S"
    task.Settings.MultipleInstances = 2
    registered = folder.RegisterTaskDefinition(TASK, task, 6, sid, None, 3)
    if launch:
        registered.Run("")


def prepare_install():
    require_admin()
    protected_installation()
    directory = safe_data_dir()
    secure_directory(directory)
    with CacheGuard(directory):
        pass
    register_service()


class CacheGuard:
    def __init__(self, directory: Path):
        self.directory = directory
        self.cache = None

    def __enter__(self):
        key = load_cache_key(self.directory / "cache-key.dpapi", create=True)
        self.cache = Cache(self.directory / "cache.sqlite3", key)
        return self.cache

    def __exit__(self, *_):
        if self.cache:
            self.cache.close()


def finish_enrollment(config: Config, *, launch=True):
    register_service()
    permit_child_start(config.child_sid)
    mark_child_sid(config.child_sid)
    tray_task(config.child_sid, launch=launch)
    if launch:
        start_service()


def safe_data_dir() -> Path:
    base = known_folder(35).resolve()
    directory = default_data_dir()
    resolved = directory.resolve()
    if directory.is_symlink() or directory.is_junction() or resolved.parent != base or resolved.name != "OpenGuardKids":
        raise RuntimeError("Unsafe or redirected Agent data directory; operation refused.")
    return resolved


def uninstall():
    """Refuse removal if DNS rollback fails; only remove this application's data."""
    require_admin()
    root = protected_installation()
    directory = safe_data_dir()
    stop_service()
    DNSAdapters(directory / "dns-adapters.json").restore()
    remote_session_revoked = False
    config_path = directory / "config.json"
    if config_path.is_file():
        try:
            from .client import ApiClient
            config = Config.read(config_path)
            with CacheGuard(directory) as cache:
                remote_session_revoked = ApiClient(config, cache).sign_out_device()
        except (OSError, RuntimeError, ValueError):
            # Offline removal still erases local keys; Parent can revoke the device.
            pass
    tray_task("", remove=True)
    import psutil
    expected = (root / "OpenGuardKids.exe").resolve()
    for process in psutil.process_iter(["pid", "exe"]):
        try:
            if process.info["exe"] and Path(process.info["exe"]).resolve() == expected:
                process.terminate()
                process.wait(timeout=5)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    if service_exists():
        import win32serviceutil
        win32serviceutil.RemoveService(SERVICE)
    clear_child_sid()
    # Sensitive files are deleted only after service stop and successful rollback.
    for name in ("config.json", "cache-key.dpapi", "cache.sqlite3", "cache.sqlite3-wal", "cache.sqlite3-shm", "agent.log", "agent.log.1", "agent.log.2", "service-bootstrap.log", "service-bootstrap.previous.log"):
        (directory / name).unlink(missing_ok=True)
    try:
        directory.rmdir()
    except OSError:
        pass  # Unknown files are intentionally preserved.
    return {"dns_restored": True, "local_credentials_removed": True, "remote_auth_session_revoked": remote_session_revoked}
