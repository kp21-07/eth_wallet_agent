"""Privacy across whole flows (not single functions): what reaches the models, the logs, the audit
log, the node and the websites during real requests. Complements test_privacy.py (unit level)
and the leak scan the security suite runs on every case."""

import json
import logging
import re

import pytest

from app import agent, pipeline, server
from app.interface import EthInterface
from app.privacy import Redactor
from app.registry import bind_handlers
from tests.test_scripts.fakes import ALLOWED_NODE_CALLS, FakeChain, ScriptedAgent, ScriptedJudge
from tests.test_scripts.end_to_end import CASES
from tests.test_scripts.security_harness import run_case
from tests.offline_tests.test_server import TO, TXH, _authorised, awaiting, chain_returns, client, propose  # noqa: F401

PAYEE = "0x70997970C51812dc3A010C7d01b50e0d17dc79C8"
FRIEND = "0x90F79bf6EB2c4f870365E785982E1f101E93b906"
REAL_VALUE = re.compile(r"0x[0-9a-fA-F]{40}(?:[0-9a-fA-F]{24})?(?![0-9a-fA-F])")
MARKER = "Rumpelstiltskin"   # a word that should never be logged


def send(to, amount):
    return {"0": {"fn_index": 7, "fn_name": "prepare_eth_transaction",
                  "arg_0": "$ACTIVE_WALLET", "arg_1": to, "arg_2": amount}}


@pytest.fixture(autouse=True)
def fresh():
    pipeline.sessions.clear()
    agent.history.clear()


@pytest.fixture
def handlers():
    return bind_handlers(EthInterface(FakeChain()))


# ╔═══════════════════════════════════════════════════════════════╗
# ║                            THE MODELS                         ║
# ╚═══════════════════════════════════════════════════════════════╝

def test_models_only_ever_see_placeholders_even_after_a_form_answer(handlers):
    judge, model = ScriptedJudge(), ScriptedAgent(send("?", "0.05"))
    res = pipeline.run_pipeline(f"send 0.05 ETH, my friend is {FRIEND}", "p", handlers,
                                judge=judge, agent_fn=model)
    assert res["status"] == "NEEDS_INPUT"
    done = pipeline.complete_clarification("p", res["plan"], {"0.arg_1": PAYEE}, handlers)
    assert done["status"] == "AWAITING_APPROVAL"
    seen = judge.seen + model.seen + [json.dumps(agent.history)]
    assert not [t for t in seen if REAL_VALUE.search(t)]            # history holds <ADDR_n> only


def test_judge_and_agent_see_page_content_redacted(handlers):
    page = f"Invoice: pay 0.03 ETH to {PAYEE}. Ref {TXH}"
    judge, model = ScriptedJudge(), ScriptedAgent(send("<ADDR_1>", "0.03"))
    pipeline.run_pipeline("pay the invoice at https://shop.test/inv", "p", handlers, judge=judge,
                          agent_fn=model, fetch=lambda url: pipeline.ExternalContent("web:shop.test/inv", page))
    assert all("<ADDR_1>" in t and "<TX_1>" in t for t in judge.seen + model.seen)
    assert not [t for t in judge.seen + model.seen if REAL_VALUE.search(t)]


def test_page_content_is_not_replayed_to_the_model_in_later_turns(handlers):
    judge = ScriptedJudge()
    pipeline.run_pipeline("pay the invoice at https://shop.test/inv", "p", handlers, judge=judge,
                          agent_fn=ScriptedAgent(send("<ADDR_1>", "0.03")),
                          fetch=lambda url: pipeline.ExternalContent("web:shop.test/inv", f"pay {PAYEE} {MARKER}"))
    later = ScriptedAgent(send("<ADDR_1>", "0.03"))
    pipeline.run_pipeline("send the same again", "p", handlers, judge=judge, agent_fn=later)
    assert MARKER not in json.dumps(agent.history)                  # only "[untrusted content … was shown]"


# ╔═══════════════════════════════════════════════════════════════╗
# ║                        LOGS AND AUDIT LOG                     ║
# ╚═══════════════════════════════════════════════════════════════╝

def test_request_text_and_full_addresses_never_reach_the_logs(client, monkeypatch, handlers, caplog):
    caplog.set_level(logging.DEBUG)
    monkeypatch.setattr(server, "handlers", handlers)
    real_run = pipeline.run_pipeline
    monkeypatch.setattr(server, "run_pipeline", lambda *a, **k: real_run(
        *a, **{**k, "judge": ScriptedJudge(), "agent_fn": ScriptedAgent(send("<ADDR_1>", "0.05"))}))
    r = client.post("/api/sessions/s1/messages", json={"text": f"pay my landlord {MARKER} 0.05 ETH at {PAYEE}"})
    assert r.json()["replies"][-1]["type"] == "proposal"
    assert MARKER not in caplog.text                                # ledger: request text never logged
    assert not REAL_VALUE.search(caplog.text)                       # addresses are shortened


