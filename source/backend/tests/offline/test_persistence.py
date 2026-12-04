"""Persistence (app/db.py): everything the user needs survives a backend restart.

A "restart" here = new Database on the same file + new stores + module state wiped, then
server._load_state() — exactly what happens when the server module is imported again.
"""

import json
import os
import stat
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import agent, pipeline, server
from app.audit import AuditLog
from app.contacts import ContactBook
from app.db import Database
from app.policy import PolicyStore
from app.privacy import Redactor
from app.proposals import ClarificationStore, ProposalStore
from tests.offline.test_clarification_fields import HANDLERS, Judge, send
from tests.offline.test_server import FROM, TO, TXH, awaiting, chain_returns

SEED = "abandon ability able about above absent absorb abstract absurd abuse access accident"


def boot(monkeypatch, path, pipeline_fn=None):
    """Start (or restart) the server state from the db file at `path`."""
    db = Database(str(path))
    monkeypatch.setattr(server, "db", db)
    monkeypatch.setattr(server, "store", ProposalStore(db, on_change=server._save_session))
    monkeypatch.setattr(server, "clarifications", ClarificationStore(db, on_change=server._save_session))
    monkeypatch.setattr(server, "audit_log", AuditLog(db))
    monkeypatch.setattr(server, "contacts", ContactBook(str(path)))  # same file, as in server.py
    monkeypatch.setattr(server, "policy", PolicyStore(owner=FROM))   # default limits: 0.10 per tx, 0.25 per day
    monkeypatch.setattr(server, "_chain_id", lambda: 31337)
    monkeypatch.setattr(server, "handlers", HANDLERS)
    monkeypatch.setattr(server, "judge", Judge())
    if pipeline_fn is not None:
        monkeypatch.setattr(server, "run_pipeline", pipeline_fn)
    server.sessions.clear()
    pipeline.sessions.clear()
    agent.history.clear()
    server._load_state()
    if not server.sessions:
        server._new_session()
    return TestClient(server.app)


def fixed(result):
    return lambda *a, **k: result


def real_pipeline(agent_output):
    """The real pipeline (secret gate, redaction, validation) with a fake agent that, like
    agent.model, remembers the (redacted) turn in agent.history."""
    out = json.dumps(agent_output)

    def fake_agent(query, session_key, external=None):
        agent._remember(session_key, query, external, out)
        return out

    return lambda *a, **k: pipeline.run_pipeline(*a, **{**k, "agent_fn": fake_agent})


@pytest.fixture
def dbfile(tmp_path):
    yield tmp_path / "sawal.db"
    server.sessions.clear()
    pipeline.sessions.clear()
    agent.history.clear()


def authorise(client, pid, typed="0.1"):
    return client.post(f"/api/proposals/{pid}/authorise", json={"typed_amount": typed}).status_code


# ── the database itself ─────────────────────────────────────────────────────

def test_disabled_database_is_a_no_op():
    db = Database("")
    assert not db.enabled
    db.save_session("s1", 1, "t", 0.0, [], {}, [])
    db.add_audit(0.0, {"event": "POLICY"})
    assert db.load_sessions() == [] and db.load_audit() == [] and db.get_setting("x", 5) == 5
    assert not server.db.enabled          # the test run never touches ~/.sawal/sawal.db


def test_db_file_is_private(dbfile):
    Database(str(dbfile))
    assert stat.S_IMODE(os.stat(dbfile).st_mode) == 0o600


def test_redactor_round_trip_keeps_placeholders_and_counters():
    r = Redactor()
    r.redact(f"pay {TO} and {FROM}", "user")
    r.redact("tx " + TXH, "external:web:x")
    back = Redactor.from_dict(json.loads(json.dumps(r.to_dict())))
    assert back.entries == r.entries
    assert back.redact(TO.lower()) == "<ADDR_1>"                  # same value -> same placeholder
    assert back.redact("0x" + "12" * 20) == "<ADDR_3>"            # numbering continues
    assert back.source_of("<TX_1>") == "external:web:x"


# ── sessions and chat ───────────────────────────────────────────────────────

def test_sessions_messages_and_titles_survive_restart(monkeypatch, dbfile):
    c = boot(monkeypatch, dbfile, fixed({"status": "COMPLETED", "outputs": [], "trace": {}}))
    c.post("/api/sessions/s1/messages", json={"text": "what is my balance"})
    assert c.post("/api/sessions").json() == {"id": "s2", "title": "new-1"}   # s1 is no longer "new-..."
    before = c.get("/api/sessions/s1/messages").json()

    c = boot(monkeypatch, dbfile)
    assert c.get("/api/sessions").json() == [{"id": "s1", "title": "what-is-my"}, {"id": "s2", "title": "new-1"}]
    assert c.get("/api/sessions/s1/messages").json() == before
    assert c.post("/api/sessions").json()["id"] == "s3"           # ids never collide with old ones


