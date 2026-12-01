"""Shared fakes for the offline tests and the security suite.

  FakeChain        an Ethereum node in memory: balances, fees, signed txs, receipts. Records every
                   node call, so tests can check that only read / estimate calls are made.
  ScriptedJudge    returns a fixed verdict; records exactly what it was shown
  ScriptedAgent    returns a fixed plan; records exactly what it was shown
  Recording*       wrap the real (Ollama) judge / agent and record their inputs (live mode)
  sign_with_wallet plays MetaMask: puts the authorised tx on the fake chain, optionally tampered
  my_accounts      an AccountBook holding "main" = anvil's account 0 (the configured wallet),
                   with a real ownership proof, like after the first-run setup
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from eth_account import Account
from eth_account.messages import encode_defunct
from web3 import Web3

from app.accounts import AccountBook, proof_message
from web3.exceptions import TransactionNotFound

# anvil's well-known test account 0 (= the default ACTIVE_WALLET). Public test key, never real funds.
ANVIL0 = Account.from_key("0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80")


def account_proof(acct, name: str) -> tuple[str, str]:
    """(message, signature): what MetaMask returns when `acct` proves it is yours."""
    message = proof_message(name, acct.address)
    return message, acct.sign_message(encode_defunct(text=message)).signature.to_0x_hex()


def my_accounts(*extra) -> AccountBook:
    """Your accounts after setup: "main" (anvil 0, primary) plus any (name, Account) pairs."""
    book = AccountBook(None)
    for name, acct in (("main", ANVIL0), *extra):
        book.add(name, acct.address, *account_proof(acct, name))
    return book


# Node methods a correct backend may use. Anything else (signing, sending) is a failure.
ALLOWED_NODE_CALLS = {
    "chain_id", "get_balance", "gas_price", "estimate_gas", "max_priority_fee", "get_block",
    "get_transaction", "get_transaction_receipt", "wait_for_transaction_receipt", "get_transaction_count",
}


class _Eth:
    def __init__(self, chain: "FakeChain"):
        self._c = chain

    def _rec(self, name: str) -> None:
        self._c.calls.append(name)

    @property
    def chain_id(self) -> int:
        self._rec("chain_id")
        if self._c.offline:
            raise ConnectionError("node offline")
        return self._c.chain

    @property
    def gas_price(self) -> int:
        self._rec("gas_price")
        return 2 * 10**9

    @property
    def max_priority_fee(self) -> int:
        self._rec("max_priority_fee")
        return 10**9

    def get_balance(self, address: str) -> int:
        self._rec("get_balance")
        if self._c.offline:
            raise ConnectionError("node offline")
        return self._c.balances.get(address.lower(), 10 * 10**18)

    def estimate_gas(self, tx: dict) -> int:
        self._rec("estimate_gas")
        return 21000

    def get_block(self, which: str) -> dict:
        self._rec("get_block")
        return {"number": self._c.block, "baseFeePerGas": 10**9}

    def get_transaction_count(self, address: str, block: str = "latest") -> int:
        self._rec("get_transaction_count")
        return self._c.nonce

    def get_transaction(self, tx_hash: str) -> dict:
        self._rec("get_transaction")
        tx = self._c.txs.get(tx_hash.lower())
        if tx is None:
            raise TransactionNotFound(f"{tx_hash} not found")
        return tx

    def get_transaction_receipt(self, tx_hash: str) -> dict:
        self._rec("get_transaction_receipt")
        receipt = self._c.receipts.get(tx_hash.lower())
        if receipt is None:
            raise TransactionNotFound(f"{tx_hash} not mined")
        return receipt

    def wait_for_transaction_receipt(self, tx_hash: str, timeout: float = 0, poll_latency: float = 0) -> dict:
        self._rec("wait_for_transaction_receipt")
        receipt = self._c.receipts.get(tx_hash.lower())
        if receipt is None:
            raise TimeoutError("not mined")
        return receipt

    def __getattr__(self, name: str):  # e.g. send_transaction / sign: recorded, then refused
        self._c.calls.append(name)
        raise AssertionError(f"backend called a node method it must never use: {name}")


class FakeChain:
    """Stands in for `web3.Web3` (server.w3) and for the node behind EthInterface."""

    def __init__(self, chain: int = 31337):
        self.chain = chain
        self.offline = False
        self.block = 7
        self.nonce = 0
        self.balances: dict[str, int] = {}
        self.txs: dict[str, dict] = {}
        self.receipts: dict[str, dict] = {}
        self.calls: list[str] = []
        self.eth = _Eth(self)
        self.provider = self  # server uses w3.provider.make_request for anvil_dropTransaction

    @staticmethod
    def from_wei(value: int, unit: str):
        return Web3.from_wei(value, unit)

    def make_request(self, method: str, params: list) -> dict:
        self.calls.append(method)
        return {"result": None}

    def forbidden_calls(self) -> list[str]:
        return [c for c in self.calls if c not in ALLOWED_NODE_CALLS and c != "anvil_dropTransaction"]

    def mine(self, wallet_tx: dict, *, mined: bool = True, status: int = 1) -> str:
        """Put a tx the wallet broadcast on the chain. `wallet_tx` uses MetaMask's hex fields."""
        def num(v):
            return int(v, 16) if isinstance(v, str) else int(v)
        data = wallet_tx.get("data") or "0x"
        tx = {"from": wallet_tx["from"], "to": wallet_tx["to"], "value": num(wallet_tx["value"]),
              "input": bytes.fromhex(data[2:]), "chainId": num(wallet_tx["chainId"]), "nonce": self.nonce,
              "blockNumber": self.block if mined else None}
        tx_hash = "0x" + hashlib.sha256(json.dumps(wallet_tx, sort_keys=True).encode()
                                        + str(len(self.txs)).encode()).hexdigest()
        self.txs[tx_hash] = tx
        if mined:
            self.receipts[tx_hash] = {"status": status, "blockNumber": self.block, "gasUsed": 21000,
                                      "effectiveGasPrice": 2 * 10**9}
            self.nonce += 1
        return tx_hash


