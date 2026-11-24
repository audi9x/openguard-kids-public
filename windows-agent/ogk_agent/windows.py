"""Windows integration. Privileged actions are called only by explicit run/install commands."""

from pathlib import Path
import ctypes
from ctypes import wintypes
from datetime import datetime, timezone
import hashlib
import ipaddress
import json
import os
import socket
import subprocess
import sys
import threading
import time
import unicodedata
import uuid

import psutil


def require_windows():
    if sys.platform != "win32":
        raise RuntimeError("This operation requires Windows 10 or 11.")


def require_administrator():
    require_windows()
    if not ctypes.windll.shell32.IsUserAnAdmin():
        raise PermissionError("Administrator permission is required for DNS configuration.")


def browser_doh_risk():
    """Read device policy hints, without treating them as a browser network test."""
    try:
        import winreg
    except ImportError:
        return dict.fromkeys(("chrome", "edge", "coccoc", "firefox"), "unverified")

    def value(path, key):
        # Native and 32-bit browser policy views can differ. The result says
        # only whether every observed device policy agrees, not profile state.
        found = set()
        for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            try:
                access = winreg.KEY_QUERY_VALUE | view
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path, 0, access) as handle:
                    setting, kind = winreg.QueryValueEx(handle, key)
                if kind in (winreg.REG_SZ, winreg.REG_DWORD):
                    found.add(setting)
            except OSError:
                continue
        return next(iter(found)) if len(found) == 1 else None

    known = {"off": "policy_off", "automatic": "possible", "secure": "possible"}
    chrome = value(r"SOFTWARE\Policies\Google\Chrome", "DnsOverHttpsMode")
    edge = value(r"SOFTWARE\Policies\Microsoft\Edge", "DnsOverHttpsMode")
    firefox = value(r"SOFTWARE\Policies\Mozilla\Firefox\DNSOverHTTPS", "Enabled")
    return {"chrome": known.get(chrome, "unverified"), "edge": known.get(edge, "unverified"),
            "coccoc": "unverified", "firefox": {0: "policy_off", 1: "possible"}.get(firefox, "unverified")}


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
    """Session-local idle time. Call only in the session worker, not session zero."""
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
    # LockWorkStation affects the interactive desktop, not merely the caller's
    # token. RunAs can give a secondary child identity access to a parent's
    # desktop, so a token/SID check alone is insufficient.
    if not interactive_session_matches(os.getpid(), current_sid()):
        raise PermissionError("Workstation locking requires the primary interactive session owner.")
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


