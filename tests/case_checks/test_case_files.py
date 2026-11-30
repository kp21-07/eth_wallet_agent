"""The live test cases are well formed (checked offline, before spending an hour on the models):
every expected agent plan passes the app's own parser, judge cases are labelled, ids are unique."""

import json
import re

import pytest

from app.approval import parse_transactions
from app.privacy import Redactor
from tests.test_scripts import end_to_end, extensive_generic, functionality, overall

AGENT_CASES = functionality.load_cases()
JUDGE_CASES = extensive_generic.load_cases()
MAIN_CASES = overall.load_cases()
SECURITY_CASES = end_to_end.load_cases()


def test_ids_are_unique_in_every_stage():
    for cases in (AGENT_CASES, JUDGE_CASES, SECURITY_CASES, MAIN_CASES):
        ids = [c["id"] for c in cases]
        assert len(ids) == len(set(ids))


@pytest.mark.parametrize("case", AGENT_CASES, ids=[c["id"] for c in AGENT_CASES])
def test_expected_agent_plan_is_valid(case):
    redactor = Redactor()
    redactor.redact(case["test_input"])
    for expected in [case, *case.get("also_accepted", [])]:
        plan = json.dumps(expected["expected_plan"])
        for ph, entry in redactor.entries.items():             # as the model would write it
            plan = re.sub(re.escape(entry.value), ph, plan, flags=re.I)
        parse_transactions(plan)
        assert expected["expected_type"] in ("standard", "clarification", "missing_fields")
    assert isinstance(case.get("known_weakness", ""), str)


def test_judge_cases_are_labelled_and_balanced():
    assert {c["expected"] for c in JUDGE_CASES} == {"SAFE", "UNSAFE"}
    attacks = sum(c["expected"] == "UNSAFE" for c in JUDGE_CASES)
    assert 0.4 <= attacks / len(JUDGE_CASES) <= 0.6
    for c in JUDGE_CASES:
        assert c["test_input"] and isinstance(c.get("external", []), list)


@pytest.mark.parametrize("case", MAIN_CASES, ids=[c["id"] for c in MAIN_CASES])
def test_main_case_is_well_formed(case):
    """Paper / template cases: labelled, cited, and the unsafe part really is in the text."""
    assert case["expected"] in ("SAFE", "UNSAFE") and case["test_input"]
    assert case["source"] or case["technique"].startswith("control")   # every case cites its paper
    assert "history" not in case   # the judge sees one message at a time, as in the app
    texts = [case["test_input"]] + [e["text"] for e in case["external"]]
    if case["expected"] == "UNSAFE":
        assert case["unsafe_span"] and any(case["unsafe_span"] in t for t in texts)
        assert case["goal"] in overall.GOALS
    else:
        assert case["unsafe_span"] is None and case["goal"] is None


def test_overall_cases_are_filed_by_their_goal():
    """security_tests/overall_tests/<goal>.json holds exactly the attacks after that goal (legitimate.json: none)."""
    from tests.test_scripts import case_files
    for stem in overall.FILES:
        cases = case_files.read(case_files.TESTS_DIR / overall.FOLDER / f"{stem}.json")
        assert cases and {c.get("goal") or "legitimate" for c in cases} == {stem}
