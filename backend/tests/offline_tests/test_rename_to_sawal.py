"""The project was renamed from "efw" to SAWAL (2026-11-29). New signed messages say "sawal …";
messages signed before the rename ("efw …") must stay valid, so nobody has to re-sign their
limits, account proofs or safety-check model. The old data folder ~/.efw/ is moved once."""

import os

import pytest

from app import accounts, policy
from app.accounts import AccountError, _check_proof
from app.config import move_old_data_dir
from app.policy import PolicyError, PolicyStore
from app.runtime_config import judge_message
from tests.offline_tests.test_policy import LIMITS, OWNER, STRANGER, message, sign
from tests.offline_tests.test_runtime_config import INSTALLED, db, make  # noqa: F401  (db is a fixture)
from tests.test_scripts.fakes import ANVIL0


# ── signed messages ─────────────────────────────────────────────────────────

def test_new_messages_say_sawal():
    assert policy.HEADER == "sawal policy update" and policy.ACCOUNT_HEADER == "sawal account limits"
    assert accounts.proof_message("main", OWNER.address).startswith("sawal account ownership\n")
    assert judge_message(2, "gemma4:e4b").startswith("sawal judge model\n")


@pytest.mark.parametrize("header", ["sawal policy update", "efw policy update"])
def test_shared_settings_signed_with_either_header_are_accepted(header):
    store = PolicyStore(owner=OWNER.address)
    msg = message(2, LIMITS, header=header)
    assert store.update(msg, sign(OWNER, msg)) == 2


def test_an_old_header_still_needs_the_right_signer_and_version():
    store = PolicyStore(owner=OWNER.address)
    msg = message(2, LIMITS, header="efw policy update")
    with pytest.raises(PolicyError):
        store.update(msg, sign(STRANGER, msg))
    with pytest.raises(PolicyError):
        old = message(5, LIMITS, header="efw policy update")
        store.update(old, sign(OWNER, old))


def test_any_other_header_is_still_refused():
    store = PolicyStore(owner=OWNER.address)
    msg = message(2, LIMITS, header="xyz policy update")
    with pytest.raises(PolicyError):
        store.update(msg, sign(OWNER, msg))


@pytest.mark.parametrize("header", ["sawal account ownership", "efw account ownership"])
def test_account_proofs_signed_with_either_header_are_accepted(header):
    msg = f"{header}\naccount: {OWNER.address}\nname: main"
    _check_proof(OWNER.address, msg, sign(OWNER, msg))          # no error
    with pytest.raises(AccountError):
        bad = f"other account ownership\naccount: {OWNER.address}\nname: main"
        _check_proof(OWNER.address, bad, sign(OWNER, bad))


def test_a_safety_check_model_signed_before_the_rename_is_accepted(db):   # noqa: F811
    rc = make(db)
    msg = judge_message(rc.judge_version + 1, "qwen3:4b").replace("sawal judge model", "efw judge model")
    rc.set_judge(msg, sign(ANVIL0, msg), installed=INSTALLED)
    assert rc.effective()["judge_model"] == "qwen3:4b"


# ── the data folder ─────────────────────────────────────────────────────────

@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("DATA_DB", raising=False)
    monkeypatch.delenv("POLICY_FILE", raising=False)
    return tmp_path


def make_old_folder(home):
    old = home / ".efw"
    old.mkdir()
    for name, body in (("efw.db", "db"), ("efw.db-wal", "recent writes"), ("efw.db-shm", "shm"),
                       ("policy.json", "{}")):
        (old / name).write_text(body)
    return old


def test_the_old_folder_is_moved_once_with_its_wal(home):
    old = make_old_folder(home)
    note = move_old_data_dir()
    new = home / ".sawal"
    assert note and "moved" in note and not old.exists()
    assert sorted(os.listdir(new)) == ["policy.json", "sawal.db", "sawal.db-shm", "sawal.db-wal"]
    assert (new / "sawal.db-wal").read_text() == "recent writes"     # recent writes are not lost
    assert move_old_data_dir() is None                              # only once


def test_nothing_is_moved_if_the_new_folder_exists(home):
    make_old_folder(home)
    (home / ".sawal").mkdir()
    assert move_old_data_dir() is None
    assert (home / ".efw" / "efw.db").exists()                       # left alone, not merged


@pytest.mark.parametrize("var", ["DATA_DB", "POLICY_FILE"])
def test_nothing_is_moved_with_custom_paths(home, monkeypatch, var):
    make_old_folder(home)
    monkeypatch.setenv(var, str(home / "elsewhere"))
    assert move_old_data_dir() is None and (home / ".efw").exists()


def test_nothing_to_do_on_a_fresh_machine(home):
    assert move_old_data_dir() is None and not (home / ".sawal").exists()
