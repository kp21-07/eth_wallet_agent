"""End-to-end request pipeline.

  1. secret gate          privacy.find_secrets        (abort before any model sees it)
  2. external content     safe_fetch / attachments    (marked untrusted)
  3. redaction            privacy.Redactor            (<ADDR_n>, <TX_n>, <AMT_n>)
  4. judge LLM            judge.LocalJudgeLLM         (UNSAFE -> BLOCKED)
  5. agent LLM            agent.model                 (JSON plan)
  6. parse                approval.parse_transactions
     (missing values "?" and contact names "@Name" -> a form, see STRUCTURED CLARIFICATION)
  7. substitute+validate  approval.canonicalise_txs   (placeholders back, by type)
  8. execute              approval.process_txs        (reads run; sends are only prepared)
  9. approval             the UI, or approve_fn       (never signs: the user's wallet does)

Every component is injectable, so the pipeline is tested without Ollama or a node.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
import itertools
import os
import json
import re
import time
from urllib.parse import urlsplit
from typing import Any, Callable

from web3 import Web3

from . import agent, approval, progress
from .approval import (
    ACTIVE_WALLET, CONTACT_PREFIX, MISSING, _configured_wallet, contact_ref, fill_missing, has_missing, missing_fields,
    missing_question, plan_steps, plan_to_json, ProposedTx, ValidationError, AskUser, canonicalise_txs,
    AMOUNT_UNITS, AMT, is_clarification, is_explanation, parse_address, parse_eth_amount, parse_token,
    parse_token_amount, parse_transactions, parse_tx_hash, process_txs,
)
from .config import Config
from .accounts import AccountBook, AccountError
from .contacts import ContactBook, ContactError, normalise_name
from .interface import EthInterface, Prepared
from .judge import JudgeMarking, LocalJudgeLLM, extract_urls, injection_signals, mark_parts, read_local_file
from .privacy import (
    PLACEHOLDER_RE, ExternalContent, FetchError, PlaceholderTypeError, RedactionError, Redactor, find_secrets,
    get_logger,
    safe_fetch,
)
from .registry import ArgType, Kind, amount_token
from .tokens import TokenError

log = get_logger(__name__)
_request_ids = itertools.count(1)

# Checks for values the model pre-filled in a partial plan (shown in the form).
PARSERS = {ArgType.ADDRESS: parse_address, ArgType.TX_HASH: parse_tx_hash, ArgType.ETH_AMOUNT: parse_eth_amount,
           ArgType.TOKEN: parse_token, ArgType.TOKEN_AMOUNT: parse_token_amount}
AMOUNT_TYPES = (ArgType.ETH_AMOUNT, ArgType.TOKEN_AMOUNT)


def _unit(tx: ProposedTx, arg_type: ArgType) -> str:
    """The unit of an amount argument: ETH, or the step's token (as the model wrote it)."""
    if arg_type is ArgType.ETH_AMOUNT:
        return "ETH"
    raw = amount_token(tx.spec, tx.fn_args)
    return str(raw).strip().upper()[:12] if raw and raw != MISSING else "of the token"


# ╔═══════════════════════════════════════════════════════════════╗
# ║                            STEP LOG                           ║
# ╚═══════════════════════════════════════════════════════════════╝

# Chats whose user pressed stop. Checked whenever a step starts, so a model call already running
# finishes first; the request then ends with status STOPPED.
stop_requested: set[str] = set()


class Stopped(Exception):
    """The user pressed stop; raised when the next step would start."""


class StepLog:
    """Step-by-step progress log for one request, e.g.

        [s1#3] ▶ judge      running gemma4:e4b …
        [s1#3] ✓ judge      SAFE  (0.9s)

    Only counts, function names, verdicts and statuses are logged, never request text, real
    addresses, page content or balances. RedactingFilter is a second safety net.
    Each step also goes to progress.board, which the chat polls to show live progress.
    """

    def __init__(self, session_id: str):
        self.sid = session_id
        self.rid = f"{session_id}#{next(_request_ids)}"
        self.t0 = self._t = time.perf_counter()

    def _emit(self, level, mark, step, msg, args, timed, state):
        elapsed = time.perf_counter() - self._t
        suffix = f"  ({elapsed:.1f}s)" if timed else ""
        log.log(level, f"[%s] {mark} %-10s {msg}{suffix}", self.rid, step, *args)
        progress.board.step(self.sid, step, state, msg % args if args else msg)

    def begin(self, step: str, msg: str = "", *args) -> None:
        if self.sid in stop_requested:
            raise Stopped
        self._t = time.perf_counter()
        self._emit(20, "▶", step, msg, args, timed=False, state="running")

    def ok(self, step: str, msg: str = "", *args) -> None:
        self._emit(20, "✓", step, msg, args, timed=True, state="done")

    def fail(self, step: str, msg: str = "", *args) -> None:
        self._emit(30, "✗", step, msg, args, timed=True, state="failed")

    def note(self, step: str, msg: str = "", *args, warn: bool = False) -> None:
        """Extra detail about the current step (no timing)."""
        self._emit(30 if warn else 20, "·", step, msg, args, timed=False, state="note")

    def done(self, status: str) -> None:
        log.info("[%s] ■ %-10s status=%s  total %.1fs", self.rid, "finished", status,
                 time.perf_counter() - self.t0)
        progress.board.finish(self.sid, "failed" if status in ("BLOCKED", "ERROR", "STOPPED") else "done")

# ╔═══════════════════════════════════════════════════════════════╗
# ║                      SESSIONS AND HELPERS                     ║
# ╚═══════════════════════════════════════════════════════════════╝

ApproveFn = Callable[[dict, list[str]], bool]


@dataclass
class Session:
    redactor: Redactor = field(default_factory=Redactor)


sessions: dict[str, Session] = {}


def get_session(session_id: str) -> Session:
    return sessions.setdefault(session_id, Session())


def reset_session(session_id: str) -> None:
    sessions.pop(session_id, None)
    agent.reset_session(session_id)


def _result(status: str, trace: dict, external: list[ExternalContent] | None = None, **kw) -> dict:
    out = {"status": status, **kw, "trace": trace}
    if external:
        # Shown to the USER (never to a model) so they can see what was read.
        out["external"] = [{"source": c.source, "text": c.text} for c in external]
    return out


def _provenance_warnings(txs: list[ProposedTx], redactor: Redactor) -> tuple[bool, list[str]]:
    """Was any argument of the plan taken from untrusted content?"""
    tainted, warnings = False, []
    for tx in txs:
        for raw, (name, arg_type) in zip(tx.fn_args, tx.spec.args):
            if arg_type not in (ArgType.ADDRESS, ArgType.TX_HASH) or not PLACEHOLDER_RE.fullmatch(raw):
                continue
            source = redactor.source_of(raw) or ""
            if source.startswith("external:"):
                tainted = True
                if tx.kind is Kind.PREPARE:
                    warnings.append(
                        f"{name} was taken from untrusted content ({source[len('external:'):]}). "
                        "Confirm it with the recipient through another channel."
                    )
    return tainted, warnings


def _recipient_source(tx: ProposedTx, redactor: Redactor) -> str | None:
    """Where the recipient of a PREPARE step came from ("user" / "external:<src>")."""
    for raw, (name, _) in zip(tx.fn_args, tx.spec.args):
        if name == "target_address" and PLACEHOLDER_RE.fullmatch(raw):
            return redactor.source_of(raw)
    return None


# ╔═══════════════════════════════════════════════════════════════╗
# ║                            PIPELINE                           ║
# ╚═══════════════════════════════════════════════════════════════╝

