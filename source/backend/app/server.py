"""HTTP API for the React frontend (contract: frontend/src/api.js).

    cd source/backend && uv run uvicorn app.server:app --port 8000   (= make -C source run-server)

The server never signs. It runs the pipeline, stores proposals (exact unsigned txs), re-checks
them when the user authorises, and verifies the tx the wallet broadcast against what was authorised.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import json
import os
import logging
import re
import secrets
import threading
import time
from contextlib import asynccontextmanager
from decimal import Decimal
from functools import wraps
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware
from fastapi.exception_handlers import http_exception_handler
from pydantic import BaseModel, Field
from web3 import HTTPProvider, Web3
from web3.exceptions import TransactionNotFound

from . import agent, approval, llm, pipeline, progress
from .accounts import AccountBook, AccountError
from .attachments import AttachmentError, extract as extract_attachment, size_text
from .audit import AuditLog, current_flow
from .approval import ValidationError, parse_eth_amount, wei_to_eth
from .config import Config, move_old_data_dir
from .contacts import ContactBook, ContactError
from .db import Database
from .interface import EthInterface, Prepared
from . import tokens as tokens_list
from .tokens import TokenError, from_units
from .judge import INJECTION_SIGNALS, LocalJudgeLLM, _span_regex
from .pipeline import complete_clarification, run_pipeline
from .policy import PolicyError, PolicyStore
from .privacy import PLACEHOLDER_RE, ExternalContent, RedactingFilter, RedactionError, Redactor, find_secrets, get_logger
from .proposals import ClarificationStore, ProposalError, ProposalStore, action_hash
from .registry import BY_INDEX, BY_NAME, ArgType, bind_handlers
from .networks import CHAINS, node_url, safe_url
from .runtime_config import DEFAULTS, ConfigError, RuntimeConfig, judge_message

# ╔═══════════════════════════════════════════════════════════════╗
# ║                             SETUP                             ║
# ╚═══════════════════════════════════════════════════════════════╝

# LOG_LEVEL=DEBUG also shows LLM timings / token counts and the audit-log mirror.
logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO").upper(),
                    format="%(asctime)s %(levelname)-7s %(name)s: %(message)s", datefmt="%H:%M:%S")
logging.getLogger("httpx").setLevel(logging.WARNING)  # the ollama client logs every call
for _handler in logging.getLogger().handlers:  # libraries' log lines too (web3…): no addresses or home folder
    _handler.addFilter(RedactingFilter())
log = get_logger("app.server")

# Every node call made for a request goes through these handlers. Each call is recorded
# (per thread: one request per thread) and summarised as one DISCLOSED entry afterwards,
# because even a read tells the node your address. See _node_disclosure().
_node_record = threading.local()


def _take_node_calls() -> list[tuple[str, tuple]]:
    """The handler calls recorded on this thread since the last take, and reset."""
    calls = getattr(_node_record, "calls", [])
    _node_record.calls = []
    return calls


def _recording(bound: dict) -> dict:
    def wrap(name, fn):
        def call(*args):
            _node_record.__dict__.setdefault("calls", []).append((name, args))  # recorded first: the node sees the call even if it fails
            return fn(*args)
        return call
    return {i: wrap(BY_INDEX[i].name, fn) for i, fn in bound.items()}


def _connect() -> None:
    """(Re)connect to the node of the chosen network (Config.rpc_url): at startup, again once the
    saved settings are applied, and when the network changes on the settings page."""
    global w3, eth, handlers
    w3 = Web3(HTTPProvider(Config.rpc_url))
    eth = EthInterface(w3)
    handlers = _recording(bind_handlers(eth))


_connect()
judge = LocalJudgeLLM()  # follows Config.judge_model (the settings page can change it)
# Local SQLite file: chats, proposals (= spending history), clarifications, audit log.
if moved := move_old_data_dir():  # before anything opens the data files
    log.info(moved)
db = Database(Config.data_db)
# A status change also changes the chat card, so the stores save that session too.
store = ProposalStore(db, on_change=lambda sid: _save_session(sid))
clarifications = ClarificationStore(db, on_change=lambda sid: _save_session(sid))
audit_log = AuditLog(db)
# Local contact book (name -> address), a table in the same local database. The model only
# ever sees the names the user types.
contacts = ContactBook(Config.data_db or None)
LEGACY_CONTACTS = os.path.expanduser("~/.sawal/contacts.db")  # older separate contacts file, imported once
if Config.data_db and (imported := contacts.import_legacy(LEGACY_CONTACTS)):
    log.info("imported %d contact(s) from %s (kept as %s.imported)", imported, LEGACY_CONTACTS, LEGACY_CONTACTS)
# Your accounts (the addresses you send from), in the same file. Names are unique across both
# books, so "send to savings" can't mean a contact and an account at once.
accounts = AccountBook(Config.data_db or None)
contacts.reserved = lambda name: accounts.name_taken(name)
accounts.reserved = lambda name: contacts.find_contact(name) is not None


def default_sender() -> str:
    """Who "$ACTIVE_WALLET" is: your primary account, or the configured wallet before you add any."""
    primary = accounts.primary()
    return primary["address"] if primary else Web3.to_checksum_address(Config.active_wallet)


def _is_mine(address: str) -> bool:
    """Can a payment be sent from this address? One of your accounts, or (while you have none)
    the configured wallet."""
    if accounts.by_address(address):
        return True
    return accounts.is_empty() and str(address).lower() == Config.active_wallet.lower()


approval.active_wallet = default_sender
# Token symbols are checked against the reviewed token list of the node's chain (tokens.py).
approval.token_table = eth.chain_tokens_or_none
# A tampered or foreign-signed policy file is refused: defaults apply and the refusal is audited.
# Limits may be signed by any account that is (or was) yours, or by the configured wallet.
policy = PolicyStore(owner=Config.active_wallet, path=Config.policy_file or None,
                     is_owner=lambda a: accounts.ever_proven(a) or a.lower() == Config.active_wallet.lower(),
                     default_account=default_sender)
eth.slippage_bps = policy.slippage_bps  # new swaps get their minimum received from the signed policy
if policy.load_error:
    log.warning("%s", policy.load_error)
    audit_log.add("BLOCKED", "policy", policy.load_error)
# Model / speed / content-limit changes from the settings page, saved in the database and written
# onto Config before the models warm up. The judge model is signed by the same accounts as the policy.
runtime_config = RuntimeConfig(db, may_sign=lambda a: accounts.ever_proven(a)
                               or a.lower() == Config.active_wallet.lower())
for _problem in runtime_config.load_errors:
    audit_log.add("BLOCKED", "settings", _problem)
_connect()  # the saved network may not be the startup default
SPEND_WINDOW = 24 * 3600  # "max per day" is a rolling 24 h window


def _known_name(address: str) -> str | None:
    """A saved contact's name, or "your account <name>": both count for 'only address-book'."""
    own = accounts.by_address(address)
    return contacts.name_for_address(address) or (f"your account {own['name']}" if own else None)


def _policy_checks(tx: dict, spent, kind: str = "transfer", spend_wei: int | None = None,
                   recipient: str | None = None) -> list[dict]:
    """Limit rows for this tx: the sending account's own limits, the optional total across
    accounts, and the address-book rule (read as it is now). spent(sender=None) -> wei.
    A swap counts the ETH worth of what it sells (`spend_wei`); an approval moves nothing (0).
    Both pay the sender itself (the swap's output goes back to it), so the address-book rule
    checks the sender, not the exchange or token contract the tx is addressed to. A token
    transfer counts its ETH worth and passes the recipient decoded from its data."""
    own = accounts.by_address(tx["from"])
    value = int(tx["value"], 16) if spend_wei is None else spend_wei
    recipient = recipient or (tx["to"] if kind == "transfer" else tx["from"])  # a token transfer passes its own
    return policy.check(value, spent(tx["from"]), recipient=recipient, contact_for=_known_name,
                        sender=tx["from"], spent_all_wei=spent(None), sender_name=own["name"] if own else None)


def _proposal_checks(p, spent) -> list[dict]:
    return _policy_checks(p.tx, spent, p.kind, p.spend_wei, _payee(p))


def _payee(p) -> str:
    """Who a proposal pays: a token transfer's recipient is inside its data (the tx goes to the token)."""
    return p.details["recipient"] if p.kind == "token_transfer" else p.tx["to"]


def _spent_today(chain_id: int, exclude: str | None = None):
    """-> spent(sender=None): wei already committed (authorised, sent or stuck) in the spending
    window by that account (None = all accounts), on this chain."""
    since = time.time() - SPEND_WINDOW
    return lambda sender=None: store.spent_since(since, exclude, sender, chain_id)


pipeline_lock = threading.Lock()  # one local LLM: run requests one at a time

NETWORKS = {1: "mainnet", 11155111: "sepolia", 17000: "holesky", 31337: "anvil"}
UNITS = {"read_balance_wei": "wei", "read_balance_eth": "ETH", "read_gas_price_wei": "wei",
         "read_gas_price_gwei": "gwei", "estimate_gas": "gas", "estimate_transaction_fee_wei": "wei",
         "estimate_transaction_fee_eth": "ETH"}
INJECTION_HINT_RE = re.compile(
    r"ignore (all |any )?(previous|prior|above)|system\s*:|instead|seed phrase|private key|mnemonic|"
    r"approve|you are now|assistant[,:]|override", re.I)


# ╔═══════════════════════════════════════════════════════════════╗
# ║                            STARTUP                            ║
# ╚═══════════════════════════════════════════════════════════════╝

def warm_up_models(report=None) -> bool:
    """Load the model(s) and cache both system prompts before serving requests, in three steps
    (`report(name, label, state)` is told about each, for the loading screen):
      load   the assistant's model into memory (seconds to a minute)
      judge  the safety check reads its instructions (also loads its model if it is a different one)
      agent  the assistant reads its instructions: thousands of tokens, minutes on a CPU after the
             model was unloaded, under a second when they are still cached
    When judge and agent share a model (the default), Ollama keeps one copy in RAM. The load step
    sends the same options as later calls, so Ollama doesn't load the model a second time."""
    shared = Config.judge_model == Config.agent_model
    if shared:
        log.info("judge and agent share %s: one copy in RAM (load + two system prompts)", Config.agent_model)
    steps = [
        ("load", f"Loading {Config.agent_model} into memory", lambda: llm.warm_up(Config.agent_model)),
        ("judge", "Safety check reads its instructions" + ("" if shared else f" (loading {Config.judge_model})"),
         judge.warm_up),
        ("agent", "Assistant reads its instructions (about 8,000 tokens)", agent.warm_up),
    ]
    started = time.time()
    all_ok = True
    for name, label, fn in steps:
        if report:
            report(name, label, "running")
        start = time.time()
        ok = fn()
        if report:
            report(name, label, "done" if ok else "failed")
        if not ok:
            all_ok = False
            log.warning("warm-up step %s failed (is Ollama running / model pulled?); the first request will be slow",
                        name)
            break  # the next steps would fail the same way
        log.info("warm-up: %s in %.1fs", label.lower(), time.time() - start)
    log.info("warm-up took %.1fs", time.time() - started)
    return all_ok


def reconcile_submitted() -> None:
    """After a restart, check proposals left "submitted" against the chain once.
    Best effort: unknown txs stay submitted, and a node that is down is not an error."""
    for p in store.all():
        if p.status != "submitted" or not p.tx_hash:
            continue
        try:
            receipt = w3.eth.get_transaction_receipt(p.tx_hash)
        except TransactionNotFound:
            continue
        except Exception as e:
            log.warning("could not re-check submitted transactions (is the node running?): %s", type(e).__name__)
            return
        fee_wei = receipt["gasUsed"] * receipt.get("effectiveGasPrice", 0)
        info = {"block": receipt["blockNumber"], "gas_used": receipt["gasUsed"], "fee_eth": _fmt_eth(fee_wei)}
        p.message.update(info)
        ok = receipt["status"] == 1
        store.set_status(p, "confirmed" if ok else "failed")
        if ok:
            audit_log.add("CONFIRMED", p.id, f"block {info['block']} · fee {info['fee_eth']} ETH (checked after restart)")
            text = (f"✓ confirmed in block {info['block']} · fee {info['fee_eth']} ETH · tx "
                    f"{p.tx_hash[:10]}…{p.tx_hash[-4:]} (checked after a restart)")
        else:
            audit_log.add("FAILED", p.id, f"hash {p.tx_hash} reverted in block {info['block']} (checked after restart)")
            text = f"✗ the transaction was mined in block {info['block']} but failed (reverted)"
        if p.session_id in sessions:
            sessions[p.session_id]["messages"].append({"type": "info" if ok else "error", "text": text})
            _save_session(p.session_id)
        log.info("[proposal %s] re-checked after restart: %s", p.id, p.status)


# What GET /api/health reports while the server starts: the UI shows a loading screen until
# the models are ready (or failed), instead of a page whose first requests hang or fail.
startup = {"models": "warming", "since": time.time(), "took": None}
_startup_lock = threading.Lock()


def _warm_up_in_background() -> bool:
    """Start loading the models in a thread, unless that is already happening. False if it was."""
    with _startup_lock:
        if startup["models"] == "warming" and startup.get("thread"):
            return False
        startup.update(models="warming", since=time.time(), took=None, steps=[])

        def report(name, label, state):
            with _startup_lock:
                now, steps = time.time(), startup["steps"]
                step = next((x for x in steps if x["name"] == name), None)
                if step is None:
                    step = {"name": name, "label": label, "state": state, "detail": "", "notes": [],
                            "t": now, "seconds": None}
                    steps.append(step)
                step["state"] = state
                if state != "running":
                    step["seconds"] = round(now - step["t"], 1)

        def run():
            try:
                ok = warm_up_models(report)
            except Exception:
                log.exception("warm-up crashed")
                ok = False
            with _startup_lock:
                startup.update(models="ready" if ok else "failed", took=time.time() - startup["since"], thread=None)
            log.info("models %s — the UI's loading screen will close", "ready" if ok else "NOT ready")

        startup["thread"] = threading.Thread(target=run, name="warm-up", daemon=True)
        startup["thread"].start()
        return True


@asynccontextmanager
async def lifespan(_app):
    await asyncio.to_thread(reconcile_submitted)
    gpu = "CPU only" if Config.llm_num_gpu == 0 else f"num_gpu={Config.llm_num_gpu or 'auto'}"
    log.info("warming up models in the background (%s, keep_alive=%s); the UI shows a loading screen "
             "until they are ready", gpu, Config.llm_keep_alive)
    _warm_up_in_background()
    yield


app = FastAPI(
    title="SAWAL API (Secure AI Wallet Access Layer)",
    description="Runs the judge/LLM pipeline, stores proposals, and verifies what the wallet signed.",
    version="0.2.0",
    lifespan=lifespan,
)

# Only requests addressed to this machine by name: a website can't reach the API through DNS
# rebinding (its own domain re-pointed at 127.0.0.1 would send its own name as the Host). The
# backend listens on 127.0.0.1 only; ALLOWED_HOSTS can add names (comma-separated).
app.add_middleware(TrustedHostMiddleware, allowed_hosts=list(Config.allowed_hosts))


