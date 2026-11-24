"""Shared frozen entry; SCM, elevated administration and visible GUI stay separate."""

from pathlib import Path
import ctypes
import json
import sys
import re
import traceback
from datetime import datetime, timezone


def safe_companion_error():
    """User-session diagnostics only, without local variables, headers or tokens."""
    from ogk_agent.config import known_folder
    path = known_folder(28) / "OpenGuardKids" / "companion-error.log"
    trace = traceback.format_exc()
    trace = re.sub(r"eyJ[A-Za-z0-9._-]+", "[REDACTED]", trace)
    trace = re.sub(r"sb(?:p|_secret|_publishable)_[A-Za-z0-9._-]+", "[REDACTED]", trace)
    trace = re.sub(r"(?i)(?:ogk_session|ogk_child|access_token|refresh_token|purge_token|csrf_token)\s*[=:]\s*[^\s,;]+", "[REDACTED]", trace)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and path.stat().st_size > 262_144:
        path.with_suffix(".previous.log").unlink(missing_ok=True)
        path.replace(path.with_suffix(".previous.log"))
    with path.open("a", encoding="utf-8") as stream:
        stream.write(datetime.now(timezone.utc).isoformat() + "\n" + trace + "\n")
    return str(path)


def main():
    name = Path(sys.executable).stem.lower()
    if "--version" in sys.argv:
        if sys.stdout:
            print("OpenGuard Kids 0.1.0")
        return
    if name == "openguardkidsservice":
        if "--self-test" in sys.argv:
            from ogk_agent.config import public_release
            import servicemanager
            value = public_release()
            print(json.dumps({"version": value["version"], "service_module_loaded": True, "host_changes": False}))
            return
        from ogk_agent.diagnostics import service_phase
        service_phase("frozen-service-entry")
        from ogk_agent.service import main as service_main
        service_phase("service-module-imported")
        try:
            service_main()
        except BaseException as error:
            service_phase("service-entry-failed", type(error).__name__)
            raise
    elif name == "openguardkidsadmin":
        from ogk_agent.cli import main as admin_main
        admin_main()
    else:
        from ogk_agent.enrollment import launch_gui
        try:
            launch_gui()
        except Exception:
            try:
                log_path = safe_companion_error()
            except Exception:
                log_path = "Nhật ký phiên người dùng chưa ghi được."
            ctypes.windll.user32.MessageBoxW(None, "Chưa mở được OpenGuard Kids. Kiểm tra Service và tài khoản Windows chuẩn đã ghép.\n\nChi tiết chẩn đoán (không chứa mã ghép hoặc token):\n" + log_path, "OpenGuard Kids", 0x10)
            raise SystemExit(1) from None


if __name__ == "__main__":
    main()
