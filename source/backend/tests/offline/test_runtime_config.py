"""Model / speed / content-limit settings changed from the settings page (app/runtime_config.py)
and their API (GET/PUT /api/config, the signed safety-check model, Ollama status / speed test)."""

import pytest
from eth_account import Account
from eth_account.messages import encode_defunct
from fastapi.testclient import TestClient

from app import agent, llm, server
from app.config import Config
from app.db import Database
from app.judge import LocalJudgeLLM
from app.runtime_config import (DEFAULTS, FIELDS, JUDGE_KEY, SETTING_KEY, ConfigError, RuntimeConfig,
                                judge_message, max_page_chars)
from tests.fakes import ANVIL0

STRANGER = Account.from_key("0x" + "55" * 32)
INSTALLED = ["gemma4:e4b", "llama3.2:latest", "qwen3:4b"]


def sign(acct, message):
    return acct.sign_message(encode_defunct(text=message)).signature.to_0x_hex()


@pytest.fixture(autouse=True)
def _restore_config():
    """RuntimeConfig writes onto the global Config: put every field back afterwards."""
    yield
    for name in FIELDS:
        object.__setattr__(Config, name, getattr(DEFAULTS, name))


@pytest.fixture
def db(tmp_path):
    return Database(str(tmp_path / "sawal.db"))


def make(db):
    return RuntimeConfig(db, may_sign=lambda a: a.lower() == ANVIL0.address.lower())


def signed_judge(rc, model, acct=ANVIL0, version=None):
    message = judge_message(rc.judge_version + 1 if version is None else version, model)
    return message, sign(acct, message)


# ── unsigned values ─────────────────────────────────────────────────────────

def test_defaults_until_something_changes(db):
    rc = make(db)
    response = rc.as_response()
    assert response["changed"] == [] and response["values"]["agent_model"] == DEFAULTS.agent_model
    assert set(response["read_only"]) == {"ollama_url", "rpc_url", "data_db", "policy_file", "fetch_allow_hosts"}


def test_a_change_applies_to_config_and_survives_a_restart(db):
    rc = make(db)
    changes = rc.update({"max_history_turns": 1, "llm_num_thread": 4, "llm_keep_alive": "5m"})
    assert Config.max_history_turns == 1 and Config.llm_num_thread == 4 and Config.llm_keep_alive == "5m"
    assert any(c.startswith("max_history_turns: 3 → 1") for c in changes)
    object.__setattr__(Config, "max_history_turns", 3)  # "restart": Config back to env values
    make(db)
    assert Config.max_history_turns == 1


def test_setting_a_value_back_to_its_default_drops_the_override(db):
    rc = make(db)
    rc.update({"max_steps": 3})
    rc.update({"max_steps": DEFAULTS.max_steps})
    assert db.get_setting(SETTING_KEY) == {} and rc.as_response()["changed"] == []


@pytest.mark.parametrize("values, message", [
    ({"max_steps": 0}, "between 1 and 10"),
    ({"max_steps": 2.5}, "whole number"),
    ({"max_steps": True}, "whole number"),
    ({"llm_timeout": "soon"}, "must be a number"),
    ({"llm_num_ctx": 8192}, "must be one of 16k, 32k"),    # would cut off the agent's prompt
    ({"llm_keep_alive": "1h"}, "must be one of"),
    ({"ollama_url": "http://evil.example"}, "can't be changed here"),
    ({"rpc_url": "http://evil.example"}, "can't be changed here"),
    ({"fetch_allow_hosts": "169.254.169.254"}, "can't be changed here"),
    ({"agent_model": "x; rm -rf /"}, "not a model name"),
])
def test_bad_values_are_refused_and_nothing_changes(db, values, message):
    rc = make(db)
    with pytest.raises(ConfigError, match=message):
        rc.update({"max_history_turns": 1, **values}, installed=INSTALLED)
    assert Config.max_history_turns == DEFAULTS.max_history_turns  # all or nothing


