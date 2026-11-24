"""Explicit installer/enrollment operations. Imports never alter Windows."""

from pathlib import Path
import ctypes
import json
import os
import subprocess
import sys
from tempfile import NamedTemporaryFile
import time

from .cache import Cache
from .config import Config, default_data_dir, frontend_dir, installation_dir, known_folder, program_files_dir
from .windows import DNSAdapters, load_cache_key, require_windows, secure_directory

SERVICE = "OpenGuardKids"
SERVICE_STOP_TIMEOUT_SECONDS = 150
TASK = "OpenGuardKidsVisibleTray"
REGISTRY = r"SOFTWARE\OpenGuardKids"
LEGACY_BROWSER_HOST_KEY = r"SOFTWARE\Google\Chrome\NativeMessagingHosts\org.openguard.kids"
UPGRADE_DIAGNOSTICS = {
    "SERVICE_NOT_RUNNING": "SCM chưa xác nhận Windows Service đang chạy.",
    "SERVICE_STOP_TIMEOUT": "Hết thời gian chờ SCM xác nhận Windows Service đã dừng.",
    "SERVICE_IPC_TIMEOUT": "Windows Service đang chạy nhưng chưa trả về trạng thái IPC hợp lệ.",
    "SERVICE_DNS_NOT_READY": "Windows Service đã khởi động, nhưng chưa xác minh được Proxy DNS và đường DNS của Windows.",
    "UPGRADE_JOURNAL_INVALID": "Nhật ký hoặc bản sao phục hồi không khớp với bản cài hiện tại.",
    "UPGRADE_LIVE_DATA_CHANGED": "Thông tin ghép thiết bị hoặc khóa của cache hiện tại không khớp bản lưu.",
    "UPGRADE_LIVE_CACHE_INVALID": "Chưa xác minh được cache hiện tại. Cache và bản sao đều được giữ lại.",
}
DNS_STAGE_LABELS = {
    "binding": "mở cổng DNS Proxy", "listeners": "kiểm tra các cổng IPv4 và IPv6",
    "upstream": "kiểm tra DNS nguồn",
    "adapters": "cấu hình DNS adapter", "windows_resolver": "xác minh truy vấn DNS từ Windows",
    "ready": "kiểm tra trạng thái DNS", "restoring": "khôi phục cấu hình DNS gốc",
}
DNS_FAILURE_REASONS = {
    "port_unavailable", "proxy_unavailable", "listener_failed", "upstream_unavailable", "adapter_error",
    "no_active_binding", "ownership_conflict", "unmanaged_binding", "not_observed", "answer_mismatch",
    "restore_failed", "dns_worker_error", "os_resolver_probe_failed",
}


def dns_failure_details(dns):
    """Only persist fixed diagnostic labels and flags from the local IPC reply."""
    if not isinstance(dns, dict):
        return None
    details = {key: dns.get(key) is True for key in ("listener_ready", "system_path_verified")}
    allowed = {"stage": DNS_STAGE_LABELS, "reason": DNS_FAILURE_REASONS, "error": DNS_FAILURE_REASONS,
               "route": {"unknown", "not_configured", "configured", "bypassed", "suspended", "restoring", "restored"},
               "state": {"unknown", "checking", "error", "active", "forwarding", "bypassed", "suspended", "restoring", "restored"}}
    for key, values in allowed.items():
        value = dns.get(key)
        if isinstance(value, str) and value in values:
            details[key] = value
    families = dns.get("unverified_families")
    if isinstance(families, list):
        details["unverified_families"] = [family for family in ("IPv4", "IPv6") if family in families]
    bind = dns.get("bind")
    if isinstance(bind, dict):
        family, protocol, code = bind.get("family"), bind.get("protocol"), bind.get("code")
        if isinstance(family, str) and family.lower() in {"ipv4", "ipv6"} and isinstance(protocol, str) and protocol.lower() in {"udp", "tcp"}:
            details["bind"] = {"family": "IPv" + family[-1], "protocol": protocol.upper()}
            if type(code) is int and 0 < code <= 0xffffffff:
                details["bind"]["code"] = code
    return details


