"""Windows integration. Privileged actions are called only by explicit run/install commands."""

from pathlib import Path
import ctypes
from ctypes import wintypes
import hashlib
import ipaddress
import json
import os
import socket
import subprocess
import sys
import threading
import uuid

import psutil


def require_windows():
    if sys.platform != "win32":
        raise RuntimeError("This operation requires Windows 10 or 11.")


def require_administrator():
    require_windows()
    if not ctypes.windll.shell32.IsUserAnAdmin():
        raise PermissionError("Administrator permission is required for DNS configuration.")


def current_sid() -> str:
    require_windows()
    import win32api
    import win32security
    token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32security.TOKEN_QUERY)
    try:
        return win32security.ConvertSidToStringSid(win32security.GetTokenInformation(token, win32security.TokenUser)[0])
    finally:
        token.Close()


def secure_directory(path: Path):
    """Explicit setup operation: only LocalSystem and Administrators may modify data."""
    require_administrator()
    import win32security
    path.mkdir(parents=True, exist_ok=True)
    if path.lstat().st_file_attributes & 0x400:
        raise PermissionError("Agent data directory may not be a reparse point.")
    owner = win32security.ConvertStringSidToSid("S-1-5-32-544")
    def protect(target):
        inherit = "OICI" if target.is_dir() else ""
        descriptor = win32security.ConvertStringSecurityDescriptorToSecurityDescriptor(
            f"D:P(A;{inherit};FA;;;SY)(A;{inherit};FA;;;BA)", 1,
        )
        # Replacing the DACL also removes old explicit user ACEs; merely adding
        # SYSTEM/Admin ACEs would leave pre-existing token/key files readable.
        win32security.SetNamedSecurityInfo(
            str(target), win32security.SE_FILE_OBJECT,
            win32security.DACL_SECURITY_INFORMATION | win32security.PROTECTED_DACL_SECURITY_INFORMATION | win32security.OWNER_SECURITY_INFORMATION,
            owner, None, descriptor.GetSecurityDescriptorDacl(), None,
        )
    # Lock each parent before examining descendants so another local user cannot
    # replace a checked child path with a link while setup is traversing it.
    protect(path)
    pending = [path]
    while pending:
        directory = pending.pop()
        for child in directory.iterdir():
            info = child.lstat()
            if info.st_file_attributes & 0x400 or (child.is_file() and info.st_nlink > 1):
                raise PermissionError("Agent data may not contain reparse points or hard links.")
            protect(child)
            if child.is_dir():
                pending.append(child)


def load_cache_key(path: Path, create: bool = False) -> bytes:
    require_windows()
    import win32crypt
    if path.exists():
        return win32crypt.CryptUnprotectData(path.read_bytes(), None, None, None, 0)[1]
    if not create:
        raise RuntimeError("Run explicit agent initialization before starting the service.")
    key = os.urandom(32)
    # Machine DPAPI scope is protected further by the directory's SYSTEM/Admin ACL.
    protected = win32crypt.CryptProtectData(key, "OpenGuard Kids local cache", None, None, None, 0x4)
    temporary = path.with_suffix(".tmp")
    temporary.write_bytes(protected)
    temporary.replace(path)
    return key


def machine_fingerprint() -> str:
    require_windows()
    import winreg
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography") as key:
        machine_id = winreg.QueryValueEx(key, "MachineGuid")[0]
    return hashlib.sha256(("OpenGuardKids:" + machine_id).encode("utf-8")).hexdigest()


def idle_seconds() -> float:
    """Session-local idle time. Call this in Tray, never from the SYSTEM service."""
    require_windows()
    class LastInputInfo(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]
    value = LastInputInfo()
    value.cbSize = ctypes.sizeof(value)
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(value)):
        raise ctypes.WinError()
    ctypes.windll.kernel32.GetTickCount64.restype = ctypes.c_ulonglong
    now32 = ctypes.windll.kernel32.GetTickCount64() & 0xFFFFFFFF
    return ((now32 - value.dwTime) & 0xFFFFFFFF) / 1000


def session_locked() -> bool:
    require_windows()
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.OpenInputDesktop.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    user32.OpenInputDesktop.restype = wintypes.HANDLE
    user32.GetUserObjectInformationW.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    user32.CloseDesktop.argtypes = [wintypes.HANDLE]
    desktop = user32.OpenInputDesktop(0, False, 1)
    if not desktop:
        return True
    try:
        name = ctypes.create_unicode_buffer(256)
        needed = wintypes.DWORD()
        if not user32.GetUserObjectInformationW(desktop, 2, name, ctypes.sizeof(name), ctypes.byref(needed)):
            return True
        return name.value.lower() != "default"
    finally:
        user32.CloseDesktop(desktop)


