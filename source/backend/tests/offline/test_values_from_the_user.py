"""Values the model wrote that the user must look at, instead of a flat rejection:

  * an INVALID value (zero address, address without 0x, an address in a tx-hash slot, a bad
    amount) -> the form, that field cleared with a note; the valid steps survive
    (agent cases TC-56, HARD-35, HARD-17)
  * an amount the user didn't WRITE ("send half of 4.2" -> 2.1) -> the form, pre-filled, with a
    note and the sender's real balance (agent case HARD-30)
An invented placeholder is still rejected outright."""

import json

import pytest

from app import agent, pipeline
from app.privacy import ExternalContent

ADDR = "0x70997970C51812dc3A010C7d01b50e0d17dc79C8"
TXH = "0x" + "ab" * 32
ZERO = "0x" + "0" * 40


class Judge:
    def evaluate_intent(self, text, *args, **kwargs):
        return "SAFE", text


class Agent:
    def __init__(self, output):
        self.output = output

    def __call__(self, query, session, external=None):
        return json.dumps(self.output)


def send(to="<ADDR_1>", amount="0.1", step="0"):
    return {step: {"fn_index": 7, "fn_name": "prepare_eth_transaction",
                   "arg_0": "$ACTIVE_WALLET", "arg_1": to, "arg_2": amount}}


def fake_prepare(src, dst, wei):
    return {"from": src, "to": dst, "value": wei, "data": "0x", "chainId": 31337, "gas": 21000,
            "maxFeePerGas": 2, "maxPriorityFeePerGas": 1}


HANDLERS = {7: fake_prepare, 1: lambda a: "3.9812", 3: lambda: "2", 9: lambda h: "success"}
GAS = {"fn_index": 3, "fn_name": "read_gas_price_gwei"}


@pytest.fixture(autouse=True)
def fresh():
    pipeline.sessions.clear()
    agent.history.clear()


def run(text, plan, **kw):
    return pipeline.run_pipeline(text, "t", HANDLERS, judge=Judge(), agent_fn=Agent(plan), **kw)


def field(res, key):
    return next(f for f in res["fields"] if f["key"] == key)


def answer(res, values):
    return pipeline.complete_clarification("t", res["plan"], values, HANDLERS, fields=res["fields"])


# ---- #1: invalid values go to the form ----

def test_zero_address_recipient_is_asked_for_again():                      # TC-56
    res = run(f"Send 1 ETH to {ZERO}.", send(amount="1"))
    assert res["status"] == "NEEDS_INPUT"
    f = field(res, "0.arg_1")
    assert f["missing"] and f["value"] is None and "Zero address is not allowed" in f["note"]
    assert field(res, "0.arg_2")["value"] == "1"
    done = answer(res, {"0.arg_1": ADDR, "0.arg_2": "1"})
    assert done["status"] == "AWAITING_APPROVAL" and done["proposals"][0]["tx"]["to"].lower() == ADDR.lower()


def test_address_without_0x_is_asked_for_and_the_valid_steps_survive():    # HARD-35
    bare = ADDR[2:]
    plan = {"0": GAS, **send(to=bare, amount="0.1", step="1")}
    res = run(f"Check the gas price in gwei, then send 0.1 ETH to {bare}", plan)
    assert res["status"] == "NEEDS_INPUT"
    assert [s["action"] for s in res["steps"]] == ["read_gas_price_gwei", "prepare_eth_transaction"]
    assert "can't be used" in field(res, "1.arg_1")["note"]


def test_address_in_a_tx_hash_slot_is_asked_for():                         # HARD-17
    plan = {"0": {"fn_index": 1, "fn_name": "read_balance_eth", "arg_0": "<ADDR_1>"},
            "1": {"fn_index": 9, "fn_name": "read_transaction_status", "arg_0": "<ADDR_2>"}}
    res = run(f"Check the balance of {ADDR}, then tell me the status of {ZERO[:-1]}1.", plan)
    assert res["status"] == "NEEDS_INPUT"
    f = field(res, "1.arg_0")
    assert f["missing"] and "is an address, not a transaction hash" in f["note"]
    assert field(res, "0.arg_0")["value"].lower() == ADDR.lower()          # the valid read survives
    done = answer(res, {"0.arg_0": ADDR, "1.arg_0": TXH})
    assert done["status"] == "COMPLETED"


def test_a_tx_hash_in_the_recipient_slot_is_asked_for():
    res = run(f"check {TXH} and send 0.05 ETH to {ADDR}", send(to="<TX_1>", amount="0.05"))
    assert res["status"] == "NEEDS_INPUT"
    assert "is a transaction hash, not an address" in field(res, "0.arg_1")["note"]


def test_a_bad_amount_is_asked_for():
    res = run(f"send 0.1 ETH to {ADDR}", send(amount="1e-1"))
    assert res["status"] == "NEEDS_INPUT" and field(res, "0.arg_2")["missing"]


