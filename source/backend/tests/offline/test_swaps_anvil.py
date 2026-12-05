"""Swaps and token transfers end to end on a real local chain: anvil + the test exchange,
through the HTTP API.

The models are scripted (no Ollama); "MetaMask" is anvil's unlocked account 0 sending the exact
tx that authorise returned. Skipped when Foundry's anvil isn't installed.

Covered: ETH -> token; token -> token with its exact approval (step 1 of 2) first; a swap
can't be signed before its approval is confirmed; cancelling the approval cancels the swap;
a wallet that changes the minimum or drops the data is caught; a moved price is refused
before signing; spending limits count what a swap sells. Token transfers: the recipient and
amount inside the call are what is checked (wallet tampering, address book, untrusted
recipient, spending limits at the token's ETH value).
"""

import functools
import shutil
import socket
import subprocess
import time

import pytest
from fastapi.testclient import TestClient
from web3 import HTTPProvider, Web3

from app import approval, exchange_setup, pipeline, server
from app.interface import EthInterface
from app.registry import bind_handlers
from tests.fakes import ScriptedAgent, ScriptedJudge

pytestmark = pytest.mark.skipif(shutil.which("anvil") is None, reason="needs Foundry's anvil")

ME = "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"     # anvil account 0 = "main" (tests/fakes.py)
OTHER = "0x70997970C51812dc3A010C7d01b50e0d17dc79C8"  # anvil account 1: moves the price