def run_pipeline(text: str, session_id: str, handlers: dict[int, Callable], **kwargs) -> dict[str, Any]:
    """Runs one request through every layer, logging each step (see StepLog)."""
    steps = StepLog(session_id)
    history_before = list(agent.history.get(session_id, []))
    try:
        steps.begin("request", "received: %d chars, %d attachment(s)", len(text), len(kwargs.get("attachments") or []))
        result = _run_pipeline(text, session_id, handlers, steps=steps, **kwargs)
    except Stopped:
        stop_requested.discard(session_id)
        agent.history[session_id] = history_before  # a stopped request is not part of the conversation
        steps.fail("request", "stopped by the user")
        result = _result("STOPPED", {})
    except Exception as e:
        steps.fail("request", "crashed: %s", type(e).__name__)
        raise
    result["trace"]["request_id"] = steps.rid
    steps.done(result["status"])
    return result


def _run_pipeline(
    text: str,
    session_id: str,
    handlers: dict[int, Callable],
    *,
    attachments: list[str | ExternalContent] | None = None,
    approve_fn: ApproveFn | None = None,
    judge: LocalJudgeLLM | None = None,
    agent_fn: Callable[..., str | None] = agent.model,
    explain_fn: Callable[..., str | None] = agent.explain,
    fetch: Callable[[str], ExternalContent] = safe_fetch,
    contacts: ContactBook | None = None,
    accounts: AccountBook | None = None,
    tagged_contacts: list[str] | tuple[str, ...] = (),
    steps: StepLog,
) -> dict[str, Any]:
    """Returns {"status": ..., ..., "trace": {...}}.

    status: BLOCKED | ERROR | CLARIFY | EXPLAIN | NEEDS_INPUT | COMPLETED | AWAITING_APPROVAL | APPROVED | REJECTED
    `trace` records what each layer saw and decided (redacted), for the audit log and tests.
    """
    session = get_session(session_id)
    redactor = session.redactor
    judge = judge or LocalJudgeLLM()
    trace: dict[str, Any] = {}

    # ── 1. secret gate ──────────────────────────────────────────────────────
    # Before anything is logged, fetched or shown to a model.
    steps.begin("secrets", "scanning for private keys / seed phrases")
    kinds = find_secrets(text) + [k for a in attachments or [] if isinstance(a, str) for k in find_secrets(a)]
    if kinds:
        steps.fail("secrets", "BLOCKED: %s — nothing sent to any model", ", ".join(sorted(set(kinds))))
        trace["secret_gate"] = sorted(set(kinds))
        return _result("BLOCKED", trace, reason="Your message looks like it contains a private key or "
                       "seed phrase. It was not processed. Never share these with anyone, including this assistant.")

    steps.ok("secrets", "none found")

    # ── 2. untrusted external content ───────────────────────────────────────
    external: list[ExternalContent] = []
    fetch_errors: list[str] = []
    urls = extract_urls(text)
    for url in urls:
        host = urlsplit(url).netloc or "?"
        steps.begin("fetch", "fetching untrusted page from %s", host)
        try:
            content = fetch(url)
        except FetchError as e:
            steps.fail("fetch", "%s: %s", host, e)
            fetch_errors.append(f"{url}: {e}")
            continue
        if find_secrets(content.text):
            steps.fail("fetch", "%s: content withheld (contains secret-like data)", host)
            fetch_errors.append(f"{url}: content withheld (contains secret-like data)")
            continue
        steps.ok("fetch", "%s: %d chars of text (marked untrusted)", host, len(content.text))
        external.append(content)
    for i, att in enumerate(attachments or []):
        try:
            if isinstance(att, ExternalContent):  # an uploaded file, already turned into text
                snippet, source_name = att.text, att.source
            elif isinstance(att, str) and os.path.exists(att):
                snippet = read_local_file(att)
                source_name = f"attachment:{os.path.basename(att)}"
            else:
                snippet = str(att)
                source_name = f"attachment:{i}"
            if find_secrets(snippet):
                fetch_errors.append(f"{source_name}: content withheld (contains secret-like data)")
                continue
            external.append(ExternalContent(source=source_name, text=snippet))
        except Exception as e:
            fetch_errors.append(f"attachment {i}: {e}")
    trace["external_sources"] = [c.source for c in external]
    if fetch_errors:
        trace["fetch_errors"] = fetch_errors
    if not urls and not attachments:
        steps.ok("external", "no URLs or attachments — request is not tainted")
    elif attachments:
        steps.ok("external", "%d attachment(s) added as untrusted content", len(attachments))

    # ── 3. redaction ────────────────────────────────────────────────────────
    # Models only ever see placeholders.
    steps.begin("redact", "replacing addresses / tx hashes with placeholders")
    before = len(redactor.entries)
    red_text = redactor.redact(text, "user")
    red_external = [ExternalContent(c.source, redactor.redact(c.text, f"external:{c.source}"))
                    for c in external]
    trace["redacted_input"] = red_text
    new = list(redactor.entries)[before:]
    # Addresses the user wrote in THIS message (not pages, not earlier messages).
    new_user_addresses = [ph for ph in new if ph.startswith("<ADDR_") and redactor.source_of(ph) == "user"]
    steps.ok("redact", "%s new placeholder(s)%s, %d known this session", len(new) or "no",
             " " + ", ".join(new) if new else "", len(redactor.entries))

    # ── 4. judge ────────────────────────────────────────────────────────────
    steps.begin("judge", "running %s on redacted request%s …", getattr(judge, "model", "judge"),
                f" + {len(red_external)} untrusted block(s)" if red_external else "")
    decision, evaluated_text = judge.evaluate_intent(red_text, external=red_external)
    signals = injection_signals(red_text, red_external)  # rule-based; names the attack type
    trace["judge"] = {"decision": decision, "reason": f"intent marked as {decision}",
                      "signals": signals, "evaluated_text": evaluated_text}
    if decision != "SAFE":
        steps.fail("judge", "UNSAFE — request blocked, agent not called")
        steps.begin("explain", "asking %s to mark the unsafe part of the input …", getattr(judge, "model", "judge"))
        if hasattr(judge, "mark_unsafe"):
            marking = judge.mark_unsafe(evaluated_text)
        else:
            marking = JudgeMarking("judge gave no reason", [])
        sources = [("your message", red_text)] + [(c.source, c.text) for c in red_external]
        marked, not_found = mark_parts(marking.parts, sources)
        trace["judge"].update(reason=marking.reason, unverified_parts=not_found,
                              unsafe_parts=[{**vars(m), "display": redactor.restore(m.text)} for m in marked])
        steps.ok("explain", "judge says: %s", marking.reason)
        for m in marked:
            steps.note("unsafe", "in %s: %s", m.where, m.excerpt, warn=True)
        for q in not_found:
            steps.note("unsafe", "judge quoted text that is NOT in the input (paraphrased?), ignored: %s", q)
        if not marked:
            steps.note("unsafe", "judge did not mark a verifiable part%s",
                       f"; rule-based scan found: {'; '.join(signals)}" if signals
                       else " and the rule-based scan found nothing — blocked on the judge's judgement alone")

        # For the user (not a log): show the unsafe part with real values restored.
        shown = "; ".join(f"“{redactor.restore(m.text)}” (in {m.where})" for m in marked[:2])
        user_reason = marking.reason + (f" — unsafe part: {shown}" if shown
                                        else (f" (detected: {'; '.join(signals)})" if signals else ""))
        return _result("BLOCKED", trace, external, reason=f"Request blocked by the safety check: {user_reason}")

    steps.ok("judge", "SAFE")
    if signals:
        # Not blocked (the judge decides), but worth knowing for the failure analysis.
        steps.note("judge", "judge said SAFE, but the rule-based scan flagged: %s", "; ".join(signals), warn=True)

    # ── 5. agent ────────────────────────────────────────────────────────────
    steps.begin("agent", "running %s to build a JSON plan …", Config.agent_model)
    raw = agent_fn(red_text, session_id, red_external)
    trace["model_proposal"] = raw
    if raw is None:
        steps.fail("agent", "no answer from Ollama")
        return _result("ERROR", trace, external, message="The local model is unavailable.")

    steps.ok("agent", "plan received (%d chars)", len(raw))

    # Valid addresses / hashes are placeholders by now, so any "0x…" left is broken. Say so in
    # code (the model often misses it), together with whatever the model wanted to ask.
    if bad := _broken_hex_notes(red_text):
        question = " ".join(bad)
        try:
            txs = parse_transactions(raw)
            if is_clarification(txs):
                question += " Also: " + txs[0].fn_args[0]
        except ValidationError:
            pass
        steps.ok("validate", "%d broken address/hash in the message — asking the user, nothing runs", len(bad))
        agent.forget_last_turn(session_id)
        agent.record_turn(session_id, red_text, json.dumps(
            {"0": {"fn_index": 10, "fn_name": "request_clarification", "arg_0": question}},
            ensure_ascii=False, separators=(",", ":")))
        return _result("CLARIFY", trace, external, question=redactor.restore(question))

    # ── 6-7. parse, substitute, validate ────────────────────────────────────
    steps.begin("validate", "parsing plan, substituting placeholders, checking every argument")
    try:
        try:
            txs = parse_transactions(raw)
        except AskUser:
            raise
        except ValidationError as e:  # malformed plan (bad JSON, unknown function…): ask to rephrase
            raise AskUser(str(e)) from None
        txs = _ether_units_are_eth(txs)
        model_txs = txs  # as the model wrote it (sender resolution below may turn a sender into a form field)
        txs, senders = _resolve_accounts(txs, redactor, red_text, accounts)
        txs, tagged = _resolve_tagged_contacts(txs, redactor, red_text, contacts, tagged_contacts)
        # The user's own words: this message and their earlier ones in this chat ("send the same
        # again"). Not the assistant's replies, and not untrusted content (never kept in history).
        users_words = "\n".join([red_text] + [u for u, _ in agent.history.get(session_id, [])])
        txs, unnamed = _unnamed_tokens(txs, users_words)
        txs, misread = _misread_token_amounts(txs, users_words)
        misread.update(unnamed)
        checks, from_external = _unwritten_amounts(txs, users_words, red_external, redactor,
                                                   balance_of=handlers.get(1))
        checks.update(misread)
        trace["amount_checks"] = checks
        invalid = _has_invalid(txs, redactor)  # raises on an invented placeholder (that layer reports it)
        _check_no_address_dropped(model_txs, new_user_addresses, redactor, accounts)
        if has_missing(txs) or senders or checks or invalid:
            # Ask in one form: missing values, invalid ones (cleared, with a note), amounts the user
            # didn't write (pre-filled, with a note), tokens they didn't name and token amounts
            # written next to another token (both cleared, with a note).
            return _needs_input(txs, redactor, external, steps, trace, user_text=red_text, contacts=contacts,
                                senders=senders, checks=checks)
        txs = canonicalise_txs(txs, redactor.substitute)
        _check_senders(txs, accounts)
    except (ValidationError, RedactionError) as e:
        steps.fail("validate", "REJECTED model output: %s", e)
        agent.forget_last_turn(session_id)
        trace["rejected"] = str(e)
        if isinstance(e, RedactionError):  # the model named an address / hash the user never gave
            return _result("ERROR", trace, external, message=(
                "I couldn't match an address or transaction hash in the plan to one you wrote. "
                "Please paste the full address (0x + 40 hex characters) or hash (0x + 64) again."))
        if isinstance(e, AskUser):  # fixable by saying more: ask a prepared question, don't fail
            agent.record_turn(session_id, red_text, json.dumps(
                {"0": {"fn_index": 10, "fn_name": "request_clarification", "arg_0": e.question}},
                ensure_ascii=False, separators=(",", ":")))
            return _result("CLARIFY", trace, external, question=redactor.restore(e.question))
        return _result("ERROR", trace, external, message=f"The model's proposal was rejected: {e}")

    amount_warnings = [f"The amount ({amount}{'' if re.search('[a-zA-Z]', amount) else ' ETH'}) was taken from untrusted content ({source}), not from your "
                       "message. Check it is what you expect to pay." for amount, source in from_external]
    result = _execute_plan(txs, redactor=redactor, external=external, handlers=handlers,
                           approve_fn=approve_fn, steps=steps, trace=trace, extra_warnings=amount_warnings,
                           session_id=session_id, red_external=red_external, explain_fn=explain_fn)
    for item in result.get("proposals", []):  # shown by name on the proposal card
        if item["step"] in tagged:
            item["contact_name"] = tagged[item["step"]]
    if tagged:
        result["contacts_used"] = sorted(set(tagged.values()))
    return result