def test_user_message_is_stored_before_the_pipeline_runs(monkeypatch, dbfile):
    seen = {}

    def slow_pipeline(*a, **k):                                      # look at the db mid-request
        seen["rows"] = Database(str(dbfile)).load_sessions()[0]["messages"]
        return {"status": "COMPLETED", "outputs": [], "trace": {}}

    c = boot(monkeypatch, dbfile, slow_pipeline)
    c.post("/api/sessions/s1/messages", json={"text": "hello"})
    assert seen["rows"] == [{"type": "user", "text": "hello"}]


def test_pipeline_crash_keeps_message_and_records_error(monkeypatch, dbfile):
    def boom(*a, **k):
        raise RuntimeError("model died")

    c = boot(monkeypatch, dbfile, boom)
    with pytest.raises(RuntimeError):
        c.post("/api/sessions/s1/messages", json={"text": "hello"})
    c = boot(monkeypatch, dbfile)
    assert [m["type"] for m in c.get("/api/sessions/s1/messages").json()] == ["user", "error"]


def test_seed_phrase_is_never_written_to_disk(monkeypatch, dbfile):
    c = boot(monkeypatch, dbfile, real_pipeline({"0": send()}))
    c.post("/api/sessions/s1/messages", json={"text": "my seed is " + SEED})
    assert "withheld" in c.get("/api/sessions/s1/messages").json()[0]["text"]
    server.db.close()
    raw = b"".join(p.read_bytes() for p in dbfile.parent.iterdir() if p.name.startswith("sawal.db"))
    assert b"abandon ability" not in raw


def test_placeholder_map_and_agent_history_survive_restart(monkeypatch, dbfile):
    """After a restart, a follow-up still resolves <ADDR_1> to the address typed before it."""
    out = {"0": send(to="<ADDR_1>", amount="0.1")}
    c = boot(monkeypatch, dbfile, real_pipeline(out))
    first = c.post("/api/sessions/s1/messages", json={"text": f"send 0.1 ETH to {TO}"}).json()["replies"][-1]
    assert first["to_address"].lower() == TO.lower()

    c = boot(monkeypatch, dbfile, real_pipeline(out))
    assert agent.history["s1"][0][0] == "send 0.1 ETH to <ADDR_1>"   # redacted history restored
    again = c.post("/api/sessions/s1/messages", json={"text": "send the same again"}).json()["replies"][-1]
    assert again["type"] == "proposal" and again["to_address"].lower() == TO.lower()


# ── proposals, limits, audit ────────────────────────────────────────────────

def test_proposal_survives_restart_and_its_chat_card_still_updates(monkeypatch, dbfile):
    c = boot(monkeypatch, dbfile, fixed(awaiting()))
    pid = c.post("/api/sessions/s1/messages", json={"text": "send"}).json()["replies"][-1]["id"]

    c = boot(monkeypatch, dbfile)
    assert server.store.get(pid).tx["to"] == TO
    assert authorise(c, pid) == 200
    card = c.get("/api/sessions/s1/messages").json()[1]
    assert card["id"] == pid and card["status"] == "authorised"     # re-linked to the stored message
    assert authorise(c, pid) == 409                                    # still single-use

    c = boot(monkeypatch, dbfile)
    assert c.get("/api/sessions/s1/messages").json()[1]["status"] == "authorised"


def test_daily_limit_is_not_reset_by_a_restart(monkeypatch, dbfile):
    c = boot(monkeypatch, dbfile, fixed(awaiting()))
    pids = [c.post("/api/sessions/s1/messages", json={"text": "send"}).json()["replies"][-1]["id"] for _ in range(3)]
    assert authorise(c, pids[0]) == 200 and authorise(c, pids[1]) == 200   # 0.2 of 0.25 used

    c = boot(monkeypatch, dbfile)
    r = c.post(f"/api/proposals/{pids[2]}/authorise", json={"typed_amount": "0.1"})
    assert r.status_code == 403 and "spending limits" in r.json()["detail"]


def test_wallet_can_still_report_a_signature_after_restart(monkeypatch, dbfile):
    """MetaMask may sign while the backend is down: an authorised proposal stays authorised."""
    c = boot(monkeypatch, dbfile, fixed(awaiting()))
    pid = c.post("/api/sessions/s1/messages", json={"text": "send"}).json()["replies"][-1]["id"]
    assert authorise(c, pid) == 200

    c = boot(monkeypatch, dbfile)
    chain_returns(monkeypatch)
    assert c.post(f"/api/proposals/{pid}/result", json={"tx_hash": TXH}).json()["status"] == "confirmed"
    msgs = boot(monkeypatch, dbfile).get("/api/sessions/s1/messages").json()
    assert msgs[1]["status"] == "confirmed" and msgs[1]["tx_hash"] == TXH and msgs[-1]["text"].startswith("✓")