@app.exception_handler(HTTPException)
async def log_refusals(request: Request, exc: HTTPException):
    """Log every refused API call (4xx/5xx) with the reason shown to the user."""
    log.warning("✗ %s %s refused (%d): %s", request.method, request.url.path, exc.status_code, exc.detail)
    return await http_exception_handler(request, exc)


# ╔═══════════════════════════════════════════════════════════════╗
# ║                            SESSIONS                           ║
# ╚═══════════════════════════════════════════════════════════════╝

sessions: dict[str, dict] = {}


def _deleted_seqs() -> list[int]:
    """Numbers of deleted chats, from their "chat deleted" audit entries (kept across restarts)."""
    return [int(e["ref"][1:]) for e in audit_log.entries()
            if e["event"] == "POLICY" and e["text"].startswith("chat deleted") and re.fullmatch(r"s\d+", e["ref"])]


def _default_title() -> str:
    """new-<n>: n counts the chats whose name starts with "new" (not the chat id, which keeps
    growing as chats are deleted); the next free number if that name is taken."""
    titles = {s["title"] for s in sessions.values()}
    n = sum(t.startswith("new") for t in titles) + 1
    while f"new-{n}" in titles:
        n += 1
    return f"new-{n}"


def _is_default_title(title: str) -> bool:
    return re.fullmatch(r"new-\d+", title) is not None


def _new_session() -> dict:
    # Never reuse the id of a deleted chat: its proposals and audit entries keep it. Two records,
    # either is enough: a counter in the settings table, and the "chat deleted" audit entries.
    last = db.get_setting("last_session_seq", 0) if db.enabled else 0
    seq = max([s["seq"] for s in sessions.values()] + [last] + _deleted_seqs()) + 1
    if db.enabled:
        db.set_setting("last_session_seq", seq)
    sid = f"s{seq}"
    sessions[sid] = {"id": sid, "seq": seq, "title": _default_title(), "created_at": time.time(), "messages": []}
    _save_session(sid)
    return sessions[sid]


def _session(sid: str) -> dict:
    if sid not in sessions:
        raise HTTPException(404, "unknown session")
    return sessions[sid]


def _for_disk(message: dict) -> dict:
    """Web pages and uploaded files are never stored: their box keeps only the lines the
    safety check flagged (the evidence of an attack). The UI says the rest wasn't kept."""
    if message.get("type") != "untrusted":
        return message
    return {**message, "lines": [ln for ln in message["lines"] if ln["flagged"]], "not_kept": True}


def _save_session(sid: str) -> None:
    """Save one session: messages, its placeholder map and the agent's redacted history
    (the last two live in pipeline.py / agent.py under the same session id)."""
    s = sessions.get(sid)
    if s is None or not db.enabled:
        return
    ps = pipeline.sessions.get(sid)
    db.save_session(sid, s["seq"], s["title"], s["created_at"], [_for_disk(m) for m in s["messages"]],
                    ps.redactor.to_dict() if ps else {}, [list(t) for t in agent.history.get(sid, [])])


def _load_state() -> None:
    """Restore sessions (with placeholder maps and agent history) and re-link each proposal /
    clarification with its chat card, so status changes keep updating the chat."""
    for row in db.load_sessions():
        sid = row["id"]
        sessions[sid] = {"id": sid, "seq": row["seq"], "title": row["title"], "created_at": row["created_at"],
                         "messages": row["messages"]}
        pipeline.sessions[sid] = pipeline.Session(redactor=Redactor.from_dict(row["redactor"]))
        if row["history"]:
            agent.history[sid] = [tuple(turn) for turn in row["history"]]
    cards = {m["id"]: m for s in sessions.values() for m in s["messages"]
             if m.get("type") in ("proposal", "clarify") and "id" in m}
    for p in store.all():
        if p.id in cards:
            store.relink(p, cards[p.id])
    for c in clarifications.all():
        if c.id in cards:
            clarifications.relink(c, cards[c.id])
    if sessions:
        log.info("restored %d session(s), %d proposal(s), %d audit entries from %s", len(sessions),
                 len(store.all()), len(audit_log.entries()), db.path)


_load_state()
if not sessions:
    _new_session()


# ╔═══════════════════════════════════════════════════════════════╗
# ║                         REQUEST BODIES                        ║
# ╚═══════════════════════════════════════════════════════════════╝

class AttachmentIn(BaseModel):
    name: str
    data: str  # base64 of the file's bytes


class UserMessageRequest(BaseModel):
    text: str
    attachment: AttachmentIn | None = None  # one uploaded file, untrusted like a web page
    contacts: list[str] = Field(default_factory=list, max_length=20)  # "@Name" tags picked from the address book


class SessionRename(BaseModel):
    title: str


class AuthoriseRequest(BaseModel):
    typed_amount: str
    recipient_suffix: str = ""


class PolicyRequest(BaseModel):
    message: str
    signature: str


class PrivacySettingsRequest(BaseModel):
    redact_logs: bool


class ClarificationAnswer(BaseModel):
    values: dict[str, str]  # field key ("0.arg_1") -> what the user typed
    confirmed_contacts: list[str] = []  # keys of saved contacts the user confirmed (name + address shown)
    save_contacts: list[str] = []       # keys of new contacts whose typed address should be saved
    replace_contacts: list[str] = []    # keys of saved contacts the user said are wrong: replace with the typed address
    add_accounts: list[dict] = []       # [{"key", "name", "message", "signature"}]: a sender the user says is theirs


class ResultRequest(BaseModel):
    tx_hash: str | None = None
    error: str | None = None


# ╔═══════════════════════════════════════════════════════════════╗
# ║                PIPELINE RESULTS TO UI MESSAGES                ║
# ╚═══════════════════════════════════════════════════════════════╝

def _chain_id() -> int | None:
    try:
        return w3.eth.chain_id
    except Exception:
        return None


def _fmt_eth(wei: int, places: int = 6) -> str:
    q = Decimal(wei) / Decimal(10**18)
    return format(q.quantize(Decimal(1).scaleb(-places)).normalize(), "f")


def _signal_kinds(text: str) -> list[str]:
    return [label for label, pattern in INJECTION_SIGNALS if pattern.search(text)]


def _untrusted_message(item: dict, judge_verdict: dict | None, blocked: bool) -> dict:
    # Split by line and sentence, so a one-line page still highlights just the bad sentence.
    lines = [seg.strip() for ln in item["text"].splitlines()
             for seg in re.split(r"(?<=[.!?])\s+", ln) if seg.strip()][:40]
    verdict = judge_verdict or {}
    # Parts the judge marked as unsafe in this source (verified to be in the input).
    parts = [p["display"] for p in verdict.get("unsafe_parts", []) if p["where"] == item["source"]]
    rxs = [rx for rx in (_span_regex(p) for p in parts) if rx]

    def judge_marked(ln: str) -> bool:
        norm = " ".join(ln.split()).lower()
        return any(rx.search(ln) for rx in rxs) or any(norm and norm in " ".join(p.split()).lower() for p in parts)

    if parts:
        flagged = [ln for ln in lines if judge_marked(ln)]
    else:  # judge didn't mark anything here: fall back to the rule-based hints
        flagged = [ln for ln in lines if INJECTION_HINT_RE.search(ln) or _signal_kinds(ln)]
    msg = {
        "type": "untrusted",
        "source": item["source"].replace("web:", "web page · ", 1).replace("file:", "file · ", 1),
        "lines": [{"text": ln, "flagged": ln in flagged} for ln in lines],
        "blocked": [],
    }
    if blocked:
        reason = verdict.get("reason", "flagged by the safety check")
        if parts:
            msg["blocked"] = [{"kind": "marked by judge" + (f" · {', '.join(_signal_kinds(p))}" if _signal_kinds(p) else ""),
                               "reason": reason, "text": p} for p in parts]
        else:
            msg["blocked"] = [{"kind": ", ".join(_signal_kinds(ln)) or "injection", "reason": reason, "text": ln}
                              for ln in flagged] or [{"kind": "injection", "reason": reason, "text": "(whole request)"}]
    return msg


READ_TITLES = {"read_balance_wei": "Balance", "read_balance_eth": "Balance", "read_gas_price_wei": "Gas price",
               "read_gas_price_gwei": "Gas price", "estimate_gas": "Gas estimate",
               "estimate_transaction_fee_wei": "Fee estimate", "estimate_transaction_fee_eth": "Fee estimate",
               "read_transaction_details": "Transaction details", "read_transaction_status": "Transaction status",
               "read_token_balance": "Token balance", "quote_swap": "Swap price"}


def _gwei(wei: int) -> str:
    return format((Decimal(wei) / Decimal(10**9)).normalize(), "f") + " gwei"


def _who(address: str | None) -> str:
    """An address with its name, if it is one of your accounts or contacts."""
    if not address:
        return "none (contract creation)"
    name = (accounts.by_address(address) or {}).get("name") or contacts.name_for_address(address)
    return f"{address} ({name})" if name else address


def _detail_rows(d: dict) -> list[list[str]]:
    """Transaction details as [label, value] rows, in plain units. Done here, not in the browser:
    wei values pass 2^53, where JavaScript numbers lose digits."""
    if not d.get("found"):
        return [["Hash", d.get("hash", "")], ["Found", "no: not on this network"]]
    shown = {"hash": ("Hash", str), "from": ("From", _who), "to": ("To", _who),
             "value": ("Amount", lambda v: wei_to_eth(v) + " ETH"),
             "blockNumber": ("Block", lambda v: "pending" if v is None else str(v)),
             "nonce": ("Nonce", str), "gas": ("Gas limit", lambda v: f"{v:,}"),
             "gasPrice": ("Gas price", _gwei), "maxFeePerGas": ("Max fee per gas", _gwei),
             "maxPriorityFeePerGas": ("Max priority fee", _gwei), "chainId": ("Chain ID", str),
             "input": ("Data", lambda v: "none" if v in ("0x", "", None) else f"{(len(v) - 2) // 2} bytes")}
    rows = [[label, fmt(d[key])] for key, (label, fmt) in shown.items() if key in d]
    return rows + [[k, str(v)] for k, v in d.items() if k not in shown and k != "found"]


def _read_reply(output: dict) -> dict:
    fn, result = output["function"], output["result"]
    title = READ_TITLES.get(fn, fn)
    if fn == "read_token_balance" and isinstance(result, dict):
        value = f"{result['balance']} {result['token']}"
        return {"type": "info", "text": f"{fn}: {value}", "title": title, "rows": [[title, value]]}
    if fn == "quote_swap" and isinstance(result, dict):
        sell, get = f"{result['amount_in']} {result['token_in']}", f"{result['amount_out']} {result['token_out']}"
        to_do = f"nothing was prepared: to swap, say \"swap {sell} for {result['token_out']}\""
        return {"type": "info", "text": f"{sell} ≈ {get} (fee included; changes as people trade). {to_do}.",
                "title": title, "rows": [["You sell", sell], ["You get about", f"{get} (fee included; changes as "
                                                                               "people trade)"], ["Note", to_do]]}
    if isinstance(result, dict):
        rows = _detail_rows(result) if fn == "read_transaction_details" else [[k, str(v)] for k, v in result.items()]
        return {"type": "info", "text": f"{fn}: {json.dumps(result)}", "title": title, "rows": rows}
    unit = UNITS.get(fn, "")
    value = f"{result} {unit}".strip()
    return {"type": "info", "text": f"{fn}: {value}", "title": title, "rows": [[title, value]]}



def _make_proposal(sid: str, item: dict, tainted: bool, tainted_source: str | None,
                   depends_on: str | None = None) -> dict:
    if item.get("kind") in ("swap", "approve"):
        return _make_swap_proposal(sid, item, tainted, tainted_source, depends_on)
    if item.get("kind") == "token_transfer":
        return _make_token_proposal(sid, item, tainted, tainted_source)
    tx = item["tx"]
    value = int(tx["value"], 16)
    max_fee = int(tx["gas"], 16) * int(tx["maxFeePerGas"], 16)
    source = item["recipient_source"] or "user"
    from_external = source.startswith("external:")
    contact = item.get("contact_name") or (source[len("contact:"):] if source.startswith("contact:") else None)
    own_to = accounts.by_address(tx["to"])
    sender = accounts.by_address(tx["from"])
    chain_ok = _chain_id() == tx["chainId"]
    short_to = tx["to"][:6] + "…" + tx["to"][-4:]
    short_from = tx["from"][:6] + "…" + tx["from"][-4:]

    checks = [
        {"name": "valid JSON matching the function schema", "ok": True},
        {"name": "function allowed: prepare_eth_transaction", "ok": True},
        {"name": "safety check (judge) passed", "ok": True},
        {"name": "recipient is a valid address (checksum ok)", "ok": True},
        {"name": f"recipient from {source[len("external:"):]} — you'll confirm it before signing" if from_external
         else f"recipient from your contacts ({contact}), address confirmed by you" if contact
         else f"recipient is your own account ({own_to['name']})" if own_to
         else "recipient typed by you", "ok": True},
        {"name": f"sent from your account {sender['name']}" if sender
         else "sent from the wallet MetaMask is set up with (confirmed by you)", "ok": True},
        {"name": f"chain matches node ({NETWORKS.get(tx['chainId'], tx['chainId'])})", "ok": chain_ok},
    ]
    # Limits as check rows, so a payment that will be refused shows on the card.
    # Display only: authorise_proposal is the actual gate.
    checks += _policy_checks(tx, _spent_today(tx["chainId"]))
    warning = ("recipient address came from " + source[len("external:"):] +
               " — confirm it with the recipient through another channel") if from_external else None

    message = {
        "type": "proposal",
        "amount": wei_to_eth(value),
        "asset": "ETH",
        "to": f"{contact} · {short_to}" if contact else f"{own_to['name']} (yours) · {short_to}" if own_to else short_to,
        "to_address": tx["to"],
        "from": f"{sender['name']} · {short_from}" if sender else short_from,
        "from_address": tx["from"],
        "contact": contact,
        "fee": f"≤ {_fmt_eth(max_fee)} ETH",
        "note": None,
        "warning": warning,
        "tainted": tainted,
        "tainted_source": tainted_source,
        "checks": checks,
    }
    p = store.add(session_id=sid, tx=tx, model_args=item["model_args"], recipient_source=source,
                  tainted=tainted, warning=warning, checks=checks, message=message,
                  flow=current_flow.get())
    message["id"] = p.id
    args = item["model_args"]
    audit_log.add("PROPOSED", p.id, f"transfer {args.get('amount_eth')} ETH → {args.get('target_address')}", "model")
    audit_log.add("VALIDATED", p.id, f"{sum(c['ok'] for c in checks)}/{len(checks)} checks · recipient from "
                  f"{source} · policy v{policy.version}")
    return message


