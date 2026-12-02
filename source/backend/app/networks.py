"""The chains the app can use, chosen on the settings page (runtime_config.py, field "network").

A fixed list, not a free URL: the node is trusted for balances, fees and receipts (it can't sign
or move funds, but it could lie), so the user picks a network, never types an address. The
problem statement asks for test accounts on a test network or a reproducible local one:

  * anvil    the local chain (RPC_URL): the default, what every test result comes from
  * sepolia  the public testnet the ecosystem uses for apps (SEPOLIA_RPC_URL; default: a public
             endpoint, which sees your IP and the addresses you use)

Not offered: Ethereum mainnet (real funds; only test networks were tested) and Holesky (shut down
in 2025). A node URL can carry an API key in its path, so only safe_url() of it is ever shown.
"""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlsplit


@dataclass(frozen=True)
class Network:
    key: str
    label: str
    chain_id: int
    url_setting: str          # the Config field holding its node URL
    min_receipt_wait: float   # wait at least this long for a tx to be mined (s): Sepolia blocks take ~12 s


CHAINS: dict[str, Network] = {
    "anvil": Network("anvil", "Anvil", 31337, "rpc_url", 0),
    "sepolia": Network("sepolia", "Sepolia", 11155111, "sepolia_rpc_url", 180),
}
NOT_SUPPORTED = "Ethereum mainnet is not supported: real funds, and only test networks were tested"


def node_url(key: str, defaults) -> str:
    """The node URL of a network, from the startup values (environment / config.py)."""
    return getattr(defaults, CHAINS[key].url_setting)


def safe_url(url: str) -> str:
    """scheme://host[:port] only: a provider's API key (in the path or as user:password@) never shows."""
    parts = urlsplit(url)
    host = parts.hostname or ""
    if ":" in host:  # IPv6
        host = f"[{host}]"
    if parts.port:
        host += f":{parts.port}"
    return f"{parts.scheme}://{host}" if parts.scheme and host else "(invalid URL)"
