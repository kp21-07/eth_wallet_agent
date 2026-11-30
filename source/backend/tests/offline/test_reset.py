"""make reset-data (python -m app.reset): deletes the database (+ -wal / -shm) and the signed limits,
only after you type "delete", and never while a backend is running."""

import pytest

from app import reset
from app.config import Config


@pytest.fixture
def data(tmp_path, monkeypatch):
    """Saved data in a temporary folder (Config is frozen: set and restore by hand)."""
    files = {name: tmp_path / name for name in ("sawal.db", "sawal.db-wal", "sawal.db-shm", "policy.json")}
    for f in files.values():
        f.write_text("x" * 10)
    other = tmp_path / "anvil.log"
    other.write_text("keep me")
    before = (Config.data_db, Config.policy_file)
    object.__setattr__(Config, "data_db", str(files["sawal.db"]))
    object.__setattr__(Config, "policy_file", str(files["policy.json"]))
    monkeypatch.setattr(reset, "backend_running", lambda port=reset.PORT: False)
    yield files, other
    object.__setattr__(Config, "data_db", before[0])
    object.__setattr__(Config, "policy_file", before[1])


def test_lists_what_it_deletes_and_needs_the_word_delete(data, capsys):
    files, _ = data
    assert reset.main([], ask=lambda prompt: "y") == 1                      # "y" is not enough
    out = capsys.readouterr().out
    assert all(str(f) in out for f in files.values()) and "cancelled: nothing deleted" in out
    assert all(f.exists() for f in files.values())


def test_typing_delete_removes_the_database_its_wal_and_the_limits_only(data):
    files, other = data
    assert reset.main([], ask=lambda prompt: " DELETE ") == 0
    assert not any(f.exists() for f in files.values())
    assert other.read_text() == "keep me"                                   # logs, chain etc. untouched


def test_refused_while_a_backend_is_running(data, monkeypatch, capsys):
    files, _ = data
    monkeypatch.setattr(reset, "backend_running", lambda port=reset.PORT: True)
    assert reset.main([], ask=lambda prompt: "delete") == 1
    assert "stop it first" in capsys.readouterr().out and all(f.exists() for f in files.values())


def test_yes_skips_the_question(data):
    files, _ = data
    asked = []
    assert reset.main(["--yes"], ask=lambda prompt: asked.append(prompt) or "") == 0
    assert not asked and not any(f.exists() for f in files.values())


def test_nothing_is_deleted_outside_a_terminal_without_yes(data, monkeypatch):
    files, _ = data
    monkeypatch.setattr(reset.sys.stdin, "isatty", lambda: False)
    assert reset.main([]) == 1                                              # the real input(): not asked
    assert all(f.exists() for f in files.values())


def test_nothing_to_reset(tmp_path, monkeypatch, capsys):
    before = (Config.data_db, Config.policy_file)
    object.__setattr__(Config, "data_db", str(tmp_path / "none.db"))
    object.__setattr__(Config, "policy_file", str(tmp_path / "none.json"))
    monkeypatch.setattr(reset, "backend_running", lambda port=reset.PORT: False)
    try:
        assert reset.main([], ask=lambda prompt: "delete") == 0
    finally:
        object.__setattr__(Config, "data_db", before[0])
        object.__setattr__(Config, "policy_file", before[1])
    assert "no saved data found" in capsys.readouterr().out
