"""Live progress (GET /api/sessions/{sid}/progress): the steps of a request or payment, while
it runs and after, through the real pipeline (scripted models, fake chain) and real endpoints."""

import json
import re
import threading
import time

import pytest

from app import pipeline, server
from tests.test_scripts.fakes import ScriptedAgent, ScriptedJudge
from tests.offline_tests.test_history import READ_MY_BALANCE, authorise, chat, fresh, handlers, pay, send  # noqa: F401
from tests.offline_tests.test_server import TO, TXH, chain_returns, client  # noqa: F401

MARKER = "Rumpelstiltskin"
REAL_VALUE = re.compile(r"0x[0-9a-fA-F]{40}(?:[0-9a-fA-F]{24})?(?![0-9a-fA-F])")


@pytest.fixture(autouse=True)
def fresh_board(monkeypatch):
    """A new board per test: runs from earlier tests (same chat id "s1") must not show up."""
    monkeypatch.setattr(server.progress, "board", server.progress.ProgressBoard())


def progress(client):
    return client.get("/api/sessions/s1/progress").json()


def names(run):
    return [s["name"] for s in run["steps"]]


def test_a_payment_request_reports_every_step_in_order(client, monkeypatch, handlers):
    pay(client, monkeypatch, handlers)
    run = progress(client)
    assert run["kind"] == "request" and run["state"] == "done" and run["seconds"] >= 0
    assert names(run) == ["request", "secrets", "external", "redact", "judge", "agent", "validate",
                          "execute", "approval"]
    assert all(s["state"] == "done" for s in run["steps"])
    judge = next(s for s in run["steps"] if s["name"] == "judge")
    assert judge["label"] == "Safety check" and judge["detail"] == "SAFE"


def test_the_finished_steps_stay_on_the_last_reply(client, monkeypatch, handlers):
    pay(client, monkeypatch, handlers)
    last = client.get("/api/sessions/s1/messages").json()[-1]
    assert last["type"] == "proposal" and last["handled"]["state"] == "done"
    assert [s["name"] for s in last["handled"]["steps"]] == names(progress(client))


def test_progress_is_visible_while_the_model_is_still_working(client, monkeypatch, handlers):
    seen = {}

    class SlowAgent(ScriptedAgent):
        def __call__(self, *a, **k):
            seen["run"] = server.progress.board.get("s1")       # what a poll would get right now
            return super().__call__(*a, **k)

    monkeypatch.setattr(server, "handlers", handlers)
    real_run = pipeline.run_pipeline
    monkeypatch.setattr(server, "run_pipeline", lambda *a, **k: real_run(
        *a, **{**k, "judge": ScriptedJudge(), "agent_fn": SlowAgent(send("<ADDR_1>", "0.1"))}))
    client.post("/api/sessions/s1/messages", json={"text": f"send 0.1 ETH to {TO}"})

    run = seen["run"]
    assert run["state"] == "running" and names(run)[-1] == "agent"
    assert run["steps"][-1]["state"] == "running" and run["steps"][-1]["label"] == "Model is working out what you want"
    assert all(s["state"] == "done" for s in run["steps"][:-1])


def test_a_blocked_request_ends_failed_at_the_safety_check(client, monkeypatch, handlers):
    chat(client, monkeypatch, handlers, READ_MY_BALANCE, judge=ScriptedJudge("UNSAFE"))
    run = progress(client)
    assert run["state"] == "failed"
    judge = next(s for s in run["steps"] if s["name"] == "judge")
    assert judge["state"] == "failed" and "blocked" in judge["detail"]
    assert "agent" not in names(run)


def test_a_second_request_shows_it_is_waiting_for_the_model(client, monkeypatch, handlers):
    monkeypatch.setattr(server, "handlers", handlers)
    real_run = pipeline.run_pipeline
    monkeypatch.setattr(server, "run_pipeline", lambda *a, **k: real_run(
        *a, **{**k, "judge": ScriptedJudge(), "agent_fn": ScriptedAgent(READ_MY_BALANCE)}))
    server.pipeline_lock.acquire()                               # another chat is using the model
    try:
        t = threading.Thread(target=lambda: client.post("/api/sessions/s1/messages", json={"text": "balance"}))
        t.start()
        for _ in range(100):
            run = progress(client)
            if run and run["steps"]:
                break
            time.sleep(0.02)
        assert run["state"] == "running" and run["steps"][0]["name"] == "queue"
        assert run["steps"][0]["label"].startswith("Waiting")
    finally:
        server.pipeline_lock.release()
    t.join()
    run = progress(client)
    assert run["state"] == "done" and run["steps"][0] == {**run["steps"][0], "name": "queue", "state": "done"}


def test_progress_never_holds_the_message_text_or_real_addresses(client, monkeypatch, handlers):
    judge = ScriptedJudge("UNSAFE", marked=[f"{MARKER} at {TO}"])  # its quote of the input is left out
    monkeypatch.setattr(server, "handlers", handlers)
    real_run = pipeline.run_pipeline
    monkeypatch.setattr(server, "run_pipeline", lambda *a, **k: real_run(
        *a, **{**k, "judge": judge, "agent_fn": ScriptedAgent(READ_MY_BALANCE)}))
    client.post("/api/sessions/s1/messages", json={"text": f"pay {MARKER} at {TO}"})
    pay(client, monkeypatch, handlers)
    dumped = json.dumps(progress(client)) + json.dumps([m.get("handled") for m in
                                                        client.get("/api/sessions/s1/messages").json()])
    assert MARKER not in dumped and not REAL_VALUE.search(dumped)


# ── signing steps ───────────────────────────────────────────────────────────

