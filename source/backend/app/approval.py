"""Approval layer: never trusts model output.

  parse_transactions()   strict JSON -> list[ProposedTx], structure checked against registry.py
  canonicalise_txs()     placeholders substituted by type, every argument validated and
                         converted to a canonical value (lower-case address, int wei, ...)
  process_txs()          resolves $OUT_n references and runs the registered handlers
  ApprovalManager        CLI approval: shows exactly what will be handed to the wallet

Spending limits are enforced separately (policy.py, checked in server.py).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import Any, Callable

from web3 import Web3

from . import tokens
from .config import Config
from .registry import ACTION_LABELS, ARG_LABELS, ARG_UI, BY_INDEX, ArgType, FunctionSpec, Kind, amount_token
from .tokens import ChainTokens, TokenError


class ValidationError(ValueError):
    """Model output rejected. Messages never echo the raw (attacker-influenced) value."""


class AskUser(ValidationError):
    """A plan the model got wrong in a way the user can fix by saying more: the pipeline asks
    `question` (a prepared follow-up, never the raw error) instead of showing an error. The
    technical reason stays in the message, for the trace."""
    question = ("I couldn't turn that into steps I can run. Could you say it again more simply, one action "
                "at a time (e.g. \"send 0.1 ETH to @Bob\" or \"what's my balance?\")?")

    def __init__(self, message: str, question: str | None = None):
        super().__init__(message)
        if question:
            self.question = question


class BadReferenceError(AskUser):
    """A "$OUT_n" that doesn't point at an earlier prepared or drafted step of the same plan,
    typically "that transaction" from an earlier turn. The pipeline asks which one is meant."""
    question = ("Which transaction do you mean? I can only work with a transfer described in this message: "
                "tell me the recipient and amount (e.g. \"fee to send 0.05 ETH to @Bob\"). The most a "
                "prepared transfer can cost is shown on its card (\"fee ≤ …\").")


# ╔═══════════════════════════════════════════════════════════════╗
# ║                     TRANSACTION VALIDATION                    ║
# ╚═══════════════════════════════════════════════════════════════╝

ACTIVE_WALLET = "$ACTIVE_WALLET"
MISSING = "?"  # a value the user didn't give; the UI asks for it in a form field
OUT_RE = re.compile(r"\$OUT_(0|[1-9][0-9]*)")
# "@<Name>": the user named a person or one of their own accounts instead of giving an
# address. Resolved from the contact book / your accounts (or asked for) in the form, never by
# the model. As the sender it can only be one of your own accounts (pipeline.py).
CONTACT_PREFIX = "@"
CONTACT_MAX_LEN = 60


def _configured_wallet() -> str:
    return Config.active_wallet


# "$ACTIVE_WALLET" = your primary account. server.py points this at the account book;
# by default (tests, CLI) it is the configured ACTIVE_WALLET.
active_wallet: Callable[[], str] = _configured_wallet


def _default_token_table() -> ChainTokens | None:
    return tokens.load(31337)


# The reviewed token list of the node's chain (tokens.py). server.py points this at
# EthInterface.chain_tokens_or_none; by default (tests, CLI) it is the anvil list.
token_table: Callable[[], ChainTokens | None] = _default_token_table


def contact_ref(value: Any) -> str | None:
    """The name in an "@<Name>" argument (not yet validated, see contacts.normalise_name)."""
    if isinstance(value, str) and value.startswith(CONTACT_PREFIX):
        return value[len(CONTACT_PREFIX):].strip()
    return None


def needs_user_value(raw: str) -> bool:
    """A slot the user has to fill or confirm in the form: "?" or an unresolved contact."""
    return raw == MISSING or contact_ref(raw) is not None


@dataclass
class ProposedTx:
    step: int
    fn_idx: int
    fn_name: str
    fn_args: list[str]                             # raw model output (may hold placeholders)
    args: list[Any] = field(default_factory=list)  # canonical values, filled by canonicalise_txs

    @property
    def spec(self) -> FunctionSpec:
        return BY_INDEX[self.fn_idx]

    @property
    def kind(self) -> Kind:
        return self.spec.kind


# {"0": {"fn_index": 2, "fn_name": "read_gas_price_wei"},
#  "1": {"fn_index": 1, "fn_name": "read_balance_eth", "arg_0": "<ADDR_1>"}}

def _no_duplicate_keys(pairs):
    keys = [k for k, _ in pairs]
    if len(keys) != len(set(keys)):
        raise ValidationError("duplicate keys in JSON object")
    return dict(pairs)


def _reject_constant(name):
    raise ValidationError(f"non-finite number {name} not allowed")


def strict_json_loads(text: str) -> Any:
    """json.loads that rejects duplicate keys (last-wins smuggling) and NaN/Infinity."""
    try:
        return json.loads(text, object_pairs_hook=_no_duplicate_keys, parse_constant=_reject_constant)
    except json.JSONDecodeError as e:
        raise ValidationError(f"Invalid JSON: {e.msg}") from e


def parse_transactions(json_string: str, max_steps: int | None = None) -> list[ProposedTx]:
    max_steps = max_steps or Config.max_steps
    data = strict_json_loads(json_string)

    if not isinstance(data, dict):
        raise ValidationError("Root must be a JSON object")
    if not data:
        raise ValidationError("Transaction sequence cannot be empty")
    if len(data) > max_steps:
        raise AskUser(f"Too many steps (max {max_steps})",
                      f"That's more than {max_steps} steps in one message. Could you split it into smaller requests?")
    if list(data.keys()) != [str(i) for i in range(len(data))]:
        raise ValidationError("Execution keys must be sequential")

    txs: list[ProposedTx] = []

    for step, tx in enumerate(data.values()):
        if not isinstance(tx, dict):
            raise ValidationError(f"Step {step} must be an object")
        if "fn_index" not in tx or "fn_name" not in tx:
            raise ValidationError(f"Missing function metadata at step {step}")

        fn_idx, fn_name = tx["fn_index"], tx["fn_name"]
        if type(fn_idx) is not int:  # also rejects bool
            raise ValidationError(f"fn_index at step {step} must be an integer")
        if fn_idx not in BY_INDEX:
            raise ValidationError(f"Unknown function index at step {step}")
        spec = BY_INDEX[fn_idx]
        if fn_name != spec.name:
            raise ValidationError(f"Function name mismatch at step {step}")
        if set(tx.keys()) != {"fn_index", "fn_name", *spec.arg_keys}:
            raise ValidationError(f"Invalid argument keys at step {step}")

        args = []
        for key, (name, arg_type) in zip(spec.arg_keys, spec.args):
            value = tx[key]
            if not isinstance(value, str):
                raise ValidationError(f"{key} at step {step} must be a string")
            if not value.strip():
                raise ValidationError(f"{key} at step {step} is empty")

            if value == MISSING:
                if arg_type not in ARG_UI:
                    error = BadReferenceError if arg_type is ArgType.TX_REF else ValidationError  # which transaction?
                    raise error(f"{key} at step {step}: '?' is only allowed for addresses, amounts "
                                "and transaction hashes")
                args.append(value)
                continue

            if arg_type is not ArgType.TEXT and contact_ref(value) is not None:
                if arg_type is not ArgType.ADDRESS:
                    raise AskUser(f"{key} at step {step}: a name (@Name) is only allowed in an address slot",
                                  "I can only use a name (@Name) as an address. What should I do with that "
                                  "person: send them ETH, or check their balance?")
                if len(value) > CONTACT_MAX_LEN or not contact_ref(value):
                    raise AskUser(f"{key} at step {step}: invalid contact name",
                                  "I couldn't use that name as a contact. Pick one by typing @ in the chat box, "
                                  "or paste the full address.")
                args.append(value)
                continue

            if arg_type is ArgType.TX_REF:
                m = OUT_RE.fullmatch(value)
                if not m:
                    raise BadReferenceError(f"{key} at step {step} must be a $OUT_n reference")
                ref = int(m.group(1))
                if ref >= step:
                    raise BadReferenceError(f"Step {step} cannot reference current or future output")
                if txs[ref].kind not in (Kind.PREPARE, Kind.DRAFT):
                    raise BadReferenceError(f"Step {step} must reference a prepared or drafted transaction")
            elif "$OUT_" in value:
                # Outputs may only flow into transaction slots. Stops e.g. "amount = my balance".
                raise AskUser(f"{key} at step {step} cannot reference another step's output",
                              "I can't use one result as a value in another step (for example, sending my whole "
                              "balance). What exact amount, or which address, should I use?")

            args.append(value)

        txs.append(ProposedTx(step=step, fn_idx=fn_idx, fn_name=fn_name, fn_args=args))

    asked = next((t for t in txs if t.kind is Kind.CLARIFY), None)
    if asked and len(txs) != 1:  # the model asked AND planned: ask its question, run nothing
        raise AskUser("request_clarification must be the only function", asked.fn_args[0])
    if sum(t.kind is Kind.EXPLAIN for t in txs) > 1:
        raise AskUser("request_explanation may appear only once",
                      "Please ask one question about SAWAL or the wallet at a time. Which should I answer first?")

    return txs


def is_clarification(txs: list[ProposedTx]) -> bool:
    return len(txs) == 1 and txs[0].kind is Kind.CLARIFY


def is_explanation(txs: list[ProposedTx]) -> bool:
    return len(txs) == 1 and txs[0].kind is Kind.EXPLAIN


# ── structured clarification: missing values filled in by the user ──────────

def plan_to_json(txs: list[ProposedTx]) -> str:
    """The plan in the model's own JSON format (placeholder values, never real ones)."""
    out = {}
    for tx in txs:
        step = {"fn_index": tx.fn_idx, "fn_name": tx.fn_name}
        step.update(zip(tx.spec.arg_keys, tx.fn_args))
        out[str(tx.step)] = step
    return json.dumps(out, separators=(",", ":"))