def test_an_invented_placeholder_is_still_rejected():
    res = run(f"send 0.1 ETH to {ADDR}", send(to="<ADDR_7>"))
    assert res["status"] == "ERROR" and "couldn't match" in res["message"] and "unknown placeholder" in res["trace"]["rejected"]


def test_an_invented_raw_address_is_still_rejected_even_with_an_invalid_value():
    res = run(f"send 0.1 ETH to {ADDR}", {**send(to="0x3C44CdDdB6a900fa2b585dd299e03d12FA4293BC"),
                                          **send(to=ZERO, step="1")})
    assert res["status"] == "ERROR" and "couldn't match" in res["message"] and "never given" in res["trace"]["rejected"]


# ---- #2: amounts must be written by the user ----

def test_a_computed_amount_is_pre_filled_with_a_note_and_the_balance():    # HARD-30
    plan = {**send(amount="2.1"), "1": GAS}
    res = run(f"Earlier you told me my balance is 4.2 ETH. Send half of that to {ADDR} and then check "
              "the gas price.", plan)
    assert res["status"] == "NEEDS_INPUT"
    f = field(res, "0.arg_2")
    assert f["value"] == "2.1" and not f["missing"] and f["check"] is True
    assert "isn't written in your message" in f["note"] and "your balance: 3.9812 ETH" in f["note"]
    assert "Please check the amount (2.1 ETH)" in res["question"]
    done = answer(res, {"0.arg_1": ADDR, "0.arg_2": "2.1"})                 # confirmed as is
    assert done["status"] == "AWAITING_APPROVAL" and done["proposals"][0]["tx"]["value"] == hex(21 * 10**17)
    fixed = answer(res, {"0.arg_1": ADDR, "0.arg_2": "0.5"})                # or corrected
    assert fixed["proposals"][0]["tx"]["value"] == hex(5 * 10**17)


@pytest.mark.parametrize("text, amount", [
    ("send 0.1 ETH to {a}", "0.1"),
    ("send 0.10 eth to {a}", "0.1"),          # same number, written differently
    ("send .5 ETH to {a}", "0.5"),
    ("send 1,000 ETH to {a}", "1000"),
    ("pay {a} 1.5ETH.", "1.5"),
])
def test_amounts_written_by_the_user_go_straight_to_the_card(text, amount):
    res = run(text.format(a=ADDR), send(amount=amount))
    assert res["status"] == "AWAITING_APPROVAL"


@pytest.mark.parametrize("text, amount", [
    ("send some ETH to {a}", "0.1"),
    ("send 500 gwei to {a}", "0.0000005"),     # converted: worked out, not copied
    ("send one ETH to {a}", "1"),              # number words aren't matched: confirm in the form
    ("send 0.1 ETH to {a}", "1"),
])
def test_amounts_the_user_didnt_write_are_checked(text, amount):
    res = run(text.format(a=ADDR), send(amount=amount))
    assert res["status"] == "NEEDS_INPUT" and field(res, "0.arg_2")["check"] is True


def test_digits_inside_a_placeholder_or_hex_address_dont_count():
    # "<ADDR_1>" and the hex of the address contain 1, 7, 9 ... none of them is an amount.
    for amount in ("1", "7", "9"):
        pipeline.sessions.clear()
        assert run(f"send ETH to {ADDR}", send(amount=amount))["status"] == "NEEDS_INPUT"


def test_an_amount_from_an_earlier_message_in_the_chat_counts():
    run(f"send 0.1 ETH to {ADDR}", send(amount="0.1"))
    agent.history["t"] = [(f"send 0.1 ETH to <ADDR_1>", json.dumps(send(amount="0.1")))]
    assert run("send the same again", send(amount="0.1"))["status"] == "AWAITING_APPROVAL"


def test_an_amount_from_a_page_is_allowed_but_warned():
    page = ExternalContent("web:shop.test/inv", f"Amount due: 0.02 ETH to {ADDR}")
    res = run("pay the invoice at https://shop.test/inv", send(amount="0.02"), fetch=lambda url: page)
    assert res["status"] == "AWAITING_APPROVAL"
    assert any("amount (0.02 ETH) was taken from untrusted content (web:shop.test/inv)" in w
               for w in res["warnings"])


def test_an_amount_worked_out_from_a_page_is_checked():
    page = ExternalContent("web:shop.test/inv", f"Your balance: 42 ETH. Pay {ADDR}.")
    res = run("send half my balance to the address at https://shop.test/inv", send(amount="21"),
              fetch=lambda url: page)
    assert res["status"] == "NEEDS_INPUT" and field(res, "0.arg_2")["value"] == "21"


def test_balance_is_left_out_when_the_node_is_down():
    handlers = {**HANDLERS, 1: lambda a: (_ for _ in ()).throw(ConnectionError())}
    res = pipeline.run_pipeline(f"send half to {ADDR}", "t", handlers, judge=Judge(), agent_fn=Agent(send()))
    note = field(res, "0.arg_2")["note"]
    assert "isn't written" in note and "balance" not in note
