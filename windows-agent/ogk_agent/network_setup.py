"""Visible, explicit DNS adapter selection with rollback; never enabled by install."""

import json
import tkinter as tk
from tkinter import messagebox, ttk

from .config import Config, default_data_dir
from .installation import require_admin
from .ipc import request
from .windows import DNSAdapters


def network_window():
    require_admin()
    directory = default_data_dir()
    root = tk.Tk()
    root.title("OpenGuard Kids — Cấu hình DNS")
    root.geometry("560x450")
    root.minsize(500, 400)
    root.configure(background="#f4f8f3")
    root.option_add("*Font", "{Segoe UI} 10")
    pane = tk.Frame(root, bg="#f4f8f3", padx=25, pady=25)
    pane.pack(fill="both", expand=True)
    tk.Label(pane, text="Lọc DNS trên máy của con", bg="#f4f8f3", fg="#187657", font=("Segoe UI", 17, "bold")).pack(anchor="w")
    tk.Label(pane, text="Chỉ bật sau khi đã ghép thiết bị và biểu tượng Tray đang hiện. Chọn đúng kết nối vật lý cần lọc. Cấu hình DNS cũ được lưu trước khi thay đổi.", bg="#f4f8f3", fg="#5f7768", wraplength=500, justify="left").pack(anchor="w", pady=(12, 15))
    status = tk.StringVar(value="Chưa thay đổi DNS. Có thể khôi phục cấu hình đã lưu ở bất kỳ lúc nào.")
    selections = []
    try:
        raw = DNSAdapters._powershell("$ErrorActionPreference='Stop'; @(Get-NetAdapter | Where-Object { $_.Status -eq 'Up' -and $_.HardwareInterface } | Select-Object ifIndex,Name,InterfaceDescription) | ConvertTo-Json -Compress")
        values = json.loads(raw) if raw else []
        values = values if isinstance(values, list) else [values]
        for adapter in values:
            value = tk.BooleanVar(value=False)
            ttk.Checkbutton(pane, text=f"{adapter['Name']} — {adapter['InterfaceDescription']}", variable=value).pack(anchor="w", pady=5)
            selections.append((int(adapter["ifIndex"]), value))
        if not values:
            status.set("Không tìm thấy adapter vật lý đang hoạt động. Không thay đổi DNS.")
    except Exception:
        status.set("Chưa đọc được danh sách kết nối. Không thay đổi DNS; hãy kiểm tra quyền Administrator.")

    def enable():
        indexes = [index for index, variable in selections if variable.get()]
        if not indexes:
            return status.set("Chọn ít nhất một kết nối mạng cần dùng DNS của OpenGuard Kids.")
        if not messagebox.askyesno("Xác nhận thay đổi DNS", "Các kết nối đã chọn sẽ dùng DNS tại 127.0.0.1/::1. Agent lưu cấu hình cũ và khôi phục nếu proxy/Tray bị lỗi. Chỉ tiếp tục trên máy được phép quản lý.", parent=root):
            return
        try:
            config = Config.read(directory / "config.json")
            state = request(config.ipc_name, {"op": "status"})
            if not state.get("management_active"):
                raise RuntimeError("Visible companion is not active.")
            DNSAdapters(directory / "dns-adapters.json").enable(indexes)
            status.set("Đã bật DNS cho đúng kết nối đã chọn. Cấu hình cũ đã lưu; có thể khôi phục bên dưới.")
        except Exception:
            status.set("Chưa bật được DNS. Kiểm tra Tray/Service, port53 và kết nối mạng. Nếu snapshot còn tồn tại, chọn Khôi phục DNS; không xóa snapshot bằng tay.")

    def restore():
        try:
            DNSAdapters(directory / "dns-adapters.json").restore()
            status.set("Đã khôi phục cấu hình DNS được Agent lưu. Không thay đổi kết nối khác.")
        except Exception:
            status.set("Khôi phục DNS chưa hoàn tất. Giữ nguyên Agent và snapshot; chạy lệnh dns-restore trong terminal Administrator để chẩn đoán.")

    tk.Label(pane, textvariable=status, wraplength=500, justify="left", bg="#f4f8f3", fg="#5f7768").pack(anchor="w", pady=(20, 10))
    row = tk.Frame(pane, bg="#f4f8f3")
    row.pack(fill="x", side="bottom")
    ttk.Button(row, text="Khôi phục DNS", command=restore).pack(side="left")
    ttk.Button(row, text="Bật DNS cho kết nối đã chọn", command=enable).pack(side="right")
    root.mainloop()