def test_a_signed_payment_reports_wallet_check_and_mining(client, monkeypatch, handlers):
    pid = pay(client, monkeypatch, handlers)
    assert authorise(client, pid) == 200
    run = progress(client)
    assert run["kind"] == "payment" and run["proposal"] == pid and run["state"] == "running"
    assert [(s["name"], s["state"]) for s in run["steps"]] == [("checks", "done"), ("wallet", "running")]

    chain_returns(monkeypatch)
    body = client.post(f"/api/proposals/{pid}/result", json={"tx_hash": TXH}).json()
    run = progress(client)
    assert run["state"] == "done"
    assert [(s["name"], s["state"]) for s in run["steps"]] == [
        ("checks", "done"), ("wallet", "done"), ("verify", "done"), ("mine", "done")]
    assert run["steps"][-1]["detail"] == "confirmed in block 7 · fee 0.000042 ETH"

    # One trail per request: the signing steps follow the request's steps on the payment card.
    messages = client.get("/api/sessions/s1/messages").json()
    card = next(m for m in messages if m.get("id") == pid)
    assert [s["name"] for s in card["handled"]["steps"]][-4:] == ["checks", "wallet", "verify", "mine"]
    assert len(card["handled"]["steps"]) == 9 + 4 and card["handled"]["state"] == "done"
    assert body["handled"] == card["handled"]
    assert "handled" not in messages[-1]                                     # not on "✓ confirmed" too


def test_a_rejected_attempt_and_the_retry_both_stay_on_the_card_once(client, monkeypatch, handlers):
    pid = pay(client, monkeypatch, handlers)
    authorise(client, pid)
    client.post(f"/api/proposals/{pid}/result", json={"tx_hash": None, "error": "User rejected the request."})
    authorise(client, pid)
    chain_returns(monkeypatch)
    client.post(f"/api/proposals/{pid}/result", json={"tx_hash": TXH})
    assert client.post(f"/api/proposals/{pid}/result", json={"tx_hash": TXH}).status_code == 409   # repeated call
    card = next(m for m in client.get("/api/sessions/s1/messages").json() if m.get("id") == pid)
    signing = [(s["name"], s["state"]) for s in card["handled"]["steps"][9:]]
    assert signing == [("checks", "done"), ("wallet", "failed"),                 # first attempt: rejected
                       ("checks", "done"), ("wallet", "done"), ("verify", "done"), ("mine", "done")]


def test_rejecting_in_metamask_fails_the_wallet_step(client, monkeypatch, handlers):
    pid = pay(client, monkeypatch, handlers)
    authorise(client, pid)
    client.post(f"/api/proposals/{pid}/result", json={"tx_hash": None, "error": "User rejected the request."})
    run = progress(client)
    assert run["state"] == "failed" and run["steps"][-1]["name"] == "wallet"
    assert run["steps"][-1]["state"] == "failed" and "User rejected" in run["steps"][-1]["detail"]


@pytest.mark.parametrize("chain, step, words", [
    ({"value": 2 * 10**18}, "verify", "does NOT match"),
    ({"mined": False, "nonce": 2, "chain_nonce": 0}, "mine", "out of sync"),
    ({"receipt_status": 0}, "mine", "reverted"),
])
def test_what_goes_wrong_after_signing_fails_the_right_step(client, monkeypatch, handlers, chain, step, words):
    pid = pay(client, monkeypatch, handlers)
    authorise(client, pid)
    chain_returns(monkeypatch, **chain)
    assert client.post(f"/api/proposals/{pid}/result", json={"tx_hash": TXH}).status_code == 409
    run = progress(client)
    failed = run["steps"][-1]
    assert run["state"] == "failed" and failed["name"] == step and failed["state"] == "failed"
    assert words in failed["detail"]


def test_not_mined_in_time_is_waiting_not_failed(client, monkeypatch, handlers):
    pid = pay(client, monkeypatch, handlers)
    authorise(client, pid)
    chain_returns(monkeypatch, mined=False, nonce=0, chain_nonce=0)
    client.post(f"/api/proposals/{pid}/result", json={"tx_hash": TXH})
    mine = progress(client)["steps"][-1]
    assert mine["name"] == "mine" and mine["state"] == "waiting" and "may still confirm" in mine["detail"]


def test_nothing_yet_unknown_chat_and_deleted_chat(client, monkeypatch, handlers):
    assert client.get("/api/sessions/s1/progress").json() is None             # nothing ran yet
    assert client.get("/api/sessions/s99/progress").status_code == 404
    chat(client, monkeypatch, handlers, READ_MY_BALANCE)
    client.post("/api/sessions", json={})
    client.delete("/api/sessions/s1")
    assert server.progress.board.get("s1") is None                            # cleared with the chat


def test_an_answered_form_hands_its_steps_on_to_the_card_the_request_ends_on(client, monkeypatch, handlers):
    """A form is a stop in the middle of a request, not its end: after the answer, the payment
    card's trail holds the steps before the form, then the answer's steps."""
    [form] = chat(client, monkeypatch, handlers, send("<ADDR_1>", "?"))     # amount missing -> form
    assert form["type"] == "clarify" and form["handled"]["steps"]
    before = [s["name"] for s in form["handled"]["steps"]]
    r = client.post(f"/api/clarifications/{form['id']}/answer", json={"values": {"0.arg_1": TO, "0.arg_2": "0.1"}})
    card = r.json()["replies"][-1]
    assert card["type"] == "proposal"
    steps = [s["name"] for s in card["handled"]["steps"]]
    assert steps[:len(before)] == before and "fill" in steps[len(before):]   # the whole request, in order
    assert card["handled"]["seconds"] >= form["handled"]["seconds"]