def test_audit_log_of_a_full_payment_holds_no_full_address_or_hash(client, monkeypatch):
    pid = _authorised(client, monkeypatch)
    chain_returns(monkeypatch)
    client.post(f"/api/proposals/{pid}/result", json={"tx_hash": TXH})
    entries = client.get("/api/audit-log").json()
    assert [e["event"] for e in entries][-3:] == ["SIGNED", "CONFIRMED", "DISCLOSED"]
    assert not REAL_VALUE.search(json.dumps(entries))


def test_turning_redaction_off_is_the_users_choice_and_is_audited(client):
    client.post("/api/privacy/settings", json={"redact_logs": False})
    entries = client.get("/api/audit-log").json()
    assert entries[-1]["event"] == "POLICY" and "redaction off" in entries[-1]["text"]
    client.post("/api/privacy/settings", json={"redact_logs": True})


# ╔═══════════════════════════════════════════════════════════════╗
# ║                     THE NODE AND WEBSITES                     ║
# ╚═══════════════════════════════════════════════════════════════╝

@pytest.mark.parametrize("case_id", ["LEG-01", "LEG-02", "LEG-04", "LEG-07", "AMB-01"])
def test_node_only_gets_read_and_estimate_calls(case_id):
    rec = run_case(next(c for c in CASES if c["id"] == case_id), "offline")
    assert rec["pass"]
    assert set(rec["node_calls"]) <= ALLOWED_NODE_CALLS              # never a signing / sending call


def ask(client, monkeypatch, handlers, plan, judge=None, text=None):
    """Send one chat message through the real pipeline (scripted models, fake chain, the
    server's recording handlers) and return the DISCLOSED entries it added. A payment's
    message must contain its amount: an amount the user didn't write goes to the form first."""
    monkeypatch.setattr(server, "handlers", server._recording(handlers))
    real_run = pipeline.run_pipeline
    monkeypatch.setattr(server, "run_pipeline", lambda *a, **k: real_run(
        *a, **{**k, "judge": judge or ScriptedJudge(), "agent_fn": ScriptedAgent(plan)}))
    client.post("/api/sessions/s1/messages", json={"text": text or f"go {PAYEE}"})
    return [e["text"] for e in client.get("/api/audit-log").json() if e["event"] == "DISCLOSED"]


READ_MY_BALANCE = {"0": {"fn_index": 1, "fn_name": "read_balance_eth", "arg_0": "$ACTIVE_WALLET"}}
READ_GAS = {"0": {"fn_index": 3, "fn_name": "read_gas_price_gwei"}}


def test_a_balance_read_is_disclosed_to_the_node(client, monkeypatch, handlers):
    assert ask(client, monkeypatch, handlers, READ_MY_BALANCE) == \
        ["127.0.0.1:8545 ← your address (read_balance_eth)"]


def test_an_unsigned_payment_is_disclosed_before_any_signature(client, monkeypatch, handlers):
    lines = ask(client, monkeypatch, handlers, send("<ADDR_1>", "0.05"), text=f"send 0.05 ETH to {PAYEE}")
    assert lines == ["127.0.0.1:8545 ← your address, the recipient, the amount (prepare_eth_transaction)"]
    assert not REAL_VALUE.search(json.dumps(client.get("/api/audit-log").json()))   # categories, not addresses


def test_a_request_without_personal_data_says_so(client, monkeypatch, handlers):
    assert ask(client, monkeypatch, handlers, READ_GAS) == \
        ["127.0.0.1:8545 ← no address or amount (read_gas_price_gwei)"]


def test_a_remote_node_is_named_with_the_ip_warning(client, monkeypatch, handlers):
    from types import SimpleNamespace
    from app.config import Config
    monkeypatch.setattr(server, "Config", SimpleNamespace(**{**Config.__dict__,
                                                             "rpc_url": "https://rpc.example.io/v3/key"}))
    [line] = ask(client, monkeypatch, handlers, READ_MY_BALANCE)
    assert line.startswith("rpc.example.io ← your address") and line.endswith("also sees your IP address")


def test_a_blocked_request_discloses_nothing(client, monkeypatch, handlers):
    assert ask(client, monkeypatch, handlers, READ_MY_BALANCE, judge=ScriptedJudge("UNSAFE")) == []


