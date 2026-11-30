"""Startup: the API answers at once and loads the models in the background; GET /api/health
tells the UI's loading screen what is happening (and how to fix a failed start)."""

import threading
import time

import pytest
from fastapi.testclient import TestClient

from app import llm, server


@pytest.fixture
def state(monkeypatch):
    """A fresh startup state; restored afterwards."""
    monkeypatch.setattr(server, "startup", {"models": "warming", "since": time.time(), "took": None})
    monkeypatch.setattr(server, "reconcile_submitted", lambda: None)
    return server.startup


def wait_for(predicate, timeout=5):
    end = time.time() + timeout
    while time.time() < end:
        if predicate():
            return True
        time.sleep(0.02)
    return False


def test_the_api_answers_while_the_models_are_still_loading(monkeypatch, state):
    release = threading.Event()
    monkeypatch.setattr(server, "warm_up_models", lambda report=None: release.wait(5) or True)
    started = time.time()
    with TestClient(server.app) as c:                      # runs the lifespan (startup)
        assert time.time() - started < 2                   # didn't wait for the models
        body = c.get("/api/health").json()
        assert body["ready"] is False and body["models"] == "warming"
        assert c.get("/api/sessions").status_code == 200   # the rest of the API works meanwhile
        release.set()
        assert wait_for(lambda: c.get("/api/health").json()["ready"])
        assert c.get("/api/health").json()["models"] == "ready"


def test_failed_start_says_ollama_is_down(monkeypatch, state):
    state.update(models="failed", took=3.0)
    monkeypatch.setattr(llm, "installed_models", lambda timeout=5: None)
    body = TestClient(server.app).get("/api/health").json()
    assert body["ready"] is False and body["models"] == "failed"
    assert "isn't answering" in body["problem"] and body["fix"] == "ollama serve"


def test_failed_start_names_the_missing_model(monkeypatch, state):
    state.update(models="failed", took=3.0)
    monkeypatch.setattr(llm, "installed_models", lambda timeout=5: ["llama3.2:latest"])
    body = TestClient(server.app).get("/api/health").json()
    assert server.Config.agent_model in body["problem"] and body["fix"] == f"ollama pull {server.Config.agent_model}"


def test_retry_loads_again_and_only_once_at_a_time(monkeypatch, state):
    state.update(models="failed", took=3.0)
    calls, release = [], threading.Event()

    def warm(report=None):
        calls.append(1)
        release.wait(5)
        return True

    monkeypatch.setattr(server, "warm_up_models", warm)
    monkeypatch.setattr(llm, "installed_models", lambda timeout=5: None)
    c = TestClient(server.app)
    assert c.post("/api/health/retry").json()["models"] == "warming"
    assert c.post("/api/health/retry").json()["models"] == "warming"   # a second click doesn't start another
    release.set()
    assert wait_for(lambda: c.get("/api/health").json()["ready"])
    assert len(calls) == 1


def test_a_crash_during_warm_up_is_reported_as_failed(monkeypatch, state):
    def boom(report=None):
        raise RuntimeError("out of memory")

    monkeypatch.setattr(server, "warm_up_models", boom)
    monkeypatch.setattr(llm, "installed_models", lambda timeout=5: [server.Config.agent_model, server.Config.judge_model])
    c = TestClient(server.app)
    c.post("/api/health/retry")
    assert wait_for(lambda: c.get("/api/health").json()["models"] == "failed")
    assert c.get("/api/health").json()["fix"] == "see the backend log"


def test_health_shows_each_warm_up_step_and_when_the_model_is_in_memory(monkeypatch, state):
    """The loading screen lists the steps: the model can be in memory (Ollama says "loaded") while
    the assistant still reads its ~5k-token instructions, minutes on a CPU. From "model_loaded" on,
    the screen offers "continue anyway"."""
    from app import agent, llm as llm_module
    gate = {"agent": threading.Event()}
    monkeypatch.setattr(llm_module, "warm_up", lambda model, system_prompt=None: True)
    monkeypatch.setattr(server.judge, "warm_up", lambda: True)
    monkeypatch.setattr(agent, "warm_up", lambda: gate["agent"].wait(5) or True)
    c = TestClient(server.app)
    c.post("/api/health/retry")
    assert wait_for(lambda: [x["name"] for x in c.get("/api/health").json()["steps"]] == ["load", "judge", "agent"])
    body = c.get("/api/health").json()
    assert body["ready"] is False and body["model_loaded"] is True
    assert [x["state"] for x in body["steps"]] == ["done", "done", "running"]
    assert body["steps"][0]["label"].startswith("Loading ") and "instructions" in body["steps"][2]["label"]
    gate["agent"].set()
    assert wait_for(lambda: c.get("/api/health").json()["ready"])
    assert [x["state"] for x in c.get("/api/health").json()["steps"]] == ["done", "done", "done"]


def test_a_failed_load_stops_and_the_model_is_not_loaded(monkeypatch, state):
    from app import llm as llm_module
    monkeypatch.setattr(llm_module, "warm_up", lambda model, system_prompt=None: False)
    monkeypatch.setattr(llm_module, "installed_models", lambda timeout=5: None)
    c = TestClient(server.app)
    c.post("/api/health/retry")
    assert wait_for(lambda: c.get("/api/health").json()["models"] == "failed")
    body = c.get("/api/health").json()
    assert body["model_loaded"] is False and [x["state"] for x in body["steps"]] == ["failed"]   # stopped there
