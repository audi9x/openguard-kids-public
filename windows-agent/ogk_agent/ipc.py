"""Local named-pipe IPC, restricted by ACL and the authenticated Windows SID."""

import json
import re
import threading
import time

MAX_MESSAGE = 2_097_152


def pipe_name(name: str) -> str:
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", name):
        raise ValueError("Invalid local pipe name.")
    return "\\\\.\\pipe\\" + name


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
            listener_created = False
            try:
                self.handle = win32pipe.CreateNamedPipe(
                    self.name, win32pipe.PIPE_ACCESS_DUPLEX | 0x00080000,
                    win32pipe.PIPE_TYPE_MESSAGE | win32pipe.PIPE_READMODE_MESSAGE | win32pipe.PIPE_WAIT | 0x8,
                    1, MAX_MESSAGE, MAX_MESSAGE, 1000, attributes,
                )
                listener_created = True
                self.error = None
                self.ready.set()
                win32pipe.ConnectNamedPipe(self.handle, None)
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
                    finally:
                        token.Close()
                finally:
                    win32security.RevertToSelf()
                if actual_sid not in (self.child_sid, "S-1-5-18") and not (admin and message.get("op") == "status"):
                    raise PermissionError("Only the enrolled child and SYSTEM may use this operation; administrators may inspect status.")
                # The server obtains identity from the kernel. A client cannot
                # claim another Tray process/SID by writing metadata in JSON.
                message["_ipc_pid"] = client_pid
                message["_ipc_sid"] = actual_sid
                try:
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
                win32pipe.DisconnectNamedPipe(self.handle)
            except (OSError, ValueError, RuntimeError, pywintypes.error) as error:
                if not self.stopped.is_set():
                    if listener_created:
                        # A malformed/disconnected local request must not poison
                        # the health of the service after that connection closes.
                        self.last_client_error = type(error).__name__
                    else:
                        self.error = type(error).__name__
                    time.sleep(0.1)
            finally:
                if self.handle is not None:
                    try:
                        self.handle.Close()
                    except OSError:
                        pass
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


def request(name: str, message: dict, timeout_ms: int = 1500) -> dict:
    import pywintypes
    import win32pipe
    if not isinstance(message, dict) or type(timeout_ms) is not int or not 1 <= timeout_ms <= 60000:
        raise ValueError("Invalid IPC request.")
    encoded = json.dumps(message, ensure_ascii=False).encode("utf-8")
    if len(encoded) > MAX_MESSAGE:
        raise ValueError("IPC request exceeds its size limit.")
    try:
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