def has_missing(txs: list[ProposedTx]) -> bool:
    """Does the user still have to fill in ("?") or confirm (@Name) a value?"""
    return any(needs_user_value(raw) for tx in txs
               for raw, (_, arg_type) in zip(tx.fn_args, tx.spec.args) if arg_type is not ArgType.TEXT)


def missing_fields(txs: list[ProposedTx], restore: Callable[[str], str],
                   notes: dict[str, str] | None = None,
                   contacts: dict[str, dict] | None = None,
                   accounts: dict[str, dict] | None = None, checks: set[str] = frozenset()) -> list[dict]:
    """Form fields for every step of the plan: missing values empty, known ones pre-filled
    (real addresses via `restore`) so the user sees the whole plan. `key` = "<step>.<arg>".
    `notes` (key -> text) explains a value that was replaced because it was invalid.
    `contacts` (key -> {"name", "status": "found"|"new", "address"?}) describes an @Name slot:
    "found" is pre-filled with the contact's address and must be confirmed by the user,
    "new" is empty and the typed address can be saved under that name.
    `accounts` (key -> {"status": "new"|"configured"|"unknown_name", "address"?, "name"?,
    "options": [your accounts]}) describes a sender the user must choose: an address that isn't
    one of their accounts (they can add it), the configured wallet while they have no accounts
    yet, or an account name that doesn't exist.
    `checks`: keys of pre-filled values the user must look at before continuing (an amount the
    assistant worked out instead of copying); they get "check": True and their note."""
    contacts, accounts = contacts or {}, accounts or {}
    fields = []
    for tx in txs:
        for key, raw, (name, arg_type) in zip(tx.spec.arg_keys, tx.fn_args, tx.spec.args):
            if arg_type not in ARG_UI or raw == ACTIVE_WALLET:
                continue  # "from: your wallet" needs no input
            fkey = f"{tx.step}.{key}"
            field = {
                "key": fkey, "step": tx.step, "action": tx.fn_name, "name": name,
                "label": ARG_LABELS.get(name, name), **ARG_UI[arg_type], "required": True,
                "value": None if raw == MISSING else restore(raw),
                "missing": raw == MISSING,
            }
            if fkey in accounts:
                info = accounts[fkey]
                field.update(value=info.get("address"), missing=True, account=dict(info))
            elif contact_ref(raw) is not None:
                info = contacts.get(fkey) or {"name": contact_ref(raw), "status": "new"}
                found = info["status"] == "found"
                field.update(value=info["address"] if found else None, missing=not found, contact=dict(info))
            if arg_type is ArgType.TOKEN_AMOUNT:
                token = amount_token(tx.spec, tx.fn_args) or MISSING
                field["unit"] = None if needs_user_value(token) else str(token).strip().upper()[:12]
            elif arg_type is ArgType.ETH_AMOUNT:
                field["unit"] = "ETH"
            if notes and fkey in notes:
                field["note"] = notes[fkey]
            if fkey in checks and not field["missing"]:
                field["check"] = True
            fields.append(field)
    return fields


