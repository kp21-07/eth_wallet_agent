"""Structured clarification: the model marks missing values with "?", the UI shows one form
field per value, and the answer completes the stored plan WITHOUT another LLM call."""

import json

import pytest
from fastapi.testclient import TestClient

from app import pipeline, server
from app.approval import (
    ValidationError, canonicalise_txs, fill_missing, missing_fields, parse_transactions, plan_to_json,
)
from app.privacy import Redactor

ADDR = "0x70997970C51812dc3A010C7d01b50e0d17dc79C8"
ADDR2 = "0x3C44CdDdB6a900fa2b585dd299e03d12FA4293BC"
TXH = "0x" + "ab" * 32


def plan(*steps):
    return json.dumps({str(i): s for i, s in enumerate(steps)})


def send(to="?", amount="1"):
    return {"fn_index": 7, "fn_name": "prepare_eth_transaction", "arg_0": "$ACTIVE_WALLET", "arg_1": to, "arg_2": amount}


# ── approval layer ──────────────────────────────────────────────────────────

def test_question_mark_allowed_only_in_fillable_slots():
    parse_transactions(plan(send()))                                                   # address
    parse_transactions(plan(send(to="<ADDR_1>", amount="?")))                          # amount
    parse_transactions(plan({"fn_index": 9, "fn_name": "read_transaction_status", "arg_0": "?"}))  # tx hash
    with pytest.raises(ValidationError, match="only allowed"):
        parse_transactions(plan(send(to="<ADDR_1>"), {"fn_index": 4, "fn_name": "estimate_gas", "arg_0": "?"}))
    with pytest.raises(ValidationError, match="only allowed"):
        parse_transactions(plan({"fn_index": 10, "fn_name": "request_clarification", "arg_0": "?"}))


def test_canonicalise_refuses_unfilled_values():
    with pytest.raises(ValidationError, match="Recipient address is still missing"):
        canonicalise_txs(parse_transactions(plan(send())))


def test_missing_fields_describe_each_value():
    r = Redactor()
    r.redact(f"to {ADDR}")
    txs = parse_transactions(plan(send(to="<ADDR_1>", amount="?"), {"fn_index": 9, "fn_name": "read_transaction_status", "arg_0": "?"}))
    fields = missing_fields(txs, r.restore)
    assert [(f["key"], f["type"], f["value"], f["missing"]) for f in fields] == [
        ("0.arg_1", "address", ADDR, False),        # known value, pre-filled with the REAL address
        ("0.arg_2", "eth_amount", None, True),      # missing -> value null
        ("1.arg_0", "tx_hash", None, True),
    ]
    assert fields[1]["label"] == "Amount (ETH)" and fields[0]["placeholder"].startswith("0x")
    assert all(f["key"] != "0.arg_0" for f in fields)  # $ACTIVE_WALLET needs no input


def test_fill_missing_validates_per_field_and_keeps_placeholders():
    r = Redactor()
    txs = parse_transactions(plan(send()))
    with pytest.raises(ValidationError, match="Recipient address is required"):
        fill_missing(txs, {}, lambda v: r.redact(v, "user"))
    with pytest.raises(ValidationError, match="Recipient address: Invalid Ethereum address"):
        fill_missing(txs, {"0.arg_1": "0x1234"}, lambda v: r.redact(v, "user"))
    with pytest.raises(ValidationError, match="unknown field"):
        fill_missing(txs, {"0.arg_1": ADDR, "9.arg_9": "x"}, lambda v: r.redact(v, "user"))
    filled = fill_missing(txs, {"0.arg_1": ADDR}, lambda v: r.redact(v, "user"))
    assert filled[0].fn_args[1] == "<ADDR_1>" and r.source_of("<ADDR_1>") == "user"
    assert json.loads(plan_to_json(filled))["0"]["arg_1"] == "<ADDR_1>"  # model memory never sees the real value
    assert canonicalise_txs(filled, r.substitute)[0].args[1] == ADDR.lower()


# ── pipeline ────────────────────────────────────────────────────────────────

class Judge:
    model = "fake"

    def evaluate_intent(self, text, *a, **k):
        return "SAFE", text


def fake_prepare(src, dst, wei):
    return {"from": src, "to": dst, "value": wei, "data": "0x", "chainId": 31337, "gas": 21000,
            "maxFeePerGas": 2, "maxPriorityFeePerGas": 1}


HANDLERS = {7: fake_prepare, 9: lambda h: "SUCCESS"}


@pytest.fixture(autouse=True)
def fresh():
    pipeline.sessions.clear()
    from app import agent
    agent.history.clear()


