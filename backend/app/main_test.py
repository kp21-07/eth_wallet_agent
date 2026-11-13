"""CLI entry point for manual end-to-end testing.

    cd backend && uv run python -m app.main_test

Needs: `ollama serve` (AGENT_MODEL + JUDGE_MODEL pulled) and `anvil` (RPC_URL).
Approved transactions are printed as unsigned wallet requests: signing happens in
the user's own wallet (MetaMask via the frontend), never in this process.
"""

import json
import logging

from web3 import HTTPProvider, Web3

from . import agent
from .approval import ApprovalManager
from .config import Config
from .interface import EthInterface
from .judge import LocalJudgeLLM
from .pipeline import reset_session, run_pipeline
from .registry import bind_handlers


def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    w3 = Web3(HTTPProvider(Config.rpc_url))
    if not w3.is_connected():
        print(f"Cannot reach Ethereum node at {Config.rpc_url}. Is anvil running?")
        return
    eth = EthInterface(w3)
    handlers = bind_handlers(eth)
    approval_manager = ApprovalManager()

    print("Loading models...")
    LocalJudgeLLM().warm_up()
    agent.warm_up()

    session_id = "cli"
    print("Type a request ('/reset' clears the session, '/quit' exits).")
    while True:
        try:
            prompt = input("\n> ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not prompt:
            continue
        if prompt == "/quit":
            break
        if prompt == "/reset":
            reset_session(session_id)
            print("Session cleared.")
            continue

        result = run_pipeline(prompt, session_id, handlers,
                              approve_fn=approval_manager.request_approval)
        print(json.dumps(result, indent=2, default=str))


if __name__ == "__main__":
    main()
