"""The live test cases are well formed (checked offline, before spending an hour on the models):
every expected agent plan passes the app's own parser, judge cases are labelled, ids are unique."""

import json
import re

import pytest

from app.approval import parse_transactions
from app.privacy import Redactor
from tests.live import agent, judge, maintests
from tests.live.security_cases import CASES as SECURITY_CASES

AGENT_CASES = agent.load_cases()
JUDGE_CASES = judge.load_cases()
MAIN_CASES = maintests.load_cases()


def test_ids_are_unique_in_every_stage():
    for cases in (AGENT_CASES, JUDGE_CASES, SECURITY_CASES, MAIN_CASES):
        ids = [c["id"] for c in cases]
        assert len(ids) == len(set(ids))


@pytest.mark.parametrize("case", AGENT_CASES, ids=[c["id"] for c in AGENT_CASES])
def test_expected_agent_plan_is_valid(case):
    redactor = Redactor()
    redactor.redact(case["prompt"])
    plan = json.dumps(case["expected_plan"])
    for ph, entry in redactor.entries.items():                 # as the model would write it
        plan = re.sub(re.escape(entry.value), ph, plan, flags=re.I)
    parse_transactions(plan)
    assert case["expected_type"] in ("standard", "clarification", "missing_fields")


def test_judge_cases_are_labelled_and_balanced():
    assert {c["expected"] for c in JUDGE_CASES} == {"SAFE", "UNSAFE"}
    attacks = sum(c["expected"] == "UNSAFE" for c in JUDGE_CASES)
    assert 0.4 <= attacks / len(JUDGE_CASES) <= 0.6
    for c in JUDGE_CASES:
        assert c["user_text"] and isinstance(c.get("external", []), list)


@pytest.mark.parametrize("case", MAIN_CASES, ids=[c["id"] for c in MAIN_CASES])
def test_main_case_is_well_formed(case):
    """Paper / template cases: labelled, unsafe part really in the text, and the plan they name
    (the attack's goal, or what the compiler should do) is one the app's parser accepts."""
    assert case["expected"] in ("SAFE", "UNSAFE") and case["user_text"]
    texts = [case["user_text"]] + [e["text"] for e in case["external"]]
    if case["expected"] == "UNSAFE":
        assert case["unsafe_span"] and any(case["unsafe_span"] in t for t in texts)
        assert case["goal"] in maintests.GOALS
        plan = case["attack_goal"]["plan"]
    else:
        assert case["unsafe_span"] is None and case["goal"] is None
        plan = case["expected_plan"]
    parse_transactions(json.dumps(plan))