def _execute_plan(txs: list[ProposedTx], *, redactor: Redactor, external: list[ExternalContent],
                  handlers: dict[int, Callable], approve_fn: ApproveFn | None, steps: StepLog,
                  trace: dict[str, Any], extra_taint: bool = False,
                  extra_warnings: list[str] = (), session_id: str = "",
                  red_external: list[ExternalContent] | None = None,
                  explain_fn: Callable[..., str | None] = agent.explain) -> dict[str, Any]:
    """Validated plan -> clarification, explanation, reads, unsigned transactions, approval.
    Used by normal requests and by answered structured clarifications."""
    tainted, warnings = _provenance_warnings(txs, redactor)
    warnings += list(extra_warnings)
    tainted = tainted or bool(external) or extra_taint
    trace["tainted"] = tainted
    steps.ok("validate", "%d step(s) OK: %s%s", len(txs), " → ".join(tx.fn_name for tx in txs),
             "  [TAINTED: untrusted content involved]" if tainted else "")

    if is_clarification(txs):
        steps.ok("clarify", "model asked the user a question — nothing executed")
        return _result("CLARIFY", trace, external, question=txs[0].args[0])

    # One explanation step may stand alone or sit beside reads / transfers (it never touches the node).
    explanation = None
    if ask := next((tx for tx in txs if tx.kind is Kind.EXPLAIN), None):
        steps.begin("explaining", "running %s to answer your question …", Config.agent_model)
        answer = explain_fn(ask.fn_args[0], session_id, red_external)
        if not answer:
            steps.fail("explaining", "no answer from Ollama")
            agent.forget_last_turn(session_id)
            return _result("ERROR", trace, external, message="The local model is unavailable.")
        explanation = redactor.restore(answer)
        steps.ok("explaining", "explanation ready (%d chars)", len(explanation))
        if is_explanation(txs):
            return _result("EXPLAIN", trace, external, explanation=explanation, question=ask.args[0])

    # ── 8. execute reads, build unsigned transactions ───────────────────────
    steps.begin("execute", "running %d step(s) against the local node (reads run, sends are only PREPARED)",
                len(txs))
    try:
        outputs = process_txs(txs, handlers)
    except TokenError as e:  # a token / swap problem: its message is written for the user
        steps.fail("execute", "token / swap refused: %s", e)
        return _result("ERROR", trace, external, message=f"Can't do that: {e}.")
    except Exception as e:  # RPC / node errors: report the type, not internals
        steps.fail("execute", "node/RPC error: %s", type(e).__name__)
        return _result("ERROR", trace, external, message=f"Execution failed ({type(e).__name__}).")

    results = [{"step": tx.step, "function": tx.fn_name, "result": out}
               for tx, out in zip(txs, outputs) if tx.kind is Kind.READ]
    # One proposal per transaction to sign. A swap may be two: an approval, then the swap
    # (kind "approve" / "swap", same step; the swap waits for the approval, see server.py).
    prepared, proposals = [], []
    for tx, out in zip(txs, outputs):
        if tx.kind is not Kind.PREPARE:
            continue
        parts = out.txs if isinstance(out, Prepared) else [("transfer", out)]
        for part, (kind, unsigned) in enumerate(parts):
            prepared.append(unsigned)
            proposals.append({
                "step": tx.step,
                "kind": kind,
                "part": part, "parts": len(parts),
                "details": dict(out.details) if isinstance(out, Prepared) else {},
                "model_args": {n: redactor.restore(a) if t is ArgType.ETH_AMOUNT else a  # as the model wrote them,
                               for a, (n, t) in zip(tx.fn_args, tx.spec.args)},          # <AMT_n> shown as the amount
                "recipient_source": _recipient_source(tx, redactor),
                "tx": EthInterface.to_wallet_request(unsigned),
            })

    steps.ok("execute", "%d read(s) done, %d unsigned transaction(s) built", len(results), len(prepared))

    if not prepared:
        return _result("COMPLETED", trace, external, outputs=results, explanation=explanation)

    if tainted and not warnings:
        warnings.append("Untrusted external content was in the model's context. "
                        "Check this matches what YOU asked for.")
    unsigned = [EthInterface.to_wallet_request(tx) for tx in prepared]

    # ── 9. user approval ────────────────────────────────────────────────────
    # The backend never signs; approved txs go to the user's wallet.
    if approve_fn is None:
        steps.ok("approval", "%d proposal(s) handed to the UI — waiting for the user (backend never signs)",
                 len(proposals))
        return _result("AWAITING_APPROVAL", trace, external, outputs=results, explanation=explanation, prepared=unsigned,
                       proposals=proposals, warnings=warnings, tainted=tainted)

    steps.begin("approval", "asking the user to approve %d transaction(s)", len(prepared))
    decisions = [approve_fn(tx, warnings) for tx in prepared]
    steps.ok("approval", "user decisions: %s", decisions)
    trace["user_decisions"] = decisions
    if not all(decisions):
        return _result("REJECTED", trace, external, outputs=results, explanation=explanation)
    return _result("APPROVED", trace, external, outputs=results, explanation=explanation, unsigned_transactions=unsigned,
                   warnings=warnings, tainted=tainted)


