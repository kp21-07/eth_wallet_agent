"""Local persistence: one SQLite file on the user's machine (Config.data_db, default ~/.sawal/sawal.db).

Stored, and why:
  * sessions: messages, placeholder map and the agent's redacted history, to continue a chat
    (deleting a chat removes these and its questions, then compacts the file: delete_session)
  * proposals: the unsigned tx and its status; also the spending history behind the daily limit
  * clarifications: partial plans waiting for the user's form
  * audit: the audit log shown on the privacy page
  * settings: the log-redaction toggle, settings-page values (runtime_config.py), setup state
  * contacts, accounts: tables owned by contacts.py and accounts.py
Never stored: keys or seed phrases, fetched web pages.

The file is mode 0600. DATA_DB="" disables persistence: every method is then a no-op.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from typing import Any

from .privacy import get_logger

log = get_logger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id         TEXT PRIMARY KEY,
    seq        INTEGER NOT NULL,          -- creation order (sidebar order)
    title      TEXT NOT NULL,
    created_at REAL NOT NULL,
    messages   TEXT NOT NULL,             -- JSON list of chat messages
    redactor   TEXT NOT NULL,             -- JSON placeholder map (Redactor.to_dict)
    history    TEXT NOT NULL              -- JSON agent turn pairs (redacted text only)
);
CREATE TABLE IF NOT EXISTS proposals (
    id            TEXT PRIMARY KEY,
    session_id    TEXT NOT NULL,
    status        TEXT NOT NULL,
    authorised_at REAL,
    created_at    REAL NOT NULL,
    data          TEXT NOT NULL           -- JSON of the full Proposal
);
CREATE TABLE IF NOT EXISTS clarifications (
    id         TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    status     TEXT NOT NULL,
    created_at REAL NOT NULL,
    data       TEXT NOT NULL              -- JSON of the full Clarification
);
CREATE TABLE IF NOT EXISTS audit (
    seq   INTEGER PRIMARY KEY AUTOINCREMENT,
    ts    REAL NOT NULL,
    entry TEXT NOT NULL                   -- JSON audit entry as returned by GET /api/audit-log
);
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL                   -- JSON
);
"""


def _dumps(value: Any) -> str:
    return json.dumps(value, separators=(",", ":"))


class Database:
    """Thread-safe write-through store. `path` "" or None = disabled (all calls are no-ops)."""

    def __init__(self, path: str | None):
        self.path = path or None
        self._lock = threading.Lock()
        self._conn: sqlite3.Connection | None = None
        if self.path is None:
            return
        if self.path != ":memory:":
            directory = os.path.dirname(self.path)
            if directory:
                os.makedirs(directory, mode=0o700, exist_ok=True)
            if not os.path.exists(self.path):
                # Create it as 0600 before SQLite opens it: chats and addresses are private.
                os.close(os.open(self.path, os.O_CREAT | os.O_WRONLY, 0o600))
        self._conn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.executescript(SCHEMA)
        log.info("persistence: %s", self.path)

    @property
    def enabled(self) -> bool:
        return self._conn is not None

    def _exec(self, sql: str, params: tuple = ()) -> None:
        if self._conn is None:
            return
        with self._lock:
            self._conn.execute(sql, params)

    def _rows(self, sql: str) -> list[tuple]:
        if self._conn is None:
            return []
        with self._lock:
            return self._conn.execute(sql).fetchall()

    def close(self) -> None:
        if self._conn is not None:
            with self._lock:
                self._conn.close()
                self._conn = None

    # ╔═══════════════════════════════════════════════════════════════╗
    # ║                            SESSIONS                           ║
    # ╚═══════════════════════════════════════════════════════════════╝

    def save_session(self, sid: str, seq: int, title: str, created_at: float, messages: list,
                     redactor: dict, history: list) -> None:
        self._exec(
            "INSERT INTO sessions (id, seq, title, created_at, messages, redactor, history) "
            "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET title=excluded.title, "
            "messages=excluded.messages, redactor=excluded.redactor, history=excluded.history",
            (sid, seq, title, created_at, _dumps(messages), _dumps(redactor), _dumps(history)))

    def load_sessions(self) -> list[dict]:
        return [{"id": r[0], "seq": r[1], "title": r[2], "created_at": r[3], "messages": json.loads(r[4]),
                 "redactor": json.loads(r[5]), "history": json.loads(r[6])}
                for r in self._rows("SELECT id, seq, title, created_at, messages, redactor, history "
                                    "FROM sessions ORDER BY seq")]

    def delete_session(self, sid: str) -> None:
        """Delete a chat's content: its row (messages, placeholder map, agent history) and its
        questions (they hold the values the user typed). Its proposals and audit entries stay.

        Then the file is compacted. A deleted row would otherwise survive in free pages, older
        copies from earlier saves too, and in the WAL file until the next checkpoint. So:
        checkpoint (WAL -> file, WAL truncated), VACUUM (file rebuilt from live rows only),
        checkpoint again (VACUUM itself goes through the WAL)."""
        if self._conn is None:
            return
        with self._lock:
            self._conn.execute("DELETE FROM sessions WHERE id = ?", (sid,))
            self._conn.execute("DELETE FROM clarifications WHERE session_id = ?", (sid,))
            self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            self._conn.execute("VACUUM")
            self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")

    # ╔═══════════════════════════════════════════════════════════════╗
    # ║                  PROPOSALS AND CLARIFICATIONS                 ║
    # ╚═══════════════════════════════════════════════════════════════╝

    def save_proposal(self, data: dict) -> None:
        self._exec(
            "INSERT INTO proposals (id, session_id, status, authorised_at, created_at, data) "
            "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET status=excluded.status, "
            "authorised_at=excluded.authorised_at, data=excluded.data",
            (data["id"], data["session_id"], data["status"], data["authorised_at"], data["created_at"],
             _dumps(data)))

    def load_proposals(self) -> list[dict]:
        return [json.loads(r[0]) for r in self._rows("SELECT data FROM proposals ORDER BY created_at")]

    def save_clarification(self, data: dict) -> None:
        self._exec(
            "INSERT INTO clarifications (id, session_id, status, created_at, data) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET status=excluded.status, data=excluded.data",
            (data["id"], data["session_id"], data["status"], data["created_at"], _dumps(data)))

    def load_clarifications(self) -> list[dict]:
        return [json.loads(r[0]) for r in self._rows("SELECT data FROM clarifications ORDER BY created_at")]

    # ╔═══════════════════════════════════════════════════════════════╗
    # ║                           AUDIT LOG                           ║
    # ╚═══════════════════════════════════════════════════════════════╝

    def add_audit(self, ts: float, entry: dict) -> None:
        self._exec("INSERT INTO audit (ts, entry) VALUES (?, ?)", (ts, _dumps(entry)))

    def load_audit(self) -> list[dict]:
        return [json.loads(r[0]) for r in self._rows("SELECT entry FROM audit ORDER BY seq")]

    # ╔═══════════════════════════════════════════════════════════════╗
    # ║                            SETTINGS                           ║
    # ╚═══════════════════════════════════════════════════════════════╝

    def set_setting(self, key: str, value: Any) -> None:
        self._exec("INSERT INTO settings (key, value) VALUES (?, ?) "
                   "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, _dumps(value)))

    def get_setting(self, key: str, default: Any = None) -> Any:
        if self._conn is None:
            return default
        with self._lock:
            row = self._conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return json.loads(row[0]) if row else default
