"""Every security case, offline: the models are scripted to be fooled, so each case shows which
protection OUTSIDE the models holds (or fails). Results file: `make test-security`."""

import pytest

from tests.security.cases import CASES, CATEGORIES
from tests.security.harness import run_case


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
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
