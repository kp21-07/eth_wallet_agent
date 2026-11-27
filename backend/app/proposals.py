"""Approval requests ("proposals") waiting for the user.

A proposal stores the EXACT unsigned transaction the approval layer built. The UI
only ever sends back an id + the typed amount, never transaction fields, so the
user cannot be tricked into approving one thing while another is executed.

Lifecycle:  pending -> authorised -> submitted -> confirmed | failed
            (authorised -> pending again on wallet error or a dropped nonce-gap tx;
             -> stuck if a nonce-gap tx could not be dropped; -> mismatch if the wallet changed the tx)
               |  ^          |
               |  +----------+  (wallet error / user rejected in MetaMask)
               +-> cancelled / expired
Each authorisation is single-use; a signed proposal can never be authorised again.
Spending limits are enforced in begin_authorise through the `guard` callback (see server.py).

Persistence: given a Database (app/db.py), every change is written through (inside the same lock
as the change for authorisations, so "spent today" is on disk before the tx goes to the wallet)
and everything is loaded back at startup. The chat card of a proposal is the same dict as the
message in the session; server.py re-links them after loading (see `relink`).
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
    recipient_source: str | None  # "user" | "external:<src>"
    tainted: bool
    warning: str | None           # shown to the user (amber); informational, not a gate
    checks: list[dict]
    message: dict = field(default_factory=dict)  # the chat message dict (kept in sync)
    status: str = "pending"
    created_at: float = field(default_factory=time.time)
    tx_hash: str | None = None
    # Set when authorised, cleared when back to pending. While set, the value counts toward
    # the daily limit (see ProposalStore._spent_since).
    authorised_at: float | None = None

    @property
    def expired(self) -> bool:
        return time.time() > self.created_at + PROPOSAL_TTL


class ProposalStore:
    def __init__(self, db=None, on_change: Callable[[str], None] | None = None):
        self._lock = threading.Lock()
        self._items: dict[str, Proposal] = {}
        self._db = db
        # Called with the session id after a status change: the chat card (message) changed too,
        # so server.py saves that session.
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
        """After loading: share the session's message dict again so status updates reach the chat.
        The copy saved with the proposal is written on every change, so it wins over the chat's."""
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
        # Back to pending (wallet rejected, nonce-gap tx dropped): nothing was sent, so it no
        # longer counts toward the daily limit. It counts again if re-authorised.
        if status == "pending":
            p.authorised_at = None
        self.save(p)
        if self.on_change is not None:
            self.on_change(p.session_id)

    # Wei committed since `since`, for the daily limit. Every proposal authorised in the window
    # counts (submitted, confirmed, stuck, mismatch, and cancelled after authorising, since the
    # wallet may still have sent it) except "failed": a reverted tx moves no ETH. Authorised but
    # not yet signed counts too, or two payments approved back to back could each pass alone
    # and together exceed the limit. Caller holds self._lock; spent_since() is the locked form.
    def _spent_since(self, since: float, exclude: str | None = None) -> int:
        return sum(int(p.tx["value"], 16) for p in self._items.values()
                   if p.id != exclude and p.authorised_at is not None and p.authorised_at >= since
                   and p.status != "failed")

    def spent_since(self, since: float, exclude: str | None = None) -> int:
        with self._lock:
            return self._spent_since(since, exclude)

    def begin_authorise(self, pid: str, guard: Callable[[Proposal, int], None] | None = None,
                        window: float = 24 * 3600) -> Proposal:
        """Atomically move pending -> authorised (single-use).

        `guard(p, spent_wei)` runs inside the lock, just before the status change, and
        raises ProposalError to refuse. The limit check and the status change must be one
        atomic step, otherwise two parallel requests could both pass the daily limit.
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
                guard(p, self._spent_since(time.time() - window, exclude=p.id))
            p.authorised_at = time.time()  # from now on it counts toward the daily limit
            self.set_status(p, "authorised")  # saves: the reservation is on disk before we answer
            return p


# ── structured clarifications (a partial plan waiting for the user's form) ──

CLARIFICATION_TTL = 15 * 60


@dataclass
class Clarification:
    id: str
    session_id: str
    plan: list            # ProposedTx with "?" in the missing slots (placeholder form)
    fields: list[dict]
    tainted: bool
    message: dict = field(default_factory=dict)  # the chat message (kept in sync)
    status: str = "open"  # open -> answering -> answered | expired
    created_at: float = field(default_factory=time.time)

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
                if c.status == "answering":  # the backend stopped mid-answer: let the user retry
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
        message.update(c.message)  # includes the status ("answering" was reset to "open" on load)
        c.message = message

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

    def reopen(self, c: Clarification) -> None:
        """An invalid value: let the user correct it and submit again."""
        self._set(c, "open")

    def done(self, c: Clarification) -> None:
        self._set(c, "answered")
