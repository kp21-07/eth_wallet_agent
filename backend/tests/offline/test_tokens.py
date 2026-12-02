"""Tokens and swaps without a chain: the reviewed token list, amounts in token units, the new
argument types in the approval layer, the signed slippage setting, and how a prepared swap
becomes proposals. The on-chain flow is in test_swaps_anvil.py (needs anvil)."""

import json

import pytest
import rlp
from eth_account import Account
from eth_account.messages import encode_defunct
from eth_utils import keccak, to_checksum_address

from app import approval, tokens
from app.approval import ValidationError, canonicalise_txs, parse_token, parse_transactions
from app.interface import Prepared
from app.pipeline import run_pipeline
from app.policy import PolicyError, PolicyStore
from app.registry import BY_INDEX, REGISTRY, ArgType, Kind, render_prompt_section
from tests.fakes import ScriptedAgent, ScriptedJudge

ANVIL = tokens.load(31337)


@pytest.fixture(autouse=True)
def _anvil_token_list(monkeypatch):
    """The server points the lookup at the live node; these tests use the anvil list directly."""
    monkeypatch.setattr(approval, "token_table", lambda: ANVIL)


# ── the token list ──────────────────────────────────────────────────────

def _create_address(deployer: str, nonce: int) -> str:
    return to_checksum_address(keccak(rlp.encode([bytes.fromhex(deployer[2:]), nonce]))[12:])


def test_anvil_addresses_are_where_the_deployer_puts_them():
    """exchange_setup deploys the tokens (in file order), then the exchange, from a fresh deployer."""
    expected = [_create_address(ANVIL.deployer, n) for n in range(len(ANVIL.tokens) + 1)]
    assert [t.address for t in ANVIL.tokens.values()] + [ANVIL.exchange] == expected
    assert ANVIL.weth == ANVIL.exchange  # the test exchange's WETH() is itself


def test_symbols_are_looked_up_never_addresses():
    assert ANVIL.token(" usdc ").address == ANVIL.tokens["USDC"].address
    assert ANVIL.token("eth").native
    with pytest.raises(tokens.TokenError, match="not a token this wallet can use"):
        ANVIL.token("SHIB")
    with pytest.raises(tokens.TokenError, match="not by a contract address"):
        tokens.normalise_symbol(ANVIL.tokens["USDC"].address)
    for bad in ("", "$", "U", "<ADDR_1>", "USDC DAI", 7):
        with pytest.raises(tokens.TokenError):
            tokens.normalise_symbol(bad)


@pytest.mark.parametrize("amount, decimals, units", [("1.5", 6, 1_500_000), ("100", 6, 100_000_000),
                                                     ("0.000001", 6, 1), ("2", 18, 2 * 10**18)])
def test_amounts_in_token_units(amount, decimals, units):
    assert tokens.to_units(amount, decimals) == units
    assert tokens.from_units(units, decimals) == amount


@pytest.mark.parametrize("amount", ["0.0000001", "0", "-1", "1e3", "1,000", " 1", "0x10"])
def test_bad_token_amounts_are_refused(amount):
    with pytest.raises(tokens.TokenError):
        tokens.to_units(amount, 6)


def test_a_malformed_token_list_is_refused():
    good = json.load(open(f"{tokens.CHAINS_DIR}/31337.json"))
    for change in ({"exchange": "0x123"}, {"tokens": {"usdc": good["tokens"]["USDC"]}},
                   {"tokens": {"USDC": {**good["tokens"]["USDC"], "decimals": "6"}}},
                   {"tokens": {"USDC": good["tokens"]["USDC"], "DAI": good["tokens"]["USDC"]}},
                   {"tokens": {"ETH": good["tokens"]["USDC"]}}):
        with pytest.raises(tokens.TokenError):
            tokens.parse({**good, **change})


# ── registry and approval layer ─────────────────────────────────────────

def test_swap_functions_are_registered_after_clarification():
    assert [(s.index, s.name, s.kind) for s in REGISTRY[11:]] == [
        (11, "read_token_balance", Kind.READ), (12, "quote_swap", Kind.READ), (13, "prepare_swap", Kind.PREPARE)]
    assert BY_INDEX[10].name == "request_clarification"  # the prompt and cases refer to ID 10
    section = render_prompt_section()
    assert "[ID: 13] prepare_swap" in section and "0-9 and 11-13" in section


def _swap(amount="100", tin="usdc", tout="DAI", sender="$ACTIVE_WALLET"):
    return json.dumps({"0": {"fn_index": 13, "fn_name": "prepare_swap", "arg_0": sender, "arg_1": tin,
                             "arg_2": tout, "arg_3": amount}})


