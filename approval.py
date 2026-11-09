import json
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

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
    0: ("get_eth_balance", 0),
    1: ("get_erc20_balance", 1),
    2: ("resolve_ens", 1),
    3: ("estimate_gas_and_simulate", 3),
    4: ("prepare_eth_transfer", 2),
    5: ("prepare_erc20_transfer", 3),
    6: ("prepare_erc20_approve", 3),
    7: ("store_local_private_note", 2),
    8: ("explain_action", 1),
    9: ("request_clarification", 1)
}

# {
#     "0": {
#         "fn_index": 2,
#         "fn_name": "resolve_ens",
#         "arg_0": "vitalik.eth"
#     },
#     "1": {
#         "fn_index": 4,
#         "fn_name": "prepare_eth_transfer",
#         "arg_0": "$OUT_0",
#         "arg_1": "0.5"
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
        if any(tx.fn_idx == 9 for tx in txs) and len(txs) != 1:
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

        case 0:
            pass

        case 1:
            if not isinstance(args[0], str) or not args[0]:
                raise ValueError("Invalid token")

        case 2:
            if not isinstance(args[0], str) or not args[0]:
                raise ValueError("Invalid ENS domain")

        case 3:
            args[0] = parse_address(args[0])
            parse_eth_amount(args[1])

            if not isinstance(args[2], str):
                raise ValueError("Invalid calldata")

            if not re.fullmatch(r"0x(?:[0-9a-fA-F]{2})*", args[2]):
                raise ValueError("Invalid hex calldata")

        case 4:
            args[0] = parse_address(args[0])
            parse_eth_amount(args[1])

        case 5:
            if not isinstance(args[0], str) or not args[0]:
                raise ValueError("Invalid token")

            args[1] = parse_address(args[1])
            parse_eth_amount(args[2])

        case 6:
            if not isinstance(args[0], str) or not args[0]:
                raise ValueError("Invalid token")

            args[1] = parse_address(args[1])
            parse_eth_amount(args[2])

        case 7:
            if not all(isinstance(x, str) for x in args):
                raise ValueError("Invalid note arguments")

        case 8 | 9:
            if not isinstance(args[0], str) or not args[0]:
                raise ValueError("Invalid text argument")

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

        result = process_tx(tx, args, handlers)

        outputs.append(result)

    return outputs

@dataclass(frozen=True)
class PreparedTransaction:
    transaction: tuple
    description: str
    network: str
    estimated_fee: str

class ApprovalManager:

    def display_transaction(self, prepared_tx: PreparedTransaction):
        print("""
        ╔═══════════════════════════════════════════════════════════════╗
        ║                      TRASACTION APPROVAL                      ║
        ╚═══════════════════════════════════════════════════════════════╝
        """)
        print(f"Description   : {prepared_tx.description}")
        print(f"Network       : {prepared_tx.network}")
        print(f"Estimated Fee : {prepared_tx.estimated_fee}")
        print(f"Transaction   : {prepared_tx.transaction}")
        print()
        print("<---------------------------|[ --- ]|--------------------------->")
    def request_approval(self, prepared_tx: PreparedTransaction) -> bool:
        self.display_transaction(prepared_tx)

        response = input(
            "Do you approve this transaction? (yes/no): "
        ).strip().lower()

        return response == "yes"
