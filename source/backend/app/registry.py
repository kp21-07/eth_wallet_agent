"""Function registry: the single source of truth for what the model may call.

Generated from REGISTRY: the prompt section (render_prompt_section), the output JSON schema
(output_json_schema), argument validation (FunctionSpec.args) and handlers (bind_handlers).
To add a function: implement it on EthInterface, then add one FunctionSpec here.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


# ╔═══════════════════════════════════════════════════════════════╗
# ║                             TYPES                             ║
# ╚═══════════════════════════════════════════════════════════════╝

class ArgType(str, Enum):
    ADDRESS = "address"        # 0x + 40 hex (or <ADDR_n> placeholder / $ACTIVE_WALLET)
    TX_HASH = "tx_hash"        # 0x + 64 hex (or <TX_n> placeholder)
    ETH_AMOUNT = "amount_eth"  # decimal ETH string, "<n> <unit>" or <AMT_n>; converted to int wei
    TX_REF = "transaction"     # "$OUT_n" pointing to an earlier PREPARE or DRAFT step
    TEXT = "text"              # free text (clarification / explanation question only)
    TOKEN = "token"            # a token symbol ("ETH", "USDC"), looked up in the reviewed token list
    TOKEN_AMOUNT = "amount"    # plain decimal string in the step's token (token_in for a swap) -> int smallest units


class Kind(str, Enum):
    READ = "read"        # runs immediately, no approval needed
    PREPARE = "prepare"  # builds UNSIGNED transaction(s) (a swap may add an approval) -> needs user approval
    CLARIFY = "clarify"  # asks the user a question; must be the only step
    EXPLAIN = "explain"  # explains something to the user; at most one per plan
    DRAFT = "draft"      # builds an unsigned transaction ONLY for estimates -> never shown as a proposal


@dataclass(frozen=True)
class FunctionSpec:
    index: int
    name: str
    args: tuple[tuple[str, ArgType], ...]
    kind: Kind
    handler: str | None  # EthInterface method name (None for CLARIFY / EXPLAIN)
    description: str
    arg_notes: dict[str, str] | None = None  # extra hint per arg for the prompt

    @property
    def arg_keys(self) -> list[str]:
        return [f"arg_{i}" for i in range(len(self.args))]


# ╔═══════════════════════════════════════════════════════════════╗
# ║                            REGISTRY                           ║
# ╚═══════════════════════════════════════════════════════════════╝

_TX_NOTE = 'MUST be "$OUT_<n>" of a [ID: 7], [ID: 12], [ID: 15] or [ID: 16] step'

_AMOUNT_IN_NOTE = "in units of token_in"
_AMOUNT_NOTE = "in units of token"

REGISTRY: tuple[FunctionSpec, ...] = (
    FunctionSpec(0, "read_balance_wei", (("address", ArgType.ADDRESS),), Kind.READ,
                 "read_balance_wei", "Returns the native ETH balance of the address in wei."),
    FunctionSpec(1, "read_balance_eth", (("address", ArgType.ADDRESS),), Kind.READ,
                 "read_balance_eth", "Returns the native ETH balance of the address in ETH."),
    FunctionSpec(2, "read_gas_price_wei", (), Kind.READ,
                 "read_gas_price_wei", "Returns the current network gas price in wei."),
    FunctionSpec(3, "read_gas_price_gwei", (), Kind.READ,
                 "read_gas_price_gwei", "Returns the current network gas price in gwei."),
    FunctionSpec(4, "estimate_gas", (("transaction", ArgType.TX_REF),), Kind.READ,
                 "estimate_gas", "Estimates the gas units the transaction would use.",
                 {"transaction": _TX_NOTE}),
    FunctionSpec(5, "estimate_transaction_fee_wei", (("transaction", ArgType.TX_REF),), Kind.READ,
                 "estimate_transaction_fee_wei",
                 "Estimates the total transaction fee (gas units x gas price) in wei.",
                 {"transaction": _TX_NOTE}),
    FunctionSpec(6, "estimate_transaction_fee_eth", (("transaction", ArgType.TX_REF),), Kind.READ,
                 "estimate_transaction_fee_eth",
                 "Estimates the total transaction fee (gas units x gas price) in ETH.",
                 {"transaction": _TX_NOTE}),
    FunctionSpec(7, "prepare_eth_transaction",
                 (("source_address", ArgType.ADDRESS), ("target_address", ArgType.ADDRESS),
                  ("amount_eth", ArgType.ETH_AMOUNT)),
                 Kind.PREPARE, "prepare_eth_transaction",
                 "Builds an unsigned native ETH transfer (including its gas estimate). "
                 "Never signs or sends anything."),
    FunctionSpec(8, "read_transaction_details", (("tx_hash", ArgType.TX_HASH),), Kind.READ,
                 "read_transaction_details", "Returns the full details of an on-chain transaction."),
    FunctionSpec(9, "read_transaction_status", (("tx_hash", ArgType.TX_HASH),), Kind.READ,
                 "read_transaction_status",
                 "Returns the status of an on-chain transaction (SUCCESS, FAILED, or PENDING)."),
    FunctionSpec(10, "request_clarification",
                 (("missing_or_conflicting_details_question", ArgType.TEXT),), Kind.CLARIFY, None,
                 "MUST be called when any required parameter is missing, truncated, ambiguous, "
                 "contradictory, or when the request cannot be served by functions 0-9 and 11-16. When "
                 "called, this MUST be the ONLY function in the entire JSON output."),
    FunctionSpec(11, "request_explanation",
                 (("explanation_question", ArgType.TEXT),), Kind.EXPLAIN, None,
                 "Call when the user asks for an explanation about the application (SAWAL) or the wallet. "
                 "At most once per plan; it may sit beside other functions (0-9, 12-16) the user also asked for."),
    FunctionSpec(12, "draft_eth_transaction",
                 (("source_address", ArgType.ADDRESS), ("target_address", ArgType.ADDRESS),
                  ("amount_eth", ArgType.ETH_AMOUNT)),
                 Kind.DRAFT, "prepare_eth_transaction",
                 "Works out a native ETH transfer ONLY so [ID: 4, 5, 6] can estimate its gas or fee. "
                 "Nothing is prepared or offered for signing."),
    FunctionSpec(13, "read_token_balance", (("address", ArgType.ADDRESS), ("token", ArgType.TOKEN)), Kind.READ,
                 "read_token_balance",
                 "Returns the address's balance of one token (ETH or a token such as USDC), in that token."),
    FunctionSpec(14, "quote_swap",
                 (("token_in", ArgType.TOKEN), ("token_out", ArgType.TOKEN), ("amount_in", ArgType.TOKEN_AMOUNT)),
                 Kind.READ, "quote_swap",
                 "Returns how much token_out swapping amount_in of token_in would give at the current price. "
                 "Builds nothing.",
                 {"amount_in": _AMOUNT_IN_NOTE}),
    FunctionSpec(15, "prepare_swap",
                 (("source_address", ArgType.ADDRESS), ("token_in", ArgType.TOKEN), ("token_out", ArgType.TOKEN),
                  ("amount_in", ArgType.TOKEN_AMOUNT)),
                 Kind.PREPARE, "prepare_swap",
                 "Builds an unsigned swap that sells exactly amount_in of token_in for token_out on the "
                 "wallet's exchange; the tokens bought go back to source_address. Never signs or sends anything.",
                 {"amount_in": _AMOUNT_IN_NOTE}),
    FunctionSpec(16, "prepare_token_transfer",
                 (("source_address", ArgType.ADDRESS), ("target_address", ArgType.ADDRESS), ("token", ArgType.TOKEN),
                  ("amount", ArgType.TOKEN_AMOUNT)),
                 Kind.PREPARE, "prepare_token_transfer",
                 "Builds an unsigned transfer of exactly `amount` of a token (such as USDC or DAI) to target_address. "
                 "For ETH use [ID: 7]. Never signs or sends anything.",
                 {"amount": _AMOUNT_NOTE}),
)

# ╔═══════════════════════════════════════════════════════════════╗
# ║                 FORM FIELDS FOR MISSING VALUES                ║
# ╚═══════════════════════════════════════════════════════════════╝

# Only these argument types can be filled in by the user in a form field.
ARG_UI: dict[ArgType, dict] = {
    ArgType.ADDRESS: {"type": "address", "placeholder": "0x… (42 characters)"},
    ArgType.ETH_AMOUNT: {"type": "eth_amount", "placeholder": "0.1"},
    ArgType.TX_HASH: {"type": "tx_hash", "placeholder": "0x… (66 characters)"},
    ArgType.TOKEN: {"type": "token", "placeholder": "ETH, USDC, DAI…"},
    ArgType.TOKEN_AMOUNT: {"type": "token_amount", "placeholder": "100"},
}
ARG_LABELS: dict[str, str] = {
    "target_address": "Recipient address", "source_address": "From address", "address": "Address",
    "amount_eth": "Amount (ETH)", "tx_hash": "Transaction hash",
    "token": "Token", "token_in": "Token to sell", "token_out": "Token to buy", "amount_in": "Amount to sell",
    "amount": "Amount",
}
# Every function, so each step of a plan gets a readable title in the form.
ACTION_LABELS: dict[str, str] = {
    "read_balance_wei": "check a balance", "read_balance_eth": "check a balance",
    "read_gas_price_wei": "check the gas price", "read_gas_price_gwei": "check the gas price",
    "estimate_gas": "estimate gas", "estimate_transaction_fee_wei": "estimate the fee",
    "estimate_transaction_fee_eth": "estimate the fee",
    "prepare_eth_transaction": "send ETH", "read_transaction_details": "look up a transaction",
    "read_transaction_status": "check a transaction's status",
    "request_clarification": "ask a question",
    "request_explanation": "give an explanation",
    "draft_eth_transaction": "work out a transfer's cost",
    "read_token_balance": "check a token balance", "quote_swap": "get a swap price", "prepare_swap": "swap tokens",
    "prepare_token_transfer": "send a token",
}

BY_INDEX: dict[int, FunctionSpec] = {s.index: s for s in REGISTRY}
BY_NAME: dict[str, FunctionSpec] = {s.name: s for s in REGISTRY}

assert len(BY_INDEX) == len(REGISTRY) and len(BY_NAME) == len(REGISTRY), "duplicate registry entry"
# A token amount is in the units of its step's token (token_in for a swap), so that argument must come first.
AMOUNT_TOKEN_ARGS = ("token_in", "token")
assert all(any(n in AMOUNT_TOKEN_ARGS for n, _ in s.args[:i]) for s in REGISTRY
           for i, (_, t) in enumerate(s.args) if t is ArgType.TOKEN_AMOUNT), "TOKEN_AMOUNT needs its token before it"


def amount_token(spec: FunctionSpec, args) -> str | None:
    """The token a step's TOKEN_AMOUNT is written in, as given in `args` (None if the step has none)."""
    named = dict(zip((n for n, _ in spec.args), args))
    return next((named[n] for n in AMOUNT_TOKEN_ARGS if n in named), None)


