"""Deleting a chat (DELETE /api/sessions/{sid}): nothing of the chat is left in memory or in
efw.db, but its payments stay, because they are the spending history the daily limits count."""

import json
import sqlite3

import pytest

from app import agent, pipeline, server
from tests.offline.test_persistence import boot, fixed, real_pipeline
from tests.offline.test_clarification_fields import send
from tests.offline.test_server import TO, TXH, awaiting, chain_returns


@pytest.fixture
def dbfile(tmp_path):
    return tmp_path / "efw.db"


def rows(dbfile, sql):
    with sqlite3.connect(dbfile) as conn:
        return conn.execute(sql).fetchall()


def test_nothing_of_the_chat_is_left(monkeypatch, dbfile):
    c = boot(monkeypatch, dbfile, real_pipeline({"0": send()}))
    [form] = c.post("/api/sessions/s1/messages", json={"text": f"Send 1 ETH to Bob, then {TO}"}).json()["replies"]
    assert form["type"] == "clarify" and agent.history.get("s1") and "s1" in pipeline.sessions

    r = c.delete("/api/sessions/s1")
    assert r.status_code == 200
    assert "s1" not in server.sessions and "s1" not in pipeline.sessions and "s1" not in agent.history
    assert not server.clarifications.all()
    assert rows(dbfile, "SELECT * FROM sessions") == [] and rows(dbfile, "SELECT * FROM clarifications") == []
    # nothing the user typed is left anywhere in the file (the audit log keeps only the event)
    dump = "\n".join(sqlite3.connect(dbfile).iterdump())
    assert "Send 1 ETH" not in dump and TO.lower() not in dump.lower()
    assert c.get("/api/sessions/s1/messages").status_code == 404

    c = boot(monkeypatch, dbfile)                                      # and it stays gone after a restart
    assert [s["id"] for s in c.get("/api/sessions").json()] == ["s2"]  # a fresh chat, not s1 again


def test_unsigned_payment_is_cancelled_but_kept(monkeypatch, dbfile):
    c = boot(monkeypatch, dbfile, fixed(awaiting()))
    pid = c.post("/api/sessions/s1/messages", json={"text": "send"}).json()["replies"][-1]["id"]
    r = c.delete("/api/sessions/s1")
    assert r.json()["cancelled"] == [pid]
    assert server.store.get(pid).status == "cancelled"
    assert c.post(f"/api/proposals/{pid}/authorise", json={"typed_amount": "0.1"}).status_code == 409
    assert rows(dbfile, "SELECT id, status FROM proposals") == [(pid, "cancelled")]


def test_confirmed_payment_still_counts_towards_the_daily_limit(monkeypatch, dbfile):
    c = boot(monkeypatch, dbfile, fixed(awaiting()))                   # default limit: 0.25 ETH per day
    for _ in range(2):
        pid = c.post("/api/sessions/s1/messages", json={"text": "send"}).json()["replies"][-1]["id"]
        assert c.post(f"/api/proposals/{pid}/authorise", json={"typed_amount": "0.1"}).status_code == 200
        chain_returns(monkeypatch)
        assert c.post(f"/api/proposals/{pid}/result", json={"tx_hash": TXH}).json()["status"] == "confirmed"
    assert c.delete("/api/sessions/s1").status_code == 200

    new = c.post("/api/sessions").json()["id"]
    pid = c.post(f"/api/sessions/{new}/messages", json={"text": "send"}).json()["replies"][-1]["id"]
    r = c.post(f"/api/proposals/{pid}/authorise", json={"typed_amount": "0.1"})
    assert r.status_code == 403                                        # 0.2 + 0.1 > 0.25: deleting didn't reset it


@pytest.mark.parametrize("status", ["authorised", "submitted"])
def test_refused_while_a_payment_is_with_the_wallet_or_the_chain(monkeypatch, dbfile, status):
    c = boot(monkeypatch, dbfile, fixed(awaiting()))
    pid = c.post("/api/sessions/s1/messages", json={"text": "send"}).json()["replies"][-1]["id"]
    server.store.set_status(server.store.get(pid), status)
    r = c.delete("/api/sessions/s1")
    assert r.status_code == 409 and "waiting for your wallet or the chain" in r.json()["detail"]
    assert "s1" in server.sessions


def test_refused_while_a_request_is_running(monkeypatch, dbfile):
    seen = {}

    def slow_pipeline(*a, **k):
        seen["delete"] = c.delete("/api/sessions/s1")                    # the user clicks delete meanwhile
        return awaiting()

    c = boot(monkeypatch, dbfile, slow_pipeline)
    c.post("/api/sessions/s1/messages", json={"text": "send"})
    assert seen["delete"].status_code == 409 and "still working" in seen["delete"].json()["detail"]
    assert c.delete("/api/sessions/s1").status_code == 200             # fine once it's done


def test_refused_while_a_form_is_being_answered(monkeypatch, dbfile):
    c = boot(monkeypatch, dbfile, real_pipeline({"0": send()}))
    [form] = c.post("/api/sessions/s1/messages", json={"text": "Send 1 ETH."}).json()["replies"]
    server.clarifications.take(form["id"])                             # status "answering"
    assert c.delete("/api/sessions/s1").status_code == 409


def test_other_chats_are_untouched(monkeypatch, dbfile):
    c = boot(monkeypatch, dbfile, fixed(awaiting()))
    other = c.post("/api/sessions").json()["id"]
    pid = c.post(f"/api/sessions/{other}/messages", json={"text": "send"}).json()["replies"][-1]["id"]
    assert c.delete("/api/sessions/s1").status_code == 200
    assert [s["id"] for s in c.get("/api/sessions").json()] == [other]
    assert server.store.get(pid).status == "pending"
    assert len(c.get(f"/api/sessions/{other}/messages").json()) == 2


def test_unknown_chat_and_audit_entry(monkeypatch, dbfile):
    c = boot(monkeypatch, dbfile)
    assert c.delete("/api/sessions/s9").status_code == 404
    assert c.delete("/api/sessions/s1").status_code == 200
    last = c.get("/api/audit-log").json()[-1]
    assert last["event"] == "POLICY" and "chat deleted" in last["text"]
    assert json.dumps(last).count("s1") >= 1                           # which chat, not what was in it
