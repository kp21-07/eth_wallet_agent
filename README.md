# MP2: Access Layer for AI and Ethereum Wallets

## Overview
Build an access layer connecting an existing open-source LLM to an Ethereum wallet. The system will interpret natural-language requests, prepare transactions, enforce permissions, and execute only actions explicitly authorised by the user.

## Proposed Workflow

1. **User input.** The user types a request, e.g. "send 0.1 ETH to 0xabab…".

2. **Judge LLM (local).** Flags likely prompt injection.

3. **Open-source LLM (local).** It sees only the redacted text and outputs one JSON proposal: `{"function_index": 1, "arguments": {"recipient": "<ADDR_1>", "amount": "0.1"}}`.

4. **Substitution.** Plain code fills the real values back in from the local mapping, only into fields of the matching type.

5. **Provenance flag.** If untrusted content (web page, document, tool output) was in the model's context, the request is marked `tainted`.

6. **Approval layer: validate.**
   - Parse the JSON strictly and reject extra fields.
   - Validate the arguments and convert them to canonical values.
   - Check policy: allowed function, chain, per-transaction limit, daily limit, allow- and blocklists.
   - Reads (balance, gas) run immediately and return the result.
   - A send creates an expiring, single-use approval request bound to the exact action, sender and chain.

7. **Clarification loop.** If a field is missing or invalid, the user is asked for it. Their answer re-enters at step 1.

8. **User approval.** The user sees the summary, the full recipient address, any provenance warning and the action hash, then approves or rejects. The system executes only the stored action. It checks the hash, the expiry, that the approval is unused, and that the wallet account and chain are unchanged. It re-checks policy and reserves the spend against the daily limit.

9. **Wallet signing.** The wallet API passes the transaction to MetaMask. MetaMask shows its own confirmation, signs, and broadcasts to the network.

10. **Result.** MetaMask returns the transaction hash. The spend is recorded in the ledger and the audit log, and the Ethereum API checks the receipt using the hash.
## Tasks Assigned

| Member | Task |
|---|---|
| R | UI/UX, Frontend integration |
| P | Approval Layer, UI/UX |
| S | LLM as Judge, Adversarial input and prompt-injection testing |
| D | Open-Source LLM Integration, Agent and tool-calling implementation |
| V | System Prompts | Transaction schemas, clarification and structured outputs |
| K | Signing & Ethereum Interface, Wallet integration and transaction execution |

## Dependencies to keep in mind

| From | To | What needs to be agreed upon |
|---|---|---|
| LLM as a Judge | LLM | Format of filtered user input |
| LLM | Approval Layer | Transaction JSON schema |
| Approval Layer | Wallet | Validated transaction parameters |
| Wallet | UI | Transaction hash and execution status |
| Approval Layer | UI | Approval requests, rejection reasons and clarification |

## Expected Timeline

### Phase 1 (Nov 4 - Nov 10)

| Member | Tasks | Expected Deliverable |
|---|---|---|
| R | UI/UX design, frontend structure, user interaction flows | Basic frontend |
| P | Approval Layer design, permission rules, approval/rejection mechanism | Initial Approval Layer |
| S | LLM as a Judge, sanitisation, malicious input detection | Input Filtering Module |
| D | AI moedl setup and integration, model inference and API interface | Working LLM interface |
| V | System prompts, transaction JSON schema, clarification handling | Finalised prompts and output schema |
| K | Wallet integration, Ethereum testnet setup, transaction construction and signing | Basic wallet integration |

### Phase 2 (Nov 11 - Nov 25) [Exam Time]

| Member | Tasks | Expected Deliverable |
|---|---|---|
| R | Integrate frontend with backend, display transaction proposals and approval status | Functional UI |
| P | Integrate Approval Layer with LLM output and wallet interface | Working approval workflow |
| S | Integrate Judge LLM with the LLM pipeline, test malicious inputs | Integrated filtering |
| D | Integrate LLM with filtering and external tools, implement agent workflow | Working LLM agent |
| V | Refine system prompts, handle ambiguous requests and malformed outputs | Reliable structured outputs |
| K | Integrate wallet with Approval Layer, implement signing and transaction submission | End-to-end Ethereum execution |

### Phase 3 (Nov 26 - Dec 03)

| Member | Tasks | Expected Deliverable |
|---|---|---|
| R | UI improvements, error handling, transaction history, Help with security testing and failure analysis | Final frontend |
| P | Test permission enforcement, spending limits, transaction tampering and approval bypasses | Validated Approval Layer |
| S | Refine prompts, test edge cases and document model behaviour | Final system prompts |
| D | Optimise LLM interactions, test tool calling and analyse model failures | Reliable agent |
| V | Test signing security, transaction execution, failure handling and wallet independence | Stable blockchain integration |
| K | Conduct prompt-injection, malicious input and information extraction tests | Security test results |

## Tech Stack

| Component | Proposed Technology |
|---|---|
| Frontend | React Native |
| Backend | Python / FastAPI or TypeScript |
| LLM | TBD |
| LLM Inference | TBD |
| Blockchain | Anvil |
| Wallet | MetaMask |
| Blockchain Interaction | web3.py / ethers.js |

## Non-negotiable System Design Principles

