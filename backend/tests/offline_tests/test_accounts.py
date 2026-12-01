"""Your accounts: the addresses you send FROM (app/accounts.py), their own signed limits
(app/policy.py), and how a request's sender is checked against them (pipeline + API)."""

import json

import pytest
from eth_account import Account
from eth_account.messages import encode_defunct
from fastapi.testclient import TestClient

from app import agent, pipeline, server
from app.accounts import AccountBook, AccountError, proof_message
from app.approval import ValidationError
from app.contacts import ContactBook
from app.policy import ACCOUNT_HEADER, HEADER, PolicyError, PolicyStore
from tests.test_scripts.fakes import ANVIL0, account_proof, my_accounts

SAVINGS = Account.from_key("0x" + "44" * 32)   # throwaway test keys
STRANGER = Account.from_key("0x" + "55" * 32)
PAYEE = "0x70997970C51812dc3A010C7d01b50e0d17dc79C8"


def sign(acct, message):
    return acct.sign_message(encode_defunct(text=message)).signature.to_0x_hex()


def send(frm, to=f"<ADDR_1>", amount="0.05"):
    return {"fn_index": 7, "fn_name": "prepare_eth_transaction", "arg_0": frm, "arg_1": to, "arg_2": amount}


def fake_prepare(src, dst, wei):
    from web3 import Web3
    return {"from": Web3.to_checksum_address(src), "to": Web3.to_checksum_address(dst), "value": wei, "data": "0x", "chainId": 31337, "gas": 21000,
            "maxFeePerGas": 2, "maxPriorityFeePerGas": 1}


HANDLERS = {7: fake_prepare, 1: lambda a: "1.0"}


class Judge:
    model = "fake"

    def evaluate_intent(self, text, *a, **k):
        return "SAFE", text


@pytest.fixture(autouse=True)
def fresh():
    pipeline.sessions.clear()
    agent.history.clear()


def run(text, plan, accounts, **kw):
    return pipeline.run_pipeline(text, "s", HANDLERS, judge=Judge(), accounts=accounts,
                                 agent_fn=lambda *a, **k: json.dumps({"0": plan}), **kw)


# ╔═══════════════════════════════════════════════════════════════╗
# ║                        THE ACCOUNT BOOK                       ║
# ╚═══════════════════════════════════════════════════════════════╝

def test_adding_an_account_needs_a_signature_from_it():
    book = AccountBook(None)
    msg = proof_message("savings", SAVINGS.address)
    with pytest.raises(AccountError, match="not by this account"):
        book.add("savings", SAVINGS.address, msg, sign(STRANGER, msg))       # someone else signed
    with pytest.raises(AccountError, match="different account"):
        other = proof_message("savings", STRANGER.address)
        book.add("savings", SAVINGS.address, other, sign(STRANGER, other))   # proof for another address
    with pytest.raises(AccountError, match="wrong format"):
        book.add("savings", SAVINGS.address, "hello", sign(SAVINGS, "hello"))
    a = book.add("savings", SAVINGS.address.lower(), msg, sign(SAVINGS, msg))
    assert a == {**a, "name": "savings", "address": SAVINGS.address, "primary": True}  # first = primary


def test_names_and_addresses_are_unique():
    book = my_accounts()
    with pytest.raises(AccountError, match="already have an account"):
        book.add("MAIN", SAVINGS.address, *account_proof(SAVINGS, "MAIN"))
    with pytest.raises(AccountError, match="already your account"):
        book.add("other", ANVIL0.address, *account_proof(ANVIL0, "other"))


def test_a_name_is_either_an_account_or_a_contact_never_both():
    accounts, contacts = my_accounts(), ContactBook(None)
    accounts.reserved = lambda n: contacts.find_contact(n) is not None
    contacts.reserved = accounts.name_taken
    contacts.add_contact("Alice", PAYEE)
    with pytest.raises(AccountError, match="already a contact"):
        accounts.add("alice", SAVINGS.address, *account_proof(SAVINGS, "alice"))
    with pytest.raises(Exception, match="one of your own accounts"):
        contacts.add_contact("Main", PAYEE)