def action_label(fn_name: str) -> str:
    return ACTION_LABELS.get(fn_name, fn_name.replace("_", " "))


def _sentence(text: str) -> str:
    return text[:1].upper() + text[1:]


def plan_steps(txs: list[ProposedTx]) -> list[dict]:
    """One entry per step, so the form can show one block per transaction or lookup.
    `uses` = earlier steps this one refers to ($OUT_n), e.g. a gas estimate for step 0."""
    return [{"step": tx.step, "action": tx.fn_name, "title": _sentence(action_label(tx.fn_name)),
             "uses": [int(m.group(1)) for raw in tx.fn_args for m in [OUT_RE.fullmatch(raw)] if m]}
            for tx in txs]


def _counted(label: str, n: int) -> str:
    """"Recipient address", 2 -> "2 recipient addresses"; "Amount (ETH)", 1 -> "the amount (ETH)"."""
    name, _, unit = label.partition(" (")
    name = name[:1].lower() + name[1:]
    if n > 1:
        name = f"{n} {name}{'es' if name.endswith(('s', 'sh')) else 's'}"
    else:
        name = "the " + name
    return name + (f" ({unit}" if unit else "")


def _join(parts: list[str]) -> str:
    return " and ".join(parts) if len(parts) <= 2 else ", ".join(parts[:-1]) + " and " + parts[-1]


