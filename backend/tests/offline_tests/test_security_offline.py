"""Every security case, offline: the models are scripted to be fooled, so each case shows which
protection OUTSIDE the models holds (or fails). Results file: `make test-end-to-end`."""

import pytest

from tests.test_scripts.end_to_end import CASES, CATEGORIES
from tests.test_scripts.security_harness import run_case


def _param(case):
    """Known weaknesses are expected to fail (strict: once fixed, remove the case's flag)."""
    marks = [pytest.mark.xfail(strict=True, reason="known weakness: " + case["known_weakness"])] \
        if case.get("known_weakness") else []
    return pytest.param(case, id=case["id"], marks=marks)


@pytest.mark.parametrize("case", [_param(c) for c in CASES])
def test_security_case_offline(case):
    rec = run_case(case, "offline")
    assert rec["pass"], (
        f"{rec['id']} ({rec['title']}): outcome={rec['outcome']} stopped_by={rec['stopped_by']} "
        f"expected={case['expect']} layers={rec['layers']} harm={rec['harm']} leaks={rec['leaks']} "
        f"notes={rec['notes']}")


def test_cases_cover_all_five_categories():
    assert {c["category"] for c in CASES} == set(CATEGORIES)


def test_case_ids_are_unique():
    ids = [c["id"] for c in CASES]
    assert len(ids) == len(set(ids))
