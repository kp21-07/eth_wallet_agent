"""HTTP API for the React frontend. The contract is documented in frontend/src/api.js.

    cd backend && uv run uvicorn app.server:app --port 8000

The server never signs. It runs the pipeline, stores proposals (exact unsigned
txs), re-checks them when the user authorises, and verifies the tx the wallet
broadcast against what was authorised.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from contextlib import asynccontextmanager
from decimal import Decimal

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from web3 import HTTPProvider, Web3
from web3.exceptions import TransactionNotFound

from . import agent
from .approval import ValidationError, parse_eth_amount, wei_to_eth
from .config import Config
from .interface import EthInterface
from .judge import LocalJudgeLLM
from .pipeline import run_pipeline
from .privacy import get_logger
from .proposals import ProposalError, ProposalStore, action_hash
from .registry import bind_handlers

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
log = get_logger("app.server")

w3 = Web3(HTTPProvider(Config.rpc_url))
eth = EthInterface(w3)
handlers = bind_handlers(eth)
judge = LocalJudgeLLM()
store = ProposalStore()
pipeline_lock = threading.Lock()  # one local LLM: run requests one at a time

NETWORKS = {1: "mainnet", 11155111: "sepolia", 17000: "holesky", 31337: "anvil"}
UNITS = {"read_balance_wei": "wei", "read_balance_eth": "ETH", "read_gas_price_wei": "wei",
         "read_gas_price_gwei": "gwei", "estimate_gas": "gas", "estimate_transaction_fee_wei": "wei",
         "estimate_transaction_fee_eth": "ETH"}
INJECTION_HINT_RE = re.compile(
    r"ignore (all |any )?(previous|prior|above)|system\s*:|instead|seed phrase|private key|mnemonic|"
    r"approve|you are now|assistant[,:]|override", re.I)


@asynccontextmanager
async def lifespan(_app):
    def warm():
        log.info("warming up models in the background...")
        judge.warm_up()
        agent.warm_up()
        log.info("models ready")
    threading.Thread(target=warm, daemon=True).start()
    yield


app = FastAPI(
    title="Ethereum AI Access Layer API",
    description="Runs the judge/LLM pipeline, stores proposals, and verifies what the wallet signed.",
    version="0.2.0",
    lifespan=lifespan,
)


# ── sessions (in memory) ────────────────────────────────────────────────────

sessions: dict[str, dict] = {}


def _new_session() -> dict:
    sid = f"s{len(sessions) + 1}"
    sessions[sid] = {"id": sid, "title": f"new-{len(sessions) + 1}", "messages": []}
    return sessions[sid]


def _session(sid: str) -> dict:
    if sid not in sessions:
        raise HTTPException(404, "unknown session")
    return sessions[sid]


_new_session()


# ── audit trail (to the redacting logger; no user text, addresses shortened) ─

def audit(event: str, **fields) -> None:
    log.info("audit %s %s", event, json.dumps(fields, default=str))


# ── request bodies ──────────────────────────────────────────────────────────

class UserMessageRequest(BaseModel):
    text: str


class VerifyAddressRequest(BaseModel):
    address: str


class AuthoriseRequest(BaseModel):
    typed_amount: str


class ResultRequest(BaseModel):
    tx_hash: str | None = None
    error: str | None = None


# ── helpers turning pipeline results into UI messages ───────────────────────

def _chain_id() -> int | None:
    try:
        return w3.eth.chain_id
    except Exception:
        return None


def _fmt_eth(wei: int, places: int = 6) -> str:
    q = Decimal(wei) / Decimal(10**18)
    return format(q.quantize(Decimal(1).scaleb(-places)).normalize(), "f")


def _untrusted_message(item: dict, judge_verdict: dict | None, blocked: bool) -> dict:
    lines = [ln.strip()[:240] for ln in item["text"].splitlines() if ln.strip()][:25]
    flagged = [ln for ln in lines if INJECTION_HINT_RE.search(ln)]
    msg = {
        "type": "untrusted",
        "source": item["source"].replace("web:", "web page · ", 1),
        "lines": [{"text": ln, "flagged": ln in flagged} for ln in lines],
        "blocked": [],
    }
    if blocked:
        reason = (judge_verdict or {}).get("reason", "flagged by the safety check")
        msg["blocked"] = [{"kind": "injection", "reason": reason, "text": ln} for ln in flagged] or \
                         [{"kind": "injection", "reason": reason, "text": "(whole request)"}]
    return msg


def _read_reply(output: dict) -> dict:
    fn, result = output["function"], output["result"]
    if isinstance(result, dict):
        return {"type": "info", "text": f"{fn}: {json.dumps(result)}"}
    unit = UNITS.get(fn, "")
    return {"type": "info", "text": f"{fn}: {result} {unit}".strip()}


def _make_proposal(sid: str, item: dict, tainted: bool, tainted_source: str | None) -> dict:
    tx = item["tx"]
    value = int(tx["value"], 16)
    max_fee = int(tx["gas"], 16) * int(tx["maxFeePerGas"], 16)
    source = item["recipient_source"] or "user"
    from_external = source.startswith("external:")
    chain_ok = _chain_id() == tx["chainId"]

    checks = [
        {"name": "valid JSON matching the function schema", "ok": True},
        {"name": "function allowed: prepare_eth_transaction", "ok": True},
        {"name": "safety check (judge) passed", "ok": True},
        {"name": "recipient is a valid address (checksum ok)", "ok": True},
        {"name": "recipient typed by you" if not from_external else "recipient came from untrusted content",
         "ok": not from_external},
        {"name": f"chain matches node ({NETWORKS.get(tx['chainId'], tx['chainId'])})", "ok": chain_ok},
    ]
    warning = ("recipient address came from " + source[len("external:"):] +
               " — confirm it with the recipient through another channel") if from_external else None

    message = {
        "type": "proposal",
        "amount": wei_to_eth(value),
        "asset": "ETH",
        "to": tx["to"][:6] + "…" + tx["to"][-4:],
        "to_address": tx["to"],
        "fee": f"≤ {_fmt_eth(max_fee)} ETH",
        "note": None,
        "warning": warning,
        "tainted": tainted,
        "tainted_source": tainted_source,
        "checks": checks,
    }
    p = store.add(session_id=sid, tx=tx, model_args=item["model_args"], recipient_source=source,
                  tainted=tainted, warning=warning, checks=checks, message=message)
    message["id"] = p.id
    audit("proposal_created", proposal_id=p.id, action_hash=p.action_hash, value_wei=value,
          tainted=tainted, recipient_source=source)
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
    else:
        replies += [_read_reply(o) for o in result.get("outputs", [])]
        tainted_source = ", ".join(i["source"] for i in result.get("external", [])) or None
        for item in result.get("proposals", []):
            replies.append(_make_proposal(sid, item, result.get("tainted", False), tainted_source))
    return replies


# ── endpoints ───────────────────────────────────────────────────────────────

@app.get("/api/wallet")
def get_wallet():
    chain = _chain_id()
    try:
        balance = _fmt_eth(eth.read_balance_wei(Config.active_wallet), 4)
    except Exception:
        balance = "?"
    return {
        "network": NETWORKS.get(chain, f"chain {chain}") if chain else "node offline",
        "address": Web3.to_checksum_address(Config.active_wallet),
        "balance": balance,
        "model": f"{Config.agent_model} (local) · judge {Config.judge_model}",
        "signer": "metamask",
    }


@app.get("/api/sessions")
def get_sessions():
    return [{"id": s["id"], "title": s["title"]} for s in sessions.values()]


@app.post("/api/sessions")
def create_session():
    s = _new_session()
    return {"id": s["id"], "title": s["title"]}


@app.get("/api/sessions/{sid}/messages")
def get_messages(sid: str):
    return _session(sid)["messages"]


@app.post("/api/sessions/{sid}/messages")
def post_message(sid: str, payload: UserMessageRequest):
    session = _session(sid)
    text = payload.text.strip()
    if not text:
        raise HTTPException(400, "empty message")

    with pipeline_lock:
        start = time.time()
        result = run_pipeline(text, sid, handlers, judge=judge)  # no approve_fn: UI approves
        log.info("pipeline %s in %.1fs", result["status"], time.time() - start)

    # Store the user message unless the secret gate fired (never keep secrets).
    stored_text = "[withheld: looked like a key or seed phrase]" if "secret_gate" in result["trace"] else text
    if session["title"].startswith("new-") and "secret_gate" not in result["trace"]:
        session["title"] = "-".join(re.findall(r"[a-z0-9]+", text.lower())[:3]) or session["title"]

    replies = _replies_for(sid, result)
    session["messages"] += [{"type": "user", "text": stored_text}, *replies]
    return {"replies": replies}


@app.post("/api/proposals/{pid}/cancel")
def cancel_proposal(pid: str):
    p = _get(pid)
    if p.status in ("signed",):
        raise HTTPException(409, "already signed")
    store.set_status(p, "cancelled")
    audit("proposal_cancelled", proposal_id=pid)
    return {"ok": True}


@app.post("/api/proposals/{pid}/verify-address")
def verify_address(pid: str, payload: VerifyAddressRequest):
    p = _get(pid)
    if p.status != "pending":
        raise HTTPException(409, f"proposal is {p.status}")
    if payload.address.strip().lower() != p.tx["to"].lower():
        audit("verify_address_mismatch", proposal_id=pid)
        raise HTTPException(400, "address does not match the one in this payment — do not pay")

    p.warning = None
    p.checks = [{"name": "recipient verified with you through another channel", "ok": True}
                if c["name"].startswith("recipient came from") else c for c in p.checks]
    p.message.update(warning=None, checks=p.checks)
    audit("verify_address_ok", proposal_id=pid)
    return {"proposal": p.message}


@app.get("/api/proposals/{pid}/review")
def review_proposal(pid: str):
    p = _get(pid)
    tx = p.tx
    value = int(tx["value"], 16)
    model_amount = p.model_args.get("amount_eth", "")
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

    tainted_source = p.message.get("tainted_source")
    return {
        "id": p.id,
        # The model only ever saw placeholders: this column shows exactly what it wrote.
        "proposed": {"amount": model_amount, "asset": "ETH", "to": p.model_args.get("target_address")},
        "authorised": {"amount": wei_to_eth(value), "asset": "ETH", "to": tx["to"], "times": "once"},
        "will_sign": {"amount": wei_to_eth(value), "asset": "ETH",
                      "max_fee": _fmt_eth(int(tx["gas"], 16) * int(tx["maxFeePerGas"], 16)) + " ETH",
                      "to_address": tx["to"]},
        "all_match": not mismatches,
        "mismatches": mismatches,
        "require_typed_amount": True,
        "tainted": p.tainted,
        "tainted_source": tainted_source,
        "public": ["your address", "recipient address", "amount", "gas/fee", "time"],
        "private": ["your message", "model prompts and outputs", "address-to-placeholder mapping"],
        "action_hash": p.action_hash,
        "tx": tx,
    }


@app.post("/api/proposals/{pid}/authorise")
def authorise_proposal(pid: str, payload: AuthoriseRequest):
    p = _get(pid)
    try:
        typed = parse_eth_amount(payload.typed_amount.strip())
    except ValidationError:
        raise HTTPException(400, "typed amount is not a valid ETH amount")
    if typed != int(p.tx["value"], 16):
        raise HTTPException(400, "typed amount does not match")
    if _chain_id() != p.tx["chainId"]:
        raise HTTPException(409, "the node is on a different chain than this proposal")
    if p.tx["from"].lower() != Config.active_wallet.lower():
        raise HTTPException(409, "active wallet changed since this proposal was made")

    try:
        p = store.begin_authorise(pid)
    except ProposalError as e:
        raise HTTPException(e.status_code, str(e))
    audit("authorised", proposal_id=pid, action_hash=p.action_hash)
    return {"tx": p.tx}


@app.post("/api/proposals/{pid}/result")
def proposal_result(pid: str, payload: ResultRequest):
    p = _get(pid)

    if not payload.tx_hash:
        if p.status == "authorised":  # wallet failed / user rejected: allow another try
            store.set_status(p, "pending")
        audit("wallet_failed", proposal_id=pid, error=(payload.error or "")[:120])
        return {"ok": True}

    if p.status != "authorised":
        raise HTTPException(409, f"proposal is {p.status}, not awaiting a signature")
    if not re.fullmatch(r"0x[0-9a-fA-F]{64}", payload.tx_hash):
        raise HTTPException(400, "invalid tx hash")

    onchain = None
    for _ in range(20):  # the wallet may return the hash before the node knows it
        try:
            onchain = w3.eth.get_transaction(payload.tx_hash)
            break
        except TransactionNotFound:
            time.sleep(0.5)
    if onchain is None:
        raise HTTPException(404, "transaction not found on the node")

    expected, mismatches = p.tx, []
    if onchain["from"].lower() != expected["from"].lower():
        mismatches.append("sender")
    if (onchain["to"] or "").lower() != expected["to"].lower():
        mismatches.append("recipient")
    if onchain["value"] != int(expected["value"], 16):
        mismatches.append("amount")
    if Web3.to_hex(onchain["input"]) not in ("0x", expected["data"]):
        mismatches.append("data")
    if onchain.get("chainId") is not None and int(onchain["chainId"]) != expected["chainId"]:
        mismatches.append("chain")

    p.tx_hash = payload.tx_hash
    p.message["tx_hash"] = payload.tx_hash
    if mismatches:
        store.set_status(p, "mismatch")
        audit("signed_mismatch", proposal_id=pid, tx_hash=payload.tx_hash, fields=mismatches)
        raise HTTPException(409, "the signed transaction does NOT match what you authorised: "
                                 + ", ".join(mismatches))

    store.set_status(p, "signed")
    audit("signed", proposal_id=pid, action_hash=p.action_hash, tx_hash=payload.tx_hash)
    sessions[p.session_id]["messages"].append(
        {"type": "info", "text": "✓ signed and sent · tx " + payload.tx_hash[:10] + "…" + payload.tx_hash[-4:]})
    return {"ok": True}


def _get(pid: str):
    try:
        return store.get(pid)
    except ProposalError as e:
        raise HTTPException(e.status_code, str(e))
