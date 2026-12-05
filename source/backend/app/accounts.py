"""Your accounts: the addresses you can send FROM, each with a name ("main", "savings").

An account is added only with proof that you hold its key: a message signed in MetaMask from
that account (EIP-191 personal_sign, no gas). The proof is stored and checked again on load, so
an account added by editing the database by hand is ignored. One account is the primary: it is
used when a request names no sender ("$ACTIVE_WALLET").

Names are shared with the contact book: a name is either one of your accounts or a contact,
never both (see `reserved`), so "send to savings" can never mean two things.
Stored in the same SQLite file as the contacts (sawal.db); None = in memory (tests).
"""

from __future__ import annotations

import logging
import os
import sqlite3
import threading
import time
from collections.abc import Callable

from eth_account import Account
from eth_account.messages import encode_defunct
from web3 import Web3

from .contacts import ContactError, normalise_name

log = logging.getLogger("app.accounts")

PROOF_HEADER = "sawal account ownership"
OLD_PROOF_HEADER = "efw account ownership"  # proofs signed under the old "efw" name are still accepted


class AccountError(ContactError):
    """A bad name, address or proof; the message is shown to the user as-is."""


def proof_message(name: str, address: str) -> str:
    """The exact text the account signs to prove it is yours (the frontend builds the same)."""
    return f"{PROOF_HEADER}\naccount: {Web3.to_checksum_address(address)}\nname: {name}"


def _check_proof(address: str, message: str, signature: str) -> None:
    lines = str(message).split("\n")
    if len(lines) != 3 or lines[0] not in (PROOF_HEADER, OLD_PROOF_HEADER) or not lines[1].startswith("account: "):
        raise AccountError("the ownership message has the wrong format")
    if lines[1][len("account: "):].lower() != address.lower():
        raise AccountError("the ownership message is for a different account")
    try:
        signer = Account.recover_message(encode_defunct(text=message), signature=signature)
    except Exception:
        raise AccountError("invalid signature") from None
    if signer.lower() != address.lower():
        raise AccountError(f"the message was signed by {signer[:6]}…{signer[-4:]}, not by this account — "
                           "switch MetaMask to the account you are adding")


def _address(value) -> str:
    if not isinstance(value, str) or not Web3.is_address(value.strip()):
        raise AccountError("Invalid wallet address")
    return Web3.to_checksum_address(value.strip())


