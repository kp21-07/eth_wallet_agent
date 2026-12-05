"""The tokens and the exchange this wallet may swap with, one reviewed file per chain.

    app/chains/<chain id>.json   {"exchange": router, "weth": ..., "tokens": {"USDC": {address, decimals}}}

The model only ever names a token by its symbol ("USDC"). Every contract address a swap uses
(the exchange it is sent to, the tokens in its path, the spender of an approval) comes from
this file, never from the model, a web page or the chat. The file is committed, so a change to
where money goes is a reviewed code change. EthInterface.chain_tokens() also checks the file
against the chain (code exists, symbol() and decimals() match) before the first swap.

"ETH" is the native coin: no contract, 18 decimals.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

from web3 import Web3

CHAINS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "chains")
NATIVE = "ETH"
SYMBOL_RE = re.compile(r"[A-Z][A-Z0-9]{1,10}")
AMOUNT_RE = re.compile(r"(0|[1-9][0-9]{0,29})(\.[0-9]{1,18})?")


class TokenError(ValueError):
    """A token or swap problem. The message never contains a value the model wrote, so it is
    safe to show to the user."""


@dataclass(frozen=True)
class Token:
    symbol: str
    address: str | None  # None = native ETH
    decimals: int
    name: str = ""

    @property
    def native(self) -> bool:
        return self.address is None


ETH = Token(NATIVE, None, 18, "Ether")


@dataclass(frozen=True)
class ChainTokens:
    chain_id: int
    network: str
    exchange: str            # the router every swap is sent to (checksummed)
    weth: str                # the "ETH" marker in a swap path (the router's WETH())
    tokens: dict[str, Token] = field(default_factory=dict)  # ERC-20s by symbol (ETH not included)
    exchange_name: str = "exchange"
    swap_gas_limit: int = 250_000  # used when the swap can't be estimated yet (approval not mined)
    deadline_seconds: int = 1200
    deployer: str | None = None    # test chains only: who deploys the test contracts

    @property
    def symbols(self) -> list[str]:
        return [NATIVE, *self.tokens]

    def token(self, symbol: str) -> Token:
        symbol = normalise_symbol(symbol)
        if symbol == NATIVE:
            return ETH
        if symbol not in self.tokens:
            raise TokenError(f"not a token this wallet can use on {self.network} "
                             f"(it knows {', '.join(self.symbols)})")
        return self.tokens[symbol]

    def by_address(self, address: str | None) -> Token | None:
        if not address:
            return None
        if address.lower() == self.weth.lower():
            return ETH
        return next((t for t in self.tokens.values() if t.address.lower() == address.lower()), None)


def normalise_symbol(raw: object) -> str:
    """" usdc " -> "USDC". Refuses addresses and anything that isn't a plain symbol."""
    if not isinstance(raw, str):
        raise TokenError("a token must be given by its symbol, e.g. USDC")
    value = raw.strip().upper()
    if value.startswith("0X"):
        raise TokenError("a token is named by its symbol (e.g. USDC), not by a contract address")
    if not SYMBOL_RE.fullmatch(value):
        raise TokenError("a token must be given by its symbol, e.g. USDC")
    return value


def to_units(amount: str, decimals: int, symbol: str = "") -> int:
    """ "1.5", 6 decimals -> 1500000. Exact (Decimal); more decimals than the token has is refused."""
    if not isinstance(amount, str) or not AMOUNT_RE.fullmatch(amount):
        raise TokenError("the amount must be a plain number above 0, like 0.5")
    whole, _, frac = amount.partition(".")
    if len(frac) > decimals:
        raise TokenError(f"{symbol or 'this token'} has only {decimals} decimal places")
    units = int(whole) * 10**decimals + int(frac.ljust(decimals, "0") or 0)
    if units <= 0:
        raise TokenError("the amount must be greater than zero")
    return units


def from_units(units: int, decimals: int, places: int | None = None) -> str:
    """1500000, 6 -> "1.5". `places` rounds down for display."""
    q = Decimal(units) / (Decimal(10) ** decimals)
    if places is not None and places < decimals:
        q = q.quantize(Decimal(1).scaleb(-places), rounding="ROUND_DOWN")
    return format(q.normalize(), "f") if q else "0"


def check_amount(amount: str) -> str:
    """A token amount as the model wrote it, checked before its decimals are known."""
    if not isinstance(amount, str) or not AMOUNT_RE.fullmatch(amount.strip()):
        raise TokenError("the amount must be a plain number above 0, like 0.5")
    try:
        if Decimal(amount.strip()) <= 0:
            raise TokenError("the amount must be greater than zero")
    except InvalidOperation:
        raise TokenError("the amount must be a plain number above 0, like 0.5") from None
    return amount.strip()


# ╔═══════════════════════════════════════════════════════════════╗
# ║                        LOADING THE FILE                       ║
# ╚═══════════════════════════════════════════════════════════════╝

_cache: dict[int, ChainTokens | None] = {}


def _address(value: object, what: str) -> str:
    if not isinstance(value, str) or not Web3.is_address(value):
        raise TokenError(f"chains file: {what} is not a valid address")
    return Web3.to_checksum_address(value)