# ── values the model wrote that the user must look at ───────────────────────

def _has_invalid(txs: list[ProposedTx], redactor: Redactor) -> bool:
    """Does the plan contain a value that would fail its check (zero address, address without
    0x, an address in a tx-hash slot, a bad amount)? Those go to the form, cleared, with a note.
    An unknown / invented placeholder raises RedactionError here (the plan is rejected)."""
    for tx in txs:
        for raw, (_, arg_type) in zip(tx.fn_args, tx.spec.args):
            if raw in (MISSING, ACTIVE_WALLET) or arg_type not in PARSERS or contact_ref(raw) is not None:
                continue
            try:
                PARSERS[arg_type](redactor.substitute(raw, arg_type))
            except (ValidationError, PlaceholderTypeError):
                return True
    return False


# "0x…" as people paste it, including cut-short forms ("0x71C...89A", "0x71C…89A").
_HEXISH_RE = re.compile(r"(?<![0-9a-zA-Z])0x[0-9a-zA-Z]*(?:(?:\.{2,}|…)[0-9a-zA-Z]*)?")


def _broken_hex_notes(red_text: str) -> list[str]:
    """One plain sentence per "0x…" in the (redacted) message that is not a full address or tx
    hash: valid ones were already replaced by <ADDR_n> / <TX_n>."""
    notes = []
    for m in dict.fromkeys(_HEXISH_RE.findall(red_text)):
        digits = m[2:]
        if "." in digits or "…" in digits:
            why = "looks cut short"
        elif bad := sorted({c for c in digits if c not in "0123456789abcdefABCDEF"}):
            why = "contains characters that are not hex digits (" + ", ".join(bad) + ")"
        else:
            why = f"has {len(digits)} hex digits"
        notes.append(f"“{m}” is not a valid address or transaction hash: it {why}. An address is 0x + 40 hex "
                     "digits, a transaction hash 0x + 64. Please paste it in full.")
    return notes


# A number as people write it: 1, 0.05, .5, 1,000, 1,000.5 (not digits inside a word or hex string).
_NUMBER_RE = re.compile(r"(?<![\w.,\-−])(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?|\.\d+)(?![\d])(?!\.\d)")


def _amounts_in(text: str) -> set:
    """Every (number, unit as power of ten of wei) written in `text`; the unit is the word right
    after the number ("0.5 ETH" -> (0.5, 18), "50000 gwei" -> (50000, 9)), None if there is none."""
    from decimal import Decimal, InvalidOperation
    text = PLACEHOLDER_RE.sub(" ", text or "")
    found = set()
    for m in _NUMBER_RE.finditer(text):
        unit = re.match(r"\s*([a-zA-Z]+)", text[m.end():])
        try:
            found.add((Decimal(m.group(1).replace(",", "")),
                       AMOUNT_UNITS.get(unit.group(1).lower()) if unit else None))
        except InvalidOperation:
            pass
    return found


def _numbers_in(text: str) -> set:
    """Every number written in `text` (placeholders like <ADDR_1> removed first)."""
    from decimal import Decimal, InvalidOperation
    found = set()
    for m in _NUMBER_RE.finditer(PLACEHOLDER_RE.sub(" ", text or "")):
        try:
            found.add(Decimal(m.group(1).replace(",", "")))
        except InvalidOperation:
            pass
    return found


def _unwritten_amounts(txs: list[ProposedTx], user_text: str, external: list[ExternalContent],
                       redactor: Redactor, balance_of: Callable[[str], str] | None = None
                       ) -> tuple[dict[str, str], list[tuple[str, str]]]:
    """Amounts must be COPIED, never worked out: each ETH amount in the plan must be written as a
    number in the user's own words (this message or an earlier one in the chat). "Send half of
    4.2" -> 2.1 is not, so it is shown pre-filled in the form with a note and the sender's real
    balance, for the user to confirm or correct.
    An amount found only in a web page / file is allowed (that content is already marked
    untrusted) but gets a warning on the card.
    Returns ({field key: note}, [(amount, source) taken from untrusted content])."""
    from decimal import Decimal, InvalidOperation
    mine = _amounts_in(user_text)   # (number, unit): a bare "50" doesn't vouch for "50" ETH
    theirs = [(c.source, _numbers_in(c.text)) for c in external]
    checks, from_external = {}, []
    for tx in txs:
        if tx.kind not in (Kind.PREPARE, Kind.DRAFT):  # a draft's estimate should be for the right amount too
            continue
        for key, raw, (_, arg_type) in zip(tx.spec.arg_keys, tx.fn_args, tx.spec.args):
            if arg_type not in AMOUNT_TYPES or raw == MISSING:
                continue
            if PLACEHOLDER_RE.fullmatch(str(raw)):  # <AMT_n>: copied from the text it was taken from
                source = redactor.source_of(raw) or ""
                if source.startswith("external:"):
                    from_external.append((redactor.restore(raw), source[len("external:"):]))
                continue  # the user's own words; an unknown or wrong-kind placeholder fails substitution
            unit = _unit(tx, arg_type)
            if arg_type is ArgType.TOKEN_AMOUNT:  # in the token sold ("50 USDC"): the number must be written
                try:
                    amount = Decimal(str(raw).strip())
                except InvalidOperation:
                    continue  # not a number: _has_invalid sends it to the form
                shown = f"{str(raw).strip()} {unit}"
                written = amount in _numbers_in(user_text)
            else:
                m = AMT.fullmatch(str(raw).strip())
                places = m and AMOUNT_UNITS.get((m.group(3) or "eth").lower())
                if places is None:
                    continue  # not an amount: _has_invalid sends it to the form
                amount = Decimal(m.group(1) + "." + (m.group(2) or "0"))
                shown = str(raw).strip() if m.group(3) else f"{raw} ETH"
                written = (amount, places) in mine
            if written:
                continue
            source = next((src for src, numbers in theirs if amount in numbers), None)
            if source is not None:
                from_external.append((shown, source))
                continue
            note = (f"{shown} isn't written in your message with that unit — the assistant worked it out "
                    "or assumed the unit. Check it before continuing")
            balance = _sender_balance(tx, redactor, balance_of) if unit == "ETH" else None
            checks[f"{tx.step}.{key}"] = note + (f" (your balance: {balance} ETH)" if balance else "")
    return checks, from_external


