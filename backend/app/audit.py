"""Append-only audit log shown on the privacy page (GET /api/audit-log).

Rules:
  * never the user's request text, never keys / seeds (find_secrets -> withheld)
  * with redact_logs on (default), addresses and hashes are shortened (0x1234…abcd)
  * saved to the local database (app/db.py) when one is given, so it survives a restart;
    mirrored to the redacting server log
"""

from __future__ import annotations

import threading
import time

from .privacy import find_secrets, get_logger, redact_for_log

log = get_logger("app.audit")

EVENTS = {"PROPOSED", "CLARIFIED", "VALIDATED", "AUTHORISED", "SIGNED", "CONFIRMED", "FAILED",
          "DISCLOSED", "BLOCKED", "POLICY"}


class AuditLog:
    def __init__(self, db=None):
        self._lock = threading.Lock()
        self._db = db
        self._entries: list[dict] = db.load_audit() if db is not None else []
        # toggled by POST /api/privacy/settings; remembered across restarts
        self.redact = bool(db.get_setting("redact_logs", True)) if db is not None else True

    def set_redact(self, on: bool) -> None:
        self.redact = on
        if self._db is not None:
            self._db.set_setting("redact_logs", on)

    def add(self, event: str, ref: str | None, text: str, by: str | None = None) -> None:
        assert event in EVENTS, event
        if find_secrets(text):
            text = "[withheld: possible secret]"
        elif self.redact:
            text = redact_for_log(text)
        now = time.time()
        # "date" is extra (the UI shows "time"): a persisted log spans several days.
        entry = {"time": time.strftime("%H:%M:%S", time.localtime(now)),
                 "date": time.strftime("%Y-%m-%d", time.localtime(now)),
                 "event": event, "ref": ref or "-", "text": text, "by": by}
        with self._lock:
            self._entries.append(entry)
            if self._db is not None:
                self._db.add_audit(now, entry)
        log.debug("audit %s #%s %s", event, entry["ref"], text)

    def entries(self) -> list[dict]:
        with self._lock:
            return list(self._entries)
