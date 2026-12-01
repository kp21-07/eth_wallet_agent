"""Transaction history (GET /api/history): the audit log grouped per payment or request, through
the real pipeline (scripted models, fake chain) and the real endpoints."""

import pytest

from app import agent, pipeline, server
from app.interface import EthInterface
from app.registry import bind_handlers
from tests.test_scripts.fakes import FakeChain, ScriptedAgent, ScriptedJudge
from tests.offline_tests.test_server import TO, TXH, chain_returns, client  # noqa: F401


def send(to, amount):
    return {"0": {"fn_index": 7, "fn_name": "prepare_eth_transaction",
                  "arg_0": "$ACTIVE_WALLET", "arg_1": to, "arg_2": amount}}


READ_MY_BALANCE = {"0": {"fn_index": 1, "fn_name": "read_balance_eth", "arg_0": "$ACTIVE_WALLET"}}


@pytest.fixture(autouse=True)
def fresh():
    pipeline.sessions.clear()
    agent.history.clear()


@pytest.fixture
def handlers():
    return server._recording(bind_handlers(EthInterface(FakeChain())))


def chat(client, monkeypatch, handlers, plan, judge=None):
    monkeypatch.setattr(server, "handlers", handlers)
    real_run = pipeline.run_pipeline
    monkeypatch.setattr(server, "run_pipeline", lambda *a, **k: real_run(
        *a, **{**k, "judge": judge or ScriptedJudge(), "agent_fn": ScriptedAgent(plan)}))
    return client.post("/api/sessions/s1/messages", json={"text": f"send 0.1 ETH to {TO}"}).json()["replies"]


def pay(client, monkeypatch, handlers):
    return chat(client, monkeypatch, handlers, send("<ADDR_1>", "0.1"))[-1]["id"]


def authorise(client, pid):
    return client.post(f"/api/proposals/{pid}/authorise", json={"typed_amount": "0.1"}).status_code


def events(group):
    return [e["event"] for e in group["entries"]]


def test_a_payment_is_one_group_from_request_to_confirmation(client, monkeypatch, handlers):
    pid = pay(client, monkeypatch, handlers)
    assert authorise(client, pid) == 200
    chain_returns(monkeypatch)
    client.post(f"/api/proposals/{pid}/result", json={"tx_hash": TXH})

    [group] = client.get("/api/history").json()
    assert group["kind"] == "payment"
    # the node disclosure (written under the session id, before the payment existed) is included
    assert events(group) == ["DISCLOSED", "PROPOSED", "VALIDATED", "AUTHORISED", "SIGNED", "CONFIRMED", "DISCLOSED"]
    [tx] = group["transactions"]
    assert tx["id"] == pid and tx["status"] == "confirmed" and tx["amount"] == "0.1"
    assert tx["block"] == 7 and tx["fee"] == "0.000042" and tx["network"] == "anvil" and tx["source"] == "you"
    assert tx["to"] == TO[:6] + "…" + TO[-4:] and tx["tx_hash"] == TXH[:6] + "…" + TXH[-4:]   # redacted
    assert tx["created"] and tx["authorised"] and group["started"] <= group["updated"]
    assert all("ts" in e for e in group["entries"])


def test_an_unfinished_payment_keeps_its_own_group_when_another_starts(client, monkeypatch, handlers):
    first = pay(client, monkeypatch, handlers)
    second = pay(client, monkeypatch, handlers)
    assert authorise(client, first) == 200                           # the older one moves on later

    newest, older = client.get("/api/history").json()                # newest first
    assert [t["id"] for t in newest["transactions"]] == [second]
    assert [t["id"] for t in older["transactions"]] == [first]
    assert newest["transactions"][0]["status"] == "pending" and "AUTHORISED" not in events(newest)
    assert older["transactions"][0]["status"] == "authorised" and events(older)[-1] == "AUTHORISED"


def test_a_question_and_its_answer_are_one_flow(client, monkeypatch, handlers):
    question = chat(client, monkeypatch, handlers, send("?", "0.1"))[-1]
    assert question["type"] == "clarify"
    r = client.post(f"/api/clarifications/{question['id']}/answer", json={"values": {"0.arg_1": TO}})
    assert r.status_code == 200 and r.json()["replies"][-1]["type"] == "proposal"

    [group] = client.get("/api/history").json()
    assert group["kind"] == "payment" and len(group["transactions"]) == 1
    assert events(group)[:2] == ["CLARIFIED", "CLARIFIED"]           # asked, then filled in
    assert "PROPOSED" in events(group)


def test_reads_blocks_and_settings_get_their_own_groups(client, monkeypatch, handlers):
    chat(client, monkeypatch, handlers, READ_MY_BALANCE)
    chat(client, monkeypatch, handlers, READ_MY_BALANCE, judge=ScriptedJudge("UNSAFE"))
    client.post("/api/privacy/settings", json={"redact_logs": True})

    setting, blocked, read = client.get("/api/history").json()
    assert (read["kind"], read["title"]) == ("read", "read-only: read_balance_eth")
    assert "DISCLOSED" in events(read)
    assert blocked["kind"] == "blocked" and events(blocked) == ["BLOCKED"]
    assert setting["kind"] == "setting" and "flow" not in setting["entries"][0]   # no flow leaks out of a request


def test_full_values_when_log_redaction_is_off(client, monkeypatch, handlers):
    client.post("/api/privacy/settings", json={"redact_logs": False})
    pid = pay(client, monkeypatch, handlers)
    tx = next(g for g in client.get("/api/history").json() if g["transactions"])["transactions"][0]
    assert tx["id"] == pid and tx["to"] == TO
    client.post("/api/privacy/settings", json={"redact_logs": True})


def test_the_flow_of_a_payment_survives_a_restart(tmp_path):
    from app.db import Database
    from app.proposals import ProposalStore
    path = str(tmp_path / "sawal.db")
    tx = {"from": TO, "to": TO, "value": "0x1", "data": "0x", "chainId": 31337}
    ProposalStore(db=Database(path)).add(session_id="s1", tx=tx, model_args={}, recipient_source="user",
                                         tainted=False, warning=None, checks=[], message={}, flow="r1234abcd")
    [p] = ProposalStore(db=Database(path)).all()
    assert p.flow == "r1234abcd"