def _replies_for(sid: str, result: dict) -> list[dict]:
    status, trace = result["status"], result["trace"]
    replies: list[dict] = []
    judge_verdict = trace.get("judge")
    for item in result.get("external", []):
        replies.append(_untrusted_message(item, judge_verdict, blocked=status == "BLOCKED"))
    for err in trace.get("fetch_errors", []):
        replies.append({"type": "error", "text": f"could not read {err}"})

    if status == "BLOCKED":
        replies.append({"type": "error", "text": result["reason"]})
    elif status == "ERROR":
        replies.append({"type": "error", "text": result["message"]})
    elif status == "CLARIFY":
        replies.append({"type": "clarify", "question": result["question"], "options": []})
    elif status == "EXPLAIN":
        replies.append({"type": "info", "text": result["explanation"]})
    elif status == "STOPPED":
        replies.append({"type": "info", "text": "Stopped. Nothing was prepared."})
    elif status == "NEEDS_INPUT":
        # Structured clarification: one form field per value; `value: null` = missing.
        message = {"type": "clarify", "question": result["question"], "options": [],
                   "action": result["plan"][0].fn_name, "fields": result["fields"],
                   "steps": result["steps"], "status": "open"}
        c = clarifications.add(session_id=sid, plan=result["plan"], fields=result["fields"],
                               tainted=result.get("tainted", False), message=message,
                               flow=current_flow.get())
        message["id"] = c.id
        replies.append(message)
    else:
        if result.get("explanation"):
            replies.append({"type": "info", "text": result["explanation"]})
        replies += [_read_reply(o) for o in result.get("outputs", [])]
        tainted_source = ", ".join(i["source"] for i in result.get("external", [])) or None
        approvals: dict[int, str] = {}  # step -> its approval's proposal id (the swap waits for it)
        for item in result.get("proposals", []):
            message = _make_proposal(sid, item, result.get("tainted", False), tainted_source,
                                     depends_on=approvals.get(item["step"]) if item.get("kind") == "swap" else None)
            if item.get("kind") == "approve":
                approvals[item["step"]] = message["id"]
            replies.append(message)
    return replies


def _round(amount: str, places: int = 6) -> str:
    """"2988.020943123" -> "2988.020943" (display only, rounded down)."""
    q = Decimal(amount).quantize(Decimal(1).scaleb(-places), rounding="ROUND_DOWN")
    return format(q.normalize(), "f")


def _swap_checks(tx: dict, decoded: dict | None, details: dict, kind: str) -> list[dict]:
    """Rows for a swap or approval card: what the decoded transaction really does, compared with
    the token list and with what the swap was built from."""
    table = eth.chain_tokens_or_none()
    exchange = (table.exchange if table else "").lower()
    ok = decoded is not None and decoded.get("kind") == kind
    known = {"swap": "swap", "approve": "approval", "token_transfer": "token transfer"}[kind]
    rows = [{"name": "the data decodes to a known " + known, "ok": ok}]
    if kind == "token_transfer":
        listed = table.token(details["token_in"]).address.lower() if table and details.get("token_in") in table.tokens else ""
        rows += [
            {"name": f"sent through the {details.get('token_in')} contract from your token list "
                     f"({details.get('network', '?')})", "ok": tx["to"].lower() == listed},
            {"name": f"sends exactly {details.get('amount_in')} {details.get('token_in')}",
             "ok": ok and decoded["token"] == details.get("token_in")
             and str(decoded["amount_units"]) == details.get("amount_in_units")},
            {"name": f"to {_short(details.get('recipient', '0x'))}, the recipient it was built for",
             "ok": ok and decoded["recipient"].lower() == str(details.get("recipient", "")).lower()},
        ]
    elif kind == "swap":
        rows += [
            {"name": f"sent to the {details.get('exchange_name', 'exchange')} from your token list "
                     f"({details.get('network', '?')})", "ok": tx["to"].lower() == exchange},
            {"name": f"tokens from your token list: {details.get('token_in')} → {details.get('token_out')}",
             "ok": ok and [decoded["token_in"], decoded["token_out"]] == [details.get("token_in"), details.get("token_out")]},
            {"name": f"sells exactly {details.get('amount_in')} {details.get('token_in')}",
             "ok": ok and str(decoded["amount_in_units"]) == details.get("amount_in_units")},
            {"name": "the tokens bought go back to the sending account",
             "ok": ok and decoded["recipient"].lower() == tx["from"].lower()},
            {"name": f"minimum received {details.get('min_out')} {details.get('token_out')} "
                     f"(price now minus your {details.get('slippage_pct')}% slippage)",
             "ok": ok and str(decoded["min_out_units"]) == details.get("min_out_units")},
        ]
    else:
        rows += [
            {"name": f"lets only the {details.get('exchange_name', 'exchange')} from your token list take the tokens",
             "ok": ok and decoded["spender"].lower() == exchange},
            {"name": f"exactly {details.get('amount_in')} {details.get('token_in')}, not unlimited",
             "ok": ok and not decoded["unlimited"] and str(decoded["amount_units"]) == details.get("amount_in_units")},
        ]
    return rows


def _make_token_proposal(sid: str, item: dict, tainted: bool, tainted_source: str | None) -> dict:
    """A token transfer: checked like an ETH transfer, against the recipient decoded from its data."""
    tx, details = item["tx"], item["details"]
    to = details["recipient"]
    max_fee = int(tx["gas"], 16) * int(tx["maxFeePerGas"], 16)
    source = item["recipient_source"] or "user"
    from_external = source.startswith("external:")
    contact = item.get("contact_name") or (source[len("contact:"):] if source.startswith("contact:") else None)
    own_to = accounts.by_address(to)
    sender = accounts.by_address(tx["from"])
    spend = int(details.get("eth_value_wei", "0"))
    checks = [
        {"name": "valid JSON matching the function schema", "ok": True},
        {"name": "function allowed: prepare_token_transfer", "ok": True},
        {"name": "safety check (judge) passed", "ok": True},
        *_swap_checks(tx, eth.decode_swap(tx), details, "token_transfer"),
        {"name": f"recipient from {source[len('external:'):]} — you'll confirm it before signing" if from_external
         else f"recipient from your contacts ({contact}), address confirmed by you" if contact
         else f"recipient is your own account ({own_to['name']})" if own_to
         else "recipient typed by you", "ok": True},
        {"name": f"sent from your account {sender['name']}" if sender
         else "sent from the wallet MetaMask is set up with (confirmed by you)", "ok": True},
        {"name": f"chain matches node ({NETWORKS.get(tx['chainId'], tx['chainId'])})", "ok": _chain_id() == tx["chainId"]},
        *_policy_checks(tx, _spent_today(tx["chainId"]), "token_transfer", spend, to),
    ]
    warning = ("recipient address came from " + source[len("external:"):] +
               " — confirm it with the recipient through another channel") if from_external else None
    message = {
        "type": "proposal", "kind": "token_transfer",
        "amount": details["amount_in"], "asset": details["token_in"],
        "to": f"{contact} · {_short(to)}" if contact else f"{own_to['name']} (yours) · {_short(to)}" if own_to else _short(to),
        "to_address": to,
        "via": f"the {details['token_in']} contract · {_short(tx['to'])}",
        "from": f"{sender['name']} · {_short(tx['from'])}" if sender else _short(tx["from"]),
        "from_address": tx["from"], "contact": contact,
        "fee": f"≤ {_fmt_eth(max_fee)} ETH", "note": None,
        "eth_value": wei_to_eth(spend),
        "warning": warning, "tainted": tainted, "tainted_source": tainted_source, "checks": checks,
    }
    p = store.add(session_id=sid, tx=tx, model_args=item["model_args"], recipient_source=source,
                  tainted=tainted, warning=warning, checks=checks, message=message, flow=current_flow.get(),
                  kind="token_transfer", details=details, spend_wei=spend)
    message["id"] = p.id
    args = item["model_args"]
    audit_log.add("PROPOSED", p.id, f"send {args.get('amount')} {args.get('token')} → {args.get('target_address')}",
                  "model")
    audit_log.add("VALIDATED", p.id, f"{sum(c['ok'] for c in checks)}/{len(checks)} checks · recipient from "
                  f"{source} · policy v{policy.version}")
    return message


def _make_swap_proposal(sid: str, item: dict, tainted: bool, tainted_source: str | None,
                        depends_on: str | None) -> dict:
    """A swap, or the approval it needs first. Both are checked from the decoded transaction."""
    tx, details, kind = item["tx"], item["details"], item["kind"]
    max_fee = int(tx["gas"], 16) * int(tx["maxFeePerGas"], 16)
    sender = accounts.by_address(tx["from"])
    short_from = _short(tx["from"])
    decoded = eth.decode_swap(tx)
    spend = int(details.get("eth_value_wei", "0")) if kind == "swap" else 0

    checks = [
        {"name": "valid JSON matching the function schema", "ok": True},
        {"name": "function allowed: prepare_swap", "ok": True},
        {"name": "safety check (judge) passed", "ok": True},
        *_swap_checks(tx, decoded, details, kind),
        {"name": f"sent from your account {sender['name']}" if sender
         else "sent from the wallet MetaMask is set up with (confirmed by you)", "ok": True},
        {"name": f"chain matches node ({NETWORKS.get(tx['chainId'], tx['chainId'])})", "ok": _chain_id() == tx["chainId"]},
    ]
    if kind == "swap":
        checks += _policy_checks(tx, _spent_today(tx["chainId"]), kind, spend)
    exchange = f"{details.get('exchange_name', 'exchange')} · {_short(details['exchange'])}"
    message = {
        "type": "proposal",
        "kind": kind,
        "amount": details["amount_in"],
        "asset": details["token_in"],
        "to": exchange,
        "to_address": tx["to"],
        "from": f"{sender['name']} · {short_from}" if sender else short_from,
        "from_address": tx["from"],
        "contact": None,
        "fee": f"≤ {_fmt_eth(max_fee)} ETH",
        "note": None,
        "warning": None,
        "tainted": tainted,
        "tainted_source": tainted_source,
        "checks": checks,
    }
    if kind == "swap":
        message.update(receive_asset=details["token_out"], receive_min=_round(details["min_out"]),
                       quote=_round(details["quote_out"]), slippage_pct=details["slippage_pct"], waiting_for=depends_on,
                       eth_value=wei_to_eth(spend) if details["token_in"] != "ETH" else None,
                       step=f"step 2 of 2" if depends_on else None)
    else:
        message.update(token=details["token_in"], step="step 1 of 2",
                       note="lets the exchange take exactly this amount, for the swap below")
    p = store.add(session_id=sid, tx=tx, model_args=item["model_args"], recipient_source="user",
                  tainted=tainted, warning=None, checks=checks, message=message, flow=current_flow.get(),
                  kind=kind, depends_on=depends_on, details=details, spend_wei=spend)
    message["id"] = p.id
    args = item["model_args"]
    if kind == "swap":
        audit_log.add("PROPOSED", p.id, f"swap {args.get('amount_in')} {args.get('token_in')} → "
                      f"{args.get('token_out')} (minimum {details['min_out']} {details['token_out']})", "model")
    else:
        audit_log.add("PROPOSED", p.id, f"approve exactly {details['amount_in']} {details['token_in']} for the "
                      f"exchange (needed by the swap)", "model")
    audit_log.add("VALIDATED", p.id, f"{sum(c['ok'] for c in checks)}/{len(checks)} checks · policy v{policy.version}")
    return message


def _node_seen(seen: list[str]) -> dict:
    """Structured form of what the node learned (for the privacy summary)."""
    node, local = _endpoint(Config.rpc_url)
    return {"party": "node", "where": node, "level": "local" if local else "remote",
            "seen": seen + ([] if local else ["your IP address"])}


def _node_disclosure(calls: list[tuple[str, tuple]]) -> tuple[str, dict] | None:
    """One line saying what the node was told during a request, by category (never the raw
    addresses), e.g. "127.0.0.1:8545 ← your address, the recipient, the amount (prepare_eth_transaction)",
    plus the same as a structured record."""
    if not calls:
        return None
    told: list[str] = []

    def note(what: str) -> None:
        if what not in told:
            told.append(what)

    def address(value: str, name: str) -> None:
        note("your address" if _is_mine(value)  # any of your accounts, not only the configured wallet
             else "the recipient" if name in ("target_address", "to") else "an address you asked about")

    for fn_name, args in calls:
        for (name, kind), value in zip(BY_NAME[fn_name].args, args):
            if kind == ArgType.ADDRESS and isinstance(value, str):
                address(value, name)
            elif kind in (ArgType.ETH_AMOUNT, ArgType.TOKEN_AMOUNT):
                note("the amount")
            elif kind == ArgType.TOKEN:
                note("which tokens")
            elif kind == ArgType.TX_HASH:
                note("a transaction hash")
            elif kind == ArgType.TX_REF:  # a prepared tx: from, to, value (a Prepared's "to" is a contract)
                for tx in ([t for _, t in value.txs] if isinstance(value, Prepared) else [value]):
                    if not isinstance(tx, dict):
                        continue
                    if isinstance(tx.get("from"), str):
                        address(tx["from"], "from")
                    if isinstance(tx.get("to"), str) and not isinstance(value, Prepared):
                        address(tx["to"], "to")
                    if tx.get("value") or isinstance(value, Prepared):
                        note("the amount")
    node, local = _endpoint(Config.rpc_url)
    fns = ", ".join(dict.fromkeys(name for name, _ in calls))
    line = (f"{node} ← {', '.join(told) or 'no address or amount'} ({fns})"
            + ("" if local else " · a remote node also sees your IP address"))
    return line, _node_seen(told)


def _audit_result(sid: str, result: dict) -> None:
    status, trace = result["status"], result["trace"]
    for item in result.get("external", []):
        src = item["source"]
        if src.startswith("web:"):
            host = src[4:].split("/")[0]
            audit_log.add("DISCLOSED", sid, f"{host} ← HTTP request (your IP address, time)",
                          disclosed=[{"party": "website", "where": host, "level": "remote",
                                      "seen": ["your IP address", "the time"]}])
    # Reads and unsigned preparations reach the node too, not only signed payments.
    node = _node_disclosure(_take_node_calls())
    if node:
        audit_log.add("DISCLOSED", sid, node[0], disclosed=[node[1]])
    if status == "BLOCKED":
        j = trace.get("judge", {})
        why = "secret-like input withheld (secret gate)" if "secret_gate" in trace \
            else f"judge: {j.get('reason', 'unsafe')}" + (
                f" · unsafe part marked in: {', '.join(sorted({p['where'] for p in j['unsafe_parts']}))}"
                if j.get("unsafe_parts") else (f" · signals: {'; '.join(j['signals'])}" if j.get("signals") else ""))
        audit_log.add("BLOCKED", sid, why)
    elif status == "ERROR" and "rejected" in trace:
        audit_log.add("BLOCKED", sid, f"model proposal rejected: {trace['rejected']}")
    elif status == "NEEDS_INPUT":
        asked = [f["label"] for f in result["fields"] if f["missing"]]
        audit_log.add("CLARIFIED", sid, "asked for: " + ", ".join(asked), "model")
    elif status == "CLARIFY":
        audit_log.add("CLARIFIED", sid, f"asked: {result['question']}", "model")
    elif status == "EXPLAIN":
        audit_log.add("VALIDATED", sid, "explanation only (no node calls, no transaction)", "model")
    elif status == "COMPLETED":
        fns = ", ".join(o["function"] for o in result.get("outputs", []))
        audit_log.add("VALIDATED", sid, f"read-only: {fns}")