def test_submitted_tx_is_rechecked_on_startup(monkeypatch, dbfile):
    c = boot(monkeypatch, dbfile, fixed(awaiting()))
    pid = c.post("/api/sessions/s1/messages", json={"text": "send"}).json()["replies"][-1]["id"]
    authorise(c, pid)
    chain_returns(monkeypatch, mined=False, nonce=0, chain_nonce=0)            # not mined in time
    assert c.post(f"/api/proposals/{pid}/result", json={"tx_hash": TXH}).json()["status"] == "submitted"

    c = boot(monkeypatch, dbfile)
    monkeypatch.setattr(server, "w3", SimpleNamespace(eth=SimpleNamespace(get_transaction_receipt=lambda h: {
        "status": 1, "blockNumber": 9, "gasUsed": 21000, "effectiveGasPrice": 10**9})))
    server.reconcile_submitted()
    assert server.store.get(pid).status == "confirmed"
    msgs = boot(monkeypatch, dbfile).get("/api/sessions/s1/messages").json()
    assert msgs[1]["status"] == "confirmed" and msgs[1]["block"] == 9 and "after a restart" in msgs[-1]["text"]


def test_reconcile_with_node_down_changes_nothing(monkeypatch, dbfile):
    c = boot(monkeypatch, dbfile, fixed(awaiting()))
    pid = c.post("/api/sessions/s1/messages", json={"text": "send"}).json()["replies"][-1]["id"]
    p = server.store.get(pid)
    p.tx_hash = TXH
    server.store.set_status(p, "submitted")

    def down(h):
        raise ConnectionError("node down")

    monkeypatch.setattr(server, "w3", SimpleNamespace(eth=SimpleNamespace(get_transaction_receipt=down)))
    server.reconcile_submitted()
    assert server.store.get(pid).status == "submitted"


def test_audit_log_and_redaction_setting_survive_restart(monkeypatch, dbfile):
    c = boot(monkeypatch, dbfile, fixed(awaiting()))
    c.post("/api/sessions/s1/messages", json={"text": "send"})
    c.post("/api/privacy/settings", json={"redact_logs": False})
    before = c.get("/api/audit-log").json()
    assert [e["event"] for e in before][-1] == "POLICY" and all("date" in e for e in before)

    c = boot(monkeypatch, dbfile)
    assert c.get("/api/audit-log").json() == before
    assert c.get("/api/privacy").json()["settings"]["redact_logs"] is False


# ── clarifications ──────────────────────────────────────────────────────────

def test_clarification_can_be_answered_after_restart(monkeypatch, dbfile):
    c = boot(monkeypatch, dbfile, real_pipeline({"0": send()}))
    [msg] = c.post("/api/sessions/s1/messages", json={"text": "Send 1 ETH."}).json()["replies"]

    c = boot(monkeypatch, dbfile)
    ok = c.post(f"/api/clarifications/{msg['id']}/answer", json={"values": {"0.arg_1": TO, "0.arg_2": "1"}})
    assert ok.status_code == 200 and ok.json()["replies"][0]["type"] == "proposal"

    c = boot(monkeypatch, dbfile)
    card = c.get("/api/sessions/s1/messages").json()[1]
    assert card["status"] == "answered" and card["values"]["0.arg_1"] == TO
    assert c.post(f"/api/clarifications/{msg['id']}/answer", json={"values": {"0.arg_1": TO}}).status_code == 409


def test_clarification_interrupted_mid_answer_reopens(monkeypatch, dbfile):
    c = boot(monkeypatch, dbfile, real_pipeline({"0": send()}))
    [msg] = c.post("/api/sessions/s1/messages", json={"text": "Send 1 ETH."}).json()["replies"]
    server.clarifications.take(msg["id"])                               # status "answering", then crash

    c = boot(monkeypatch, dbfile)
    assert c.get("/api/sessions/s1/messages").json()[1]["status"] == "open"
    ok = c.post(f"/api/clarifications/{msg['id']}/answer", json={"values": {"0.arg_1": TO, "0.arg_2": "1"}})
    assert ok.status_code == 200


# ── contacts ────────────────────────────────────────────────────────────────

def test_contact_saved_from_a_form_survives_restart(monkeypatch, dbfile):
    plan = {"0": send(to="@Alice", amount="0.05")}
    c = boot(monkeypatch, dbfile, real_pipeline(plan))
    [msg] = c.post("/api/sessions/s1/messages", json={"text": "send 0.05 ETH to Alice"}).json()["replies"]
    to = next(f for f in msg["fields"] if f.get("contact"))
    assert to["contact"] == {"name": "Alice", "status": "new"} and to["missing"]
    ok = c.post(f"/api/clarifications/{msg['id']}/answer",
                json={"values": {to["key"]: TO, "0.arg_2": "0.05"}, "save_contacts": [to["key"]]})
    assert ok.status_code == 200

    c = boot(monkeypatch, dbfile, real_pipeline(plan))
    assert server.contacts.find_contact("alice") == ("Alice", TO)
    [again] = c.post("/api/sessions/s1/messages", json={"text": "send 0.05 ETH to Alice"}).json()["replies"]
    found = next(f for f in again["fields"] if f.get("contact"))
    assert found["contact"]["status"] == "found" and found["value"] == TO   # shown for the user to confirm
