"""Local named-pipe IPC, restricted by ACL and the authenticated Windows SID."""

import json
import re
import threading
import time
from dataclasses import dataclass

MAX_MESSAGE = 2_097_152


@dataclass(frozen=True)
class PipePeer:
    """Kernel-derived authority; JSON cannot construct this object."""
    pid: int
    sid: str
    elevated_admin: bool


def authorize_message(message, peer, child_sid):
    if message.get("op") == "protection-control":
        if message.get("action") != "exit":
            raise PermissionError("Only the authenticated Exit operation is supported.")
        if not peer.elevated_admin or peer.sid == "S-1-5-18":
            raise PermissionError("Exit requires an elevated Windows Administrator.")
    elif peer.sid not in (child_sid, "S-1-5-18") and not (peer.elevated_admin and message.get("op") == "status"):
        raise PermissionError("The enrolled child, SYSTEM or an authorized administrator is required.")
    # Overwrite every reserved authority field, including forged JSON objects.
    message["_ipc_pid"], message["_ipc_sid"], message["_ipc_peer"] = peer.pid, peer.sid, peer
    return message


def pipe_name(name: str) -> str:
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", name):
        raise ValueError("Invalid local pipe name.")
    return "\\\\.\\pipe\\" + name


def tray_pulse_pipe(name: str) -> str:
    return name + "-TrayPulse"


class PipeServer:
    def __init__(self, name: str, child_sid: str, handler):
        self.name = pipe_name(name)
        self.child_sid = child_sid
        self.handler = handler
        self.stopped = threading.Event()
        self.worker = None
        self.handle = None
        self.error = None
        self.last_client_error = None
        self.ready = threading.Event()

    def start(self):
        self.worker = threading.Thread(target=self._serve, daemon=True)
        self.worker.start()

    def _serve(self):
        import pywintypes
        import win32api
        import win32con
        import win32file
        import win32pipe
        import win32security
        descriptor = win32security.ConvertStringSecurityDescriptorToSecurityDescriptor(
            f"D:P(A;;GA;;;SY)(A;;GA;;;BA)(A;;GRGW;;;{self.child_sid})", 1,
        )
        attributes = pywintypes.SECURITY_ATTRIBUTES()
        attributes.SECURITY_DESCRIPTOR = descriptor
        while not self.stopped.is_set():
            try:
                if self.handle is None:
                    self.handle = win32pipe.CreateNamedPipe(
                        self.name, win32pipe.PIPE_ACCESS_DUPLEX | 0x00080000,
                        win32pipe.PIPE_TYPE_MESSAGE | win32pipe.PIPE_READMODE_MESSAGE | win32pipe.PIPE_WAIT | 0x8,
                        1, MAX_MESSAGE, MAX_MESSAGE, 1000, attributes,
                    )
                    self.error = None
                self.ready.set()
                try:
                    win32pipe.ConnectNamedPipe(self.handle, None)
                except pywintypes.error as error:
                    # A client can connect between CreateNamedPipe and this call.
                    if error.winerror != 535:  # ERROR_PIPE_CONNECTED
                        raise
                deadline = time.monotonic() + 3
                while not self.stopped.is_set():
                    _, available, _ = win32pipe.PeekNamedPipe(self.handle, 0)
                    if available:
                        break
                    if time.monotonic() >= deadline:
                        raise TimeoutError("Named-pipe request timed out.")
                    self.stopped.wait(0.01)
                if self.stopped.is_set():
                    break
                _, raw = win32file.ReadFile(self.handle, MAX_MESSAGE)
                message = json.loads(raw)
                if not isinstance(message, dict):
                    raise ValueError("IPC requests must be objects.")
                client_pid = win32pipe.GetNamedPipeClientProcessId(self.handle)
                win32security.ImpersonateNamedPipeClient(self.handle)
                try:
                    token = win32security.OpenThreadToken(win32api.GetCurrentThread(), win32con.TOKEN_QUERY, True)
                    try:
                        actual_sid = win32security.ConvertSidToStringSid(win32security.GetTokenInformation(token, win32security.TokenUser)[0])
                        admin = win32security.CheckTokenMembership(token, win32security.ConvertStringSidToSid("S-1-5-32-544"))
                        elevated = bool(win32security.GetTokenInformation(token, win32security.TokenElevation))
                    finally:
                        token.Close()
                finally:
                    win32security.RevertToSelf()
                # The server obtains identity from the kernel. A client cannot
                # claim another Tray process/SID by writing metadata in JSON.
                try:
                    authorize_message(message, PipePeer(client_pid, actual_sid, bool(admin and elevated)), self.child_sid)
                    response = self.handler(message)
                except (OSError, ValueError, RuntimeError) as error:
                    response = {"error": {"code": type(error).__name__, "message": "Chưa xử lý được yêu cầu. Vui lòng kiểm tra kết nối."}}
                encoded = json.dumps(response, ensure_ascii=False).encode("utf-8")
                if len(encoded) > MAX_MESSAGE:
                    raise ValueError("IPC response exceeds its size limit.")
                win32file.WriteFile(self.handle, encoded)
                # CallNamedPipe closes after reading the response. Wait for that
                # close so Disconnect does not discard queued bytes, without an
                # unbounded FlushFileBuffers on a client that refuses to read.
                deadline = time.monotonic() + 2
                while not self.stopped.is_set() and time.monotonic() < deadline:
                    try:
                        win32pipe.PeekNamedPipe(self.handle, 0)
                    except pywintypes.error:
                        break
                    self.stopped.wait(0.01)
            except (OSError, ValueError, RuntimeError, pywintypes.error) as error:
                if not self.stopped.is_set():
                    if self.handle is not None:
                        # A malformed/disconnected local request must not poison
                        # the health of the service after that connection closes.
                        self.last_client_error = type(error).__name__
                    else:
                        self.error = type(error).__name__
            finally:
                if self.handle is not None:
                    try:
                        win32pipe.DisconnectNamedPipe(self.handle)
                    except pywintypes.error as error:
                        if error.winerror not in (232, 233):  # No connected client.
                            self.handle.Close()
                            self.handle = None
                if self.handle is None:
                    self.stopped.wait(0.1)
        if self.handle is not None:
            self.handle.Close()
            self.handle = None

    def close(self):
        self.stopped.set()
        worker = self.worker
        if not worker or worker is threading.current_thread():
            return
        if not worker.is_alive():
            return
        import ctypes
        from ctypes import wintypes
        import win32api
        import win32con
        # Closing a synchronous pipe handle from another thread can wait for
        # ConnectNamedPipe forever. Cancel the worker's pending synchronous I/O
        # instead; only that worker closes its own server handle in finally.
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        cancel = kernel32.CancelSynchronousIo
        cancel.argtypes = [wintypes.HANDLE]
        cancel.restype = wintypes.BOOL
        thread_handle = win32api.OpenThread(win32con.THREAD_TERMINATE, False, worker.native_id)
        try:
            deadline = time.monotonic() + 2.5
            while worker.is_alive() and time.monotonic() < deadline:
                # ERROR_NOT_FOUND simply means the thread was between I/O calls.
                # Retrying closes the race between CreateNamedPipe and Connect.
                if not cancel(int(thread_handle)) and ctypes.get_last_error() not in (0, 1168):
                    self.error = "CancelSynchronousIoFailed"
                worker.join(timeout=0.025)
        finally:
            thread_handle.Close()
        if worker.is_alive():
            self.error = "PipeShutdownTimedOut"


