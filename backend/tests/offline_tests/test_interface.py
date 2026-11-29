"""EthInterface (app/interface.py): the only code that talks to the node. Reads and UNSIGNED
transactions only, run against FakeChain (no anvil needed)."""

import pytest

from app.interface import EthInterface
from tests.test_scripts.fakes import ALLOWED_NODE_CALLS, FakeChain

ME = "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"
TO = "0x70997970C51812dc3A010C7d01b50e0d17dc79C8"


@pytest.fixture
def chain():
    return FakeChain()


@pytest.fixture
def eth(chain):
    return EthInterface(chain)


# ╔═══════════════════════════════════════════════════════════════╗
# ║                     UNSIGNED TRANSACTIONS                     ║
# ╚═══════════════════════════════════════════════════════════════╝

def test_prepare_builds_an_unsigned_eip1559_transfer(eth, chain):
    tx = eth.prepare_eth_transaction(ME.lower(), TO.lower(), 10**17)
    assert tx["from"] == ME and tx["to"] == TO                     # checksummed
    assert tx["value"] == 10**17 and tx["data"] == "0x" and tx["chainId"] == 31337
    assert tx["gas"] == 21000
    assert tx["maxPriorityFeePerGas"] == 10**9
    assert tx["maxFeePerGas"] == 2 * 10**9 + 10**9                  # 2 x base fee + tip
    assert "nonce" not in tx                                        # the wallet assigns it
    assert not chain.forbidden_calls()


@pytest.mark.parametrize("value", [0, -1, 1.5, "100", True, None])
def test_prepare_rejects_anything_but_a_positive_int_wei(eth, value):
    with pytest.raises(ValueError):
        eth.prepare_eth_transaction(ME, TO, value)


@pytest.mark.parametrize("bad", ["0x1234", "vitalik.eth", "", "0x" + "g" * 40])
def test_prepare_rejects_invalid_addresses(eth, bad):
    with pytest.raises(ValueError):
        eth.prepare_eth_transaction(ME, bad, 1)


def test_wallet_request_hex_encodes_quantities_only(eth):
    req = EthInterface.to_wallet_request(eth.prepare_eth_transaction(ME, TO, 10**17))
    assert req["value"] == hex(10**17) and req["gas"] == hex(21000)
    assert req["maxFeePerGas"] == hex(3 * 10**9) and req["maxPriorityFeePerGas"] == hex(10**9)
    assert req["to"] == TO and req["data"] == "0x" and req["chainId"] == 31337   # left as they were


# ╔═══════════════════════════════════════════════════════════════╗
# ║                             READS                             ║
# ╚═══════════════════════════════════════════════════════════════╝

def test_balance_in_wei_and_plain_eth_string(eth, chain):
    chain.balances[ME.lower()] = 100                                # 100 wei
    assert eth.read_balance_wei(ME) == 100
    assert eth.read_balance_eth(ME) == "0.0000000000000001"         # no "1E-16"
    chain.balances[ME.lower()] = 15 * 10**17
    assert eth.read_balance_eth(ME) == "1.5"


def test_gas_price_and_fee_estimates(eth):
    assert eth.read_gas_price_wei() == 2 * 10**9
    assert eth.read_gas_price_gwei() == "2"
    tx = eth.prepare_eth_transaction(ME, TO, 1)
    assert eth.estimate_gas(tx) == 21000
    assert eth.estimate_transaction_fee_wei(tx) == 21000 * 2 * 10**9
    assert eth.estimate_transaction_fee_eth(tx) == "0.000042"


def test_transaction_status_pending_success_failed(eth, chain):
    assert eth.read_transaction_status("0x" + "ab" * 32) == "PENDING"     # unknown / not mined
    ok = chain.mine({"from": ME, "to": TO, "value": hex(1), "chainId": 31337})
    bad = chain.mine({"from": ME, "to": TO, "value": hex(2), "chainId": 31337}, status=0)
    assert eth.read_transaction_status(ok) == "SUCCESS"
    assert eth.read_transaction_status(bad) == "FAILED"


def test_transaction_details_found_and_not_found(eth, chain):
    assert eth.read_transaction_details("0x" + "cd" * 32) == {"hash": "0x" + "cd" * 32, "found": False}
    h = chain.mine({"from": ME, "to": TO, "value": hex(5), "chainId": 31337})
    details = eth.read_transaction_details(h)
    assert details["found"] is True and details["value"] == 5 and details["to"] == TO
    assert details["input"] == "0x"                                 # bytes are hex-encoded


def test_only_read_and_estimate_calls_reach_the_node(eth, chain):
    eth.read_balance_eth(ME)
    eth.read_gas_price_gwei()
    eth.prepare_eth_transaction(ME, TO, 1)
    eth.read_transaction_status("0x" + "ab" * 32)
    assert set(chain.calls) <= ALLOWED_NODE_CALLS


def test_interface_has_no_way_to_sign_or_send():
    names = [n for n in dir(EthInterface) if not n.startswith("_")]
    assert not [n for n in names if "sign" in n or n.startswith("send")]
