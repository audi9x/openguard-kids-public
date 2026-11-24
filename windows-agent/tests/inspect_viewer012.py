"""Read-only real installed viewer/window/shortcut probe. Never starts Service."""
from pathlib import Path
from datetime import datetime, timezone
import argparse, json, sys
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'windows-agent'))

def inspect():
    import psutil, win32api, win32com.client, win32gui, win32process
    from ogk_agent.child_window import profile_argument
    from ogk_agent.config import known_folder
    from ogk_agent.viewer_status import service_state
    from ogk_agent.windows import current_sid, process_identity, process_is_elevated, primary_session_sid
    expected = (known_folder(38) / 'OpenGuardKids/OpenGuardKids.exe').resolve()
    sid = current_sid()
    hosts = []
    for process in psutil.process_iter(['exe']):
        try:
            if process.info['exe'] and Path(process.info['exe']).resolve() == expected:
                hosts.append({'pid': process.pid, 'same_user': process_identity(process.pid)[0] == sid,
                              'admin_group_member': process_identity(process.pid)[1],
                              'elevated': process_is_elevated(process.pid),
                              'primary_session_owner': primary_session_sid(process.pid) == sid})
        except (OSError, psutil.Error): pass
    profiles = {(known_folder(28) / 'OpenGuardKids/ChildWindow' / name).resolve() for name in ('EdgeProfile', 'ChromeProfile')}
    windows, auxiliary = [], []
    def observe(hwnd, _):
        if not win32gui.IsWindowVisible(hwnd) or not win32gui.GetClassName(hwnd).startswith('Chrome_WidgetWin_'): return
        try:
            pid = win32process.GetWindowThreadProcessId(hwnd)[1]
            process = psutil.Process(pid)
            value = profile_argument(process.cmdline())
            if not value or Path(value).resolve() not in profiles or process_identity(pid)[0] != sid: return
            if not win32gui.GetWindowText(hwnd).startswith('OpenGuard Kids'):
                title = win32gui.GetWindowText(hwnd).lower()
                auxiliary.append({'hwnd': hwnd, 'pid': pid, 'kind': 'translation' if 'translat' in title else 'other', 'has_owner': bool(win32gui.GetWindow(hwnd, 4))})
                return
            bounds = list(win32gui.GetWindowRect(hwnd))
            work = list(win32api.GetMonitorInfo(win32api.MonitorFromWindow(hwnd, 2))['Work'])
            windows.append({'hwnd': hwnd, 'pid': pid, 'browser': Path(process.exe()).name, 'title': win32gui.GetWindowText(hwnd),
                'visible': True, 'minimized': bool(win32gui.IsIconic(hwnd)), 'bounds': bounds, 'work_area': work,
                'inside_work_area': bounds[0] >= work[0] and bounds[1] >= work[1] and bounds[2] <= work[2] and bounds[3] <= work[3],
                'elevated': process_is_elevated(pid)})
        except (OSError, psutil.Error): pass
    win32gui.EnumWindows(observe, None)
    shell = win32com.client.Dispatch('WScript.Shell')
    links = []
    for label, link in [('Desktop', Path(r'C:\Users\Public\Desktop\OpenGuard Kids.lnk')),
                        ('Start Menu', Path(r'C:\ProgramData\Microsoft\Windows\Start Menu\Programs\OpenGuard Kids\OpenGuard Kids.lnk'))]:
        row = {'name': label, 'exists': link.is_file()}
        if link.is_file():
            shortcut = shell.CreateShortcut(str(link))
            row.update({'target_matches_installed': Path(shortcut.TargetPath).resolve() == expected,
                        'open_ui_argument': shortcut.Arguments == '--open-ui'})
        links.append(row)
    origins = []
    for host in hosts:
        try:
            origins.extend(f'http://127.0.0.1:{entry.laddr.port}' for entry in psutil.Process(host['pid']).net_connections(kind='tcp')
                           if entry.status == psutil.CONN_LISTEN and entry.laddr.ip == '127.0.0.1')
        except (OSError, psutil.Error): pass
    version = win32api.GetFileVersionInfo(str(expected), '\\')
    version_text = '.'.join(str(part) for value in (version['FileVersionMS'], version['FileVersionLS']) for part in (value >> 16, value & 0xffff))
    return {'checked_at': datetime.now(timezone.utc).isoformat(), 'scope': 'Read-only installed native HWND/identity/shortcut metadata; no simulated input or service operation',
            'installed_version': version_text,
            'service_state': service_state(), 'hosts': hosts, 'windows': windows, 'auxiliary_windows': auxiliary, 'shortcuts': links,
            'bridge_origins': sorted(set(origins)), 'service_started_by_test': False}

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--receipt', type=Path, required=True)
    args = parser.parse_args()
    target = args.receipt.resolve()
    assert target.is_relative_to((ROOT / 'docs/testing').resolve()) and not target.exists(), 'Use a new receipt in docs/testing'
    value = inspect()
    target.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(value, ensure_ascii=True))