def _write_then_read(name: str, encoded: bytes, timeout_ms: int) -> bytes:
    import pywintypes
    import win32con
    import win32file
    import win32pipe
    deadline = time.monotonic() + timeout_ms / 1000
    address = pipe_name(name)
    while True:
        try:
            handle = win32file.CreateFile(address, win32con.GENERIC_READ | win32con.GENERIC_WRITE,
                                          0, None, win32con.OPEN_EXISTING, 0, None)
            break
        except pywintypes.error as error:
            if error.winerror not in (2, 231) or time.monotonic() >= deadline:
                raise
            time.sleep(0.025)
    try:
        win32pipe.SetNamedPipeHandleState(handle, win32pipe.PIPE_READMODE_MESSAGE, None, None)
        win32file.WriteFile(handle, encoded)
        while time.monotonic() < deadline:
            _, available, _ = win32pipe.PeekNamedPipe(handle, 0)
            if available:
                _, raw = win32file.ReadFile(handle, MAX_MESSAGE)
                return raw
            time.sleep(0.01)
        raise TimeoutError("Tray pulse response timed out.")
    finally:
        handle.Close()


def request(name: str, message: dict, timeout_ms: int = 1500, *, dedicated_pulse: bool = False) -> dict:
    import pywintypes
    import win32pipe
    if not isinstance(message, dict) or type(timeout_ms) is not int or not 1 <= timeout_ms <= 60000:
        raise ValueError("Invalid IPC request.")
    encoded = json.dumps(message, ensure_ascii=False).encode("utf-8")
    if len(encoded) > MAX_MESSAGE:
        raise ValueError("IPC request exceeds its size limit.")
    try:
        if dedicated_pulse:
            raw = _write_then_read(name, encoded, timeout_ms)
        else:
            raw = win32pipe.CallNamedPipe(pipe_name(name), encoded, MAX_MESSAGE, timeout_ms)
    except pywintypes.error as error:
        # pywintypes.error does not inherit OSError. Normalize the transport
        # boundary so Tray can retry a service-start race and the HTTP bridge
        # returns its controlled unavailable response instead of losing a thread.
        raise OSError("The local OpenGuard Kids service is temporarily unavailable.") from error
    response = json.loads(raw)
    if not isinstance(response, dict):
        raise ValueError("Invalid IPC response.")
    return response
