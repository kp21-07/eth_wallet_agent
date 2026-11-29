"""Deleting a chat (DELETE /api/sessions/{sid}): its content leaves memory AND the database file
(main file and WAL, raw bytes checked); its payments stay as the spending history."""

import os
import sqlite3

from app import agent, pipeline, server
from tests.offline.test_clarification_fields import send
from tests.offline.test_persistence import authorise, boot, dbfile, fixed, real_pipeline  # noqa: F401
from tests.offline.test_server import TXH, awaiting, chain_returns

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

    assert c.delete("/api/sessions/s1").json() == {"ok": True}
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
