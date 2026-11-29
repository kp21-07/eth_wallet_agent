"""Append-only audit log shown on the privacy page (GET /api/audit-log).

Never holds request text, keys or seeds. With redact_logs on (default), addresses and
hashes are shortened. Saved to the local database when one is given.
"""

from __future__ import annotations

import threading
import time
from contextvars import ContextVar

from .privacy import find_secrets, get_logger, redact_for_log

log = get_logger("app.audit")

# The chat request ("flow") an entry belongs to. server.py sets it around each request, so
# the history can group a judge check, a node disclosure and the payment they led to, even
# though those entries have different refs (session id vs proposal id).
current_flow: ContextVar[str | None] = ContextVar("audit_flow", default=None)

EVENTS = {"PROPOSED", "CLARIFIED", "VALIDATED", "AUTHORISED", "SIGNED", "CONFIRMED", "FAILED",
          "DISCLOSED", "BLOCKED", "POLICY"}


class AuditLog:
    def __init__(self, db=None):
        self._lock = threading.Lock()
        self._db = db
        self._entries: list[dict] = db.load_audit() if db is not None else []
        # toggled on the privacy page; remembered across restarts
        self.redact = bool(db.get_setting("redact_logs", True)) if db is not None else True

    def set_redact(self, on: bool) -> None:
        self.redact = on
        if self._db is not None:
            self._db.set_setting("redact_logs", on)

    def add(self, event: str, ref: str | None, text: str, by: str | None = None,
            disclosed: list[dict] | None = None) -> None:
        """`disclosed`: for DISCLOSED entries, who learned what, by category (never raw values):
        [{"party", "where", "level", "seen": [...]}]. The privacy page sums these per party."""
        assert event in EVENTS, event
        if find_secrets(text):
            text = "[withheld: possible secret]"
        elif self.redact:
            text = redact_for_log(text)
        now = time.time()
        # "date" because a persisted log spans several days
        entry = {"time": time.strftime("%H:%M:%S", time.localtime(now)),
                 "date": time.strftime("%Y-%m-%d", time.localtime(now)),
                 "ts": round(now, 3),  # exact order, also across days
                 "event": event, "ref": ref or "-", "text": text, "by": by}
        if current_flow.get():
            entry["flow"] = current_flow.get()
        if disclosed:
            entry["disclosed"] = disclosed
        with self._lock:
            self._entries.append(entry)
            if self._db is not None:
                self._db.add_audit(now, entry)
        log.debug("audit %s #%s %s", event, entry["ref"], text)

    def entries(self) -> list[dict]:
        with self._lock:
            return list(self._entries)