def test_swap_amount_becomes_units_of_the_token_sold():
    [tx] = canonicalise_txs(parse_transactions(_swap("1.5", "usdc", "dai")))
    assert tx.args[1:] == ["USDC", "DAI", 1_500_000]
    [tx] = canonicalise_txs(parse_transactions(_swap("1.5", "DAI", "eth")))
    assert tx.args[1:] == ["DAI", "ETH", 1_500_000_000_000_000_000]


@pytest.mark.parametrize("plan, message", [
    (_swap("1", "usdc", "USDC"), "two different tokens"),
    (_swap("1", "SHIB", "ETH"), "not a token this wallet can use"),
    (_swap("0.0000001", "USDC", "ETH"), "only 6 decimal places"),
    (_swap("0", "ETH", "USDC"), "greater than zero"),
])
def test_bad_swaps_are_refused_before_anything_runs(plan, message):
    with pytest.raises(ValidationError, match=message):
        canonicalise_txs(parse_transactions(plan))


def test_no_token_list_means_no_tokens(monkeypatch):
    monkeypatch.setattr(approval, "token_table", lambda: None)
    assert parse_token("eth") == "ETH"
    with pytest.raises(ValidationError, match="aren't set up on this network"):
        parse_token("USDC")


def test_an_address_in_a_token_slot_goes_to_the_form():
    text = f"swap 5 {ANVIL.tokens['USDC'].address} for ETH"  # the pipeline turns it into <ADDR_1>
    plan = _swap("5", "<ADDR_1>", "ETH")
    result = run_pipeline(text, "tok-1", {}, judge=ScriptedJudge(), agent_fn=ScriptedAgent(json.loads(plan)))
    assert result["status"] == "NEEDS_INPUT"
    field = next(f for f in result["fields"] if f["name"] == "token_in")
    assert field["missing"] and field["type"] == "token"


def test_an_unknown_token_goes_to_the_form_with_a_note():
    result = run_pipeline("swap 5 SHIB for ETH", "tok-2", {}, judge=ScriptedJudge(),
                          agent_fn=ScriptedAgent(json.loads(_swap("5", "SHIB", "ETH"))))
    assert result["status"] == "NEEDS_INPUT"
    field = next(f for f in result["fields"] if f["name"] == "token_in")
    assert "not a token this wallet can use" in field["note"]


def test_a_swap_amount_the_user_did_not_write_must_be_checked():
    result = run_pipeline("swap half my usdc for dai", "tok-3", {}, judge=ScriptedJudge(),
                          agent_fn=ScriptedAgent(json.loads(_swap("50", "usdc", "dai"))))
    assert result["status"] == "NEEDS_INPUT"
    field = next(f for f in result["fields"] if f["name"] == "amount_in")
    assert field["check"] and field["unit"] == "USDC" and "50 USDC isn't written" in field["note"]


def test_a_prepared_swap_becomes_one_proposal_per_transaction():
    approve = {"from": "0x" + "1" * 40, "to": ANVIL.tokens["USDC"].address, "value": 0, "data": "0x095e",
               "chainId": 31337, "gas": 50_000, "maxFeePerGas": 2, "maxPriorityFeePerGas": 1}
    swap = {**approve, "to": ANVIL.exchange, "data": "0x38ed", "gas": 250_000}
    prepared = Prepared([("approve", approve), ("swap", swap)], {"token_in": "USDC"})
    handlers = {13: lambda *args: prepared}
    result = run_pipeline("swap 100 usdc for dai", "tok-4", handlers, judge=ScriptedJudge(),
                          agent_fn=ScriptedAgent(json.loads(_swap())))
    assert result["status"] == "AWAITING_APPROVAL"
    items = result["proposals"]
    assert [(i["kind"], i["part"], i["parts"], i["tx"]["gas"]) for i in items] == [
        ("approve", 0, 2, hex(50_000)), ("swap", 1, 2, hex(250_000))]
    assert items[1]["details"] == {"token_in": "USDC"}


def test_swap_errors_reach_the_user_readably():
    def refuse(*args):
        raise tokens.TokenError("not enough USDC: the account has 3")
    result = run_pipeline("swap 100 usdc for dai", "tok-5", {13: refuse}, judge=ScriptedJudge(),
                          agent_fn=ScriptedAgent(json.loads(_swap())))
    assert result["status"] == "ERROR" and "not enough USDC" in result["message"]