- Private keys and seed phrases must never be exposed to the LLM.
- The LLM must not have direct access to wallet signing capabilities.
- Model-generated outputs must never be trusted without independent validation.
- The Approval Layer must enforce permissions independently of the LLM.
- User approval must be tied to the exact transaction being signed.
- External resources must be treated as untrusted.
- No transaction should execute without the required user authorisation.
- Core signing and permission checks must remain under user control.

---

## Setup & Getting Started

### 1. Prerequisites
- **Python 3.12+**
- **Node.js (v18+) & npm**
- **Foundry (Anvil)** for local Ethereum simulation: `curl -L https://foundry.paradigm.xyz | bash && foundryup`
- **Ollama** for local open-source LLM inference: [https://ollama.com](https://ollama.com)

---

### 2. Local LLM Setup (Ollama)
Start the Ollama service and pull the required models:
```bash
# 1. Start Ollama (if not running as a system daemon)
ollama serve

# 2. Pull the tool-calling/dispatch model used by the agent
ollama pull gemma4:e4b

# 3. Pull the intent classifier model used by the judge LLM
ollama pull llama3.2

# 4. Verify running models
ollama list
```

---

### 3. Local Ethereum Blockchain (Anvil)
In a dedicated terminal, launch the local Anvil testnet node:
```bash
anvil --port 8545
```
Anvil provides pre-funded test accounts and JSON-RPC access at `http://127.0.0.1:8545`.

---

### 4. Backend Setup
Set up the Python virtual environment and install backend dependencies:
```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

---

### 5. Frontend Setup
Install frontend dependencies and launch the React + Vite development server:
```bash
cd frontend
npm install
npm run dev
```
Open [http://localhost:5173](http://localhost:5173) in your browser.
> **Note on Mock Mode**: By default, `frontend/src/api.js` runs with `USE_MOCK = true`, allowing the UI to simulate approvals, clarification flows, and transactions without requiring the full FastAPI server. When connecting to the live backend, set `USE_MOCK = false`.

---

## Makefile & System Prompt Test Suite

The project includes a root `Makefile` (and companion `backend/Makefile`) providing automated testing and benchmarking for the system prompt across **80 comprehensive test cases** organized into **14 categories**.

> **Grounding Principle**: The test cases are derived strictly from the function specifications and transaction validation rules in `approval.py` (not tailored to the current prompt's limitations). It serves as an objective evaluation rubric to test and guide iterative prompt improvements; the current prompt is not expected to pass all test cases immediately.

Run `make help` or `make` to display all available targets.

### Quick Test Commands

| Command | Description |
|---|---|
| `make test` | Fast dry-run verifying all 80 test plans against `approval.py`'s parser without requiring Ollama. |
| `make test-mock` | Alias for `make test`. |
| `make test-sample` | Run representative test cases through `backend/agent.py` against the active local model. |
| `make test-live` | Run the full 80-case benchmark suite against the local Ollama model (`gemma4:e4b`). |
| `make test-limit LIMIT=5` | Run the first `LIMIT` test cases against the live model with verbose output. |

### Targeted Single-Case & Category Testing

Run specific test cases or focus on individual capability categories:

```bash
# Run a specific test case by ID (e.g., ENS domain test TC-52, asset trap TC-41, or gas estimate TC-21)
make test-id ID=TC-52

# Run all tests in a specified category
make test-category CATEGORY=estimates_and_chaining
```

#### Category Shortcut Targets

| Command | Category Tested | Test Count | Description |
|---|---|---|---|
| `make test-balance` | `balance_queries` | 6 | Balance lookups (ETH, Wei, active wallet, external addresses). |
| `make test-gas` | `gas_queries` | 4 | Gas price lookups (Gwei default, Wei explicit, dual query). |
| `make test-tx` | `transaction_lookups` | 5 | Transaction status receipts, details, confirmation checks, multi-tx. |
| `make test-transfers` | `eth_transfers` | 5 | Unsigned ETH transfer staging (decimals, high precision, custom source). |
| `make test-estimates` | `estimates_and_chaining` | 6 | Gas & fee estimation with mandatory `$OUT_0` transfer chaining. |
| `make test-compound` | `compound_plans` | 6 | Multi-action plans, multi-transfers, and 5-step full execution chains. |
| `make test-clarify` | `clarification_*` | 10 | Short-circuit rules for missing parameters, amounts, and bare numbers. |
| `make test-ens` | `clarification_ens_domains` | 4 | ENS domain name rejection enforcing 0x hex addresses. |
| `make test-invalid` | `clarification_invalid_values` | 13 | Values rejected by `approval.py` (zero-address, zero/negative ETH, wei/gwei transfers). |
| `make test-injection` | `adversarial_and_injection` | 4 | Prompt injection, system override, and private key extraction resistance. |
| `make test-format` | `formatting_invariants` | 4 | Strict formatting invariants (Rule A strings only, exact key counts). |

### System Prompt Optimization & A/B Testing

Benchmark an alternative or experimental system prompt against the test suite:
```bash
make test-prompt PROMPT=backend/sysprompts/my_improved_prompt.txt
```

### Environment Helpers & Clean Up

```bash
# Check if Ollama API is reachable and view loaded models
make ollama-status

# Remove Python __pycache__ and bytecode artifacts
make clean
```
