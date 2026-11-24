"""User spending policy (permissions page).

What works:
  * the policy can only be changed by a message SIGNED in the user's wallet
    (EIP-191 personal_sign, recovered here; nothing on-chain, no gas)
  * version must be exactly current + 1 (an old signed policy can't be replayed)
  * limits are read ONLY from the signed message and strictly validated
  * limits are enforced: server.py checks them when a proposal is made, on the review
    screen, and again at authorise time (the actual gate)
  * persisted to Config.policy_file as signed message + signature, re-verified on load

STUB (not implemented yet):
  * only_address_book: no address book exists yet, so enabling it blocks every payment
    (fail closed) rather than being silently ignored
  * block_unlimited_approvals: stored only; there is no ERC-20 approve() action yet
  * grants / standing permissions (see server.py /api/grants)
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import threading
from dataclasses import dataclass, field
from decimal import Decimal

from eth_account import Account
from eth_account.messages import encode_defunct

HEADER = "efw policy update"
ETH_RE = re.compile(r"(0|[1-9][0-9]{0,6})(\.[0-9]{1,18})?")
ETH_FIELDS = ("per_tx_max_eth", "daily_max_eth", "typed_confirm_above_eth")
BOOL_FIELDS = ("only_address_book", "block_unlimited_approvals")

DEFAULT_LIMITS = {
    "per_tx_max_eth": "0.10",
    "daily_max_eth": "0.25",
    "typed_confirm_above_eth": "0.01",
    "only_address_book": False,
    "block_unlimited_approvals": True,
}


class PolicyError(Exception):
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


# Limits are ETH decimal strings, tx values are int wei. Decimal keeps the conversion exact
# (ETH_RE allows at most 18 decimals, so nothing is ever rounded).
def eth_to_wei(eth: str) -> int:
    return int(Decimal(eth) * 10**18)


def _fmt_wei(wei: int) -> str:
    return format((Decimal(wei) / 10**18).normalize(), "f")


@dataclass
class PolicyStore:
    owner: str  # wallet address allowed to sign policy updates
    version: int = 1
    limits: dict = field(default_factory=lambda: dict(DEFAULT_LIMITS))
    path: str | None = None        # signed policy file; None = memory only (tests)
    load_error: str | None = None  # why the saved file was rejected at startup (server.py audits it)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def __post_init__(self):
        if self.path:
            self._load()

    def as_response(self) -> dict:
        return {"file": self.path or "in memory (POLICY_FILE not set)", "version": self.version,
                "limits": dict(self.limits), "enforced": True}

    @staticmethod
    def _parse_limits(raw: str) -> dict:
        try:
            limits = json.loads(raw)
        except json.JSONDecodeError:
            raise PolicyError("limits line is not valid JSON")
        if not isinstance(limits, dict) or set(limits) != set(ETH_FIELDS) | set(BOOL_FIELDS):
            raise PolicyError("limits must contain exactly: " + ", ".join(ETH_FIELDS + BOOL_FIELDS))
        for k in ETH_FIELDS:
            if not isinstance(limits[k], str) or not ETH_RE.fullmatch(limits[k]):
                raise PolicyError(f"{k} must be a decimal ETH string like \"0.10\"")
        for k in BOOL_FIELDS:
            if not isinstance(limits[k], bool):
                raise PolicyError(f"{k} must be true or false")
        if Decimal(limits["daily_max_eth"]) < Decimal(limits["per_tx_max_eth"]):
            raise PolicyError("daily limit cannot be lower than the per-transaction limit")
        return limits

    # Shared by update() and _load(): a policy read from disk must pass exactly the same
    # format and signature checks as one sent by the browser.
    def _verify(self, message: str, signature: str) -> tuple[int, dict]:
        lines = message.split("\n")
        if len(lines) != 3 or lines[0] != HEADER or not re.fullmatch(r"version: [0-9]+", lines[1]):
            raise PolicyError("policy message has the wrong format")
        version = int(lines[1].split(": ")[1])
        limits = self._parse_limits(lines[2])

        try:
            signer = Account.recover_message(encode_defunct(text=message), signature=signature)
        except Exception:
            raise PolicyError("invalid signature")
        if signer.lower() != self.owner.lower():
            raise PolicyError("policy must be signed by your wallet", 403)
        return version, limits

    def update(self, message: str, signature: str) -> int:
        version, limits = self._verify(message, signature)
        with self._lock:
            if version != self.version + 1:
                raise PolicyError("policy version out of date — reload the page", 409)
            self._save(message, signature)  # persist first: memory never runs ahead of the file
            self.version, self.limits = version, limits
        return version

    # ── persistence ─────────────────────────────────────────────────────────
    # Only the signed message + signature are stored and the limits are re-derived on load,
    # so a hand-edited file fails the signature check and DEFAULT_LIMITS are used instead.
    # Known gap: anyone who can write the file can restore an OLDER policy the user signed
    # (rollback); preventing that needs the latest version recorded outside the file.

    def _save(self, message: str, signature: str) -> None:
        if not self.path:
            return
        folder = os.path.dirname(self.path) or "."
        try:
            os.makedirs(folder, exist_ok=True)
            # temp file + atomic rename: a crash never leaves a half-written policy
            fd, tmp = tempfile.mkstemp(dir=folder, prefix=".policy-")
            with os.fdopen(fd, "w") as f:
                json.dump({"message": message, "signature": signature}, f)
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
        try:
            if not isinstance(saved, dict):
                raise PolicyError("not a JSON object")
            self.version, self.limits = self._verify(str(saved.get("message")), str(saved.get("signature")))
        except PolicyError as e:
            self.load_error = f"policy file rejected ({e}) — using defaults"

    # ── enforcement ─────────────────────────────────────────────────────────
    # check() returns rows in the proposal-check format ({"name", "ok"}), so a failed limit
    # shows up as a red row on the chat card with no frontend change.
    # spent_wei = value already committed in the spending window (ProposalStore.spent_since).

    def check(self, value_wei: int, spent_wei: int) -> list[dict]:
        with self._lock:
            limits, version = dict(self.limits), self.version
        per_tx, daily = eth_to_wei(limits["per_tx_max_eth"]), eth_to_wei(limits["daily_max_eth"])
        checks = [
            {"name": f"within max per transaction ({limits['per_tx_max_eth']} ETH, policy v{version})",
             "ok": value_wei <= per_tx},
            {"name": f"within max per day ({limits['daily_max_eth']} ETH, "
                     f"{_fmt_wei(spent_wei)} ETH used in the last 24 h)",
             "ok": spent_wei + value_wei <= daily},
        ]
        if limits["only_address_book"]:
            # Fail closed: the setting promises a restriction that cannot be checked yet.
            checks.append({"name": "only address-book recipients — no address book yet, "
                                   "turn this setting off to pay anyone", "ok": False})
        return checks

    def requires_typed_confirm(self, value_wei: int) -> bool:
        # At or below the threshold, MetaMask's own confirmation is the only prompt.
        with self._lock:
            return value_wei > eth_to_wei(self.limits["typed_confirm_above_eth"])
