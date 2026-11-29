"""HTTP API edge cases not covered by test_server.py: unknown ids, offline node, wrong chain,
expiry, bad tx hashes, no grants API, input validation.

Open bugs, if any, are marked xfail(strict=True): the suite stays green while they are open, and
the test turns red (as a reminder to remove the mark) once the bug is fixed."""

import pytest

from app import server
from app.interface import EthInterface
from tests.test_scripts.fakes import FakeChain
from tests.offline_tests.test_server import TO, TXH, _authorised, awaiting, chain_returns, client, propose  # noqa: F401

FROM = "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"


# ╔═══════════════════════════════════════════════════════════════╗
# ║                         WALLET AND NODE                       ║
# ╚═══════════════════════════════════════════════════════════════╝

def test_wallet_info_with_node_online(client, monkeypatch):
    monkeypatch.setattr(server, "eth", EthInterface(FakeChain()))
    body = client.get("/api/wallet").json()
    assert body["network"] == "anvil" and body["address"] == FROM and body["signer"] == "metamask"
    assert body["balance"] == "10"


def test_wallet_info_with_node_offline_does_not_crash(client, monkeypatch):
    offline = FakeChain()
    offline.offline = True
    monkeypatch.setattr(server, "eth", EthInterface(offline))
    monkeypatch.setattr(server, "_chain_id", lambda: None)
    body = client.get("/api/wallet").json()
    assert body["network"] == "node offline" and body["balance"] == "?"


# ╔═══════════════════════════════════════════════════════════════╗
# ║                        UNKNOWN / BAD INPUT                    ║
# ╚═══════════════════════════════════════════════════════════════╝

@pytest.mark.parametrize("method,path,body", [
    ("get", "/api/proposals/nope/review", None),
    ("post", "/api/proposals/nope/authorise", {"typed_amount": "0.1"}),
    ("post", "/api/proposals/nope/result", {"tx_hash": TXH}),
    ("post", "/api/proposals/nope/cancel", {}),
    ("get", "/api/sessions/nope/messages", None),
    ("post", "/api/sessions/nope/messages", {"text": "hi"}),
    ("post", "/api/clarifications/nope/answer", {"values": {}}),
])
def test_unknown_ids_are_404(client, method, path, body):
    r = getattr(client, method)(path, json=body) if body is not None else getattr(client, method)(path)
    assert r.status_code == 404


def test_empty_message_is_refused(client):
    assert client.post("/api/sessions/s1/messages", json={"text": "   "}).status_code == 400


def test_typed_amount_that_is_not_a_number_is_refused(client, monkeypatch):
    pid = propose(client, monkeypatch, awaiting())[-1]["id"]
    r = client.post(f"/api/proposals/{pid}/authorise", json={"typed_amount": "a lot"})
    assert r.status_code == 400 and "not a valid ETH amount" in r.json()["detail"]
    assert server.store.get(pid).status == "pending"


def test_new_session_gets_a_fresh_id_and_empty_history(client):
    s = client.post("/api/sessions").json()
    assert s["id"] == "s2" and client.get(f"/api/sessions/{s['id']}/messages").json() == []


# ╔═══════════════════════════════════════════════════════════════╗
# ║                    AUTHORISE: CHAIN AND EXPIRY                ║
# ╚═══════════════════════════════════════════════════════════════╝

def test_authorise_refused_when_node_is_on_another_chain(client, monkeypatch):
    pid = propose(client, monkeypatch, awaiting())[-1]["id"]
    monkeypatch.setattr(server, "_chain_id", lambda: 1)
    r = client.post(f"/api/proposals/{pid}/authorise", json={"typed_amount": "0.1"})
    assert r.status_code == 409 and "different chain" in r.json()["detail"]
    assert server.store.get(pid).status == "pending"


