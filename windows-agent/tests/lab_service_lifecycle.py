"""Explicit installed Service restart and visible-companion stop acceptance."""
from datetime import datetime, timezone
from pathlib import Path
import argparse
import ctypes
import json
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'windows-agent'))
sys.path.insert(0, str(ROOT / 'windows-agent/tests'))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['restart', 'stop-tray'])
    parser.add_argument('--authorize-host-lab', action='store_true', required=True)
    args = parser.parse_args()
    if not ctypes.windll.shell32.IsUserAnAdmin():
        raise RuntimeError('Explicit elevated host lab required')
    from ogk_agent.config import Config, default_data_dir
    from ogk_agent.ipc import request
    from host_lab_session import account, require_primary_child_session
    import win32serviceutil
    import win32service
    config = Config.read(default_data_dir() / 'config.json')
    if config.child_sid != account()['sid'] or (default_data_dir() / 'dns-adapters.json').exists():
        raise RuntimeError('Only the exact disposable installed Agent with no DNS mutation may be tested')
    if args.action == 'restart':
        # Refuse secondary RunAs before touching either SCM stop or start.
        require_primary_child_session(config.child_sid)
    report = {'checked_at': datetime.now(timezone.utc).isoformat(), 'action': args.action,
              'scope': 'Actual installed Service and authenticated standard-user Tray; no OS reboot or forced crash', 'checks': []}
    stage = 'read initial status'
    try:
        before = request(config.ipc_name, {'op': 'status'})
        assert before['management_active']
        if args.action == 'restart':
            started = time.monotonic()
            win32serviceutil.StopService('OpenGuardKids')
            win32serviceutil.WaitForServiceStatus('OpenGuardKids', win32service.SERVICE_STOPPED, 30)
            report['checks'].append({'name': 'Installed Service stops gracefully', 'passed': True, 'seconds': round(time.monotonic() - started, 3)})
            win32serviceutil.StartService('OpenGuardKids')
            win32serviceutil.WaitForServiceStatus('OpenGuardKids', win32service.SERVICE_RUNNING, 20)
            deadline = time.monotonic() + 20
            after = {}
            while time.monotonic() < deadline:
                try:
                    after = request(config.ipc_name, {'op': 'status'})
                    if after.get('management_active') and after.get('online'):
                        break
                except OSError:
                    pass
                time.sleep(.5)
            assert after.get('management_active') and after.get('online')
            assert after['device_id'] == before['device_id']
            assert after['used_seconds'] >= before['used_seconds']
            assert after['effective_limit_seconds'] == before['effective_limit_seconds']
            report['checks'].append({'name': 'Same device, durable counter and grant recovered; visible Tray reconnects and Cloud online', 'passed': True})
        else:
            stage = 'validate actual Tray'
            import win32gui, win32process, win32con
            import psutil
            from ogk_agent.windows import process_identity
            tray = json.loads((ROOT / '.tmp/host-lab-tray.json').read_text())
            process = psutil.Process(tray['pid'])
            assert process_identity(process.pid) == (config.child_sid, False)
            assert Path(process.exe()).resolve() == Path('C:/Program Files/OpenGuardKids/OpenGuardKids.exe').resolve()
            handles = []
            win32gui.EnumWindows(lambda hwnd, _: handles.append(hwnd) if win32process.GetWindowThreadProcessId(hwnd)[1] == process.pid else None, None)
            assert handles
            for hwnd in handles:
                win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
            # Missing visible Tray intentionally exits the Service and closes
            # IPC. Verify that lifecycle through SCM and the durable cache.
            stage = 'verify Service stopped after actual Tray close'
            win32serviceutil.WaitForServiceStatus('OpenGuardKids', win32service.SERVICE_STOPPED, 30)
            assert not psutil.pid_exists(process.pid)
            from lab_remote_command import ProtectedCacheReader
            cache = ProtectedCacheReader(default_data_dir())
            counter = cache.setting('counter')
            time.sleep(4)
            assert cache.setting('counter') == counter
            assert win32serviceutil.QueryServiceStatus('OpenGuardKids')[1] == win32service.SERVICE_STOPPED
            assert not (default_data_dir() / 'dns-adapters.json').exists()
            report['checks'].append({'name': 'Closing actual Tray stops Service and durable counter; no DNS snapshot remains', 'passed': True})
    except Exception as error:
        report['checks'].append({'name': args.action + ' acceptance', 'passed': False, 'stage': stage, 'error_type': type(error).__name__, 'windows_error_code': getattr(error, 'winerror', None)})
    (ROOT / ('docs/testing/agent-host-' + args.action + '-results.json')).write_text(json.dumps(report, indent=2))
    return 0 if report['checks'] and all(row['passed'] for row in report['checks']) else 1


if __name__ == '__main__':
    raise SystemExit(main())
