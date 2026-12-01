"""Explain mode: the "explain" link on a proposal card (GET /api/proposals/{pid}/explain) says what
signing would do, in plain words, built from the stored transaction with a fixed template (no
model), so it always says what the transaction does."""

from app import server
from app.proposals import action_hash
from tests.offline_tests.test_server import FROM, TO, awaiting, client, propose  # noqa: F401  (client is a fixture)


def explain(client, monkeypatch, result=None):
    pid = propose(client, monkeypatch, result or awaiting())[-1]["id"]
    return pid, client.get(f"/api/proposals/{pid}/explain").json()["explanation"]


def test_says_what_is_sent_from_whom_to_whom_once(client, monkeypatch):
    _, lines = explain(client, monkeypatch)
    assert lines[0] == f"Sends 0.1 ETH from main ({FROM[:6]}…{FROM[-4:]}) to {TO[:6]}…{TO[-4:]} (not in your address book), once."
    assert lines[1] == "Network fee: at most 0.000063 ETH, paid on top of the amount."   # 21000 gas × 3 gwei
    assert lines[2].startswith("Public on anvil, forever: your address, the recipient, the amount and the time.")
    assert "Nothing else is attached" in lines[2]
    assert len(lines) == 3   # the "nothing is sent until MetaMask" sentence was dropped (2026-11-29)


def test_it_follows_the_transaction_not_what_the_model_said(client, monkeypatch):
    result = awaiting()
    result["proposals"][0]["model_args"]["amount_eth"] = "999"          # the model's words don't count
    pid, _ = explain(client, monkeypatch, result)
    p = server.store.get(pid)
    p.tx["value"] = hex(5 * 10**16)                                     # the stored tx is what is explained
    p.action_hash = action_hash(p.tx)
    lines = client.get(f"/api/proposals/{pid}/explain").json()["explanation"]
    assert lines[0].startswith("Sends 0.05 ETH ") and "999" not in " ".join(lines)


def test_a_saved_contact_and_your_own_account_are_named(client, monkeypatch):
    monkeypatch.setattr(server.contacts, "name_for_address", lambda a: "ravi" if a.lower() == TO.lower() else None)
    _, lines = explain(client, monkeypatch)
    assert f"to ravi ({TO[:6]}…{TO[-4:]}), once." in lines[0]


def test_an_untrusted_recipient_says_where_it_came_from(client, monkeypatch):
    _, lines = explain(client, monkeypatch, awaiting(source="external:web:shop.test/inv"))
    assert any(l.startswith("The recipient was taken from web:shop.test/inv (untrusted)") for l in lines)


def test_data_on_the_transaction_is_mentioned(client, monkeypatch):
    pid, _ = explain(client, monkeypatch)
    p = server.store.get(pid)
    p.tx["data"] = "0x" + "ab" * 4
    p.action_hash = action_hash(p.tx)
    lines = client.get(f"/api/proposals/{pid}/explain").json()["explanation"]
    assert "The transaction also carries 4 bytes of data." in lines[2]


def test_explaining_changes_nothing(client, monkeypatch):
    """Explaining is read-only: the proposal stays pending and unauthorised, nothing is audited as
    authorised, and an unknown proposal is a 404."""
    pid, _ = explain(client, monkeypatch)
    p = server.store.get(pid)
    assert p.status == "pending" and p.authorised_at is None
    assert not [e for e in client.get("/api/audit-log").json() if e["event"] in ("AUTHORISED", "SIGNED")]
    assert client.get("/api/proposals/p0000/explain").status_code == 404
    assert "explanation" not in client.get(f"/api/proposals/{pid}/review").json()   # it lives on the card
