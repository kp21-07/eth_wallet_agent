"""The one-command launcher (python -m app / make app): each check stops with what is wrong and
the command that fixes it (the test exchange check only warns). Nothing here starts a real process: helpers are replaced by fakes."""

import socket

import pytest

from app import __main__ as launcher


def stop_of(fn):
    with pytest.raises(launcher.Stop) as e:
        fn()
    return str(e.value), e.value.fix


def test_ui_not_built(monkeypatch, tmp_path):
    monkeypatch.setattr(launcher, "UI_INDEX", str(tmp_path / "nope" / "index.html"))
    assert stop_of(launcher.check_ui) == ("the UI isn't built yet", "make setup")


def check_on(port, monkeypatch, get=lambda url, timeout=2: None):
    monkeypatch.setattr(launcher, "PORT", port)
    monkeypatch.setattr(launcher, "_get", get)
    return launcher.check_port()


def test_a_port_used_by_another_program(monkeypatch):
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        port = busy.getsockname()[1]
        message, fix = stop_of(lambda: check_on(port, monkeypatch))
    assert f"port {port} is already in use by another program" in message and f"PORT={port + 1} make app" in fix


def test_sawal_already_running_on_the_port(monkeypatch):
    class Health:
        ok, headers = True, {"content-type": "application/json"}

        def json(self):
            return {"ready": True, "models": "ready"}

    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        port = busy.getsockname()[1]
        message, fix = stop_of(lambda: check_on(port, monkeypatch, get=lambda url, timeout=2: Health()))
    assert message == f"SAWAL is already running at http://127.0.0.1:{port}" and fix.startswith("open ")


def test_a_server_that_just_stopped_does_not_block_the_port(monkeypatch):
    """Its connections linger in TIME_WAIT for about a minute; uvicorn can bind anyway, so the check must too."""
    server = socket.socket()
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)   # as uvicorn does (Linux needs it on both sides)
    server.bind(("127.0.0.1", 0))
    server.listen()
    port = server.getsockname()[1]
    client = socket.create_connection(("127.0.0.1", port))
    conn, _ = server.accept()
    conn.close()                    # the server side closes first: its end goes to TIME_WAIT
    client.close()
    server.close()                  # the server has stopped
    check_on(port, monkeypatch)     # no Stop


def test_ollama_not_installed(monkeypatch):
    monkeypatch.setattr(launcher, "_get", lambda url, timeout=2: None)
    monkeypatch.setattr(launcher.shutil, "which", lambda name: None)
    message, fix = stop_of(launcher.ensure_ollama)
    assert "Ollama isn't installed or running" in message and "ollama.com" in fix


class Answer:
    def __init__(self, body):
        self.body, self.ok = body, True

    def json(self):
        return self.body


def test_a_missing_model_is_not_downloaded_without_asking(monkeypatch):
    def get(url, timeout=2):
        return Answer({"version": "x"}) if url.endswith("/api/version") else Answer({"models": [{"name": "other:1b"}]})
    monkeypatch.setattr(launcher, "_get", get)
    monkeypatch.setattr(launcher.sys.stdin, "isatty", lambda: False)        # not a terminal: never asks
    pulled = []
    monkeypatch.setattr(launcher.subprocess, "run", lambda *a, **k: pulled.append(a))
    message, fix = stop_of(launcher.ensure_ollama)
    assert "isn't downloaded" in message and fix == f"ollama pull {launcher.Config.agent_model}" and not pulled


def test_saying_no_to_the_download_stops_with_the_command(monkeypatch):
    def get(url, timeout=2):
        return Answer({"version": "x"}) if url.endswith("/api/version") else Answer({"models": []})
    monkeypatch.setattr(launcher, "_get", get)
    monkeypatch.setattr(launcher.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt: "n")
    message, fix = stop_of(launcher.ensure_ollama)
    assert "is needed" in message and fix.startswith("ollama pull ")


def test_installed_models_match_with_or_without_latest():
    assert launcher._full_name("llama3.2") == "llama3.2:latest" and launcher._full_name("gemma4:e4b") == "gemma4:e4b"


def test_local_node_without_anvil(monkeypatch):
    monkeypatch.setattr(launcher, "_chain_id", lambda rpc: None)
    monkeypatch.setattr(launcher.shutil, "which", lambda name: None)
    message, fix = stop_of(launcher.ensure_node)
    assert "no chain node" in message and "getfoundry.sh" in fix


def test_a_remote_node_that_is_down_only_warns(monkeypatch, capsys):
    monkeypatch.setattr(launcher, "_chain_id", lambda rpc: None)
    monkeypatch.setattr(launcher, "is_local", lambda url: False)
    launcher.ensure_node()                                                  # no Stop: the app still starts
    assert "isn't answering" in capsys.readouterr().out


def test_a_running_node_is_used_as_is(monkeypatch, capsys):
    monkeypatch.setattr(launcher, "_chain_id", lambda rpc: 31337)
    started = list(launcher.started)
    launcher.ensure_node()
    assert "chain id 31337" in capsys.readouterr().out and launcher.started == started   # nothing started


def test_paths_are_shown_relative_to_the_repo_only_inside_it():
    import os
    assert launcher._shown(os.path.join(launcher.ROOT, ".anvil", "state.json")) == os.path.join(".anvil", "state.json")
    assert launcher._shown("/tmp/elsewhere/state.json") == "/tmp/elsewhere/state.json"


# ── the test exchange (token swaps on anvil) ────────────────────────────────

def test_the_exchange_is_only_set_up_on_anvil(monkeypatch, capsys):
    from app import exchange_setup
    monkeypatch.setattr(launcher, "_chain_id", lambda rpc: 11155111)
    monkeypatch.setattr(exchange_setup, "ensure", lambda rpc: pytest.fail("must not deploy on another chain"))
    launcher.ensure_exchange()
    assert capsys.readouterr().out == ""


def test_the_exchange_is_set_up_on_anvil(monkeypatch, capsys):
    from app import exchange_setup
    monkeypatch.setattr(launcher, "_chain_id", lambda rpc: 31337)
    monkeypatch.setattr(exchange_setup, "ensure", lambda rpc: "test exchange ready (ETH, USDC, DAI)")
    launcher.ensure_exchange()
    assert "test exchange ready" in capsys.readouterr().out


def test_an_exchange_problem_only_warns_with_its_fix(monkeypatch, capsys):
    from app import exchange_setup

    def broken(rpc):
        raise exchange_setup.SetupError("this chain has a different or half-deployed test exchange",
                                        "make reset-anvil, then start again")
    monkeypatch.setattr(launcher, "_chain_id", lambda rpc: 31337)
    monkeypatch.setattr(exchange_setup, "ensure", broken)
    launcher.ensure_exchange()                                  # raises no Stop: ETH payments still work
    out = capsys.readouterr().out
    assert "token swaps won't work" in out and "make reset-anvil" in out
