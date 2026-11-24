"""Resume an interrupted upgrade's saved selection in the verified child session."""

import json
import logging
from pathlib import Path
from .windows import DNSAdapters

PENDING_NAME = "upgrade-dns-pending.json"


def save_pending(directory: Path, state):
    if not state:
        return
    # The parent ProgramData folder is SYSTEM/Administrator-only. Values are
    # exactly the previously managed GUID/index selection, never new DNS IPs.
    destination = directory / PENDING_NAME
    temporary = destination.with_suffix(".pending")
    temporary.write_text(json.dumps({"schema": 1, "adapters": state}), encoding="utf-8")
    temporary.replace(destination)


def resume_once(runtime, directory: Path):
    pending = directory / PENDING_NAME
    if not pending.exists() or not runtime.dns_management_allowed():
        return False
    value = json.loads(pending.read_text(encoding="utf-8"))
    if value.get("schema") != 1 or not isinstance(value.get("adapters"), list):
        raise ValueError("Invalid protected upgrade DNS continuation.")
    # Service checks the primary WTS child session independently of Tray, and
    # excludes other active users from machine-wide DNS. Also check physical/link
    # identity and actual healthy IPv4/IPv6 UDP/TCP port53 responses.
    # Use the runtime's SAME adapter lock: service shutdown's restore must run
    # after any in-flight resume, never before a separate helper re-enables DNS.
    adapters = runtime.adapters
    with adapters._lock:
        if runtime.stopped.is_set() or not runtime.dns_management_allowed():
            return False
        adapters.resume_managed_state(value["adapters"])
        pending.unlink()
    runtime.notice("Đã tiếp tục lọc website", "Cấu hình DNS trước khi cập nhật đã tiếp tục trong phiên Windows của trẻ đã ghép.", key="upgrade-dns-resumed")
    return True


def watch_pending(runtime, directory: Path):
    while not runtime.stopped.wait(.5):
        try:
            if resume_once(runtime, directory):
                return
        except (OSError, RuntimeError, ValueError):
            logging.warning("Pending upgrade DNS continuation could not complete. Saved selection was retained.")
            runtime.notice("Lọc DNS chưa tiếp tục", "Cấu hình DNS gốc vẫn được giữ. Phụ huynh có thể mở Cấu hình và khôi phục DNS để tự kiểm tra và thử lại.", key="upgrade-dns-pending")
            return  # Keep the saved state; do not repeatedly mutate adapters.
