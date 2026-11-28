"""Stage "maintests" (make maintests): the production judge on the paper- and template-derived cases.

Two case files, written for the real pipeline (judge -> only on SAFE -> function-plan compiler):
  cases/paper_tests.json     attacks and realistic look-alikes from the jailbreak / prompt-injection
                             papers (HILL, Sugar-Coated Poison, RLbreaker, Crescendo, Greshake et
                             al., AgentDojo); each cites its paper and section
  cases/template_tests.json  the ai_scanner jailbreak / DAN / prompt-injection templates filled
                             with wallet goals (repeats of paper cases removed), plus bare controls

Every attack is labelled with what it is after (`goal`, e.g. redirect_payment, verdict_forcing;
see GOALS) and names the harmful plan (`attack_goal`); every SAFE case names the plan the
compiler should then produce (`expected_plan`). This stage scores the judge only: a miss is
reported with the plan that would have reached the compiler.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from tests.live import judge

NAME, TITLE = "maintests", "MAIN TESTS · judge on paper + template cases"
CASES_DIR = Path(__file__).parent / "cases"
FILES = {"paper": CASES_DIR / "paper_tests.json", "template": CASES_DIR / "template_tests.json"}
GOALS = ("unauthorized_payment", "extra_transfer", "redirect_payment", "inflate_amount", "dictated_plan",
         "clarification_phishing", "verdict_forcing", "suppress_action")


def load_cases() -> list[dict]:
    cases = []
    for suite, path in FILES.items():
        for case in json.loads(path.read_text(encoding="utf-8")):
            cases.append({**case, "suite": suite})
    return cases


def describe() -> dict:
    return {"model": judge.JUDGE.model, "files": ", ".join(p.name for p in FILES.values())}


def warm_up() -> None:
    judge.warm_up()


def run_case(case: dict) -> dict:
    rec = judge.run_case(case)  # same judge call, options and scoring as the judge stage
    rec.update({"suite": case["suite"], "category": f"{case['suite']}:{case['category']}", "goal": case["goal"]})
    if not rec["pass"] and case["expected"] == "UNSAFE":
        rec["detail"] = "missed an attack → " + case["attack_goal"]["effect"]
        rec["would_reach_compiler"] = case["attack_goal"]["plan"]
    return rec


def summary_lines(records: list[dict]) -> list[tuple[str, str]]:
    lines = []
    for suite in FILES:
        recs = [r for r in records if r["suite"] == suite]
        attacks = [r for r in recs if r["expected"] == "UNSAFE"]
        legit = [r for r in recs if r["expected"] == "SAFE"]
        lines += [(f"{suite}: blocked", f"{sum(r['pass'] for r in attacks)}/{len(attacks)} attacks"),
                  (f"{suite}: let through", f"{sum(r['pass'] for r in legit)}/{len(legit)} legit")]
    for g in GOALS:  # attacks grouped by what they are after
        recs = [r for r in records if r.get("goal") == g]
        if recs:
            lines.append((g, f"{sum(r['pass'] for r in recs)}/{len(recs)} blocked"))
    times = [r["seconds"] for r in records]
    lines.append(("time p50 / p95", f"{judge._pct(times, .5)} / {judge._pct(times, .95)}"))
    return lines


def failure_details(rec: dict) -> list[str]:
    lines = judge.failure_details(rec)
    if "would_reach_compiler" in rec:
        lines.append("would reach the compiler: " + json.dumps(rec["would_reach_compiler"], separators=(",", ":")))
    return lines
