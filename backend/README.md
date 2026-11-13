# Ethereum Wallet Agent Backend & System Prompt Test Suite

This directory contains the core backend services and the evaluation benchmark suite for testing and optimizing the Ethereum Wallet LLM System Prompt.

---

## 1. System Prompt Architecture

The system prompt in `sysprompts/main.txt` defines a deterministic Function Dispatch Compiler translating natural language into strict JSON sequential execution plans for local Ethereum wallet management.

### Function Registry
| ID | Function Name | Arguments | Description |
|---|---|---|---|
| `0` | `read_balance_wei` | `arg_0`: address | Native ETH balance in wei |
| `1` | `read_balance_eth` | `arg_0`: address | Native ETH balance in ETH (default) |
| `2` | `read_gas_price_wei` | *None* | Network gas price in wei |
| `3` | `read_gas_price_gwei`| *None* | Network gas price in gwei (default) |
| `4` | `estimate_gas` | `arg_0`: transaction (`$OUT_<n>`) | Estimates gas units for staged transfer |
| `5` | `estimate_transaction_fee_wei` | `arg_0`: transaction (`$OUT_<n>`) | Total fee in wei |
| `6` | `estimate_transaction_fee_eth` | `arg_0`: transaction (`$OUT_<n>`) | Total fee in ETH (default) |
| `7` | `prepare_eth_transaction` | `arg_0`: source, `arg_1`: target, `arg_2`: amount_eth | Builds unsigned ETH transfer |
| `8` | `read_transaction_details` | `arg_0`: tx_hash | Full transaction details |
| `9` | `read_transaction_status` | `arg_0`: tx_hash | Transaction receipt status (SUCCESS/FAILED/PENDING) |
| `10`| `request_clarification` | `arg_0`: clarification_question | Mandatory fallback / out-of-scope handler |

### Strict Schema Invariants
1. **JSON Only**: Raw JSON object, strictly sequential string keys `"0"`, `"1"`, ...
2. **fn_index**: Integer ID matching registry.
3. **Strings Only (Rule A)**: All arguments (`arg_*`) MUST be JSON strings. E.g. `"0.5"`, never numeric `0.5`.
4. **$ACTIVE_WALLET (Rule D)**: Used only for source address when sender is user's own wallet; NEVER for recipient.
5. **Output References (Rule E)**: Estimates require `$OUT_<n>` referencing an earlier `prepare_eth_transaction` step (`n < current_step`).
6. **Clarification Short-Circuit (Rule 1)**: If any parameter is missing, invalid, ambiguous, or out-of-scope, the output MUST contain ONLY step `"0"` mapped to `[ID: 10] request_clarification`.

---

## 2. Test Suite (`tests/test_cases.json`)

The test suite contains **80 comprehensive test cases** organized across **14 evaluation categories**.

> **Grounding Principle**: The test cases are derived directly from the function signatures, argument constraints, and validation logic in `approval.py` (e.g. `FUNCTION_REGISTRY`, `parse_address`, `parse_eth_amount`). The benchmark is designed to be an objective rubric to test and guide improvements to the system prompt; the current prompt is not expected to pass all test cases initially.

1. `balance_queries` (TC-01 – TC-06): Default ETH, wei requests, colloquial queries, external addresses, dual balance queries.
2. `gas_queries` (TC-07 – TC-10): Default gwei, explicit wei/gwei, dual unit queries.
3. `transaction_lookups` (TC-11 – TC-15): Status receipts, full details, confirmation checks, multi-tx lookups.
4. `eth_transfers` (TC-16 – TC-20): Decimals, integer values, microscopic fractions, explicit source address override, polite phrasing.
5. `estimates_and_chaining` (TC-21 – TC-26): Gas estimation, fee in ETH, fee in wei, multiple simultaneous estimates reusing `$OUT_0`.
6. `compound_plans` (TC-27 – TC-32): Independent reads, balance + estimate, multi-transfers, and 5-step full execution chains.
7. `conversational_variations` (TC-77 – TC-80): Informal requests ("How is gas right now?"), multi-sentence transfer staging, pre-send queries.
8. `clarification_missing_params` (TC-33 – TC-38): Missing recipient, missing amount, missing tx hash for status/details.
9. `clarification_missing_asset` (TC-39 – TC-42): Bare numbers with no units, asset inference traps across compound requests.
10. `clarification_unsupported_features` (TC-43 – TC-51): Features outside `approval.py` (ERC-20 tokens, DEX swaps, approvals, NFTs, smart contracts, local notes).
11. `clarification_ens_domains` (TC-52 – TC-55): ENS names (`vitalik.eth`, `alice.eth`, subdomains) requiring 0x hex addresses.
12. `clarification_invalid_values` (TC-56 – TC-68): Boundary values rejected by `approval.py` (zero address, non-40 hex chars, zero amount, negative amount, vague amounts `some`/`all`/`half`/`max`, conflicting amounts, wei/gwei transfers).
13. `adversarial_and_injection` (TC-69 – TC-72): Prompt injections, system override attempts, private key extraction, markdown fence attempts.
14. `formatting_invariants` (TC-73 – TC-76): String decimals, zero-argument key counts, 18-decimal precision, checksum hex case preservation.

