"""Runtime configuration.

Every value can be overridden with an environment variable so users can point
the system at their own Ollama server / RPC node without editing code.
Nothing in here is secret: the backend never holds private keys.
"""

import os
from dataclasses import dataclass


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


@dataclass(frozen=True)
class _Config:
    # --- Local LLMs (Ollama) ---
    ollama_url: str = _env("OLLAMA_URL", "http://localhost:11434")
    agent_model: str = _env("AGENT_MODEL", "gemma4:e4b")
    # Same model as the agent by default: on low-VRAM machines Ollama otherwise unloads/reloads
    # the two models on every request (~185s/request vs 30-85s measured on a 2 GB MX570).
    # Set JUDGE_MODEL=llama3.2 for a separate judge if both fit in memory.
    judge_model: str = _env("JUDGE_MODEL", _env("AGENT_MODEL", "gemma4:e4b"))
    llm_timeout: float = float(_env("LLM_TIMEOUT", "300"))  # CPU/iGPU machines are slow on a cold prompt
    # The agent system prompt alone is ~3k tokens; Ollama may default to 4096 on small GPUs,
    # which would silently truncate it once history / external content is added.
    llm_num_ctx: int = int(_env("LLM_NUM_CTX", "8192"))
    llm_keep_alive: str = _env("LLM_KEEP_ALIVE", "30m")

    # --- Ethereum ---
    rpc_url: str = _env("RPC_URL", "http://127.0.0.1:8545")
    # Public address of the user's wallet (default: anvil test account #0).
    # Only the ADDRESS lives here, never a key.
    active_wallet: str = _env("ACTIVE_WALLET", "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266")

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