class AccountBook:
    def __init__(self, db_path: str | None = None):
        self._lock = threading.Lock()
        path = db_path or ":memory:"
        if path != ":memory:":
            directory = os.path.dirname(path)
            if directory:
                os.makedirs(directory, mode=0o700, exist_ok=True)
            if not os.path.exists(path):
                os.close(os.open(path, os.O_CREAT | os.O_WRONLY, 0o600))
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS accounts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL COLLATE NOCASE UNIQUE,
                address TEXT NOT NULL COLLATE NOCASE UNIQUE,
                is_primary INTEGER NOT NULL DEFAULT 0,
                added_at REAL,
                proof_message TEXT NOT NULL,
                proof_signature TEXT NOT NULL,
                removed INTEGER NOT NULL DEFAULT 0
            )
        """)
        self.conn.commit()
        # name -> True if the contact book already uses it (set by server.py).
        self.reserved: Callable[[str], bool] | None = None
        self._drop_unproven()

    def _drop_unproven(self) -> None:
        """Ignore rows whose stored proof no longer checks out (edited by hand)."""
        with self._lock:
            rows = self.conn.execute("SELECT id, address, proof_message, proof_signature FROM accounts").fetchall()
        for row_id, address, message, signature in rows:
            try:
                _check_proof(address, message, signature)
            except AccountError as e:
                log.warning("account %s… ignored: its ownership proof is invalid (%s)", address[:6], e)
                with self._lock:
                    self.conn.execute("DELETE FROM accounts WHERE id = ?", (row_id,))
                    self.conn.commit()
        self._ensure_primary()

    def _ensure_primary(self) -> None:
        with self._lock:
            if self.conn.execute("SELECT 1 FROM accounts WHERE is_primary = 1 AND removed = 0").fetchone() is None:
                self.conn.execute("UPDATE accounts SET is_primary = 1 WHERE id = "
                                  "(SELECT id FROM accounts WHERE removed = 0 ORDER BY added_at, id LIMIT 1)")
                self.conn.commit()

    # ── reading ─────────────────────────────────────────────────────────────

    def list_entries(self) -> list[dict]:
        with self._lock:
            rows = self.conn.execute("SELECT name, address, is_primary, added_at FROM accounts WHERE removed = 0 "
                                     "ORDER BY is_primary DESC, name").fetchall()
        return [{"name": n, "address": a, "primary": bool(p), "added_at": t} for n, a, p, t in rows]

    def find(self, name) -> dict | None:
        try:
            name = normalise_name(name)
        except ContactError:
            return None
        return next((e for e in self.list_entries() if e["name"].lower() == name.lower()), None)

    def by_address(self, address) -> dict | None:
        if not isinstance(address, str) or not Web3.is_address(address):
            return None
        return next((e for e in self.list_entries() if e["address"].lower() == address.lower()), None)

    def primary(self) -> dict | None:
        return next((e for e in self.list_entries() if e["primary"]), None)

    def ever_proven(self, address) -> bool:
        """Was this address ever proven to be yours (also after removing it)? A policy it signed
        while it was your account stays valid."""
        with self._lock:
            return self.conn.execute("SELECT 1 FROM accounts WHERE lower(address) = lower(?)",
                                     (str(address),)).fetchone() is not None

    def is_empty(self) -> bool:
        return not self.list_entries()

    def name_taken(self, name: str) -> bool:
        return self.find(name) is not None

    # ── changing ────────────────────────────────────────────────────────────

    def _check_name(self, name, ignore: str | None = None) -> str:
        name = normalise_name(name)
        if self.reserved and self.reserved(name):
            raise AccountError(f"'{name}' is already a contact — pick another name for this account")
        existing = self.find(name)
        if existing and (ignore is None or existing["name"].lower() != ignore.lower()):
            raise AccountError(f"you already have an account named '{existing['name']}'")
        return name

    def add(self, name, address, message: str, signature: str) -> dict:
        address = _address(address)
        name = self._check_name(name)
        existing = self.by_address(address)
        if existing:
            raise AccountError(f"this address is already your account '{existing['name']}'")
        _check_proof(address, message, signature)
        with self._lock:
            first = self.conn.execute("SELECT COUNT(*) FROM accounts WHERE removed = 0").fetchone()[0] == 0
            # Re-adding an address you removed earlier brings its row back.
            self.conn.execute("DELETE FROM accounts WHERE removed = 1 AND lower(address) = lower(?)", (address,))
            try:
                self.conn.execute("INSERT INTO accounts (name, address, is_primary, added_at, proof_message, "
                                  "proof_signature) VALUES (?, ?, ?, ?, ?, ?)",
                                  (name, address, int(first), time.time(), message, signature))
                self.conn.commit()
            except sqlite3.IntegrityError:
                raise AccountError(f"an account named '{name}' already exists") from None
        return self.find(name)

    def update(self, old_name, name, address=None, message: str | None = None,
               signature: str | None = None) -> dict:
        """Rename an account and/or point it at another address (which needs a new proof)."""
        current = self.find(old_name)
        if current is None:
            raise AccountError(f"Account '{old_name}' not found")
        name = self._check_name(name, ignore=current["name"])
        address = _address(address) if address else current["address"]
        moving = address.lower() != current["address"].lower()
        if moving:  # checked before taking the lock (by_address takes it too)
            other = self.by_address(address)
            if other:
                raise AccountError(f"this address is already your account '{other['name']}'")
            if not message or not signature:
                raise AccountError("a new address must be confirmed by signing in MetaMask from it")
            _check_proof(address, message, signature)
        with self._lock:
            if not moving:
                self.conn.execute("UPDATE accounts SET name = ? WHERE name = ?", (name, current["name"]))
            else:
                self.conn.execute("DELETE FROM accounts WHERE removed = 1 AND lower(address) = lower(?)", (address,))
                self.conn.execute("UPDATE accounts SET name = ?, address = ?, proof_message = ?, "
                                  "proof_signature = ? WHERE name = ?",
                                  (name, address, message, signature, current["name"]))
            self.conn.commit()
        return self.find(name)

    def set_primary(self, name) -> dict:
        found = self.find(name)
        if found is None:
            raise AccountError(f"Account '{name}' not found")
        with self._lock:
            self.conn.execute("UPDATE accounts SET is_primary = (name = ?)", (found["name"],))
            self.conn.commit()
        return self.find(name)

    def delete(self, name) -> None:
        found = self.find(name)
        if found is None:
            raise AccountError(f"Account '{name}' not found")
        # Kept as removed (not deleted): limits it signed while it was yours stay valid.
        with self._lock:
            self.conn.execute("UPDATE accounts SET removed = 1, is_primary = 0, name = '~removed-' || id "
                              "WHERE name = ?", (found["name"],))
            self.conn.commit()
        self._ensure_primary()
