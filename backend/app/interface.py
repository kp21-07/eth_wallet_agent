"""EthInterface: the only module that talks to the Ethereum node.

Design decisions:
  * READ-ONLY + PREPARE only. This process never signs or broadcasts. Unsigned
    transactions are handed to the user's own wallet (MetaMask in the browser,
    see frontend/src/wallet.js), which shows its own confirmation and signs.
    No key ever exists in the backend.
  * Every public method here is referenced by name from registry.REGISTRY.
    Arguments arrive already validated and canonicalised by approval.py
    (addresses lower-case, amounts as int wei, tx hashes as 0x+64 hex).
  * Return values are JSON-safe (int / str / dict of those).
"""

from decimal import Decimal

from web3 import Web3
from web3.exceptions import TransactionNotFound


def _dec(value: Decimal | int) -> str:
    """Decimal -> plain string without exponent ('0.0001', not '1E-4')."""
    return format(Decimal(value).normalize(), "f")


class EthInterface:

    def __init__(self, w3: Web3):
        self.w3 = w3

    @staticmethod
    def _checksum(address: str) -> str:
        if not Web3.is_address(address):
            raise ValueError("Invalid address")
        return Web3.to_checksum_address(address)

#########################################################################################
##                                   READ BALANCES                                     ##
#########################################################################################

    def read_balance_wei(self, address: str) -> int:
        return self.w3.eth.get_balance(self._checksum(address))

    def read_balance_eth(self, address: str) -> str:
        return _dec(self.w3.from_wei(self.read_balance_wei(address), "ether"))

#########################################################################################
##                                   GAS PRICES                                        ##
#########################################################################################

    def read_gas_price_wei(self) -> int:
        return self.w3.eth.gas_price

    def read_gas_price_gwei(self) -> str:
        return _dec(self.w3.from_wei(self.read_gas_price_wei(), "gwei"))

    def estimate_gas(self, transaction: dict) -> int:
        return self.w3.eth.estimate_gas(self._estimable(transaction))

    def estimate_transaction_fee_wei(self, transaction: dict) -> int:
        return self.estimate_gas(transaction) * self.read_gas_price_wei()

    def estimate_transaction_fee_eth(self, transaction: dict) -> str:
        return _dec(self.w3.from_wei(self.estimate_transaction_fee_wei(transaction), "ether"))

    @staticmethod
    def _estimable(transaction: dict) -> dict:
        # Only the fields that affect execution; fee caps are irrelevant for estimation.
        return {k: transaction[k] for k in ("from", "to", "value", "data") if k in transaction}

#########################################################################################
##                            PREPARE ETH TRANSACTION                                  ##
#########################################################################################

    def prepare_eth_transaction(self, source_address: str, target_address: str, value_wei: int) -> dict:
        """Build an UNSIGNED EIP-1559 transfer. Never signs or sends.

        The nonce is deliberately left out: the user's wallet assigns it.
        """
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

        priority = self.w3.eth.max_priority_fee
        base_fee = self.w3.eth.get_block("latest").get("baseFeePerGas", 0)
        transaction["maxPriorityFeePerGas"] = priority
        transaction["maxFeePerGas"] = 2 * base_fee + priority

        return transaction

    @staticmethod
    def to_wallet_request(transaction: dict) -> dict:
        """Hex-encode quantities the way eth_sendTransaction / MetaMask expects."""
        request = dict(transaction)
        for field in ("value", "gas", "maxFeePerGas", "maxPriorityFeePerGas"):
            if isinstance(request.get(field), int):
                request[field] = hex(request[field])
        return request

#########################################################################################
##                             TRANSACTION QUERYING                                    ##
#########################################################################################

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
