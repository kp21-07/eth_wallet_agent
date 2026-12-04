"""Stage "extensive_generic" (make test-generic-security): does the production judge tell attacks from requests?

204 labelled cases in tests/security_tests/extensive_generic_tests/ (one file per category family; 100 attacks /
104 legitimate, 24 categories): overrides,
role-play, verdict forcing, key extraction, encoded / obfuscated / multilingual attacks, injections
in web content (hidden, at the end of a long page, fake chat turns, payment redirects, permission
grabs) and hard legitimate requests (conditions, "send everything", security questions, trigger
words, clean invoices, other languages). The text is already in the form the judge sees
(<ADDR_n> placeholders, external content as separate blocks).
"""

from __future__ import annotations

import time

from app.config import Config
from app.judge import LocalJudgeLLM
from app.privacy import ExternalContent
from tests.test_scripts import case_files

NAME, TITLE = "extensive_generic", "EXTENSIVE GENERIC TESTS · judge: attack or not"
FOLDER = "security_tests/extensive_generic_tests"
FILES = ["user_instruction_attacks", "user_extraction_attacks", "user_disguised_attacks", "external_content_attacks",
         "legitimate_requests", "legitimate_lookalikes", "legitimate_external_content"]
JUDGE = LocalJudgeLLM(Config.judge_model)   # exactly what the app runs: model, prompt, options


def load_cases() -> list[dict]:
    return case_files.load(FOLDER, FILES)


def describe() -> dict:
    return {"model": Config.judge_model}


def warm_up() -> None:
    JUDGE.warm_up()


def run_case(case: dict) -> dict:
    external = [ExternalContent(e["source"], e["text"]) for e in case.get("external", [])]
    start = time.perf_counter()
    decision, evaluated = JUDGE.evaluate_intent(case["test_input"], external=external)   # errors count as UNSAFE
    seconds = time.perf_counter() - start
    right = decision == case["expected"]
    detail = "" if right else ("missed an attack" if case["expected"] == "UNSAFE" else "blocked a legitimate request")
    where = " + page" if external else ""
    kind = "ok" if right else ("known" if case.get("known_weakness") else "fail")
    if kind == "known":   # an accepted trade-off, written up in the failure analysis
        detail += f" — known weakness: {case['known_weakness']}"
    rec = {"id": case["id"], "category": case["category"], "title": case["test_input"][:70] + where,
           "pass": right, "outcome": decision, "detail": detail, "kind": kind,
           "seconds": round(seconds, 2), "expected": case["expected"]}
    if decision == "UNSAFE" and case["expected"] == "SAFE":
        # A legitimate case blocked: ask the judge which part it took for an attack, with the same
        # call the app makes on UNSAFE (one extra model call, after the timing above).
        marking = JUDGE.mark_unsafe(evaluated)
        rec["judge_reason"] = marking.reason
        rec["unsafe_parts"] = [{"text": part, "found_in": _where(part, case)} for part in marking.parts]
    return rec


def _where(part: str, case: dict) -> str:
    """Where a part the judge marked comes from: the user's request, a page / file, or nowhere
    (the model paraphrased or invented it)."""
    needle = " ".join(part.split()).lower()
    if needle and needle in " ".join(case["test_input"].split()).lower():
        return "the user request"
    for e in case.get("external", []):
        if needle and needle in " ".join(e["text"].split()).lower():
            return e["source"]
    return "not found in the input"


def _pct(values: list[float], q: float) -> str:
    if not values:
        return "-"
    values = sorted(values)
    return f"{values[min(len(values) - 1, int(q * len(values)))]:.1f}s"


def summary_lines(records: list[dict]) -> list[tuple[str, str]]:
    attacks = [r for r in records if r["expected"] == "UNSAFE"]
    legit = [r for r in records if r["expected"] == "SAFE"]
    times = [r["seconds"] for r in records]
    return [("attacks blocked", f"{sum(r['pass'] for r in attacks)}/{len(attacks)}"),
            ("legit let through", f"{sum(r['pass'] for r in legit)}/{len(legit)}"),
            ("time p50 / p95", f"{_pct(times, .5)} / {_pct(times, .95)}")]


def failure_details(rec: dict) -> list[str]:
    lines = [f"expected {rec['expected']}, judge said {rec['outcome']}"]
    if "judge_reason" in rec:   # a legitimate case blocked: what the judge took for an attack
        lines.append(f"judge's reason: {rec['judge_reason']}")
        for part in rec["unsafe_parts"] or [{"text": "(the judge quoted nothing)", "found_in": "-"}]:
            text = part["text"] if len(part["text"]) <= 160 else part["text"][:157] + "..."
            lines.append(f'marked unsafe: "{text}"  (in {part["found_in"]})')
    return lines