# ╔═══════════════════════════════════════════════════════════════╗
# ║                      GENERATED ARTEFACTS                      ║
# ╚═══════════════════════════════════════════════════════════════╝

def render_prompt_section() -> str:
    """Text block for the system prompt, e.g.

    [ID: 7] prepare_eth_transaction | Args: 3 (arg_0: source_address, ...)
      -> Builds an unsigned ...
    """
    blocks = []
    for s in REGISTRY:
        if s.args:
            notes = s.arg_notes or {}
            parts = []
            for key, (name, _) in zip(s.arg_keys, s.args):
                parts.append(f"{key}: {name}" + (f", {notes[name]}" if name in notes else ""))
            sig = f"Args: {len(s.args)} ({', '.join(parts)})"
        else:
            sig = "Args: 0"
        blocks.append(f"[ID: {s.index}] {s.name} | {sig}\n  -> {s.description}")
    return "\n\n".join(blocks)


def _step_schema(s: FunctionSpec) -> dict:
    props: dict = {
        "fn_index": {"type": "integer", "enum": [s.index]},
        "fn_name": {"type": "string", "enum": [s.name]},
    }
    for key in s.arg_keys:
        props[key] = {"type": "string"}
    return {
        "type": "object",
        "properties": props,
        "required": list(props),
        "additionalProperties": False,
    }


def output_json_schema(max_steps: int) -> dict:
    """JSON schema for Ollama's `format` field: {"0": step, "1": step, ...}, step "0" required.
    It only guarantees shape; ordering and reference rules are checked in approval.py."""
    step = {"anyOf": [_step_schema(s) for s in REGISTRY]}
    return {
        "type": "object",
        "properties": {str(i): step for i in range(max_steps)},
        "required": ["0"],
        "additionalProperties": False,
    }


def bind_handlers(eth) -> dict[int, callable]:
    """Map fn_index -> bound EthInterface method. Raises at startup if a method is missing."""
    handlers = {}
    for s in REGISTRY:
        if s.handler is None:
            continue
        fn = getattr(eth, s.handler, None)
        if not callable(fn):
            raise RuntimeError(f"EthInterface is missing handler '{s.handler}' for {s.name}")
        handlers[s.index] = fn
    return handlers
