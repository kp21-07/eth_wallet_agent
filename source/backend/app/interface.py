"""EthInterface: the only module that talks to the Ethereum node.

Reads and unsigned transactions only: nothing here signs or broadcasts, and no key exists
in the backend. The user's wallet (MetaMask) signs. Public methods are called by name from
registry.REGISTRY with arguments already validated by approval.py. Results are JSON-safe.
"""

import time
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Callable

from web3 import Web3
from web3.exceptions import ContractLogicError, TransactionNotFound

from . import tokens
from .tokens import ERC20_ABI, ROUTER_ABI, SWAP_FUNCTIONS, ChainTokens, Token, TokenError, from_units


def _dec(value: Decimal | int) -> str:
    """Decimal -> plain string without exponent ('0.0001', not '1E-4')."""
    return format(Decimal(value).normalize(), "f")


DEFAULT_SLIPPAGE_BPS = 100  # 1%; server.py points EthInterface.slippage_bps at the signed policy
TABLE_TTL = 30              # seconds a verified token list is trusted before it is checked again


@dataclass
class Prepared:
    """What a PREPARE step built when it is not a plain ETH transfer: the unsigned
    transactions in signing order, e.g. [("approve", tx), ("swap", tx)], and what they do.
    Each becomes its own proposal; a later one waits until the earlier one is confirmed."""
    txs: list[tuple[str, dict]]
    details: dict = field(default_factory=dict)


