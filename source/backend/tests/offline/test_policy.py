"""PolicyStore (app/policy.py): wallet-signed limits, their format, versioning and enforcement rules."""

import json

import pytest
from eth_account import Account
from eth_account.messages import encode_defunct

from app.policy import DEFAULT_LIMITS, HEADER, PolicyError, PolicyStore, eth_to_wei

OWNER = Account.from_key("0x" + "11" * 32)       # throwaway test keys
STRANGER = Account.from_key("0x" + "22" * 32)
LIMITS = {"per_tx_max_eth": "0.50", "daily_max_eth": "1.00", "typed_confirm_above_eth": "0.01",
          "only_address_book": False, "block_unlimited_approvals": True}


def message(version, limits=LIMITS, header=HEADER):
    return f"{header}\nversion: {version}\n{json.dumps(limits)}"


def sign(acct, msg):
    return acct.sign_message(encode_defunct(text=msg)).signature.to_0x_hex()


def update(store, version, limits=LIMITS, signer=OWNER):
    msg = message(version, limits)
    return store.update(msg, sign(signer, msg))


@pytest.fixture
def store():
    return PolicyStore(owner=OWNER.address)


# ╔═══════════════════════════════════════════════════════════════╗
# ║                     SIGNATURES AND VERSIONS                   ║
# ╚═══════════════════════════════════════════════════════════════╝

def test_defaults_before_any_update(store):
    assert store.version == 1 and store.limits == DEFAULT_LIMITS
    assert store.as_response()["enforced"] is True


def test_owner_can_update_to_the_next_version(store):
    assert update(store, 2) == 2
    assert store.version == 2 and store.limits == LIMITS


def test_signature_from_anyone_else_is_refused(store):
    with pytest.raises(PolicyError) as e:
        update(store, 2, signer=STRANGER)
    assert e.value.status_code == 403 and store.version == 1


@pytest.mark.parametrize("version", [1, 3, 10])
def test_only_exactly_the_next_version_is_accepted(store, version):
    with pytest.raises(PolicyError) as e:
        update(store, version)
    assert e.value.status_code == 409 and store.version == 1


def test_an_old_signed_policy_cannot_be_replayed(store):
    loose = {**LIMITS, "per_tx_max_eth": "5", "daily_max_eth": "10"}
    msg2 = message(2, loose)
    sig2 = sign(OWNER, msg2)
    store.update(msg2, sig2)
    update(store, 3)                                               # the user tightens again
    with pytest.raises(PolicyError):
        store.update(msg2, sig2)                                   # attacker replays v2
    assert store.version == 3 and store.limits == LIMITS


def test_signature_must_cover_the_exact_message(store):
    msg = message(2)
    sig = sign(OWNER, msg)
    tampered = msg.replace('"0.50"', '"50.00"').replace('"1.00"', '"100.00"')
    with pytest.raises(PolicyError):
        store.update(tampered, sig)
    assert store.version == 1


@pytest.mark.parametrize("bad_message", [
    "hello",
    message(2, header="other app policy"),
    message(2).replace("version: 2", "version: two"),
    message(2) + "\nextra line",
])
def test_malformed_messages_are_refused(store, bad_message):
    with pytest.raises(PolicyError):
        store.update(bad_message, sign(OWNER, bad_message))


def test_garbage_signature_is_refused(store):
    with pytest.raises(PolicyError, match="invalid signature"):
        store.update(message(2), "0x1234")


# ╔═══════════════════════════════════════════════════════════════╗
# ║                          LIMITS FORMAT                        ║
# ╚═══════════════════════════════════════════════════════════════╝

@pytest.mark.parametrize("change", [
    {"per_tx_max_eth": 0.5},                                       # number, not a string
    {"per_tx_max_eth": "0.5000000000000000001"},                   # 19 decimals
    {"per_tx_max_eth": "-1"},
    {"per_tx_max_eth": "1e3"},
    {"only_address_book": "no"},                                   # not a bool
    {"daily_max_eth": "0.10"},                                     # daily below per-transaction
])
def test_invalid_limit_values_are_refused(store, change):
    with pytest.raises(PolicyError):
        update(store, 2, {**LIMITS, **change})