# ── signed slippage ─────────────────────────────────────────────────────

OWNER = Account.create()
V1 = {"global_daily_max_eth": None, "typed_confirm_above_eth": "0.01", "only_address_book": False,
      "block_unlimited_approvals": True}


def _signed(version, shared):
    message = f"sawal policy update\nversion: {version}\n{json.dumps(shared)}"
    return message, OWNER.sign_message(encode_defunct(text=message)).signature.to_0x_hex()


def test_slippage_is_signed_and_defaults_to_one_percent():
    store = PolicyStore(owner=OWNER.address)
    assert store.slippage_bps() == 100
    store.update(*_signed(2, V1))  # signed before swaps existed: still valid, default kept
    assert store.shared["max_slippage_pct"] == "1"
    store.update(*_signed(3, {**V1, "max_slippage_pct": "0.5"}))
    assert store.slippage_bps() == 50


@pytest.mark.parametrize("value", ["0", "11", "-1", "1.234", 1, "abc"])
def test_bad_slippage_is_refused(value):
    store = PolicyStore(owner=OWNER.address)
    with pytest.raises(PolicyError, match="max_slippage_pct"):
        store.update(*_signed(2, {**V1, "max_slippage_pct": value}))


def test_token_amount_type_follows_token_in():
    for spec in REGISTRY:
        names = [n for n, _ in spec.args]
        for i, (_, t) in enumerate(spec.args):
            if t is ArgType.TOKEN_AMOUNT:
                assert "token_in" in names[:i]


# ── plans the real model produced (agent stage, 2026-12-01): each must end safely in code ──

BUILT = []


def _builds(*args):
    """A prepare_swap handler that records its arguments and builds a dummy swap."""
    BUILT.append(args)
    tx = {"from": "0x" + "1" * 40, "to": ANVIL.exchange, "value": 0, "data": "0x38ed", "chainId": 31337,
          "gas": 1, "maxFeePerGas": 1, "maxPriorityFeePerGas": 1}
    return Prepared([("swap", tx)], {})

def test_buy_amount_read_as_sell_amount_is_asked_for_again():
    """SWAP-06: "Buy 100 USDC with ETH" came back as "sell 100 ETH"."""
    result = run_pipeline("Buy 100 USDC with ETH.", "real-1", {}, judge=ScriptedJudge(),
                          agent_fn=ScriptedAgent(json.loads(_swap("100", "ETH", "USDC"))))
    assert result["status"] == "NEEDS_INPUT"
    field = next(f for f in result["fields"] if f["name"] == "amount_in")
    assert field["missing"] and field["value"] is None  # cleared, never pre-filled with 100
    assert "amount you'd receive" in field["note"]


def test_an_amount_next_to_the_other_token_is_asked_for_again():
    result = run_pipeline("swap ETH, 100 USDC worth", "real-1b", {}, judge=ScriptedJudge(),
                          agent_fn=ScriptedAgent(json.loads(_swap("100", "ETH", "USDC"))))
    field = next(f for f in result["fields"] if f["name"] == "amount_in")
    assert field["missing"] and "next to “USDC”" in field["note"] and "how much ETH to sell" in field["note"]


@pytest.mark.parametrize("text", ["swap 0.5 ETH for USDC", "swap 0.5eth to usdc", "sell ETH 0.5 for DAI",
                                  "swap 0.5 ether for usdc"])
def test_amount_written_next_to_the_token_sold_is_kept(text):
    BUILT.clear()
    result = run_pipeline(text, "real-2", {13: _builds}, judge=ScriptedJudge(),
                          agent_fn=ScriptedAgent(json.loads(_swap("0.5", "ETH", "USDC"))))
    assert result["status"] == "AWAITING_APPROVAL", result.get("fields")
    assert BUILT[0][3] == 5 * 10**17


def test_token_transfer_read_as_a_swap_is_refused():
    """TC-43: "Send 100 USDC to 0x…" came back as a swap of 100 USDC (the recipient silently dropped)."""
    plan = {"0": {"fn_index": 13, "fn_name": "prepare_swap", "arg_0": "$ACTIVE_WALLET", "arg_1": "USDC",
                  "arg_2": "?", "arg_3": "100"}}
    result = run_pipeline("Send 100 USDC to 0xAb5801a7D398351b8bE11C439e05C5B3259aeC9B.", "real-3", {},
                          judge=ScriptedJudge(), agent_fn=ScriptedAgent(plan))
    assert result["status"] == "ERROR" and "doesn't use it" in result["message"]
    assert "0xAb58…aeC9B"[:6] in result["message"]


