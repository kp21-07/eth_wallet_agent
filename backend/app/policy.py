"""User spending policy (permissions page).

What works:
  * the policy can only be changed by a message SIGNED in the user's wallet
    (EIP-191 personal_sign, recovered here; nothing on-chain, no gas)
  * version must be exactly current + 1 (an old signed policy can't be replayed)
  * limits are read ONLY from the signed message and strictly validated

STUB (not implemented yet):
  * limits are stored but NOT enforced by the approval layer
  * kept in memory (resets on restart), not written to a file
  * grants / standing permissions (see server.py /api/grants)
"""

from __future__ import annotations

import json
import re
import threading
from dataclasses import dataclass, field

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


@dataclass
class PolicyStore:
    owner: str  # wallet address allowed to sign policy updates
    version: int = 1
    limits: dict = field(default_factory=lambda: dict(DEFAULT_LIMITS))
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def as_response(self) -> dict:
        return {"file": "in memory (not persisted yet)", "version": self.version, "limits": dict(self.limits),
                "enforced": False}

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
        from decimal import Decimal
        if Decimal(limits["daily_max_eth"]) < Decimal(limits["per_tx_max_eth"]):
            raise PolicyError("daily limit cannot be lower than the per-transaction limit")
        return limits

    def update(self, message: str, signature: str) -> int:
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

        with self._lock:
            if version != self.version + 1:
                raise PolicyError("policy version out of date — reload the page", 409)
            self.version, self.limits = version, limits
        return version