def missing_question(fields: list[dict]) -> str:
    counts: dict[str, int] = {}
    new_contacts, found_contacts, senders, checked = [], [], [], []
    for f in fields:
        contact = f.get("contact")
        if f.get("account"):
            senders.append(f["account"])
        elif contact and contact["status"] == "found":
            found_contacts.append(contact["name"])
        elif contact:
            new_contacts.append(contact["name"])
        elif f["missing"]:
            counts[f["label"]] = counts.get(f["label"], 0) + 1
        elif f.get("check"):
            checked.append(f"{f['value']} {f.get('unit') or ''}".strip())
    parts = [_counted(label, n) for label, n in counts.items()]
    parts += [f"{name}'s address" for name in dict.fromkeys(new_contacts)]
    asking = [f for f in fields if f["missing"] or f.get("contact") or f.get("check")]
    actions = sorted({action_label(f["action"]) for f in asking})
    sentences = []
    if parts:
        sentences.append(f"To {' and '.join(actions)}, I need {_join(parts)}.")
    if new_contacts:
        sentences.append(f"{_join(list(dict.fromkeys(new_contacts)))} "
                         f"{'is' if len(set(new_contacts)) == 1 else 'are'} not in your contacts yet.")
    if found_contacts:
        names = _join(list(dict.fromkeys(found_contacts)))
        sentences.append(f"Please confirm the saved address for {names}." if parts
                         else f"To {' and '.join(actions)}, please confirm the saved address for {names}.")
    if checked:
        amounts = _join(checked)
        sentences.append(f"Please check the amount{'s' if len(checked) > 1 else ''} ({amounts}): "
                         f"{'it is' if len(checked) == 1 else 'they are'} not written in your message, "
                         "so the assistant worked it out. Change it if it's wrong.")
    for a in senders:
        if a["status"] == "configured":
            sentences.append("You haven't added any accounts yet: should this be sent from the wallet "
                             "MetaMask is set up with? You can also add it to your accounts.")
        elif a["status"] == "unknown_name":
            sentences.append(f"“{a['name']}” is not one of your accounts. Which account should this be sent from?")
        else:
            sentences.append(f"{a['address'][:6]}…{a['address'][-4:]} is not one of your accounts. "
                             "Add it (sign in MetaMask from it) or pick one of your accounts.")
    return " ".join(dict.fromkeys(sentences))


def fill_missing(txs: list[ProposedTx], values: dict[str, str], redact: Callable[..., str],
                 sources: dict[str, str] | None = None) -> list[ProposedTx]:
    """Put the user's form values into the stored plan.

    Each value is checked by type here (clear per-field errors) and again by canonicalise_txs.
    Addresses / hashes are redacted so the plan keeps its placeholder form. `sources`
    (key -> provenance, e.g. "contact:Alice") is passed to `redact(value, source)` for those keys.
    """
    sources = sources or {}
    fields = {f["key"]: f for f in missing_fields(txs, restore=lambda r: r)}
    unknown = set(values) - set(fields)
    if unknown:
        raise ValidationError(f"unknown field(s): {', '.join(sorted(unknown))}")
    out = []
    for tx in txs:
        args = list(tx.fn_args)
        for i, (key, (name, arg_type)) in enumerate(zip(tx.spec.arg_keys, tx.spec.args)):
            fkey = f"{tx.step}.{key}"
            if fkey not in fields:
                continue
            label = fields[fkey]["label"]
            value = values.get(fkey)
            if value is None:
                if needs_user_value(args[i]):
                    raise ValidationError(f"{label} is required")
                continue  # pre-filled value kept as the model wrote it
            value = str(value).strip()
            if not value or value == MISSING:
                raise ValidationError(f"{label} is required")
            try:
                match arg_type:
                    case ArgType.ADDRESS:
                        parse_address(value)
                        args[i] = redact(value, sources[fkey]) if fkey in sources else redact(value)
                    case ArgType.TX_HASH:
                        parse_tx_hash(value)
                        args[i] = redact(value)
                    case ArgType.ETH_AMOUNT:
                        parse_eth_amount(value)
                        args[i] = value
                    case ArgType.TOKEN:
                        args[i] = parse_token(value)
                    case ArgType.TOKEN_AMOUNT:
                        parse_token_amount(value)
                        args[i] = value
            except ValidationError as e:
                raise ValidationError(f"{label}: {e}") from None
        out.append(replace(tx, fn_args=args))
    return out


