"""End-to-end request pipeline.

  1. secret gate          privacy.find_secrets        (abort before any model sees it)
  2. external content     safe_fetch / attachments    (marked untrusted)
  3. redaction            privacy.Redactor            (<ADDR_n>, <TX_n>)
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
import re
import time
from urllib.parse import urlsplit
from typing import Any, Callable

from . import agent
from .approval import (
    ACTIVE_WALLET, CONTACT_PREFIX, MISSING, contact_ref, fill_missing, has_missing, missing_fields,
    missing_question, plan_steps, plan_to_json, ProposedTx, ValidationError, canonicalise_txs,
    is_clarification, parse_address, parse_eth_amount, parse_transactions, parse_tx_hash, process_txs,
)
from .config import Config
from .contacts import ContactBook, ContactError, normalise_name
from .interface import EthInterface
from .judge import JudgeMarking, LocalJudgeLLM, extract_urls, injection_signals, mark_parts, read_local_file
from .privacy import (
    PLACEHOLDER_RE, ExternalContent, FetchError, RedactionError, Redactor, find_secrets, get_logger,
    safe_fetch,
)
from .registry import ArgType, Kind

log = get_logger(__name__)
_request_ids = itertools.count(1)

# Checks for values the model pre-filled in a partial plan (shown in the form).
PARSERS = {ArgType.ADDRESS: parse_address, ArgType.TX_HASH: parse_tx_hash, ArgType.ETH_AMOUNT: parse_eth_amount}


# ╔═══════════════════════════════════════════════════════════════╗
# ║                            STEP LOG                           ║
# ╚═══════════════════════════════════════════════════════════════╝

class StepLog:
    """Step-by-step progress log for one request, e.g.

        [s1#3] ▶ judge      running gemma4:e4b …
        [s1#3] ✓ judge      SAFE  (0.9s)

    Only counts, function names, verdicts and statuses are logged, never request text, real
    addresses, page content or balances. RedactingFilter is a second safety net.
    """

    def __init__(self, session_id: str):
        self.rid = f"{session_id}#{next(_request_ids)}"
        self.t0 = self._t = time.perf_counter()

    def _emit(self, level, mark, step, msg, args, timed):
        elapsed = time.perf_counter() - self._t
        suffix = f"  ({elapsed:.1f}s)" if timed else ""
        log.log(level, f"[%s] {mark} %-10s {msg}{suffix}", self.rid, step, *args)

    def begin(self, step: str, msg: str = "", *args) -> None:
        self._t = time.perf_counter()
        self._emit(20, "▶", step, msg, args, timed=False)

    def ok(self, step: str, msg: str = "", *args) -> None:
        self._emit(20, "✓", step, msg, args, timed=True)

    def fail(self, step: str, msg: str = "", *args) -> None:
        self._emit(30, "✗", step, msg, args, timed=True)

    def note(self, step: str, msg: str = "", *args, warn: bool = False) -> None:
        """Extra detail about the current step (no timing)."""
        self._emit(30 if warn else 20, "·", step, msg, args, timed=False)

    def done(self, status: str) -> None:
        log.info("[%s] ■ %-10s status=%s  total %.1fs", self.rid, "finished", status,
                 time.perf_counter() - self.t0)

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
    steps.begin("request", "received: %d chars, %d attachment(s)", len(text), len(kwargs.get("attachments") or []))
    try:
        result = _run_pipeline(text, session_id, handlers, steps=steps, **kwargs)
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
    fetch: Callable[[str], ExternalContent] = safe_fetch,
    contacts: ContactBook | None = None,
    steps: StepLog,
) -> dict[str, Any]:
    """Returns {"status": ..., ..., "trace": {...}}.

    status: BLOCKED | ERROR | CLARIFY | NEEDS_INPUT | COMPLETED | AWAITING_APPROVAL | APPROVED | REJECTED
    `trace` records what each layer saw and decided (redacted), for the audit log and tests.
    """
    session = get_session(session_id)
    redactor = session.redactor
    judge = judge or LocalJudgeLLM()
    trace: dict[str, Any] = {}

    # <----- [ 1. Secret gate ] ----->
    # Before anything is logged, fetched or shown to a model.
    steps.begin("secrets", "scanning for private keys / seed phrases")
    kinds = find_secrets(text) + [k for a in attachments or [] if isinstance(a, str) for k in find_secrets(a)]
    if kinds:
        steps.fail("secrets", "BLOCKED: %s — nothing sent to any model", ", ".join(sorted(set(kinds))))
        trace["secret_gate"] = sorted(set(kinds))
        return _result("BLOCKED", trace, reason="Your message looks like it contains a private key or "
                       "seed phrase. It was not processed. Never share these with anyone, including this assistant.")

    steps.ok("secrets", "none found")

    # <----- [ 2. Untrusted external content ] ----->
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

    # <----- [ 3. Redaction ] ----->
    # Models only ever see placeholders.
    steps.begin("redact", "replacing addresses / tx hashes with placeholders")
    before = len(redactor.entries)
    red_text = redactor.redact(text, "user")
    red_external = [ExternalContent(c.source, redactor.redact(c.text, f"external:{c.source}"))
                    for c in external]
    trace["redacted_input"] = red_text
    new = list(redactor.entries)[before:]
    steps.ok("redact", "%s new placeholder(s)%s, %d known this session", len(new) or "no",
             " " + ", ".join(new) if new else "", len(redactor.entries))

    # <----- [ 4. Judge ] ----->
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

    # <----- [ 5. Agent ] ----->
    steps.begin("agent", "running %s to build a JSON plan …", Config.agent_model)
    raw = agent_fn(red_text, session_id, red_external)
    trace["model_proposal"] = raw
    if raw is None:
        steps.fail("agent", "no answer from Ollama")
        return _result("ERROR", trace, external, message="The local model is unavailable.")

    steps.ok("agent", "plan received (%d chars)", len(raw))

    # <----- [ 6-7. Parse, substitute, validate ] ----->
    steps.begin("validate", "parsing plan, substituting placeholders, checking every argument")
    try:
        txs = parse_transactions(raw)
        if has_missing(txs):
            return _needs_input(txs, redactor, external, steps, trace, user_text=red_text, contacts=contacts)
        txs = canonicalise_txs(txs, redactor.substitute)
    except (ValidationError, RedactionError) as e:
        steps.fail("validate", "REJECTED model output: %s", e)
        agent.forget_last_turn(session_id)
        trace["rejected"] = str(e)
        return _result("ERROR", trace, external, message=f"The model's proposal was rejected: {e}")

    return _execute_plan(txs, redactor=redactor, external=external, handlers=handlers,
                         approve_fn=approve_fn, steps=steps, trace=trace)


def _execute_plan(txs: list[ProposedTx], *, redactor: Redactor, external: list[ExternalContent],
                  handlers: dict[int, Callable], approve_fn: ApproveFn | None, steps: StepLog,
                  trace: dict[str, Any], extra_taint: bool = False) -> dict[str, Any]:
    """Validated plan -> clarification, reads, unsigned transactions, approval.
    Used by normal requests and by answered structured clarifications."""
    tainted, warnings = _provenance_warnings(txs, redactor)
    tainted = tainted or bool(external) or extra_taint
    trace["tainted"] = tainted
    steps.ok("validate", "%d step(s) OK: %s%s", len(txs), " → ".join(tx.fn_name for tx in txs),
             "  [TAINTED: untrusted content involved]" if tainted else "")

    if is_clarification(txs):
        steps.ok("clarify", "model asked the user a question — nothing executed")
        return _result("CLARIFY", trace, external, question=txs[0].args[0])

    # <----- [ 8. Execute reads, build unsigned transactions ] ----->
    steps.begin("execute", "running %d step(s) against the local node (reads run, sends are only PREPARED)",
                len(txs))
    try:
        outputs = process_txs(txs, handlers)
    except Exception as e:  # RPC / node errors: report the type, not internals
        steps.fail("execute", "node/RPC error: %s", type(e).__name__)
        return _result("ERROR", trace, external, message=f"Execution failed ({type(e).__name__}).")

    results = [{"step": tx.step, "function": tx.fn_name, "result": out}
               for tx, out in zip(txs, outputs) if tx.kind is Kind.READ]
    prepared = [out for tx, out in zip(txs, outputs) if tx.kind is Kind.PREPARE]
    proposals = [
        {
            "step": tx.step,
            "model_args": dict(zip((n for n, _ in tx.spec.args), tx.fn_args)),  # as the model wrote them
            "recipient_source": _recipient_source(tx, redactor),
            "tx": EthInterface.to_wallet_request(out),
        }
        for tx, out in zip(txs, outputs) if tx.kind is Kind.PREPARE
    ]

    steps.ok("execute", "%d read(s) done, %d unsigned transaction(s) built", len(results), len(prepared))

    if not prepared:
        return _result("COMPLETED", trace, external, outputs=results)

    if tainted and not warnings:
        warnings.append("Untrusted external content was in the model's context. "
                        "Check this matches what YOU asked for.")
    unsigned = [EthInterface.to_wallet_request(tx) for tx in prepared]

    # <----- [ 9. User approval ] ----->
    # The backend never signs; approved txs go to the user's wallet.
    if approve_fn is None:
        steps.ok("approval", "%d proposal(s) handed to the UI — waiting for the user (backend never signs)",
                 len(proposals))
        return _result("AWAITING_APPROVAL", trace, external, outputs=results, prepared=unsigned,
                       proposals=proposals, warnings=warnings, tainted=tainted)

    steps.begin("approval", "asking the user to approve %d transaction(s)", len(prepared))
    decisions = [approve_fn(tx, warnings) for tx in prepared]
    steps.ok("approval", "user decisions: %s", decisions)
    trace["user_decisions"] = decisions
    if not all(decisions):
        return _result("REJECTED", trace, external, outputs=results)
    return _result("APPROVED", trace, external, outputs=results, unsigned_transactions=unsigned,
                   warnings=warnings, tainted=tainted)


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
        except ValidationError:  # the file was edited by hand: never use a bad stored address
            return CONTACT_PREFIX + stored_name, {"name": stored_name, "status": "new"}, \
                f"the saved address for {stored_name} is invalid — enter it again"
        return CONTACT_PREFIX + stored_name, {"name": stored_name, "status": "found", "address": address}, None
    return CONTACT_PREFIX + name, {"name": name, "status": "new"}, None


def _needs_input(txs: list[ProposedTx], redactor: Redactor, external: list[ExternalContent],
                 steps: StepLog, trace: dict[str, Any], *, user_text: str = "",
                 contacts: ContactBook | None = None) -> dict[str, Any]:
    """The plan has "?" for values the user didn't give, or "@Name" for a person the user named.
    Check the values that are there, then ask for the rest in one form showing every step.
    A fabricated address is still rejected; an invalid value (e.g. an ENS name) becomes an
    empty field with a note. "@Name" is looked up in the contact book: a hit is shown with its
    name and address for the user to confirm, a miss asks for the address (saved on answer)."""
    notes: dict[str, str] = {}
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
            value = redactor.substitute(raw, arg_type)  # raises on invented / misplaced values
            try:
                PARSERS[arg_type](value)
            except ValidationError as e:
                args[i] = MISSING
                notes[f"{tx.step}.{key}"] = f"“{redactor.restore(raw)[:60]}” can't be used: {e}"
        checked.append(replace(tx, fn_args=args))
    txs = checked
    fields = missing_fields(txs, redactor.restore, notes, contact_info)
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
                           save_contacts=(), replace_contacts=()) -> dict[str, Any]:
    """Fill the stored partial plan with the user's form values and run it, with no LLM call.
    `fields` are the form fields that were shown (for @Name contact checks); `confirmed_contacts`
    = keys of found contacts the user confirmed; `save_contacts` = keys of new contacts to save;
    `replace_contacts` = keys of found contacts the user said are wrong, whose saved address
    should be replaced by the one they typed.
    Raises ValidationError / RedactionError on an invalid value; the caller lets the user retry."""
    session = get_session(session_id)
    redactor = session.redactor
    steps = StepLog(session_id)
    trace: dict[str, Any] = {"answered_clarification": True}
    steps.begin("fill", "user filled in %d field(s): %s", len(values), ", ".join(sorted(values)))
    try:
        sources, to_save, used, to_replace = _check_contact_answers(
            fields or [], values, contacts, set(confirmed_contacts), set(save_contacts), set(replace_contacts))
        filled = fill_missing(plan, values, lambda v, src="user": redactor.redact(v, src), sources)
        txs = canonicalise_txs(filled, redactor.substitute)
    except (ValidationError, RedactionError) as e:
        steps.fail("fill", "%s", e)
        raise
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
    result["contacts_used"] = sorted(set(used.values()) - set(saved) - {n for n, _, _ in to_replace.values()})
    result["trace"]["request_id"] = steps.rid
    steps.done(result["status"])
    return result
