"""Explicit authorized installed browser test launcher; never changes DNS or policy."""
from pathlib import Path
import ctypes
import base64
import argparse
import json
import os
import shutil
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'windows-agent/tests'))
from host_lab_session import account, launch_child


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--peer-only', action='store_true')
    parser.add_argument('--firefox', action='store_true', help='Official Playwright Firefox, retaining normal browser protections')
    parser.add_argument('--output', type=Path, help='Versioned receipt path; existing historical results stay unchanged')
    parser.add_argument('--agent011-forms', action='store_true')
    args = parser.parse_args()
    if not ctypes.windll.shell32.IsUserAnAdmin():
        raise RuntimeError('Elevated authorized lab launcher required')
    child = account()
    profile = Path('C:/Users') / child['username']
    # Secondary logon otherwise inherits the administrator's TEMP/LOCALAPPDATA.
    # Scope these variables to the disposable child's profile for browser startup.
    os.environ.update(USERPROFILE=str(profile), LOCALAPPDATA=str(profile / 'AppData/Local'),
                      APPDATA=str(profile / 'AppData/Roaming'), TEMP=str(profile / 'AppData/Local/Temp'),
                      TMP=str(profile / 'AppData/Local/Temp'), OGK_EXPLICIT_CHILD_LAB='1')
    if args.firefox:
        os.environ['OGK_INSTALLED_LAB_BROWSER'] = 'firefox'
        os.environ['PLAYWRIGHT_BROWSERS_PATH'] = str(ROOT / 'windows-agent/.tmp/playwright-browsers')
    name = 'installed-child-peer' if args.peer_only else 'installed-browser'
    output = profile / ('AppData/Local/OpenGuardKids/' + name + '-results.json')
    output.unlink(missing_ok=True)
    node = Path(shutil.which('node'))
    script = ROOT / ('scripts/test-installed-child-peer.mjs' if args.peer_only else 'scripts/test-installed-child.mjs')
    def quote(value):
        return "'" + str(value).replace("'", "''") + "'"
    command = ('& ' + quote(node) + ' ' + quote(script) + ' ' + quote(output)
               + ' --authorize-installed-child' + (' --firefox' if args.firefox else '')
               + (' --agent011-forms' if args.agent011_forms else '')
               + ' 2> ' + quote(str(output) + '.stderr.log'))
    encoded = base64.b64encode(command.encode('utf-16le')).decode('ascii')
    pid = launch_child(Path(os.environ['WINDIR']) / 'System32/WindowsPowerShell/v1.0/powershell.exe',
                       ['-NoProfile', '-NonInteractive', '-EncodedCommand', encoded])
    deadline = time.monotonic() + 55
    while not output.exists() and time.monotonic() < deadline:
        time.sleep(.5)
    target = args.output or ROOT / ('docs/testing/agent-' + name + '-results.json')
    if output.exists():
        target.write_bytes(output.read_bytes())
    else:
        target.write_text(json.dumps({'passed': False, 'error': 'Child browser test did not produce a receipt', 'pid': pid}))
        error_log = Path(str(output) + '.stderr.log')
        if error_log.exists():
            (ROOT / '.tmp/child-browser-private-error.log').write_bytes(error_log.read_bytes())


if __name__ == '__main__':
    main()