def ask(text, output):
    return pipeline.run_pipeline(text, "s", HANDLERS, judge=Judge(), agent_fn=lambda *a, **k: json.dumps(output))


def test_missing_value_becomes_needs_input_then_completes_without_llm():
    res = ask("Send 1 ETH.", {"0": send()})
    assert res["status"] == "NEEDS_INPUT"
    assert [f["key"] for f in res["fields"] if f["missing"]] == ["0.arg_1"]
    assert res["question"] == "To send ETH, I need the recipient address."
    done = pipeline.complete_clarification("s", res["plan"], {"0.arg_1": ADDR, "0.arg_2": "1"}, HANDLERS)
    assert done["status"] == "AWAITING_APPROVAL"
    assert done["proposals"][0]["tx"]["to"] == ADDR.lower() and done["proposals"][0]["tx"]["value"] == hex(10**18)
    from app import agent
    assert agent.history["s"][-1][1] == plan_to_json(pipeline.fill_missing(
        res["plan"], {"0.arg_1": ADDR}, lambda v: pipeline.get_session("s").redactor.redact(v, "user")))


def test_fabricated_address_in_partial_plan_is_still_rejected():
    res = ask(f"send ETH to {ADDR}", {"0": send(to=ADDR2, amount="?")})  # raw address the model never saw
    assert res["status"] == "ERROR" and "couldn't match" in res["message"] and "never given" in res["trace"]["rejected"]


def test_invalid_answer_raises_with_label():
    res = ask("Send 1 ETH.", {"0": send()})
    with pytest.raises(ValidationError, match="Recipient address"):
        pipeline.complete_clarification("s", res["plan"], {"0.arg_1": "not-an-address"}, HANDLERS)


def test_read_with_missing_tx_hash_completes():
    res = ask("did my tx go through?", {"0": {"fn_index": 9, "fn_name": "read_transaction_status", "arg_0": "?"}})
    assert res["fields"][0]["type"] == "tx_hash"
    done = pipeline.complete_clarification("s", res["plan"], {"0.arg_0": TXH}, HANDLERS)
    assert done["status"] == "COMPLETED" and done["outputs"][0]["result"] == "SUCCESS"


# ── API ─────────────────────────────────────────────────────────────────────

@pytest.fixture
def client(monkeypatch):
    from app.audit import AuditLog
    from app.proposals import ClarificationStore
    monkeypatch.setattr(server, "_chain_id", lambda: 31337)
    monkeypatch.setattr(server, "audit_log", AuditLog())
    monkeypatch.setattr(server, "clarifications", ClarificationStore())
    monkeypatch.setattr(server, "handlers", HANDLERS)
    monkeypatch.setattr(server, "judge", Judge())
    # run_pipeline binds agent.model as a default argument, so inject the fake agent explicitly
    fake_agent = lambda *a, **k: json.dumps({"0": send()})
    monkeypatch.setattr(server, "run_pipeline",
                        lambda *a, **k: pipeline.run_pipeline(*a, **{**k, "agent_fn": fake_agent}))
    server.sessions.clear()
    server._new_session()
    return TestClient(server.app)


def test_api_clarify_message_has_fields_and_answer_creates_proposal(client):
    [msg] = client.post("/api/sessions/s1/messages", json={"text": "Send 1 ETH."}).json()["replies"]
    assert msg["type"] == "clarify" and msg["id"].startswith("c") and msg["action"] == "prepare_eth_transaction"
    missing = [f for f in msg["fields"] if f["value"] is None]
    assert [f["key"] for f in missing] == ["0.arg_1"]
    assert {"key", "name", "label", "type", "placeholder", "value", "required", "missing"} <= set(msg["fields"][0])

    bad = client.post(f"/api/clarifications/{msg['id']}/answer", json={"values": {"0.arg_1": "0x12"}})
    assert bad.status_code == 400 and bad.json()["detail"].startswith("Recipient address")
    ok = client.post(f"/api/clarifications/{msg['id']}/answer", json={"values": {"0.arg_1": ADDR, "0.arg_2": "1"}})
    assert ok.status_code == 200
    [prop] = ok.json()["replies"]
    assert prop["type"] == "proposal" and prop["to_address"].lower() == ADDR.lower() and prop["amount"] == "1"

    again = client.post(f"/api/clarifications/{msg['id']}/answer", json={"values": {"0.arg_1": ADDR}})
    assert again.status_code == 409                                    # single-use
    history = client.get("/api/sessions/s1/messages").json()
    assert history[1]["status"] == "answered" and history[1]["values"]["0.arg_1"] == ADDR
    events = [e["event"] for e in client.get("/api/audit-log").json()]
    assert events.count("CLARIFIED") == 2 and "PROPOSED" in events