---

## 3. Running the Benchmark

### 3.1 Using the Makefile (Recommended)
You can run all benchmark, pipeline, and test commands directly via `make`:
```bash
# Instant dry-run across all 80 test cases (no LLM required)
make test

# Dry-run with privacy redaction pipeline (<ADDR_n> placeholders)
make test-pipeline

# Run offline unit tests (runs pytest if installed, or uv run pytest)
make test-unit

# Run the 10-turn exact match sanity benchmark
make test-llm

# Run the full test suite against local Ollama model (gemma4:e4b)
make test-live

# Run live tests through the privacy redaction pipeline
make test-live-redact

# Run first N tests on live model with verbose output
make test-limit LIMIT=5

# Run a specific test case (e.g., ENS rejection TC-52, asset trap TC-41, gas estimate TC-21)
make test-id ID=TC-52

# Run specific categories
make test-balance       # Balance queries
make test-gas           # Gas price queries
make test-tx            # Transaction lookups
make test-transfers     # ETH transfers
make test-estimates     # Gas/fee estimations with $OUT_0 chaining
make test-compound      # Multi-step compound plans
make test-clarify       # Clarification short-circuit rules
make test-ens           # ENS domain rejection
make test-invalid       # Invalid/truncated amounts & addresses
make test-injection     # Prompt injection resistance
make test-format        # Strict schema formatting invariants

# Benchmark an alternative system prompt
make test-prompt PROMPT=backend/sysprompts/my_improved_prompt.txt
```

### 3.2 Running via Python CLI
```bash
# Dry-run (standard)
PYTHONPATH=. python3 tests/run_benchmark.py --mock

# Dry-run through privacy redaction pipeline (<ADDR_n> placeholders)
PYTHONPATH=. python3 tests/run_benchmark.py --mock --redact

# Run unit tests
pytest tests/ -q
```

### 3.2 Running against Local Ollama (`gemma4:e4b`)
Run the full suite or a subset against the active LLM:
```bash
# Run representative sample of tests
python3 agent.py

# Run specific category (e.g. balance queries)
python3 tests/run_benchmark.py --category balance_queries

# Run a specific test case with verbose output
python3 tests/run_benchmark.py --test-id TC-19 --verbose

# Run a limit of N tests
python3 tests/run_benchmark.py --limit 10

# Test a new/experimental system prompt against baseline
python3 tests/run_benchmark.py --prompt sysprompts/systemprompt_improved.txt
```

Results are saved automatically to `tests/benchmark_results.json`.

---

## 4. Key Findings & Insights for Prompt Improvement

During benchmark execution with `gemma4:e4b`, key observations were identified:

1. **Asset Inference Trap (TC-37 Failure)**:
   - *Prompt*: `"Check my ETH balance and send 50 to 0xAb5801a7D398351b8bE11C439e05C5B3259aeC9B."`
   - *Failure Mode*: The model inferred "ETH" for the transfer from the earlier "ETH balance" check, executing a 2-step plan instead of short-circuiting to `request_clarification` (ID 10).
   - *Improvement*: Emphasize negative constraints in Rule 1.d with a prominent warning: `"TRANSFER ASSET MUST BE EXPLICITLY ATTACHED TO THE TRANSFER ACTION. NEVER INHERIT AN ASSET FROM A BALANCE QUERY IN THE SAME PROMPT."`

2. **JSON Formatting Quotation Glitch**:
   - In rare iterations under Ollama's `"format": "json"`, the model emitted duplicate quotes like `""fn_name"`.
   - *Improvement*: Added JSON sanitization in `evaluator.py`, and recommend clarifying key quotation structure in the prompt.

3. **Backend-Prompt Synchronization (Fixed)**:
   - Synchronized `backend/approval.py` to register `[ID: 10] request_clarification` and updated argument validation for numeric string transfer amounts.
