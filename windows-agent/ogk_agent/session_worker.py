"""Service-owned session I/O. No Tray, browser, credentials or GUI dependency.

The LocalSystem service starts its own protected executable in the enrolled
interactive session. The worker has no window and accepts no command line
programs or scripts. Its process/thread ACLs exclude Standard Users. Policy,
quota and durable state remain in the service; this worker only samples input
metadata and performs a service-authorized, session-checked workstation lock.
"""

from pathlib import Path
import argparse
import ctypes
import os
import subprocess
import sys
import time

SYSTEM = "S-1-5-18"


def active_child_session(child_sid):
    """Return a unique active primary child logon, never a RunAs identity.

    WTSQueryUserToken requires LocalSystem. All Administrators-group tokens,
    including filtered tokens, are excluded. Ambiguous/unknown sessions fail safe.
    """
    import pywintypes
    import win32security
    import win32ts
    try:
        candidates = []
        for entry in win32ts.WTSEnumerateSessions(None, 1, 0):
            session_id = entry["SessionId"]
            if session_id <= 0 or entry["State"] != win32ts.WTSActive:
                continue
            token = win32ts.WTSQueryUserToken(session_id)
            try:
                sid = win32security.ConvertSidToStringSid(win32security.GetTokenInformation(token, win32security.TokenUser)[0])
                groups = win32security.GetTokenInformation(token, win32security.TokenGroups)
                admin = any(win32security.ConvertSidToStringSid(group) == "S-1-5-32-544" for group, _ in groups)
                if sid == child_sid and not admin:
                    candidates.append(session_id)
            finally:
                token.Close()
        return candidates[0] if len(candidates) == 1 else None
    except (OSError, ValueError, pywintypes.error):
        return None


def worker_session_matches(session_id, child_sid):
    import win32ts
    from .windows import current_sid
    return (current_sid() == SYSTEM and session_id > 0
            and win32ts.ProcessIdToSessionId(os.getpid()) == session_id
            and active_child_session(child_sid) == session_id)


def exclusive_child_session(session_id, child_sid):
    """Machine-wide DNS must not filter another active user's desktop."""
    import pywintypes
    import win32ts
    try:
        active = {entry["SessionId"] for entry in win32ts.WTSEnumerateSessions(None, 1, 0)
                  if entry["SessionId"] > 0 and entry["State"] == win32ts.WTSActive}
        return active == {session_id} and active_child_session(child_sid) == session_id
    except (OSError, ValueError, pywintypes.error):
        return False


def lock_child_session(session_id, child_sid):
    # Repeat this immediately before the OS call, including after IPC roundtrip.
    # Never call the ordinary Tray lock wrapper with a SYSTEM identity.
    if not worker_session_matches(session_id, child_sid):
        raise PermissionError("No active enrolled child session for this worker.")
    if not ctypes.windll.user32.LockWorkStation():
        raise ctypes.WinError()


def spawn_worker(session_id, child_sid, ipc_name):
    import pywintypes
    import win32api
    import win32con
    import win32process
    import win32security
    from .installation import protected_installation
    from .windows import current_sid
    if (type(session_id) is not int or session_id <= 0 or current_sid() != SYSTEM
            or active_child_session(child_sid) != session_id):
        raise PermissionError("Only LocalSystem can start an enrolled-session worker.")
    executable = protected_installation() / "OpenGuardKidsService.exe"
    if not getattr(sys, "frozen", False) or Path(sys.executable).resolve() != executable.resolve():
        raise PermissionError("Session worker requires the protected installed Service image.")
    attributes = pywintypes.SECURITY_ATTRIBUTES()
    attributes.SECURITY_DESCRIPTOR = win32security.ConvertStringSecurityDescriptorToSecurityDescriptor(
        "D:P(A;;GA;;;SY)(A;;GA;;;BA)", 1)
    token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_ALL_ACCESS)
    duplicate = None
    try:
        duplicate = win32security.DuplicateTokenEx(token, win32security.SecurityImpersonation,
                                                 win32con.TOKEN_ALL_ACCESS, win32security.TokenPrimary)
        win32security.SetTokenInformation(duplicate, win32security.TokenSessionId, session_id)
        startup = win32process.STARTUPINFO()
        startup.lpDesktop = "winsta0\\default"
        startup.dwFlags = win32con.STARTF_USESHOWWINDOW
        startup.wShowWindow = win32con.SW_HIDE
        arguments = [str(executable), "session-worker", "--session-id", str(session_id),
                     "--child-sid", child_sid, "--ipc-name", ipc_name]
        process, thread, pid, _ = win32process.CreateProcessAsUser(
            duplicate, str(executable), subprocess.list2cmdline(arguments), attributes, attributes,
            False, win32con.CREATE_NO_WINDOW, None, str(executable.parent), startup)
        thread.Close()
        return process, pid
    finally:
        if duplicate:
            duplicate.Close()
        token.Close()


class SessionWorker:
    """Retain the kernel handle (not just a PID); restart only our own worker."""

    def __init__(self, child_sid, ipc_name):
        self.child_sid, self.ipc_name = child_sid, ipc_name
        self.handle = None
        self.pid = None
        self.session_id = None
        self.last_observation = 0.0
        self.started_at = 0.0
        self.error = None

    def alive(self):
        import win32event
        return self.handle is not None and win32event.WaitForSingleObject(self.handle, 0) == win32event.WAIT_TIMEOUT

    def ensure(self, session_id, now):
        stale = now - max(self.started_at, self.last_observation) > 5
        if session_id != self.session_id or not self.alive() or stale:
            self.close()
            if session_id is not None:
                self.handle, self.pid = spawn_worker(session_id, self.child_sid, self.ipc_name)
                self.session_id, self.started_at = session_id, now
                self.error = None

    def accepts(self, peer):
        import win32ts
        from .ipc import PipePeer
        return (isinstance(peer, PipePeer) and peer.sid == SYSTEM and peer.pid == self.pid
                and self.alive() and win32ts.ProcessIdToSessionId(peer.pid) == self.session_id
                and active_child_session(self.child_sid) == self.session_id)

    def close(self):
        import pywintypes
        import win32process
        try:
            if self.alive():
                try:
                    win32process.TerminateProcess(self.handle, 0)
                except pywintypes.error:
                    if self.alive():
                        raise
        finally:
            if self.handle is not None:
                self.handle.Close()
            self.handle, self.pid, self.session_id = None, None, None
            self.last_observation = self.started_at = 0.0


def main(argv=None):
    from .ipc import request
    from .windows import idle_seconds, session_locked, foreground_pid
    parser = argparse.ArgumentParser(description="Internal Service session worker")
    parser.add_argument("--session-id", required=True, type=int)
    parser.add_argument("--child-sid", required=True)
    parser.add_argument("--ipc-name", required=True)
    args = parser.parse_args(argv)
    failures = 0
    while worker_session_matches(args.session_id, args.child_sid):
        try:
            response = request(args.ipc_name, {"op": "session-observation", "idle_seconds": idle_seconds(),
                               "locked": session_locked(), "foreground_pid": foreground_pid()}, timeout_ms=1500)
            if response.get("error") or response.get("stop"):
                return
            if response.get("lock_required") and not session_locked():
                lock_child_session(args.session_id, args.child_sid)
            failures = 0
        except (OSError, ValueError, RuntimeError):
            failures += 1
            if failures >= 3:
                return  # Service watchdog owns restart; no orphan worker.
        time.sleep(0.5)