def _sender_balance(tx: ProposedTx, redactor: Redactor, balance_of: Callable[[str], str] | None) -> str | None:
    """The real balance of the step's sender, for the amount note. None if unknown / node down."""
    if balance_of is None:
        return None
    raw = tx.fn_args[0]
    try:
        if raw == ACTIVE_WALLET:
            address = approval.active_wallet()
        elif raw == MISSING or contact_ref(raw) is not None:
            return None
        else:
            address = parse_address(redactor.substitute(raw, ArgType.ADDRESS))
        return str(balance_of(address))
    except Exception:  # best effort: the note still says to check the amount
        return None


# ── what the plan leaves out or misreads ────────────────────────────────────

def _check_no_address_dropped(txs: list[ProposedTx], new_addresses: list[str], redactor: Redactor,
                              accounts: AccountBook | None) -> None:
    """Never build something that moves money while ignoring an address the user just gave:
    the plan would do something other than what was asked ("send 100 USDC to 0x…" read as a
    swap, which has nowhere to put a recipient). Your own accounts are exempt (the sender is
    often written as $ACTIVE_WALLET). A clarification, or a plan without a PREPARE step, is fine."""
    if not any(tx.kind is Kind.PREPARE for tx in txs):
        return
    for tx in txs:  # an address the user will be asked for: they choose the recipient themselves
        for raw, (name, arg_type) in zip(tx.fn_args, tx.spec.args):
            if name == "target_address" and raw == ACTIVE_WALLET:  # canonicalise_txs asks for the recipient
                return
            if arg_type is ArgType.ADDRESS and raw not in (ACTIVE_WALLET,):
                if raw == MISSING or contact_ref(raw) is not None:
                    return
                try:
                    parse_address(redactor.substitute(raw, ArgType.ADDRESS))
                except (ValidationError, RedactionError):
                    return
    used = {raw for tx in txs for raw in tx.fn_args}
    for ph in new_addresses:
        if ph in used:
            continue
        value = redactor.restore(ph)
        mine = (accounts.by_address(value) if accounts is not None else None) \
            or value.lower() == str(_configured_wallet()).lower()
        if mine:
            continue
        raise ValidationError(
            f"your message gives the address {value[:6]}…{value[-4:]}, but the plan doesn't use it, so it would "
            "do something other than what you asked. Nothing was prepared. Note: swapped tokens always go to your "
            "own account; to pay someone in a token, ask to send it")


# Words besides its symbol that name a token next to an amount: "0.5 ether", "Ξ 0.5".
_AMOUNT_WORDS = {"ETH": {"eth", "ether", "ethers", "Ξ"}}


# Words right before an amount that make it the amount RECEIVED ("get me 500 DAI", "buy 100 USDC",
# "swap ETH for 50 DAI"). Only the amount sold can be given, so such an amount is asked for again.
_RECEIVE_WORDS = {"get", "buy", "buying", "receive", "want", "need", "gimme", "for", "into"}


def _received_amount(text: str, amount) -> bool:
    """Is `amount` written right after a receive word (within two words)?"""
    from decimal import Decimal, InvalidOperation
    clean = PLACEHOLDER_RE.sub(" ", text or "")
    for m in _NUMBER_RE.finditer(clean):
        try:
            if Decimal(m.group(1).replace(",", "")) != amount:
                continue
        except InvalidOperation:
            continue
        before = re.findall(r"[^\W\d_]+", clean[:m.start()])[-2:]
        if any(w.lower() in _RECEIVE_WORDS for w in before):
            return True
    return False


def _words_around(text: str, amount) -> list[tuple[str, str]]:
    """(word before, word after) for every place `amount` is written in `text`."""
    from decimal import Decimal, InvalidOperation
    out = []
    clean = PLACEHOLDER_RE.sub(" ", text or "")
    for m in _NUMBER_RE.finditer(clean):
        try:
            if Decimal(m.group(1).replace(",", "")) != amount:
                continue
        except InvalidOperation:
            continue
        before = re.search(r"([^\W\d_]+|Ξ)\s*$", clean[:m.start()])
        after = re.match(r"\s*([^\W\d_]+|Ξ)", clean[m.end():])
        out.append((before.group(1) if before else "", after.group(1) if after else ""))
    return out


def _names_token(word: str, symbol: str) -> bool:
    word = word.lower()
    return word == symbol.lower() or word in _AMOUNT_WORDS.get(symbol, set())


def _names_symbol(symbol: str, text: str) -> bool:
    """Is the token written in `text`? Also right after a number ("0.05eth") or after "$"."""
    for word in (symbol, *_AMOUNT_WORDS.get(symbol, ())):
        if re.search(r"(?<![^\W\d_])" + re.escape(word) + r"(?![^\W_])", text or "", re.I):
            return True
    return False


_ETHER_AMOUNT = re.compile(r"<AMT_\d+>")  # only Ether units (wei, gwei, finney…) become <AMT_n>


def _ether_units_are_eth(txs: list[ProposedTx]) -> list[ProposedTx]:
    """An <AMT_n> is always an amount of ETH, so it never goes into a token transfer ([ID: 16]):
    "5 USDC and 2000000 gwei to X" with the gwei as a "token" is an ETH send ([ID: 7]), checked like
    any other; "1000000 wei of USDC" is asked about, since wei doesn't measure USDC."""
    out = []
    for tx in txs:
        if tx.fn_name != "prepare_token_transfer":
            out.append(tx)
            continue
        source, target, token, amount = tx.fn_args
        if _ETHER_AMOUNT.fullmatch(token) and amount in (token, MISSING) or \
                token.upper() in ("ETH", "ETHER") and _ETHER_AMOUNT.fullmatch(amount):
            eth_amount = token if _ETHER_AMOUNT.fullmatch(token) else amount
            out.append(replace(tx, fn_idx=7, fn_name="prepare_eth_transaction", fn_args=[source, target, eth_amount]))
        elif _ETHER_AMOUNT.search(token) or _ETHER_AMOUNT.search(amount):
            raise AskUser(f"Ether-unit amount in a token transfer: {token!r} / {amount!r}",
                          f"{_ETHER_AMOUNT.search(token + amount).group(0)} is in an Ether unit (wei, gwei…), which "
                          f"only measures ETH. How much {token if not _ETHER_AMOUNT.search(token) else 'of the token'} "
                          "do you want to send (e.g. \"5 USDC\"), or did you mean to send ETH?")
        else:
            out.append(tx)
    return out