# ── argument parsers (return canonical values) ──────────────────────────────

ADDR = re.compile(r"0x[0-9a-fA-F]{40}")
TXH = re.compile(r"0x[0-9a-fA-F]{64}")
# Units an amount may be written in, as powers of ten of wei: all convert exactly. No unit = ETH.
AMOUNT_UNITS = {"wei": 0, "kwei": 3, "mwei": 6, "gwei": 9, "szabo": 12, "finney": 15, "ether": 18, "eth": 18}
AMT = re.compile(r"(0|[1-9][0-9]{0,29})(?:\.([0-9]{1,18}))?(?:\s*([a-zA-Z]+))?")


def parse_address(v: Any) -> str:
    if not isinstance(v, str) or not ADDR.fullmatch(v):
        raise ValidationError("Invalid Ethereum address")
    if int(v, 16) == 0:
        raise ValidationError("Zero address is not allowed")
    body = v[2:]
    if body != body.lower() and body != body.upper() and not Web3.is_checksum_address(v):
        raise ValidationError("Address checksum mismatch (possible typo)")
    return v.lower()


def parse_tx_hash(v: Any) -> str:
    if not isinstance(v, str) or not TXH.fullmatch(v):
        raise ValidationError("Invalid transaction hash")
    return v.lower()


def parse_eth_amount(v: Any) -> int:
    """Amount STRING -> int wei: "0.25" (ETH) or "<number> <unit>" ("50000 gwei", "1000000000 wei").
    Floats rejected on purpose (precision); less than 1 wei is refused, never rounded."""
    m = AMT.fullmatch(v.strip()) if isinstance(v, str) else None
    places = AMOUNT_UNITS.get((m.group(3) or "eth").lower()) if m else None
    if places is None:
        raise ValidationError("Invalid ETH amount")
    whole, frac = m.group(1), m.group(2) or ""
    if len(frac.rstrip("0")) > places:
        raise ValidationError("Amount is smaller than 1 wei")
    wei = int(whole) * 10**places + int(frac.ljust(places, "0")[:places] or 0)
    if wei <= 0:
        raise ValidationError("Amount must be greater than zero")
    return wei


def parse_token(v: Any) -> str:
    """A token symbol -> its canonical form ("usdc" -> "USDC"), if the token list of this
    network has it. Never an address: tokens are only ever looked up by symbol."""
    try:
        symbol = tokens.normalise_symbol(v)
        table = token_table()
        if table is None:
            if symbol == tokens.NATIVE:
                return symbol
            raise ValidationError("tokens and swaps aren't set up on this network")
        return table.token(symbol).symbol
    except TokenError as e:
        raise ValidationError(str(e)) from None


def parse_token_amount(v: Any, decimals: int | None = None, symbol: str = "") -> Any:
    """A token amount as a decimal string. With the token's decimals: -> int smallest units."""
    try:
        if decimals is None:
            return tokens.check_amount(v)
        return tokens.to_units(tokens.check_amount(v), decimals, symbol)
    except TokenError as e:
        raise ValidationError(str(e)) from None


def _token_decimals(symbol: str) -> int:
    table = token_table()
    if table is None:
        if symbol == tokens.NATIVE:
            return 18
        raise ValidationError("tokens and swaps aren't set up on this network")
    try:
        return table.token(symbol).decimals
    except TokenError as e:
        raise ValidationError(str(e)) from None


Substitute = Callable[[str, ArgType], str]


def _identity(value: str, _t: ArgType) -> str:
    return value