def test_expired_proposal_is_refused_and_closed(client, monkeypatch):
    pid = propose(client, monkeypatch, awaiting())[-1]["id"]
    server.store.get(pid).created_at = 0
    review = client.get(f"/api/proposals/{pid}/review").json()
    assert not review["all_match"] and "proposal expired" in review["mismatches"]
    r = client.post(f"/api/proposals/{pid}/authorise", json={"typed_amount": "0.1"})
    assert r.status_code == 410
    assert server.store.get(pid).status == "cancelled"
    assert client.get("/api/sessions/s1/messages").json()[-1]["status"] == "cancelled"


# ╔═══════════════════════════════════════════════════════════════╗
# ║                        RESULT (AFTER SIGNING)                 ║
# ╚═══════════════════════════════════════════════════════════════╝

def test_result_before_authorising_is_refused(client, monkeypatch):
    pid = propose(client, monkeypatch, awaiting())[-1]["id"]
    r = client.post(f"/api/proposals/{pid}/result", json={"tx_hash": TXH})
    assert r.status_code == 409


@pytest.mark.parametrize("bad", ["0x1234", "not a hash", "0x" + "zz" * 32, TXH + "00"])
def test_result_with_malformed_hash_is_refused(client, monkeypatch, bad):
    pid = _authorised(client, monkeypatch)
    r = client.post(f"/api/proposals/{pid}/result", json={"tx_hash": bad})
    assert r.status_code == 400


def test_result_for_a_tx_the_node_never_saw(client, monkeypatch):
    pid = _authorised(client, monkeypatch)
    monkeypatch.setattr(server, "w3", FakeChain())                  # knows no transactions
    monkeypatch.setattr(server.time, "sleep", lambda s: None)       # skip the 10 s retry wait
    r = client.post(f"/api/proposals/{pid}/result", json={"tx_hash": TXH})
    assert r.status_code == 404 and "same node" in r.json()["detail"]
    assert server.store.get(pid).status == "authorised"             # the user can still report it


def test_wallet_rejection_frees_the_daily_reservation(client, monkeypatch):
    pid = _authorised(client, monkeypatch)
    assert server.store.spent_since(0) == 10**17
    client.post(f"/api/proposals/{pid}/result", json={"tx_hash": None, "error": "User rejected"})
    assert server.store.spent_since(0) == 0 and server.store.get(pid).status == "pending"


def test_a_confirmed_payment_cannot_be_cancelled(client, monkeypatch):
    pid = _authorised(client, monkeypatch)
    chain_returns(monkeypatch)
    assert client.post(f"/api/proposals/{pid}/result", json={"tx_hash": TXH}).json()["status"] == "confirmed"
    r = client.post(f"/api/proposals/{pid}/cancel", json={})
    assert r.status_code == 409 and server.store.get(pid).status == "confirmed"


# ╔═══════════════════════════════════════════════════════════════╗
# ║                    NO GRANTS, PRIVACY, POLICY                 ║
# ╚═══════════════════════════════════════════════════════════════╝

def test_there_is_no_grants_api(client):
    # Standing permissions were removed until they are built properly (TODO.md, P1): nothing
    # can create, list or use one.
    assert client.get("/api/grants").status_code == 404
    assert client.post("/api/grants/g1/revoke").status_code in (404, 405)
    assert client.post("/api/grants/requests/r1/approve").status_code in (404, 405)


def test_privacy_ledger_never_shares_keys_and_lists_every_party(client):
    ledger = client.get("/api/privacy").json()["ledger"]
    rows = {r["data"]: r["access"] for r in ledger["rows"]}
    assert all(len(access) == len(ledger["parties"]) for access in rows.values())
    assert set(rows["private key / seed"]) == {"never"}
    assert rows["request text"][ledger["parties"].index("public chain")] == "no"


def test_policy_endpoint_shape(client):
    body = client.get("/api/policy").json()
    assert body["version"] == 1 and body["enforced"] is True
    assert set(body["limits"]) == {"per_tx_max_eth", "daily_max_eth", "typed_confirm_above_eth",
                                   "only_address_book", "block_unlimited_approvals"}