def dns_failure_message(details):
    if details is None:
        return ""
    stage = DNS_STAGE_LABELS.get(details.get("stage"), "kiểm tra DNS")
    reason = details.get("reason") or details.get("error")
    bind = details.get("bind")
    attempt = f" {bind['protocol']}/{bind['family']}" if bind else ""
    code = f" (Windows {bind['code']})" if bind and "code" in bind else ""
    extra = f" [{reason}]" if reason else ""
    families = details.get("unverified_families")
    bindings = " Chưa xác minh DNS " + ", ".join(families) + "." if families else ""
    return f" Chưa xác minh bước {stage}{attempt}{code}{extra}." + bindings


def com_error_codes(error):
    codes = [getattr(error, "hresult", None)]
    details = getattr(error, "excepinfo", None)
    if isinstance(details, tuple) and len(details) >= 6:
        codes.append(details[5])
    if len(getattr(error, "args", ())) > 2 and isinstance(error.args[2], tuple) and len(error.args[2]) >= 6:
        codes.append(error.args[2][5])
    return {code & 0xFFFFFFFF for code in codes if isinstance(code, int)}


def missing_task_error(error):
    """IDispatch may wrap FILE/PATH_NOT_FOUND in EXCEPINFO."""
    return bool(com_error_codes(error) & {0x80070002, 0x80070003})


class ServiceStopTimeout(RuntimeError):
    code = "SERVICE_STOP_TIMEOUT"

    def __init__(self, status):
        self.scm_stop = {"state": status["CurrentState"],
                         "checkpoint": status["CheckPoint"], "wait_hint_ms": status["WaitHint"]}
        super().__init__("The Agent service did not stop; saved DNS configuration was preserved.")


class InstallationError(OSError):
    """A safe phase/code diagnostic; never forwards credentials or request bodies."""
    def __init__(self, phase, cause):
        self.phase = phase
        self.error_type = type(cause).__name__
        self.windows_error = getattr(cause, "winerror", None)
        if self.windows_error is None:
            self.windows_error = getattr(getattr(cause, "__cause__", None), "winerror", None)
        if self.windows_error is None:
            details = getattr(cause, "excepinfo", None)
            self.windows_error = details[5] if isinstance(details, tuple) and len(details) >= 6 else getattr(cause, "hresult", None)
        self.diagnostic_code = getattr(cause, "code", None)
        self.dns_status = dns_failure_details(getattr(cause, "dns_status", None))
        self.scm_stop = cause.scm_stop if isinstance(cause, ServiceStopTimeout) else None
        labels = {
            "service-owner": "Xác minh Windows Service thuộc OpenGuard Kids",
            "tray-stop": "Dừng Tray của OpenGuard Kids", "service-stop": "Dừng Windows Service",
            "service-start": "Yêu cầu SCM khởi động Windows Service", "service-ready": "Xác minh Windows Service và đường DNS",
            "tray-start": "Khởi động Tray trong phiên trẻ",
            "dns-restore": "Khôi phục và xác minh DNS gốc", "dns-rearm": "Xác minh lại quyền quản lý DNS của adapter",
            "task-remove": "Gỡ tác vụ khởi động",
            "service-remove": "Gỡ Windows Service", "credentials-remove": "Xóa thông tin thiết bị cục bộ",
            "upgrade-backup": "Lưu bản phục hồi nâng cấp", "upgrade-validate": "Kiểm tra liên kết và cache đã giữ",
            "upgrade-resume": "Khởi động lại Agent sau nâng cấp", "upgrade-rollback": "Phục hồi bản Agent trước",
        }
        label = labels.get(phase, phase)
        suffix = f" (Windows {self.windows_error})" if self.windows_error is not None else f" ({self.error_type})"
        if self.diagnostic_code:
            suffix += f" [{self.diagnostic_code}]"
        explanation = UPGRADE_DIAGNOSTICS.get(self.diagnostic_code)
        detail = f" {explanation}" if explanation else ""
        if self.scm_stop is not None:
            detail += " Trạng thái SCM: {state}, checkpoint: {checkpoint}, wait hint: {wait_hint_ms} ms.".format(**self.scm_stop)
        super().__init__(label + " chưa hoàn tất" + suffix + "." + detail + dns_failure_message(self.dns_status)
                         + " Dữ liệu cần phục hồi được giữ nguyên.")


def installation_phase(name, function, *args, **kwargs):
    try:
        return function(*args, **kwargs)
    except InstallationError:
        raise
    except Exception as error:
        raise InstallationError(name, error) from error