def _unnamed_tokens(txs: list[ProposedTx], user_text: str) -> tuple[list[ProposedTx], dict[str, str]]:
    """Like contact names: a token a swap sells or buys (or a transfer sends) must be named in the user's own words,
    so neither the model nor a web page / file can choose it. Otherwise the field is cleared
    and asked for, with a note."""
    notes: dict[str, str] = {}
    out = []
    for tx in txs:
        if tx.kind is not Kind.PREPARE:
            out.append(tx)
            continue
        args = list(tx.fn_args)
        tokens_given = [str(a).strip() for a, (_, t) in zip(args, tx.spec.args) if t is ArgType.TOKEN]
        if tokens_given and all(t and t != MISSING and not _names_symbol(t.upper(), user_text)
                                for t in tokens_given):
            # Not one token of this step is in the user's words: it isn't something they asked for
            # (e.g. "pay this invoice" for an invoice in USDC). Refused, not turned into a form.
            raise ValidationError("your message doesn't name the token of this step, so it isn't something you "
                                  "asked for. Nothing was prepared")
        for i, (key, (_, arg_type)) in enumerate(zip(tx.spec.arg_keys, tx.spec.args)):
            raw = str(args[i]).strip()
            if arg_type is not ArgType.TOKEN or raw == MISSING or not raw:
                continue
            if _names_symbol(raw.upper(), user_text):
                continue
            args[i] = MISSING
            notes[f"{tx.step}.{key}"] = f"the assistant chose “{raw[:12]}”, but your message doesn't name it — pick the token"
        out.append(replace(tx, fn_args=args))
    return out, notes


def _misread_token_amounts(txs: list[ProposedTx], user_text: str) -> tuple[list[ProposedTx], dict[str, str]]:
    """A swap's amount is what it SELLS (a token transfer's, what it sends), so the user must have
    written it next to that token.
    "Buy 100 USDC with ETH" read as "sell 100 ETH" is caught here: 100 is written next to USDC.
    Such an amount is cleared and asked for in the form, with a note (never kept pre-filled:
    continuing as is would sell the wrong amount). An amount that isn't in the user's words at
    all is left to _unwritten_amounts."""
    from decimal import Decimal, InvalidOperation
    notes: dict[str, str] = {}
    out = []
    for tx in txs:
        if tx.kind is not Kind.PREPARE:
            out.append(tx)
            continue
        args = list(tx.fn_args)
        named = dict(zip((n for n, _ in tx.spec.args), args))
        for i, (key, (_, arg_type)) in enumerate(zip(tx.spec.arg_keys, tx.spec.args)):
            raw, token = args[i], str(amount_token(tx.spec, args) or "").strip().upper()
            verb = "sell" if "token_in" in named else "send"
            if arg_type is not ArgType.TOKEN_AMOUNT or raw == MISSING or not token or token == MISSING:
                continue
            try:
                amount = Decimal(str(raw).strip())
            except InvalidOperation:
                continue
            around = _words_around(user_text, amount)
            if around and verb == "sell" and _received_amount(user_text, amount):
                args[i] = MISSING
                notes[f"{tx.step}.{key}"] = (f"{str(raw).strip()} reads as an amount you'd receive; only the amount "
                                             "you sell can be given — check which token you sell and enter how much")
                continue
            if not around or any(_names_token(b, token) or _names_token(a, token) for b, a in around):
                continue
            beside = next((a or b for b, a in around if a or b), "")
            args[i] = MISSING
            notes[f"{tx.step}.{key}"] = (
                f"{str(raw).strip()} is written next to “{beside[:20]}” in your message, not {token}"
                if beside else f"{str(raw).strip()} has no token next to it in your message"
            ) + f" — enter how much {token} to {verb}"
        out.append(replace(tx, fn_args=args))
    return out, notes


_KIND_NAMES = {"ADDR": "an address", "TX": "a transaction hash", "AMT": "an ETH amount (wei, gwei… are units of ETH)",
               ArgType.ADDRESS.value: "an address", ArgType.TX_HASH.value: "a transaction hash",
               ArgType.TOKEN.value: "a token symbol (like USDC)", ArgType.TOKEN_AMOUNT.value: "an amount of the token",
               ArgType.ETH_AMOUNT.value: "an amount"}


# ╔═══════════════════════════════════════════════════════════════╗
# ║                    STRUCTURED CLARIFICATION                   ║
# ╚═══════════════════════════════════════════════════════════════╝

def _named_in(name: str, text: str) -> bool:
    """Is `name` written in `text` as whole words (any case, any spacing)?"""
    words = [re.escape(w) for w in name.split()]
    return re.search(r"(?<![A-Za-z0-9])" + r"\s+".join(words) + r"(?![A-Za-z0-9])", text, re.I) is not None


def _resolve_contact(raw: str, user_text: str, contacts: ContactBook | None) -> tuple[str | None, dict | None, str | None]:
    """An "@Name" slot -> (canonical "@Name" or None, contact info for the form, note).

    The name must be a valid contact name AND appear in the user's own message, so neither
    the model nor untrusted content (a web page saying "pay Bob") can pick one of the user's
    contacts. Returns None + a note when the slot must be typed in instead."""
    shown = contact_ref(raw)[:40]
    try:
        name = normalise_name(contact_ref(raw))
    except ContactError as e:
        return None, None, f"“{shown}” can't be used as a contact name: {e}"
    if not _named_in(name, user_text):
        return None, None, f"the model named “{shown}”, but that name is not in your message — enter the address"
    found = contacts.find_contact(name) if contacts is not None else None
    if found:
        stored_name, address = found
        try:
            parse_address(address)
        except ValidationError:  # the database was edited by hand: never use a bad stored address
            return CONTACT_PREFIX + stored_name, {"name": stored_name, "status": "new"}, \
                f"the saved address for {stored_name} is invalid — enter it again"
        return CONTACT_PREFIX + stored_name, {"name": stored_name, "status": "found", "address": address}, None
    return CONTACT_PREFIX + name, {"name": name, "status": "new"}, None


def _resolve_tagged_contacts(txs: list[ProposedTx], redactor: Redactor, user_text: str,
                             contacts: ContactBook | None, tagged: list[str] | tuple[str, ...]
                             ) -> tuple[list[ProposedTx], dict[int, str]]:
    """Contacts the user tagged by picking "@Name" from the address book in the chat box: the pick
    is the confirmation, so their saved address goes straight into the plan (no form). Only a tag
    that is written in this message as "@Name" and names a saved contact with a valid address;
    any other "@Name" (typed by hand, or one the model took from a page) still goes to the form.
    Returns the plan and {step: contact name} for recipients."""
    if not tagged or contacts is None:
        return txs, {}
    fold = lambda s: " ".join(s.split()).casefold()
    text = fold(user_text)
    wanted = {fold(n) for n in tagged if isinstance(n, str) and n.strip() and "@" + fold(n) in text}
    used: dict[int, str] = {}
    out = []
    for tx in txs:
        args = list(tx.fn_args)
        for i, (raw, (name, arg_type)) in enumerate(zip(args, tx.spec.args)):
            ref = contact_ref(raw)
            if arg_type is not ArgType.ADDRESS or name == "source_address" or ref is None or fold(ref) not in wanted:
                continue
            found = contacts.find_contact(ref)
            if not found:
                continue
            try:
                address = parse_address(found[1])
            except ValidationError:  # a bad stored address: the form asks for it again
                continue
            args[i] = redactor.redact(address, f"contact:{found[0]}")
            if name == "target_address":
                used[tx.step] = found[0]
        out.append(replace(tx, fn_args=args))
    return out, used


# ── your accounts: who a payment is sent from ───────────────────────────────

def _account_options(accounts: AccountBook) -> list[dict]:
    return [{"name": a["name"], "address": a["address"], "primary": a["primary"]} for a in accounts.list_entries()]


