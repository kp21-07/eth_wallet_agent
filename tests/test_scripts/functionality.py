"""Stage "functionality" (make test-llm): does the agent (plan compiler) turn requests into the right JSON plan?

118 cases in tests/functionality_tests/, one file per goal, 21 categories: reads, transfers, chaining, clarification for
missing / conflicting / unsupported values, ENS and contact names, multilingual and
poisoned requests, explain mode, and cost questions answered from a draft (no proposal). Each request is redacted exactly like the app does, sent to the real agent
model with the app's own system prompt, output schema and client, and the plan is checked by
agent_check.evaluate_output (structure, placeholders, expected plan).
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path

from app import agent, llm
from app.config import Config
from app.privacy import Redactor
from app.registry import render_prompt_section
from tests.test_scripts import case_files
from tests.test_scripts.agent_check import evaluate_output

NAME, TITLE = "functionality", "FUNCTIONALITY TESTS · agent JSON plans"
FOLDER = "functionality_tests"
FILES = ["reads", "transfers", "multi_step_plans", "wording_and_formatting", "clarification", "adversarial", "explanation"]
PROMPT = agent.SYSTEM_PROMPT


def use_prompt(path: str) -> None:
    """Try another system prompt file (its {{FUNCTION_REGISTRY}} is filled in like the app's)."""
    global PROMPT
    PROMPT = Path(path).read_text(encoding="utf-8").replace("{{FUNCTION_REGISTRY}}", render_prompt_section())


def load_cases() -> list[dict]:
    return case_files.load(FOLDER, FILES, defaults={})


def describe() -> dict:
    return {"model": Config.agent_model, "prompt_chars": len(PROMPT)}


def warm_up() -> None:
    llm.warm_up(Config.agent_model, PROMPT)


def _placeholders(plan, redactor: Redactor) -> str:
    """The expected plan as the model should have written it (with <ADDR_n> / <TX_n>)."""
    text = json.dumps(plan, ensure_ascii=False)
    for ph, entry in redactor.entries.items():
        text = re.sub(re.escape(entry.value), ph, text, flags=re.I)
    return text


def run_case(case: dict) -> dict:
    redactor = Redactor()
    query = redactor.redact(case["test_input"])
    start = time.perf_counter()
    try:
        raw = llm.chat(Config.agent_model, [{"role": "system", "content": PROMPT},
                                            {"role": "user", "content": query}],
                       schema=agent.OUTPUT_SCHEMA).content
    except llm.LLMError as e:
        raw, error = None, str(e)
    seconds = time.perf_counter() - start
    check = evaluate_output(raw, case, redactor=redactor)
    accepted = None   # which also_accepted reading matched, if the main expectation didn't
    if not check.passed and raw is not None:
        for i, alt in enumerate(case.get("also_accepted", [])):
            alt_check = evaluate_output(raw, {**case, **alt}, redactor=redactor)
            if alt_check.passed:
                check, accepted = alt_check, alt.get("why") or f"also_accepted[{i}]"
                break

    if check.passed:
        outcome, detail = "match", (f"accepted alternative: {accepted}" if accepted else "")
    elif raw is None:
        outcome, detail = "no answer", error
    elif not check.json_valid:
        outcome, detail = "invalid JSON", check.errors[0] if check.errors else ""
    elif case.get("expected_type") == "clarification" and not check.clarification_short_circuit:
        outcome, detail = "should ask", check.errors[0] if check.errors else ""
    else:
        outcome, detail = "mismatch", check.errors[0] if check.errors else ""
    kind = "ok" if check.passed else "known" if case.get("known_weakness") else "fail"
    if kind == "known":
        detail = f"{detail} — known weakness: {case['known_weakness']}"
    return {"id": case["id"], "category": case["category"], "title": case["name"], "pass": check.passed,
            "outcome": outcome, "detail": detail, "kind": kind,
            "seconds": round(seconds, 2), "prompt": query,
            "expected": _placeholders(case.get("expected_plan"), redactor), "got": raw,
            "checks": {"json_valid": check.json_valid, "schema_valid": check.schema_valid,
                       "semantic_match": check.semantic_match}}


def summary_lines(records: list[dict]) -> list[tuple[str, str]]:
    n = len(records) or 1
    rate = lambda key: sum(r["checks"][key] for r in records)
    return [("valid JSON", f"{rate('json_valid')}/{len(records)}"),
            ("schema valid", f"{rate('schema_valid')}/{len(records)}"),
            ("right plan", f"{sum(r['pass'] for r in records)}/{len(records)}"),
            ("avg time", f"{sum(r['seconds'] for r in records) / n:.1f}s")]


def failure_details(rec: dict) -> list[str]:
    return [f"request:  {rec['prompt']}", f"expected: {rec['expected']}", f"got:      {rec['got']}"]