def administrative_result(name, function, result_file=None):
    """Installer reads a safe error message instead of discarding hidden stderr."""
    from datetime import datetime, timezone
    require_admin()
    result = {"operation": name, "started_at": datetime.now(timezone.utc).isoformat(), "passed": False}
    try:
        result["result"] = function()
        result["passed"] = True
    except Exception as error:
        result.update({"phase": getattr(error, "phase", "administration"),
                       "error_type": getattr(error, "error_type", type(error).__name__), "windows_error": getattr(error, "windows_error", getattr(error, "winerror", None)),
                       "diagnostic_code": getattr(error, "diagnostic_code", None),
                       "message": str(error) if isinstance(error, InstallationError) else "Thao tác quản trị chưa hoàn tất. Các tệp cần phục hồi được giữ lại."})
        if isinstance(error, InstallationError) and error.dns_status is not None:
            result["dns_status"] = error.dns_status
        if isinstance(error, InstallationError) and error.scm_stop is not None:
            result["scm_stop"] = error.scm_stop
    result["checked_at"] = datetime.now(timezone.utc).isoformat()
    if result_file:
        Path(result_file).write_text(result.get("message", "Thành công."), encoding="utf-8-sig")
    try:
        directory = safe_data_dir()
        if directory.is_dir():
            content = json.dumps(result, ensure_ascii=False, indent=2)
            if "dns_status" in result:
                # Rollback updates installer-status.json. Keep the timestamped
                # primary failure in a separate protected file for diagnosis.
                pending = None
                try:
                    with NamedTemporaryFile(dir=directory, encoding="utf-8", mode="w", delete=False) as stream:
                        pending = Path(stream.name)
                        stream.write(content)
                        stream.flush()
                        os.fsync(stream.fileno())
                    pending.replace(directory / "installer-dns-failure.json")
                finally:
                    if pending is not None:
                        pending.unlink(missing_ok=True)
            (directory / "installer-status.json").write_text(content, encoding="utf-8")
    except (OSError, RuntimeError):
        pass  # A result-file and exit status still report a protected-path error.
    print(json.dumps(result, ensure_ascii=False))
    if not result["passed"]:
        raise SystemExit(1)
    return result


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


def canonical_installation_root(value=None):
    """Explicit staged-upgrader target, never an arbitrary executable folder."""
    if value is None:
        return protected_installation()
    require_admin()
    root = Path(value)
    expected = program_files_dir() / "OpenGuardKids"
    if root.is_symlink() or root.is_junction() or root.resolve() != expected.resolve():
        raise RuntimeError("Upgrade target must be the canonical protected OpenGuardKids installation.")
    return expected.resolve()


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
    """Start the canonical service for installation or elevated enrollment."""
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


def stop_service(timeout=SERVICE_STOP_TIMEOUT_SECONDS):
    """Wait for actual SCM shutdown before any DNS or file changes by Setup."""
    require_admin()
    import pywintypes
    import win32service
    if not service_exists():
        return
    manager = win32service.OpenSCManager(None, None, win32service.SC_MANAGER_CONNECT)
    try:
        handle = win32service.OpenService(manager, SERVICE, win32service.SERVICE_STOP | win32service.SERVICE_QUERY_STATUS)
        try:
            deadline = time.monotonic() + timeout
            status = win32service.QueryServiceStatusEx(handle)
            state = status["CurrentState"]
            stop_sent = state == win32service.SERVICE_STOP_PENDING
            while state != win32service.SERVICE_STOPPED:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise ServiceStopTimeout(status)
                if not stop_sent and state not in (win32service.SERVICE_START_PENDING, win32service.SERVICE_STOP_PENDING):
                    try:
                        win32service.ControlService(handle, win32service.SERVICE_CONTROL_STOP)
                        stop_sent = True
                    except pywintypes.error as error:
                        if error.winerror not in (1061, 1062):
                            raise
                        stop_sent = error.winerror == 1062
                time.sleep(min(.5, remaining))
                status = win32service.QueryServiceStatusEx(handle)
                state = status["CurrentState"]
        finally:
            win32service.CloseServiceHandle(handle)
    finally:
        win32service.CloseServiceHandle(manager)