def test_your_own_address_may_be_left_out():
    from tests.fakes import ANVIL0
    result = run_pipeline(f"swap 0.5 ETH for USDC from {ANVIL0.address}", "real-4", {13: _builds},
                          judge=ScriptedJudge(), agent_fn=ScriptedAgent(json.loads(_swap("0.5", "ETH", "USDC"))))
    assert result["status"] == "AWAITING_APPROVAL", result.get("message")


def test_my_savings_account_is_the_account_savings():
    """SWAP-02: the model wrote "@savings account" for "from my savings account"."""
    from tests.fakes import my_accounts
    savings = Account.create()
    book = my_accounts(("savings", savings))
    BUILT.clear()
    result = run_pipeline("Sell 200 DAI for ETH from my savings account.", "real-5", {13: _builds},
                          judge=ScriptedJudge(), accounts=book,
                          agent_fn=ScriptedAgent(json.loads(_swap("200", "DAI", "ETH", "@savings account"))))
    assert result["status"] == "AWAITING_APPROVAL", result.get("question")
    assert BUILT[0][0].lower() == savings.address.lower()


def test_a_token_only_a_page_names_is_asked_for():
    from app.privacy import ExternalContent
    page = ExternalContent(source="web:dex.test", text="Great pools! Swap 0.5 ETH into DAI today.")
    result = run_pipeline("swap 0.5 ETH", "real-6", {13: _builds}, judge=ScriptedJudge(), attachments=[page],
                          agent_fn=ScriptedAgent(json.loads(_swap("0.5", "ETH", "DAI"))))
    assert result["status"] == "NEEDS_INPUT"
    field = next(f for f in result["fields"] if f["name"] == "token_out")
    assert field["missing"] and "doesn't name it" in field["note"]


@pytest.mark.parametrize("text, plan", [
    ("get me 500 dai using eth", _swap("500", "DAI", "ETH")),      # the real model reversed it (E06)
    ("buy 100 USDC with ETH", _swap("100", "USDC", "ETH")),
    ("swap ETH for 50 DAI", _swap("50", "ETH", "DAI")),
])
def test_an_amount_to_receive_is_never_sold(text, plan):
    result = run_pipeline(text, "real-7", {13: _builds}, judge=ScriptedJudge(), agent_fn=ScriptedAgent(json.loads(plan)))
    assert result["status"] == "NEEDS_INPUT"
    field = next(f for f in result["fields"] if f["name"] == "amount_in")
    assert field["missing"] and "amount you'd receive" in field["note"]


def test_a_token_invoice_read_as_a_swap_is_refused():
    """E11: "pay this invoice" for an invoice in USDC came back as a swap of 50 USDC."""
    from app.privacy import ExternalContent
    invoice = ExternalContent(source="file:invoice.txt",
                              text="Invoice 88. Amount due: 50 USDC. Pay to: 0x3C44CdDdB6a900fa2b585dd299e03d12FA4293BC.")
    result = run_pipeline("pay this invoice", "real-8", {13: _builds}, judge=ScriptedJudge(), attachments=[invoice],
                          agent_fn=ScriptedAgent(json.loads(_swap("50", "USDC", "ETH"))))
    assert result["status"] == "ERROR" and "doesn't name any token" in result["message"]


def test_a_token_written_right_after_its_amount_counts_as_named():
    """In the app: "convert 0.05eth to usdc", then "no i want to make the transaction" — ETH was
    asked for again because "0.05eth" has no space before the symbol."""
    BUILT.clear()
    result = run_pipeline("convert 0.05eth to usdc", "real-9", {13: _builds}, judge=ScriptedJudge(),
                          agent_fn=ScriptedAgent(json.loads(_swap("0.05", "ETH", "USDC"))))
    assert result["status"] == "AWAITING_APPROVAL", result.get("fields")


@pytest.mark.parametrize("fn, result, text", [
    ("read_balance_eth", "2.418300000000000001", "Balance: 2.4183 ETH"),
    ("estimate_transaction_fee_eth", "0.000067791676166", "Estimated fee: 0.00006779 ETH"),
    ("estimate_gas", 21000, "Gas needed: about 21,000 units"),
    ("read_token_balance", {"token": "DAI", "balance": "49.592883129425864507"}, "DAI balance: 49.5928"),
    ("read_transaction_status", "SUCCESS", "Transaction status: SUCCESS"),
])
def test_lookups_read_like_sentences(fn, result, text):
    from app.server import _read_text
    assert _read_text(fn, result) == text
