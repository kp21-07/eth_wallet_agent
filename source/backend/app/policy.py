"""User spending policy (settings page).

Every change is a message signed in the user's wallet (EIP-191 personal_sign, no gas), with
version = current + 1 so an old one can't be replayed. Limits come only from signed messages.
Enforced in server.py at proposal time, on the review screen and at authorise (the real gate).
Saved as message + signature and re-verified on load.

Two kinds of signed message:
  * account limits ("sawal account limits"): max per transaction and max per 24 h for ONE of your
    accounts, signed by that account. An account that never signed any uses DEFAULT_ACCOUNT.
  * shared settings ("sawal policy update"): an optional total per 24 h across all accounts, the
    typed-confirmation threshold, the two switches and the swap slippage; signed by any of your
    accounts.
The one-wallet format ("sawal policy update" with per_tx / daily in it) is also accepted: its
amounts become the limits of the account that signed it.

only_address_book: a payment is allowed only if its recipient is a saved contact or one of your
own accounts, looked up again at every check, so removing a contact blocks a pending payment.

max_slippage_pct: how far below the quoted price a swap may still go through (the minimum
received is set from it when the swap is built). Shared settings in the older format don't
have it: they keep the default. Swaps and token transfers count toward the ETH limits (and the
typed-confirmation threshold) at the ETH worth of what they sell or send.

Limitations:
  * block_unlimited_approvals is stored only (so signed policies stay valid): the only approvals
    this wallet builds are for the exact amount of one swap, never unlimited, so there is nothing
    for it to switch, and the settings page doesn't show it
  * no standing permissions ("grants"): every payment is authorised on its own
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal

from eth_account import Account
from eth_account.messages import encode_defunct

HEADER = "sawal policy update"           # shared settings (and the one-wallet format)
ACCOUNT_HEADER = "sawal account limits"  # one account's amounts
# Headers of the project's old name ("efw"): still accepted, so nobody has to re-sign.
OLD_HEADERS = {HEADER: "efw policy update", ACCOUNT_HEADER: "efw account limits"}


def _is_header(line: str, header: str) -> bool:
    return line in (header, OLD_HEADERS[header])
ETH_RE = re.compile(r"(0|[1-9][0-9]{0,6})(\.[0-9]{1,18})?")

ACCOUNT_FIELDS = ("per_tx_max_eth", "daily_max_eth")
BOOL_FIELDS = ("only_address_book", "block_unlimited_approvals")
SHARED_FIELDS_V1 = ("global_daily_max_eth", "typed_confirm_above_eth", *BOOL_FIELDS)  # older, no slippage
SHARED_FIELDS = (*SHARED_FIELDS_V1, "max_slippage_pct")
SLIPPAGE_RE = re.compile(r"(0|[1-9][0-9]?)(\.[0-9]{1,2})?")
DEFAULT_SLIPPAGE_PCT = "1"
ETH_FIELDS = ("per_tx_max_eth", "daily_max_eth", "typed_confirm_above_eth")  # the one-wallet format's amounts
LEGACY_FIELDS = (*ETH_FIELDS, *BOOL_FIELDS)

DEFAULT_ACCOUNT = {"per_tx_max_eth": "0.10", "daily_max_eth": "0.25"}
DEFAULT_SHARED = {"global_daily_max_eth": None,  # None = no total across accounts
                  "typed_confirm_above_eth": "0.01", "only_address_book": False,
                  "block_unlimited_approvals": True, "max_slippage_pct": DEFAULT_SLIPPAGE_PCT}
# One account's full view in the one-wallet shape (the primary's, see PolicyStore.limits).
DEFAULT_LIMITS = {**DEFAULT_ACCOUNT, "typed_confirm_above_eth": "0.01",
                  "only_address_book": False, "block_unlimited_approvals": True}


class PolicyError(Exception):
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


# Limits are ETH strings, tx values are int wei. Decimal keeps this exact (max 18 decimals).
def eth_to_wei(eth: str) -> int:
    return int(Decimal(eth) * 10**18)


def _fmt_wei(wei: int) -> str:
    return format((Decimal(wei) / 10**18).normalize(), "f")


def _eth(limits: dict, key: str) -> None:
    if not isinstance(limits[key], str) or not ETH_RE.fullmatch(limits[key]):
        raise PolicyError(f"{key} must be a decimal ETH string like \"0.10\"")


def _parse_json(raw: str) -> dict:
    try:
        limits = json.loads(raw)
    except json.JSONDecodeError:
        raise PolicyError("limits line is not valid JSON")
    if not isinstance(limits, dict):
        raise PolicyError("limits must be a JSON object")
    return limits


def _check_account_limits(limits: dict) -> dict:
    if set(limits) != set(ACCOUNT_FIELDS):
        raise PolicyError("account limits must contain exactly: " + ", ".join(ACCOUNT_FIELDS))
    for k in ACCOUNT_FIELDS:
        _eth(limits, k)
    if Decimal(limits["daily_max_eth"]) < Decimal(limits["per_tx_max_eth"]):
        raise PolicyError("daily limit cannot be lower than the per-transaction limit")
    return limits


def _check_slippage(limits: dict) -> None:
    value = limits["max_slippage_pct"]
    if not isinstance(value, str) or not SLIPPAGE_RE.fullmatch(value) or not 0 < Decimal(value) <= 10:
        raise PolicyError("max_slippage_pct must be a percentage between 0.01 and 10, like \"1\"")


def _check_bools(limits: dict) -> None:
    for k in BOOL_FIELDS:
        if not isinstance(limits[k], bool):
            raise PolicyError(f"{k} must be true or false")


@dataclass
class _Account:
    limits: dict
    version: int = 1  # 1 = defaults, never signed


@dataclass
class PolicyStore:
    owner: str  # the default account: signs when you have no accounts yet (Config.active_wallet)
    version: int = 1                # shared settings version
    shared: dict = field(default_factory=lambda: dict(DEFAULT_SHARED))
    path: str | None = None         # signed policy file; None = memory only (tests)
    load_error: str | None = None   # why (part of) the saved file was rejected at startup
    # address -> True if it is (or was) one of your accounts; may sign. Set by server.py.
    is_owner: Callable[[str], bool] | None = None
    # -> the account used when a request names no sender (your primary). Set by server.py.
    default_account: Callable[[], str] | None = None
    _accounts: dict = field(default_factory=dict, repr=False)   # lower(address) -> _Account
    _docs: dict = field(default_factory=lambda: {"shared": None, "legacy": None, "accounts": {}}, repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def __post_init__(self):
        if self.path:
            self._load()

    # ── who may sign, which account is meant ────────────────────────────────

    def _may_sign(self, address: str) -> bool:
        if self.is_owner is not None:
            return self.is_owner(address)
        return address.lower() == self.owner.lower()

    def _default(self) -> str:
        return (self.default_account() if self.default_account else None) or self.owner

    def account_limits(self, address: str | None) -> tuple[dict, int]:
        """(limits, version) for one account; DEFAULT_ACCOUNT if it never signed any."""
        with self._lock:
            acct = self._accounts.get(str(address or self._default()).lower())
            return (dict(acct.limits), acct.version) if acct else (dict(DEFAULT_ACCOUNT), 1)

    # The one-account view (tests, as_response): the default account's amounts + shared.
    @property
    def limits(self) -> dict:
        acct, _ = self.account_limits(None)
        with self._lock:
            return {**acct, **{k: self.shared[k] for k in ("typed_confirm_above_eth", *BOOL_FIELDS)}}

    @limits.setter
    def limits(self, value: dict) -> None:  # tests only: set without a signature
        with self._lock:
            key = self._default().lower()
            current = self._accounts.get(key, _Account(dict(DEFAULT_ACCOUNT)))
            current.limits = {**current.limits, **{k: value[k] for k in ACCOUNT_FIELDS if k in value}}
            self._accounts[key] = current
            self.shared = {**self.shared, **{k: value[k] for k in SHARED_FIELDS if k in value}}

    def as_response(self) -> dict:
        with self._lock:
            accounts = {a: {"limits": dict(x.limits), "version": x.version, "signed": x.version > 1}
                        for a, x in self._accounts.items()}
            shared, version = dict(self.shared), self.version
        return {"file": self.path or "in memory (POLICY_FILE not set)", "version": version,
                "limits": self.limits, "shared": shared, "accounts": accounts,
                "default_account_limits": dict(DEFAULT_ACCOUNT), "enforced": True}

    # ── checking a signed message ───────────────────────────────────────────

    @staticmethod
    def _signer(message: str, signature: str) -> str:
        try:
            return Account.recover_message(encode_defunct(text=message), signature=signature)
        except Exception:
            raise PolicyError("invalid signature")

    def _verify(self, message: str, signature: str) -> dict:
        """-> {"kind": "shared"|"legacy"|"account", "version", "limits", "signer", "account"?}"""
        lines = message.split("\n")
        if len(lines) == 3 and _is_header(lines[0], HEADER) and re.fullmatch(r"version: [0-9]+", lines[1]):
            version, limits = int(lines[1].split(": ")[1]), _parse_json(lines[2])
            if set(limits) == set(LEGACY_FIELDS):
                kind = "legacy"
                for k in ETH_FIELDS:
                    _eth(limits, k)
                _check_bools(limits)
                _check_account_limits({k: limits[k] for k in ACCOUNT_FIELDS})
            elif set(limits) in (set(SHARED_FIELDS), set(SHARED_FIELDS_V1)):
                kind = "shared"
                _eth(limits, "typed_confirm_above_eth")
                if limits["global_daily_max_eth"] is not None:
                    _eth(limits, "global_daily_max_eth")
                _check_bools(limits)
                if "max_slippage_pct" in limits:
                    _check_slippage(limits)
            else:
                raise PolicyError("limits must contain exactly: " + ", ".join(SHARED_FIELDS))
            signer = self._signer(message, signature)
            if not self._may_sign(signer):
                raise PolicyError("policy must be signed by one of your accounts", 403)
            return {"kind": kind, "version": version, "limits": limits, "signer": signer}
        if (len(lines) == 4 and _is_header(lines[0], ACCOUNT_HEADER) and lines[1].startswith("account: ")
                and re.fullmatch(r"version: [0-9]+", lines[2])):
            account = lines[1][len("account: "):]
            limits = _check_account_limits(_parse_json(lines[3]))
            signer = self._signer(message, signature)
            if signer.lower() != account.lower():
                raise PolicyError("an account's limits must be signed by that account", 403)
            if not self._may_sign(signer):
                raise PolicyError("this address is not one of your accounts", 403)
            return {"kind": "account", "version": int(lines[2].split(": ")[1]), "limits": limits,
                    "signer": signer, "account": account}
        raise PolicyError("policy message has the wrong format")

    def _apply(self, v: dict, message: str, signature: str) -> None:
        """Put a verified message into memory and the saved documents (lock held)."""
        if v["kind"] == "account":
            self._accounts[v["account"].lower()] = _Account(v["limits"], v["version"])
            self._docs["accounts"][v["account"].lower()] = {"message": message, "signature": signature}
            return
        self.version = v["version"]
        if v["kind"] == "legacy":
            self.shared = {"global_daily_max_eth": None, "max_slippage_pct": DEFAULT_SLIPPAGE_PCT,
                           **{k: v["limits"][k] for k in ("typed_confirm_above_eth", *BOOL_FIELDS)}}
            key = v["signer"].lower()
            if key not in self._docs["accounts"]:  # a newer per-account message wins
                acct_version = self._accounts.get(key, _Account({})).version
                self._accounts[key] = _Account({k: v["limits"][k] for k in ACCOUNT_FIELDS},
                                               max(acct_version, 2))
            self._docs["legacy"] = {"message": message, "signature": signature}
            self._docs["shared"] = None
        else:
            self.shared = {"max_slippage_pct": DEFAULT_SLIPPAGE_PCT, **v["limits"]}
            self._docs["shared"] = {"message": message, "signature": signature}

    def update(self, message: str, signature: str) -> int:
        v = self._verify(message, signature)
        with self._lock:
            if v["kind"] == "account":
                current = self._accounts.get(v["account"].lower())
                if v["version"] != (current.version if current else 1) + 1:
                    raise PolicyError("policy version out of date — reload the page", 409)
            elif v["version"] != self.version + 1:
                raise PolicyError("policy version out of date — reload the page", 409)
            before = json.dumps(self._docs)
            saved = (dict(self._accounts), self.version, dict(self.shared))
            self._apply(v, message, signature)
            try:
                self._save()  # persist first: if it fails, memory is put back
            except PolicyError:
                self._docs = json.loads(before)
                self._accounts, self.version, self.shared = saved
                raise
        return v["version"]

    # ╔═══════════════════════════════════════════════════════════════╗
    # ║                          PERSISTENCE                          ║
    # ╚═══════════════════════════════════════════════════════════════╝

    # Only messages + signatures are stored; a hand-edited file fails the signature check.
    # Known gap: whoever can write the file can restore an older policy the user signed.

    def _save(self) -> None:
        if not self.path:
            return
        folder = os.path.dirname(self.path) or "."
        try:
            os.makedirs(folder, exist_ok=True)
            # temp file + rename: a crash never leaves a half-written policy
            fd, tmp = tempfile.mkstemp(dir=folder, prefix=".policy-")
            with os.fdopen(fd, "w") as f:
                json.dump(self._docs, f)
                f.flush()
                os.fsync(f.fileno())
            os.chmod(tmp, 0o600)
            os.replace(tmp, self.path)
        except OSError as e:
            raise PolicyError(f"could not save the policy file: {e.strerror}", 500)

    def _load(self) -> None:
        try:
            with open(self.path) as f:
                saved = json.load(f)
        except FileNotFoundError:
            return  # first run: keep the defaults
        except (OSError, json.JSONDecodeError) as e:
            self.load_error = f"policy file unreadable ({e.__class__.__name__}) — using defaults"
            return
        if isinstance(saved, dict) and "message" in saved:  # a one-wallet file (single message)
            saved = {"legacy": saved}
        if not isinstance(saved, dict):
            self.load_error = "policy file rejected (not a JSON object) — using defaults"
            return
        docs = [saved.get("legacy"), saved.get("shared"), *(saved.get("accounts") or {}).values()]
        errors = []
        for doc in docs:
            if not doc:
                continue
            try:
                if not isinstance(doc, dict):
                    raise PolicyError("not a JSON object")
                message, signature = str(doc.get("message")), str(doc.get("signature"))
                v = self._verify(message, signature)
                with self._lock:
                    self._apply(v, message, signature)
            except PolicyError as e:
                errors.append(str(e))
        if errors:
            self.load_error = f"policy file rejected ({'; '.join(errors)}) — using defaults for that part"

    # ╔═══════════════════════════════════════════════════════════════╗
    # ║                          ENFORCEMENT                          ║
    # ╚═══════════════════════════════════════════════════════════════╝

    # Returns proposal-check rows ({"name", "ok"}): a failed limit shows as a red row on the card.
    # spent_wei = value the SENDING account already committed in the spending window;
    # spent_all_wei = the same across all accounts (for the optional total).
    # contact_for(address) -> a saved contact's or your own account's name, or None; without it
    # (or a recipient) the address-book rule fails closed.

    def check(self, value_wei: int, spent_wei: int, recipient: str | None = None,
              contact_for: Callable[[str], str | None] | None = None, sender: str | None = None,
              spent_all_wei: int | None = None, sender_name: str | None = None) -> list[dict]:
        acct, acct_version = self.account_limits(sender)
        with self._lock:
            shared, version = dict(self.shared), self.version
        per_tx, daily = eth_to_wei(acct["per_tx_max_eth"]), eth_to_wei(acct["daily_max_eth"])
        whose = f"{sender_name}: " if sender_name else ""
        signed = f"signed v{acct_version}" if acct_version > 1 else "default"
        checks = [
            {"name": f"within max per transaction ({whose}{acct['per_tx_max_eth']} ETH, {signed})",
             "ok": value_wei <= per_tx},
            {"name": f"within max per day ({whose}{acct['daily_max_eth']} ETH, "
                     f"{_fmt_wei(spent_wei)} ETH used in the last 24 h)",
             "ok": spent_wei + value_wei <= daily},
        ]
        if shared["global_daily_max_eth"] is not None:
            spent_all = spent_wei if spent_all_wei is None else spent_all_wei
            checks.append({"name": f"within the total per day for all accounts ({shared['global_daily_max_eth']} "
                                   f"ETH, {_fmt_wei(spent_all)} ETH used, policy v{version})",
                           "ok": spent_all + value_wei <= eth_to_wei(shared["global_daily_max_eth"])})
        if shared["only_address_book"]:
            name = contact_for(recipient) if recipient and contact_for else None
            checks.append({"name": f"recipient is in your address book ({name})" if name else
                                   "only address-book recipients — this address is not a saved contact; "
                                   "add it in settings or turn this setting off",
                           "ok": name is not None})
        return checks

    def slippage_bps(self) -> int:
        """The signed slippage as basis points (1% -> 100), for building swaps."""
        with self._lock:
            return int(Decimal(self.shared.get("max_slippage_pct") or DEFAULT_SLIPPAGE_PCT) * 100)

    def requires_typed_confirm(self, value_wei: int) -> bool:
        # At or below the threshold, MetaMask's own confirmation is the only prompt.
        with self._lock:
            return value_wei > eth_to_wei(self.shared["typed_confirm_above_eth"])