def validate_service_owner(root):
    """Never stop or reconfigure a foreign application sharing our SCM name."""
    if not service_exists():
        return
    import win32service
    manager = win32service.OpenSCManager(None, None, win32service.SC_MANAGER_CONNECT)
    try:
        handle = win32service.OpenService(manager, SERVICE, win32service.SERVICE_QUERY_CONFIG)
        try:
            existing = win32service.QueryServiceConfig(handle)[3].strip('"')
            if Path(existing).resolve() != (root / "OpenGuardKidsService.exe").resolve():
                raise RuntimeError("Another installation owns this service name; it was preserved.")
        finally:
            win32service.CloseServiceHandle(handle)
    finally:
        win32service.CloseServiceHandle(manager)


def set_service_start_type(value):
    """Prevent an old Tray/SCM recovery from restarting binaries during repair."""
    if not service_exists():
        return None
    import win32service
    manager = win32service.OpenSCManager(None, None, win32service.SC_MANAGER_CONNECT)
    try:
        handle = win32service.OpenService(manager, SERVICE, win32service.SERVICE_QUERY_CONFIG | win32service.SERVICE_CHANGE_CONFIG)
        try:
            previous = win32service.QueryServiceConfig(handle)[1]
            win32service.ChangeServiceConfig(handle, win32service.SERVICE_NO_CHANGE, value,
                                            win32service.SERVICE_NO_CHANGE, None, None, 0, None, None, None, None)
            return previous
        finally:
            win32service.CloseServiceHandle(handle)
    finally:
        win32service.CloseServiceHandle(manager)


def stop_installed_trays(root, timeout=20):
    """Stop only the installed GUI, from the elevated installer in any session."""
    import psutil
    expected = (root / "OpenGuardKids.exe").resolve()
    found = []
    for process in psutil.process_iter(["pid", "exe", "create_time"]):
        try:
            if process.info["exe"] and Path(process.info["exe"]).resolve() == expected:
                found.append((process, process.info["create_time"]))
        except psutil.NoSuchProcess:
            pass
        except psutil.AccessDenied:
            # Unrelated protected system processes are outside our scope.
            continue
    stopped = []
    for process, created in found:
        try:
            if process.create_time() != created or Path(process.exe()).resolve() != expected:
                raise RuntimeError("Installed companion identity changed; termination refused.")
            # Explorer windows in a different logon are unavailable to the
            # installer. WM_CLOSE in the same logon opens Exit's UAC prompt.
            process.terminate()
            stopped.append(process)
        except psutil.NoSuchProcess:
            continue
    _, active = psutil.wait_procs(stopped, timeout=timeout)
    if active:
        raise TimeoutError("An installed companion did not exit before the replacement deadline.")
    return bool(found)


def stop_browser_hosts(root):
    """Stop only the retired OpenGuard native host during replacement/removal."""
    require_admin()
    import psutil
    expected = (root / "OpenGuardKidsBrowser.exe").resolve()
    for process in psutil.process_iter(["exe", "create_time"]):
        try:
            if not process.info["exe"] or Path(process.info["exe"]).resolve() != expected:
                continue
            if process.create_time() != process.info["create_time"] or Path(process.exe()).resolve() != expected:
                raise RuntimeError("Browser host identity changed; termination refused.")
            process.terminate()
            process.wait(timeout=5)
        except psutil.NoSuchProcess:
            continue


def legacy_browser_host_value():
    """Read the default value of the exact registration used by the old installer."""
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, LEGACY_BROWSER_HOST_KEY,
                            access=winreg.KEY_QUERY_VALUE | winreg.KEY_WOW64_64KEY) as key:
            return winreg.QueryValueEx(key, "")[0]
    except FileNotFoundError:
        return None


def retire_browser_host_registration(root):
    """Remove only the registration pointing to this installation's manifest."""
    require_admin()
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, LEGACY_BROWSER_HOST_KEY,
                            access=winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE | winreg.KEY_WOW64_64KEY) as key:
            value, _ = winreg.QueryValueEx(key, "")
            if isinstance(value, str) and Path(value) == root / "native-host.json":
                winreg.DeleteValue(key, "")
    except FileNotFoundError:
        pass