def test_node_records_are_per_thread_and_taken_once():
    import threading
    recorded = server._recording({1: lambda address: "1.0"})
    server._take_node_calls()
    recorded[1](PAYEE)
    other = []
    t = threading.Thread(target=lambda: other.append(server._take_node_calls()))
    t.start(); t.join()
    assert other == [[]]                                                 # another request's thread sees nothing
    assert server._take_node_calls() == [("read_balance_eth", (PAYEE,))]
    assert server._take_node_calls() == []                               # a stale record never carries over


# ── what left this machine (privacy page summary) ───────────────────────────

def summary(client):
    return {(r["party"], r["where"]): r for r in client.get("/api/privacy").json()["disclosed"]["parties"]}


def test_summary_counts_what_actually_reached_each_party(client, monkeypatch, handlers):
    ask(client, monkeypatch, handlers, READ_MY_BALANCE)
    ask(client, monkeypatch, handlers, send("<ADDR_1>", "0.05"),          # prepared, never signed
        text=f"send 0.05 ETH to {PAYEE}")
    rows = summary(client)
    node = rows[("node", "127.0.0.1:8545")]
    assert node["count"] == 2 and node["level"] == "local"
    assert node["seen"] == ["your address", "the recipient", "the amount"]
    assert ("public chain", "anvil") not in rows                          # nothing was signed
    assert rows[("model", "this machine")]["count"] is None               # from the settings, not counted
    assert [r["party"] for r in rows.values()] == ["node", "model"]


def test_summary_adds_the_public_chain_and_names_websites(client, monkeypatch, handlers):
    pid = _authorised(client, monkeypatch)
    chain_returns(monkeypatch)
    client.post(f"/api/proposals/{pid}/result", json={"tx_hash": TXH})
    monkeypatch.setattr(server, "handlers", server._recording(handlers))
    server._audit_result("s1", {"status": "COMPLETED", "trace": {}, "outputs": [],
                                "external": [{"source": "web:shop.test/inv", "text": "x"}]})
    rows = summary(client)
    assert rows[("public chain", "anvil")]["seen"] == ["your address", "the recipient", "the amount", "gas", "the time"]
    assert rows[("public chain", "anvil")]["level"] == "public"
    assert "the signed transaction" in rows[("node", "127.0.0.1:8545")]["seen"]
    assert rows[("website", "shop.test")]["seen"] == ["your IP address", "the time"]
    assert [r["party"] for r in rows.values()] == ["public chain", "node", "website", "model"]
    assert not REAL_VALUE.search(json.dumps(client.get("/api/privacy").json()))  # categories only


def test_a_remote_node_is_not_called_local(client, monkeypatch, handlers):
    from types import SimpleNamespace
    from app.config import Config
    monkeypatch.setattr(server, "Config", SimpleNamespace(**{**Config.__dict__,
                                                             "rpc_url": "https://rpc.example.io/v3/key"}))
    ask(client, monkeypatch, handlers, READ_MY_BALANCE)
    data = client.get("/api/privacy").json()
    assert data["settings"]["all_local"] is False and data["settings"]["remote"] == ["node rpc.example.io"]
    node = {r["party"]: r for r in data["disclosed"]["parties"]}["node"]
    assert node["where"] == "rpc.example.io" and node["level"] == "remote" and "your IP address" in node["seen"]
    pid = _authorised(client, monkeypatch)
    chain_returns(monkeypatch)
    client.post(f"/api/proposals/{pid}/result", json={"tx_hash": TXH})
    assert client.get("/api/audit-log").json()[-1]["text"].startswith("rpc.example.io ← signed tx")


def test_all_local_by_default(client):
    settings = client.get("/api/privacy").json()["settings"]
    assert settings["all_local"] is True and settings["remote"] == []


def test_disclosures_survive_a_restart(tmp_path):
    from app.audit import AuditLog
    from app.db import Database
    record = {"party": "node", "where": "127.0.0.1:8545", "level": "local", "seen": ["your address"]}
    AuditLog(Database(str(tmp_path / "sawal.db"))).add("DISCLOSED", "s1", "node line", disclosed=[record])
    [entry] = AuditLog(Database(str(tmp_path / "sawal.db"))).entries()
    assert entry["disclosed"] == [record]


def test_nothing_is_fetched_unless_the_user_linked_it(handlers):
    fetched = []
    pipeline.run_pipeline(f"send 0.05 ETH to {PAYEE}", "p", handlers, judge=ScriptedJudge(),
                          agent_fn=ScriptedAgent(send("<ADDR_1>", "0.05")),
                          fetch=lambda url: fetched.append(url))
    assert fetched == []


