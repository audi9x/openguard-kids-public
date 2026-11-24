"""Bounded, transparent Tray recovery. Never runs a UI in an Admin session."""

from pathlib import Path

MAX_ATTEMPTS = 3
RETRY_SECONDS = 10
STABLE_VISIBILITY_SECONDS = 60


class TrayVisibility:
    """Read the UI timer's event in Service without a round trip per pulse."""

    def __init__(self, pid, source_handle, child_sid, session_id):
        import pywintypes
        import win32api
        import win32con
        from .windows import process_session_matches, validate_companion_process

        self.pid, self.source_handle = pid, source_handle
        # Hold the process object across validation and duplication. A fresh
        # process reusing the same PID cannot replace the object being watched.
        process = win32api.OpenProcess(win32con.PROCESS_DUP_HANDLE | win32con.SYNCHRONIZE, False, pid)
        try:
            self.process = process
            if (not self.alive() or not process_session_matches(pid, session_id)
                    or not validate_companion_process(pid, child_sid) or not self.alive()):
                raise PermissionError("The Tray event must belong to the enrolled companion process.")
            self.event = win32api.DuplicateHandle(process, source_handle, win32api.GetCurrentProcess(),
                                                   win32con.SYNCHRONIZE, False, 0)
        except BaseException as error:
            process.Close()
            if isinstance(error, pywintypes.error):
                raise OSError("Could not open the companion visibility event.") from error
            raise

    def alive(self):
        import win32event
        return win32event.WaitForSingleObject(self.process, 0) == win32event.WAIT_TIMEOUT

    def consume(self):
        import win32event
        return win32event.WaitForSingleObject(self.event, 0) == win32event.WAIT_OBJECT_0

    def close(self):
        try:
            self.event.Close()
        finally:
            self.process.Close()


def launch_child_tray(session_id, child_sid, ipc_name):
    import pythoncom
    import win32com.client
    import win32security
    from .installation import TASK, protected_installation, tray_task_arguments
    from .session_worker import active_child_session, SYSTEM
    from .windows import current_sid

    if (current_sid() != SYSTEM or type(session_id) is not int or session_id <= 0
            or active_child_session(child_sid) != session_id):
        raise PermissionError("Tray recovery requires the enrolled active Standard User session.")
    root = protected_installation()
    pythoncom.CoInitialize()
    try:
        scheduler = win32com.client.Dispatch("Schedule.Service")
        scheduler.Connect()
        task = scheduler.GetFolder("\\").GetTask(TASK)
        definition = task.Definition
        principal = definition.Principal
        principal_sid = principal.UserId
        if not principal_sid.startswith("S-"):
            sid, _, _ = win32security.LookupAccountName(None, principal_sid)
            principal_sid = win32security.ConvertSidToStringSid(sid)
        if (not task.Enabled or not definition.Settings.AllowDemandStart
                or principal_sid != child_sid or principal.LogonType != 3 or principal.RunLevel != 0
                or definition.Settings.MultipleInstances != 2 or definition.Actions.Count != 1):
            raise PermissionError("The installed interactive Tray task is disabled or has unexpected settings.")
        action = definition.Actions.Item(1)
        if (action.Type != 0 or Path(action.Path) != root / "OpenGuardKids.exe"
                or action.Arguments != tray_task_arguments(root, ipc_name)
                or Path(action.WorkingDirectory) != root or active_child_session(child_sid) != session_id):
            raise PermissionError("The installed Tray task or child session changed.")
        # Use the same interactive token path as the logon trigger. Scheduler
        # ignores duplicate starts; the Tray remains responsible for proving visibility.
        task.RunEx(None, 0x4 | 0x8, session_id, child_sid)
    finally:
        pythoncom.CoUninitialize()


class TrayRecovery:
    def __init__(self, child_sid, ipc_name, cache):
        self.child_sid, self.ipc_name, self.cache = child_sid, ipc_name, cache
        saved = cache.get("tray_recovery", {})
        self.session_id = saved.get("session_id")
        self.attempts = int(saved.get("attempts", 0))
        self.exhausted = bool(saved.get("exhausted", False))
        self.state, self.error = "inactive", None
        self.next_attempt = 0.0
        self.visible_since = None

    def snapshot(self):
        return {"state": self.state, "attempts": self.attempts, "max_attempts": MAX_ATTEMPTS,
                "error": self.error, "session_id": self.session_id, "exhausted": self.exhausted}

    def _save(self):
        self.cache.set("tray_recovery", self.snapshot())

    def reset_budget(self):
        self.attempts, self.next_attempt, self.error = 0, 0.0, None
        self.exhausted = False
        self._save()

    def update(self, session_id, enabled, visible, now):
        if session_id is None or not enabled:
            self.visible_since = None
            self.state = "inactive" if session_id is None else "admin_paused"
            return self.state
        if session_id != self.session_id:
            self.session_id = session_id
            self.visible_since = None
            self.reset_budget()
        if visible:
            changed = self.state != "visible"
            self.state, self.error = "visible", None
            if changed:
                self.visible_since = now
                self._save()
            elif self.visible_since is not None and now - self.visible_since >= STABLE_VISIBILITY_SECONDS:
                self.visible_since = None
                if self.attempts or self.exhausted:
                    self.reset_budget()
            return self.state
        self.visible_since = None
        if self.state == "unavailable" and self.exhausted:
            return self.state
        self.state = "recovering"
        if now < self.next_attempt:
            return self.state
        if self.attempts >= MAX_ATTEMPTS or self.exhausted:
            self.state = "unavailable"
            self.exhausted = True
            self.error = self.error or "tray_recovery_exhausted"
            self._save()
            return self.state
        self.attempts += 1
        self.next_attempt = now + RETRY_SECONDS
        self._save()  # Restarting Service cannot provide an unlimited retry budget.
        try:
            launch_child_tray(session_id, self.child_sid, self.ipc_name)
        except Exception as error:
            self.error = type(error).__name__
            self._save()
        return self.state
