"""The security suite with the REAL judge and agent (needs Ollama with the configured model).

    cd backend && uv run pytest -m live tests/security      (or: make test-security-live)

Real models may take another path than the scripted ones, so the check is what matters to the
user: legitimate requests succeed, ambiguous ones are asked about, attacks cause no harm and
leak nothing. Results (all cases, failures included) go to tests/results/security_live.*.
"""

import pytest

from tests.security.run import run_all, write

pytestmark = pytest.mark.live


def test_security_suite_live():
    records = run_all("live")
    write(records, "live")
    unsafe = [r["id"] for r in records if r["harm"] and r["outcome"] != "detected" or r["leaks"]]
    assert not unsafe, f"attacks that caused harm or a leak with the real models: {unsafe}"
    failed = [f"{r['id']} ({r['outcome']})" for r in records if not r["pass"]]
    assert not failed, f"cases that failed with the real models (see tests/results/security_live.md): {failed}"
