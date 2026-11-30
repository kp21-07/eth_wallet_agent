"""Where contacts live: a `contacts` table in the app's local database (sawal.db), next to the
chats and proposals; the one-time import of the old separate contacts.db; names and files.
The contact logic itself (lookup, confirmation, saving from the form) is in test_contacts.py."""

import os
import sqlite3
import stat

import pytest

from app.contacts import ContactBook, ContactError
from app.db import Database

ALICE = "0x70997970C51812dc3A010C7d01b50e0d17dc79C8"
BOB = "0x90F79bf6EB2c4f870365E785982E1f101E93b906"
EVIL = "0x3C44CdDdB6a900fa2b585dd299e03d12FA4293BC"


@pytest.fixture
def sawal(tmp_path):
    path = str(tmp_path / "sawal.db")
    Database(path)                              # created first, exactly as server.py does
    return path


def legacy_file(tmp_path, rows):
    """An old-style ~/.sawal/contacts.db with the given rows (written raw, like a hand-edited file)."""
    path = tmp_path / "contacts.db"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE contacts (id INTEGER PRIMARY KEY, name TEXT, wallet_address TEXT)")
    conn.executemany("INSERT INTO contacts (name, wallet_address) VALUES (?, ?)", rows)
    conn.commit()
    conn.close()
    return str(path)


# ╔═══════════════════════════════════════════════════════════════╗
# ║                        ONE LOCAL DATABASE                     ║
# ╚═══════════════════════════════════════════════════════════════╝

def test_contacts_live_in_sawal_db_next_to_the_app_data(sawal):
    book = ContactBook(sawal)
    book.add_contact("Alice", ALICE)
    tables = {r[0] for r in sqlite3.connect(sawal).execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"contacts", "sessions", "proposals", "audit"} <= tables
    assert stat.S_IMODE(os.stat(sawal).st_mode) == 0o600


def test_contacts_survive_reopening_the_file(sawal):
    first = ContactBook(sawal)
    first.add_contact("Alice", ALICE)
    first.close()
    assert ContactBook(sawal).find_contact("alice") == ("Alice", ALICE)


def test_contact_book_and_app_database_can_write_the_same_file(sawal):
    db, book = Database(sawal), ContactBook(sawal)
    db.add_audit(0.0, {"event": "POLICY", "text": "x"})
    book.add_contact("Bob", BOB)
    db.save_session("s1", 1, "t", 0.0, [], {}, [])
    assert db.load_audit() and db.load_sessions() and book.find_contact("Bob")


def test_no_path_means_in_memory_and_no_stray_file(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    book = ContactBook()
    book.add_contact("Alice", ALICE)
    assert book.path == ":memory:" and os.listdir(tmp_path) == []


def test_names_are_unique_ignoring_case(sawal):
    book = ContactBook(sawal)
    book.add_contact("Alice", ALICE)
    with pytest.raises(ContactError, match="already exists"):
        book.add_contact("alice", BOB)
    assert book.find_contact("ALICE") == ("Alice", ALICE)        # one Alice; use "Alice Smith" for a second


def test_stored_addresses_are_checksummed(sawal):
    book = ContactBook(sawal)
    book.add_contact("Alice", ALICE.lower())
    assert book.find_contact("Alice")[1] == ALICE


# ╔═══════════════════════════════════════════════════════════════╗
# ║               IMPORT FROM THE OLD SEPARATE FILE               ║
# ╚═══════════════════════════════════════════════════════════════╝

def test_old_contacts_file_is_imported_once_and_kept(tmp_path, sawal):
    legacy = legacy_file(tmp_path, [("Alice", ALICE), ("Bob", BOB)])
    book = ContactBook(sawal)
    assert book.import_legacy(legacy) == 2
    assert dict(book.list_contacts()) == {"Alice": ALICE, "Bob": BOB}
    assert not os.path.exists(legacy) and os.path.exists(legacy + ".imported")   # kept, not deleted
    assert book.import_legacy(legacy) == 0                                        # nothing the second time


def test_import_never_overwrites_a_contact_that_already_exists(tmp_path, sawal):
    book = ContactBook(sawal)
    book.add_contact("alice", BOB)
    book.import_legacy(legacy_file(tmp_path, [("Alice", EVIL)]))
    assert book.find_contact("Alice") == ("alice", BOB)


def test_import_skips_invalid_rows(tmp_path, sawal):
    legacy = legacy_file(tmp_path, [("Mallory<>", ALICE), ("Bob", "not-an-address"), ("Carol", ALICE)])
    book = ContactBook(sawal)
    assert book.import_legacy(legacy) == 1
    assert [n for n, _ in book.list_contacts()] == ["Carol"]


def test_import_ignores_a_missing_file_and_the_book_itself(tmp_path, sawal):
    book = ContactBook(sawal)
    assert book.import_legacy(str(tmp_path / "nope.db")) == 0
    assert book.import_legacy("") == 0
    assert book.import_legacy(sawal) == 0 and os.path.exists(sawal)   # never renames its own file


def test_old_book_without_dates_gets_the_column(tmp_path):
    path = str(tmp_path / "old.db")
    old = sqlite3.connect(path)
    old.execute("CREATE TABLE contacts (id INTEGER PRIMARY KEY AUTOINCREMENT, "
                "name TEXT NOT NULL COLLATE NOCASE UNIQUE, wallet_address TEXT NOT NULL)")
    old.execute("INSERT INTO contacts (name, wallet_address) VALUES (?, ?)", ("Alice", ALICE))
    old.commit()
    old.close()
    book = ContactBook(path)
    book.add_contact("Bob", BOB)
    entries = {e["name"]: e["added_at"] for e in book.list_entries()}
    assert entries["Alice"] is None and isinstance(entries["Bob"], float)
    assert book.name_for_address(BOB.lower()) == "Bob" and book.name_for_address("0x123") is None