def test_missing_or_extra_limit_fields_are_refused(store):
    missing = {k: v for k, v in LIMITS.items() if k != "daily_max_eth"}
    with pytest.raises(PolicyError):
        update(store, 2, missing)
    with pytest.raises(PolicyError):
        update(store, 2, {**LIMITS, "grant_unlimited": True})


def test_eth_to_wei_is_exact():
    assert eth_to_wei("0.1") == 10**17
    assert eth_to_wei("1.000000000000000001") == 10**18 + 1
    assert eth_to_wei("0") == 0


# ╔═══════════════════════════════════════════════════════════════╗
# ║                           ENFORCEMENT                         ║
# ╚═══════════════════════════════════════════════════════════════╝

def failed(store, value_wei, spent_wei=0):
    return [c["name"] for c in store.check(value_wei, spent_wei) if not c["ok"]]


def test_per_transaction_limit_boundary(store):
    per_tx = eth_to_wei(DEFAULT_LIMITS["per_tx_max_eth"])
    assert failed(store, per_tx) == []
    assert len(failed(store, per_tx + 1)) == 1


def test_daily_limit_counts_what_was_already_spent(store):
    daily = eth_to_wei(DEFAULT_LIMITS["daily_max_eth"])
    assert failed(store, 10**17, spent_wei=daily - 10**17) == []
    assert len(failed(store, 10**17, spent_wei=daily - 10**17 + 1)) == 1


def test_only_address_book_allows_saved_contacts_only(store):
    book = {"0xAAAA": "Alice"}
    lookup = book.get
    assert failed(store, 1) == []  # off: anyone
    store.limits = {**store.limits, "only_address_book": True}
    ok = store.check(1, 0, recipient="0xAAAA", contact_for=lookup)
    assert all(c["ok"] for c in ok) and any("address book (Alice)" in c["name"] for c in ok)
    refused = [c["name"] for c in store.check(1, 0, recipient="0xBBBB", contact_for=lookup) if not c["ok"]]
    assert len(refused) == 1 and "not a saved contact" in refused[0]


def test_only_address_book_fails_closed_without_a_lookup(store):
    store.limits = {**store.limits, "only_address_book": True}
    assert any("address-book" in name for name in failed(store, 1))
    assert len([c for c in store.check(1, 0, recipient=None, contact_for=lambda a: "X") if not c["ok"]]) == 1


def test_typed_confirmation_only_above_the_threshold(store):
    threshold = eth_to_wei(DEFAULT_LIMITS["typed_confirm_above_eth"])
    assert store.requires_typed_confirm(threshold) is False
    assert store.requires_typed_confirm(threshold + 1) is True


# ╔═══════════════════════════════════════════════════════════════╗
# ║                           PERSISTENCE                         ║
# ╚═══════════════════════════════════════════════════════════════╝

def test_saved_policy_is_reloaded_and_reverified(tmp_path):
    path = str(tmp_path / "policy.json")
    first = PolicyStore(owner=OWNER.address, path=path)
    update(first, 2)
    again = PolicyStore(owner=OWNER.address, path=path)
    assert again.version == 2 and again.limits == LIMITS and again.load_error is None


def test_policy_file_signed_by_someone_else_is_rejected_on_load(tmp_path):
    path = tmp_path / "policy.json"
    msg = message(2)
    path.write_text(json.dumps({"message": msg, "signature": sign(STRANGER, msg)}))
    store = PolicyStore(owner=OWNER.address, path=str(path))
    assert store.version == 1 and store.limits == DEFAULT_LIMITS and "rejected" in store.load_error


def test_unreadable_policy_file_falls_back_to_defaults(tmp_path):
    path = tmp_path / "policy.json"
    path.write_text("{not json")
    store = PolicyStore(owner=OWNER.address, path=str(path))
    assert store.version == 1 and store.limits == DEFAULT_LIMITS and store.load_error


def test_saved_policy_file_is_private(tmp_path):
    import os
    import stat
    path = str(tmp_path / "policy.json")
    update(PolicyStore(owner=OWNER.address, path=path), 2)
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
