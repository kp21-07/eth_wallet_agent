"""Local contact book: name -> address, as a `contacts` table in the app's local database
(Config.data_db, default ~/.sawal/sawal.db, mode 0600; see db.py).

How it is used (see pipeline._needs_input / complete_clarification):
  * The agent writes "@<Name>" in an address slot when the user names a person instead of
    giving an address. The model never sees a contact's address, only the name the user typed.
  * Hit  -> the form shows the contact's name AND full address; the user must confirm it.
  * Miss -> the user types the address in the form, and it is saved under that name.

Names are validated (CONTACT_NAME_RE) so a name can never look like an address, placeholder
or "$" variable. Addresses are validated with approval.parse_address and stored checksummed.
DATA_DB="" keeps the book in memory only (used by the tests). import_legacy() moves contacts
from the separate ~/.sawal/contacts.db used before 2026-11-28.
"""

from __future__ import annotations

import os
import re
import sqlite3
import threading
import time

from web3 import Web3

# A letter first, then letters, digits, spaces and . ' _ -; at most 40 characters.
# No "<", ">", "$", "?", "@" or "0x…" hex, so a name can't be confused with any other value.
CONTACT_NAME_RE = re.compile(r"[A-Za-z][A-Za-z0-9 .'_-]{0,39}")


class ContactError(ValueError):
    """Invalid name/address, unknown contact or a name that is already taken."""


def normalise_name(name: str) -> str:
    """Trim and collapse inner whitespace; raise ContactError if the name is not allowed."""
    if not isinstance(name, str):
        raise ContactError("contact name must be text")
    name = " ".join(name.split())
    if not CONTACT_NAME_RE.fullmatch(name):
        raise ContactError("contact names must start with a letter and use only letters, digits, "
                           "spaces and . ' _ - (max 40 characters)")
    return name