def process_is_elevated(pid: int) -> bool:
    """Token elevation is separate from Administrators group membership.

    A normal filtered-token Administrator may view UI, while group membership
    continues to disqualify that account from child policy enforcement.
    """
    require_windows()
    import win32api
    import win32con
    import win32security
    handle = win32api.OpenProcess(win32con.PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    try:
        token = win32security.OpenProcessToken(handle, win32security.TOKEN_QUERY)
        try:
            return bool(win32security.GetTokenInformation(token, win32security.TokenElevation))
        finally:
            token.Close()
    finally:
        handle.Close()


def primary_session_sid(pid: int) -> str | None:
    """Read the active WTS session owner, never a RunAs process token's user.

    Secondary-logon processes share another user's session/desktop. Windows
    reports that primary logon through WTS; disconnected/session-zero or
    unavailable identity is deliberately not an enforcement target.
    """
    if type(pid) is not int or pid <= 0:
        return None
    try:
        require_windows()
        import pywintypes
        import win32security
        import win32ts
        session = win32ts.ProcessIdToSessionId(pid)
        if session <= 0 or win32ts.WTSQuerySessionInformation(0, session, win32ts.WTSConnectState) != win32ts.WTSActive:
            return None
        user = win32ts.WTSQuerySessionInformation(0, session, win32ts.WTSUserName)
        domain = win32ts.WTSQuerySessionInformation(0, session, win32ts.WTSDomainName)
        if not user or not domain:
            return None
        sid, _, _ = win32security.LookupAccountName(None, domain + "\\" + user)
        return win32security.ConvertSidToStringSid(sid)
    except (OSError, RuntimeError, ValueError):
        return None
    except pywintypes.error:
        return None


def interactive_session_matches(pid: int, expected_sid: str) -> bool:
    return bool(expected_sid and primary_session_sid(pid) == expected_sid)


def process_session_matches(pid: int, session_id: int) -> bool:
    import pywintypes
    import win32ts
    try:
        return win32ts.ProcessIdToSessionId(pid) == session_id
    except pywintypes.error:
        return False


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
        if not interactive_session_matches(pid, child_sid):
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


def validate_exit_target(pid: int, created: float) -> bool:
    """Bind an elevated Exit approval to the same protected GUI process lifetime."""
    try:
        from .installation import protected_installation
        if type(pid) is not int or pid <= 0 or type(created) not in (int, float):
            return False
        process = psutil.Process(pid)
        sid, _ = process_identity(pid)
        return (process.create_time() == created and interactive_session_matches(pid, sid)
                and not process_is_elevated(pid)
                and Path(process.exe()).resolve() == (protected_installation() / "OpenGuardKids.exe").resolve())
    except (OSError, RuntimeError, ValueError, psutil.Error):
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


def reported_executable_name(name: str, path: str) -> str:
    # browser.exe is shared by multiple products. Use version metadata for this
    # display-only alias and keep the executable basename for rule matching.
    if name.lower() != "browser.exe":
        return name
    import pywintypes
    import win32api

    try:
        translations = win32api.GetFileVersionInfo(path, r"\VarFileInfo\Translation")
    except pywintypes.error:
        return name
    for language, codepage in translations:
        try:
            product = win32api.GetFileVersionInfo(path, rf"\StringFileInfo\{language:04x}{codepage:04x}\ProductName")
        except pywintypes.error:
            continue
        if not isinstance(product, str):
            continue
        normalized = "".join(character for character in unicodedata.normalize("NFKD", product.lower())
                             if character.isascii() and character.isalnum())
        if normalized in {"coccoc", "coccocbrowser"}:
            return "Cốc Cốc"
    return name


class ProcessMonitor:
    """Only controls non-admin processes owned by the explicitly enrolled child SID."""
    def __init__(self, child_sid: str):
        self.child_sid = child_sid
        self.hashes = ExecutableHashes()
        self.running: dict[int, dict] = {}

    def sample(self, app_rules: list[dict], foreground: int, active_seconds: float, block, *, session_id=None):
        match_hashes = any(app.get("sha256") for app in app_rules)
        found = {}
        stopped = []
        started = []
        for process in psutil.process_iter(["pid", "name", "exe", "create_time"]):
            try:
                if process.pid == os.getpid() or process.pid < 8 or not process.info["exe"] or (process.info["name"] or "").lower() in ESSENTIAL_PROCESSES:
                    continue
                if session_id is not None and not process_session_matches(process.pid, session_id):
                    continue
                sid, admin = process_identity(process.pid)
                if sid != self.child_sid or admin or (session_id is None and not interactive_session_matches(process.pid, self.child_sid)):
                    continue
                digest = self.hashes.digest(process.info["exe"]) if match_hashes else None
                matches = [
                    app for app in app_rules
                    if (app.get("sha256") and app["sha256"].lower() == digest)
                    or (not app.get("sha256") and app.get("processName", app["name"]).lower() == process.info["name"].lower())
                ]
                rule = next((app for app in matches if not app["allowed"]), matches[0] if matches else None)
                observed = rule is None
                if not rule:
                    # Collect only executable basename and active duration for the
                    # report. Unconfigured applications remain allowed.
                    rule = {"id": "observed:" + (digest or process.info["name"].lower()), "name": process.info["name"], "allowed": True,
                            "limitMinutes": 1440, "scheduleEnabled": False,
                            "schedule": {"start": "00:00", "end": "23:59"}}
                previous = self.running.get(process.pid)
                if previous and previous["created"] != process.info["create_time"]:
                    stopped.append(previous)
                    previous = None
                entry = previous or {
                    "name": reported_executable_name(process.info["name"], process.info["exe"]) if observed else rule["name"],
                    "created": process.info["create_time"],
                    "seconds": 0.0, "rule": rule,
                }
                if not previous:
                    started.append(entry)
                if process.pid == foreground:
                    entry["seconds"] += active_seconds
                if block(rule, entry):
                    # Recheck process identity and lifetime just before terminating to
                    # avoid PID reuse or controlling another user's process.
                    if (process.create_time() != entry["created"] or process_identity(process.pid) != (self.child_sid, False)
                            or not interactive_session_matches(process.pid, self.child_sid)):
                        continue
                    process.terminate()
                found[process.pid] = entry
            except (psutil.Error, OSError, PermissionError):
                continue
        stopped.extend(entry for pid, entry in self.running.items() if pid not in found)
        self.running = found
        return started, stopped


class DNSRestoreError(OSError):
    """A classified failure that keeps the original DNS snapshot available."""
    def __init__(self, code: str, message: str, *, stage: str, adapter_guid: str | None = None):
        super().__init__(message)
        self.code, self.stage, self.adapter_guid = code, stage, adapter_guid


class DNSAdapters:
    """Maintain authorized DNS bindings with a durable, per-family rollback."""
    def __init__(self, snapshot: Path):
        self.snapshot = snapshot
        self.result_path = snapshot.with_name("dns-restore-result.json")
        self.error_path = snapshot.with_name("dns-restore-error.json")
        self.conflict_path = snapshot.with_name("dns-adapter-conflicts.json")
        self._lock = threading.RLock()

    @staticmethod
    def _powershell(script: str, *arguments: str) -> str:
        try:
            result = subprocess.run([
                "powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script, *arguments,
            ], check=True, capture_output=True, text=True, encoding="utf-8", timeout=25)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
            raise OSError("Windows DNS command failed; saved configuration was retained for recovery.") from error
        return result.stdout.strip()

    @staticmethod
    def _write_json(path: Path, value):
        pending = path.with_name(path.name + ".pending")
        with pending.open("w", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        pending.replace(path)

    def _read_adapter(self, index: int, *, require_active_physical=False):
        guard = (
            "if ($a.Status -ne 'Up' -or -not $a.HardwareInterface -or $a.InterfaceDescription -match 'Loopback|Tunnel') { throw 'Choose an active physical Ethernet or Wi-Fi adapter explicitly.' }; "
            if require_active_physical else ""
        )
        raw = self._powershell(
            f"$ErrorActionPreference='Stop'; $a=Get-NetAdapter -InterfaceIndex {index}; " + guard +
            f"Get-DnsClientServerAddress -InterfaceIndex {index} | ForEach-Object {{ "
            "$family=if ($_.AddressFamily -eq 2) {'Tcpip'} else {'Tcpip6'}; "
            "$key='Registry::HKEY_LOCAL_MACHINE\\SYSTEM\\CurrentControlSet\\Services\\'+$family+'\\Parameters\\Interfaces\\'+([guid]$a.InterfaceGuid).ToString('B'); "
            "$properties=Get-ItemProperty -LiteralPath $key -ErrorAction SilentlyContinue; "
            "$configured=$properties.NameServer; "
            "[pscustomobject]@{InterfaceIndex=[int]$_.InterfaceIndex;InterfaceGuid=([guid]$a.InterfaceGuid).ToString('D');AddressFamily=[int]$_.AddressFamily;ServerAddresses=@($_.ServerAddresses);Static=[bool]($configured -and $configured.Length);NameServerRaw=$configured;SourceCaptureVersion=2} "
            "} | ConvertTo-Json -Depth 4 -Compress"
        )
        values = json.loads(raw)
        values = values if isinstance(values, list) else [values]
        self._validate_snapshot(values)
        return values

    def _index_for_guid(self, identity: str) -> int:
        identity = str(uuid.UUID(identity))
        index = int(self._powershell(
            "$ErrorActionPreference='Stop'; $matches=@(Get-NetAdapter -IncludeHidden | "
            f"Where-Object {{ ([guid]$_.InterfaceGuid).ToString('D') -eq '{identity}' }}); "
            "if ($matches.Count -ne 1) { throw 'The saved DNS adapter is unavailable; snapshot retained.' }; $matches[0].InterfaceIndex"
        ))
        if index <= 0:
            raise ValueError("Invalid DNS adapter identity.")
        return index

    def capture_managed_state(self):
        """Read only the exact owned adapter identities for an upgrade resume."""
        if not self.snapshot.exists():
            return []
        values = json.loads(self.snapshot.read_text(encoding="utf-8"))
        self._validate_snapshot(values)
        state = {}
        for row in values:
            state[str(uuid.UUID(row["InterfaceGuid"]))] = {"InterfaceGuid": str(uuid.UUID(row["InterfaceGuid"])), "InterfaceIndex": row["InterfaceIndex"]}
        return list(state.values())

    @staticmethod
    def _binding_key(row):
        return str(uuid.UUID(row["InterfaceGuid"])), row["AddressFamily"]

    @staticmethod
    def _loopback(family):
        return "127.0.0.1" if family == 2 else "::1"

    def _owned(self, row):
        return row["Static"] and row["ServerAddresses"] == [self._loopback(row["AddressFamily"])]

    def _active_bindings(self):
        """Return connected DNS-capable IP interfaces, including alternate routes.

        A stale DNS row for a disconnected adapter or a legacy IPv6 placeholder
        alone cannot carry a query. An eligible route without a stable adapter
        identity is reported to the caller as unmanageable.
        """
        raw = self._powershell(
            "$ErrorActionPreference='Stop'; "
            "$adapters=@{}; Get-NetAdapter -IncludeHidden | ForEach-Object { $adapters[[int]$_.ifIndex]=$_ }; "
            "$connected=@{}; Get-NetIPInterface | Where-Object { $_.ConnectionState -eq 'Connected' -and $_.InterfaceIndex -gt 1 } | "
            "ForEach-Object { $connected[([string]$_.InterfaceIndex+':'+[int]$_.AddressFamily)]=[int]$_.InterfaceMetric }; "
            "$default=@{}; Get-NetRoute | Where-Object { $_.DestinationPrefix -in @('0.0.0.0/0','::/0') } | "
            "ForEach-Object { $key=[string]$_.InterfaceIndex+':'+[int]$_.AddressFamily; $metric=[int]$_.RouteMetric; "
            "if (-not $default.ContainsKey($key) -or $metric -lt $default[$key]) { $default[$key]=$metric } }; "
            "@(Get-DnsClientServerAddress | ForEach-Object { "
            "$idx=[int]$_.InterfaceIndex; $af=[int]$_.AddressFamily; $binding=[string]$idx+':'+$af; "
            "$servers=@($_.ServerAddresses | Where-Object { $_ }); "
            "$usable=@($servers | Where-Object { $_ -notmatch '^fec0:0:0:ffff::[123](%[0-9]+)?$' }); "
            "if ($connected.ContainsKey($binding) -and ($default.ContainsKey($binding) -or $usable.Count)) { "
            "$a=$adapters[$idx]; $guid=$null; $configured=$null; $auto=$false; "
            "if ($null -ne $a -and $a.InterfaceGuid -and $a.Status -eq 'Up') { "
            "$guid=([guid]$a.InterfaceGuid).ToString('D'); $family=if ($af -eq 2) {'Tcpip'} else {'Tcpip6'}; "
            "$auto=[bool]$a.HardwareInterface; "
            "$key='Registry::HKEY_LOCAL_MACHINE\\SYSTEM\\CurrentControlSet\\Services\\'+$family+'\\Parameters\\Interfaces\\'+([guid]$a.InterfaceGuid).ToString('B'); "
            "$configured=(Get-ItemProperty -LiteralPath $key -ErrorAction SilentlyContinue).NameServer }; "
            "$metric=if ($default.ContainsKey($binding)) { $default[$binding]+$connected[$binding] } else { 65536+$connected[$binding] }; "
            "[pscustomobject]@{InterfaceIndex=$idx;InterfaceGuid=$guid;AddressFamily=$af;ServerAddresses=$servers;Static=[bool]($configured -and $configured.Length);NameServerRaw=$configured;SourceCaptureVersion=2;AutoClaimable=$auto;RouteMetric=$metric} "
            "} }) | ConvertTo-Json -Depth 4 -Compress"
        )
        rows = (json.loads(raw) if raw else None) or []
        return rows if isinstance(rows, list) else [rows]

    def _saved_bindings(self):
        if not self.snapshot.exists():
            return {}
        saved = json.loads(self.snapshot.read_text(encoding="utf-8"))
        self._validate_snapshot(saved)
        return {self._binding_key(row): row for row in saved}

    def _conflicts(self):
        if not self.conflict_path.exists():
            return set()
        return self._conflict_keys(json.loads(self.conflict_path.read_text(encoding="utf-8")))

    @staticmethod
    def _conflict_keys(rows):
        if not isinstance(rows, list) or any(not isinstance(row, list) or len(row) != 2 or row[1] not in (2, 23) for row in rows):
            raise ValueError("Invalid DNS ownership conflict journal.")
        return {(str(uuid.UUID(guid)), family) for guid, family in rows}

    def installation_conflicts(self):
        """Capture protection holds before the installer reauthorizes any binding."""
        require_administrator()
        with self._lock:
            return [list(binding) for binding in sorted(self._conflicts())]

    def rearm_for_installation(self):
        """Accept a new DNS baseline only during explicit elevated setup."""
        require_administrator()
        with self._lock:
            conflicts = self._conflicts()
            if not conflicts:
                return
            if self.snapshot.exists():
                raise DNSRestoreError("DNS_SNAPSHOT_PENDING", "Restore the saved DNS before claiming a new binding.", stage="capture")
            eligible = set()
            for row in self._active_bindings():
                if not row or not row.get("InterfaceGuid"):
                    continue
                key = self._binding_key(row)
                if key in conflicts:
                    self._validate_snapshot([row])
                    if self._claimable(row):
                        eligible.add(key)
            if eligible:
                self._write_json(self.conflict_path, sorted(conflicts - eligible))

    def restore_installation_conflicts(self, entries):
        require_administrator()
        with self._lock:
            conflicts = self._conflicts()
            restored = conflicts | self._conflict_keys(entries)
            if restored != conflicts:
                self._write_json(self.conflict_path, sorted(restored))

    def _remember_conflict(self, key, conflicts):
        if key not in conflicts:
            conflicts.add(key)
            self._write_json(self.conflict_path, sorted(conflicts))

    def _route_result(self, active, saved, conflicts):
        if not active:
            return {"state": "unknown", "verified_bindings": 0, "observed_bindings": 0}
        count = 0
        has_conflict = False
        unverified = set()
        for row in active:
            if not row:
                continue
            key = self._binding_key(row) if row.get("InterfaceGuid") else None
            if key in saved and key not in conflicts and self._owned(row):
                count += 1
                continue
            has_conflict |= key in conflicts
            unverified.add("IPv4" if row["AddressFamily"] == 2 else "IPv6")
        return {"state": "configured" if count == len(active) else "bypassed",
                "verified_bindings": count, "observed_bindings": len(active),
                "ownership_conflict": has_conflict, "unverified_families": sorted(unverified)}

    def route_status(self):
        """Measure the Windows DNS route without asserting browser DoH behavior."""
        with self._lock:
            if not self.snapshot.exists():
                return {"state": "not_configured"}
            return self._route_result(self._active_bindings(), self._saved_bindings(), self._conflicts())

    def original_resolvers(self):
        """Use reachable adapter DNS (or its protected original) before any fallback."""
        with self._lock:
            rows = sorted(self._active_bindings(), key=lambda row: row.get("RouteMetric", 65536))
            saved = self._saved_bindings()
            addresses = []
            for row in rows:
                original = saved.get(self._binding_key(row)) if row.get("InterfaceGuid") and self._owned(row) else None
                for value in (original or row).get("ServerAddresses", []):
                    try:
                        address = ipaddress.ip_address(value)
                    except ValueError:
                        continue
                    mapped = address.ipv4_mapped if address.version == 6 else None
                    actual = mapped or address
                    if actual.is_loopback or actual.is_unspecified or actual.is_multicast:
                        continue
                    if address.version == 6 and address in ipaddress.ip_network("fec0:0:0:ffff::/64"):
                        continue  # Windows placeholder, not a reachable DNS resolver.
                    if address.version == 6 and address.is_link_local and address.scope_id is None:
                        address = ipaddress.ip_address(f"{address}%{row['InterfaceIndex']}")
                    addresses.append(str(address))
            return tuple(dict.fromkeys(addresses))

    def _original_or_automatic(self, original, current):
        return original["Static"] == current["Static"] and (
            not current["Static"] or self._unique_addresses(original["ServerAddresses"]) == self._unique_addresses(current["ServerAddresses"])
        ) and not any(self._agent_loopback(value) for value in current["ServerAddresses"])

    @staticmethod
    def _claimable(row):
        return (row.get("AutoClaimable") and (not row["Static"] or bool(row["ServerAddresses"]))
                and not any(ipaddress.ip_address(value).is_loopback for value in row["ServerAddresses"]))

    def _set_binding(self, expected, *, servers=None):
        """Guard the live write by GUID and by the configuration just observed."""
        identity, address_family = self._binding_key(expected)
        index = expected["InterfaceIndex"]
        family, registry = ("IPv4", "Tcpip") if address_family == 2 else ("IPv6", "Tcpip6")
        expected_list = ",".join(f"'{value}'" for value in expected["ServerAddresses"])
        static = "$true" if expected["Static"] else "$false"
        command = "-ResetServerAddresses" if servers is None else "-ServerAddresses @(" + ",".join(f"'{value}'" for value in servers) + ")"
        self._powershell(
            f"$ErrorActionPreference='Stop'; $a=@(Get-NetAdapter -IncludeHidden | Where-Object {{ $_.ifIndex -eq {index} }}); "
            f"if ($a.Count -ne 1 -or ([guid]$a[0].InterfaceGuid).ToString('D') -ne '{identity}') {{ throw 'DNS adapter identity changed.' }}; "
            f"$rows=@(Get-DnsClientServerAddress -InterfaceIndex {index} -AddressFamily {family}); "
            "if ($rows.Count -ne 1) { throw 'DNS binding unavailable.' }; "
            f"$key='Registry::HKEY_LOCAL_MACHINE\\SYSTEM\\CurrentControlSet\\Services\\{registry}\\Parameters\\Interfaces\\'+([guid]$a[0].InterfaceGuid).ToString('B'); "
            "$configured=(Get-ItemProperty -LiteralPath $key -ErrorAction SilentlyContinue).NameServer; "
            f"if ([bool]($configured -and $configured.Length) -ne {static} -or "
            f"(($rows[0].ServerAddresses -join ',') -ne (@({expected_list}) -join ','))) {{ throw 'DNS binding changed externally.' }}; "
            f"$rows[0] | Set-DnsClientServerAddress {command}; Clear-DnsClientCache"
        )

    def reconcile(self, *, port: int = 53):
        """Claim physical adapter DNS bindings, saving DHCP and static originals."""
        require_administrator()
        if port != 53:
            raise ValueError("Windows adapter DNS requires the proxy on port 53.")
        with self._lock:
            active = self._active_bindings()
            saved = self._saved_bindings()
            conflicts = self._conflicts()
            candidates = []
            for row in active:
                if not row or not row.get("InterfaceGuid"):
                    continue
                self._validate_snapshot([row])
                key = self._binding_key(row)
                if key in conflicts:
                    continue
                original = saved.get(key)
                if original is not None and self._owned(row):
                    if not original.get("ManagedVersion") or original.get("Rearm"):
                        saved[key] = {**original, "ManagedVersion": 1, "Rearm": False}
                        self._write_json(self.snapshot, list(saved.values()))
                    continue
                if original is not None:
                    if not original.get("Rearm") or not self._original_or_automatic(original, row):
                        self._remember_conflict(key, conflicts)
                        continue
                # Preserve VPN and foreign local proxies. Eligible physical
                # adapters with static DNS are restorable just like DHCP.
                elif not self._claimable(row):
                    continue
                candidates.append((key, row, original or row))

            if not candidates:
                return self._route_result(active, saved, conflicts)
            self.check_proxy_listener(port)
            # A crash between writing the snapshot and a binding change is safe
            # to retry only while that binding still has its original DNS mode.
            for key, _, original in candidates:
                saved[key] = {**original, "ManagedVersion": 1, "Rearm": True}
            self._write_json(self.snapshot, list(saved.values()))
            try:
                for key, row, _ in candidates:
                    self._set_binding(row, servers=[self._loopback(row["AddressFamily"])])
                    current = self._current_binding(saved[key])
                    if not self._owned(current):
                        raise OSError("Windows did not confirm the loopback DNS binding.")
                    saved[key]["Rearm"] = False
                    self._write_json(self.snapshot, list(saved.values()))
            except (OSError, ValueError):
                self.restore(preserve_ownership=True)
                raise
            return {**self._route_result(self._active_bindings(), saved, conflicts), "bindings_changed": True}

    def resume_managed_state(self, state):
        """Re-enable only previously selected GUIDs after caller verifies Tray."""
        require_administrator()
        if not isinstance(state, list) or not all(isinstance(row, dict) and set(row) == {"InterfaceGuid", "InterfaceIndex"} for row in state):
            raise ValueError("Invalid saved upgrade DNS selection.")
        indexes = [self._index_for_guid(row["InterfaceGuid"]) for row in state]
        if indexes:
            return self.enable(indexes)
        return {"enabled": False, "reason": "No DNS filtering was selected before upgrade."}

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
                adapters.extend(self._read_adapter(index, require_active_physical=True))
            self._validate_snapshot(adapters)
            if any(self._agent_loopback(value) for row in adapters for value in row["ServerAddresses"]):
                raise DNSRestoreError("DNS_ORIGINAL_ALREADY_LOOPBACK", "Original DNS already points to the Agent loopback. The previous recovery snapshot is required; no new snapshot was created.", stage="capture")
            # The saved state is durable before the first adapter is changed.
            self._write_json(self.snapshot, adapters)
            try:
                for index in sorted(set(interface_indexes)):
                    self._powershell(
                        f"$ErrorActionPreference='Stop'; Get-DnsClientServerAddress -InterfaceIndex {index} -AddressFamily IPv4 | Set-DnsClientServerAddress -ServerAddresses @('127.0.0.1'); "
                        f"Get-DnsClientServerAddress -InterfaceIndex {index} -AddressFamily IPv6 | Set-DnsClientServerAddress -ServerAddresses @('::1'); Clear-DnsClientCache"
                    )
            except BaseException:
                self.restore()
                raise
            return {"enabled": True, "adapter_guids": [row["InterfaceGuid"] for row in self.capture_managed_state()], "original_snapshot_preserved": True}

    @staticmethod
    def _validate_snapshot(values):
        if not isinstance(values, list) or not values:
            raise ValueError("No adapter DNS configuration was returned.")
        keys = set()
        for adapter in values:
            if not isinstance(adapter, dict) or type(adapter.get("InterfaceIndex")) is not int or adapter["InterfaceIndex"] <= 0 or adapter.get("AddressFamily") not in (2, 23) or type(adapter.get("Static")) is not bool:
                raise ValueError("Invalid DNS snapshot.")
            try:
                identity = str(uuid.UUID(adapter["InterfaceGuid"]))
            except (KeyError, ValueError, TypeError, AttributeError) as error:
                # An index can be reused after adapter removal. Never restore an
                # old snapshot onto a different device just because it has that index.
                raise ValueError("DNS snapshot lacks a valid adapter identity; manual recovery is required.") from error
            key = identity, adapter["AddressFamily"]
            if key in keys:
                raise ValueError("Duplicate DNS binding in snapshot.")
            keys.add(key)
            servers = adapter.get("ServerAddresses")
            if not isinstance(servers, list):
                raise ValueError("Invalid DNS server list.")
            for value in servers:
                if not isinstance(value, str):
                    raise ValueError("Invalid DNS server address.")
                address = ipaddress.ip_address(value)
                # Windows scopes are numeric interface indexes. Treat an unknown
                # scope as unsafe before any PowerShell argument is interpolated.
                if "%" in value:
                    scope = value.rsplit("%", 1)[-1]
                    if not scope.isascii() or not scope.isdigit():
                        raise ValueError("Invalid DNS interface scope.")
                if (adapter["AddressFamily"] == 2) != (address.version == 4):
                    raise ValueError("DNS server address family does not match its adapter binding.")
            if adapter.get("NameServerRaw") is not None and not isinstance(adapter["NameServerRaw"], (str, list)):
                raise ValueError("Invalid captured DNS source.")

    @staticmethod
    def _agent_loopback(value):
        address = ipaddress.ip_address(value)
        return address == ipaddress.ip_address("127.0.0.1") or address == ipaddress.ip_address("::1")

    @staticmethod
    def _unique_addresses(values):
        return list(dict.fromkeys(str(ipaddress.ip_address(value)) for value in values))

    def _current_binding(self, adapter):
        identity, family = self._binding_key(adapter)
        index = self._index_for_guid(identity)
        actual = next((row for row in self._read_adapter(index) if row["AddressFamily"] == family), None)
        if actual is None or self._binding_key(actual) != (identity, family):
            raise DNSRestoreError("DNS_ADAPTER_IDENTITY_CHANGED", "The saved adapter binding is unavailable; recovery was not marked complete.", stage="verify", adapter_guid=identity)
        return actual

    def _restore_result(self, adapter, actual, *, external_preserved=False):
        identity, family = self._binding_key(adapter)
        servers = adapter["ServerAddresses"]
        source_restored = actual["Static"] == adapter["Static"]
        effective = self._unique_addresses(actual["ServerAddresses"]) == self._unique_addresses(servers)
        raw = actual["ServerAddresses"] == servers
        contains_loopback = any(self._agent_loopback(value) for value in actual["ServerAddresses"])
        if contains_loopback or (not external_preserved and (not source_restored or (adapter["Static"] and not effective))):
            raise DNSRestoreError("DNS_RESTORE_VERIFICATION_FAILED", "Original DNS mode or resolver endpoints could not be verified. Agent files and the saved snapshot must be kept for automatic repair.", stage="verify", adapter_guid=identity)
        return {"adapter_guid": identity, "address_family": family,
                "original_static": adapter["Static"], "restored_static": actual["Static"],
                "source_restored": source_restored, "original_servers": servers, "restored_servers": actual["ServerAddresses"],
                "effective_endpoints_restored": effective, "raw_dns_list_restored": raw,
                "raw_configured_value_compared": "NameServerRaw" in adapter,
                "raw_configured_value_restored": (actual.get("NameServerRaw") == adapter["NameServerRaw"] if "NameServerRaw" in adapter else None),
                "duplicate_normalization_observed": effective and not raw,
                "automatic_endpoints_changed": not adapter["Static"] and not effective,
                "agent_loopback_removed": not contains_loopback,
                "external_configuration_preserved": external_preserved}

    def _restore_owned_binding(self, adapter, conflicts):
        key = self._binding_key(adapter)
        actual = self._current_binding(adapter)
        if self._owned(actual) and key not in conflicts:
            servers = adapter["ServerAddresses"] if adapter["Static"] else None
            if servers == []:
                raise DNSRestoreError("DNS_STATIC_SNAPSHOT_EMPTY", "The original static DNS list is empty; the recovery snapshot was retained.", stage="validate", adapter_guid=key[0])
            self._set_binding(actual, servers=servers)
            return self._restore_result(adapter, self._current_binding(adapter))
        if adapter.get("Rearm") and key not in conflicts and self._original_or_automatic(adapter, actual):
            # Nothing was changed yet, or a prior attempt already restored it.
            return self._restore_result(adapter, actual)
        self._remember_conflict(key, conflicts)
        return self._restore_result(adapter, actual, external_preserved=True)

    def _no_snapshot_review(self):
        # An old restore receipt identifies our adapters. Without that evidence,
        # review active physical adapters conservatively and never invent DNS.
        identities = []
        if self.result_path.exists():
            previous = json.loads(self.result_path.read_text(encoding="utf-8"))
            identities = list(dict.fromkeys(row["adapter_guid"] for row in previous.get("bindings", [])))
        if identities:
            rows = [row for identity in identities for row in self._read_adapter(self._index_for_guid(identity))]
        else:
            raw = self._powershell("$ErrorActionPreference='Stop'; @(Get-NetAdapter | Where-Object { $_.Status -eq 'Up' -and $_.HardwareInterface } | ForEach-Object { Get-DnsClientServerAddress -InterfaceIndex $_.InterfaceIndex | Select-Object InterfaceIndex,AddressFamily,ServerAddresses }) | ConvertTo-Json -Depth 4 -Compress")
            rows = json.loads(raw) if raw else []
            if rows is None:
                rows = []
            rows = rows if isinstance(rows, list) else [rows]
        if any(self._agent_loopback(value) for row in rows for value in row.get("ServerAddresses", [])):
            raise DNSRestoreError("DNS_SNAPSHOT_MISSING_LOOPBACK", "Loopback DNS is still configured but no original Agent snapshot is available. No public DNS was substituted; Agent components must be kept for safe repair.", stage="no-snapshot")
        return {"had_snapshot": False, "safe_to_remove_agent": True, "checked_no_managed_loopback": True,
                "checked_adapter_count": len({row.get("InterfaceIndex") for row in rows})}

    def _restore(self, *, preserve_ownership=False):
        if not self.snapshot.exists():
            return {"had_snapshot": False, "safe_to_remove_agent": False, "checked_no_managed_loopback": False}
        values = json.loads(self.snapshot.read_text(encoding="utf-8"))
        self._validate_snapshot(values)
        bindings = []
        retained = []
        failure = None
        conflicts = self._conflicts()
        for adapter in values:
            for attempt in range(2):
                try:
                    # An old snapshot can be left over before the first write
                    # or after restoration. Still require current ownership to write.
                    original = adapter if adapter.get("ManagedVersion") else {**adapter, "Rearm": True}
                    binding = self._restore_owned_binding(original, conflicts)
                    bindings.append(binding)
                    if preserve_ownership and not binding["external_configuration_preserved"]:
                        retained.append({**adapter, "ManagedVersion": 1, "Rearm": True})
                    break
                except (OSError, ValueError) as error:
                    if attempt:
                        failure = failure or error
                        retained.append(adapter)
                    else:
                        time.sleep(0.15)
        # One absent adapter must not prevent other adapters from being restored.
        # Keep the unresolved original entries even if successful rows are released.
        if retained and retained != values:
            self._write_json(self.snapshot, retained)
        if failure:
            raise failure
        result = {"checked_at": datetime.now(timezone.utc).isoformat(), "had_snapshot": True,
                  "safe_to_remove_agent": True, "checked_no_managed_loopback": True,
                  "source_restored": all(row["source_restored"] for row in bindings),
                  "effective_endpoints_restored": all(row["effective_endpoints_restored"] for row in bindings),
                  "raw_dns_list_restored": all(row["raw_dns_list_restored"] for row in bindings),
                  "duplicate_normalization_observed": any(row["duplicate_normalization_observed"] for row in bindings),
                  "bindings": bindings}
        # Persist the measured result before clearing the active recovery marker.
        # Raw-list mismatch stays visible even when effective endpoints are safe.
        self._write_json(self.result_path, result)
        if not retained:
            self.snapshot.unlink()
        self.error_path.unlink(missing_ok=True)
        return result

    def restore(self, *, verify_unmanaged_loopback=False, preserve_ownership=False):
        require_administrator()
        with self._lock:
            try:
                if not self.snapshot.exists() and verify_unmanaged_loopback:
                    return self._no_snapshot_review()
                return self._restore(preserve_ownership=preserve_ownership)
            except (OSError, ValueError, KeyError, TypeError) as error:
                diagnostic = {"checked_at": datetime.now(timezone.utc).isoformat(), "safe_to_remove_agent": False,
                              "snapshot_retained": self.snapshot.exists(), "error_type": type(error).__name__,
                              "code": getattr(error, "code", "DNS_RESTORE_FAILED"), "stage": getattr(error, "stage", "restore"),
                              "adapter_guid": getattr(error, "adapter_guid", None), "automatic_retry_limit_per_binding": 2,
                              "repair": "Retry the application's restore/repair action while retaining the Agent and its original snapshot. No substitute public DNS is chosen."}
                try:
                    self._write_json(self.error_path, diagnostic)
                except OSError:
                    pass
                if isinstance(error, DNSRestoreError):
                    raise
                raise DNSRestoreError("DNS_RESTORE_FAILED", "Windows could not safely restore the original DNS configuration. The original snapshot and Agent components were retained for automatic repair.", stage="restore") from error


def flush_dns():
    require_windows()
    if not ctypes.windll.dnsapi.DnsFlushResolverCache():
        raise ctypes.WinError()