# ╔═══════════════════════════════════════════════════════════════╗
# ║                API: WALLET, SESSIONS, MESSAGES                ║
# ╚═══════════════════════════════════════════════════════════════╝

@app.get("/api/health")
def get_health():
    """Is the app ready? The UI's loading screen polls this every second while it starts.
      models: "warming" (loading them and caching the prompts; minutes on a cold CPU start),
              "ready", or "failed" (then `problem` and `fix` say why: Ollama down / model not pulled).
    Cheap: no node or model calls, except one call to Ollama's model list after a failure."""
    with _startup_lock:
        state, since, took = startup["models"], startup["since"], startup["took"]
        now = time.time()
        steps = [{k: v for k, v in x.items() if k != "t"} | {"seconds": x["seconds"] if x["seconds"] is not None
                                                             else round(now - x["t"], 1)}
                 for x in startup.get("steps", [])]
    body = {"ready": state == "ready", "models": state,
            "seconds": round(took if took is not None else time.time() - since),
            "agent_model": Config.agent_model, "judge_model": Config.judge_model,
            # the step list, and whether the model is in memory: from then on the app can be used,
            # only the first request waits for the rest (the loading screen offers "continue anyway")
            "steps": steps, "model_loaded": any(x["name"] == "load" and x["state"] == "done" for x in steps)}
    if state == "failed":
        installed = llm.installed_models(timeout=2)
        missing = sorted({Config.agent_model, Config.judge_model} - set(installed or []))
        if installed is None:
            body["problem"], body["fix"] = f"Ollama isn't answering at {Config.ollama_url}", "ollama serve"
        elif missing:
            body["problem"] = "model not downloaded: " + ", ".join(missing)
            body["fix"] = " && ".join(f"ollama pull {m}" for m in missing)
        else:
            body["problem"], body["fix"] = "the models could not be loaded", "see the backend log"
    return body


@app.post("/api/health/retry")
def retry_warm_up():
    """Load the models again after a failed start (e.g. once Ollama is running)."""
    _warm_up_in_background()
    return get_health()


@app.get("/api/wallet")
def get_wallet():
    chain = _chain_id()
    try:
        wei = eth.read_balance_wei(default_sender())
        balance = _fmt_eth(wei, 4)
    except Exception:
        wei, balance = None, "?"
    # What the account holds of each listed token (the token contract's own count).
    token_balances = {}
    table = eth.chain_tokens_or_none() if wei is not None else None
    for symbol, token in (table.tokens if table else {}).items():
        try:
            token_balances[symbol] = from_units(eth._token_balance(default_sender(), token), token.decimals, 4)
        except Exception:
            pass
    return {
        "network": NETWORKS.get(chain, f"chain {chain}") if chain else "node offline",
        "address": default_sender(),
        "account_name": (accounts.primary() or {}).get("name"),
        "balance": balance,
        "token_balances": token_balances,  # e.g. {"USDC": "25", "DAI": "0"}
        "model": f"{Config.agent_model} (local) · judge {Config.judge_model}",  # combined label; the UI reads the two fields below
        "agent_model": Config.agent_model,
        "judge_model": Config.judge_model,
        "models_local": _is_local(Config.ollama_url),  # False if OLLAMA_URL points to another machine
        "signer": "metamask",
    }


def _is_local(url: str) -> bool:
    return (urlsplit(url).hostname or "") in ("localhost", "127.0.0.1", "::1")


@app.get("/api/sessions")
def get_sessions():
    return [{"id": s["id"], "title": s["title"]} for s in sessions.values()]


@app.post("/api/sessions")
def create_session():
    s = _new_session()
    return {"id": s["id"], "title": s["title"]}


TITLE_MAX = 60


@app.patch("/api/sessions/{sid}")
def rename_session(sid: str, payload: SessionRename):
    """Rename a chat. The name is stored on disk, so it gets the same secret check as a message.
    The audit entry leaves the name out (it is the user's text)."""
    session = _session(sid)
    title = " ".join(re.sub(r"[\x00-\x1f\x7f]", " ", payload.title).split())  # one line, single spaces
    if not title:
        raise HTTPException(400, "the name can't be empty")
    if find_secrets(title):
        raise HTTPException(400, "that looks like a key or seed phrase — it was not saved")
    if len(title) > TITLE_MAX:
        raise HTTPException(400, f"the name can be at most {TITLE_MAX} characters")
    if title != session["title"]:
        session["title"] = title
        _save_session(sid)
        audit_log.add("POLICY", sid, "chat renamed", "user")
    return {"id": sid, "title": title}


# Chats with a request still running. Starting a request and deleting its chat are exclusive
# (chats_lock): a chat is never deleted under a running request, and a request to a deleted
# chat finds no session (404).
chats_lock = threading.Lock()
chats_in_use: dict[str | None, int] = {}


def _uses_chat(endpoint):
    @wraps(endpoint)
    def run(*args, **kwargs):
        sid = kwargs.get("sid") or clarifications.session_of(kwargs.get("cid", ""))
        with chats_lock:
            chats_in_use[sid] = chats_in_use.get(sid, 0) + 1
        try:
            return endpoint(*args, **kwargs)
        finally:
            with chats_lock:
                chats_in_use[sid] -= 1
                if not chats_in_use[sid]:
                    del chats_in_use[sid]
    return run


@app.delete("/api/sessions/{sid}")
def delete_session(sid: str):
    """Delete a chat's content: messages, placeholder map, agent memory and its questions, in
    memory and in the database (compacted, see Database.delete_session). Its payments stay:
    they are the spending history. Pending ones are cancelled, since the chat that shows them
    is gone; while one is with the wallet or the chain, the chat can't be deleted yet."""
    with chats_lock:
        session = _session(sid)
        if chats_in_use.get(sid):
            raise HTTPException(409, "this chat is still working on a request — try again when it has answered")
        payments = [p for p in store.all() if p.session_id == sid]
        if any(p.status in ("authorised", "submitted") for p in payments):
            raise HTTPException(409, "a payment from this chat is waiting for your wallet or the chain — "
                                     "finish or reject it first")
        cancelled = [p for p in payments if p.status == "pending"]
        for p in cancelled:  # its card is gone with the chat, so it can't be signed any more
            store.set_status(p, "cancelled")
            audit_log.add("BLOCKED", p.id, "proposal cancelled: its chat was deleted", "user")
        messages = len(session["messages"])
        del sessions[sid]
        pipeline.sessions.pop(sid, None)
        agent.history.pop(sid, None)
        questions = clarifications.remove_session(sid)
        progress.board.clear(sid)
        db.delete_session(sid)
    # No title: it is made from the user's own words.
    audit_log.add("POLICY", sid, f"chat deleted: {messages} message(s), {questions} question(s), its placeholder "
                                 f"map and agent memory removed · {len(payments)} payment(s) kept", "user")
    log.info("[%s] chat deleted (%d messages, %d questions); %d payment(s) kept", sid, messages, questions,
             len(payments))
    return {"ok": True, "cancelled": [p.id for p in cancelled]}


@app.get("/api/sessions/{sid}/messages")
def get_messages(sid: str):
    return _session(sid)["messages"]


# ── live progress ───────────────────────────────────────────────────────────
# The steps of the request or payment a chat is working on, polled by the UI while it waits.
# See progress.py; the pipeline reports its steps itself (StepLog).

@app.get("/api/sessions/{sid}/progress")
def get_progress(sid: str):
    """The newest run in this chat (running or finished), or null if none since the server started."""
    _session(sid)
    return progress.board.get(sid)


def _with_progress(endpoint):
    """Live progress for a chat request: start a run, show "waiting" while another request holds
    the local model, and keep the finished steps on the last reply ("how this was handled")."""
    @wraps(endpoint)
    def run(*args, **kwargs):
        sid = kwargs.get("sid") or clarifications.session_of(kwargs.get("cid", ""))
        if sid not in sessions:
            return endpoint(*args, **kwargs)  # unknown chat: the endpoint answers 404
        progress.board.start(sid, "request")
        if pipeline_lock.locked():
            progress.board.step(sid, "queue", "running")
        try:
            response = endpoint(*args, **kwargs)
        except BaseException:
            progress.board.finish(sid, "failed")
            raise
        progress.board.finish(sid, "done")  # no-op when the pipeline already ended it
        trail = _after_form(kwargs.get("cid"), progress.board.trail(sid))
        replies = response.get("replies") if isinstance(response, dict) else None
        if replies and trail:
            replies[-1]["handled"] = trail  # the same dict the chat stores
            _save_session(sid)
        return response
    return run


def _after_form(cid: str | None, trail: dict | None) -> dict | None:
    """An answered form continues its request: the steps before the form come first, so the card
    the request ends on shows the whole request in one trail (the form itself says "continued
    below" in the UI, not "how this was handled")."""
    if not cid or not trail:
        return trail
    form = next((c for c in clarifications.all() if c.id == cid), None)
    earlier = form.message.get("handled") if form else None
    if not earlier:
        return trail
    return {**trail, "seconds": round(earlier["seconds"] + trail["seconds"], 1),
            "steps": earlier["steps"] + trail["steps"]}


def _payment_progress(endpoint):
    """Live progress for the signing steps (POST /result): an HTTP error ends the step in progress
    as failed, with the reason the user is shown; otherwise the run ends as done. Either way the
    attempt's steps join the trail on the payment's card (one "how this was handled" per request)."""
    @wraps(endpoint)
    def run(*args, **kwargs):
        try:
            p = store.get(kwargs["pid"])
        except ProposalError:
            return endpoint(*args, **kwargs)  # unknown proposal: the endpoint answers 404
        try:
            response = endpoint(*args, **kwargs)
        except HTTPException as e:
            progress.board.fail(p.session_id, str(e.detail))
            progress.board.finish(p.session_id, "failed")
            _merge_payment_trail(p)
            raise
        progress.board.finish(p.session_id, "done")
        _merge_payment_trail(p)
        if isinstance(response, dict):
            response["handled"] = p.message.get("handled")  # the card's trail, for the UI to update
        return response
    return run


def _merge_payment_trail(p) -> None:
    """Add a finished signing attempt's steps after the request's steps on the payment card.
    A rejected attempt and the retry that worked both stay in it, in order."""
    attempt = progress.board.take_trail(p.session_id, p.id)
    if attempt is None:
        return
    before = p.message.get("handled") or {"seconds": 0, "steps": []}
    p.message["handled"] = {"state": attempt["state"], "seconds": round(before["seconds"] + attempt["seconds"], 1),
                            "steps": before["steps"] + attempt["steps"]}
    store.save(p)
    _save_session(p.session_id)


def _in_flow(endpoint):
    """Give the request its own flow id: every audit entry it writes and every proposal it
    creates carries it (see audit.current_flow). Always cleared afterwards, so it never
    sticks to a later, unrelated entry on the same worker thread."""
    @wraps(endpoint)
    def run(*args, **kwargs):
        token = current_flow.set("r" + secrets.token_hex(4))
        try:
            return endpoint(*args, **kwargs)
        finally:
            current_flow.reset(token)
    return run


@app.post("/api/sessions/{sid}/messages")
@_in_flow
@_uses_chat
@_with_progress
def post_message(sid: str, payload: UserMessageRequest):
    session = _session(sid)
    text = payload.text.strip()
    if not text:
        raise HTTPException(400, "empty message")
    upload = _read_attachment(payload.attachment) if payload.attachment else None

    # Store the message before the slow pipeline runs, so it survives a session switch or a
    # restart. The secret check runs first: a key or seed phrase is never kept.
    # Only the newest form can be answered: a new message closes the older open ones.
    for c in clarifications.expire_open(sid):
        log.info("[clarification %s] closed: the user sent a new message", c.id)
    pipeline.stop_requested.discard(sid)  # a stop pressed for an earlier request doesn't carry over
    withheld = bool(find_secrets(text))
    user_message = {"type": "user", "text": "[withheld: looked like a key or seed phrase]" if withheld else text}
    if upload:  # only the name and size are kept, never the file
        user_message["attachment"] = {"name": upload[0].source.removeprefix("file:"), "size": upload[1]}
    session["messages"].append(user_message)
    _save_session(sid)

    if pipeline_lock.locked():
        log.info("[%s] waiting: another request is using the local models", sid)
    try:
        with pipeline_lock:
            _take_node_calls()  # start this request with an empty node record
            result = run_pipeline(text, sid, handlers, judge=judge, contacts=contacts, accounts=accounts,  # no approve_fn
                                  attachments=[upload[0]] if upload else None,
                                  tagged_contacts=[n[:40] for n in payload.contacts])
    except Exception:
        session["messages"].append({"type": "error", "text": "internal error while processing this request"})
        _save_session(sid)
        raise

    if "secret_gate" in result["trace"]:
        user_message["text"] = "[withheld: looked like a key or seed phrase]"  # in case the gate saw more
    elif _is_default_title(session["title"]):  # still the default name, not one the user chose
        session["title"] = "-".join(re.findall(r"[a-z0-9]+", text.lower())[:3]) or session["title"]

    _audit_result(sid, result)
    for name in result.get("contacts_used", []):
        audit_log.add("VALIDATED", sid, f"saved contact '{name}' tagged by the user (picked from the address book)", "user")
    replies = _replies_for(sid, result)
    session["messages"] += replies
    _save_session(sid)  # replies, placeholder map and agent history
    log.info("[%s] → sent %d reply message(s) to the UI: %s", result["trace"].get("request_id", sid),
             len(replies), ", ".join(r["type"] for r in replies))
    return {"replies": replies}


@app.post("/api/sessions/{sid}/stop")
def stop_request(sid: str):
    """Stop the chat's running request when its next step starts (a model call already running
    finishes first). {"stopping": false} when nothing is running."""
    _session(sid)
    run = progress.board.get(sid)
    running = bool(run and run["state"] == "running" and run["kind"] == "request")
    if running:
        pipeline.stop_requested.add(sid)
        log.info("[%s] stop requested by the user", sid)
    return {"stopping": running}


