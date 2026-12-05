"""Shared setup for the offline tests: no real data files, an allowed test host, common fixtures."""

import os

# Keep tests away from the real ~/.sawal/policy.json. Must be set before app.config is imported.
os.environ["POLICY_FILE"] = ""
# ...and away from the real ~/.sawal/sawal.db (chats, proposals, audit log, contacts): all in memory.
os.environ["DATA_DB"] = ""
# The test client sends "Host: testserver"; the real app only answers to localhost / 127.0.0.1.
os.environ["ALLOWED_HOSTS"] = "localhost,127.0.0.1,testserver"


import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _setup_done_accounts(monkeypatch):
    """Every test starts as after the first-run setup: one account, "main" (the configured
    wallet), so payments are sent from it without asking. Tests of the account flows replace it."""
    from app import server
    from tests.fakes import my_accounts
    monkeypatch.setattr(server, "accounts", my_accounts())
