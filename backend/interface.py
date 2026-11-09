from web3 import Web3
from web3.exceptions import TransactionNotFound
import json
import subprocess

class EthInterface:

    def __init__(self, w3):
        self.w3 = w3

#########################################################################################
##                                   READ BALANCES                                     ##
#########################################################################################

    def read_balance_wei(self, address):
        if not Web3.is_address(address):
            raise ValueError("read_balance_wei: Invalid address")

        return self.w3.eth.get_balance(
            Web3.to_checksum_address(address)
        )

    def read_balance_eth(self, address):
        return self.w3.from_wei(
            self.read_balance_wei(address), "ether"
        )

#########################################################################################
##                                   GAS PRICES                                        ##
#########################################################################################

    def read_gas_price_wei(self):
        return self.w3.eth.gas_price

    def read_gas_price_gwei(self):
        return self.w3.from_wei(
            self.read_gas_price_wei(), "gwei"
        )

    def estimate_gas(self, transaction):
        return self.w3.eth.estimate_gas(transaction)

    def estimate_transaction_fee_wei(self, transaction):
        gas_units = self.estimate_gas(transaction)
        gas_price = self.read_gas_price_wei()
        return gas_units * gas_price

    def estimate_transaction_fee_eth(self, transaction):
        return self.w3.from_wei(
            self.estimate_transaction_fee_wei(transaction),
            "ether"
        )

#########################################################################################
##                            PREPARE ETH TRANSACTION                                  ##
#########################################################################################

    def prepare_eth_transaction(self, source_address, target_address, amount):
        if not Web3.is_address(source_address):
            raise ValueError("prepare_eth_transfer: Invalid source address")

        if not Web3.is_address(target_address):
            raise ValueError("prepare_eth_transfer: Invalid target address")

        if amount <= 0:
            raise ValueError("prepare_eth_transfer: Amount must be positive")

        source_address = Web3.to_checksum_address(source_address)
        target_address = Web3.to_checksum_address(target_address)
        transaction = {
            "from": source_address,
            "to": target_address,
            "value": self.w3.to_wei(amount, "ether"),
            "chainId": self.w3.eth.chain_id
        }
        transaction["gas"] = self.w3.eth.estimate_gas(transaction)

        return transaction



    def sign_and_send_transaction(self, transaction):
        """
        Opens request-wallet-sign for user approval.
        The connected wallet signs and broadcasts the transaction.
        Returns the transaction hash.
        """
        request = dict(transaction)

        # Convert Ethereum quantity fields to hex strings for the CLI.
        for field in ("value", "gas", "gasPrice",
                      "maxFeePerGas", "maxPriorityFeePerGas", "nonce"):
            if field in request and isinstance(request[field], int):
                request[field] = hex(request[field])

        # Convert byte data to a 0x-prefixed hex string, if needed.
        if isinstance(request.get("data"), bytes):
            request["data"] = "0x" + request["data"].hex()

        result = subprocess.run(
            [
                "npx", "--yes", "request-wallet-sign",
                "--timeout", "600",
                json.dumps(request),
            ],
            capture_output=True,
            text=True,
            timeout=630,
            check=False,
        )

        if result.returncode != 0:
            raise RuntimeError(
                f"Transaction signing/broadcast failed: {result.stderr.strip()}"
            )

        try:
            response = json.loads(result.stdout)
            transaction_hash = response["hash"]
        except (json.JSONDecodeError, KeyError) as err:
            raise RuntimeError(
                f"Unexpected request-wallet-sign output: {result.stdout!r}"
            ) from err

        return transaction_hash

#########################################################################################
##                             TRANSACTION QUERYING                                    ##
#########################################################################################

    def read_transaction_details(self, transaction_hash):
        return self.w3.eth.get_transaction(transaction_hash)

    def read_transaction_status(self, transaction_hash):
        try:
            receipt = self.w3.eth.get_transaction_receipt(transaction_hash)

            if receipt["status"] == 1:
                return "SUCCESS"
            else:
                return "FAILED"

        except TransactionNotFound:
            return "PENDING"