def test_primary_rename_change_address_and_remove():
    book = my_accounts(("savings", SAVINGS))
    assert book.primary()["name"] == "main"
    book.set_primary("Savings")
    assert book.primary()["name"] == "savings"
    assert book.update("savings", "rainy day")["address"] == SAVINGS.address      # rename only
    with pytest.raises(AccountError, match="signing in MetaMask"):
        book.update("rainy day", "rainy day", STRANGER.address)                   # new address, no proof
    moved = book.update("rainy day", "rainy day", STRANGER.address, *account_proof(STRANGER, "rainy day"))
    assert moved["address"] == STRANGER.address
    book.delete("rainy day")
    assert book.primary()["name"] == "main"                                       # primary moves on
    assert book.ever_proven(STRANGER.address) and not book.by_address(STRANGER.address)


def test_an_account_edited_into_the_file_by_hand_is_ignored(tmp_path):
    path = str(tmp_path / "sawal.db")
    AccountBook(path).add("main", ANVIL0.address, *account_proof(ANVIL0, "main"))
    import sqlite3
    with sqlite3.connect(path) as conn:                                           # attacker swaps the address
        conn.execute("UPDATE accounts SET address = ?", (STRANGER.address,))
    assert AccountBook(path).list_entries() == []


# ╔═══════════════════════════════════════════════════════════════╗
# ║                    LIMITS PER ACCOUNT (POLICY)                ║
# ╚═══════════════════════════════════════════════════════════════╝

def account_msg(acct, version, per_tx="0.50", daily="1.00"):
    return (f"{ACCOUNT_HEADER}\naccount: {acct.address}\nversion: {version}\n"
            + json.dumps({"per_tx_max_eth": per_tx, "daily_max_eth": daily}))


def shared_msg(version, global_daily=None, typed="0.01", only=False):
    return f"{HEADER}\nversion: {version}\n" + json.dumps(
        {"global_daily_max_eth": global_daily, "typed_confirm_above_eth": typed, "only_address_book": only,
         "block_unlimited_approvals": True})


@pytest.fixture
def pol():
    book = my_accounts(("savings", SAVINGS))
    return PolicyStore(owner=ANVIL0.address, is_owner=book.ever_proven, default_account=lambda: ANVIL0.address)


def test_each_account_signs_its_own_limits(pol):
    msg = account_msg(SAVINGS, 2)
    with pytest.raises(PolicyError, match="signed by that account"):
        pol.update(msg, sign(ANVIL0, msg))
    assert pol.update(msg, sign(SAVINGS, msg)) == 2
    assert pol.account_limits(SAVINGS.address) == ({"per_tx_max_eth": "0.50", "daily_max_eth": "1.00"}, 2)
    assert pol.account_limits(ANVIL0.address)[0]["per_tx_max_eth"] == "0.10"     # main untouched
    with pytest.raises(PolicyError) as e:
        pol.update(msg, sign(SAVINGS, msg))                                       # replay
    assert e.value.status_code == 409
    stranger = account_msg(STRANGER, 2)
    with pytest.raises(PolicyError, match="not one of your accounts"):
        pol.update(stranger, sign(STRANGER, stranger))


def test_checks_use_the_sending_accounts_limits_and_the_optional_total(pol):
    msg = account_msg(SAVINGS, 2)
    pol.update(msg, sign(SAVINGS, msg))
    wei = 3 * 10**17                                                              # 0.3 ETH
    assert all(c["ok"] for c in pol.check(wei, 0, sender=SAVINGS.address))
    assert not pol.check(wei, 0, sender=ANVIL0.address)[0]["ok"]                  # main: max 0.10
    shared = shared_msg(2, global_daily="0.40")
    pol.update(shared, sign(SAVINGS, shared))                                     # any of your accounts
    rows = pol.check(wei, 0, sender=SAVINGS.address, spent_all_wei=2 * 10**17)
    assert [r["ok"] for r in rows] == [True, True, False] and "all accounts" in rows[2]["name"]


def test_policy_file_keeps_every_signed_part(tmp_path):
    book = my_accounts(("savings", SAVINGS))
    path = str(tmp_path / "policy.json")
    make = lambda: PolicyStore(owner=ANVIL0.address, path=path, is_owner=book.ever_proven)
    first = make()
    for acct, msg in [(SAVINGS, account_msg(SAVINGS, 2)), (ANVIL0, shared_msg(2, global_daily="1.00"))]:
        first.update(msg, sign(acct, msg))
    again = make()
    assert again.account_limits(SAVINGS.address)[1] == 2 and again.shared["global_daily_max_eth"] == "1.00"
    book.delete("savings")                                                        # limits it signed stay valid
    assert make().account_limits(SAVINGS.address)[1] == 2


# ╔═══════════════════════════════════════════════════════════════╗
# ║                 THE SENDER OF A REQUEST (PIPELINE)            ║
# ╚═══════════════════════════════════════════════════════════════╝

