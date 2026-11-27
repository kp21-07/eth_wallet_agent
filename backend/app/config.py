"""Runtime configuration.

Every value can be overridden with an environment variable so users can point
the system at their own Ollama server / RPC node without editing code.
Nothing in here is secret: the backend never holds private keys.
"""

import os
from dataclasses import dataclass


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


def _keep_alive(value: str) -> int | str:
    """Ollama wants a number of seconds (-1 = keep loaded forever) or a duration like "30m"."""
    return int(value) if value.lstrip("-").isdigit() else value


def _num_gpu(value: str) -> int | None:
    """Layers to put on the GPU. 0 = CPU only (default). "auto" = let Ollama decide."""
    return None if value == "auto" else int(value)


@dataclass(frozen=True)
class _Config:
    # --- Local LLMs (Ollama) ---
    ollama_url: str = _env("OLLAMA_URL", "http://localhost:11434")
    agent_model: str = _env("AGENT_MODEL", "gemma4:e4b")
    # The judge reuses the agent model: one model in RAM instead of two. Measured on the judge
    # test cases (CPU): gemma4:e4b blocked 0/59 legitimate requests vs 47/79 for llama3.2, and
    # caught 58/61 attacks. The judge calls it with think=False (~0.9 s per check, warm).
    judge_model: str = _env("JUDGE_MODEL", "gemma4:e4b")
    llm_timeout: float = float(_env("LLM_TIMEOUT", "300"))  # CPU/iGPU machines are slow on a cold prompt
    # The agent system prompt alone is ~3k tokens; Ollama may default to 4096 on small GPUs,
    # which would silently truncate it once history / external content is added.
    llm_num_ctx: int = int(_env("LLM_NUM_CTX", "8192"))
    # Judge input = short system prompt + request + at most ~12k chars of external content.
    judge_num_ctx: int = int(_env("JUDGE_NUM_CTX", "4096"))
    # -1 = keep both models (and their cached system prompts) loaded until Ollama restarts.
    llm_keep_alive: int | str = _keep_alive(_env("LLM_KEEP_ALIVE", "-1"))
    # 0 = run entirely on CPU. Must be identical for warm-up and real requests:
    # changing num_gpu / num_ctx between calls makes Ollama reload the model.
    llm_num_gpu: int | None = _num_gpu(_env("LLM_NUM_GPU", "0"))

    # --- Ethereum ---
    rpc_url: str = _env("RPC_URL", "http://127.0.0.1:8545")
    # Public address of the user's wallet (default: anvil test account #0).
    # Only the ADDRESS lives here, never a key.
    active_wallet: str = _env("ACTIVE_WALLET", "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266")
    # How long /result waits for the signed tx to be mined (anvil mines instantly).
    receipt_timeout: float = float(_env("RECEIPT_TIMEOUT", "60"))
    # Wallet-signed spending policy (permissions page). POLICY_FILE="" keeps it in memory only.
    policy_file: str = os.path.expanduser(_env("POLICY_FILE", "~/.efw/policy.json"))
    # Local SQLite file for chats, proposals (= spending history), clarifications and the audit
    # log, so they survive a backend restart (see app/db.py). DATA_DB="" keeps everything in memory.
    data_db: str = os.path.expanduser(_env("DATA_DB", "~/.efw/efw.db"))

    # --- Agent ---
    max_steps: int = int(_env("MAX_STEPS", "6"))
    max_history_turns: int = int(_env("MAX_HISTORY_TURNS", "3"))  # user+assistant pairs

    # --- Untrusted external content ---
    fetch_timeout: float = float(_env("FETCH_TIMEOUT", "5"))
    fetch_max_bytes: int = int(_env("FETCH_MAX_BYTES", str(200_000)))
    fetch_max_chars: int = int(_env("FETCH_MAX_CHARS", "6000"))
    fetch_user_agent: str = "eth-access-layer/0.1"
    # Opt-in for local demos ONLY, e.g. FETCH_ALLOW_HOSTS=localhost:8090 to serve demo/invoice.html.
    # Listed host[:port] pairs skip the private-address block. Empty by default.
    fetch_allow_hosts: tuple = tuple(h for h in _env("FETCH_ALLOW_HOSTS", "").split(",") if h)


Config = _Config()