def test_api_unknown_or_expired_clarification(client, monkeypatch):
    assert client.post("/api/clarifications/cnope/answer", json={"values": {}}).status_code == 404
    [msg] = client.post("/api/sessions/s1/messages", json={"text": "Send 1 ETH."}).json()["replies"]
    monkeypatch.setattr(server.clarifications._items[msg["id"]], "created_at", 0)
    assert client.post(f"/api/clarifications/{msg['id']}/answer", json={"values": {"0.arg_1": ADDR}}).status_code == 410


def test_prompt_teaches_question_mark_rule():
    from app.agent import SYSTEM_PROMPT
    assert "MISSING VALUES" in SYSTEM_PROMPT and '"arg_1":"?"' in SYSTEM_PROMPT


# ── one form for the whole plan: every step shown, one block each ───────────

def test_form_shows_every_step_with_known_values_and_counts_the_question():
    est = {"fn_index": 4, "fn_name": "estimate_gas", "arg_0": "$OUT_0"}
    res = ask("send 1 ETH and 2 ETH, and estimate gas", {"0": send(amount="1"), "1": send(amount="2"), "2": est})
    assert res["status"] == "NEEDS_INPUT"
    assert res["question"] == "To send ETH, I need 2 recipient addresses."
    assert [(f["key"], f["value"], f["missing"]) for f in res["fields"]] == [
        ("0.arg_1", None, True), ("0.arg_2", "1", False), ("1.arg_1", None, True), ("1.arg_2", "2", False)]
    assert res["steps"] == [
        {"step": 0, "action": "prepare_eth_transaction", "title": "Send ETH", "uses": []},
        {"step": 1, "action": "prepare_eth_transaction", "title": "Send ETH", "uses": []},
        {"step": 2, "action": "estimate_gas", "title": "Estimate gas", "uses": [0]}]
    handlers = {**HANDLERS, 4: lambda tx: 21000}
    done = pipeline.complete_clarification("s", res["plan"], {"0.arg_1": ADDR, "1.arg_1": ADDR2}, handlers)
    assert done["status"] == "AWAITING_APPROVAL" and len(done["proposals"]) == 2


def test_step_without_missing_values_is_shown_prefilled_and_editable():
    res = ask(f"balance of {ADDR2}, then send to {ADDR}",
              {"0": {"fn_index": 1, "fn_name": "read_balance_eth", "arg_0": "<ADDR_1>"},
               "1": send(to="<ADDR_2>", amount="?")})
    assert [(f["key"], f["value"], f["missing"]) for f in res["fields"]] == [
        ("0.arg_0", ADDR2, False), ("1.arg_1", ADDR, False), ("1.arg_2", None, True)]
    assert res["question"] == "To send ETH, I need the amount (ETH)."
    # the user may also correct a known value
    handlers = {**HANDLERS, 1: lambda address: "1.0"}
    done = pipeline.complete_clarification("s", res["plan"], {"1.arg_2": "0.5", "0.arg_0": ADDR}, handlers)
    assert done["status"] == "AWAITING_APPROVAL"


def test_invalid_prefilled_value_becomes_an_empty_field_with_a_note():
    res = ask("send to vitalik.eth", {"0": send(to="vitalik.eth", amount="?")})
    to = res["fields"][0]
    assert to["missing"] and to["value"] is None and "vitalik.eth" in to["note"]
    assert res["question"] == "To send ETH, I need the recipient address and the amount (ETH)."
    with pytest.raises(ValidationError, match="Recipient address is required"):
        pipeline.complete_clarification("s", res["plan"], {"0.arg_2": "1"}, HANDLERS)


def test_fabricated_raw_address_in_partial_plan_is_still_rejected():
    res = ask("send 1 ETH", {"0": send(to=ADDR2, amount="?")})              # the model never saw ADDR2
    assert res["status"] == "ERROR"


def test_new_message_closes_the_older_open_form(client):
    [old] = client.post("/api/sessions/s1/messages", json={"text": "Send 1 ETH."}).json()["replies"]
    [new] = client.post("/api/sessions/s1/messages", json={"text": "Send 2 ETH."}).json()["replies"]
    assert old["id"] != new["id"] and new["steps"][0]["title"] == "Send ETH"
    r = client.post(f"/api/clarifications/{old['id']}/answer", json={"values": {"0.arg_1": ADDR}})
    assert r.status_code == 410
    cards = [m for m in client.get("/api/sessions/s1/messages").json() if m["type"] == "clarify"]
    assert [c["status"] for c in cards] == ["expired", "open"]
    ok = client.post(f"/api/clarifications/{new['id']}/answer", json={"values": {"0.arg_1": ADDR}})
    assert ok.status_code == 200
