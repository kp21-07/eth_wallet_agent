"""Runtime configuration. Every value can be overridden with an environment variable.
Nothing here is secret: the backend never holds private keys.

Some values (the model, speed and content-limit ones) can also be changed while the app runs,
from the settings page: see runtime_config.py, which writes them onto `Config`.
"""

import os
from dataclasses import dataclass


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


def _keep_alive(value: str) -> int | str:
    """Ollama wants a number of seconds (-1 = keep loaded forever) or a duration like "30m"."""
    return int(value) if value.lstrip("-").isdigit() else value


# Data folder; ~/.efw/ is the folder of the project's old name ("efw"), moved over once.
OLD_DATA_DIR, DATA_DIR = "~/.efw", "~/.sawal"


def move_old_data_dir() -> str | None:
    """One-time move of ~/.efw/ to ~/.sawal/ (efw.db and its -wal / -shm files become sawal.db*),
    so chats, payments, accounts, contacts and signed limits carry over. Only with the default
    paths (DATA_DB / POLICY_FILE not set) and only if ~/.sawal/ doesn't exist yet. Returns a line
    for the log, or None if there was nothing to move."""
    if "DATA_DB" in os.environ or "POLICY_FILE" in os.environ:
        return None
    old, new = os.path.expanduser(OLD_DATA_DIR), os.path.expanduser(DATA_DIR)
    if not os.path.isdir(old) or os.path.exists(new):
        return None
    os.rename(old, new)
    for suffix in ("", "-wal", "-shm"):  # the WAL holds recent writes: it must move with the file
        src = os.path.join(new, "efw.db" + suffix)
        if os.path.exists(src):
            os.rename(src, os.path.join(new, "sawal.db" + suffix))
    return f"moved {old} to {new} (the project was renamed from efw to SAWAL)"


def _num_gpu(value: str) -> int | None:
    """Layers to put on the GPU. "auto" = let Ollama decide (default: the GPU if there is one). 0 = CPU only."""
    return None if value == "auto" else int(value)


@dataclass(frozen=True)
class _Config:
    # ── local LLMs (Ollama) ─────────────────────────────────────────────────
    ollama_url: str = _env("OLLAMA_URL", "http://localhost:11434")
    agent_model: str = _env("AGENT_MODEL", "gemma4:e4b")
    # Same model as the agent, so only one copy is in RAM. Chosen over llama3.2 by measurement
    # (tests/results/judge_model_comparison/).
    judge_model: str = _env("JUDGE_MODEL", "gemma4:e4b")
    llm_timeout: float = float(_env("LLM_TIMEOUT", "1000"))  # a cold prompt is slow on CPU
    # The agent prompt alone is ~8k tokens; a smaller context would silently truncate it.
    llm_num_ctx: int = int(_env("LLM_NUM_CTX", "16384"))
    # Used only when the judge runs a different model from the agent.
    judge_num_ctx: int = int(_env("JUDGE_NUM_CTX", "4096"))
    # -1 = keep the model and its cached prompts loaded until Ollama restarts.
    llm_keep_alive: int | str = _keep_alive(_env("LLM_KEEP_ALIVE", "-1"))
    # "auto" = use the GPU if there is one (Ollama decides how many layers fit), else the CPU.
    # 0 = CPU only. Must not change between calls, or Ollama reloads the model.
    llm_num_gpu: int | None = _num_gpu(_env("LLM_NUM_GPU", "auto"))
    # CPU threads for the model. "auto" = Ollama decides (usually the number of physical cores).
    llm_num_thread: int | None = _num_gpu(_env("LLM_NUM_THREAD", "auto"))

    # ── Ethereum ────────────────────────────────────────────────────────────
    # Which chain the app uses: "anvil" (the local node at RPC_URL) or "sepolia" (the public testnet,
    # at SEPOLIA_RPC_URL). A fixed list (networks.py), changeable on the settings page.
    network: str = _env("NETWORK", "anvil")
    # The local (anvil) node. While the app runs, rpc_url is the node of the chosen network.
    rpc_url: str = _env("RPC_URL", "http://127.0.0.1:8545")
    # The Sepolia node. Default: a public endpoint (no signup; it sees your IP and the addresses
    # you use). Your own node or provider URL (with its API key) goes here, in the environment only:
    # only its host is ever shown or logged.
    sepolia_rpc_url: str = _env("SEPOLIA_RPC_URL", "https://ethereum-sepolia-rpc.publicnode.com")
    # The user's wallet ADDRESS (default: anvil account #0). Never a key.
    active_wallet: str = _env("ACTIVE_WALLET", "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266")
    # How long POST /api/proposals/{pid}/result waits for the signed tx to be mined.
    receipt_timeout: float = float(_env("RECEIPT_TIMEOUT", "60"))
    # Wallet-signed spending policy. POLICY_FILE="" keeps it in memory only.
    policy_file: str = os.path.expanduser(_env("POLICY_FILE", "~/.sawal/policy.json"))
    # Chats, proposals, clarifications, audit log and contacts (see db.py). DATA_DB="" keeps them in memory.
    data_db: str = os.path.expanduser(_env("DATA_DB", "~/.sawal/sawal.db"))

    # Host names the API answers to (TrustedHostMiddleware in server.py): blocks DNS rebinding.
    allowed_hosts: tuple = tuple(h.strip() for h in _env("ALLOWED_HOSTS", "localhost,127.0.0.1,[::1]").split(",")
                                 if h.strip())

    # ── agent ───────────────────────────────────────────────────────────────
    max_steps: int = int(_env("MAX_STEPS", "6"))
    max_history_turns: int = int(_env("MAX_HISTORY_TURNS", "3"))  # user+assistant pairs

    # ── untrusted external content ──────────────────────────────────────────
    fetch_timeout: float = float(_env("FETCH_TIMEOUT", "5"))
    fetch_max_bytes: int = int(_env("FETCH_MAX_BYTES", str(200_000)))
    fetch_max_chars: int = int(_env("FETCH_MAX_CHARS", "6000"))
    fetch_user_agent: str = "eth-access-layer/0.1"
    # Local demos only (e.g. localhost:8090 for source/backend/demo/invoice.html): these host[:port] pairs
    # skip the private-address block.
    fetch_allow_hosts: tuple = tuple(h for h in _env("FETCH_ALLOW_HOSTS", "").split(",") if h)
    # Uploaded files (one per message, untrusted like a web page; cut to fetch_max_chars).
    upload_max_bytes: int = int(_env("UPLOAD_MAX_BYTES", str(1_000_000)))


Config = _Config()
