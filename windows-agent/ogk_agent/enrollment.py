"""Visible device enrollment; pairing codes and tokens stay out of command lines/logs."""

from pathlib import Path
import argparse
import ctypes
import json
import os
import re
import subprocess
import sys
import threading

from .client import ApiClient, ApiError
from .config import Config, default_data_dir, frontend_dir, installation_dir, public_release
from .installation import CacheGuard, finish_enrollment, installed_child_sid, protected_installation, require_admin, safe_data_dir, start_service
from .windows import current_sid, machine_fingerprint, process_identity, secure_directory


def companion_instance_guard(sid: str):
    """Hold an exclusive file handle in this user's own profile for Tray lifetime.

    Secondary standard-user logons may lack access to both named-object
    namespaces of the current desktop. A profile-local file avoids granting any
    extra Windows privilege. This duplicate guard grants no IPC/service access.
    """
    import pywintypes
    import win32con
    import win32file
    import win32security
    from ctypes import wintypes
    from hashlib import sha256
    from .config import known_folder
    win32security.ConvertStringSidToSid(sid)
    session_id = wintypes.DWORD()
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    process_session = kernel.ProcessIdToSessionId
    process_session.argtypes = [wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    process_session.restype = wintypes.BOOL
    if not process_session(os.getpid(), ctypes.byref(session_id)):
        raise ctypes.WinError(ctypes.get_last_error())
    directory = known_folder(28) / "OpenGuardKids"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"Tray-{sha256(sid.encode()).hexdigest()[:24]}-session{session_id.value}.lock"
    try:
        handle = win32file.CreateFile(str(path), win32con.GENERIC_READ | win32con.GENERIC_WRITE, 0, None, win32con.OPEN_ALWAYS, win32con.FILE_ATTRIBUTE_NORMAL, None)
    except pywintypes.error as error:
        if error.winerror == 32:  # The first visible companion owns its handle.
            return None, True
        raise
    return handle, False


def start_service_for_companion():
    """A visible standard-user Tray does not need SCM access to an auto service.

    Pairing starts Service from the elevated helper. Some Windows policies deny
    even SCM_CONNECT to a secondary user. In that case continue to the existing
    authenticated pipe; only its verified pulses can enable management. Other
    startup failures remain actionable errors rather than fabricated success.
    """
    import pywintypes
    try:
        start_service()
    except pywintypes.error as error:
        if error.winerror == 5:
            return False
        raise
    return True


def standard_account(sid: str) -> str:
    import win32net
    import win32netcon
    import win32security
    account, domain, kind = win32security.LookupAccountSid(None, win32security.ConvertStringSidToSid(sid))
    if kind != win32security.SidTypeUser:
        raise ValueError("Chọn tài khoản Windows chuẩn dành cho trẻ.")
    try:
        info = win32net.NetUserGetInfo(None, account, 1)
        groups = win32net.NetUserGetLocalGroups(None, account, win32netcon.LG_INCLUDE_INDIRECT)
    except Exception:
        raise ValueError("Bộ cài lab cần tài khoản Windows cục bộ chuẩn cho trẻ.") from None
    admin_group = any(win32security.ConvertSidToStringSid(win32security.LookupAccountName(None, group)[0]) == "S-1-5-32-544" for group in groups)
    if info["priv"] == win32netcon.USER_PRIV_ADMIN or admin_group:
        raise ValueError("Tài khoản của trẻ không được thuộc nhóm Administrators. Tạo hoặc chọn tài khoản Windows chuẩn rồi mở lại OpenGuard Kids.")
    return f"{domain}\\{account}"


def enroll_device(child_sid: str, code: str, device_name: str, release_path: Path | None = None, *, launch=True):
    """Elevated setup only; never silently replace an existing enrollment."""
    require_admin()
    protected_installation()
    standard_account(child_sid)
    code = code.strip().upper()
    if not re.fullmatch(r"[A-Z2-9]{8}", code):
        raise ValueError("Mã ghép gồm đúng 8 ký tự từ Parent Dashboard.")
    if not 2 <= len(device_name.strip()) <= 60:
        raise ValueError("Tên thiết bị cần từ 2 đến 60 ký tự.")
    directory = safe_data_dir()
    secure_directory(directory)
    config_path = directory / "config.json"
    if config_path.exists():
        raise ValueError("Thiết bị đã được ghép. Cấu hình hiện tại được giữ nguyên; phụ huynh cần gỡ liên kết trước khi ghép lại.")
    release = public_release(release_path)
    config = Config(**{key: value for key, value in release.items() if key != "version"}, child_sid=child_sid)
    with CacheGuard(directory) as cache:
        if cache.get("credentials"):
            raise ValueError("Cache đã có định danh thiết bị; không tự thay thế bằng mã ghép khác.")
        ApiClient(config, cache).enroll(code, machine_fingerprint(), device_name.strip())
        temporary = config_path.with_suffix(".new")
        config.write(temporary)
        temporary.replace(config_path)
    finish_enrollment(config, launch=launch)


def enrollment_window(child_sid: str):
    require_admin()
    import tkinter as tk
    from tkinter import messagebox, ttk
    account = standard_account(child_sid)
    root = tk.Tk()
    root.title("OpenGuard Kids — Kết nối thiết bị")
    root.geometry("500x445")
    root.resizable(False, False)
    root.configure(background="#f4f8f3")
    root.option_add("*Font", "{Segoe UI} 10")
    pane = tk.Frame(root, bg="#f4f8f3", padx=28, pady=24)
    pane.pack(fill="both", expand=True)
    tk.Label(pane, text="OpenGuard Kids", bg="#f4f8f3", fg="#187657", font=("Segoe UI", 19, "bold")).pack(anchor="w")
    tk.Label(pane, text="Ghép máy tính với gia đình", bg="#f4f8f3", fg="#284b3b", font=("Segoe UI", 13)).pack(anchor="w", pady=(14, 7))
    tk.Label(pane, text=f"Tài khoản Windows của trẻ: {account}", wraplength=435, justify="left", bg="#f4f8f3", fg="#5f7768").pack(anchor="w")
    tk.Label(pane, text="Phụ huynh tạo mã trong mục Gia đình và thiết bị.\nMã có hạn 10 phút; ứng dụng luôn hiện biểu tượng ở khay hệ thống.", wraplength=435, justify="left", bg="#f4f8f3", fg="#5f7768").pack(anchor="w", pady=(9, 15))
    tk.Label(pane, text="Tên thiết bị", bg="#f4f8f3", fg="#284b3b").pack(anchor="w")
    device_name = tk.StringVar(value=os.environ.get("COMPUTERNAME", "Máy tính của con"))
    name_entry = ttk.Entry(pane, textvariable=device_name)
    name_entry.pack(fill="x", pady=(3, 9))
    tk.Label(pane, text="Mã ghép đôi 8 ký tự", bg="#f4f8f3", fg="#284b3b").pack(anchor="w")
    code = tk.StringVar()
    code_entry = ttk.Entry(pane, textvariable=code, font=("Consolas", 15), justify="center")
    code_entry.pack(fill="x", pady=(3, 10))
    status = tk.StringVar(value="Chỉ ghép khi phụ huynh đồng ý quản lý thiết bị này.")
    status_label = tk.Label(pane, textvariable=status, wraplength=435, justify="left", bg="#f4f8f3", fg="#5f7768")
    status_label.pack(anchor="w", fill="x", pady=(0, 10))
    row = tk.Frame(pane, bg="#f4f8f3")
    row.pack(fill="x", side="bottom")
    pending = False

    def complete(error=None):
        nonlocal pending
        pending = False
        code.set("")
        submit_button.configure(state="normal")
        code_entry.configure(state="normal")
        name_entry.configure(state="normal")
        if error:
            status.set(error)
            status_label.configure(fg="#9a5c4b")
        else:
            messagebox.showinfo("Đã kết nối gia đình", "Thiết bị đã ghép với phụ huynh. Biểu tượng OpenGuard Kids mở trong phiên của con. Lọc DNS chỉ được bật sau khi phụ huynh chọn kết nối mạng trong phần cấu hình.", parent=root)
            root.destroy()

    def submit():
        nonlocal pending
        if pending:
            return
        existing = default_data_dir() / "config.json"
        if existing.exists():
            config = Config.read(existing)
            if config.child_sid != child_sid:
                return complete("Thiết bị đang thuộc phiên trẻ khác. Không thể thay thế liên kết hiện tại.")
            try:
                finish_enrollment(config)
            except Exception:
                return complete("Liên kết đã được giữ. Chưa khởi động được Service/Tray; hãy chạy Chẩn đoán hoặc kiểm tra tài khoản Windows của trẻ.")
            return complete()
        if not re.fullmatch(r"[A-Z2-9]{8}", code.get().strip().upper()):
            return complete("Nhập đúng 8 ký tự của mã ghép từ Parent Dashboard.")
        pending = True
        pairing_code, computer_name = code.get(), device_name.get()
        submit_button.configure(state="disabled")
        code_entry.configure(state="disabled")
        name_entry.configure(state="disabled")
        status.set("Đang xác minh mã qua kết nối HTTPS…")

        def work():
            try:
                enroll_device(child_sid, pairing_code, computer_name)
                error = None
            except ApiError as reason:
                error = f"Mã ghép chưa được chấp nhận (HTTP {reason.status}). Kiểm tra mã hoặc tạo mã mới trên Parent Dashboard."
            except ValueError as reason:
                error = str(reason)
            except Exception:
                error = "Chưa hoàn tất kết nối. Kiểm tra Internet, chứng chỉ hoặc quyền cài đặt; định danh hiện có được giữ nguyên."
            root.after(0, complete, error)

        threading.Thread(target=work, daemon=True, name="OGK-Visible-Enrollment").start()

    ttk.Button(row, text="Hủy", command=lambda: root.destroy() if not pending else None).pack(side="left")
    submit_button = ttk.Button(row, text="Ghép thiết bị", command=submit)
    submit_button.pack(side="right")
    if (default_data_dir() / "config.json").exists():
        status.set("Thiết bị đã có liên kết. Không cần nhập lại mã; có thể khởi động lại Service và Tray.")
        submit_button.configure(text="Khởi động lại ứng dụng")
    root.protocol("WM_DELETE_WINDOW", lambda: root.destroy() if not pending else None)
    code_entry.focus_set()
    root.mainloop()


def launch_gui(argv=None):
    parser = argparse.ArgumentParser(description="OpenGuard Kids visible Windows companion")
    parser.add_argument("command", nargs="?", choices=["tray", "network-settings"])
    parser.add_argument("--ipc-name", default="OpenGuardKids")
    parser.add_argument("--frontend-dir", type=Path, default=frontend_dir())
    parser.add_argument("--autostart", action="store_true")
    parser.add_argument("--self-test-output", type=Path)
    args = parser.parse_args(argv)
    if args.self_test_output:
        release = public_release()
        args.self_test_output.write_text(json.dumps({"version": release["version"], "public_config_valid": True, "frontend_present": (args.frontend_dir / "index.html").is_file(), "mode": "frozen-smoke-no-host-changes"}), encoding="utf-8")
        return
    if args.command == "network-settings":
        admin = installation_dir() / "OpenGuardKidsAdmin.exe"
        result = ctypes.windll.shell32.ShellExecuteW(None, "runas", str(admin), "network-ui", str(installation_dir()), 1)
        if result <= 32:
            raise RuntimeError("Administrator approval is required to change DNS.")
        return
    import tkinter as tk
    from tkinter import messagebox
    sid = current_sid()
    try:
        standard_account(sid)
    except ValueError as reason:
        if not args.autostart:
            tk_root = tk.Tk(); tk_root.withdraw()
            messagebox.showinfo("Tài khoản Windows của trẻ", str(reason), parent=tk_root)
            tk_root.destroy()
        return
    enrolled = installed_child_sid()
    if enrolled and enrolled != sid:
        if not args.autostart:
            tk_root = tk.Tk(); tk_root.withdraw()
            messagebox.showinfo("Thiết bị đã có liên kết", "Ứng dụng đang được ghép cho tài khoản Windows khác. Liên kết hiện tại được giữ nguyên.", parent=tk_root)
            tk_root.destroy()
        return
    if not enrolled:
        if args.autostart:
            return  # Before pairing, no background monitoring or surprise UAC prompt.
        admin = installation_dir() / "OpenGuardKidsAdmin.exe"
        parameters = subprocess.list2cmdline(["enroll-ui", "--child-sid", sid])
        result = ctypes.windll.shell32.ShellExecuteW(None, "runas", str(admin), parameters, str(installation_dir()), 1)
        if result <= 32:
            raise RuntimeError("Administrator approval is required to pair this device.")
        return
    if args.command != "tray":
        # The IPC peer validator requires an explicit tray command line.
        subprocess.Popen([str(installation_dir() / "OpenGuardKids.exe"), "tray", "--ipc-name", args.ipc_name, "--frontend-dir", str(args.frontend_dir)], cwd=installation_dir())
        return
    instance_guard, already_running = companion_instance_guard(sid)
    try:
        if already_running:
            return
        start_service_for_companion()
        from .tray import ChildTray
        ChildTray(args.ipc_name, args.frontend_dir).run()
    finally:
        if instance_guard is not None:
            instance_guard.Close()