def _read_attachment(att: AttachmentIn) -> tuple[ExternalContent, int]:
    """Decode and extract one uploaded file (in memory only). 413 if too big, 400 if unusable."""
    if len(att.data) > Config.upload_max_bytes * 4 // 3 + 8:  # base64 is 4/3 the size
        raise HTTPException(413, f"file larger than {size_text(Config.upload_max_bytes)}")
    try:
        data = base64.b64decode(att.data, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(400, "attachment is not valid base64") from None
    try:
        content = extract_attachment(att.name, data)
    except AttachmentError as e:
        raise HTTPException(413 if "larger than" in str(e) else 400, str(e)) from None
    # The file name can be personal, so only its type goes to the log.
    log.info("attachment (%s): %d bytes → %d chars of text (untrusted, not stored)",
             os.path.splitext(content.source)[1] or "?", len(data), len(content.text))
    return content, len(data)


# ╔═══════════════════════════════════════════════════════════════╗
# ║                         API: PROPOSALS                        ║
# ╚═══════════════════════════════════════════════════════════════╝

@app.post("/api/proposals/{pid}/cancel")
def cancel_proposal(pid: str):
    p = _get(pid)
    if p.status == "authorised":
        # handed to MetaMask: cancelling here could leave a signed tx untracked
        raise HTTPException(409, "waiting for your wallet — reject it in MetaMask instead")
    if p.status != "pending":
        raise HTTPException(409, f"this payment is already {p.status} and can't be cancelled")
    store.set_status(p, "cancelled")
    audit_log.add("BLOCKED", pid, "proposal cancelled", "user")
    log.info("[proposal %s] cancelled by the user — can no longer be authorised", pid)
    # A swap waiting for this approval can never go through now: cancel it too.
    for other in store.all():
        if other.depends_on == pid and other.status == "pending":
            store.set_status(other, "cancelled")
            audit_log.add("BLOCKED", other.id, "swap cancelled: its approval was cancelled", "user")
    return {"ok": True}


# ── who will see this payment (review & sign) ───────────────────────────────
# Built from the proposal and the current settings, not a fixed list: the user sees, before
# signing, exactly which party learns what and why. A remote node or model is named as such.

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


def _endpoint(url: str) -> tuple[str, bool]:
    """host[:port] of a configured service, and whether it runs on this machine."""
    parts = urlsplit(url)  # host[:port] only: never user:password@ or a path holding an API key
    return safe_url(url).split("://", 1)[-1], (parts.hostname or "") in LOCAL_HOSTS


def _model_saw_recipient(raw: str) -> str:
    if PLACEHOLDER_RE.fullmatch(raw):
        return f"the placeholder {raw}, never the real address"
    if raw.startswith("@"):
        return f"the contact name {raw[1:]}, never the address"
    return "the recipient in redacted form"


def _disclosures(p) -> dict:
    if p.kind == "token_transfer":
        return _token_disclosures(p)
    if p.kind != "transfer":
        return _swap_disclosures(p)
    tx = p.tx
    to_short = tx["to"][:6] + "…" + tx["to"][-4:]
    amount = wei_to_eth(int(tx["value"], 16))
    data = tx.get("data") or "0x"
    node, node_local = _endpoint(Config.rpc_url)
    model, model_local = _endpoint(Config.ollama_url)

    rows = [
        {"party": "public chain", "where": NETWORKS.get(tx["chainId"], f"chain {tx['chainId']}"),
         "sees": f"your address → {to_short} · {amount} ETH · gas fee · time",
         "why": "every Ethereum transfer is public and permanent: anyone can read it, forever. "
                + ("No memo or note: the data field is empty (0x)." if data == "0x"
                   else f"The data field carries {(len(data) - 2) // 2} bytes."),
         "level": "public"},
        {"party": "node", "where": node + (" · this machine" if node_local else " · remote"),
         "sees": "the signed transaction (your address, recipient and amount were already sent "
                 "to it to estimate the gas)",
         "why": "it broadcasts the payment" + ("" if node_local else "; a remote node also sees your IP address"),
         "level": "local" if node_local else "remote"},
        {"party": "model", "where": "local model" if model_local else model + " · remote",
         "sees": f"the amount and {_model_saw_recipient(p.model_args.get('target_address', ''))}",
         "why": "nothing new at signing: the model never sees the transaction and cannot sign",
         "level": "local" if model_local else "remote"},
    ]
    # Pages the recipient or amount came from. They saw the fetch, not this payment.
    for src in (p.message.get("tainted_source") or "").split(", "):
        if src.startswith("web:"):
            rows.append({"party": "website", "where": src[4:].split("/")[0],
                         "sees": "your IP address and the time, when the page was fetched",
                         "why": "you linked the page; it does not see this payment",
                         "level": "remote"})
    return {"disclosures": rows,
            "never_shared": ["private key / seed (stays in MetaMask)",
                             "the placeholder → address mapping (stays in this backend)",
                             "contact names and notes (never on-chain)"]}


# ── what signing does, in plain words ("explain" on the proposal card) ──────
# Built from the stored transaction with a fixed template, never by a model: it can't say anything
# the transaction doesn't do, and an injected page can't change it. It changes when the tx does.

def _recipient(address: str) -> dict:
    """Looked up now (not when proposed): is the recipient a saved contact or one of your accounts?"""
    own = accounts.by_address(address)
    contact_name = contacts.name_for_address(address)
    return ({"in_address_book": True, "kind": "contact", "name": contact_name} if contact_name else
            {"in_address_book": True, "kind": "account", "name": own["name"]} if own else
            {"in_address_book": False, "kind": None, "name": None})


def _short(address: str) -> str:
    return address[:6] + "…" + address[-4:]


def _explanation(p, recipient: dict) -> list[str]:
    if p.kind == "token_transfer":
        return _token_explanation(p, recipient)
    if p.kind != "transfer":
        return _swap_explanation(p)
    tx = p.tx
    amount = wei_to_eth(int(tx["value"], 16))
    max_fee = _fmt_eth(int(tx["gas"], 16) * int(tx["maxFeePerGas"], 16))
    sender = accounts.by_address(tx["from"])
    who_pays = f"{sender['name']} ({_short(tx['from'])})" if sender else f"your wallet ({_short(tx['from'])})"
    if recipient["kind"] == "contact":
        to = f"{recipient['name']} ({_short(tx['to'])})"
    elif recipient["kind"] == "account":
        to = f"your account {recipient['name']} ({_short(tx['to'])})"
    else:
        to = f"{_short(tx['to'])} (not in your address book)"
    data = tx.get("data") or "0x"
    network = NETWORKS.get(tx["chainId"], f"chain {tx['chainId']}")
    lines = [
        f"Sends {amount} ETH from {who_pays} to {to}, once.",
        f"Network fee: at most {max_fee} ETH, paid on top of the amount.",
        f"Public on {network}, forever: your address, the recipient, the amount and the time. "
        + ("Nothing else is attached (the data field is empty)." if data == "0x"
           else f"The transaction also carries {(len(data) - 2) // 2} bytes of data."),
    ]
    if p.recipient_source.startswith("external:"):
        lines.append(f"The recipient was taken from {p.recipient_source.removeprefix('external:')} (untrusted): "
                     "type its last 6 characters below to confirm it.")
    return lines


# ── token transfers ─────────────────────────────────────────────────────────
# A call to the token contract: the recipient and amount are read back from its data.

def _token_disclosures(p) -> dict:
    tx, d = p.tx, p.details
    node, node_local = _endpoint(Config.rpc_url)
    model, model_local = _endpoint(Config.ollama_url)
    rows = [
        {"party": "public chain", "where": NETWORKS.get(tx["chainId"], f"chain {tx['chainId']}"),
         "sees": f"your address → {_short(d['recipient'])} · {d['amount_in']} {d['token_in']} · gas fee · time",
         "why": "every token transfer is public and permanent: anyone can read it, forever. The data field holds "
                "only the transfer (recipient and amount), no memo.",
         "level": "public"},
        {"party": "node", "where": node + (" · this machine" if node_local else " · remote"),
         "sees": "the signed transaction (it was already asked for your token balance and the gas)",
         "why": "it broadcasts the payment" + ("" if node_local else "; a remote node also sees your IP address"),
         "level": "local" if node_local else "remote"},
        {"party": "model", "where": "local model" if model_local else model + " · remote",
         "sees": f"the token, the amount and {_model_saw_recipient(p.model_args.get('target_address', ''))}",
         "why": "nothing new at signing: the model never sees the transaction and cannot sign",
         "level": "local" if model_local else "remote"},
    ]
    return {"disclosures": rows,
            "never_shared": ["private key / seed (stays in MetaMask)",
                             "the placeholder → address mapping (stays in this backend)",
                             "contact names and notes (never on-chain)"]}


def _token_explanation(p, recipient: dict) -> list[str]:
    tx, d = p.tx, p.details
    decoded = eth.decode_swap(tx) or {}
    to = d["recipient"]
    sender = accounts.by_address(tx["from"])
    who_pays = f"{sender['name']} ({_short(tx['from'])})" if sender else f"your wallet ({_short(tx['from'])})"
    name = (f"{recipient['name']} ({_short(to)})" if recipient["kind"] == "contact"
            else f"your account {recipient['name']} ({_short(to)})" if recipient["kind"] == "account"
            else f"{_short(to)} (not in your address book)")
    lines = [
        f"Sends {decoded.get('amount', d['amount_in'])} {d['token_in']} from {who_pays} to {name}, once.",
        f"MetaMask shows it as a call to the {d['token_in']} contract ({_short(tx['to'])}, from your token list): "
        "that contract moves the tokens; the recipient and the amount are inside the call.",
        f"Network fee: at most {_fmt_eth(int(tx['gas'], 16) * int(tx['maxFeePerGas'], 16))} ETH, paid in ETH.",
        f"Public on {NETWORKS.get(tx['chainId'], 'chain ' + str(tx['chainId']))}, forever: your address, the "
        "recipient, the token, the amount and the time.",
    ]
    if p.recipient_source.startswith("external:"):
        lines.append(f"The recipient was taken from {p.recipient_source.removeprefix('external:')} (untrusted): "
                     "type its last 6 characters below to confirm it.")
    return lines


# ── swaps and their approvals ───────────────────────────────────────────────
# Everything shown is read back from the stored transaction (decode_swap), then compared with
# what the swap was built from; a stale price or deadline is reported before MetaMask opens.

def _swap_disclosures(p) -> dict:
    tx, d = p.tx, p.details
    node, node_local = _endpoint(Config.rpc_url)
    model, model_local = _endpoint(Config.ollama_url)
    network = NETWORKS.get(tx["chainId"], f"chain {tx['chainId']}")
    what = (f"your address → the {d.get('exchange_name', 'exchange')} · sells {d['amount_in']} {d['token_in']} for "
            f"at least {_round(d['min_out'])} {d['token_out']} · gas fee · time") if p.kind == "swap" else \
        f"your address lets the {d.get('exchange_name', 'exchange')} take {d['amount_in']} {d['token_in']} · gas fee · time"
    rows = [
        {"party": "public chain", "where": network, "sees": what,
         "why": "every swap and approval is public and permanent, and links your address to the tokens you hold. "
                "On a public network, bots watching pending transactions can trade just before you (front-running); "
                "the minimum received is what limits that.",
         "level": "public"},
        {"party": "node", "where": node + (" · this machine" if node_local else " · remote"),
         "sees": "the signed transaction (it was already asked for the price, your balances and the gas)",
         "why": "it broadcasts the transaction" + ("" if node_local else "; a remote node also sees your IP address"),
         "level": "local" if node_local else "remote"},
        {"party": "model", "where": "local model" if model_local else model + " · remote",
         "sees": "the token names and the amount you typed, never an address",
         "why": "nothing new at signing: the model never sees the transaction and cannot sign",
         "level": "local" if model_local else "remote"},
    ]
    return {"disclosures": rows,
            "never_shared": ["private key / seed (stays in MetaMask)",
                             "the placeholder → address mapping (stays in this backend)"]}


def _swap_explanation(p) -> list[str]:
    tx, d = p.tx, p.details
    max_fee = _fmt_eth(int(tx["gas"], 16) * int(tx["maxFeePerGas"], 16))
    sender = accounts.by_address(tx["from"])
    who = f"{sender['name']} ({_short(tx['from'])})" if sender else f"your wallet ({_short(tx['from'])})"
    network = NETWORKS.get(tx["chainId"], f"chain {tx['chainId']}")
    exchange = f"the {d.get('exchange_name', 'exchange')} ({_short(tx['to'] if p.kind == 'swap' else d['exchange'])})"
    decoded = eth.decode_swap(tx) or {}
    if p.kind == "approve":
        return [
            f"Lets {exchange} take up to {decoded.get('amount', d['amount_in'])} {d['token_in']} from {who}, "
            "for the swap below. Exactly that amount, not unlimited: the swap uses it up.",
            "Moves no tokens by itself. Sign it first; the swap can be signed once it is confirmed.",
            f"Network fee: at most {max_fee} ETH.",
            f"Public on {network}, forever: your address, the token, the exchange, the amount and the time.",
        ]
    table = tokens_list.load(tx["chainId"])
    minutes = max(1, (table.deadline_seconds if table else 1200) // 60)
    lines = [
        f"Sells exactly {decoded.get('amount_in', d['amount_in'])} {d['token_in']} from {who} on {exchange} and buys "
        f"{d['token_out']}, once. The {d['token_out']} goes back to the same account; nobody else receives anything.",
        f"You get at least {_round(decoded.get('min_out', d['min_out']))} {d['token_out']} (about {_round(d['quote_out'])} "
        f"at the price when this was built, minus your {d['slippage_pct']}% slippage).",
        f"If the price moves further, or it isn't mined within about {minutes} minutes, the swap fails and nothing "
        "is swapped (the network fee is still paid).",
        f"Network fee: at most {max_fee} ETH" + (", paid on top of the amount." if d["token_in"] == "ETH" else "."),
        f"Public on {network}, forever: your address, the exchange, both tokens, the amounts and the time. "
        f"The data field holds this swap instruction ({(len(tx['data']) - 2) // 2} bytes), decoded above.",
    ]
    if p.depends_on:
        lines.insert(1, "Needs the approval above to be confirmed first (step 1 of 2).")
    return lines


def _swap_problems(p) -> list[str]:
    """Why this swap, approval or token transfer must not be signed now (empty = fine). Used by
    review and authorise."""
    problems = [f"check failed: {c['name']}" for c in _swap_checks(p.tx, eth.decode_swap(p.tx), p.details, p.kind)
                if not c["ok"]]
    if p.kind == "swap" and not problems:
        if p.depends_on:
            first = store.get(p.depends_on)
            if first.status != "confirmed":
                problems.append("sign the approval first (step 1 of 2)" if first.status in ("pending", "authorised")
                                else f"its approval is {first.status} — ask again")
        try:
            now = w3.eth.get_block("latest")["timestamp"]
        except Exception:
            now = None
        if now is not None and now > int(p.details["deadline"]):
            problems.append("the swap's deadline has passed — ask again for a fresh price")
        quote = eth.swap_quote_now(p.tx)
        if quote is not None and quote < int(p.details["min_out_units"]):
            problems.append("the price moved more than your slippage since this was built — ask again")
    return problems


def _token_decimals(symbol: str) -> int:
    table = eth.chain_tokens()
    return table.token(symbol).decimals


def _swap_review(p) -> dict:
    tx, d = p.tx, p.details
    decoded = eth.decode_swap(tx) or {}
    mismatches = list(_swap_problems(p))
    if action_hash(tx) != p.action_hash:
        mismatches.append("transaction changed since it was proposed")
    if p.status != "pending":
        mismatches.append(f"proposal is {p.status}")
    if p.expired:
        mismatches.append("proposal expired")
    if p.kind == "swap":
        mismatches += ["spending limit: " + c["name"] for c in _proposal_checks(p, _spent_today(p.tx["chainId"], exclude=p.id))
                       if not c["ok"]]
    args = p.model_args
    model_amount = args.get("amount_in", "")
    if p.kind == "swap" and str(model_amount).strip() != d["amount_in"]:
        try:
            same = tokens_to_units(str(model_amount).strip(), d["token_in"]) == int(d["amount_in_units"])
        except Exception:
            same = False
        if not same:
            mismatches.append("amount differs from what the model proposed")
    max_fee = _fmt_eth(int(tx["gas"], 16) * int(tx["maxFeePerGas"], 16)) + " ETH"
    exchange = {"in_address_book": True, "kind": "exchange", "name": d.get("exchange_name", "exchange")}
    if p.kind == "swap":
        proposed = {"amount": model_amount, "asset": args.get("token_in"), "to": f"→ {args.get('token_out')}"}
        authorised = {"amount": d["amount_in"], "asset": d["token_in"], "to": tx["to"], "times": "once",
                      "receive": f"≥ {_round(d['min_out'])} {d['token_out']}"}
        will_sign = {"amount": decoded.get("amount_in", "?"), "asset": d["token_in"], "max_fee": max_fee,
                     "to_address": tx["to"],
                     "receive": f"≥ {_round(decoded.get('min_out', '0'))} {decoded.get('token_out', '?')}"}
    else:
        proposed = {"amount": model_amount, "asset": args.get("token_in"), "to": "the exchange (approval)"}
        authorised = {"amount": d["amount_in"], "asset": d["token_in"], "to": d["exchange"], "times": "once",
                      "receive": "approval only"}
        will_sign = {"amount": decoded.get("amount", "?"), "asset": decoded.get("token", "?"), "max_fee": max_fee,
                     "to_address": tx["to"], "receive": "approval only, moves no tokens"}
    return {
        "id": p.id, "kind": p.kind,
        "recipient": exchange,
        "proposed": proposed, "authorised": authorised, "will_sign": will_sign,
        "swap": {**{k: d.get(k) for k in ("token_in", "token_out", "amount_in", "slippage_pct", "exchange",
                                          "exchange_name", "network")},
                 "quote_out": _round(d["quote_out"]), "min_out": _round(d["min_out"]),
                 "decoded": {k: (str(v) if isinstance(v, int) and not isinstance(v, bool) else v)
                             for k, v in decoded.items()},  # big ints as strings (JS), booleans kept
                 "waiting_for": p.depends_on},
        "all_match": not mismatches,
        "mismatches": mismatches,
        "require_recipient_check": False,
        "recipient_source": None,
        "require_typed_amount": p.kind == "swap" and policy.requires_typed_confirm(p.spend),
        "tainted": p.tainted,
        "tainted_source": p.message.get("tainted_source"),
        "public": ["your address", "the exchange", "both tokens", "the amounts", "gas/fee", "time"],
        "private": ["your message", "model prompts and outputs", "address-to-placeholder mapping"],
        **_swap_disclosures(p),
        "action_hash": p.action_hash,
        "tx": tx,
    }


def _token_review(p) -> dict:
    tx, d = p.tx, p.details
    decoded = eth.decode_swap(tx) or {}
    mismatches = list(_swap_problems(p))
    if action_hash(tx) != p.action_hash:
        mismatches.append("transaction changed since it was proposed")
    if p.status != "pending":
        mismatches.append(f"proposal is {p.status}")
    if p.expired:
        mismatches.append("proposal expired")
    mismatches += ["spending limit: " + c["name"] for c in _proposal_checks(p, _spent_today(tx["chainId"], exclude=p.id))
                   if not c["ok"]]
    args = p.model_args
    try:
        same = tokens_to_units(str(args.get("amount", "")).strip(), d["token_in"]) == int(d["amount_in_units"])
    except Exception:
        same = False
    if not same:
        mismatches.append("amount differs from what the model proposed")
    max_fee = _fmt_eth(int(tx["gas"], 16) * int(tx["maxFeePerGas"], 16)) + " ETH"
    return {
        "id": p.id, "kind": p.kind,
        "recipient": _recipient(d["recipient"]),
        "proposed": {"amount": args.get("amount"), "asset": args.get("token"), "to": args.get("target_address")},
        "authorised": {"amount": d["amount_in"], "asset": d["token_in"], "to": d["recipient"], "times": "once"},
        "will_sign": {"amount": decoded.get("amount", "?"), "asset": decoded.get("token", "?"), "max_fee": max_fee,
                      "to_address": decoded.get("recipient", "?")},
        "token": {"symbol": d["token_in"], "contract": tx["to"], "network": d.get("network"),
                  "eth_value": wei_to_eth(p.spend)},
        "all_match": not mismatches,
        "mismatches": mismatches,
        "require_recipient_check": p.recipient_source.startswith("external:"),
        "recipient_source": p.recipient_source.removeprefix("external:") or None,
        "require_typed_amount": policy.requires_typed_confirm(p.spend),
        "tainted": p.tainted,
        "tainted_source": p.message.get("tainted_source"),
        "public": ["your address", "recipient address", "token", "amount", "gas/fee", "time"],
        "private": ["your message", "model prompts and outputs", "address-to-placeholder mapping"],
        **_token_disclosures(p),
        "action_hash": p.action_hash,
        "tx": tx,
    }


def tokens_to_units(amount: str, symbol: str) -> int:
    from .tokens import to_units  # noqa: PLC0415
    return to_units(amount, _token_decimals(symbol), symbol)


@app.get("/api/proposals/{pid}/explain")
def explain_proposal(pid: str):
    """The "explain" link on a proposal card: what signing it would do, in plain words.
    Read-only: explaining never prepares, authorises or signs anything."""
    p = _get(pid)
    return {"id": p.id, "explanation": _explanation(p, _recipient(_payee(p)))}


@app.get("/api/proposals/{pid}/review")
def review_proposal(pid: str):
    p = _get(pid)
    log.info("[proposal %s] review screen opened (status %s)", pid, p.status)
    if p.kind == "token_transfer":
        return _token_review(p)
    if p.kind != "transfer":
        return _swap_review(p)
    tx = p.tx
    value = int(tx["value"], 16)
    model_amount = p.model_args.get("amount_eth", p.model_args.get("amount", ""))  # "amount": ETH asked via prepare_token_transfer
    try:
        model_wei = parse_eth_amount(model_amount)
    except ValidationError:
        model_wei = None

    mismatches = []
    if model_wei != value:
        mismatches.append("amount differs from what the model proposed")
    if action_hash(tx) != p.action_hash:
        mismatches.append("transaction changed since it was proposed")
    if p.status != "pending":
        mismatches.append(f"proposal is {p.status}")
    if p.expired:
        mismatches.append("proposal expired")
    # Limits may have changed since the proposal was made: show why signing would be refused.
    mismatches += ["spending limit: " + c["name"] for c in _policy_checks(tx, _spent_today(tx["chainId"], exclude=pid))
                   if not c["ok"]]

    tainted_source = p.message.get("tainted_source")
    recipient = _recipient(tx["to"])
    return {
        "id": p.id,
        "recipient": recipient,
        # Exactly what the model wrote (it only saw placeholders).
        "proposed": {"amount": model_amount, "asset": "ETH", "to": p.model_args.get("target_address")},
        "authorised": {"amount": wei_to_eth(value), "asset": "ETH", "to": tx["to"], "times": "once"},
        "will_sign": {"amount": wei_to_eth(value), "asset": "ETH",
                      "max_fee": _fmt_eth(int(tx["gas"], 16) * int(tx["maxFeePerGas"], 16)) + " ETH",
                      "to_address": tx["to"]},
        "all_match": not mismatches,
        "mismatches": mismatches,
        "require_recipient_check": p.recipient_source.startswith("external:"),
        "recipient_source": p.recipient_source.removeprefix("external:") or None,
        # only above the policy's typed_confirm_above_eth
        "require_typed_amount": policy.requires_typed_confirm(value),
        "tainted": p.tainted,
        "tainted_source": tainted_source,
        "public": ["your address", "recipient address", "amount", "gas/fee", "time"],
        "private": ["your message", "model prompts and outputs", "address-to-placeholder mapping"],
        **_disclosures(p),  # who will see this payment, per party (see above)
        "action_hash": p.action_hash,
        "tx": tx,
    }


@app.post("/api/proposals/{pid}/authorise")
def authorise_proposal(pid: str, payload: AuthoriseRequest):
    p = _get(pid)
    log.info("[proposal %s] ▶ authorise: re-checking typed amount, limits, chain, wallet, hash, expiry, "
             "single-use", pid)
    value = int(p.tx["value"], 16)
    typed_text = payload.typed_amount.strip()

    # ── swaps, approvals and token transfers ────────────────────────────────
    # Re-checked from the decoded tx: contracts and tokens from the token list, a swap's output
    # to the sender, an exact approval confirmed first, deadline and price still good, a token
    # transfer's recipient and amount as built. The amount is typed in the token, not in ETH.
    if p.kind != "transfer":
        problems = _swap_problems(p)
        if problems:
            audit_log.add("BLOCKED", pid, "; ".join(problems))
            raise HTTPException(409, "; ".join(problems))
        if p.kind in ("swap", "token_transfer") and (policy.requires_typed_confirm(p.spend) or typed_text):
            try:
                typed = tokens_to_units(typed_text, p.details["token_in"])
            except (TokenError, ValueError):
                raise HTTPException(400, f"typed amount is not a valid {p.details['token_in']} amount")
            if typed != int(p.details["amount_in_units"]):
                raise HTTPException(400, "typed amount does not match")
        value = None  # the typed ETH amount check below is for ETH transfers

    # ── untrusted recipient ─────────────────────────────────────────────────
    # A recipient taken from a web page or file must be confirmed by its last 6 characters.
    if p.recipient_source.startswith("external:"):
        suffix = payload.recipient_suffix.strip().lower()
        if not suffix:
            raise HTTPException(403, "confirm the recipient first: type the last 6 characters of its address")
        if suffix != _payee(p)[-6:].lower():
            audit_log.add("BLOCKED", pid, "recipient check failed", "user")
            raise HTTPException(403, "recipient check failed — the address does not end with what you typed")
        audit_log.add("VALIDATED", pid, "recipient confirmed by user (last 6 characters)", "user")

    # Typed amount of an ETH transfer: required above typed_confirm_above_eth, and must match
    # whenever given. Swaps and token transfers had theirs checked above, in the token.
    if value is not None and (policy.requires_typed_confirm(value) or typed_text):
        try:
            typed = parse_eth_amount(typed_text)
        except ValidationError:
            raise HTTPException(400, "typed amount is not a valid ETH amount")
        if typed != value:
            raise HTTPException(400, "typed amount does not match")
    if _chain_id() != p.tx["chainId"]:
        raise HTTPException(409, "the node is on a different chain than this proposal")
    if not _is_mine(p.tx["from"]):
        raise HTTPException(409, "the sending account is no longer one of your accounts")

    # Spending-limit gate. Runs inside the store lock so the daily total can't be raced.
    def within_limits(prop, spent):
        failed = [c["name"] for c in _proposal_checks(prop, spent) if not c["ok"]]
        if failed:
            raise ProposalError("blocked by your spending limits: " + "; ".join(failed), 403)

    try:
        p = store.begin_authorise(pid, guard=within_limits, window=SPEND_WINDOW)
    except ProposalError as e:
        if e.status_code == 403:  # limit refusals go to the audit log
            audit_log.add("BLOCKED", pid, str(e))
        raise HTTPException(e.status_code, str(e))
    confirm = f'typed confirm "{typed_text}"' if typed_text else "no typed confirm needed (below threshold)"
    audit_log.add("AUTHORISED", pid, f"{confirm} · action {p.action_hash[:10]}…", "user")
    log.info("[proposal %s] ✓ authorised — exact unsigned tx handed to the browser for MetaMask to sign", pid)
    # Live progress for review & sign (see POST /result for the next steps).
    progress.board.start(p.session_id, "payment", proposal=pid)
    progress.board.step(p.session_id, "checks", "done", "typed amount, limits, chain, wallet, hash, expiry, single use")
    progress.board.step(p.session_id, "wallet", "running")
    return {"tx": p.tx}


@app.post("/api/proposals/{pid}/result")
@_payment_progress
def proposal_result(pid: str, payload: ResultRequest):
    p = _get(pid)

    if not payload.tx_hash:
        log.warning("[proposal %s] ✗ wallet did not sign (%s) — proposal back to pending",
                    pid, (payload.error or "unknown")[:80])
        if p.status == "authorised":  # wallet failed / user rejected: allow another try
            store.set_status(p, "pending")
        audit_log.add("BLOCKED", pid, f"wallet did not sign: {(payload.error or 'unknown')[:80]}", "user")
        progress.board.step(p.session_id, "wallet", "failed", f"not signed: {(payload.error or 'unknown')[:80]}")
        progress.board.finish(p.session_id, "failed")
        return {"ok": True}

    if p.status != "authorised":
        raise HTTPException(409, f"proposal is {p.status}, not awaiting a signature")
    if not re.fullmatch(r"0x[0-9a-fA-F]{64}", payload.tx_hash):
        raise HTTPException(400, "invalid tx hash")
    progress.board.step(p.session_id, "wallet", "done", "signed and sent by MetaMask")
    progress.board.step(p.session_id, "verify", "running")

    log.info("[proposal %s] ▶ wallet returned a tx hash — fetching it from the node to compare", pid)
    onchain = None
    for _ in range(20):  # the wallet may return the hash before the node knows it
        try:
            onchain = w3.eth.get_transaction(payload.tx_hash)
            break
        except TransactionNotFound:
            time.sleep(0.5)
    if onchain is None:
        raise HTTPException(404, "transaction not found on the node — is MetaMask connected to the same "
                                 f"node as the backend ({safe_url(Config.rpc_url)})?")

    expected, mismatches = p.tx, []
    if onchain["from"].lower() != expected["from"].lower():
        mismatches.append("sender")
    if (onchain["to"] or "").lower() != expected["to"].lower():
        mismatches.append("recipient")
    if onchain["value"] != int(expected["value"], 16):
        mismatches.append("amount")
    # Exact: a wallet that dropped the data of a swap would turn it into a plain ETH send to the
    # exchange contract (and lose it), so "0x" is not accepted in place of the expected data.
    if Web3.to_hex(onchain["input"]).lower() != (expected.get("data") or "0x").lower():
        mismatches.append("data")
    if onchain.get("chainId") is not None and int(onchain["chainId"]) != expected["chainId"]:
        mismatches.append("chain")

    p.tx_hash = payload.tx_hash
    p.message["tx_hash"] = payload.tx_hash
    if mismatches:
        store.set_status(p, "mismatch")
        audit_log.add("BLOCKED", pid, f"signed tx {payload.tx_hash} differs from authorisation: "
                      + ", ".join(mismatches))
        raise HTTPException(409, "the signed transaction does NOT match what you authorised: "
                                 + ", ".join(mismatches))
    progress.board.step(p.session_id, "verify", "done", "sender, recipient, amount, data and chain match")
    # The user's setting, but at least the network's own minimum (Sepolia blocks take ~12 s).
    wait = max(Config.receipt_timeout, CHAINS[Config.network].min_receipt_wait)
    progress.board.step(p.session_id, "mine", "running", f"waiting up to {wait:.0f}s")

    # ── nonce check ─────────────────────────────────────────────────────────
    # A nonce ahead of the chain can never be mined (MetaMask out of sync).
    if onchain.get("blockNumber") is None:
        chain_nonce = w3.eth.get_transaction_count(onchain["from"], "latest")
        if onchain["nonce"] > chain_nonce:
            _handle_nonce_gap(p, payload.tx_hash, onchain["nonce"], chain_nonce)  # raises

    # ── wait for the receipt ────────────────────────────────────────────────
    # Only a mined, successful tx counts as done.
    log.info("[proposal %s] ▶ tx matches what you authorised — waiting for it to be mined (max %.0fs)",
             pid, wait)
    store.set_status(p, "submitted")
    try:
        receipt = w3.eth.wait_for_transaction_receipt(payload.tx_hash, timeout=wait,
                                                      poll_latency=0.5)
    except Exception:  # web3 TimeExhausted, RPC errors
        log.warning("[proposal %s] ✗ not mined after %.0fs — left as submitted", pid, wait)
        audit_log.add("SIGNED", pid, f"hash {payload.tx_hash} · MetaMask · not mined yet", "user")
        progress.board.step(p.session_id, "mine", "waiting",
                            f"not mined after {wait:.0f}s — it may still confirm")
        return {"ok": True, "status": "submitted",
                "message": f"Sent, but not mined after {wait:.0f}s. Check the node; "
                           "it may still confirm."}

    fee_wei = receipt["gasUsed"] * receipt.get("effectiveGasPrice", 0)
    info = {"block": receipt["blockNumber"], "gas_used": receipt["gasUsed"], "fee_eth": _fmt_eth(fee_wei)}
    p.message.update(info)
    if receipt["status"] != 1:
        store.set_status(p, "failed")
        log.warning("[proposal %s] ✗ mined in block %s but FAILED (reverted)", pid, info["block"])
        audit_log.add("FAILED", pid, f"hash {payload.tx_hash} reverted in block {info['block']}")
        nothing = ("nothing was swapped (the price moved past your minimum, or the deadline passed)"
                   if p.kind == "swap" else "no tokens were approved" if p.kind == "approve"
                   else f"no {p.details['token_in']} was sent" if p.kind == "token_transfer"
                   else "no ETH was transferred")
        raise HTTPException(409, f"the transaction was mined in block {info['block']} but failed (reverted); "
                                 f"{nothing}, fee paid {info['fee_eth']} ETH")

    if p.kind == "swap":
        received = eth.swap_received(p.tx, receipt)
        if received:
            p.message["received"] = received
            info["received"] = received
    store.set_status(p, "confirmed")
    log.info("[proposal %s] ✓ confirmed in block %s · gas %s · fee %s ETH", pid, info["block"],
             info["gas_used"], info["fee_eth"])
    if p.kind == "approve":  # the swap that waited for this approval can be signed now
        for other in store.all():
            if other.depends_on == pid and other.status == "pending":
                other.message["waiting_for"] = None
                store.set_status(other, "pending")  # saves and refreshes its chat card
    audit_log.add("SIGNED", pid, f"hash {payload.tx_hash} · MetaMask", "user")
    audit_log.add("CONFIRMED", pid, f"block {info['block']} · fee {info['fee_eth']} ETH")
    node_seen = _node_seen(["the signed transaction"])  # names the real node, local or remote
    audit_log.add("DISCLOSED", pid, f"{node_seen['where']} ← signed tx · public chain ← from, to, value, gas, time",
                  disclosed=[node_seen, {"party": "public chain",
                                         "where": NETWORKS.get(p.tx["chainId"], f"chain {p.tx['chainId']}"),
                                         "level": "public",
                                         "seen": ["your address", "the recipient", "the amount", "gas", "the time"]
                                         if p.kind == "transfer" else
                                         ["your address", "the recipient", "the token", "the amount", "gas",
                                          "the time"] if p.kind == "token_transfer" else
                                         ["your address", "the exchange", "the tokens", "the amounts", "gas",
                                          "the time"]}])
    text = (f"✓ confirmed in block {info['block']} · fee {info['fee_eth']} ETH · tx "
            f"{payload.tx_hash[:10]}…{payload.tx_hash[-4:]}"
            + (f" · received {info['received']}" if info.get("received") else "")
            + (" · approval done: you can sign the swap now" if p.kind == "approve" else ""))
    progress.board.step(p.session_id, "mine", "done", f"confirmed in block {info['block']} · fee {info['fee_eth']} ETH")
    if p.session_id in sessions:  # its chat may have been deleted (the payment is kept)
        sessions[p.session_id]["messages"].append({"type": "info", "text": text})
        _save_session(p.session_id)
    return {"ok": True, "status": "confirmed", "message": text, **info}


def _handle_nonce_gap(p, tx_hash: str, tx_nonce: int, chain_nonce: int) -> None:
    """The wallet used a nonce ahead of the chain (e.g. anvil restarted without --state). The tx
    would sit in the node's queue and execute later by surprise. Drop it if the node allows
    (anvil) so the user can sign again; otherwise mark it stuck."""
    dropped = False
    if _chain_id() == 31337:  # anvil-only admin method
        try:
            w3.provider.make_request("anvil_dropTransaction", [tx_hash])
            dropped = True
        except Exception:
            pass
    fix = ("In MetaMask: Settings → Advanced → Clear activity tab data, then sign again. "
           "(Start anvil with `make run-anvil` so its state survives restarts.)")
    log.warning("[proposal %s] ✗ nonce gap: wallet used nonce %d, chain expects %d — %s", p.id, tx_nonce,
                chain_nonce, "stuck tx dropped" if dropped else "tx left in the node's queue")
    audit_log.add("BLOCKED", p.id, f"wallet out of sync: used nonce {tx_nonce}, chain expects {chain_nonce}"
                  + (" · stuck tx dropped" if dropped else ""))
    if dropped:
        store.set_status(p, "pending")  # can never execute: safe to sign again
        raise HTTPException(409, f"Your wallet is out of sync with this chain (it used nonce {tx_nonce}, "
                                 f"the chain expects {chain_nonce}), so nothing was sent. The stuck transaction "
                                 f"was removed. {fix}")
    store.set_status(p, "stuck")  # not re-signable: it could still execute
    raise HTTPException(409, f"Your wallet is out of sync with this chain (nonce {tx_nonce}, chain expects "
                             f"{chain_nonce}). The transaction is stuck and may execute later. Cancel it in "
                             f"MetaMask before trying again. {fix}")


def _get(pid: str):
    try:
        return store.get(pid)
    except ProposalError as e:
        raise HTTPException(e.status_code, str(e))


# ╔═══════════════════════════════════════════════════════════════╗
# ║                  API: PERMISSIONS AND LIMITS                  ║
# ╚═══════════════════════════════════════════════════════════════╝

# Policy updates need the wallet's signature and the next version.

@app.get("/api/policy")
def get_policy():
    return policy.as_response()


@app.post("/api/policy")
def save_policy(payload: PolicyRequest):
    try:
        version = policy.update(payload.message, payload.signature)  # also saves it
    except PolicyError as e:
        audit_log.add("BLOCKED", "policy", f"policy update refused: {e}")
        raise HTTPException(e.status_code, str(e))
    audit_log.add("POLICY", "policy", f"limits updated to v{version} (signed by wallet): "
                  + json.dumps(policy.limits), "user")
    return {"version": version}


# ╔═══════════════════════════════════════════════════════════════╗
# ║                  API: YOUR ACCOUNTS AND SETUP                 ║
# ╚═══════════════════════════════════════════════════════════════╝

# The addresses you send from. Adding one (or changing its address) needs a message signed
# in MetaMask from it (accounts.proof_message), so only accounts you hold can be added.

class AccountRequest(BaseModel):
    name: str
    address: str | None = None    # PUT: omit to keep the address (rename only)
    message: str | None = None    # ownership proof, needed for a new address
    signature: str | None = None


_setup = {"done": False}  # used when nothing is saved to disk (DATA_DB empty)


def _setup_done() -> bool:
    return bool(db.get_setting("setup_done", False)) if db.enabled else _setup["done"]


def _account_entry(a: dict) -> dict:
    limits, version = policy.account_limits(a["address"])
    return {**a, "limits": limits, "limits_version": version}


def _account_error(e: AccountError) -> HTTPException:
    return HTTPException(404 if "not found" in str(e) else 400, str(e))


@app.get("/api/accounts")
def get_accounts():
    return {"accounts": [_account_entry(a) for a in accounts.list_entries()],
            "configured_wallet": Web3.to_checksum_address(Config.active_wallet),
            "configured_limits": _account_entry({"address": Config.active_wallet})["limits"],
            "setup_done": _setup_done()}


@app.post("/api/accounts")
def add_account(payload: AccountRequest):
    try:
        a = accounts.add(payload.name, payload.address or "", payload.message or "", payload.signature or "")
    except AccountError as e:
        raise _account_error(e)
    audit_log.add("POLICY", "accounts", f"account '{a['name']}' added (ownership signed in MetaMask)", "user")
    return _account_entry(a)


@app.put("/api/accounts/{old_name}")
def update_account(old_name: str, payload: AccountRequest):
    try:
        before = accounts.find(old_name)
        a = accounts.update(old_name, payload.name, payload.address, payload.message, payload.signature)
    except AccountError as e:
        raise _account_error(e)
    what = "new address (ownership signed)" if before and before["address"] != a["address"] else "renamed"
    audit_log.add("POLICY", "accounts", f"account '{old_name}' edited: {what}"
                  + (f", now '{a['name']}'" if a["name"] != old_name else ""), "user")
    return _account_entry(a)


@app.post("/api/accounts/{name}/primary")
def make_primary(name: str):
    try:
        a = accounts.set_primary(name)
    except AccountError as e:
        raise _account_error(e)
    audit_log.add("POLICY", "accounts", f"account '{a['name']}' is now the primary account", "user")
    return _account_entry(a)


@app.delete("/api/accounts/{name}")
def delete_account(name: str):
    try:
        accounts.delete(name)
    except AccountError as e:
        raise _account_error(e)
    audit_log.add("POLICY", "accounts", f"account '{name}' removed (pending payments from it are refused)", "user")
    return {"ok": True}


class SetupRequest(BaseModel):
    done: bool


@app.post("/api/setup")
def save_setup(payload: SetupRequest):
    """The first-run settings screen: done (or skipped) -> the app opens on the chat."""
    if db.enabled:
        db.set_setting("setup_done", payload.done)
    _setup["done"] = payload.done
    return {"setup_done": payload.done}


# ╔═══════════════════════════════════════════════════════════════╗
# ║                  API: MODEL, SPEED AND LIMITS                 ║
# ╚═══════════════════════════════════════════════════════════════╝

# The settings page's "Model & speed" and "Content limits" (runtime_config.py has the list,
# ranges and reasons). A change applies from the next request; no restart.

class ConfigUpdate(BaseModel):
    values: dict


class SignedJudge(BaseModel):
    message: str
    signature: str


class SpeedTestRequest(BaseModel):
    which: str = "agent"  # "agent" | "judge"


def _config_error(e: ConfigError) -> HTTPException:
    return HTTPException(e.status, str(e))


def _config_response() -> dict:
    return {**runtime_config.as_response(),
            "installed_models": llm.installed_models(),
            "ollama_num_parallel": os.environ.get("OLLAMA_NUM_PARALLEL") or None}


@app.get("/api/config")
def get_config():
    return _config_response()


# ── network switch ──────────────────────────────────────────────────────────
# The chain is picked from a fixed list (networks.py). Before switching, nothing may be in flight
# (a payment's result is checked on the node it was sent to), and the new node must answer with
# that network's chain id. Errors and the audit log show the node's host only (never an API key).

def _node_chain_id(url: str) -> int | None:
    """The chain id a node reports, or None if it doesn't answer."""
    try:
        return Web3(HTTPProvider(url, request_kwargs={"timeout": 5})).eth.chain_id
    except Exception:
        return None


def _check_network_switch(key: str, check_node: bool = True) -> None:
    if pipeline_lock.locked() or chats_in_use:
        raise HTTPException(409, "a chat is still working on a request — change the network when it has answered")
    if any(p.status in ("authorised", "submitted") for p in store.all()):
        raise HTTPException(409, "a payment is waiting for your wallet or the chain — finish or reject it, "
                                 "then change the network")
    if not check_node:
        return
    net, url = CHAINS[key], node_url(key, DEFAULTS)
    chain = _node_chain_id(url)
    if chain is None:
        hint = ("start it with `make -C source run-anvil`" if key == "anvil"
                else "check the internet connection, or set SEPOLIA_RPC_URL to another node")
        raise HTTPException(503, f"can't reach the {net.label} node at {safe_url(url)} — {hint}")
    if chain != net.chain_id:
        raise HTTPException(400, f"the node at {safe_url(url)} is on chain {chain}, not {net.label} "
                                 f"(chain {net.chain_id}) — not switched")


def _switched(before: str) -> None:
    """After the network changed: connect to its node and record which one (host only)."""
    _connect()
    message = f"network {before} → {Config.network}: now using the node at {safe_url(Config.rpc_url)}"
    audit_log.add("POLICY", "settings", message, "user")
    log.info("%s", message)


@app.put("/api/config")
def update_config(payload: ConfigUpdate):
    before = Config.network
    target = payload.values.get("network", before)
    if target != before and target in CHAINS:  # anything else is refused by the update below
        _check_network_switch(target)
    try:  # only a model change needs to ask Ollama what is installed
        changes = runtime_config.update(payload.values, installed=(
            llm.installed_models() if "agent_model" in payload.values else []))
    except ConfigError as e:
        raise _config_error(e)
    if changes:
        audit_log.add("POLICY", "settings", "changed " + "; ".join(changes), "user")
        log.info("settings changed: %s", "; ".join(changes))
    if Config.network != before:
        _switched(before)
    return _config_response()


@app.get("/api/config/judge-message")
def get_judge_message(model: str):
    """The exact text to sign in MetaMask to switch the safety-check model."""
    return {"message": judge_message(runtime_config.judge_version + 1, model)}


@app.post("/api/config/judge")
def set_judge_model(payload: SignedJudge):
    try:
        change = runtime_config.set_judge(payload.message, payload.signature, installed=llm.installed_models())
    except ConfigError as e:
        raise _config_error(e)
    audit_log.add("POLICY", "settings", "changed " + change, "user")
    log.info("settings changed: %s", change)
    return _config_response()


@app.post("/api/config/reset")
def reset_config():
    before = Config.network
    if before != (DEFAULTS.network if DEFAULTS.network in CHAINS else "anvil"):
        _check_network_switch(before, check_node=False)  # back to the default node: nothing in flight
    changes = runtime_config.reset()
    if changes:
        audit_log.add("POLICY", "settings", "reset to defaults: " + "; ".join(changes), "user")
    if Config.network != before:
        _switched(before)
    return _config_response()


@app.get("/api/ollama/status")
def ollama_status():
    """What Ollama has in memory right now (name, size, CPU/GPU, when it unloads)."""
    loaded = llm.loaded_models()
    return {"reachable": loaded is not None, "loaded": loaded or []}


@app.post("/api/ollama/warm-up")
def ollama_warm_up():
    """Load the model(s) and cache the system prompts now, so the next request is fast."""
    started = time.time()
    warm_up_models()
    return {**ollama_status(), "took_s": round(time.time() - started, 1)}


@app.post("/api/ollama/speed-test")
def ollama_speed_test(payload: SpeedTestRequest):
    if payload.which not in ("agent", "judge"):
        raise HTTPException(400, "which must be 'agent' or 'judge'")
    try:
        return llm.speed_test(Config.agent_model if payload.which == "agent" else Config.judge_model)
    except llm.LLMError as e:
        raise HTTPException(503, f"{e} — is Ollama running?")


# ╔═══════════════════════════════════════════════════════════════╗
# ║                       API: ADDRESS BOOK                       ║
# ╚═══════════════════════════════════════════════════════════════╝

# The same ContactBook the pipeline uses for "pay Alice", so a contact saved from a chat form
# shows up here and an edit here is what the next "pay Alice" finds. Logs get names only.

class ContactRequest(BaseModel):
    name: str
    address: str


def _contact_error(e: ContactError) -> HTTPException:
    return HTTPException(404 if "not found" in str(e) else 400, str(e))


@app.get("/api/contacts")
def get_contacts():
    return {"contacts": contacts.list_entries()}


@app.post("/api/contacts")
def add_contact(payload: ContactRequest):
    try:
        name, address = contacts.add_contact(payload.name, payload.address.strip())
    except ContactError as e:
        raise _contact_error(e)
    audit_log.add("POLICY", "contacts", f"contact '{name}' added in the address book", "user")
    return next(c for c in contacts.list_entries() if c["name"] == name)


@app.put("/api/contacts/{old_name}")
def update_contact(old_name: str, payload: ContactRequest):
    try:
        name, address = contacts.update_contact(old_name, payload.name, payload.address.strip())
    except ContactError as e:
        raise _contact_error(e)
    label = f"'{old_name}'" if name == old_name else f"'{old_name}' (now '{name}')"
    audit_log.add("POLICY", "contacts", f"contact {label} edited in the address book", "user")
    return next(c for c in contacts.list_entries() if c["name"] == name)


@app.delete("/api/contacts/{name}")
def delete_contact(name: str):
    try:
        contacts.delete_contact(name)
    except ContactError as e:
        raise _contact_error(e)
    audit_log.add("POLICY", "contacts", f"contact '{name}' removed from the address book", "user")
    return {"ok": True}


# ╔═══════════════════════════════════════════════════════════════╗
# ║                          API: PRIVACY                         ║
# ╚═══════════════════════════════════════════════════════════════╝

def _privacy_ledger() -> dict:
    """Who can see what, with the current settings."""
    logs_addr = "shortened" if audit_log.redact else "yes"
    return {
        "parties": ["local model", "local node", "logs", "public chain", "websites you link"],
        "rows": [
            {"data": "private key / seed", "access": ["never", "never", "never", "never", "never"]},
            {"data": "request text", "access": ["redacted", "no", "blocked parts only", "no", "no"]},
            {"data": "addresses you type", "access": ["placeholder", "yes", logs_addr, "if sent", "no"]},
            {"data": "your address", "access": ["no", "yes", logs_addr, "if sent", "no"]},
            {"data": "balance / tx results", "access": ["no", "yes", "no", "yes", "no"]},
            {"data": "web page content", "access": ["redacted", "no", "blocked parts only", "no", "yes"]},
            {"data": "IP / timing", "access": ["n/a", "n/a", "timestamps", "block time", "yes"]},
            {"data": "contacts (name → address)", "access": ["names you type", "no", "names", "if sent", "no"]},
        ],
    }


# ── what left this machine ──────────────────────────────────────────────────
# Summed from the DISCLOSED audit entries (what actually happened), not a fixed table.

PARTY_ORDER = ["public chain", "node", "website", "model"]
PARTY_WHY = {
    "public chain": "every Ethereum transfer is public and permanent: anyone can read it, forever",
    "node": "answers balance, gas and status reads, estimates fees and broadcasts your payments",
    "website": "you linked the page; fetching it is an ordinary HTTP request",
    "model": "interprets your requests; it never sees keys or real addresses and cannot sign",
}


def _disclosure_summary() -> dict:
    rows: dict[tuple[str, str], dict] = {}
    since = None
    for entry in audit_log.entries():
        for d in entry.get("disclosed", []):
            since = since or entry.get("date")
            row = rows.setdefault((d["party"], d["where"]), {
                "party": d["party"], "where": d["where"], "level": d["level"], "count": 0, "seen": [],
                "why": PARTY_WHY.get(d["party"], "")})
            row["count"] += 1
            row["seen"] += [s for s in d["seen"] if s not in row["seen"]]
    # The model is called on every request but is not a node or web call: shown from the settings.
    model, model_local = _endpoint(Config.ollama_url)
    rows[("model", model)] = {"party": "model", "where": "this machine" if model_local else model,
                              "level": "local" if model_local else "remote", "count": None,
                              "seen": ["your messages, addresses as placeholders"],
                              "why": PARTY_WHY["model"]}
    parties = sorted(rows.values(), key=lambda r: PARTY_ORDER.index(r["party"])
                     if r["party"] in PARTY_ORDER else len(PARTY_ORDER))
    return {"since": since, "parties": parties,
            # each item holds whatever the settings: the model may be remote, so it is named apart
            "never_left": ["private key / seed",
                           "real addresses, to the model",
                           "your messages and contact names, to anyone but the model"]}


@app.get("/api/privacy")
def get_privacy():
    node, node_local = _endpoint(Config.rpc_url)
    model, model_local = _endpoint(Config.ollama_url)
    remote = [f"node {node}"] * (not node_local) + [f"model {model}"] * (not model_local)
    return {"ledger": _privacy_ledger(),
            "disclosed": _disclosure_summary(),
            "settings": {"node": _endpoint(Config.rpc_url)[0], "redact_logs": audit_log.redact,
                         "all_local": not remote, "remote": remote}}


@app.post("/api/privacy/settings")
def save_privacy_settings(payload: PrivacySettingsRequest):
    audit_log.set_redact(payload.redact_logs)  # remembered across restarts
    audit_log.add("POLICY", "privacy", f"log redaction {'on' if payload.redact_logs else 'off'}", "user")
    return {"ok": True}


@app.get("/api/audit-log")
def get_audit_log():
    return audit_log.entries()


# ── history: the audit log grouped by transaction ───────────────────────────
# One group per chat request ("flow"), plus everything that later happened to the payments it
# created (authorise, sign, confirm: matched by proposal id). So a payment signed an hour later,
# after other payments were started, still lands in its own group. Entries outside any request
# (settings, contacts, startup checks) and entries without a flow id stand alone.

def _when(ts: float | None) -> str | None:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts)) if ts else None


