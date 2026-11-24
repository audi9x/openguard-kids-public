"""Run isolated Agent checks and save their actual result without touching host DNS."""

from datetime import datetime, timezone
from pathlib import Path
import json
import os
import sys
import tempfile
import unittest

root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(root))
temporary = root / ".tmp"
temporary.mkdir(exist_ok=True)
os.environ.update(TEMP=str(temporary), TMP=str(temporary), TMPDIR=str(temporary))
tempfile.tempdir = str(temporary)
suite = unittest.defaultTestLoader.discover(str(root / "tests"))
started = datetime.now(timezone.utc)
result = unittest.TextTestRunner(verbosity=2).run(suite)
output = {
    "started_at": started.isoformat(),
    "finished_at": datetime.now(timezone.utc).isoformat(),
    "python": sys.version.split()[0],
    "tests_run": result.testsRun,
    "failures": len(result.failures),
    "errors": len(result.errors),
    "skipped": len(result.skipped),
    "passed": result.wasSuccessful(),
    "scope": "Isolated core, encrypted SQLite, real UDP/TCP loopback DNS with controlled upstream, HTTPS certificate-pin test and Child bridge. Counter time is simulated deterministically.",
    "not_verified": [
        "Windows Service installation and SCM crash recovery",
        "Visible Tray and LockWorkStation in a standard child Windows session",
        "Host DNS adapter changes and recovery on Windows 10/11",
        "Supabase Realtime command latency under five seconds",
        "Real public-domain DNS acceptance and browser SafeSearch enforcement",
        "Full deployed Parent-Agent offline and deletion synchronization",
    ],
    "failed_cases": [str(case) for case, _ in result.failures + result.errors],
}
(root / "tests" / "test-results.json").write_text(json.dumps(output, indent=2) + "\n", encoding="utf-8")
sys.exit(0 if result.wasSuccessful() else 1)
