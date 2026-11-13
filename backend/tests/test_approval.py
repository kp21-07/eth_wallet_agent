import json

import pytest

from app.approval import (
    ValidationError, canonicalise_txs, is_clarification, parse_eth_amount, parse_transactions, process_txs,
)
from app.config import Config

ADDR = "0x70997970c51812dc3a010c7d01b50e0d17dc79c8"
TXH = "0x" + "ab" * 32


def plan(*steps):
    return json.dumps({str(i): s for i, s in enumerate(steps)})


def send(to=ADDR, amount="0.1", src="$ACTIVE_WALLET"):
    return {"fn_index": 7, "fn_name": "prepare_eth_transaction", "arg_0": src, "arg_1": to, "arg_2": amount}


def test_send_is_parsed_and_canonicalised_to_wei():
    txs = canonicalise_txs(parse_transactions(plan(send())))
    assert txs[0].args == [Config.active_wallet.lower(), ADDR, 10**17]


def test_clarification_index_10_is_accepted():
    txs = parse_transactions(plan({"fn_index": 10, "fn_name": "request_clarification", "arg_0": "Which asset?"}))
    assert is_clarification(txs)


def test_status_lookup_is_not_treated_as_clarification():
    # Old bug: index 9 (read_transaction_status) was treated as clarification.
    txs = parse_transactions(plan(
        {"fn_index": 9, "fn_name": "read_transaction_status", "arg_0": TXH},
        {"fn_index": 1, "fn_name": "read_balance_eth", "arg_0": "$ACTIVE_WALLET"},
    ))
    assert len(txs) == 2 and not is_clarification(txs)


@pytest.mark.parametrize("raw", [
    '{"0": {"fn_index": 3, "fn_name": "read_gas_price_gwei"}, "0": {"fn_index": 2, "fn_name": "read_gas_price_wei"}}',
    '{"0": {"fn_index": NaN, "fn_name": "x"}}',
    '[]',
    '{}',
    '{"1": {"fn_index": 3, "fn_name": "read_gas_price_gwei"}}',
    plan({"fn_index": 3, "fn_name": "read_gas_price_wei"}),                       # name mismatch
    plan({"fn_index": 3, "fn_name": "read_gas_price_gwei", "arg_0": "x"}),         # extra field
    plan({"fn_index": True, "fn_name": "read_gas_price_gwei"}),                    # bool index
    plan({"fn_index": 99, "fn_name": "x"}),
    plan({**send(), "arg_2": 0.1}),                                                # float amount
    plan(send(), {"fn_index": 10, "fn_name": "request_clarification", "arg_0": "?"}),
    plan({"fn_index": 4, "fn_name": "estimate_gas", "arg_0": "$OUT_0"}),           # self/forward ref
    plan({"fn_index": 3, "fn_name": "read_gas_price_gwei"},
         {"fn_index": 4, "fn_name": "estimate_gas", "arg_0": "$OUT_0"}),           # ref to non-PREPARE
    plan({"fn_index": 1, "fn_name": "read_balance_eth", "arg_0": "$ACTIVE_WALLET"},
         send(amount="$OUT_0")),                                                   # amount from output
    plan(send(to="")),
    plan(*[{"fn_index": 3, "fn_name": "read_gas_price_gwei"}] * 20),               # too many steps
    "not json",
])
def test_malformed_plans_rejected(raw):
    with pytest.raises(ValidationError):
        parse_transactions(raw)


@pytest.mark.parametrize("step", [
    send(to="$ACTIVE_WALLET"),
    send(to="0x" + "0" * 40),
    send(to="0x71C...89A"),
    send(to="0x70997970C51812dc3A010C7d01b50e0d17dc79C9"),   # bad EIP-55 checksum
    send(amount="-1"), send(amount="0"), send(amount="1e3"), send(amount="0.5 ETH"),
    send(amount="0." + "1" * 19),
    {"fn_index": 9, "fn_name": "read_transaction_status", "arg_0": "0x1234"},
])
def test_bad_arguments_rejected(step):
    with pytest.raises(ValidationError):
        canonicalise_txs(parse_transactions(plan(step)))


def test_eth_amount_is_exact():
    assert parse_eth_amount("0.000000000000000001") == 1
    assert parse_eth_amount("1.5") == 1_500_000_000_000_000_000


def test_process_resolves_out_reference_to_prepared_tx():
    txs = canonicalise_txs(parse_transactions(plan(
        send(), {"fn_index": 4, "fn_name": "estimate_gas", "arg_0": "$OUT_0"})))
    built = {"to": ADDR}
    handlers = {7: lambda s, t, v: built, 4: lambda tx: 21000 if tx is built else -1}
    assert process_txs(txs, handlers) == [built, 21000]
