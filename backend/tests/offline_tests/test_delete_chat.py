"""Deleting a chat (DELETE /api/sessions/{sid}): its content leaves memory AND the database file
(main file and WAL, raw bytes checked); its payments stay as the spending history."""

import os
import sqlite3

from app import agent, pipeline, server
from tests.offline_tests.test_clarification_fields import send
from tests.offline_tests.test_persistence import authorise, boot, dbfile, fixed, real_pipeline  # noqa: F401
from tests.offline_tests.test_server import TXH, awaiting, chain_returns

MARKER = "Rumpelstiltskin"                              # a word only the deleted chat contains
FRIEND = "0x90F79bf6EB2c4f870365E785982E1f101E93b906"   # an address only the deleted chat contains
ASK = f"send 0.1 ETH to my friend {MARKER}, the one at {FRIEND}"


def on_disk(path) -> bytes:
    """Raw bytes of the database file and its WAL: what someone reading the disk would find."""
    return b"".join(open(p, "rb").read() for p in (str(path), str(path) + "-wal") if os.path.exists(p))


def leaks(path) -> list[str]:
    data = on_disk(path).lower()
    return [s for s in (MARKER, FRIEND, FRIEND[2:]) if s.lower().encode() in data]


def rows(path, table, sid) -> int:
    with sqlite3.connect(str(path)) as conn:
        column = "id" if table == "sessions" else "session_id"
        return conn.execute(f"SELECT COUNT(*) FROM {table} WHERE {column} = ?", (sid,)).fetchone()[0]


def start_question(c):
    """A chat holding all four kinds of content: the message (marker + real address), the
    placeholder map (<ADDR_1> -> FRIEND), the agent's memory and an open question form."""
    replies = c.post("/api/sessions/s1/messages", json={"text": ASK}).json()["replies"]
    assert replies[-1]["type"] == "clarify"
    return replies[-1]["id"]


def test_nothing_of_the_chat_is_left_in_the_database_file(monkeypatch, dbfile):
    c = boot(monkeypatch, dbfile, real_pipeline({"0": send("?", "0.1")}))
    start_question(c)
    assert pipeline.sessions["s1"].redactor.entries and agent.history["s1"]
    assert leaks(dbfile) == [MARKER, FRIEND, FRIEND[2:]]                             # really there before

    assert c.delete("/api/sessions/s1").json() == {"ok": True, "cancelled": []}
    assert leaks(dbfile) == []                                                       # gone from file and WAL
    assert rows(dbfile, "sessions", "s1") == 0 and rows(dbfile, "clarifications", "s1") == 0

    boot(monkeypatch, dbfile)                                                        # restart: nothing comes back
    assert "s1" not in server.sessions and "s1" not in pipeline.sessions and "s1" not in agent.history


def test_memory_is_cleared_and_its_question_can_no_longer_be_answered(monkeypatch, dbfile):
    c = boot(monkeypatch, dbfile, real_pipeline({"0": send("?", "0.1")}))
    cid = start_question(c)
    c.delete("/api/sessions/s1")
    assert "s1" not in server.sessions and "s1" not in pipeline.sessions and "s1" not in agent.history
    assert server.clarifications.all() == []
    assert c.post(f"/api/clarifications/{cid}/answer", json={"values": {"0.arg_1": FRIEND}}).status_code == 404
    assert c.post("/api/sessions/s1/messages", json={"text": "hi"}).status_code == 404


def test_pending_payments_are_cancelled_and_kept(monkeypatch, dbfile):
    c = boot(monkeypatch, dbfile, fixed(awaiting()))
    pid = c.post("/api/sessions/s1/messages", json={"text": "send"}).json()["replies"][-1]["id"]
    assert c.delete("/api/sessions/s1").status_code == 200
    assert server.store.get(pid).status == "cancelled"                               # can't be signed any more
    assert rows(dbfile, "proposals", "s1") == 1                                      # still the spending history
    assert authorise(c, pid) == 409
    texts = [e["text"] for e in c.get("/api/audit-log").json()]
    assert "proposal cancelled: its chat was deleted" in texts


