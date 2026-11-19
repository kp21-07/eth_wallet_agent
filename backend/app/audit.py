"""Append-only audit log shown on the privacy page (GET /api/audit-log).

Rules:
  * never the user's request text, never keys / seeds (find_secrets -> withheld)
  * with redact_logs on (default), addresses and hashes are shortened (0x1234…abcd)
  * kept in memory for now (lost on restart) and mirrored to the redacting server log
"""

from __future__ import annotations

import threading
import time

from .privacy import find_secrets, get_logger, redact_for_log

log = get_logger("app.audit")

EVENTS = {"PROPOSED", "CLARIFIED", "VALIDATED", "AUTHORISED", "SIGNED", "CONFIRMED", "FAILED",
          "DISCLOSED", "BLOCKED", "POLICY"}


class AuditLog:
    def __init__(self):
        self._lock = threading.Lock()
        self._entries: list[dict] = []
        self.redact = True  # toggled by POST /api/privacy/settings

    def add(self, event: str, ref: str | None, text: str, by: str | None = None) -> None:
        assert event in EVENTS, event
        if find_secrets(text):
            text = "[withheld: possible secret]"
        elif self.redact:
            text = redact_for_log(text)
        entry = {"time": time.strftime("%H:%M:%S"), "event": event, "ref": ref or "-", "text": text, "by": by}
        with self._lock:
            self._entries.append(entry)
        log.debug("audit %s #%s %s", event, entry["ref"], text)

    def entries(self) -> list[dict]:
        with self._lock:
            return list(self._entries)