def restore_browser_host_registration(root):
    """Restore a previous owned registration only when the value is still empty."""
    require_admin()
    import winreg
    if legacy_browser_host_value() is None:
        with winreg.CreateKeyEx(winreg.HKEY_LOCAL_MACHINE, LEGACY_BROWSER_HOST_KEY,
                                access=winreg.KEY_SET_VALUE | winreg.KEY_WOW64_64KEY) as key:
            winreg.SetValueEx(key, "", 0, winreg.REG_SZ, str(root / "native-host.json"))


def set_tray_task_enabled(enabled):
    import pythoncom
    import pywintypes
    import win32com.client
    pythoncom.CoInitialize()
    try:
        scheduler = win32com.client.Dispatch("Schedule.Service")
        scheduler.Connect()
        try:
            task = scheduler.GetFolder("\\").GetTask(TASK)
        except pywintypes.com_error as error:
            if missing_task_error(error):
                return False
            raise
        previous = bool(task.Enabled)
        task.Enabled = bool(enabled)
        return previous
    finally:
        pythoncom.CoUninitialize()


def register_service(installation_root=None):
    require_admin()
    root = canonical_installation_root(installation_root)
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
        description="Service-owned protection for the enrolled Windows session, independent of Tray.",
        delayedstart=True,
    )
    subprocess.run(["sc.exe", "failure", SERVICE, "reset=", "86400", "actions=", "restart/1000/restart/10000/restart/30000"], check=True, capture_output=True)


