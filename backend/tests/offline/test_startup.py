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
    monkeypatch.setattr(server, "warm_up_models", lambda: release.wait(5) or True)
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

    def warm():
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
    def boom():
        raise RuntimeError("out of memory")

    monkeypatch.setattr(server, "warm_up_models", boom)
    monkeypatch.setattr(llm, "installed_models", lambda timeout=5: [server.Config.agent_model, server.Config.judge_model])
    c = TestClient(server.app)
    c.post("/api/health/retry")
    assert wait_for(lambda: c.get("/api/health").json()["models"] == "failed")
    assert c.get("/api/health").json()["fix"] == "see the backend log"