def parse(data: dict) -> ChainTokens:
    """The JSON of a chains file -> ChainTokens. Raises TokenError on anything malformed."""
    if not isinstance(data, dict):
        raise TokenError("chains file: not a JSON object")
    tokens: dict[str, Token] = {}
    for symbol, info in (data.get("tokens") or {}).items():
        if normalise_symbol(symbol) != symbol or symbol == NATIVE:
            raise TokenError(f"chains file: bad token symbol {symbol[:12]!r}")
        if not isinstance(info, dict) or type(info.get("decimals")) is not int or not 0 <= info["decimals"] <= 36:
            raise TokenError(f"chains file: {symbol} needs decimals (0-36)")
        tokens[symbol] = Token(symbol, _address(info.get("address"), f"{symbol} address"), info["decimals"],
                               str(info.get("name", "")))
    addresses = [t.address.lower() for t in tokens.values()]
    if len(set(addresses)) != len(addresses):
        raise TokenError("chains file: two tokens share an address")
    if type(data.get("chain_id")) is not int:
        raise TokenError("chains file: chain_id must be a number")
    return ChainTokens(
        chain_id=data["chain_id"], network=str(data.get("network") or f"chain {data['chain_id']}"),
        exchange=_address(data.get("exchange"), "exchange"), weth=_address(data.get("weth"), "weth"),
        tokens=tokens, exchange_name=str(data.get("exchange_name") or "exchange"),
        swap_gas_limit=int(data.get("swap_gas_limit", 250_000)),
        deadline_seconds=int(data.get("deadline_seconds", 1200)),
        deployer=_address(data["deployer"], "deployer") if data.get("deployer") else None,
    )


def load(chain_id: int | None) -> ChainTokens | None:
    """The reviewed file for this chain, or None when swaps aren't set up on it."""
    if chain_id is None:
        return None
    if chain_id not in _cache:
        path = os.path.join(CHAINS_DIR, f"{int(chain_id)}.json")
        if not os.path.isfile(path):
            _cache[chain_id] = None
        else:
            with open(path) as f:
                table = parse(json.load(f))
            if table.chain_id != chain_id:
                raise TokenError(f"chains file {chain_id}.json is for chain {table.chain_id}")
            _cache[chain_id] = table
    return _cache[chain_id]


# ╔═══════════════════════════════════════════════════════════════╗
# ║                        CONTRACT ABIS                          ║
# ╚═══════════════════════════════════════════════════════════════╝
# Only the functions this wallet calls. The router part is Uniswap V2 Router02's.

def _fn(name, inputs, outputs=(), mutability="nonpayable"):
    return {"type": "function", "name": name, "stateMutability": mutability,
            "inputs": [{"name": n, "type": t} for n, t in inputs],
            "outputs": [{"name": "", "type": t} for t in outputs]}


ERC20_ABI = [
    _fn("symbol", [], ["string"], "view"),
    _fn("decimals", [], ["uint8"], "view"),
    _fn("balanceOf", [("owner", "address")], ["uint256"], "view"),
    _fn("allowance", [("owner", "address"), ("spender", "address")], ["uint256"], "view"),
    _fn("approve", [("spender", "address"), ("value", "uint256")], ["bool"]),
    _fn("transfer", [("to", "address"), ("value", "uint256")], ["bool"]),
    {"type": "event", "name": "Transfer", "anonymous": False,
     "inputs": [{"name": "from", "type": "address", "indexed": True},
                {"name": "to", "type": "address", "indexed": True},
                {"name": "value", "type": "uint256", "indexed": False}]},
]

_PATH = ("path", "address[]")
ROUTER_ABI = [
    _fn("WETH", [], ["address"], "view"),
    _fn("getAmountsOut", [("amountIn", "uint256"), _PATH], ["uint256[]"], "view"),
    _fn("swapExactETHForTokens", [("amountOutMin", "uint256"), _PATH, ("to", "address"),
                                  ("deadline", "uint256")], ["uint256[]"], "payable"),
    _fn("swapExactTokensForETH", [("amountIn", "uint256"), ("amountOutMin", "uint256"), _PATH,
                                  ("to", "address"), ("deadline", "uint256")], ["uint256[]"]),
    _fn("swapExactTokensForTokens", [("amountIn", "uint256"), ("amountOutMin", "uint256"), _PATH,
                                     ("to", "address"), ("deadline", "uint256")], ["uint256[]"]),
]
SWAP_FUNCTIONS = ("swapExactETHForTokens", "swapExactTokensForETH", "swapExactTokensForTokens")


# ╔═══════════════════════════════════════════════════════════════╗
# ║                   CHECKING THE FILE ON-CHAIN                  ║
# ╚═══════════════════════════════════════════════════════════════╝

def verify(w3: Web3, table: ChainTokens) -> str | None:
    """Does the chain hold what the file says? None if so, else what is wrong (for the user).
    Catches a chain started before the contracts were deployed, a reset chain, and a wrong
    `decimals` in the file (which would scale every amount wrongly)."""
    if not w3.eth.get_code(table.exchange):
        return f"the {table.exchange_name} isn't deployed on this {table.network} chain"
    router = w3.eth.contract(address=table.exchange, abi=ROUTER_ABI)
    try:
        if router.functions.WETH().call().lower() != table.weth.lower():
            return f"the {table.exchange_name} on this chain doesn't match the token list"
    except Exception:
        return f"the contract at the {table.exchange_name}'s address is not an exchange"
    for t in table.tokens.values():
        if not w3.eth.get_code(t.address):
            return f"{t.symbol} isn't deployed on this {table.network} chain"
        contract = w3.eth.contract(address=t.address, abi=ERC20_ABI)
        try:
            symbol, decimals = contract.functions.symbol().call(), contract.functions.decimals().call()
        except Exception:
            return f"the contract listed as {t.symbol} is not a token"
        if symbol != t.symbol or decimals != t.decimals:
            return f"the token list says {t.symbol} with {t.decimals} decimals, the chain has " \
                   f"{symbol[:12]} with {decimals}"
    return None