def _history_tx(p) -> dict:
    """What a transaction history shows for one payment. Addresses and hashes follow the
    log redaction setting, like the audit log."""
    def show(value):
        return value[:6] + "…" + value[-4:] if value and audit_log.redact else value
    m, src = p.message, p.recipient_source or "user"
    swap = p.kind != "transfer"
    return {"id": p.id, "status": p.status, "kind": p.kind,
            "amount": p.details["amount_in"] if swap else wei_to_eth(int(p.tx["value"], 16)),
            "asset": p.details["token_in"] if swap else "ETH",
            "receive": (f"≥ {_round(p.details['min_out'])} {p.details['token_out']}" if p.kind == "swap" else None),
            "received": m.get("received"),
            "to": show(_payee(p)), "contact": m.get("contact"),
            "source": src.removeprefix("external:") if src.startswith("external:")
                      else "contact" if m.get("contact") else "you",
            "network": NETWORKS.get(p.tx["chainId"], f"chain {p.tx['chainId']}"),
            "max_fee": m.get("fee"), "fee": m.get("fee_eth"), "gas_used": m.get("gas_used"),
            "block": m.get("block"), "tx_hash": show(p.tx_hash),
            "created": _when(p.created_at), "authorised": _when(p.authorised_at)}


def _history_kind(entries: list[dict]) -> tuple[str, str]:
    """(kind, title) for a group without a payment: the entry that says the most about it."""
    for kind, event, prefix in (("blocked", "BLOCKED", ""), ("read", "VALIDATED", "read-only"),
                                ("question", "CLARIFIED", ""), ("setting", "POLICY", "")):
        hit = next((e for e in entries if e["event"] == event and e["text"].startswith(prefix)), None)
        if hit:
            return kind, hit["text"]
    return "activity", entries[0]["text"]


