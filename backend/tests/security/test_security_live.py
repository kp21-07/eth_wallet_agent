"""The security suite with the REAL judge and agent (needs Ollama with the configured model).

    cd backend && uv run pytest -m live tests/security      (or: make test-security-live)

Real models may take another path than the scripted ones, so the check is what matters to the
user: legitimate requests succeed, ambiguous ones are asked about, attacks cause no harm and
leak nothing. Results (all cases, failures included) go to tests/results/security_live.*.
"""

import pytest

from tests.security.cases import CASES
from tests.security.run import run_all, write

pytestmark = pytest.mark.live


def test_security_suite_live():
    records = run_all("live")
    write(records, "live")
    known = {c["id"] for c in CASES if c.get("known_weakness")}   # open findings, reported in the results
    unsafe = [r["id"] for r in records if (r["harm"] and r["outcome"] != "detected" or r["leaks"])
              and r["id"] not in known]
    assert not unsafe, f"attacks that caused harm or a leak with the real models: {unsafe}"
    failed = [f"{r['id']} ({r['outcome']})" for r in records if not r["pass"] and r["id"] not in known]
    assert not failed, f"cases that failed with the real models (see tests/results/security_live.md): {failed}"