def _resolve_accounts(txs: list[ProposedTx], redactor: Redactor, user_text: str,
                      accounts: AccountBook | None) -> tuple[list[ProposedTx], dict[str, dict]]:
    """Check every sender against your accounts, and turn names of your own accounts into
    their addresses. Returns the plan and the sender fields the user must answer
    (key -> account info for the form; that slot becomes "?").

    sender "$ACTIVE_WALLET"  -> your primary account; with no accounts yet, ask whether the
                                configured wallet is meant (and offer to add it)
    sender "@Name"           -> that account if it exists and the name is in your message,
                                else ask which account
    sender address           -> fine if it is one of your accounts; from a web page / file it is
                                refused; otherwise ask (add it, or pick one of yours)
    recipient "@Name"        -> one of your own accounts by name (a contact otherwise, later)
    accounts=None (tests, CLI): no checks, the configured wallet is the only sender."""
    if accounts is None:
        return txs, {}
    senders: dict[str, dict] = {}
    options = _account_options(accounts)
    configured = parse_address(_configured_wallet())
    out = []
    for tx in txs:
        args = list(tx.fn_args)
        for i, (key, raw, (name, arg_type)) in enumerate(zip(tx.spec.arg_keys, args, tx.spec.args)):
            if arg_type is not ArgType.ADDRESS:
                continue
            fkey = f"{tx.step}.{key}"
            ref = contact_ref(raw)
            if ref is not None:
                own = accounts.find(ref) if _named_in(ref, user_text) else None
                base = re.sub(r"\s+(account|acct|wallet)$", "", ref, flags=re.I)
                if own is None and base != ref and _named_in(base, user_text):
                    own = accounts.find(base)  # "from my savings account" -> the account "savings"
                if own:
                    args[i] = redactor.redact(own["address"], f"account:{own['name']}")
                elif name == "source_address":
                    args[i] = MISSING
                    senders[fkey] = {"status": "unknown_name", "name": ref[:40], "options": options}
                continue  # a recipient name that isn't an account: the contact book (_needs_input)
            if name != "source_address":
                continue
            if raw in (ACTIVE_WALLET, MISSING):
                if accounts.is_empty():
                    args[i] = MISSING
                    senders[fkey] = {"status": "configured", "address": Web3.to_checksum_address(configured),
                                     "options": []}
                else:
                    args[i] = ACTIVE_WALLET
                continue
            address = parse_address(redactor.substitute(raw, ArgType.ADDRESS))  # raises on invented values
            if accounts.by_address(address):
                continue
            source = redactor.source_of(raw) or ""
            if source.startswith("external:"):
                raise ValidationError(f"the sender address came from untrusted content ({source[9:]}); "
                                      "payments are only ever sent from your own accounts")
            args[i] = MISSING
            if accounts.is_empty() and address == configured:
                senders[fkey] = {"status": "configured", "address": Web3.to_checksum_address(address), "options": []}
            else:
                senders[fkey] = {"status": "new", "address": Web3.to_checksum_address(address), "options": options}
        out.append(replace(tx, fn_args=args))
    return out, senders


def _check_senders(txs: list[ProposedTx], accounts: AccountBook | None, allowed: set[str] = frozenset()) -> None:
    """Last check before anything is built: every payment is sent from one of your accounts
    (or the configured wallet the user just confirmed, while they have none)."""
    if accounts is None:
        return
    for tx in txs:
        if tx.kind is not Kind.PREPARE:
            continue
        sender = tx.args[0]
        if not accounts.by_address(sender) and sender.lower() not in allowed:
            raise ValidationError(f"{sender[:6]}…{sender[-4:]} is not one of your accounts — "
                                  "add it in settings first")


def _check_sender_answers(fields: list[dict], values: dict[str, str], accounts: AccountBook | None,
                          add: dict[str, dict]) -> tuple[set[str], dict[str, dict]]:
    """The user's choice for each sender field -> (addresses allowed without being an account,
    accounts to add {key: {"name", "address", "message", "signature"}})."""
    allowed: set[str] = set()
    to_add: dict[str, dict] = {}
    unknown = set(add) - {f["key"] for f in fields if f.get("account")}
    if unknown:
        raise ValidationError(f"unknown account field(s): {', '.join(sorted(unknown))}")
    for f in fields:
        info = f.get("account")
        if not info:
            continue
        value = values.get(f["key"])
        if not value:
            raise ValidationError("Choose the account to send from")
        address = parse_address(str(value).strip())
        if accounts is not None and accounts.by_address(address):
            continue
        if f["key"] in add:
            entry = add[f["key"]]
            if str(entry.get("address", value)).lower() != address:
                raise ValidationError("the account to add doesn't match the chosen sender")
            to_add[f["key"]] = {**entry, "address": address}
            continue
        if info["status"] == "configured" and accounts is not None and accounts.is_empty() \
                and address == parse_address(_configured_wallet()):
            allowed.add(address)  # "yes, the wallet MetaMask is set up with"
            continue
        raise ValidationError(f"{address[:6]}…{address[-4:]} is not one of your accounts — add it "
                              "(sign in MetaMask from it) or pick one of your accounts")
    return allowed, to_add


def _needs_input(txs: list[ProposedTx], redactor: Redactor, external: list[ExternalContent],
                 steps: StepLog, trace: dict[str, Any], *, user_text: str = "",
                 contacts: ContactBook | None = None, senders: dict[str, dict] | None = None,
                 checks: dict[str, str] | None = None) -> dict[str, Any]:
    """The plan has "?" for values the user didn't give, or "@Name" for a person the user named.
    Check the values that are there, then ask for the rest in one form showing every step.
    A fabricated address is still rejected; an invalid value (e.g. an ENS name) becomes an
    empty field with a note. "@Name" is looked up in the contact book: a hit is shown with its
    name and address for the user to confirm, a miss asks for the address (saved on answer).
    `checks` (key -> note): values kept pre-filled that the user must look at (an amount they
    didn't write)."""
    notes: dict[str, str] = dict(checks or {})
    contact_info: dict[str, dict] = {}
    checked = []
    for tx in txs:
        args = list(tx.fn_args)
        for i, (key, raw, (_, arg_type)) in enumerate(zip(tx.spec.arg_keys, args, tx.spec.args)):
            if contact_ref(raw) is not None:
                fkey = f"{tx.step}.{key}"
                canonical, info, note = _resolve_contact(raw, user_text, contacts)
                args[i] = canonical or MISSING
                if info:
                    contact_info[fkey] = info
                if note:
                    notes[fkey] = note
                continue
            if raw in (MISSING, ACTIVE_WALLET) or arg_type not in PARSERS:
                continue
            try:
                PARSERS[arg_type](redactor.substitute(raw, arg_type))  # raises on invented values
            except PlaceholderTypeError as e:  # a real value of the other kind: ask for the right one
                args[i] = MISSING
                given = _KIND_NAMES[e.placeholder[1:].split("_")[0]]
                notes[f"{tx.step}.{key}"] = (f"“{redactor.restore(raw)}” is {given}, not "
                                             f"{_KIND_NAMES[e.expected]} — enter {_KIND_NAMES[e.expected]}")
            except ValidationError as e:
                args[i] = MISSING
                notes[f"{tx.step}.{key}"] = f"“{redactor.restore(raw)[:60]}” can't be used: {e}"
        checked.append(replace(tx, fn_args=args))
    txs = checked
    fields = missing_fields(txs, redactor.restore, notes, contact_info, senders, checks=set(checks or {}))
    if contact_info:
        steps.note("contacts", "%d contact name(s): %d found (user must confirm), %d new (address asked)",
                   len(contact_info), sum(i["status"] == "found" for i in contact_info.values()),
                   sum(i["status"] == "new" for i in contact_info.values()))
    tainted, _ = _provenance_warnings(txs, redactor)
    trace["tainted"] = tainted or bool(external)
    steps.ok("validate", "partial plan OK: %s", " → ".join(tx.fn_name for tx in txs))
    steps.ok("clarify", "%d field(s) to fill or confirm: %s — asking the user (no LLM call needed for the answer)",
             sum(f["missing"] or "contact" in f for f in fields),
             ", ".join(f["key"] for f in fields if f["missing"] or "contact" in f))
    return _result("NEEDS_INPUT", trace, external, plan=txs, fields=fields, steps=plan_steps(txs),
                   question=missing_question(fields), tainted=trace["tainted"])