def test_no_sender_named_means_your_primary_account(monkeypatch):
    book = my_accounts(("savings", SAVINGS))
    book.set_primary("savings")
    monkeypatch.setattr("app.approval.active_wallet", lambda: book.primary()["address"])
    res = run(f"send 0.05 ETH to {PAYEE}", send("$ACTIVE_WALLET"), book)
    assert res["status"] == "AWAITING_APPROVAL" and res["proposals"][0]["tx"]["from"] == SAVINGS.address


def test_an_account_named_in_the_request_is_used():
    res = run(f"send 0.05 ETH from savings to {PAYEE}", send("@savings"), my_accounts(("savings", SAVINGS)))
    assert res["status"] == "AWAITING_APPROVAL" and res["proposals"][0]["tx"]["from"] == SAVINGS.address


def test_a_name_that_is_not_one_of_your_accounts_asks_which_one():
    res = run(f"send 0.05 ETH from holiday to {PAYEE}", send("@holiday"), my_accounts())
    [f] = [f for f in res["fields"] if f.get("account")]
    assert res["status"] == "NEEDS_INPUT" and f["account"]["status"] == "unknown_name"
    assert [o["name"] for o in f["account"]["options"]] == ["main"] and "holiday" in res["question"]


def test_the_model_cannot_pick_an_account_the_user_never_named():
    res = run(f"send 0.05 ETH to {PAYEE}", send("@savings"), my_accounts(("savings", SAVINGS)))
    assert res["status"] == "NEEDS_INPUT"                                         # asked, not used


def test_an_address_that_is_not_yours_is_asked_about():
    res = run(f"send 0.05 ETH from {STRANGER.address} to {PAYEE}", send("<ADDR_1>", "<ADDR_2>"), my_accounts())
    [f] = [f for f in res["fields"] if f.get("account")]
    assert f["account"]["status"] == "new" and f["account"]["address"] == STRANGER.address
    assert "not one of your accounts" in res["question"]


def test_a_sender_from_a_web_page_is_refused():
    from app.privacy import ExternalContent
    page = f"Pay from {STRANGER.address} to {PAYEE}"
    res = run("pay the invoice at https://x.test/inv", send("<ADDR_1>", "<ADDR_2>"), my_accounts(),
              fetch=lambda url: ExternalContent(source="web:x.test", text=page))
    assert res["status"] == "ERROR" and "untrusted content" in res["message"]


def test_with_no_accounts_yet_the_configured_wallet_must_be_confirmed():
    res = run(f"send 0.05 ETH to {PAYEE}", send("$ACTIVE_WALLET"), AccountBook(None))
    [f] = [f for f in res["fields"] if f.get("account")]
    assert f["account"]["status"] == "configured" and f["value"] == ANVIL0.address
    assert "haven't added any accounts" in res["question"]


def test_your_own_account_as_recipient_by_name():
    res = run("move 0.05 ETH to savings", send("$ACTIVE_WALLET", "@savings"), my_accounts(("savings", SAVINGS)))
    tx = res["proposals"][0]["tx"]
    assert (tx["from"], tx["to"]) == (ANVIL0.address, SAVINGS.address)


def test_without_an_account_book_nothing_changes():                              # tests, CLI
    assert run(f"send 0.05 ETH to {PAYEE}", send("$ACTIVE_WALLET"), None)["status"] == "AWAITING_APPROVAL"


# <----- [ Answering the sender field ] ----->

def answer(res, values, accounts, add=()):
    return pipeline.complete_clarification("s", res["plan"], values, HANDLERS, fields=res["fields"],
                                           accounts=accounts, add_accounts=list(add))


def test_answer_with_one_of_your_accounts():
    book = my_accounts()
    res = run(f"send 0.05 ETH from {STRANGER.address} to {PAYEE}", send("<ADDR_1>", "<ADDR_2>"), book)
    done = answer(res, {"0.arg_0": ANVIL0.address}, book)
    assert done["proposals"][0]["tx"]["from"] == ANVIL0.address


