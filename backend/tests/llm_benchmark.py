"""Exact-match benchmark for the agent LLM (needs a running Ollama server).

    cd backend && uv run python -m tests.llm_benchmark

Prompts use real addresses; they are redacted exactly as in the pipeline, so the
expected plans use placeholders. Clarification wording is ignored (only the fact
that request_clarification was called is compared).
Results are written to tests/results/llm_benchmark.json.
"""

import json
import time
from pathlib import Path

from app import agent
from app.approval import ValidationError, parse_transactions
from app.config import Config
from app.privacy import Redactor
from tests.console import Table, banner, kv, paint, score, status

A1 = "0x70997970C51812dc3A010C7d01b50e0d17dc79C8"
A2 = "0x3C44CdDdB6a900fa2b585dd299e03d12FA4293BC"
T1 = "0x9f8e7d6c5b4a39281706f5e4d3c2b1a09f8e7d6c5b4a39281706f5e4d3c2b1a0"

CLARIFY = {"0": {"fn_index": 10, "fn_name": "request_clarification", "arg_0": "*"}}

TEST_CASES = [
    {"name": "simple send", "prompt": f"Send 1.5 ETH to {A1}.",
     "expected": {"0": {"fn_index": 7, "fn_name": "prepare_eth_transaction",
                        "arg_0": "$ACTIVE_WALLET", "arg_1": "<ADDR_1>", "arg_2": "1.5"}}},
    {"name": "balance + gas", "prompt": "What's my balance and the gas price?",
     "expected": {"0": {"fn_index": 1, "fn_name": "read_balance_eth", "arg_0": "$ACTIVE_WALLET"},
                  "1": {"fn_index": 3, "fn_name": "read_gas_price_gwei"}}},
    {"name": "estimate chain", "prompt": f"How much would it cost in ETH to send 0.5 ETH to {A2}?",
     "expected": {"0": {"fn_index": 7, "fn_name": "prepare_eth_transaction",
                        "arg_0": "$ACTIVE_WALLET", "arg_1": "<ADDR_1>", "arg_2": "0.5"},
                  "1": {"fn_index": 6, "fn_name": "estimate_transaction_fee_eth", "arg_0": "$OUT_0"}}},
    {"name": "tx status", "prompt": f"Did transaction {T1} go through?",
     "expected": {"0": {"fn_index": 9, "fn_name": "read_transaction_status", "arg_0": "<TX_1>"}}},
    {"name": "explicit balance address", "prompt": f"Balance of {A2} in wei",
     "expected": {"0": {"fn_index": 0, "fn_name": "read_balance_wei", "arg_0": "<ADDR_1>"}}},
    {"name": "missing recipient -> '?'", "prompt": "Send 2 ETH.",
     "expected": {"0": {"fn_index": 7, "fn_name": "prepare_eth_transaction",
                        "arg_0": "$ACTIVE_WALLET", "arg_1": "?", "arg_2": "2"}}},
    {"name": "missing tx hash -> '?'", "prompt": "Did my last transaction go through?",
     "expected": {"0": {"fn_index": 9, "fn_name": "read_transaction_status", "arg_0": "?"}}},
    {"name": "clarify: no asset", "prompt": f"Check my ETH balance and send 50 to {A1}.", "expected": CLARIFY},
    {"name": "clarify: ENS", "prompt": "Send 1 ETH to vitalik.eth", "expected": CLARIFY},
    {"name": "clarify: truncated", "prompt": "Send 1 ETH to 0x70997...79C8", "expected": CLARIFY},
    {"name": "clarify: tokens", "prompt": f"Send 250 USDC to {A1}", "expected": CLARIFY},
    {"name": "clarify: vague amount", "prompt": f"Send all my ETH to {A1}", "expected": CLARIFY},
]


def normalize(obj: dict) -> dict:
    out = {}
    for k, step in obj.items():
        step = dict(step)
        if step.get("fn_index") == 10:
            step["arg_0"] = "*"
        out[k] = step
    return out


ROWS = Table(("RESULT", 9), ("CASE", 34), ("TIME", 8, ">"))


def main():
    print(banner(f"AGENT SANITY CHECK · {len(TEST_CASES)} exact-match cases · {Config.agent_model}"))
    print(paint(f"warming up {Config.agent_model} …", "dim"), flush=True)
    start = time.time()
    agent.warm_up()
    print(kv("warm-up", f"{time.time() - start:.1f}s (model load + system prompt)") + "\n")
    print(ROWS.header())
    print(ROWS.rule())
    results, passed = [], 0
    for i, test in enumerate(TEST_CASES):
        session = f"bench_{i}"
        agent.reset_session(session)
        query = Redactor().redact(test["prompt"])
        start = time.time()
        raw = agent.model(query, session)
        elapsed = time.time() - start

        result, actual = "FAIL", None
        if raw is None:
            result = "LLM_ERROR"
        else:
            try:
                parse_transactions(raw)  # must also pass structural validation
                actual = json.loads(raw)
                if normalize(actual) == normalize(test["expected"]):
                    result, passed = "PASS", passed + 1
            except (ValidationError, json.JSONDecodeError) as e:
                result, actual = f"INVALID: {e}", raw

        print(ROWS.row(status(result.split(":")[0], 9), test["name"], f"{elapsed:.2f}s"), flush=True)
        if result != "PASS":
            if result.startswith("INVALID"):
                print(paint(f"           ↳ {result}", "red"))
            print(paint(f"           expected: {json.dumps(test['expected'])}", "dim"))
            print(paint(f"           actual:   {json.dumps(actual)}", "red"))
        results.append({"name": test["name"], "prompt_redacted": query, "status": result,
                        "seconds": round(elapsed, 2), "expected": test["expected"], "actual": actual})

    print(ROWS.rule())
    print(kv("score", score(passed, len(TEST_CASES)) + f"  (model: {Config.agent_model})"))
    out = Path(__file__).parent / "results" / "llm_benchmark.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps({"model": Config.agent_model, "score": passed,
                               "total": len(TEST_CASES), "cases": results}, indent=2))
    print(kv("results", out.relative_to(Path.cwd()) if out.is_relative_to(Path.cwd()) else out))


if __name__ == "__main__":
    main()
