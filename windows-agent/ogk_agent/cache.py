"""Encrypted SQLite cache with stable, transactionally assigned event batches."""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
import json
import os
import sqlite3
import threading
import uuid

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .policy import EVENT_FIELDS, EVENT_TYPES, timestamp


class Cache:
    def __init__(self, path: Path, key: bytes):
        if len(key) != 32:
            raise ValueError("A 256-bit cache key is required.")
        self._cipher = AESGCM(key)
        self._lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA secure_delete=ON")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value BLOB NOT NULL);
            CREATE TABLE IF NOT EXISTS batches (id TEXT PRIMARY KEY, generation INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS events (
                id TEXT PRIMARY KEY, at TEXT NOT NULL, generation INTEGER NOT NULL,
                batch_id TEXT REFERENCES batches(id), payload BLOB NOT NULL
            );
            CREATE TABLE IF NOT EXISTS rejected_events (
                id TEXT PRIMARY KEY, at TEXT NOT NULL, reason TEXT NOT NULL, payload BLOB NOT NULL
            );
            CREATE TABLE IF NOT EXISTS commands (
                id TEXT PRIMARY KEY, status TEXT NOT NULL, result BLOB NOT NULL
            );
            CREATE TABLE IF NOT EXISTS request_outbox (
                id TEXT PRIMARY KEY, created_at TEXT NOT NULL, state TEXT NOT NULL,
                payload BLOB NOT NULL, error_code TEXT
            );
        """)

    @contextmanager
    def transaction(self):
        with self._lock, self.db:
            yield self.db

    def _encode(self, value, context: str) -> bytes:
        nonce = os.urandom(12)
        encoded = json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        return nonce + self._cipher.encrypt(nonce, encoded, context.encode("utf-8"))

    def _decode(self, value: bytes, context: str):
        return json.loads(self._cipher.decrypt(value[:12], value[12:], context.encode("utf-8")))

    def get(self, key: str, default=None):
        with self._lock:
            row = self.db.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return default if row is None else self._decode(row[0], "setting:" + key)

    def set(self, key: str, value):
        with self.transaction() as db:
            db.execute("INSERT OR REPLACE INTO settings VALUES (?, ?)", (key, self._encode(value, "setting:" + key)))

    def set_many(self, values: dict):
        """Persist related enrollment/policy fields as one durable SQLite commit."""
        encoded = [(key, self._encode(value, "setting:" + key)) for key, value in values.items()]
        with self.transaction() as db:
            db.executemany("INSERT OR REPLACE INTO settings VALUES (?, ?)", encoded)

    def enqueue_request(self, payload: dict) -> dict:
        """A stable ID survives offline restarts and an uncertain HTTP response."""
        request_id = str(uuid.uuid4())
        created = datetime.now(timezone.utc).isoformat()
        value = {**payload, "id": request_id}
        with self.transaction() as db:
            if db.execute("SELECT count(*) FROM request_outbox").fetchone()[0] >= 100:
                raise RuntimeError("Hộp yêu cầu cục bộ đã đầy. Kết nối lại để gửi trước khi tạo yêu cầu mới.")
            db.execute("INSERT INTO request_outbox VALUES (?, ?, 'queued', ?, NULL)", (
                request_id, created, self._encode(value, "request:" + request_id),
            ))
        return {**value, "created_at": created, "status": "pending", "delivery": "queued"}

    def queued_requests(self, limit: int = 100, include_failed: bool = True) -> list[dict]:
        with self._lock:
            rows = self.db.execute(
                "SELECT id, created_at, state, payload, error_code FROM request_outbox "
                + ("" if include_failed else "WHERE state='queued' ")
                + "ORDER BY created_at, rowid LIMIT ?", (limit,),
            ).fetchall()
        return [{
            **self._decode(payload, "request:" + request_id), "created_at": created,
            "status": "pending", "delivery": state,
            **({"delivery_error": error_code} if error_code else {}),
        } for request_id, created, state, payload, error_code in rows]

    def acknowledge_request(self, request_id: str):
        with self.transaction() as db:
            db.execute("DELETE FROM request_outbox WHERE id=?", (request_id,))

    def fail_request(self, request_id: str, code: str):
        with self.transaction() as db:
            db.execute("UPDATE request_outbox SET state='failed', error_code=? WHERE id=?", (code, request_id))

    def enqueue(self, event: dict, generation: int):
        if set(event) != EVENT_FIELDS or event["type"] not in EVENT_TYPES:
            raise ValueError("Activity events must contain only the seven approved metadata fields.")
        timestamp(event["ts"])
        if self.get("purge_pending", False):
            return
        event_id = str(uuid.uuid4())
        with self.transaction() as db:
            db.execute(
                "INSERT INTO events VALUES (?, ?, ?, NULL, ?)",
                (event_id, event["ts"], generation, self._encode(event, "event:" + event_id)),
            )

    def batch(self, generation: int, limit: int = 200, *, since: datetime | None = None) -> dict | None:
        if not 1 <= limit <= 200:
            raise ValueError("Invalid event batch size.")
        with self.transaction() as db:
            cutoff = since.isoformat() if since is not None else None
            pending = db.execute(
                "SELECT id FROM batches WHERE generation = ? AND (? IS NULL OR EXISTS "
                "(SELECT 1 FROM events WHERE batch_id = batches.id AND at >= ?)) ORDER BY rowid LIMIT 1",
                (generation, cutoff, cutoff),
            ).fetchone()
            if pending:
                batch_id = pending[0]
            else:
                ids = db.execute(
                    "SELECT id FROM events WHERE generation = ? AND batch_id IS NULL AND (? IS NULL OR at >= ?) "
                    "ORDER BY rowid LIMIT ?",
                    (generation, cutoff, cutoff, limit),
                ).fetchall()
                if not ids:
                    return None
                batch_id = str(uuid.uuid4())
                db.execute("INSERT INTO batches VALUES (?, ?)", (batch_id, generation))
                db.executemany("UPDATE events SET batch_id = ? WHERE id = ?", [(batch_id, row[0]) for row in ids])
            rows = db.execute("SELECT id, payload FROM events WHERE batch_id = ? ORDER BY rowid", (batch_id,)).fetchall()
        return {
            "batch_id": batch_id, "generation": generation,
            "events": [self._decode(payload, "event:" + event_id) for event_id, payload in rows],
        }

    def acknowledge_batch(self, batch_id: str):
        with self.transaction() as db:
            db.execute("DELETE FROM events WHERE batch_id = ?", (batch_id,))
            db.execute("DELETE FROM batches WHERE id = ?", (batch_id,))

    def isolate_rejected_batch(self, batch_id: str, reason: str):
        """Only after an atomic validation rejection, split without reusing its key."""
        with self.transaction() as db:
            batch = db.execute("SELECT generation FROM batches WHERE id=?", (batch_id,)).fetchone()
            ids = db.execute("SELECT id FROM events WHERE batch_id=? ORDER BY rowid", (batch_id,)).fetchall()
            if batch is None or not ids:
                raise ValueError("Only an assigned, rejected batch can be isolated.")
            if len(ids) == 1:
                db.execute("INSERT INTO rejected_events SELECT id, at, ?, payload FROM events WHERE batch_id=?",
                           (reason, batch_id))
                db.execute("DELETE FROM events WHERE batch_id=?", (batch_id,))
            else:
                middle = len(ids) // 2
                for segment in (ids[:middle], ids[middle:]):
                    replacement = str(uuid.uuid4())
                    db.execute("INSERT INTO batches VALUES (?,?)", (replacement, batch[0]))
                    db.executemany("UPDATE events SET batch_id=? WHERE id=?",
                                   [(replacement, event_id) for (event_id,) in segment])
            db.execute("DELETE FROM batches WHERE id=?", (batch_id,))
            return len(ids)

    def command(self, command_id: str) -> dict | None:
        with self._lock:
            row = self.db.execute("SELECT status, result FROM commands WHERE id = ?", (command_id,)).fetchone()
        return None if row is None else {"status": row[0], "result": self._decode(row[1], "command:" + command_id)}

    def save_command(self, command_id: str, status: str, result: str):
        if status not in {"received", "executed", "failed"}:
            raise ValueError("Invalid command acknowledgment.")
        with self.transaction() as db:
            db.execute("INSERT OR REPLACE INTO commands VALUES (?, ?, ?)", (
                command_id, status, self._encode(result, "command:" + command_id),
            ))

    def complete_command(self, command_id: str, result: str, settings: dict):
        """Commit a non-repeatable local effect and its receipt in one SQLite transaction."""
        with self.transaction() as db:
            for key, value in settings.items():
                db.execute("INSERT OR REPLACE INTO settings VALUES (?, ?)", (key, self._encode(value, "setting:" + key)))
            db.execute("INSERT OR REPLACE INTO commands VALUES (?, 'executed', ?)", (
                command_id, self._encode(result, "command:" + command_id),
            ))

    def begin_purge(self, generation: int):
        """Erase child metadata first; retain encrypted credentials only until purge ACK."""
        credentials = self.get("credentials")
        if credentials and credentials.get("purge_token"):
            credentials = {key: credentials[key] for key in ("device_id", "purge_token")}
        with self.transaction() as db:
            for table in ("events", "batches", "rejected_events", "commands", "request_outbox", "settings"):
                db.execute(f"DELETE FROM {table}")
            for key, value in (("credentials", credentials), ("generation", generation), ("purge_pending", True)):
                db.execute("INSERT INTO settings VALUES (?, ?)", (key, self._encode(value, "setting:" + key)))
        self.compact()

    def finish_purge(self):
        with self.transaction() as db:
            db.execute("DELETE FROM settings")
        self.compact()

    def retain(self, now: datetime | None = None):
        cutoff = (now or datetime.now(timezone.utc)) - timedelta(days=90)
        with self.transaction() as db:
            # Drop a whole old batch so retrying a batch never changes its contents.
            stale = db.execute("SELECT DISTINCT batch_id FROM events WHERE at < ? AND batch_id IS NOT NULL", (cutoff.isoformat(),)).fetchall()
            for (batch_id,) in stale:
                db.execute("DELETE FROM events WHERE batch_id = ?", (batch_id,))
                db.execute("DELETE FROM batches WHERE id = ?", (batch_id,))
            db.execute("DELETE FROM events WHERE at < ? AND batch_id IS NULL", (cutoff.isoformat(),))
            db.execute("DELETE FROM rejected_events WHERE at < ?", (cutoff.isoformat(),))
            db.execute("DELETE FROM request_outbox WHERE created_at < ?", (cutoff.isoformat(),))

    def compact(self):
        with self._lock:
            self.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            self.db.execute("VACUUM")

    def close(self):
        with self._lock:
            self.db.close()