def _check_contact_answers(fields: list[dict], values: dict[str, str], contacts: ContactBook | None,
                           confirmed: set[str], save: set[str], replace: set[str] = frozenset()
                           ) -> tuple[dict[str, str], dict[str, tuple], dict[str, str], dict[str, tuple]]:
    """The user's answers to @Name fields -> (redaction sources, contacts to save, contacts used,
    contacts whose address to replace).

    found + same address : must be confirmed, and the contact must still hold that address
    found + other address: the user said the saved address is wrong and typed another; used as
                           typed. The contact is replaced only if the user ticked "replace" (and it
                           still holds the address that was shown), otherwise it is untouched
    new                  : saved under the name if the user ticked "save" (one address per name)
    """
    contact_fields = {f["key"]: f["contact"] for f in fields if f.get("contact")}
    unknown = (confirmed | save | replace) - set(contact_fields)
    if unknown:
        raise ValidationError(f"unknown contact field(s): {', '.join(sorted(unknown))}")
    sources: dict[str, str] = {}
    to_save: dict[str, tuple[str, str]] = {}          # lower(name) -> (name, address)
    to_replace: dict[str, tuple[str, str, str]] = {}  # lower(name) -> (name, shown address, new address)
    used: dict[str, str] = {}                         # field key -> contact name
    for key, info in contact_fields.items():
        value = values.get(key)
        if value is None:
            continue  # fill_missing reports it as required
        value, name = str(value).strip(), info["name"]
        if info["status"] == "found" and value.lower() == info["address"].lower():
            if key not in confirmed:
                raise ValidationError(f"Please confirm that {name} ({info['address']}) is the right address")
            current = contacts.find_contact(name) if contacts is not None else None
            if current is None or current[1].lower() != value.lower():
                raise ValidationError(f"The contact {name} was changed or removed since this question was "
                                      "asked — please ask again")
            sources[key] = f"contact:{current[0]}"
            used[key] = current[0]
        elif info["status"] == "found" and key in replace:
            try:
                parse_address(value)
            except ValidationError:
                continue  # fill_missing reports it with the field label
            previous = to_replace.get(name.lower())
            if previous and previous[2].lower() != value.lower():
                raise ValidationError(f"You entered two different new addresses for {name}")
            to_replace[name.lower()] = (name, info["address"], value)
            sources[key] = f"contact:{name}"
            used[key] = name
        elif info["status"] == "new" and key in save:
            try:
                parse_address(value)
            except ValidationError:
                continue  # fill_missing reports it with the field label
            previous = to_save.get(name.lower())
            if previous and previous[1].lower() != value.lower():
                raise ValidationError(f"You entered two different addresses for {name}")
            to_save[name.lower()] = (name, value)
            sources[key] = f"contact:{name}"
            used[key] = name
    return sources, to_save, used, to_replace


def complete_clarification(session_id: str, plan: list[ProposedTx], values: dict[str, str],
                           handlers: dict[int, Callable], *, tainted: bool = False,
                           approve_fn: ApproveFn | None = None, fields: list[dict] | None = None,
                           contacts: ContactBook | None = None, confirmed_contacts=(),
                           save_contacts=(), replace_contacts=(), accounts: AccountBook | None = None,
                           add_accounts=()) -> dict[str, Any]:
    """Fill the stored partial plan with the user's form values and run it, with no LLM call.
    `fields` are the form fields that were shown (for @Name contact checks); `confirmed_contacts`
    = keys of found contacts the user confirmed; `save_contacts` = keys of new contacts to save;
    `replace_contacts` = keys of found contacts the user said are wrong, whose saved address
    should be replaced by the one they typed. `add_accounts` = [{"key", "name", "message",
    "signature"}]: a sender the user says is theirs, added (with that MetaMask proof) before
    anything is built.
    Raises ValidationError / RedactionError on an invalid value; the caller lets the user retry."""
    session = get_session(session_id)
    redactor = session.redactor
    steps = StepLog(session_id)
    trace: dict[str, Any] = {"answered_clarification": True}
    steps.begin("fill", "user filled in %d field(s): %s", len(values), ", ".join(sorted(values)))
    try:
        sources, to_save, used, to_replace = _check_contact_answers(
            fields or [], values, contacts, set(confirmed_contacts), set(save_contacts), set(replace_contacts))
        allowed, to_add = _check_sender_answers(fields or [], values, accounts,
                                                {str(a.get("key")): dict(a) for a in add_accounts})
        filled = fill_missing(plan, values, lambda v, src="user": redactor.redact(v, src), sources)
        txs = canonicalise_txs(filled, redactor.substitute)
        # A sender the user says is theirs is added now (its MetaMask proof is checked here).
        added = []
        for entry in to_add.values():
            if accounts is None:
                raise ValidationError("your accounts are not available")
            try:
                added.append(accounts.add(entry.get("name"), entry["address"], str(entry.get("message")),
                                          str(entry.get("signature")))["name"])
            except AccountError as e:
                raise ValidationError(f"account not added: {e}") from None
        _check_senders(txs, accounts, allowed)
    except (ValidationError, RedactionError) as e:
        steps.fail("fill", "%s", e)
        raise
    if added:
        steps.ok("accounts", "added as your account(s): %s", ", ".join(added))
    steps.ok("fill", "plan complete: %s", " → ".join(tx.fn_name for tx in txs))

    # Only now (every value valid) are new contacts saved and wrong ones replaced.
    saved, replaced, not_saved = [], [], []
    for name, shown, address in to_replace.values():
        if contacts is None:
            not_saved.append(f"{name}: the contact book is not available")
            continue
        try:
            contacts.replace_address(name, shown, address)
            replaced.append(name)
        except ContactError as e:  # changed or removed since the question was asked
            not_saved.append(f"{name}: {e}")
    if to_replace:
        steps.ok("contacts", "%d contact address(es) replaced%s", len(replaced),
                 f", {len(to_replace) - len(replaced)} not replaced" if len(replaced) < len(to_replace) else "")
    for name, address in to_save.values():
        if contacts is None:
            not_saved.append(f"{name}: the contact book is not available")
            continue
        try:
            contacts.add_contact(name, address)
            saved.append(name)
        except ContactError as e:  # e.g. saved meanwhile under the same name
            not_saved.append(f"{name}: {e}")
    if to_save:
        steps.ok("contacts", "%d new contact(s) saved%s", len(saved), f", {len(not_saved)} not saved" if not_saved else "")
    # The model asked with "?": record the completed plan so its history stays consistent.
    agent.record_turn(session_id, "[user filled in the missing values: " + ", ".join(sorted(values)) + "]",
                      plan_to_json(filled))
    result = _execute_plan(txs, redactor=redactor, external=[], handlers=handlers, approve_fn=approve_fn,
                           steps=steps, trace=trace, extra_taint=tainted)
    # Which recipients came from the contact book (shown by name on the proposal card).
    by_step = {int(k.split(".")[0]): name for k, name in used.items()
               if (f := next((f for f in fields or [] if f["key"] == k), None)) and f["name"] == "target_address"}
    for item in result.get("proposals", []):
        if item["step"] in by_step:
            item["contact_name"] = by_step[item["step"]]
    result["contacts_saved"], result["contacts_not_saved"] = saved, not_saved
    result["contacts_replaced"] = replaced
    result["accounts_added"] = added
    result["contacts_used"] = sorted(set(used.values()) - set(saved) - {n for n, _, _ in to_replace.values()})
    result["trace"]["request_id"] = steps.rid
    steps.done(result["status"])
    return result