def lock_workstation():
    require_windows()
    if not ctypes.windll.user32.LockWorkStation():
        raise ctypes.WinError()


def foreground_pid() -> int:
    require_windows()
    pid = wintypes.DWORD()
    hwnd = ctypes.windll.user32.GetForegroundWindow()
    ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def process_identity(pid: int) -> tuple[str, bool]:
    require_windows()
    import pywintypes
    import win32api
    import win32con
    import win32security
    try:
        handle = win32api.OpenProcess(win32con.PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    except pywintypes.error as error:
        raise PermissionError("Cannot inspect process identity.") from error
    try:
        token = win32security.OpenProcessToken(handle, win32security.TOKEN_QUERY)
        try:
            sid = win32security.ConvertSidToStringSid(win32security.GetTokenInformation(token, win32security.TokenUser)[0])
            groups = win32security.GetTokenInformation(token, win32security.TokenGroups)
            admin = any(win32security.ConvertSidToStringSid(group) == "S-1-5-32-544" for group, _ in groups)
            return sid, admin
        finally:
            token.Close()
    except pywintypes.error as error:
        raise PermissionError("Cannot inspect process identity.") from error
    finally:
        handle.Close()


def validate_companion_process(pid: int, child_sid: str, expected_executable: Path | None = None) -> bool:
    """Trust the installed companion image, not a PID supplied by a pipe caller.

    A writable development Python process is deliberately not a production Tray
    identity. The GUI binary must be installed under protected Program Files.
    """
    if type(pid) is not int or pid <= 0:
        return False
    try:
        from .config import known_folder
        if process_identity(pid) != (child_sid, False):
            return False
        expected = Path(expected_executable or Path(sys.executable).with_name("OpenGuardKids.exe")).resolve()
        allowed_roots = [known_folder(38).resolve(), known_folder(42).resolve()]
        if expected.name.lower() != "openguardkids.exe" or not any(expected.is_relative_to(root) for root in allowed_roots):
            return False
        process = psutil.Process(pid)
        image = Path(process.exe()).resolve()
        arguments = process.cmdline()
        return os.path.normcase(str(image)) == os.path.normcase(str(expected)) and len(arguments) > 1 and arguments[1].lower() == "tray"
    except (OSError, ValueError, psutil.Error):
        return False


def loopback_client_sid(client_port: int, server_port: int) -> str | None:
    """Resolve a local TCP peer using the kernel owner-PID table, not HTTP data.

    psutil's Windows tcp4 implementation reads GetExtendedTcpTable with owner
    PIDs. We match the client-side tuple and then inspect that process token.
    An unavailable/closed tuple or inaccessible token is rejected by the caller.
    """
    require_windows()
    if type(client_port) is not int or type(server_port) is not int or not (1 <= client_port <= 65535 and 1 <= server_port <= 65535):
        return None
    try:
        for connection in psutil.net_connections(kind="tcp4"):
            if not connection.pid or not connection.raddr:
                continue
            if connection.laddr.ip != "127.0.0.1" or connection.raddr.ip != "127.0.0.1":
                continue
            if connection.laddr.port == client_port and connection.raddr.port == server_port:
                return process_identity(connection.pid)[0]
    except (OSError, psutil.Error):
        return None
    return None


# These Windows shell/security/session processes are never application targets,
# even if a parent accidentally enters their executable hash in a policy.
ESSENTIAL_PROCESSES = frozenset({
    "system", "registry", "smss.exe", "csrss.exe", "wininit.exe", "winlogon.exe",
    "services.exe", "lsass.exe", "lsaiso.exe", "svchost.exe", "fontdrvhost.exe",
    "dwm.exe", "explorer.exe", "sihost.exe", "taskhostw.exe", "ctfmon.exe",
    "conhost.exe", "runtimebroker.exe", "shellexperiencehost.exe", "startmenuexperiencehost.exe",
    "securityhealthservice.exe", "securityhealthsystray.exe", "msmpeng.exe",
    "openguardkids.exe", "openguardkidsadmin.exe", "openguardkidsservice.exe",
})


class ExecutableHashes:
    def __init__(self):
        self.values: dict[tuple, str] = {}

    def digest(self, path: str) -> str:
        before = os.stat(path)
        key = (os.path.normcase(path), before.st_size, before.st_mtime_ns)
        if key in self.values:
            return self.values[key]
        digest = hashlib.sha256()
        with open(path, "rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        after = os.stat(path)
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise OSError("Executable changed while being identified.")
        if len(self.values) >= 2048:
            self.values.clear()
        self.values[key] = digest.hexdigest()
        return self.values[key]


class ProcessMonitor:
    """Only controls non-admin processes owned by the explicitly enrolled child SID."""
    def __init__(self, child_sid: str):
        self.child_sid = child_sid
        self.hashes = ExecutableHashes()
        self.running: dict[int, dict] = {}

    def sample(self, app_rules: list[dict], foreground: int, active_seconds: float, block):
        found = {}
        stopped = []
        started = []
        for process in psutil.process_iter(["pid", "name", "exe", "create_time"]):
            try:
                if process.pid == os.getpid() or process.pid < 8 or not process.info["exe"] or (process.info["name"] or "").lower() in ESSENTIAL_PROCESSES:
                    continue
                sid, admin = process_identity(process.pid)
                if sid != self.child_sid or admin:
                    continue
                digest = self.hashes.digest(process.info["exe"])
                matches = [
                    app for app in app_rules
                    if (app.get("sha256") and app["sha256"].lower() == digest)
                    or (not app.get("sha256") and app.get("processName", app["name"]).lower() == process.info["name"].lower())
                ]
                rule = next((app for app in matches if not app["allowed"]), matches[0] if matches else None)
                if not rule:
                    # Collect only executable basename and active duration for the
                    # report. Unconfigured applications remain allowed.
                    rule = {"id": "observed:" + digest, "name": process.info["name"], "allowed": True,
                            "limitMinutes": 1440, "scheduleEnabled": False,
                            "schedule": {"start": "00:00", "end": "23:59"}}
                previous = self.running.get(process.pid)
                if previous and previous["created"] != process.info["create_time"]:
                    stopped.append(previous)
                    previous = None
                entry = previous or {
                    "name": rule["name"], "created": process.info["create_time"],
                    "seconds": 0.0, "rule": rule,
                }
                if not previous:
                    started.append(entry)
                if process.pid == foreground:
                    entry["seconds"] += active_seconds
                if block(rule, entry):
                    # Recheck process identity and lifetime just before terminating to
                    # avoid PID reuse or controlling another user's process.
                    if process.create_time() != entry["created"] or process_identity(process.pid) != (self.child_sid, False):
                        continue
                    process.terminate()
                found[process.pid] = entry
            except (psutil.Error, OSError, PermissionError):
                continue
        stopped.extend(entry for pid, entry in self.running.items() if pid not in found)
        self.running = found
        return started, stopped


class DNSAdapters:
    """Snapshot and rollback of only adapters explicitly selected by an administrator."""
    def __init__(self, snapshot: Path):
        self.snapshot = snapshot
        self._lock = threading.Lock()

    @staticmethod
    def _powershell(script: str, *arguments: str) -> str:
        try:
            result = subprocess.run([
                "powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script, *arguments,
            ], check=True, capture_output=True, text=True, encoding="utf-8")
        except subprocess.CalledProcessError as error:
            raise OSError("Windows DNS command failed; saved configuration was retained for recovery.") from error
        return result.stdout.strip()

    @staticmethod
    def check_proxy_listener(port: int = 53):
        """Require a responding proxy on every loopback transport we configure.

        This never changes an adapter. Binding the production proxy itself is an
        exclusive socket operation, so a pre-existing port53 listener stops the
        runtime before an administrator can redirect the selected adapter.
        """
        from dnslib import DNSRecord, RCODE
        for address in ("127.0.0.1", "::1"):
            for tcp in (False, True):
                query = DNSRecord.question("ogk-proxy-health.invalid")
                raw = query.send(address, port, tcp=tcp, timeout=2, ipv6=":" in address)
                answer = DNSRecord.parse(raw)
                if not answer.header.qr or answer.header.id != query.header.id or answer.q != query.q or answer.header.rcode not in (RCODE.NOERROR, RCODE.REFUSED, RCODE.NXDOMAIN):
                    raise RuntimeError("The local DNS proxy is not responding safely; DNS was not changed.")

    def enable(self, interface_indexes: list[int]):
        require_administrator()
        if not interface_indexes or any(type(index) is not int or index <= 0 for index in interface_indexes):
            raise ValueError("Explicit positive adapter indexes are required.")
        with self._lock:
            if self.snapshot.exists():
                raise RuntimeError("An unrestored DNS snapshot already exists.")
            self.check_proxy_listener()
            adapters = []
            for index in sorted(set(interface_indexes)):
                raw = self._powershell(
                    f"$ErrorActionPreference='Stop'; $a=Get-NetAdapter -InterfaceIndex {index}; "
                    "if ($a.Status -ne 'Up' -or -not $a.HardwareInterface -or $a.InterfaceDescription -match 'Loopback|Tunnel') { throw 'Choose an active physical Ethernet or Wi-Fi adapter explicitly.' }; "
                    f"Get-DnsClientServerAddress -InterfaceIndex {index} | ForEach-Object {{ "
                    "$family=if ($_.AddressFamily -eq 2) {'Tcpip'} else {'Tcpip6'}; "
                    "$key='Registry::HKEY_LOCAL_MACHINE\\SYSTEM\\CurrentControlSet\\Services\\'+$family+'\\Parameters\\Interfaces\\'+([guid]$a.InterfaceGuid).ToString('B'); "
                    "$configured=(Get-ItemProperty -LiteralPath $key -Name NameServer -ErrorAction SilentlyContinue).NameServer; "
                    "[pscustomobject]@{InterfaceIndex=$_.InterfaceIndex;InterfaceGuid=([guid]$a.InterfaceGuid).ToString('D');AddressFamily=$_.AddressFamily;ServerAddresses=$_.ServerAddresses;Static=[bool]($configured -and $configured.Length)} "
                    "} | ConvertTo-Json -Compress"
                )
                values = json.loads(raw)
                adapters.extend(values if isinstance(values, list) else [values])
            self._validate_snapshot(adapters)
            # The saved state is durable before the first adapter is changed.
            pending = self.snapshot.with_suffix(self.snapshot.suffix + ".pending")
            with pending.open("x", encoding="utf-8") as stream:
                json.dump(adapters, stream, indent=2)
                stream.flush()
                os.fsync(stream.fileno())
            pending.replace(self.snapshot)
            try:
                for index in sorted(set(interface_indexes)):
                    self._powershell(
                        f"$ErrorActionPreference='Stop'; Get-DnsClientServerAddress -InterfaceIndex {index} -AddressFamily IPv4 | Set-DnsClientServerAddress -ServerAddresses @('127.0.0.1'); "
                        f"Get-DnsClientServerAddress -InterfaceIndex {index} -AddressFamily IPv6 | Set-DnsClientServerAddress -ServerAddresses @('::1'); Clear-DnsClientCache"
                    )
            except BaseException:
                self._restore()
                raise

    @staticmethod
    def _validate_snapshot(values):
        if not isinstance(values, list) or not values:
            raise ValueError("No adapter DNS configuration was returned.")
        for adapter in values:
            if not isinstance(adapter, dict) or type(adapter.get("InterfaceIndex")) is not int or adapter["InterfaceIndex"] <= 0 or adapter.get("AddressFamily") not in (2, 23) or type(adapter.get("Static")) is not bool:
                raise ValueError("Invalid DNS snapshot.")
            try:
                uuid.UUID(adapter["InterfaceGuid"])
            except (KeyError, ValueError, TypeError, AttributeError) as error:
                # An index can be reused after adapter removal. Never restore an
                # old snapshot onto a different device just because it has that index.
                raise ValueError("DNS snapshot lacks a valid adapter identity; manual recovery is required.") from error
            servers = adapter.get("ServerAddresses")
            if not isinstance(servers, list):
                raise ValueError("Invalid DNS server list.")
            for value in servers:
                if not isinstance(value, str):
                    raise ValueError("Invalid DNS server address.")
                address = ipaddress.ip_address(value)
                if (adapter["AddressFamily"] == 2) != (address.version == 4):
                    raise ValueError("DNS server address family does not match its adapter binding.")

    def _restore(self):
        if not self.snapshot.exists():
            return
        values = json.loads(self.snapshot.read_text(encoding="utf-8"))
        self._validate_snapshot(values)
        for adapter in values:
            identity = str(uuid.UUID(adapter["InterfaceGuid"]))
            index = int(self._powershell(
                "$ErrorActionPreference='Stop'; $matches=@(Get-NetAdapter -IncludeHidden | "
                f"Where-Object {{ ([guid]$_.InterfaceGuid).ToString('D') -eq '{identity}' }}); "
                "if ($matches.Count -ne 1) { throw 'The saved DNS adapter is unavailable; snapshot retained.' }; $matches[0].InterfaceIndex"
            ))
            if index <= 0:
                raise ValueError("Invalid DNS adapter identity.")
            family = "IPv4" if adapter["AddressFamily"] == 2 else "IPv6"
            servers = adapter["ServerAddresses"]
            if adapter["Static"] and servers:
                literal = ",".join("'" + value + "'" for value in servers)
                self._powershell(
                    f"$ErrorActionPreference='Stop'; Get-DnsClientServerAddress -InterfaceIndex {index} -AddressFamily {family} | Set-DnsClientServerAddress -ServerAddresses @({literal}); Clear-DnsClientCache"
                )
            else:
                self._powershell(
                    f"$ErrorActionPreference='Stop'; Get-DnsClientServerAddress -InterfaceIndex {index} -AddressFamily {family} | Set-DnsClientServerAddress -ResetServerAddresses; Clear-DnsClientCache"
                )
        self.snapshot.unlink()

    def restore(self):
        require_administrator()
        with self._lock:
            self._restore()


def flush_dns():
    require_windows()
    if not ctypes.windll.dnsapi.DnsFlushResolverCache():
        raise ctypes.WinError()