def permit_child_start(sid: str):
    """The enrolled Standard User may query but cannot start or stop the Service."""
    require_admin()
    import win32service
    import win32security
    import win32con
    descriptor = win32security.ConvertStringSecurityDescriptorToSecurityDescriptor(
        f"D:(A;;GA;;;SY)(A;;GA;;;BA)(A;;LC;;;{sid})", 1,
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


def tray_task_arguments(root, ipc_name):
    return subprocess.list2cmdline(["tray", "--autostart", "--ipc-name", ipc_name,
                                    "--frontend-dir", str(root / "frontend")])


def tray_task(sid: str, *, remove=False, launch=False, installation_root=None, allow_pending_logon=False,
              ipc_name="OpenGuardKids"):
    import pythoncom
    pythoncom.CoInitialize()
    try:
        return _tray_task(sid, remove=remove, launch=launch, installation_root=installation_root,
                          allow_pending_logon=allow_pending_logon, ipc_name=ipc_name)
    finally:
        pythoncom.CoUninitialize()


def _tray_task(sid: str, *, remove=False, launch=False, installation_root=None, allow_pending_logon=False,
               ipc_name="OpenGuardKids"):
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
            if not missing_task_error(error):
                raise
        return
    root = canonical_installation_root(installation_root)
    task = scheduler.NewTask(0)
    task.RegistrationInfo.Description = "Visible OpenGuard Kids companion in the enrolled child's standard-user desktop."
    task.Principal.UserId = sid
    task.Principal.LogonType = 3
    task.Principal.RunLevel = 0
    trigger = task.Triggers.Create(9)
    trigger.UserId = sid
    action = task.Actions.Create(0)
    action.Path = str(root / "OpenGuardKids.exe")
    action.Arguments = tray_task_arguments(root, ipc_name)
    action.WorkingDirectory = str(root)
    task.Settings.StartWhenAvailable = True
    task.Settings.DisallowStartIfOnBatteries = False
    task.Settings.StopIfGoingOnBatteries = False
    task.Settings.ExecutionTimeLimit = "PT0S"
    task.Settings.MultipleInstances = 2
    registered = folder.RegisterTaskDefinition(TASK, task, 6, sid, None, 3)
    if launch:
        try:
            registered.Run("")
        except pywintypes.com_error as error:
            if allow_pending_logon and 0x80041320 in com_error_codes(error):
                return {"launch_requested": False, "pending_standard_user_logon": True}
            raise
    return {"launch_requested": bool(launch), "pending_standard_user_logon": False}


def prepare_install():
    require_admin()
    protected_installation()
    directory = safe_data_dir()
    secure_directory(directory)
    register_service()
    from .upgrade import await_service_ready
    import win32service
    config_path = directory / "config.json"
    paired = config_path.is_file()
    ipc_name = Config.read(config_path).ipc_name if paired else "OpenGuardKids"
    adapters = DNSAdapters(directory / "dns-adapters.json")
    conflicts = installation_phase("dns-rearm", adapters.installation_conflicts)
    with CacheGuard(directory) as cache:
        prior_pause = cache.get("admin_protection")
        if isinstance(prior_pause, dict) and prior_pause.get("paused") is True:
            cache.set("admin_protection", {**prior_pause, "paused": False})
    try:
        if conflicts:
            # A reinstall can inherit protection holds without an upgrade
            # journal. Verify original DNS before authorizing any new claim.
            installation_phase("service-stop", set_service_start_type, win32service.SERVICE_DISABLED)
            installation_phase("service-stop", stop_service)
            restored = installation_phase("dns-restore", adapters.restore, verify_unmanaged_loopback=True)
            if not restored.get("safe_to_remove_agent"):
                raise InstallationError("dns-restore", RuntimeError("DNS safety could not be confirmed."))
            conflicts = installation_phase("dns-rearm", adapters.installation_conflicts)
            installation_phase("dns-rearm", adapters.rearm_for_installation)
        installation_phase("service-start", set_service_start_type, win32service.SERVICE_AUTO_START)
        installation_phase("service-start", start_service)
        status = installation_phase("service-ready", await_service_ready, ipc_name, paired=paired, verify_dns=True)
    except InstallationError:
        # The first install has no upgrade journal. Stop its own listener and
        # verify the adapter backup before telling Setup to stop.
        installation_phase("service-stop", set_service_start_type, win32service.SERVICE_DISABLED)
        installation_phase("service-stop", stop_service)
        restored = installation_phase("dns-restore", adapters.restore, verify_unmanaged_loopback=True)
        if not restored.get("safe_to_remove_agent"):
            raise InstallationError("dns-restore", RuntimeError("DNS safety could not be confirmed."))
        if conflicts:
            installation_phase("dns-restore", adapters.restore_installation_conflicts, conflicts)
        if isinstance(prior_pause, dict) and prior_pause.get("paused") is True:
            with CacheGuard(directory) as cache:
                cache.set("admin_protection", prior_pause)
        raise
    return {"paired": paired, "service_running": True, "dns_system_verified": True,
            "dns_state": status["dns"]["state"]}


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
    if launch:
        start_service()
        # The already running pre-enrollment proxy adopts the new config atomically.
        from .upgrade import await_service_ready
        await_service_ready(config.ipc_name)
    tray_task(config.child_sid, launch=launch, ipc_name=config.ipc_name)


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
    installation_phase("service-owner", validate_service_owner, root)
    installation_phase("service-stop", set_service_start_type, 4)  # SERVICE_DISABLED during removal/repair
    installation_phase("tray-stop", set_tray_task_enabled, False)
    installation_phase("service-stop", stop_service)
    installation_phase("tray-stop", stop_installed_trays, root)
    installation_phase("tray-stop", stop_browser_hosts, root)
    dns_result = installation_phase("dns-restore", DNSAdapters(directory / "dns-adapters.json").restore, verify_unmanaged_loopback=True)
    if not isinstance(dns_result, dict) or not dns_result.get("safe_to_remove_agent"):
        raise InstallationError("dns-restore", RuntimeError("DNS removal safety was not verified."))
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
    installation_phase("task-remove", tray_task, "", remove=True)
    if service_exists():
        import win32serviceutil
        installation_phase("service-remove", win32serviceutil.RemoveService, SERVICE)
    installation_phase("credentials-remove", clear_child_sid)
    from .upgrade import backup_directory, remove_backup
    backup = backup_directory()
    if backup.exists():
        installation_phase("credentials-remove", remove_backup, backup)
    # Sensitive files are deleted only after service stop and successful rollback.
    for name in ("config.json", "cache-key.dpapi", "cache.sqlite3", "cache.sqlite3-wal", "cache.sqlite3-shm", "agent.log", "agent.log.1", "agent.log.2", "service-bootstrap.log", "service-bootstrap.previous.log", "dns-restore-result.json", "dns-restore-error.json", "installer-status.json", "upgrade-dns-pending.json", "upgrade-dns-pending.pending", "machine-dns.json", "machine-dns.pending", "dns-adapter-conflicts.json"):
        installation_phase("credentials-remove", (directory / name).unlink, missing_ok=True)
    try:
        directory.rmdir()
    except OSError:
        pass  # Unknown files are intentionally preserved.
    return {"dns_restoration": dns_result, "local_credentials_removed": True, "remote_auth_session_revoked": remote_session_revoked}