class ContactBook:
    def __init__(self, db_path: str | None = None):  # None = in memory
        self._lock = threading.Lock()
        path = db_path or ":memory:"
        if path != ":memory:":
            directory = os.path.dirname(path)
            if directory:
                os.makedirs(directory, mode=0o700, exist_ok=True)
            if not os.path.exists(path):
                # Created 0600 before SQLite opens it: who you pay is private.
                os.close(os.open(path, os.O_CREAT | os.O_WRONLY, 0o600))
        self.path = path
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS contacts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL COLLATE NOCASE UNIQUE,
                wallet_address TEXT NOT NULL,
                added_at REAL
            )
        """)
        # Books made before added_at existed: add the column (old rows show no date).
        if "added_at" not in {row[1] for row in self.conn.execute("PRAGMA table_info(contacts)")}:
            self.conn.execute("ALTER TABLE contacts ADD COLUMN added_at REAL")
        self.conn.commit()
        # name -> True if it is one of your own accounts (set by server.py): names are unique
        # across both books, so "send to savings" can't mean two things.
        self.reserved = None

    def _not_an_account(self, name: str) -> None:
        if self.reserved and self.reserved(name):
            raise ContactError(f"'{name}' is one of your own accounts — pick another name for this contact")

    def add_contact(self, name, address):
        name = normalise_name(name)
        self._not_an_account(name)
        if not isinstance(address, str) or not Web3.is_address(address):
            raise ContactError("Invalid wallet address")
        address = Web3.to_checksum_address(address)
        with self._lock:
            try:
                self.conn.execute("INSERT INTO contacts (name, wallet_address, added_at) VALUES (?, ?, ?)",
                                  (name, address, time.time()))
                self.conn.commit()
            except sqlite3.IntegrityError:
                raise ContactError(f"a contact named '{name}' already exists") from None
        return name, address

    def find_contact(self, name) -> tuple[str, str] | None:
        """(stored name, checksummed address), or None if there is no such contact."""
        try:
            name = normalise_name(name)
        except ContactError:
            return None
        with self._lock:
            row = self.conn.execute("SELECT name, wallet_address FROM contacts WHERE name = ?",
                                    (name,)).fetchone()
        return (row[0], row[1]) if row else None

    def name_for_address(self, address) -> str | None:
        """Name of a saved contact with this address (first by name if several), else None."""
        if not isinstance(address, str) or not Web3.is_address(address):
            return None
        with self._lock:
            row = self.conn.execute("SELECT name FROM contacts WHERE lower(wallet_address) = lower(?) "
                                    "ORDER BY name LIMIT 1", (address,)).fetchone()
        return row[0] if row else None

    def get_contact(self, name):
        found = self.find_contact(name)
        if found is None:
            raise ContactError(f"Contact '{name}' not found")
        return found[1]

    def replace_address(self, name, old_address, new_address) -> tuple[str, str]:
        """Point an existing contact at a new address, but only if it still holds `old_address`
        (the one the user was shown), so a change made meanwhile is never silently overwritten."""
        if not isinstance(new_address, str) or not Web3.is_address(new_address):
            raise ContactError("Invalid wallet address")
        new_address = Web3.to_checksum_address(new_address)
        name = str(name).strip()
        with self._lock:
            cursor = self.conn.execute(
                "UPDATE contacts SET wallet_address = ? WHERE name = ? AND lower(wallet_address) = lower(?)",
                (new_address, name, str(old_address)))
            self.conn.commit()
            row = self.conn.execute("SELECT name FROM contacts WHERE name = ?", (name,)).fetchone()
        if cursor.rowcount == 0:
            raise ContactError(f"contact '{name}' was changed meanwhile" if row else f"Contact '{name}' not found")
        return row[0], new_address

    def update_contact(self, old_name, name, address) -> tuple[str, str]:
        """Rename and/or re-point a contact in one step (the address book's "edit").
        The new name may differ from the old one only in upper/lower case."""
        name = normalise_name(name)
        self._not_an_account(name)
        if not isinstance(address, str) or not Web3.is_address(address):
            raise ContactError("Invalid wallet address")
        address = Web3.to_checksum_address(address)
        with self._lock:
            try:
                cursor = self.conn.execute("UPDATE contacts SET name = ?, wallet_address = ? WHERE name = ?",
                                           (name, address, str(old_name).strip()))
                self.conn.commit()
            except sqlite3.IntegrityError:
                self.conn.rollback()
                raise ContactError(f"a contact named '{name}' already exists") from None
        if cursor.rowcount == 0:
            raise ContactError(f"Contact '{old_name}' not found")
        return name, address

    def delete_contact(self, name):
        with self._lock:
            cursor = self.conn.execute("DELETE FROM contacts WHERE name = ?", (str(name).strip(),))
            self.conn.commit()
        if cursor.rowcount == 0:
            raise ContactError(f"Contact '{name}' not found")

    def import_legacy(self, legacy_path: str) -> int:
        """Copy contacts from an older, separate contacts file into this book (names already
        here win), then rename that file to *.imported so it is kept but not read again.
        Invalid rows are skipped. Returns how many contacts were added."""
        if not legacy_path or not os.path.exists(legacy_path) or os.path.abspath(legacy_path) == os.path.abspath(self.path):
            return 0
        old = sqlite3.connect(legacy_path)
        try:
            rows = old.execute("SELECT name, wallet_address FROM contacts").fetchall()
        except sqlite3.Error:
            rows = []
        finally:
            old.close()
        added = 0
        for name, address in rows:
            try:
                name = normalise_name(name)
            except ContactError:
                continue
            if not isinstance(address, str) or not Web3.is_address(address):
                continue
            with self._lock:
                cur = self.conn.execute("INSERT OR IGNORE INTO contacts (name, wallet_address, added_at) "
                                        "VALUES (?, ?, ?)", (name, Web3.to_checksum_address(address), time.time()))
                self.conn.commit()
            added += cur.rowcount
        os.replace(legacy_path, legacy_path + ".imported")
        return added

    def list_entries(self) -> list[dict]:
        """For the address book page: name, address and when it was added (unix time, or None
        for contacts saved before that was recorded), sorted by name."""
        with self._lock:
            rows = self.conn.execute("SELECT name, wallet_address, added_at FROM contacts ORDER BY name").fetchall()
        return [{"name": n, "address": a, "added_at": t} for n, a, t in rows]

    def list_contacts(self):
        with self._lock:
            return self.conn.execute("SELECT name, wallet_address FROM contacts ORDER BY name").fetchall()

    def close(self):
        with self._lock:
            self.conn.close()
