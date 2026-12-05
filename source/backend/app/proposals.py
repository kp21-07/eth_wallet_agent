"""Approval requests ("proposals") and structured clarifications waiting for the user.

A proposal stores the exact unsigned tx the approval layer built. The UI only sends back an id
and the typed amount, never tx fields, so the user can't approve one thing and sign another.

Lifecycle: pending -> authorised -> submitted -> confirmed | failed
  authorised -> pending   wallet error / user rejected / nonce-gap tx dropped
  authorised -> stuck     nonce-gap tx could not be dropped
  authorised -> mismatch  the wallet signed something else
  pending -> cancelled    cancelled or expired
Each authorisation is single-use. Spending limits run in begin_authorise via `guard`.

With a Database every change is written through and loaded back at startup; server.py
re-links each proposal with its chat card (`relink`).
"""

from __future__ import annotations

import hashlib
import json
import secrets
import threading
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Callable

from .approval import ProposedTx

# ╔═══════════════════════════════════════════════════════════════╗
# ║                           PROPOSALS                           ║
# ╚═══════════════════════════════════════════════════════════════╝

PROPOSAL_TTL = 15 * 60  # seconds a proposal stays valid


def action_hash(tx: dict) -> str:
    """Hash of the canonical unsigned tx. Recomputed at authorise time."""
    canon = json.dumps(tx, sort_keys=True, separators=(",", ":"))
    return "0x" + hashlib.sha256(canon.encode()).hexdigest()


class ProposalError(Exception):
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


@dataclass
class Proposal:
    id: str
    session_id: str
    tx: dict                      # unsigned, hex-encoded wallet request
    action_hash: str
    model_args: dict              # what the model proposed (placeholders, raw strings)
    recipient_source: str | None  # the recipient's Redactor source: "user", "external:<src>", ...
    tainted: bool
    warning: str | None           # shown to the user (amber); informational, not a gate
    checks: list[dict]
    message: dict = field(default_factory=dict)  # the chat message dict (kept in sync)
    status: str = "pending"
    created_at: float = field(default_factory=time.time)
    tx_hash: str | None = None
    # Set when authorised, cleared when back to pending. While set it counts toward the daily limit.
    authorised_at: float | None = None
    flow: str | None = None       # the chat request that created it (groups its history)
    kind: str = "transfer"        # "transfer" | "token_transfer" | "approve" | "swap"
    depends_on: str | None = None  # a swap's approval: it can be authorised only once that is confirmed
    # What a swap / token transfer was built from (tokens, amounts, quote, minimum, recipient):
    # shown, and compared with the decoded tx.
    details: dict = field(default_factory=dict)
    # Wei this counts toward the ETH spending limits. None: the tx value (an ETH transfer).
    # A swap or token transfer: the ETH worth of what it sells or sends, at the price when it was
    # built (exactly the value when that is ETH). An approval: 0, it moves nothing.
    spend_wei: int | None = None

    @property
    def expired(self) -> bool:
        return time.time() > self.created_at + PROPOSAL_TTL

    @property
    def spend(self) -> int:
        return int(self.tx["value"], 16) if self.spend_wei is None else self.spend_wei


class ProposalStore:
    def __init__(self, db=None, on_change: Callable[[str], None] | None = None):
        self._lock = threading.Lock()
        self._items: dict[str, Proposal] = {}
        self._db = db
        # Called with the session id after a status change (the chat card changed too).
        self.on_change = on_change
        if db is not None:
            for data in db.load_proposals():
                p = Proposal(**data)
                self._items[p.id] = p

    def save(self, p: Proposal) -> None:
        if self._db is not None:
            self._db.save_proposal(asdict(p))

    def all(self) -> list[Proposal]:
        with self._lock:
            return list(self._items.values())

    def relink(self, p: Proposal, message: dict) -> None:
        """After loading, share the chat's message dict again so status updates reach the chat.
        The copy saved with the proposal is the newest, so it wins."""
        message.update(p.message)
        p.message = message

    def add(self, **kw: Any) -> Proposal:
        pid = secrets.token_hex(4)
        p = Proposal(id=pid, action_hash=action_hash(kw["tx"]), **kw)
        with self._lock:
            self._items[pid] = p
            self.save(p)
        return p

    def get(self, pid: str) -> Proposal:
        p = self._items.get(pid)
        if p is None:
            raise ProposalError("unknown proposal", 404)
        return p

    def set_status(self, p: Proposal, status: str) -> None:
        p.status = status
        p.message["status"] = status
        # Back to pending: nothing was sent, so it no longer counts toward the daily limit.
        if status == "pending":
            p.authorised_at = None
        self.save(p)
        if self.on_change is not None:
            self.on_change(p.session_id)

    # Wei committed since `since`, for the daily limit: every proposal authorised in the window
    # (even if not signed yet, or cancelled after authorising) except "failed", since a reverted
    # tx moves no ETH. Caller holds self._lock; spent_since() is the locked form.
    def _spent_since(self, since: float, exclude: str | None = None, sender: str | None = None,
                     chain_id: int | None = None) -> int:
        """Wei committed since `since`, by one sending account (or all of them), on one chain (or
        all): test ETH spent on anvil doesn't count against Sepolia's limit, nor the other way."""
        return sum(p.spend for p in self._items.values()
                   if p.id != exclude and p.authorised_at is not None and p.authorised_at >= since
                   and p.status != "failed" and (sender is None or p.tx["from"].lower() == sender.lower())
                   and (chain_id is None or p.tx["chainId"] == chain_id))

    def spent_since(self, since: float, exclude: str | None = None, sender: str | None = None,
                    chain_id: int | None = None) -> int:
        with self._lock:
            return self._spent_since(since, exclude, sender, chain_id)

    def begin_authorise(self, pid: str, guard: Callable[[Proposal, Callable[..., int]], None] | None = None,
                        window: float = 24 * 3600) -> Proposal:
        """Atomically move pending -> authorised (single-use).

        `guard(p, spent)` runs inside the lock and raises ProposalError to refuse, so two
        parallel requests can't both pass the daily limit. spent(sender=None) = wei already
        committed in the window by that account (None = all accounts), this proposal excluded.
        """
        with self._lock:
            p = self.get(pid)
            if p.status == "cancelled":
                raise ProposalError("this proposal was cancelled", 409)
            if p.status in ("signed", "submitted", "confirmed", "failed", "mismatch"):
                raise ProposalError("this approval was already used", 409)
            if p.status == "stuck":
                raise ProposalError("a previous attempt is stuck in the node's queue and could still execute; "
                                    "cancel it in MetaMask first", 409)
            if p.status == "authorised":
                raise ProposalError("this proposal is already waiting for the wallet", 409)
            if p.expired:
                self.set_status(p, "cancelled")
                raise ProposalError("this proposal expired — ask again", 410)
            if action_hash(p.tx) != p.action_hash:
                raise ProposalError("stored transaction was modified (hash mismatch)", 409)
            if guard is not None:  # spending limits (server.py)
                since = time.time() - window
                guard(p, lambda sender=None: self._spent_since(since, p.id, sender, p.tx["chainId"]))
            p.authorised_at = time.time()  # from now on it counts toward the daily limit
            self.set_status(p, "authorised")  # saved before we answer
            return p


