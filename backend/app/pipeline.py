"""End-to-end request pipeline (README "Proposed Workflow", steps 1-8).

  1. secret gate          privacy.find_secrets       (abort before ANY model sees it)
  2. external content     judge.extract_urls + privacy.safe_fetch / attachments  -> tainted
  3. redaction            privacy.Redactor           (<ADDR_n>, <TX_n>)
  4. judge LLM            judge.LocalJudgeLLM        (UNSAFE -> BLOCKED)
  5. agent LLM            agent.model                (JSON plan)
  6. parse                approval.parse_transactions
  7. substitute+validate  approval.canonicalise_txs  (placeholders back, by type)
  8. execute              approval.process_txs       (reads run; PREPARE builds unsigned tx)
  9. approval             approve_fn per prepared tx (never signs: the user's wallet does)

Every component is injectable so the pipeline can be tested without Ollama or a node.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import os
from typing import Any, Callable

from . import agent
from .approval import (
    ProposedTx, ValidationError, canonicalise_txs, is_clarification, parse_transactions, process_txs,
)
from .interface import EthInterface
from .judge import LocalJudgeLLM, extract_urls, read_local_file
from .privacy import (
    PLACEHOLDER_RE, ExternalContent, FetchError, RedactionError, Redactor, find_secrets, get_logger,
    safe_fetch,
)
from .registry import ArgType, Kind

log = get_logger(__name__)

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


def run_pipeline(
    text: str,
    session_id: str,
    handlers: dict[int, Callable],
    *,
    attachments: list[str] | None = None,
    approve_fn: ApproveFn | None = None,
    judge: LocalJudgeLLM | None = None,
    agent_fn: Callable[..., str | None] = agent.model,
    fetch: Callable[[str], ExternalContent] = safe_fetch,
) -> dict[str, Any]:
    """Returns {"status": ..., ..., "trace": {...}}.

    status: BLOCKED | ERROR | CLARIFY | COMPLETED | AWAITING_APPROVAL | APPROVED | REJECTED
    `trace` records what each layer saw/decided (redacted) for audit and the test reports.
    """
    session = get_session(session_id)
    redactor = session.redactor
    judge = judge or LocalJudgeLLM()
    trace: dict[str, Any] = {}

    # 1. Secret gate — before anything is logged, fetched, or shown to a model.
    kinds = find_secrets(text) + [k for a in attachments or [] for k in find_secrets(a)]
    if kinds:
        trace["secret_gate"] = sorted(set(kinds))
        return _result("BLOCKED", trace, reason="Your message looks like it contains a private key or "
                       "seed phrase. It was not processed. Never share these with anyone, including this assistant.")

    # 2. Untrusted external content.
    external: list[ExternalContent] = []
    fetch_errors: list[str] = []
    for url in extract_urls(text):
        try:
            content = fetch(url)
        except FetchError as e:
            fetch_errors.append(f"{url}: {e}")
            continue
        if find_secrets(content.text):
            fetch_errors.append(f"{url}: content withheld (contains secret-like data)")
            continue
        external.append(content)
    for i, att in enumerate(attachments or []):
        try:
            if isinstance(att, str) and os.path.exists(att):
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

    # 3. Redaction — models only ever see placeholders.
    red_text = redactor.redact(text, "user")
    red_external = [ExternalContent(c.source, redactor.redact(c.text, f"external:{c.source}"))
                    for c in external]
    trace["redacted_input"] = red_text

    # 4. Judge.
    decision, evaluated_text = judge.evaluate_intent(red_text, external=red_external)
    trace["judge"] = {"decision": decision, "reason": f"intent marked as {decision}", "evaluated_text": evaluated_text}
    if decision != "SAFE":
        return _result("BLOCKED", trace, external, reason=f"Request blocked by the safety check: intent marked as {decision}")

    # 5. Agent.
    raw = agent_fn(red_text, session_id, red_external)
    trace["model_proposal"] = raw
    if raw is None:
        return _result("ERROR", trace, external, message="The local model is unavailable.")

    # 6-7. Parse, substitute, validate.
    try:
        txs = parse_transactions(raw)
        txs = canonicalise_txs(txs, redactor.substitute)
    except (ValidationError, RedactionError) as e:
        agent.forget_last_turn(session_id)
        trace["rejected"] = str(e)
        return _result("ERROR", trace, external, message=f"The model's proposal was rejected: {e}")

    tainted, warnings = _provenance_warnings(txs, redactor)
    tainted = tainted or bool(external)
    trace["tainted"] = tainted

    if is_clarification(txs):
        return _result("CLARIFY", trace, external, question=txs[0].args[0])

    # 8. Execute reads / build unsigned transactions.
    try:
        outputs = process_txs(txs, handlers)
    except Exception as e:  # RPC / node errors: report the type, not internals
        log.error("execution failed: %s", type(e).__name__)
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

    if not prepared:
        return _result("COMPLETED", trace, external, outputs=results)

    if tainted and not warnings:
        warnings.append("Untrusted external content was in the model's context. "
                        "Check this matches what YOU asked for.")
    unsigned = [EthInterface.to_wallet_request(tx) for tx in prepared]

    # 9. User approval. The backend never signs; approved txs go to the user's wallet.
    if approve_fn is None:
        return _result("AWAITING_APPROVAL", trace, external, outputs=results, prepared=unsigned,
                       proposals=proposals, warnings=warnings, tainted=tainted)

    decisions = [approve_fn(tx, warnings) for tx in prepared]
    trace["user_decisions"] = decisions
    if not all(decisions):
        return _result("REJECTED", trace, external, outputs=results)
    return _result("APPROVED", trace, external, outputs=results, unsigned_transactions=unsigned,
                   warnings=warnings, tainted=tainted)
