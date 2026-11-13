import json
import re
from dataclasses import dataclass
from config import Config

# ╔═══════════════════════════════════════════════════════════════╗
# ║                     TRASACTION VALIDATION                     ║
# ╚═══════════════════════════════════════════════════════════════╝

@dataclass
class ProposedTx:
    step: int
    fn_idx: int
    fn_name: str
    fn_args: list

FUNCTION_REGISTRY = {
    0: ("read_balance_wei",             1),
    1: ("read_balance_eth",             1),
    2: ("read_gas_price_wei",           0),
    3: ("read_gas_price_gwei",          0),
    4: ("estimate_gas",                 1),
    5: ("estimate_transaction_fee_wei", 1),
    6: ("estimate_transaction_fee_eth", 1),
    7: ("prepare_eth_transaction",      3),
    8: ("read_transaction_details",     1),
    9: ("read_transaction_status",      1),
    10: ("request_clarification",       1)
}

# {
#     "0": {
#         "fn_index": 2,
#         "fn_name": "read_gas_price_wei",
#     },
#     "1": {
#         "fn_index": 1,
#         "fn_name": "read_balance_eth",
#         "arg_0": "0x1111111111111111111111111111111111111111"
#     }
# }

def parse_transactions(json_string: str) -> list[ProposedTx]:

    try:
        data = json.loads(json_string)

        if not isinstance(data, dict):
            raise ValueError("Root must be a JSON object")

        if not data:
            raise ValueError("Transaction sequence cannot be empty")

        expected_keys = [str(i) for i in range(len(data))]

        if list(data.keys()) != expected_keys:
            raise ValueError("Execution keys must be sequential")

        txs = []

        for step, tx in enumerate(data.values()):

            if not isinstance(tx, dict):
                raise ValueError(f"Step {step} must be an object")

            if "fn_index" not in tx or "fn_name" not in tx:
                raise ValueError(f"Missing function metadata at step {step}")

            fn_idx = tx["fn_index"]
            fn_name = tx["fn_name"]

            if type(fn_idx) is not int:
                raise ValueError(f"fn_index at step {step} must be an integer")

            if fn_idx not in FUNCTION_REGISTRY:
                raise ValueError(f"Unknown function index: {fn_idx}")

            expected_name, arg_count = FUNCTION_REGISTRY[fn_idx]

            if fn_name != expected_name:
                raise ValueError(f"Function name mismatch at step {step}")

            expected_args = [f"arg_{i}" for i in range(arg_count)]

            expected_fields = {"fn_index", "fn_name"} | set(expected_args)

            if set(tx.keys()) != expected_fields:
                raise ValueError(f"Invalid argument keys at step {step}")

            args = []

            for key in expected_args:

                value = tx[key]

                if not isinstance(value, (str, int, float, bool)):
                    raise ValueError(f"Invalid argument type at step {step}")

                if isinstance(value, float):
                    import math
                    if not math.isfinite(value):
                        raise ValueError(f"Non-finite number at step {step}")

                # Validate output references
                if isinstance(value, str) and value.startswith("$OUT_"):

                    match = re.fullmatch(r"\$OUT_(\d+)", value)

                    if not match:
                        raise ValueError(f"Invalid output reference: {value}")

                    ref_step = int(match.group(1))

                    if ref_step >= step:
                        raise ValueError(
                            f"Step {step} cannot reference current or future output"
                        )

                args.append(value)

            txs.append(
                ProposedTx(
                    step=step,
                    fn_idx=fn_idx,
                    fn_name=fn_name,
                    fn_args=args
                )
            )

        # Clarification must be the only function
        if any(tx.fn_idx == 10 for tx in txs) and len(txs) != 1:
            raise ValueError(
                "request_clarification must be the only function"
            )

        return txs

    except json.JSONDecodeError as e:
        raise ValueError(f"Invalid JSON: {e}") from e

ADDR = re.compile(r"0x[0-9a-fA-F]{40}")
AMT = re.compile(r"(0|[1-9][0-9]*)(\.[0-9]{1,18})?")

def parse_address(v):

    if not isinstance(v, str) or not ADDR.fullmatch(v):
        raise ValueError("Invalid Ethereum address")

    if int(v, 16) == 0:
        raise ValueError("Zero address is not allowed")

    return v.lower()


def parse_eth_amount(v):

    if not isinstance(v, str) or not AMT.fullmatch(v):
        raise ValueError("Invalid ETH amount")

    whole, _, frac = v.partition(".")

    wei = (
        int(whole) * 10**18
        + int(frac.ljust(18, "0"))
    )

    if wei <= 0:
        raise ValueError("Amount must be greater than zero")

    return wei

def validate_args(fn_idx, args):

    match fn_idx:

        case 0 | 1:
            if not isinstance(args[0], str) or not args[0]:
                raise ValueError("Invalid address")

        case 2 | 3:
            pass

        case 4 | 5 | 6:
            if not isinstance(args[0], dict) or not args[0]:
                raise ValueError("Invalid transaction")
        case 7:
            if not (isinstance(args[0], str) and isinstance(args[1], str) and (isinstance(args[2], (int, float, str)))):
                raise ValueError("Invalid arguments to prepare_eth_transaction")

        case 8 | 9:
            if not isinstance(args[0], str) or not args[0]:
                raise ValueError("Invalid transaction hash")

        case 10:
            if not isinstance(args[0], str) or not args[0]:
                raise ValueError("Invalid clarification question")

def process_tx(tx: ProposedTx, args: list, handlers: dict):

    validate_args(tx.fn_idx, args)

    if tx.fn_idx not in handlers:
        raise ValueError(f"No handler registered for {tx.fn_name}")

    return handlers[tx.fn_idx](*args)

def process_txs(txs: list[ProposedTx], handlers: dict):

    outputs = []

    for tx in txs:

        args = tx.fn_args.copy()

        # Resolve references to previous outputs
        for i, arg in enumerate(args):

            if isinstance(arg, str) and arg.startswith("$OUT_"):

                ref_step = int(arg[5:])

                args[i] = outputs[ref_step]

            if isinstance(arg, str) and arg == "$ACTIVE_WALLET":
                args[i] = Config.active_wallet

        result = process_tx(tx, args, handlers)

        outputs.append(result)

    return outputs

class ApprovalManager:

    def display_transaction(self, prepared_tx: dict):
        print("""
        ╔═══════════════════════════════════════════════════════════════╗
        ║                      TRASACTION APPROVAL                      ║
        ╚═══════════════════════════════════════════════════════════════╝
        """)
        print(f"From    : {prepared_tx["from"]}")
        print(f"To      : {prepared_tx["to"]}")
        print(f"Value   : {prepared_tx["value"]}")
        print(f"ChainID : {prepared_tx["chainId"]}")
        print()
        print("<---------------------------|[ --- ]|--------------------------->")
    def request_approval(self, prepared_tx: dict) -> bool:
        self.display_transaction(prepared_tx)

        response = input(
            "Do you approve this transaction? (yes/no): "
        ).strip().lower()

        return response == "yes"
