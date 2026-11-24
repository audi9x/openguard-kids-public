"""Public local Agent facts only; no cache, device credentials or child IPC."""

import os

from . import __version__
from .installation import installed_child_sid
from .windows import current_sid, interactive_session_matches, process_identity

MESSAGES = {
    "admin_view": "Bạn đang xem trạng thái Agent trên máy này.",
    "other_user": "Thiết bị đã ghép với tài khoản Windows khác. Thông tin riêng của trẻ không hiển thị trong phiên này.",
    "wrong_session": "Hãy đăng nhập trực tiếp vào tài khoản Windows của trẻ để sử dụng chế độ đồng hành.",
    "unpaired": "Agent chưa ghép đôi. Dùng tài khoản Windows chuẩn của trẻ và mã ghép từ phụ huynh.",
    "service_disabled": "Service đang bị vô hiệu hóa. Giao diện không tự bật lại Service hoặc áp dụng chính sách.",
    "service_unavailable": "Service chưa sẵn sàng. Bạn vẫn có thể xem trạng thái Agent mà không cần quyền quản trị.",
    "identity_unavailable": "Chưa xác minh được trạng thái tài khoản hoặc liên kết trên máy này.",
    "viewer": "Đây là trạng thái cục bộ của Agent. Trạng thái này không xác nhận kết nối Supabase.",
}
SERVICE_STATES = {"running", "stopped", "disabled", "missing", "unknown"}


def service_state():
    """Query only local SCM/registry; never start or reconfigure the Service."""
    import pywintypes
    import win32service
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Services\OpenGuardKids",
                            access=winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
            if winreg.QueryValueEx(key, "Start")[0] == 4:
                return "disabled"
    except FileNotFoundError:
        return "missing"
    except OSError:
        pass
    manager = handle = None
    try:
        manager = win32service.OpenSCManager(None, None, win32service.SC_MANAGER_CONNECT)
        handle = win32service.OpenService(manager, "OpenGuardKids", win32service.SERVICE_QUERY_STATUS)
        state = win32service.QueryServiceStatus(handle)[1]
        if state == win32service.SERVICE_RUNNING:
            return "running"
        return "stopped" if state == win32service.SERVICE_STOPPED else "unknown"
    except pywintypes.error as error:
        return "missing" if error.winerror == 1060 else "unknown"
    finally:
        if handle is not None:
            win32service.CloseServiceHandle(handle)
        if manager is not None:
            win32service.CloseServiceHandle(manager)


def read_only_agent_status():
    state = service_state()
    known = True
    try:
        enrolled = installed_child_sid()
        sid = current_sid()
        actual_sid, admin_member = process_identity(os.getpid())
        owner_matches = actual_sid == sid and interactive_session_matches(os.getpid(), sid)
    except (OSError, RuntimeError, ValueError):
        enrolled, admin_member, owner_matches, known = None, False, False, False
    if not known:
        reason = "identity_unavailable"
    elif admin_member:
        reason = "admin_view"
    elif enrolled and enrolled != sid:
        reason = "other_user"
    elif not owner_matches:
        reason = "wrong_session"
    elif state == "disabled":
        reason = "service_disabled"
    elif not enrolled:
        reason = "unpaired"
    elif state != "running":
        reason = "service_unavailable"
    else:
        reason = "viewer"
    return {"version": __version__, "service_state": state, "paired": bool(enrolled),
            "can_pair": bool(known and not enrolled and not admin_member and owner_matches and state != "disabled"),
            "reason": reason, "message": MESSAGES[reason]}


def public_capabilities(value):
    """Do not accidentally expose private IPC snapshots through a viewer route."""
    if not isinstance(value, dict):
        value = {}
    reason = value.get("reason") if value.get("reason") in MESSAGES else "identity_unavailable"
    return {"version": str(value.get("version", __version__))[:32],
            "service_state": value.get("service_state") if value.get("service_state") in SERVICE_STATES else "unknown",
            "paired": value.get("paired") is True, "can_pair": value.get("can_pair") is True,
            "reason": reason, "message": MESSAGES[reason]}
