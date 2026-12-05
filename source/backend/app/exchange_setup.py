"""Puts the test exchange and its tokens on the local anvil chain.

    make deploy-exchange              (or automatically: make app)
    uv run python -m app.exchange_setup

Deploys the compiled contracts in app/chains/test_exchange_build.json (source: backend/contracts)
from a fixed deployer address that anvil lets us use without a key (anvil_impersonateAccount),
so they land at the same addresses on every fresh chain: the ones in app/chains/31337.json.
Then seeds one token/ETH pool per token. Run again on a chain that already has them: it only
checks. Only ever runs on anvil (chain 31337): the anvil_* methods exist nowhere else.
"""

from __future__ import annotations

import json
import os
import sys

from web3 import HTTPProvider, Web3

from . import tokens

ANVIL_CHAIN_ID = 31337
BUILD = os.path.join(tokens.CHAINS_DIR, "test_exchange_build.json")
# Each pool starts at 1 ETH = 3000 tokens, deep enough that test-sized swaps barely move the price.
POOL_ETH = 1000
PRICE = 3000                 # tokens per ETH
SUPPLY_TOKENS = 10_000_000   # minted to the deployer; what isn't pooled stays with it


class SetupError(Exception):
    """Setting up the exchange failed: the message says what, `fix` what to do."""

    def __init__(self, message: str, fix: str | None = None):
        super().__init__(message)
        self.fix = fix


def _build() -> dict:
    with open(BUILD) as f:
        return json.load(f)


def _rpc(w3: Web3, method: str, params: list) -> None:
    response = w3.provider.make_request(method, params)
    if "error" in response:
        raise SetupError(f"{method} failed: {response['error'].get('message', response['error'])}",
                         "is the node anvil? Only a local anvil chain gets the test exchange")


def _send(w3: Web3, tx: dict) -> dict:
    receipt = w3.eth.wait_for_transaction_receipt(w3.eth.send_transaction(tx), timeout=30)
    if receipt["status"] != 1:
        raise SetupError("a setup transaction reverted", "make reset-anvil, then start again")
    return receipt


def deploy(w3: Web3, table: tokens.ChainTokens) -> None:
    """Deploy tokens (nonce 0, 1, ...) and the exchange (next nonce), then seed the pools."""
    deployer = table.deployer
    build = _build()
    _rpc(w3, "anvil_setBalance", [deployer, hex((POOL_ETH * len(table.tokens) + 10) * 10**18)])
    _rpc(w3, "anvil_impersonateAccount", [deployer])
    try:
        token_contract = w3.eth.contract(abi=build["TestToken"]["abi"], bytecode=build["TestToken"]["bytecode"])
        deployed = {}
        for t in table.tokens.values():
            data = token_contract.constructor(t.name or t.symbol, t.symbol, t.decimals,
                                              SUPPLY_TOKENS * 10**t.decimals).data_in_transaction
            deployed[t.symbol] = _send(w3, {"from": deployer, "data": data})["contractAddress"]
        exchange = w3.eth.contract(abi=build["TestExchange"]["abi"], bytecode=build["TestExchange"]["bytecode"])
        router = _send(w3, {"from": deployer, "data": exchange.constructor().data_in_transaction})["contractAddress"]
        wrong = [s for s, a in deployed.items() if a.lower() != table.tokens[s].address.lower()]
        if wrong or router.lower() != table.exchange.lower():
            raise SetupError("the contracts landed at other addresses than app/chains/31337.json lists",
                             "the deployer was used before on this chain: make reset-anvil, then start again")
        live = w3.eth.contract(address=router, abi=build["TestExchange"]["abi"])
        for t in table.tokens.values():
            amount = PRICE * POOL_ETH * 10**t.decimals
            erc20 = w3.eth.contract(address=t.address, abi=build["TestToken"]["abi"])
            _send(w3, erc20.functions.approve(router, amount).build_transaction({"from": deployer}))
            _send(w3, live.functions.addLiquidity(t.address, amount).build_transaction(
                {"from": deployer, "value": POOL_ETH * 10**18}))
    finally:
        _rpc(w3, "anvil_stopImpersonatingAccount", [deployer])


def ensure(rpc_url: str) -> str:
    """Make sure the chain at rpc_url has the test exchange. Returns what was done; raises
    SetupError if it can't be set up. Not anvil: nothing is done (swaps use that chain's file)."""
    w3 = Web3(HTTPProvider(rpc_url, request_kwargs={"timeout": 10}))
    chain_id = w3.eth.chain_id
    if chain_id != ANVIL_CHAIN_ID:
        return f"chain {chain_id} is not anvil: no test exchange deployed"
    table = tokens.load(chain_id)
    if table is None or table.deployer is None:
        raise SetupError("app/chains/31337.json is missing or has no deployer")
    if tokens.verify(w3, table) is None:
        return f"test exchange ready ({', '.join(table.symbols)})"
    if w3.eth.get_code(table.exchange) or any(w3.eth.get_code(t.address) for t in table.tokens.values()):
        raise SetupError("this chain has a different or half-deployed test exchange",
                         "make reset-anvil, then start again")
    if w3.eth.get_transaction_count(table.deployer) != 0:
        raise SetupError("the exchange deployer already sent transactions on this chain",
                         "make reset-anvil, then start again")
    deploy(w3, table)
    problem = tokens.verify(w3, table)
    if problem:
        raise SetupError(f"deployed, but the check failed: {problem}", "make reset-anvil, then start again")
    pools = ", ".join(f"ETH/{s}" for s in table.tokens)
    return f"test exchange deployed at {table.exchange} with pools {pools} (1 ETH = {PRICE} tokens)"


HOME = os.path.expanduser("~")  # never print it: the home folder is usually the user's name
PROJECT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))


def main() -> int:
    from .config import Config  # noqa: PLC0415
    try:
        print(ensure(Config.rpc_url))
        return 0
    except SetupError as e:
        print(f"can't set up the test exchange: {e}".replace(PROJECT, ".").replace(HOME, "~"), file=sys.stderr)
        if e.fix:
            print(f"fix: {e.fix}".replace(PROJECT, ".").replace(HOME, "~"), file=sys.stderr)
        return 1
    except Exception as e:  # node down, a missing file (its full path), etc.
        print(f"can't set up the test exchange: {type(e).__name__}: {e}".replace(PROJECT, ".").replace(HOME, "~"), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