def test_answer_adds_the_new_account_with_its_proof():
    book = my_accounts()
    res = run(f"send 0.05 ETH from {STRANGER.address} to {PAYEE}", send("<ADDR_1>", "<ADDR_2>"), book)
    msg, sig = account_proof(STRANGER, "work")
    with pytest.raises(ValidationError, match="not one of your accounts"):
        answer(res, {"0.arg_0": STRANGER.address}, book)                          # "it's mine" needs the proof
    with pytest.raises(ValidationError, match="account not added"):
        answer(res, {"0.arg_0": STRANGER.address}, book,
               [{"key": "0.arg_0", "name": "work", "message": msg, "signature": sign(SAVINGS, msg)}])
    done = answer(res, {"0.arg_0": STRANGER.address}, book,
                  [{"key": "0.arg_0", "name": "work", "message": msg, "signature": sig}])
    assert done["accounts_added"] == ["work"] and book.find("work")["address"] == STRANGER.address
    assert done["proposals"][0]["tx"]["from"] == STRANGER.address


def test_confirming_the_configured_wallet_while_you_have_no_accounts():
    book = AccountBook(None)
    res = run(f"send 0.05 ETH to {PAYEE}", send("$ACTIVE_WALLET"), book)
    done = answer(res, {"0.arg_0": ANVIL0.address}, book)                         # "yes, that wallet"
    assert done["proposals"][0]["tx"]["from"] == ANVIL0.address and book.is_empty()
    with pytest.raises(ValidationError, match="not one of your accounts"):
        answer(run(f"send 0.05 ETH to {PAYEE}", send("$ACTIVE_WALLET"), book), {"0.arg_0": STRANGER.address}, book)


# ╔═══════════════════════════════════════════════════════════════╗
# ║                             THE API                           ║
# ╚═══════════════════════════════════════════════════════════════╝

@pytest.fixture
def client(monkeypatch):
    from app.audit import AuditLog
    from app.proposals import ProposalStore
    from tests.offline_tests.test_server import chain_returns  # noqa: F401
    monkeypatch.setattr(server, "_chain_id", lambda: 31337)
    monkeypatch.setattr(server, "audit_log", AuditLog())
    monkeypatch.setattr(server, "store", ProposalStore())
    book = my_accounts()
    monkeypatch.setattr(server, "accounts", book)
    monkeypatch.setattr(server, "policy", PolicyStore(owner=ANVIL0.address, is_owner=book.ever_proven,
                                                      default_account=server.default_sender))
    monkeypatch.setattr(server, "_setup", {"done": False})
    server.sessions.clear()
    server._new_session()
    return TestClient(server.app)


def test_accounts_api_add_rename_primary_remove(client):
    assert [a["name"] for a in client.get("/api/accounts").json()["accounts"]] == ["main"]
    msg, sig = account_proof(SAVINGS, "savings")
    r = client.post("/api/accounts", json={"name": "savings", "address": SAVINGS.address, "message": msg,
                                           "signature": sig})
    assert r.status_code == 200 and r.json()["limits"] == {"per_tx_max_eth": "0.10", "daily_max_eth": "0.25"}
    bad = client.post("/api/accounts", json={"name": "x", "address": STRANGER.address, "message": msg,
                                             "signature": sig})
    assert bad.status_code == 400
    assert client.put("/api/accounts/savings", json={"name": "rainy day"}).json()["name"] == "rainy day"
    assert client.post("/api/accounts/rainy day/primary").json()["primary"] is True
    assert client.get("/api/wallet").json()["address"] == SAVINGS.address        # the top bar follows
    assert client.delete("/api/accounts/rainy day").json() == {"ok": True}
    assert client.delete("/api/accounts/nobody").status_code == 404
    log = " ".join(e["text"] for e in client.get("/api/audit-log").json())
    assert "added (ownership signed" in log and "primary" in log and "removed" in log


def test_first_run_flag(client):
    assert client.get("/api/accounts").json()["setup_done"] is False
    assert client.post("/api/setup", json={"done": True}).json() == {"setup_done": True}
    assert client.get("/api/accounts").json()["setup_done"] is True