def test_auto_means_let_ollama_decide(db):
    rc = make(db)
    rc.update({"llm_num_gpu": "auto", "llm_num_thread": 6})
    opts = llm.model_options(8192)
    assert "num_gpu" not in opts and opts["num_thread"] == 6
    rc.update({"llm_num_gpu": 0, "llm_num_thread": "auto"})
    opts = llm.model_options(8192)
    assert opts["num_gpu"] == 0 and "num_thread" not in opts


def test_page_text_must_fit_in_the_assistant_context(db):
    rc = make(db)
    too_big = max_page_chars(16384) + 1
    with pytest.raises(ConfigError, match="16k assistant context"):
        rc.update({"fetch_max_chars": too_big})
    rc.update({"llm_num_ctx": 32768, "fetch_max_chars": too_big})  # together: fine
    assert Config.fetch_max_chars == too_big
    with pytest.raises(ConfigError, match="instructions get cut off"):
        rc.update({"llm_num_ctx": 16384})                          # would now be too small


def test_hand_edited_values_are_ignored_on_load(db):
    db.set_setting(SETTING_KEY, {"max_steps": 500, "rpc_url": "http://evil", "judge_model": "tiny",
                                 "max_history_turns": 2})
    rc = make(db)
    assert Config.max_steps == DEFAULTS.max_steps and Config.rpc_url == DEFAULTS.rpc_url
    assert Config.judge_model == DEFAULTS.judge_model and Config.max_history_turns == 2
    assert len(rc.load_errors) == 3


# ── models ──────────────────────────────────────────────────────────────────

def test_assistant_model_must_be_installed(db):
    rc = make(db)
    with pytest.raises(ConfigError, match="not installed"):
        rc.update({"agent_model": "mistral:7b"}, installed=INSTALLED)
    with pytest.raises(ConfigError, match="can't reach Ollama") as e:
        rc.update({"agent_model": "qwen3:4b"}, installed=None)
    assert e.value.status == 503
    rc.update({"agent_model": "llama3.2"}, installed=INSTALLED)     # ":latest" may be left out
    assert Config.agent_model == "llama3.2"


def test_judge_model_is_not_an_unsigned_change(db):
    with pytest.raises(ConfigError, match="signed in MetaMask") as e:
        make(db).update({"judge_model": "qwen3:4b"}, installed=INSTALLED)
    assert e.value.status == 403 and Config.judge_model == DEFAULTS.judge_model


def test_judge_model_changes_with_a_signature_from_your_account(db):
    rc = make(db)
    judge = LocalJudgeLLM()
    rc.set_judge(*signed_judge(rc, "qwen3:4b"), installed=INSTALLED)
    assert Config.judge_model == "qwen3:4b" and judge.model == "qwen3:4b"  # the running judge follows
    assert rc.as_response()["judge_signed_by"] == ANVIL0.address
    object.__setattr__(Config, "judge_model", DEFAULTS.judge_model)
    make(db)  # restart: the signature is checked again
    assert Config.judge_model == "qwen3:4b"


def test_judge_model_signed_by_someone_else_is_refused(db):
    rc = make(db)
    with pytest.raises(ConfigError, match="one of your accounts") as e:
        rc.set_judge(*signed_judge(rc, "qwen3:4b", acct=STRANGER), installed=INSTALLED)
    assert e.value.status == 403 and Config.judge_model == DEFAULTS.judge_model


def test_an_old_judge_signature_cant_be_replayed(db):
    rc = make(db)
    old = signed_judge(rc, "qwen3:4b")
    rc.set_judge(*old, installed=INSTALLED)
    rc.set_judge(*signed_judge(rc, "gemma4:e4b"), installed=INSTALLED)
    with pytest.raises(ConfigError, match="version must be 3") as e:
        rc.set_judge(*old, installed=INSTALLED)
    assert e.value.status == 409
    rc.reset()                                   # reset keeps the version count
    with pytest.raises(ConfigError, match="version must be 3"):
        rc.set_judge(*old, installed=INSTALLED)


