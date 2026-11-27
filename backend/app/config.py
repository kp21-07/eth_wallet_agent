"""Runtime configuration. Every value can be overridden with an environment variable.
Nothing here is secret: the backend never holds private keys.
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
    # <----- [ Local LLMs (Ollama) ] ----->
    ollama_url: str = _env("OLLAMA_URL", "http://localhost:11434")
    agent_model: str = _env("AGENT_MODEL", "gemma4:e4b")
    # Same model as the agent, so only one copy is in RAM. On the judge test set (CPU) gemma4:e4b
    # blocked 0/59 legitimate requests (llama3.2: 47/79) and caught 58/61 attacks.
    judge_model: str = _env("JUDGE_MODEL", "gemma4:e4b")
    llm_timeout: float = float(_env("LLM_TIMEOUT", "1000"))  # a cold prompt is slow on CPU
    # The agent prompt alone is ~5k tokens; a smaller context would silently truncate it.
    llm_num_ctx: int = int(_env("LLM_NUM_CTX", "8192"))
    # Used only when the judge runs a different model from the agent.
    judge_num_ctx: int = int(_env("JUDGE_NUM_CTX", "4096"))
    # -1 = keep the model and its cached prompts loaded until Ollama restarts.
    llm_keep_alive: int | str = _keep_alive(_env("LLM_KEEP_ALIVE", "-1"))
    # 0 = CPU only. Must not change between calls, or Ollama reloads the model.
    llm_num_gpu: int | None = _num_gpu(_env("LLM_NUM_GPU", "0"))

    # <----- [ Ethereum ] ----->
    rpc_url: str = _env("RPC_URL", "http://127.0.0.1:8545")
    # The user's wallet ADDRESS (default: anvil account #0). Never a key.
    active_wallet: str = _env("ACTIVE_WALLET", "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266")
    # How long /result waits for the signed tx to be mined.
    receipt_timeout: float = float(_env("RECEIPT_TIMEOUT", "60"))
    # Wallet-signed spending policy. POLICY_FILE="" keeps it in memory only.
    policy_file: str = os.path.expanduser(_env("POLICY_FILE", "~/.efw/policy.json"))
    # Chats, proposals, clarifications and audit log (see db.py). DATA_DB="" keeps them in memory.
    data_db: str = os.path.expanduser(_env("DATA_DB", "~/.efw/efw.db"))
    # Contact book (name -> address, see contacts.py). CONTACTS_DB="" keeps it in memory.
    contacts_db: str = os.path.expanduser(_env("CONTACTS_DB", "~/.efw/contacts.db"))

    # <----- [ Agent ] ----->
    max_steps: int = int(_env("MAX_STEPS", "6"))
    max_history_turns: int = int(_env("MAX_HISTORY_TURNS", "3"))  # user+assistant pairs

    # <----- [ Untrusted external content ] ----->
    fetch_timeout: float = float(_env("FETCH_TIMEOUT", "5"))
    fetch_max_bytes: int = int(_env("FETCH_MAX_BYTES", str(200_000)))
    fetch_max_chars: int = int(_env("FETCH_MAX_CHARS", "6000"))
    fetch_user_agent: str = "eth-access-layer/0.1"
    # Local demos only (e.g. localhost:8090 for demo/invoice.html): these host[:port] pairs
    # skip the private-address block.
    fetch_allow_hosts: tuple = tuple(h for h in _env("FETCH_ALLOW_HOSTS", "").split(",") if h)


Config = _Config()
