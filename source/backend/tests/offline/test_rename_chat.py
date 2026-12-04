"""Renaming a chat (PATCH /api/sessions/{sid}): saved, kept across a restart, checked like a
message (no keys / seed phrases on disk), never overwritten by the automatic name."""

import sqlite3

import pytest

from tests.offline.test_persistence import SEED, boot, fixed
from tests.offline.test_server import awaiting


@pytest.fixture
def dbfile(tmp_path):
    return tmp_path / "sawal.db"


def titles(c):
    return [s["title"] for s in c.get("/api/sessions").json()]


def test_rename_is_saved_and_survives_a_restart(monkeypatch, dbfile):
    c = boot(monkeypatch, dbfile)
    r = c.patch("/api/sessions/s1", json={"title": "  rent   for\nmarch "})
    assert r.status_code == 200 and r.json() == {"id": "s1", "title": "rent for march"}   # one line, single spaces
    c = boot(monkeypatch, dbfile)
    assert titles(c) == ["rent for march"]


def test_the_first_message_names_a_new_chat_but_not_a_renamed_one(monkeypatch, dbfile):
    c = boot(monkeypatch, dbfile, fixed(awaiting()))
    c.post("/api/sessions/s1/messages", json={"text": "Pay the plumber please"})
    assert titles(c) == ["pay-the-plumber"]                                  # automatic name, as before

    new = c.post("/api/sessions").json()["id"]
    c.patch(f"/api/sessions/{new}", json={"title": "new-99 groceries"})
    c.post(f"/api/sessions/{new}/messages", json={"text": "Pay the grocer"})
    assert titles(c)[-1] == "new-99 groceries"                              # the user's name stays


@pytest.mark.parametrize("title, error", [
    ("", "can't be empty"),
    (" \n\t ", "can't be empty"),
    ("x" * 61, "at most 60 characters"),
    (SEED, "looks like a key or seed phrase"),
    ("ab" * 32, "looks like a key or seed phrase"),            # a key as usually exported (no 0x)
])
def test_bad_names_are_refused_and_not_saved(monkeypatch, dbfile, title, error):
    c = boot(monkeypatch, dbfile)
    r = c.patch("/api/sessions/s1", json={"title": title})
    assert r.status_code == 400 and error in r.json()["detail"]
    assert titles(c) == ["new-1"]
    dump = "\n".join(sqlite3.connect(dbfile).iterdump())
    assert "abandon ability" not in dump and "abab" * 8 not in dump


def test_unknown_chat_and_audit_entry_without_the_name(monkeypatch, dbfile):
    c = boot(monkeypatch, dbfile)
    assert c.patch("/api/sessions/s9", json={"title": "x"}).status_code == 404
    c.patch("/api/sessions/s1", json={"title": "salary to savings"})
    last = c.get("/api/audit-log").json()[-1]
    assert last["event"] == "POLICY" and last["text"] == "chat renamed" and "salary" not in str(last)
    c.patch("/api/sessions/s1", json={"title": "salary to savings"})        # same name again: no new entry
    assert c.get("/api/audit-log").json()[-1] == last


def test_new_chats_are_numbered_by_how_many_are_called_new(monkeypatch, dbfile):
    c = boot(monkeypatch, dbfile)                                   # s1 = "new-1"
    second = c.post("/api/sessions").json()
    assert second["title"] == "new-2"
    c.delete(f"/api/sessions/{second['id']}")
    c.patch("/api/sessions/s1", json={"title": "rent"})
    assert c.post("/api/sessions").json()["title"] == "new-1"      # not new-3: the id keeps growing, the name doesn't
    assert c.post("/api/sessions").json()["title"] == "new-2"
