"""Read-only exact installed-pipe identity/label diagnosis; no credentials printed."""
from pathlib import Path
import ctypes
import json
import sys
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "windows-agent"))


def main():
    import win32security, win32api, win32con, win32pipe
    from ogk_agent.config import Config, default_data_dir
    config = Config.read(default_data_dir() / "config.json")
    token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
    sid = win32security.ConvertSidToStringSid(win32security.GetTokenInformation(token, win32security.TokenUser)[0]); token.Close()
    result = {"elevated": bool(ctypes.windll.shell32.IsUserAnAdmin()), "caller_sid": sid, "configured_child_sid": config.child_sid, "checks": []}
    for information in (win32security.DACL_SECURITY_INFORMATION, 0x10):
        try:
            descriptor = win32security.GetNamedSecurityInfo(r"\\.\pipe\OpenGuardKids", win32security.SE_FILE_OBJECT, information)
            text = win32security.ConvertSecurityDescriptorToStringSecurityDescriptor(descriptor, 1, information)
            result["checks"].append({"security_information": information, "descriptor": text})
        except Exception as error:
            result["checks"].append({"security_information": information, "error_code": getattr(error, "winerror", None)})
    try:
        reply = json.loads(win32pipe.CallNamedPipe(r"\\.\pipe\OpenGuardKids", b'{"op":"status"}', 2_097_152, 3000))
        result["call"] = {"management_active": reply.get("management_active"), "online": reply.get("online")}
    except Exception as error:
        result["call"] = {"error_code": getattr(error, "winerror", None), "error_type": type(error).__name__}
    (ROOT / "docs/testing/agent-pipe-access-diagnostic.json").write_text(json.dumps(result, indent=2))


if __name__ == "__main__": main()