# ╔═══════════════════════════════════════════════════════════════╗
# ║                   STRUCTURED CLARIFICATIONS                   ║
# ╚═══════════════════════════════════════════════════════════════╝

CLARIFICATION_TTL = 15 * 60


@dataclass
class Clarification:
    id: str
    session_id: str
    plan: list            # ProposedTx list with "?" in the missing slots
    fields: list[dict]
    tainted: bool
    message: dict = field(default_factory=dict)  # the chat message (kept in sync)
    status: str = "open"  # open -> answering -> answered | expired
    created_at: float = field(default_factory=time.time)
    flow: str | None = None  # the request that asked: its answer continues the same flow

    @property
    def expired(self) -> bool:
        return time.time() > self.created_at + CLARIFICATION_TTL


class ClarificationStore:
    def __init__(self, db=None, on_change: Callable[[str], None] | None = None):
        self._lock = threading.Lock()
        self._items: dict[str, Clarification] = {}
        self._db = db
        self.on_change = on_change  # see ProposalStore.on_change
        if db is not None:
            for data in db.load_clarifications():
                data["plan"] = [ProposedTx(**tx) for tx in data["plan"]]
                c = Clarification(**data)
                if c.status == "answering":  # stopped mid-answer: let the user retry
                    c.status = "open"
                    c.message["status"] = "open"
                self._items[c.id] = c

    def save(self, c: Clarification) -> None:
        if self._db is not None:
            self._db.save_clarification(asdict(c))

    def all(self) -> list[Clarification]:
        with self._lock:
            return list(self._items.values())

    def relink(self, c: Clarification, message: dict) -> None:
        message.update(c.message)  # includes the status (reset to "open" on load if needed)
        c.message = message

    def session_of(self, cid: str) -> str | None:
        c = self._items.get(cid)
        return c.session_id if c else None

    def remove_session(self, sid: str) -> int:
        """Forget a deleted chat's questions (the database rows go with Database.delete_session)."""
        with self._lock:
            gone = [cid for cid, c in self._items.items() if c.session_id == sid]
            for cid in gone:
                del self._items[cid]
        return len(gone)

    def add(self, **kw: Any) -> Clarification:
        c = Clarification(id="c" + secrets.token_hex(4), **kw)
        with self._lock:
            self._items[c.id] = c
            self.save(c)
        return c

    def _set(self, c: Clarification, status: str) -> None:
        c.status = status
        c.message["status"] = status
        self.save(c)
        if self.on_change is not None:
            self.on_change(c.session_id)

    def take(self, cid: str, session_id: str | None = None) -> Clarification:
        """Atomically claim an open clarification (single-use; no double submit)."""
        with self._lock:
            c = self._items.get(cid)
            if c is None or (session_id and c.session_id != session_id):
                raise ProposalError("unknown clarification", 404)
            if c.status == "answered":
                raise ProposalError("this question was already answered", 409)
            if c.status == "answering":
                raise ProposalError("this answer is already being processed", 409)
            if c.expired or c.status == "expired":
                self._set(c, "expired")
                raise ProposalError("this question expired — please ask again", 410)
            self._set(c, "answering")
            return c

    def expire_open(self, session_id: str) -> list[Clarification]:
        """Close every open form in a session (the user moved on). Returns the closed ones."""
        with self._lock:  # same lock as take(): a form being submitted right now is left alone
            closing = [c for c in self._items.values() if c.session_id == session_id and c.status == "open"]
            for c in closing:
                self._set(c, "expired")
        return closing

    def reopen(self, c: Clarification) -> None:
        """An invalid value: let the user correct it and submit again."""
        self._set(c, "open")

    def done(self, c: Clarification) -> None:
        self._set(c, "answered")