def test_a_payment_with_the_wallet_blocks_the_delete_until_it_is_done(monkeypatch, dbfile):
    c = boot(monkeypatch, dbfile, fixed(awaiting()))
    pid = c.post("/api/sessions/s1/messages", json={"text": "send"}).json()["replies"][-1]["id"]
    assert authorise(c, pid) == 200
    r = c.delete("/api/sessions/s1")
    assert r.status_code == 409 and "waiting for your wallet" in r.json()["detail"]
    chain_returns(monkeypatch)
    c.post(f"/api/proposals/{pid}/result", json={"tx_hash": TXH})
    assert c.delete("/api/sessions/s1").status_code == 200                           # done: now it can go
    assert server.store.get(pid).status == "confirmed"
    [group] = [g for g in c.get("/api/history").json() if g["transactions"]]
    assert group["transactions"][0]["status"] == "confirmed"                         # still in the history


def test_a_chat_with_a_running_request_cannot_be_deleted(monkeypatch, dbfile):
    c = boot(monkeypatch, dbfile, fixed({"status": "COMPLETED", "outputs": [], "trace": {}}))
    monkeypatch.setitem(server.chats_in_use, "s1", 1)                                # a request is mid-flight
    r = c.delete("/api/sessions/s1")
    assert r.status_code == 409 and "still working" in r.json()["detail"]
    assert "s1" in server.sessions


def test_a_deleted_chats_id_is_never_reused_even_after_a_restart(monkeypatch, dbfile):
    c = boot(monkeypatch, dbfile)
    assert c.post("/api/sessions").json()["id"] == "s2"
    c.delete("/api/sessions/s2")                                                     # delete the newest
    assert c.post("/api/sessions").json()["id"] == "s3"                              # not s2 again
    c.delete("/api/sessions/s3")
    c = boot(monkeypatch, dbfile)                                                    # restart
    assert c.post("/api/sessions").json()["id"] == "s4"


def test_the_audit_entry_names_no_chat_title(monkeypatch, dbfile):
    c = boot(monkeypatch, dbfile, real_pipeline({"0": send("?", "0.1")}))
    start_question(c)
    title = c.get("/api/sessions").json()[0]["title"]                                # made from the user's words
    c.delete("/api/sessions/s1")
    [entry] = [e for e in c.get("/api/audit-log").json() if e["text"].startswith("chat deleted")]
    assert entry["ref"] == "s1" and entry["by"] == "user" and title not in entry["text"]
    assert "1 question(s)" in entry["text"]


def test_unknown_chat(monkeypatch, dbfile):
    c = boot(monkeypatch, dbfile)
    assert c.delete("/api/sessions/s99").status_code == 404


# ── from main's version of these tests ──────────────────────────────────────

def test_confirmed_payments_still_count_towards_the_daily_limit(monkeypatch, dbfile):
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


def test_a_payment_waiting_for_the_chain_also_blocks_the_delete(monkeypatch, dbfile):
    c = boot(monkeypatch, dbfile, fixed(awaiting()))
    pid = c.post("/api/sessions/s1/messages", json={"text": "send"}).json()["replies"][-1]["id"]
    server.store.set_status(server.store.get(pid), "submitted")
    r = c.delete("/api/sessions/s1")
    assert r.status_code == 409 and "waiting for your wallet or the chain" in r.json()["detail"]


def test_a_chat_whose_form_is_being_answered_cannot_be_deleted(monkeypatch, dbfile):
    c = boot(monkeypatch, dbfile, real_pipeline({"0": send()}))
    [form] = c.post("/api/sessions/s1/messages", json={"text": "Send 1 ETH."}).json()["replies"]
    seen = {}
    real = server.complete_clarification

    def answering(*a, **k):
        seen["delete"] = c.delete("/api/sessions/s1")                    # clicked while the answer runs
        return real(*a, **k)

    monkeypatch.setattr(server, "complete_clarification", answering)
    c.post(f"/api/clarifications/{form['id']}/answer",
           json={"values": {"0.arg_1": "0x70997970C51812dc3A010C7d01b50e0d17dc79C8", "0.arg_2": "1"}})
    assert seen["delete"].status_code == 409


def test_other_chats_are_untouched(monkeypatch, dbfile):
    c = boot(monkeypatch, dbfile, fixed(awaiting()))
    other = c.post("/api/sessions").json()["id"]
    pid = c.post(f"/api/sessions/{other}/messages", json={"text": "send"}).json()["replies"][-1]["id"]
    r = c.delete("/api/sessions/s1")
    assert r.status_code == 200 and r.json()["cancelled"] == []
    assert [s["id"] for s in c.get("/api/sessions").json()] == [other]
    assert server.store.get(pid).status == "pending"
    assert len(c.get(f"/api/sessions/{other}/messages").json()) == 2
