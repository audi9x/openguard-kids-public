"""Bounded protected service-phase diagnostics; never records configuration or tokens."""

from datetime import datetime, timezone
import json

from .config import default_data_dir


def service_phase(name: str, error_type: str | None = None):
    try:
        directory = default_data_dir()
        if not directory.is_dir():
            return
        path = directory / "service-bootstrap.log"
        if path.exists() and path.stat().st_size > 131_072:
            previous = directory / "service-bootstrap.previous.log"
            previous.unlink(missing_ok=True)
            path.replace(previous)
        with path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps({"at": datetime.now(timezone.utc).isoformat(), "phase": name, "error_type": error_type}) + "\n")
    except OSError:
        pass
