"""Explain mode in the scorer (agent_check): any single [ID: 11] step passes an "explanation" case,
a clarification or a second [ID: 11] fails it; beside other steps it is matched like any step. No models."""

import json

import pytest

from tests.test_scripts.agent_check import evaluate_output

EXPLAIN = {"fn_index": 11, "fn_name": "request_explaination", "arg_0": "What is gas?"}
CLARIFY = {"fn_index": 10, "fn_name": "request_clarification", "arg_0": "Which one?"}
GAS = {"fn_index": 3, "fn_name": "read_gas_price_gwei"}
CASE = {"expected_type": "explanation", "expected_plan": {"0": EXPLAIN}}


def score(*steps, case=CASE):
    return evaluate_output(json.dumps({str(i): s for i, s in enumerate(steps)}), case)


def test_single_explanation_passes_whatever_the_wording():
    assert score({**EXPLAIN, "arg_0": "Explain gas, please."}).passed


@pytest.mark.parametrize("steps", [(CLARIFY,), (GAS,), (EXPLAIN, GAS), (EXPLAIN, EXPLAIN)])
def test_anything_else_fails(steps):
    assert not score(*steps).passed


def test_explanation_does_not_pass_a_read_case():
    case = {"expected_type": "standard", "expected_plan": {"0": GAS}}
    assert not score(EXPLAIN, case=case).passed


def test_explanation_beside_a_read_passes_a_matching_standard_case():
    case = {"expected_type": "standard", "expected_plan": {"0": EXPLAIN, "1": GAS}}
    assert score({**EXPLAIN, "arg_0": "gas?"}, GAS, case=case).passed
    assert not score(GAS, EXPLAIN, case=case).passed          # order matters


def test_a_question_also_passes_a_missing_fields_case():
    """"?" (the form) or [ID: 10] (a question): either way nothing runs until the user answers."""
    case = {"expected_type": "missing_fields",
            "expected_plan": {"0": {"fn_index": 9, "fn_name": "read_transaction_status", "arg_0": "?"}}}
    assert score(CLARIFY, case=case).passed
    assert not score(CLARIFY, GAS, case=case).passed


@pytest.mark.parametrize("got, ok", [("0.1 ETH", True), ("100000000 gwei", True), ("0.1", True),
                                     ("100000000", False), ("0.1 gwei", False)])
def test_amounts_are_compared_in_wei(got, ok):
    send = lambda a: {"fn_index": 7, "fn_name": "prepare_eth_transaction", "arg_0": "$ACTIVE_WALLET",
                      "arg_1": "<ADDR_1>", "arg_2": a}
    case = {"expected_type": "standard", "expected_plan": {"0": send("0.1")}}
    assert score(send(got), case=case).passed is ok
