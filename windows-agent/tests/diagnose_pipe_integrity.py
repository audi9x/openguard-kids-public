"""Read the installed lab pipe security descriptor; no permissions are changed."""

from pathlib import Path
import ctypes
import json
import sys

ROOT = Path(__file__).resolve().parents[2]


def main():
    if not ctypes.windll.shell32.IsUserAnAdmin():
        raise RuntimeError("Read-only installed pipe diagnosis requires an elevated lab token")
    import win32con
    import win32file
    import win32security
    import pywintypes
    path = r"\\.\pipe\OpenGuardKids"
    report = {"scope": "Read-only descriptor of exact installed OpenGuardKids pipe", "changed": False}
    handle = None
    try:
        handle = win32file.CreateFile(path, win32con.READ_CONTROL, 0, None, win32con.OPEN_EXISTING, 0, None)
        flags = win32security.DACL_SECURITY_INFORMATION | 0x10  # LABEL_SECURITY_INFORMATION
        security = win32security.GetSecurityInfo(handle, win32security.SE_KERNEL_OBJECT, flags)
        report["sddl"] = win32security.ConvertSecurityDescriptorToStringSecurityDescriptor(security, 1, flags)
        report["read"] = True
    except pywintypes.error as error:
        report["read"] = False
        report["winerror"] = error.winerror
    finally:
        if handle is not None:
            handle.Close()
    (ROOT / ".tmp/host-pipe-security.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(report))
    return 0 if report.get("read") else 1


if __name__ == "__main__":
    raise SystemExit(main())
