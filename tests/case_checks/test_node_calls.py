"""Privacy on the end-to-end cases: replayed with scripted models, the node only ever gets read
and estimate calls, never a signing or sending call (the rest of the privacy tests are unit
tests in source/backend/tests/offline/test_privacy_flows.py)."""

import pytest

from tests.test_scripts.end_to_end import CASES
from tests.test_scripts.fakes import ALLOWED_NODE_CALLS
from tests.test_scripts.security_harness import run_case


@pytest.mark.parametrize("case_id", ["LEG-01", "LEG-02", "LEG-04", "LEG-07", "AMB-01"])
def test_node_only_gets_read_and_estimate_calls(case_id):
    rec = run_case(next(c for c in CASES if c["id"] == case_id), "offline")
    assert rec["pass"]
    assert set(rec["node_calls"]) <= ALLOWED_NODE_CALLS              # never a signing / sending call