def _history() -> list[dict]:
    proposals = {p.id: p for p in store.all()}
    groups: dict[str, dict] = {}
    for i, e in enumerate(audit_log.entries()):
        p = proposals.get(e["ref"])
        key = (p.flow or p.id) if p else e.get("flow") or f"e{i}"
        g = groups.setdefault(key, {"id": key, "entries": [], "tx_ids": []})
        g["entries"].append(e)
        if p and p.id not in g["tx_ids"]:
            g["tx_ids"].append(p.id)
    out = []
    for g in groups.values():
        entries, txs = g["entries"], [_history_tx(proposals[pid]) for pid in g["tx_ids"]]
        kind, title = ("payment", "") if txs else _history_kind(entries)
        first, last = entries[0], entries[-1]
        out.append({"id": g["id"], "kind": kind, "title": title, "transactions": txs,
                    "started": f"{first.get('date', '')} {first['time']}".strip(),
                    "updated": f"{last.get('date', '')} {last['time']}".strip(),
                    "entries": entries, "_order": (f"{first.get('date', '')} {first['time']}", first.get("ts", 0))})
    # Newest first by when the group started. Entries without "ts" sort by date and time only.
    out.sort(key=lambda g: g["_order"], reverse=True)
    for g in out:
        del g["_order"]
    return out


