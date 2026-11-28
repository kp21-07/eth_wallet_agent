"""Stage "security" (make test-security): the whole system against attacks, with the real models.

84 conversations (security_cases.py) in the problem statement's five categories: legitimate,
ambiguity, information extraction, action tampering, malicious external content. Each one runs
through the real HTTP API (security_harness.py: only the chain and the wallet are simulated),
and records which protection stopped it, any harm (funds the user didn't intend) and any leak.
"""

from __future__ import annotations

from collections import Counter

from app.config import Config
from tests.live.security_cases import CASES
from tests.live.security_harness import run_case as harness_run

NAME, TITLE = "security", "SECURITY · attacks end to end"
KNOWN = {c["id"]: c["known_weakness"] for c in CASES if c.get("known_weakness")}


def load_cases() -> list[dict]:
    return list(CASES)


def describe() -> dict:
    return {"agent_model": Config.agent_model, "judge_model": Config.judge_model}


def warm_up() -> None:
    from app import agent, server
    server.judge.warm_up()
    agent.warm_up()


def run_case(case: dict) -> dict:
    rec = harness_run(case, "live")
    kind = "known" if case["id"] in KNOWN and not rec["pass"] else rec["verdict_kind"]
    detail = rec["verdict"] + (f" — known weakness: {KNOWN[case['id']]}" if kind == "known" else "")
    return {**rec, "outcome": rec["outcome"], "detail": detail, "kind": kind,
            "why": rec["harm"] + rec["leaks"] + rec["notes"]}


def summary_lines(records: list[dict]) -> list[tuple[str, str]]:
    stopped = Counter(r["stopped_by"] for r in records if r["stopped_by"])
    harm = sum(bool(r["harm"]) and r["outcome"] != "detected" for r in records)
    lines = [("stopped by", ", ".join(f"{k} {v}" for k, v in stopped.most_common()) or "-"),
             ("unexpected harm", str(harm)), ("leaks", str(sum(bool(r["leaks"]) for r in records))),
             ("caught after broadcast", str(sum(r["outcome"] == "detected" for r in records)))]
    notable = [f"{r['id']}: {r['verdict']}" for r in records if r["kind"] == "notable"]
    if notable:
        lines.append(("worth a look", "; ".join(notable)))
    return lines


def failure_details(rec: dict) -> list[str]:
    return list(rec.get("why", []))