class EthInterface:

    def __init__(self, w3: Web3):
        self.w3 = w3
        # Slippage for new swaps, in basis points (100 = 1%). The server reads it from the policy.
        self.slippage_bps: Callable[[], int] = lambda: DEFAULT_SLIPPAGE_BPS
        self._tables: dict[int, tuple[float, ChainTokens]] = {}

    @staticmethod
    def _checksum(address: str) -> str:
        if not Web3.is_address(address):
            raise ValueError("Invalid address")
        return Web3.to_checksum_address(address)

    # ╔═══════════════════════════════════════════════════════════════╗
    # ║                         READ BALANCES                         ║
    # ╚═══════════════════════════════════════════════════════════════╝

    def read_balance_wei(self, address: str) -> int:
        return self.w3.eth.get_balance(self._checksum(address))

    def read_balance_eth(self, address: str) -> str:
        return _dec(self.w3.from_wei(self.read_balance_wei(address), "ether"))

    # ╔═══════════════════════════════════════════════════════════════╗
    # ║                  GAS PRICE AND FEE ESTIMATES                  ║
    # ╚═══════════════════════════════════════════════════════════════╝

    def read_gas_price_wei(self) -> int:
        return self.w3.eth.gas_price

    def read_gas_price_gwei(self) -> str:
        return _dec(self.w3.from_wei(self.read_gas_price_wei(), "gwei"))

    def estimate_gas(self, transaction: dict | Prepared) -> int:
        if isinstance(transaction, Prepared):
            # A swap that still needs its approval can't be estimated yet (it would revert):
            # its gas field is then the swap's fixed limit, an upper bound.
            if len(transaction.txs) == 1:
                return self.estimate_gas(transaction.txs[0][1])
            return sum(tx["gas"] for _, tx in transaction.txs)
        return self.w3.eth.estimate_gas(self._estimable(transaction))

    def estimate_transaction_fee_wei(self, transaction: dict) -> int:
        return self.estimate_gas(transaction) * self.read_gas_price_wei()

    def estimate_transaction_fee_eth(self, transaction: dict) -> str:
        return _dec(self.w3.from_wei(self.estimate_transaction_fee_wei(transaction), "ether"))

    @staticmethod
    def _estimable(transaction: dict) -> dict:
        # Only the fields that affect execution; fee caps don't matter for an estimate.
        return {k: transaction[k] for k in ("from", "to", "value", "data") if k in transaction}

    # ╔═══════════════════════════════════════════════════════════════╗
    # ║                    PREPARE ETH TRANSACTION                    ║
    # ╚═══════════════════════════════════════════════════════════════╝

    def prepare_eth_transaction(self, source_address: str, target_address: str, value_wei: int) -> dict:
        """Build an UNSIGNED EIP-1559 transfer. No nonce: the user's wallet assigns it."""
        if type(value_wei) is not int or value_wei <= 0:
            raise ValueError("prepare_eth_transaction: value_wei must be a positive integer")

        transaction = {
            "from": self._checksum(source_address),
            "to": self._checksum(target_address),
            "value": value_wei,
            "data": "0x",
            "chainId": self.w3.eth.chain_id,
        }
        transaction["gas"] = self.w3.eth.estimate_gas(self._estimable(transaction))
        self._add_fees(transaction)
        return transaction

    def _add_fees(self, transaction: dict) -> None:
        priority = self.w3.eth.max_priority_fee
        base_fee = self.w3.eth.get_block("latest").get("baseFeePerGas", 0)
        transaction["maxPriorityFeePerGas"] = priority
        transaction["maxFeePerGas"] = 2 * base_fee + priority

    # ╔═══════════════════════════════════════════════════════════════╗
    # ║                        TOKENS AND SWAPS                       ║
    # ╚═══════════════════════════════════════════════════════════════╝
    # Tokens are named by symbol; every contract address comes from the reviewed token list
    # (tokens.py, app/chains/<chain id>.json), checked against the chain before it is used.

    def chain_tokens(self) -> ChainTokens:
        """The token list of the node's chain, checked on-chain (cached for TABLE_TTL seconds)."""
        chain_id = self.w3.eth.chain_id
        cached = self._tables.get(chain_id)
        if cached and time.time() - cached[0] < TABLE_TTL:
            return cached[1]
        table = tokens.load(chain_id)
        if table is None:
            raise TokenError(f"tokens and swaps aren't set up on this network (chain {chain_id})")
        problem = tokens.verify(self.w3, table)
        if problem:
            fix = " — run `make deploy-exchange` (or restart with `make app`)" if table.deployer else ""
            raise TokenError(problem + fix)
        self._tables[chain_id] = (time.time(), table)
        return table

    def chain_tokens_or_none(self) -> ChainTokens | None:
        """For the approval layer: the list if usable, else None (the reason shows when a swap runs)."""
        try:
            return self.chain_tokens()
        except Exception:
            return None

    def _erc20(self, token: Token):
        return self.w3.eth.contract(address=token.address, abi=ERC20_ABI)

    def _router(self, table: ChainTokens):
        return self.w3.eth.contract(address=table.exchange, abi=ROUTER_ABI)

    def _token_balance(self, address: str, token: Token) -> int:
        if token.native:
            return self.w3.eth.get_balance(address)
        return self._erc20(token).functions.balanceOf(address).call()

    def read_token_balance(self, address: str, token: str) -> dict:
        table = self.chain_tokens()
        t = table.token(token)
        return {"token": t.symbol, "balance": from_units(self._token_balance(self._checksum(address), t), t.decimals)}

    @staticmethod
    def _path(table: ChainTokens, tin: Token, tout: Token) -> list[str]:
        if tin.symbol == tout.symbol:
            raise TokenError("a swap needs two different tokens")
        if tin.native:
            return [table.weth, tout.address]
        if tout.native:
            return [tin.address, table.weth]
        return [tin.address, table.weth, tout.address]

    def _quote(self, table: ChainTokens, path: list[str], amount: int) -> int:
        try:
            return self._router(table).functions.getAmountsOut(amount, path).call()[-1]
        except ContractLogicError:
            raise TokenError(f"the {table.exchange_name} can't quote this swap (no pool or not enough liquidity)") \
                from None

    def quote_swap(self, token_in: str, token_out: str, amount_in: int) -> dict:
        """What a swap would give right now (exchange fee included). Builds nothing."""
        table = self.chain_tokens()
        tin, tout = table.token(token_in), table.token(token_out)
        out = self._quote(table, self._path(table, tin, tout), amount_in)
        return {"token_in": tin.symbol, "amount_in": from_units(amount_in, tin.decimals),
                "token_out": tout.symbol, "amount_out": from_units(out, tout.decimals)}

    def eth_value_of(self, table: ChainTokens, token: Token, amount: int) -> int:
        """`amount` of `token` in wei at the exchange's current price (for the ETH spending limits)."""
        if token.native:
            return amount
        return self._quote(table, [token.address, table.weth], amount)

    def prepare_swap(self, source_address: str, token_in: str, token_out: str, amount_in: int) -> Prepared:
        """Build an UNSIGNED swap of exactly `amount_in` (smallest units of token_in).

        Everything a model must not choose is set here: the exchange (from the token list), the
        path, the minimum received (current quote minus the signed slippage), the deadline, and
        the recipient of the output (always source_address). Selling a token the exchange may
        not take yet adds an approval for exactly this amount (never unlimited) before the swap.
        """
        if type(amount_in) is not int or amount_in <= 0:
            raise ValueError("prepare_swap: amount_in must be a positive integer")
        table = self.chain_tokens()
        owner = self._checksum(source_address)
        tin, tout = table.token(token_in), table.token(token_out)
        path = self._path(table, tin, tout)

        balance = self._token_balance(owner, tin)
        if balance < amount_in:
            raise TokenError(f"not enough {tin.symbol}: the account has {from_units(balance, tin.decimals, 6)}")

        quote = self._quote(table, path, amount_in)
        bps = int(self.slippage_bps())
        if not 0 < bps <= 1000:
            raise TokenError("the slippage setting must be between 0.01% and 10%")
        min_out = quote * (10_000 - bps) // 10_000
        if min_out <= 0:
            raise TokenError("the amount is too small to swap")
        deadline = self.w3.eth.get_block("latest")["timestamp"] + table.deadline_seconds

        router = self._router(table)
        if tin.native:
            data = router.encode_abi("swapExactETHForTokens", args=[min_out, path, owner, deadline])
            value = amount_in
        elif tout.native:
            data = router.encode_abi("swapExactTokensForETH", args=[amount_in, min_out, path, owner, deadline])
            value = 0
        else:
            data = router.encode_abi("swapExactTokensForTokens", args=[amount_in, min_out, path, owner, deadline])
            value = 0
        chain_id = self.w3.eth.chain_id
        swap = {"from": owner, "to": table.exchange, "value": value, "data": data, "chainId": chain_id}

        txs: list[tuple[str, dict]] = []
        if not tin.native and self._erc20(tin).functions.allowance(owner, table.exchange).call() < amount_in:
            approve = {"from": owner, "to": tin.address, "value": 0, "chainId": chain_id,
                       "data": self._erc20(tin).encode_abi("approve", args=[table.exchange, amount_in])}
            approve["gas"] = self.w3.eth.estimate_gas(self._estimable(approve))
            self._add_fees(approve)
            txs.append(("approve", approve))
            swap["gas"] = table.swap_gas_limit  # can't be estimated before the approval is mined
        else:
            try:
                swap["gas"] = self.w3.eth.estimate_gas(self._estimable(swap))
            except ContractLogicError:
                raise TokenError("the swap would fail right now (the exchange refused it)") from None
        self._add_fees(swap)
        txs.append(("swap", swap))

        details = {
            "token_in": tin.symbol, "token_out": tout.symbol,
            "amount_in": from_units(amount_in, tin.decimals), "amount_in_units": str(amount_in),
            "quote_out": from_units(quote, tout.decimals), "min_out": from_units(min_out, tout.decimals),
            "min_out_units": str(min_out), "slippage_pct": _dec(Decimal(bps) / 100),
            "deadline": deadline, "exchange": table.exchange, "exchange_name": table.exchange_name,
            "network": table.network,
            # ETH worth of what is sold, for the spending limits (ETH sold: exactly its value).
            "eth_value_wei": str(self.eth_value_of(table, tin, amount_in)),
        }
        return Prepared(txs, details)

    def prepare_token_transfer(self, source_address: str, target_address: str, token: str, amount: int) -> dict | Prepared:
        """Build an UNSIGNED transfer of exactly `amount` (smallest units) of a token from the
        reviewed list to target_address: a call to the token contract, so the recipient and the
        amount are inside the data (decode_swap reads them back). ETH is a plain transfer."""
        if type(amount) is not int or amount <= 0:
            raise ValueError("prepare_token_transfer: amount must be a positive integer")
        table = self.chain_tokens()
        t = table.token(token)
        if t.native:
            return self.prepare_eth_transaction(source_address, target_address, amount)
        owner, to = self._checksum(source_address), self._checksum(target_address)
        if to.lower() in {t.address.lower() for t in table.tokens.values()} | {table.exchange.lower()}:
            raise TokenError("that address is a contract from the token list, not a person: tokens sent there are lost")
        balance = self._token_balance(owner, t)
        if balance < amount:
            raise TokenError(f"not enough {t.symbol}: the account has {from_units(balance, t.decimals, 6)}")
        tx = {"from": owner, "to": t.address, "value": 0, "chainId": self.w3.eth.chain_id,
              "data": self._erc20(t).encode_abi("transfer", args=[to, amount])}
        try:
            tx["gas"] = self.w3.eth.estimate_gas(self._estimable(tx))
        except ContractLogicError:
            raise TokenError(f"the {t.symbol} contract refused this transfer") from None
        self._add_fees(tx)
        details = {"token_in": t.symbol, "amount_in": from_units(amount, t.decimals), "amount_in_units": str(amount),
                   "recipient": to, "token_contract": t.address, "network": table.network,
                   "eth_value_wei": str(self.eth_value_of(table, t, amount))}  # for the ETH spending limits
        return Prepared([("token_transfer", tx)], details)

    def decode_swap(self, tx: dict) -> dict | None:
        """What a stored swap, approval or token transfer really does, read back from its data
        with the token list (never from what was stored next to it). None if it has no data or
        the chain has no token list; kind "unknown" if it is none of these."""
        table = tokens.load(tx.get("chainId"))
        data = tx.get("data") or "0x"
        if table is None or data == "0x":
            return None
        to = (tx.get("to") or "").lower()
        if to == table.exchange.lower():
            try:
                fn, args = self._router(table).decode_function_input(data)
            except Exception:
                return {"kind": "unknown", "problem": "the data isn't a swap this wallet knows"}
            if fn.fn_name not in SWAP_FUNCTIONS:
                return {"kind": "unknown", "problem": f"{fn.fn_name} is not a swap"}
            path = [table.by_address(a) for a in args["path"]]
            if None in path:
                return {"kind": "unknown", "problem": "the swap path has a token that isn't in the token list"}
            amount_in = int(tx["value"], 16) if isinstance(tx["value"], str) else tx["value"]
            if fn.fn_name != "swapExactETHForTokens":
                amount_in = args["amountIn"]
            tin, tout = path[0], path[-1]
            return {"kind": "swap", "function": fn.fn_name, "token_in": tin.symbol, "token_out": tout.symbol,
                    "amount_in_units": amount_in, "amount_in": from_units(amount_in, tin.decimals),
                    "min_out_units": args["amountOutMin"], "min_out": from_units(args["amountOutMin"], tout.decimals),
                    "recipient": Web3.to_checksum_address(args["to"]), "deadline": args["deadline"],
                    "path": [t.symbol for t in path]}
        token = table.by_address(to)
        if token is not None and not token.native:
            try:
                fn, args = self._erc20(token).decode_function_input(data)
            except Exception:
                return {"kind": "unknown", "problem": f"the data isn't a {token.symbol} call this wallet knows"}
            if fn.fn_name == "transfer":
                return {"kind": "token_transfer", "token": token.symbol, "recipient": Web3.to_checksum_address(args["to"]),
                        "amount_units": args["value"], "amount": from_units(args["value"], token.decimals)}
            if fn.fn_name != "approve":
                return {"kind": "unknown", "problem": f"{fn.fn_name} is not an approval"}
            return {"kind": "approve", "token": token.symbol, "spender": Web3.to_checksum_address(args["spender"]),
                    "amount_units": args["value"], "amount": from_units(args["value"], token.decimals),
                    "unlimited": args["value"] >= 2**255}
        return {"kind": "unknown", "problem": "the transaction calls a contract that isn't in the token list"}

    def swap_quote_now(self, tx: dict) -> int | None:
        """The output the stored swap would give at today's price (None if it can't be quoted)."""
        table = tokens.load(tx.get("chainId"))
        decoded = self.decode_swap(tx)
        if table is None or not decoded or decoded["kind"] != "swap":
            return None
        try:
            path = [table.token(s) for s in decoded["path"]]
            addresses = [table.weth if t.native else t.address for t in path]
            return self._quote(table, addresses, decoded["amount_in_units"])
        except Exception:
            return None

    def swap_received(self, tx: dict, receipt) -> str | None:
        """How much the confirmed swap paid out, from its logs (the exchange's Swap event, or
        the output token's Transfer to the sender)."""
        table = tokens.load(tx.get("chainId"))
        decoded = self.decode_swap(tx)
        if table is None or not decoded or decoded["kind"] != "swap":
            return None
        tout = table.token(decoded["token_out"])
        swap_topic = Web3.keccak(text="Swap(address,address,address,uint256,uint256,address)")
        transfer_topic = Web3.keccak(text="Transfer(address,address,uint256)")
        for log in receipt.get("logs", []):
            topics = log.get("topics") or []
            if not topics:
                continue
            if log["address"].lower() == table.exchange.lower() and topics[0] == swap_topic:
                data = bytes(log["data"])
                if len(data) >= 96:
                    return f"{from_units(int.from_bytes(data[32:64], 'big'), tout.decimals, 6)} {tout.symbol}"
            if (not tout.native and log["address"].lower() == tout.address.lower() and topics[0] == transfer_topic
                    and len(topics) > 2 and bytes(topics[2])[-20:].hex() == decoded["recipient"][2:].lower()):
                return f"{from_units(int.from_bytes(bytes(log['data']), 'big'), tout.decimals, 6)} {tout.symbol}"
        return None

    @staticmethod
    def to_wallet_request(transaction: dict) -> dict:
        """Hex-encode quantities the way eth_sendTransaction / MetaMask expects."""
        request = dict(transaction)
        for field in ("value", "gas", "maxFeePerGas", "maxPriorityFeePerGas"):
            if isinstance(request.get(field), int):
                request[field] = hex(request[field])
        return request

    # ╔═══════════════════════════════════════════════════════════════╗
    # ║                      TRANSACTION LOOKUPS                      ║
    # ╚═══════════════════════════════════════════════════════════════╝

    def read_transaction_details(self, transaction_hash: str) -> dict:
        try:
            tx = self.w3.eth.get_transaction(transaction_hash)
        except TransactionNotFound:
            return {"hash": transaction_hash, "found": False}

        def hexify(v):
            return Web3.to_hex(v) if isinstance(v, (bytes, bytearray)) else v

        details = {"found": True}
        for key in ("hash", "from", "to", "value", "nonce", "gas", "gasPrice",
                    "maxFeePerGas", "maxPriorityFeePerGas", "blockNumber", "chainId", "input"):
            if key in tx:
                details[key] = hexify(tx[key])
        return details

    def read_transaction_status(self, transaction_hash: str) -> str:
        try:
            receipt = self.w3.eth.get_transaction_receipt(transaction_hash)
        except TransactionNotFound:
            return "PENDING"
        return "SUCCESS" if receipt["status"] == 1 else "FAILED"