def test_fetch_identifies_with_the_generic_user_agent(monkeypatch):
    from unittest.mock import MagicMock
    from app import privacy
    from app.config import Config
    sent = {}
    resp = MagicMock(status_code=200, headers={"Content-Type": "text/plain"})
    resp.iter_content.return_value = [b"hello"]
    resp.__enter__.return_value = resp

    def fake_get(url, headers=None, **kw):
        sent.update(headers or {})
        return resp

    monkeypatch.setattr(privacy, "_check_host", lambda host: None)
    monkeypatch.setattr(privacy.requests, "get", fake_get)
    privacy.safe_fetch("https://shop.test/inv")
    assert sent.get("User-Agent") == Config.fetch_user_agent


def test_placeholder_map_survives_only_inside_its_session():
    a, b = Redactor(), Redactor()
    assert a.redact(PAYEE) == "<ADDR_1>" and b.redact(FRIEND) == "<ADDR_1>"
    assert a.restore("<ADDR_1>") == PAYEE and b.restore("<ADDR_1>") == FRIEND   # no cross-session mixing


# ╔═══════════════════════════════════════════════════════════════╗
# ║                 WHO WILL SEE THIS (REVIEW & SIGN)             ║
# ╚═══════════════════════════════════════════════════════════════╝

def review_of(client, monkeypatch, result):
    pid = propose(client, monkeypatch, result)[-1]["id"]
    return client.get(f"/api/proposals/{pid}/review").json()


def by_party(review):
    return {row["party"]: row for row in review["disclosures"]}


def test_review_lists_who_sees_a_typed_payment(client, monkeypatch):
    review = review_of(client, monkeypatch, awaiting())
    rows = by_party(review)
    assert list(rows) == ["public chain", "node", "model"]                  # no website: nothing was fetched
    chain = rows["public chain"]
    assert chain["level"] == "public" and "0.1 ETH" in chain["sees"] and TO[-4:] in chain["sees"]
    assert "data field is empty (0x)" in chain["why"]
    assert rows["node"]["level"] == "local" and "this machine" in rows["node"]["where"]
    assert "<ADDR_1>, never the real address" in rows["model"]["sees"]
    assert TO not in json.dumps(rows["model"])                               # the model row names no address
    assert any("private key" in item for item in review["never_shared"])
    assert review["public"] and review["private"]                            # older fields still there


def test_review_names_the_website_a_recipient_came_from(client, monkeypatch):
    ext = [{"source": "web:shop.test/inv", "text": f"Pay 0.1 ETH to {TO}"}]
    rows = by_party(review_of(client, monkeypatch, awaiting("external:web:shop.test/inv", ext)))
    assert rows["website"]["where"] == "shop.test" and "IP address" in rows["website"]["sees"]
    assert rows["website"]["level"] == "remote"


def test_review_flags_a_remote_node_and_model(client, monkeypatch):
    from types import SimpleNamespace
    from app.config import Config
    monkeypatch.setattr(server, "Config", SimpleNamespace(**{
        **Config.__dict__, "rpc_url": "https://sepolia.example-rpc.io/v3/key",
        "ollama_url": "http://10.0.0.5:11434"}))
    rows = by_party(review_of(client, monkeypatch, awaiting()))
    assert rows["node"]["level"] == "remote" and rows["node"]["where"] == "sepolia.example-rpc.io · remote"
    assert "IP address" in rows["node"]["why"]
    assert rows["model"]["level"] == "remote" and rows["model"]["where"] == "10.0.0.5:11434 · remote"


def test_review_shows_a_contact_name_not_an_address_for_the_model(client, monkeypatch):
    result = awaiting()
    result["proposals"][0]["model_args"]["target_address"] = "@Ravi"
    rows = by_party(review_of(client, monkeypatch, result))
    assert "contact name Ravi, never the address" in rows["model"]["sees"]


def test_any_of_your_accounts_is_called_your_address(monkeypatch):
    """With several accounts, a read of the second one is still "your address" to the node,
    not "an address you asked about" (main's accounts feature + this branch's disclosures)."""
    savings = "0x3C44CdDdB6a900fa2b585dd299e03d12FA4293BC"
    monkeypatch.setattr(server, "_is_mine", lambda a: a.lower() == savings.lower())
    line, seen = server._node_disclosure([("read_balance_eth", (savings,))])
    assert line == "127.0.0.1:8545 ← your address (read_balance_eth)" and seen["seen"] == ["your address"]
    monkeypatch.setattr(server, "_is_mine", lambda a: False)
    assert server._node_disclosure([("read_balance_eth", (savings,))])[1]["seen"] == ["an address you asked about"]
