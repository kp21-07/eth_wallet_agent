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
from tests.offline_tests.test_server import TO, TXH, _authorised, chain_returns, client  # noqa: F401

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