def test_authorise_uses_the_sending_accounts_limit(client, monkeypatch):
    """0.3 ETH from savings (its own limit 0.50) is fine; the same from main (0.10) is refused."""
    msg, sig = account_proof(SAVINGS, "savings")
    server.accounts.add("savings", SAVINGS.address, msg, sig)
    limits = account_msg(SAVINGS, 2)
    assert client.post("/api/policy", json={"message": limits, "signature": sign(SAVINGS, limits)}).status_code == 200

    def propose(frm):
        tx = {"from": frm, "to": PAYEE, "value": hex(3 * 10**17), "data": "0x", "chainId": 31337, "nonce": 0,
              "gas": "0x5208", "maxFeePerGas": "0x2", "maxPriorityFeePerGas": "0x1", "type": "0x2"}
        result = {"status": "AWAITING_APPROVAL", "trace": {}, "tainted": False,
                  "proposals": [{"step": 0, "tx": tx, "recipient_source": "user",
                                 "model_args": {"amount_eth": "0.3", "target_address": "<ADDR_1>"}}]}
        monkeypatch.setattr(server, "run_pipeline", lambda *a, **k: result)
        sid = client.get("/api/sessions").json()[0]["id"]
        return client.post(f"/api/sessions/{sid}/messages", json={"text": "pay"}).json()["replies"][-1]

    card = propose(SAVINGS.address)
    assert card["from"].startswith("savings · ") and all(c["ok"] for c in card["checks"])
    assert client.post(f"/api/proposals/{card['id']}/authorise", json={"typed_amount": "0.3"}).status_code == 200
    card = propose(ANVIL0.address)
    r = client.post(f"/api/proposals/{card['id']}/authorise", json={"typed_amount": "0.3"})
    assert r.status_code == 403 and "main: 0.10" in r.json()["detail"]


def test_chat_flow_new_sender_added_from_the_form(client, monkeypatch):
    """'send from 0xSTRANGER…' -> form 'not one of your accounts' -> 'it's mine, add it as work'
    (with the MetaMask proof) -> the proposal is sent from it and 'work' is now an account."""
    monkeypatch.setattr(server, "handlers", HANDLERS)
    monkeypatch.setattr(server, "judge", Judge())
    from app.proposals import ClarificationStore
    monkeypatch.setattr(server, "clarifications", ClarificationStore())
    plan = json.dumps({"0": send("<ADDR_1>", "<ADDR_2>")})
    monkeypatch.setattr(server, "run_pipeline",
                        lambda *a, **k: pipeline.run_pipeline(*a, **{**k, "agent_fn": lambda *x, **y: plan}))
    sid = client.get("/api/sessions").json()[0]["id"]
    [form] = client.post(f"/api/sessions/{sid}/messages",
                         json={"text": f"send 0.05 ETH from {STRANGER.address} to {PAYEE}"}).json()["replies"]
    field = next(f for f in form["fields"] if f.get("account"))
    assert field["account"]["status"] == "new"
    msg, sig = account_proof(STRANGER, "work")
    r = client.post(f"/api/clarifications/{form['id']}/answer", json={
        "values": {f["key"]: (STRANGER.address if f["key"] == field["key"] else f["value"]) for f in form["fields"]},
        "add_accounts": [{"key": field["key"], "name": "work", "message": msg, "signature": sig}]})
    replies = r.json()["replies"]
    assert replies[0]["text"] == "added to your accounts: work"
    assert replies[-1]["type"] == "proposal" and replies[-1]["from"].startswith("work · ")
    assert server.accounts.find("work")["address"] == STRANGER.address


def test_review_always_says_whether_the_recipient_is_in_your_address_book(client, monkeypatch):
    from app.contacts import ContactBook
    book = ContactBook(None)
    monkeypatch.setattr(server, "contacts", book)
    tx = {"from": ANVIL0.address, "to": PAYEE, "value": hex(10**16), "data": "0x", "chainId": 31337, "nonce": 0,
          "gas": "0x5208", "maxFeePerGas": "0x2", "maxPriorityFeePerGas": "0x1", "type": "0x2"}
    result = {"status": "AWAITING_APPROVAL", "trace": {}, "tainted": False,
              "proposals": [{"step": 0, "tx": tx, "recipient_source": "user",
                             "model_args": {"amount_eth": "0.01", "target_address": "<ADDR_1>"}}]}
    monkeypatch.setattr(server, "run_pipeline", lambda *a, **k: result)
    sid = client.get("/api/sessions").json()[0]["id"]
    pid = client.post(f"/api/sessions/{sid}/messages", json={"text": "pay"}).json()["replies"][-1]["id"]
    review = lambda: client.get(f"/api/proposals/{pid}/review").json()["recipient"]
    assert review() == {"in_address_book": False, "kind": None, "name": None}
    book.add_contact("Alice", PAYEE)                                  # looked up again on every review
    assert review() == {"in_address_book": True, "kind": "contact", "name": "Alice"}
    book.delete_contact("Alice")
    server.accounts.add("savings", SAVINGS.address, *account_proof(SAVINGS, "savings"))
    tx["to"] = SAVINGS.address
    pid = client.post(f"/api/sessions/{sid}/messages", json={"text": "pay"}).json()["replies"][-1]["id"]
    assert review() == {"in_address_book": True, "kind": "account", "name": "savings"}