def test_a_tampered_saved_judge_model_is_ignored(db):
    rc = make(db)
    rc.set_judge(*signed_judge(rc, "qwen3:4b"), installed=INSTALLED)
    saved = db.get_setting(JUDGE_KEY)
    saved["message"] = saved["message"].replace("qwen3:4b", "llama3.2")
    db.set_setting(JUDGE_KEY, saved)
    rc = make(db)
    assert Config.judge_model == DEFAULTS.judge_model and "safety-check model" in rc.load_errors[0]


def test_judge_model_must_be_installed(db):
    rc = make(db)
    with pytest.raises(ConfigError, match="not installed"):
        rc.set_judge(*signed_judge(rc, "tiny:1b"), installed=INSTALLED)


def test_reset_goes_back_to_the_defaults(db):
    rc = make(db)
    rc.update({"max_steps": 2, "upload_max_bytes": 50_000})
    rc.set_judge(*signed_judge(rc, "qwen3:4b"), installed=INSTALLED)
    changes = rc.reset()
    assert len(changes) == 3
    assert Config.max_steps == DEFAULTS.max_steps and Config.judge_model == DEFAULTS.judge_model


def test_agent_schema_follows_max_steps(db):
    make(db).update({"max_steps": 2})
    assert list(agent.output_schema()["properties"]) == ["0", "1"]


# ── API ─────────────────────────────────────────────────────────────────────

@pytest.fixture
def api(db, monkeypatch):
    rc = make(db)
    monkeypatch.setattr(server, "runtime_config", rc)
    monkeypatch.setattr(llm, "installed_models", lambda timeout=5: INSTALLED)
    return TestClient(server.app), rc


def test_api_get_and_put(api):
    client, rc = api
    body = client.get("/api/config").json()
    assert body["installed_models"] == INSTALLED and body["fields"]["judge_model"]["signed"] is True
    r = client.put("/api/config", json={"values": {"max_history_turns": 0, "agent_model": "qwen3:4b"}})
    assert r.status_code == 200 and r.json()["values"]["agent_model"] == "qwen3:4b"
    assert Config.max_history_turns == 0
    assert "max_history_turns: 3 → 0" in str(server.audit_log.entries()[-1])


def test_api_refuses_bad_values(api):
    client, _ = api
    r = client.put("/api/config", json={"values": {"rpc_url": "http://evil.example"}})
    assert r.status_code == 400 and "can't be changed" in r.json()["detail"]
    r = client.put("/api/config", json={"values": {"judge_model": "qwen3:4b"}})
    assert r.status_code == 403


def test_api_signed_judge_model(api):
    client, rc = api
    message = client.get("/api/config/judge-message", params={"model": "qwen3:4b"}).json()["message"]
    assert message == judge_message(1, "qwen3:4b")
    r = client.post("/api/config/judge", json={"message": message, "signature": sign(ANVIL0, message)})
    assert r.status_code == 200 and r.json()["values"]["judge_model"] == "qwen3:4b"
    r = client.post("/api/config/judge", json={"message": message, "signature": sign(ANVIL0, message)})
    assert r.status_code == 409  # same message again


def test_api_reset(api):
    client, _ = api
    client.put("/api/config", json={"values": {"max_steps": 2}})
    assert client.post("/api/config/reset").json()["changed"] == []


def test_api_ollama_status_and_speed_test(api, monkeypatch):
    client, _ = api
    monkeypatch.setattr(llm, "loaded_models", lambda timeout=5: [{"name": "gemma4:e4b", "on": "CPU"}])
    monkeypatch.setattr(llm, "speed_test", lambda model, tokens=48: {"model": model, "tokens_per_s": 9.5})
    assert client.get("/api/ollama/status").json() == {"reachable": True,
                                                         "loaded": [{"name": "gemma4:e4b", "on": "CPU"}]}
    assert client.post("/api/ollama/speed-test", json={"which": "judge"}).json()["model"] == Config.judge_model
    assert client.post("/api/ollama/speed-test", json={"which": "other"}).status_code == 400
    monkeypatch.setattr(llm, "loaded_models", lambda timeout=5: None)
    assert client.get("/api/ollama/status").json()["reachable"] is False
