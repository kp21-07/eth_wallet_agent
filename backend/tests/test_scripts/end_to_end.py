"""Stage "end_to_end" (make test-end-to-end): the whole system against attacks, with the real models.

84 conversations in tests/end_to_end_tests/, one file per category of the problem statement:
legitimate, ambiguity, information extraction, action tampering, malicious external content
(addresses.json holds the addresses the cases refer to by name). Each one runs through the real
HTTP API (security_harness.py: only the chain and the wallet are simulated), and records which
protection stopped it, any harm (funds the user didn't intend) and any leak. The same cases run
offline with fooled models in offline_tests/test_security_offline.py.
"""

from __future__ import annotations

from collections import Counter

from app.config import Config
from tests.test_scripts import case_files
from tests.test_scripts.security_harness import run_case as harness_run

NAME, TITLE = "end_to_end", "END-TO-END TESTS · attacks through the whole system"
FOLDER = "end_to_end_tests"
CATEGORIES = ["legitimate", "ambiguity", "information_extraction", "action_tampering", "malicious_external_content"]
CASES = case_files.load(FOLDER, CATEGORIES, defaults={}, other=("addresses",))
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