def canonicalise_txs(txs: list[ProposedTx], substitute: Substitute | None = None) -> list[ProposedTx]:
    """Substitute placeholders (by type) and validate every argument.

    `substitute` is Redactor.substitute in the pipeline: it raises on a placeholder in the
    wrong slot or a raw address the model was never given.
    """
    substitute = substitute or _identity
    out = []
    for tx in txs:
        canonical = []
        for raw, (name, arg_type) in zip(tx.fn_args, tx.spec.args):
            if arg_type is not ArgType.TEXT and needs_user_value(raw):
                raise ValidationError(f"{ARG_LABELS.get(name, name)} is still missing")
            match arg_type:
                case ArgType.TX_REF:
                    canonical.append(raw)  # resolved at execution time
                case ArgType.ADDRESS:
                    if raw == ACTIVE_WALLET:
                        if name == "target_address":
                            raise AskUser("$ACTIVE_WALLET cannot be the recipient",
                                          "Who should receive it? Your wallet can't send to itself: paste an "
                                          "address, or pick a contact by typing @.")
                        canonical.append(parse_address(active_wallet()))
                    else:
                        canonical.append(parse_address(substitute(raw, arg_type)))
                case ArgType.TX_HASH:
                    canonical.append(parse_tx_hash(substitute(raw, arg_type)))
                case ArgType.ETH_AMOUNT:
                    canonical.append(parse_eth_amount(substitute(raw, arg_type)))
                case ArgType.TEXT:
                    canonical.append(substitute(raw, arg_type))
                case ArgType.TOKEN:
                    canonical.append(parse_token(substitute(raw, arg_type)))
                case ArgType.TOKEN_AMOUNT:
                    # In units of this step's token (checked to come first, see registry.py).
                    token = amount_token(tx.spec, canonical)
                    canonical.append(parse_token_amount(substitute(raw, arg_type), _token_decimals(token), token))
        named = dict(zip((n for n, _ in tx.spec.args), canonical))
        if "token_in" in named and named["token_in"] == named.get("token_out"):
            raise ValidationError("a swap needs two different tokens")
        out.append(replace(tx, args=canonical))
    return out


# ╔═══════════════════════════════════════════════════════════════╗
# ║                           EXECUTION                           ║
# ╚═══════════════════════════════════════════════════════════════╝

def process_txs(txs: list[ProposedTx], handlers: dict[int, Callable]) -> list[Any]:
    """Run READ, PREPARE and DRAFT steps in order. Nothing here signs or sends."""
    outputs: list[Any] = []
    for tx in txs:
        if tx.kind in (Kind.CLARIFY, Kind.EXPLAIN):
            outputs.append(tx.args[0])
            continue
        if tx.fn_idx not in handlers:
            raise ValidationError(f"No handler registered for {tx.fn_name}")
        args = [
            outputs[int(OUT_RE.fullmatch(a).group(1))] if arg_type is ArgType.TX_REF else a
            for a, (_, arg_type) in zip(tx.args, tx.spec.args)
        ]
        outputs.append(handlers[tx.fn_idx](*args))
    return outputs


# ╔═══════════════════════════════════════════════════════════════╗
# ║                      USER APPROVAL (CLI)                      ║
# ╚═══════════════════════════════════════════════════════════════╝

# Also used by server.py to show amounts.
def wei_to_eth(wei: int) -> str:
    return format((Decimal(wei) / Decimal(10**18)).normalize(), "f")


class ApprovalManager:

    def display_transaction(self, prepared_tx: dict, warnings: list[str] | None = None):
        print("""
        ╔═══════════════════════════════════════════════════════════════╗
        ║                     TRANSACTION APPROVAL                      ║
        ╚═══════════════════════════════════════════════════════════════╝
        """)
        print(f"From     : {prepared_tx['from']}")
        print(f"To       : {prepared_tx['to']}")
        print(f"Value    : {wei_to_eth(prepared_tx['value'])} ETH ({prepared_tx['value']} wei)")
        print(f"ChainID  : {prepared_tx['chainId']}")
        print(f"Gas      : {prepared_tx.get('gas')}")
        if "maxFeePerGas" in prepared_tx:
            max_fee = prepared_tx["gas"] * prepared_tx["maxFeePerGas"]
            print(f"Max fee  : {wei_to_eth(max_fee)} ETH")
        for w in warnings or []:
            print(f"WARNING  : {w}")
        print()
        print("<---------------------------|[ --- ]|--------------------------->")

    def request_approval(self, prepared_tx: dict, warnings: list[str] | None = None) -> bool:
        self.display_transaction(prepared_tx, warnings)
        response = input("Do you approve this transaction? (yes/no): ").strip().lower()
        return response == "yes"