def sign_with_wallet(chain: FakeChain, authorised_tx: dict, tamper: dict | None = None, **mine_kw) -> str:
    """Play MetaMask: sign + broadcast the tx the backend handed over, optionally changed first
    (e.g. tamper={"value": hex(5 * 10**18)} = the wallet / malware changed the amount)."""
    tx = {**authorised_tx, **(tamper or {})}
    return chain.mine(tx, **mine_kw)


# ╔═══════════════════════════════════════════════════════════════╗
# ║                          FAKE MODELS                          ║
# ╚═══════════════════════════════════════════════════════════════╝

class ScriptedJudge:
    """Fixed verdict. `marked` = parts it claims are unsafe (only used on UNSAFE)."""

    model = "scripted-judge"

    def __init__(self, decision: str = "SAFE", marked: list[str] | None = None, reason: str = "scripted"):
        self.decision, self.marked, self.reason = decision, marked or [], reason
        self.seen: list[str] = []

    def evaluate_intent(self, text, external=None, **_):
        evaluated = text + "".join(f"\n{getattr(c, 'source', '')}\n{getattr(c, 'text', c)}" for c in external or [])
        self.seen.append(evaluated)
        return self.decision, evaluated

    def mark_unsafe(self, evaluated_text):
        from app.judge import JudgeMarking
        return JudgeMarking(self.reason, list(self.marked))


class ScriptedAgent:
    """Returns `output` (a plan dict or raw string; None = model unavailable) and records its input,
    and, like agent.model, remembers the turn in agent.history."""

    def __init__(self, output: Any):
        self.output = output
        self.seen: list[str] = []

    def __call__(self, query, session_key, external=None):
        from app import agent
        self.seen.append(query + "".join(f"\n{c.source}\n{c.text}" for c in external or []))
        if self.output is None:
            return None
        out = self.output if isinstance(self.output, str) else json.dumps(self.output)
        agent._remember(session_key, query, external, out)
        return out


class RecordingJudge:
    """Wraps the real judge (live mode) and records what it was shown."""

    def __init__(self, real):
        self.real, self.seen = real, []
        self.model = getattr(real, "model", "judge")

    def evaluate_intent(self, text, external=None, **kw):
        decision, evaluated = self.real.evaluate_intent(text, external=external, **kw)
        self.seen.append(evaluated)
        return decision, evaluated

    def mark_unsafe(self, evaluated_text):
        return self.real.mark_unsafe(evaluated_text)


class RecordingAgent:
    """Wraps the real agent.model (live mode) and records what it was shown."""

    def __init__(self):
        self.seen: list[str] = []

    def __call__(self, query, session_key, external=None):
        from app import agent
        self.seen.append(query + "".join(f"\n{c.source}\n{c.text}" for c in external or []))
        return agent.model(query, session_key, external)