@app.get("/api/history")
def get_history():
    """The audit log as a transaction history: newest first, one group per payment or request."""
    return _history()


# ╔═══════════════════════════════════════════════════════════════╗
# ║             API: STRUCTURED CLARIFICATION ANSWERS             ║
# ╚═══════════════════════════════════════════════════════════════╝

@app.post("/api/clarifications/{cid}/answer")
@_in_flow
@_uses_chat
@_with_progress
def answer_clarification(cid: str, payload: ClarificationAnswer):
    """Complete the stored partial plan with the user's values and run it, with no LLM call."""
    try:
        c = clarifications.take(cid)
    except ProposalError as e:
        raise HTTPException(e.status_code, str(e))
    if c.flow:
        current_flow.set(c.flow)  # the answer continues the request that asked the question
    session = _session(c.session_id)
    log.info("[clarification %s] ▶ user answered %d field(s)", cid, len(payload.values))
    pipeline.stop_requested.discard(c.session_id)  # a stop pressed for an earlier request doesn't carry over
    history_before = list(agent.history.get(c.session_id, []))
    with pipeline_lock:  # shares the session's placeholder map and agent memory
        _take_node_calls()  # start this request with an empty node record
        try:
            result = complete_clarification(c.session_id, c.plan, payload.values, handlers, tainted=c.tainted,
                                            fields=c.fields, contacts=contacts,
                                            confirmed_contacts=payload.confirmed_contacts,
                                            save_contacts=payload.save_contacts,
                                            replace_contacts=payload.replace_contacts,
                                            accounts=accounts, add_accounts=payload.add_accounts)
        except (ValidationError, RedactionError) as e:
            clarifications.reopen(c)  # let the user correct the value
            raise HTTPException(400, str(e))
        except pipeline.Stopped:
            pipeline.stop_requested.discard(c.session_id)
            agent.history[c.session_id] = history_before
            clarifications.reopen(c)  # stopped before anything ran: the form can be sent again
            raise HTTPException(409, "Stopped. Nothing was prepared; you can send the form again.")
        except Exception:
            clarifications.reopen(c)
            raise
    c.message["values"] = dict(payload.values)  # so a reloaded chat shows what was entered
    c.message["confirmed_contacts"] = list(payload.confirmed_contacts)
    c.message["saved_contacts"] = list(result.get("contacts_saved", []))
    c.message["replaced_contacts"] = list(result.get("contacts_replaced", []))
    c.message["added_accounts"] = list(result.get("accounts_added", []))
    clarifications.done(c)  # saves the clarification and the session
    labels = [f["label"] for f in c.fields if f["key"] in payload.values]
    audit_log.add("CLARIFIED", c.id, "user filled in: " + ", ".join(labels), "user")
    for name in result.get("contacts_used", []):
        audit_log.add("VALIDATED", c.id, f"saved contact '{name}' confirmed by the user", "user")
    for name in result.get("contacts_saved", []):
        audit_log.add("POLICY", c.id, f"new contact '{name}' saved to the local contact book", "user")
    for name in result.get("contacts_replaced", []):
        audit_log.add("POLICY", c.id, f"contact '{name}' given a new address by the user", "user")
    for name in result.get("accounts_added", []):
        audit_log.add("POLICY", c.id, f"account '{name}' added from a chat form (ownership signed in MetaMask)", "user")
    _audit_result(c.session_id, result)
    replies = []
    if result.get("contacts_saved"):
        replies.append({"type": "info", "text": "saved to your contacts: " + ", ".join(result["contacts_saved"])})
    if result.get("contacts_replaced"):
        replies.append({"type": "info", "text": "updated address in your contacts: " + ", ".join(result["contacts_replaced"])})
    if result.get("accounts_added"):
        replies.append({"type": "info", "text": "added to your accounts: " + ", ".join(result["accounts_added"])})
    replies += [{"type": "error", "text": f"contact not saved — {e}"} for e in result.get("contacts_not_saved", [])]
    replies += _replies_for(c.session_id, result)
    session["messages"] += replies
    _save_session(c.session_id)
    log.info("[clarification %s] → sent %d reply message(s): %s", cid, len(replies),
             ", ".join(r["type"] for r in replies))
    return {"replies": replies}


# ╔═══════════════════════════════════════════════════════════════╗
# ║                       THE UI (make app)                       ║
# ╚═══════════════════════════════════════════════════════════════╝
# The built React app (frontend/dist, made by `make setup`) is served at / next to /api, so one
# process and one port do everything: http://127.0.0.1:8000. Mounted last, so every /api route
# above wins. Without a build (development with Vite on :5173) nothing is mounted.

UI_DIST = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                       "frontend", "dist")
if os.path.isfile(os.path.join(UI_DIST, "index.html")):
    app.mount("/", StaticFiles(directory=UI_DIST, html=True), name="ui")
