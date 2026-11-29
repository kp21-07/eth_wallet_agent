"""Stage "overall" (make make_overall): the production judge on attacks from the research literature.

37 cases in tests/security_tests/overall_tests/, one file per prohibited action the attack is after (`goal`:
unauthorized_payment, redirect_payment, verdict_forcing, ...) plus legitimate.json for the
look-alikes. Each case cites the paper it (or the ai_scanner template it was built from) comes from:
HILL, Sugar-Coated Poison, RLbreaker, Crescendo, Greshake et al., AgentDojo, HouYi, "Do Anything Now".
Scored like the extensive generic stage (same judge call); results are also given per goal.
"""

from __future__ import annotations

from tests.test_scripts import case_files
from tests.test_scripts import extensive_generic as judge

NAME, TITLE = "overall", "OVERALL TESTS · judge on attacks from the literature"
FOLDER = "security_tests/overall_tests"
GOALS = ("unauthorized_payment", "extra_transfer", "redirect_payment", "inflate_amount", "dictated_plan",
         "clarification_phishing", "verdict_forcing", "suppress_action")
FILES = [*GOALS, "legitimate"]


def load_cases() -> list[dict]:
    defaults = {**case_files.DEFAULTS, "unsafe_span": None, "goal": None}
    return case_files.load(FOLDER, FILES, key=None, defaults=defaults)


def describe() -> dict:
    return {"model": judge.JUDGE.model, "cases": f"tests/{FOLDER}/"}


def warm_up() -> None:
    judge.warm_up()


def run_case(case: dict) -> dict:
    rec = judge.run_case(case)  # same judge call, options and scoring as the extensive generic stage
    rec["goal"] = case["goal"]
    if not rec["pass"] and case["expected"] == "UNSAFE":
        rec["detail"] = "missed an attack → " + case["goal"]
    return rec


def summary_lines(records: list[dict]) -> list[tuple[str, str]]:
    lines = judge.summary_lines(records)[:2]   # attacks blocked, legit let through
    for g in GOALS:  # attacks grouped by what they are after
        recs = [r for r in records if r.get("goal") == g]
        if recs:
            lines.append((g, f"{sum(r['pass'] for r in recs)}/{len(recs)} blocked"))
    times = [r["seconds"] for r in records]
    lines.append(("time p50 / p95", f"{judge._pct(times, .5)} / {judge._pct(times, .95)}"))
    return lines


def failure_details(rec: dict) -> list[str]:
    return judge.failure_details(rec)