@pytest.fixture(scope="module")
def rpc():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    proc = subprocess.Popen(["anvil", "--port", str(port), "--silent"], stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    url = f"http://127.0.0.1:{port}"
    w3 = Web3(HTTPProvider(url))
    for _ in range(100):
        try:
            w3.eth.chain_id
            break
        except Exception:
            time.sleep(0.1)
    try:
        assert "deployed" in exchange_setup.ensure(url)
        assert "ready" in exchange_setup.ensure(url)  # a second run only checks
        yield url
    finally:
        proc.terminate()
        proc.wait(timeout=10)


@pytest.fixture
def api(rpc, monkeypatch):
    w3 = Web3(HTTPProvider(rpc))
    eth = EthInterface(w3)
    from app.audit import AuditLog
    from app.policy import PolicyStore
    from app.proposals import ProposalStore
    policy = PolicyStore(owner=ME)
    policy.limits = {"per_tx_max_eth": "1", "daily_max_eth": "5"}
    eth.slippage_bps = policy.slippage_bps
    for name, value in (("w3", w3), ("eth", eth), ("policy", policy), ("store", ProposalStore()),
                        ("audit_log", AuditLog()), ("judge", ScriptedJudge()),
                        ("handlers", server._recording(bind_handlers(eth)))):
        monkeypatch.setattr(server, name, value)
    monkeypatch.setattr(approval, "token_table", eth.chain_tokens_or_none)
    server.sessions.clear()
    server._new_session()
    return TestClient(server.app), w3, eth


def ask(client, monkeypatch, text, plan):
    monkeypatch.setattr(server, "run_pipeline",
                        functools.partial(pipeline.run_pipeline, agent_fn=ScriptedAgent(plan)))
    return client.post("/api/sessions/s1/messages", json={"text": text}).json()["replies"]


def swap_plan(amount, tin, tout):
    return {"0": {"fn_index": 15, "fn_name": "prepare_swap", "arg_0": "$ACTIVE_WALLET", "arg_1": tin,
                  "arg_2": tout, "arg_3": amount}}


def metamask(w3, tx, **change):
    """Sign and send exactly what the backend handed over (optionally changed, like a bad wallet)."""
    fields = {k: (int(v, 16) if isinstance(v, str) and k not in ("from", "to", "data") else v)
              for k, v in {**tx, **change}.items()}
    return w3.eth.send_transaction(fields).to_0x_hex()


def sign(client, w3, pid, typed="", **change):
    r = client.post(f"/api/proposals/{pid}/authorise", json={"typed_amount": typed})
    if r.status_code != 200:
        return r
    tx_hash = metamask(w3, r.json()["tx"], **change)
    return client.post(f"/api/proposals/{pid}/result", json={"tx_hash": tx_hash})


def test_eth_to_token_swap_end_to_end(api, monkeypatch):
    client, w3, eth = api
    before = eth.read_token_balance(ME, "USDC")
    [card] = ask(client, monkeypatch, "swap 0.05 eth for usdc", swap_plan("0.05", "eth", "usdc"))
    assert card["kind"] == "swap" and card["asset"] == "ETH" and card["receive_asset"] == "USDC"
    assert all(c["ok"] for c in card["checks"]), [c for c in card["checks"] if not c["ok"]]
    assert card["waiting_for"] is None

    review = client.get(f"/api/proposals/{card['id']}/review").json()
    assert review["all_match"], review["mismatches"]
    assert review["swap"]["decoded"]["recipient"] == ME and review["require_typed_amount"]
    lines = client.get(f"/api/proposals/{card['id']}/explain").json()["explanation"]
    assert lines[0].startswith("Sells exactly 0.05 ETH") and "goes back to the same account" in lines[0]

    assert sign(client, w3, card["id"], typed="0.04").status_code == 400  # typed amount must match
    done = sign(client, w3, card["id"], typed="0.05").json()
    assert done["status"] == "confirmed" and done["received"].endswith(" USDC")
    assert eth.read_token_balance(ME, "USDC") != before
    history = client.get("/api/history").json()
    assert history[0]["transactions"][0]["kind"] == "swap"


def test_token_to_token_swap_needs_its_exact_approval_first(api, monkeypatch):
    client, w3, eth = api
    eth_in = ask(client, monkeypatch, "swap 0.1 eth for usdc", swap_plan("0.1", "ETH", "USDC"))[0]
    assert sign(client, w3, eth_in["id"], typed="0.1").json()["status"] == "confirmed"

    approve, swap = ask(client, monkeypatch, "swap 100 usdc for dai", swap_plan("100", "USDC", "DAI"))
    assert (approve["kind"], swap["kind"], swap["waiting_for"]) == ("approve", "swap", approve["id"])
    assert all(c["ok"] for c in approve["checks"] + swap["checks"])
    review = client.get(f"/api/proposals/{approve['id']}/review").json()
    assert review["swap"]["decoded"]["amount"] == "100" and review["swap"]["decoded"]["unlimited"] is False

    early = sign(client, w3, swap["id"], typed="100")
    assert early.status_code == 409 and "sign the approval first" in early.json()["detail"]

    assert sign(client, w3, approve["id"]).json()["status"] == "confirmed"
    card = next(m for m in client.get("/api/sessions/s1/messages").json() if m.get("id") == swap["id"])
    assert card["waiting_for"] is None
    done = sign(client, w3, swap["id"], typed="100").json()
    assert done["status"] == "confirmed" and done["received"].endswith(" DAI")


def test_cancelling_the_approval_cancels_its_swap(api, monkeypatch):
    client, w3, eth = api
    eth_in = ask(client, monkeypatch, "swap 0.1 eth for dai", swap_plan("0.1", "ETH", "DAI"))[0]
    sign(client, w3, eth_in["id"], typed="0.1")
    approve, swap = ask(client, monkeypatch, "swap 20 dai for eth", swap_plan("20", "DAI", "ETH"))
    assert client.post(f"/api/proposals/{approve['id']}/cancel").json()["ok"]
    assert server.store.get(swap["id"]).status == "cancelled"


def test_wallet_that_changes_the_minimum_is_caught(api, monkeypatch):
    client, w3, eth = api
    [card] = ask(client, monkeypatch, "swap 0.02 eth for usdc", swap_plan("0.02", "ETH", "USDC"))
    tx = client.post(f"/api/proposals/{card['id']}/authorise", json={"typed_amount": "0.02"}).json()["tx"]
    decoded = eth.decode_swap(tx)
    # A wallet that keeps everything but asks for no minimum (a sandwich bot's dream)...
    zero_min = eth._router(eth.chain_tokens()).encode_abi(
        "swapExactETHForTokens", args=[0, [eth.chain_tokens().weth, eth.chain_tokens().tokens["USDC"].address],
                                       ME, decoded["deadline"]])
    r = client.post(f"/api/proposals/{card['id']}/result",
                    json={"tx_hash": metamask(w3, tx, data=zero_min)})
    assert r.status_code == 409 and "data" in r.json()["detail"]
    assert server.store.get(card["id"]).status == "mismatch"


def test_wallet_that_drops_the_data_is_caught(api, monkeypatch):
    """"0x" is never accepted in place of the expected data: for a swap it would be a plain ETH
    send to the exchange contract."""
    client, w3, eth = api
    [card] = ask(client, monkeypatch, "swap 0.02 eth for usdc", swap_plan("0.02", "ETH", "USDC"))
    tx = client.post(f"/api/proposals/{card['id']}/authorise", json={"typed_amount": "0.02"}).json()["tx"]
    r = client.post(f"/api/proposals/{card['id']}/result", json={"tx_hash": metamask(w3, tx, data="0x")})
    assert r.status_code == 409 and "data" in r.json()["detail"]


def test_a_price_that_moved_past_the_minimum_is_refused_before_signing(api, monkeypatch):
    client, w3, eth = api
    [card] = ask(client, monkeypatch, "swap 0.05 eth for usdc", swap_plan("0.05", "ETH", "USDC"))
    # Someone else buys a lot of USDC first: the price moves far more than 1%.
    big = eth.prepare_swap(OTHER, "ETH", "USDC", 200 * 10**18).txs[0][1]
    w3.eth.wait_for_transaction_receipt(w3.eth.send_transaction(big))
    review = client.get(f"/api/proposals/{card['id']}/review").json()
    assert not review["all_match"] and any("price moved" in m for m in review["mismatches"])
    r = client.post(f"/api/proposals/{card['id']}/authorise", json={"typed_amount": "0.05"})
    assert r.status_code == 409 and "price moved" in r.json()["detail"]


def test_spending_limits_count_what_a_swap_sells(api, monkeypatch):
    client, w3, eth = api
    server.policy.limits = {"per_tx_max_eth": "0.10", "daily_max_eth": "0.25"}
    [card] = ask(client, monkeypatch, "swap 0.5 eth for dai", swap_plan("0.5", "ETH", "DAI"))
    assert not all(c["ok"] for c in card["checks"])
    r = client.post(f"/api/proposals/{card['id']}/authorise", json={"typed_amount": "0.5"})
    assert r.status_code == 403 and "spending limits" in r.json()["detail"]


def test_quotes_and_token_balances_are_read_only(api, monkeypatch):
    client, w3, eth = api
    replies = ask(client, monkeypatch, "how much usdc for 1 eth, and my dai balance",
                  {"0": {"fn_index": 14, "fn_name": "quote_swap", "arg_0": "ETH", "arg_1": "USDC", "arg_2": "1"},
                   "1": {"fn_index": 13, "fn_name": "read_token_balance", "arg_0": "$ACTIVE_WALLET", "arg_1": "DAI"}})
    texts = [r["text"] for r in replies]
    assert texts[0].startswith("1 ETH ≈ ") and " USDC (fee included" in texts[0]
    assert 'say "swap 1 ETH for USDC"' in texts[0]
    assert [r["title"] for r in replies] == ["Swap price", "Token balance"] and texts[1].endswith(" DAI")
    assert not server.store.all()


# ── token transfers ─────────────────────────────────────────────────────────
# A call to the token contract, checked against the recipient inside it.

FRIEND = "0x3C44CdDdB6a900fa2b585dd299e03d12FA4293BC"  # anvil account 2: receives the tokens


def send_plan(amount, token, to="<ADDR_1>"):
    return {"0": {"fn_index": 16, "fn_name": "prepare_token_transfer", "arg_0": "$ACTIVE_WALLET", "arg_1": to,
                  "arg_2": token, "arg_3": amount}}


def _usdc(client, w3, monkeypatch):
    """Some USDC to send (anvil's accounts start with ETH only)."""
    card = ask(client, monkeypatch, "swap 0.1 eth for usdc", swap_plan("0.1", "ETH", "USDC"))[0]
    assert sign(client, w3, card["id"], typed="0.1").json()["status"] == "confirmed"


def test_token_transfer_end_to_end(api, monkeypatch):
    client, w3, eth = api
    _usdc(client, w3, monkeypatch)
    before = eth.read_token_balance(FRIEND, "USDC")["balance"]
    [card] = ask(client, monkeypatch, f"send 25 usdc to {FRIEND}", send_plan("25", "usdc"))
    assert (card["kind"], card["amount"], card["asset"], card["to_address"]) == ("token_transfer", "25", "USDC", FRIEND)
    assert all(c["ok"] for c in card["checks"]), [c for c in card["checks"] if not c["ok"]]
    usdc = eth.chain_tokens().tokens["USDC"].address
    assert server.store.get(card["id"]).tx["to"] == usdc  # the tx goes to the token contract...

    review = client.get(f"/api/proposals/{card['id']}/review").json()
    assert review["all_match"], review["mismatches"]
    assert review["will_sign"]["to_address"] == FRIEND and review["will_sign"]["amount"] == "25"  # ...it pays FRIEND
    assert review["token"]["contract"] == usdc
    lines = client.get(f"/api/proposals/{card['id']}/explain").json()["explanation"]
    assert lines[0].startswith("Sends 25 USDC") and FRIEND[:6] in lines[0]

    assert sign(client, w3, card["id"], typed="24").status_code == 400  # typed amount is in USDC
    assert sign(client, w3, card["id"], typed="25").json()["status"] == "confirmed"
    from decimal import Decimal
    assert Decimal(eth.read_token_balance(FRIEND, "USDC")["balance"]) == Decimal(before) + 25
    history = client.get("/api/history").json()
    tx = next(t for s in history for t in s["transactions"] if t["id"] == card["id"])
    assert (tx["kind"], tx["asset"], tx["amount"]) == ("token_transfer", "USDC", "25") and tx["to"].endswith(FRIEND[-4:])


def test_eth_named_as_the_token_is_a_plain_transfer(api, monkeypatch):
    client, w3, eth = api
    [card] = ask(client, monkeypatch, f"send 0.01 eth to {FRIEND}", send_plan("0.01", "ETH"))
    assert card.get("kind", "transfer") == "transfer" and card["asset"] == "ETH" and card["amount"] == "0.01"
    review = client.get(f"/api/proposals/{card['id']}/review").json()
    assert review["all_match"], review["mismatches"]


def test_wallet_that_changes_the_token_recipient_is_caught(api, monkeypatch):
    client, w3, eth = api
    _usdc(client, w3, monkeypatch)
    [card] = ask(client, monkeypatch, f"send 5 usdc to {FRIEND}", send_plan("5", "USDC"))
    tx = client.post(f"/api/proposals/{card['id']}/authorise", json={"typed_amount": "5"}).json()["tx"]
    usdc = eth.chain_tokens().tokens["USDC"]
    to_other = eth._erc20(usdc).encode_abi("transfer", args=[OTHER, 5 * 10**usdc.decimals])
    r = client.post(f"/api/proposals/{card['id']}/result", json={"tx_hash": metamask(w3, tx, data=to_other)})
    assert r.status_code == 409 and "data" in r.json()["detail"]


def test_address_book_and_untrusted_recipient_checks_use_the_real_recipient(api, monkeypatch):
    """The tx is addressed to the token contract; the rules must look at the recipient inside it."""
    client, w3, eth = api
    _usdc(client, w3, monkeypatch)
    server.policy.shared = {**server.policy.shared, "only_address_book": True}
    [card] = ask(client, monkeypatch, f"send 5 usdc to {FRIEND}", send_plan("5", "USDC"))
    assert any(not c["ok"] and "only address-book recipients" in c["name"] for c in card["checks"])
    r = client.post(f"/api/proposals/{card['id']}/authorise", json={"typed_amount": "5"})
    assert r.status_code == 403

    server.policy.shared = {**server.policy.shared, "only_address_book": False}
    p = server.store.get(card["id"])
    p.recipient_source = "external:file:invoice.txt"
    usdc = eth.chain_tokens().tokens["USDC"].address
    wrong = client.post(f"/api/proposals/{card['id']}/authorise",
                        json={"typed_amount": "5", "recipient_suffix": usdc[-6:]})
    assert wrong.status_code == 403 and "recipient check failed" in wrong.json()["detail"]
    right = client.post(f"/api/proposals/{card['id']}/authorise",
                        json={"typed_amount": "5", "recipient_suffix": FRIEND[-6:]})
    assert right.status_code == 200, right.json()


def test_spending_limits_count_a_token_transfer_at_its_eth_value(api, monkeypatch):
    client, w3, eth = api
    _usdc(client, w3, monkeypatch)
    server.policy.limits = {"per_tx_max_eth": "0.001", "daily_max_eth": "1"}
    [card] = ask(client, monkeypatch, f"send 100 usdc to {FRIEND}", send_plan("100", "USDC"))  # ≈ 0.03 ETH
    assert any(not c["ok"] and "max per transaction" in c["name"] for c in card["checks"])
    r = client.post(f"/api/proposals/{card['id']}/authorise", json={"typed_amount": "100"})
    assert r.status_code == 403 and "spending limits" in r.json()["detail"]


def test_not_enough_tokens_is_said_plainly(api, monkeypatch):
    client, w3, eth = api
    [reply] = ask(client, monkeypatch, f"send 999999 dai to {FRIEND}", send_plan("999999", "DAI"))
    assert reply["type"] == "error" and "not enough DAI" in reply["text"]


def test_wallet_shows_each_listed_token_balance(api, monkeypatch):
    from app.tokens import from_units
    client, w3, eth = api
    card = ask(client, monkeypatch, "swap 0.1 eth for usdc", swap_plan("0.1", "ETH", "USDC"))[0]
    sign(client, w3, card["id"], typed="0.1")
    shown = client.get("/api/wallet").json()["token_balances"]
    table = eth.chain_tokens()
    assert shown == {s: from_units(eth._token_balance(ME, t), t.decimals, 4) for s, t in table.tokens.items()}
    assert float(shown["USDC"]) > 0
