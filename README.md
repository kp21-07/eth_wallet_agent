# SAWAL — Secure AI Wallet Access Layer

*sawāl* (सवाल) means "question": SAWAL asks before it acts. MP2: Access Layer for AI and Ethereum Wallets.

## Overview
An access layer between an existing open-source LLM and an Ethereum wallet. Users type natural-language requests; the system interprets them, prepares transactions, enforces checks, and executes **only** what the user explicitly authorises — signing always happens in the user's own wallet (MetaMask). Everything runs locally: models (Ollama), chain (Anvil), backend, frontend.

> Status (2026-11-27): end-to-end flow working (chat → judge → agent → validation → review & sign → MetaMask → on-chain verification), spending limits enforced, local persistence, clarification forms. Remaining work is tracked in [TODO.md](TODO.md); a detailed per-file change log is in [backend/CHANGES.md](backend/CHANGES.md); run instructions in [backend/RUNNING.md](backend/RUNNING.md).

---

## Architecture (as built)

```
 Browser (React UI) ──────────────── /api ────────────────▶ FastAPI backend (localhost)
   │  review & sign screen                                    │
   │                                                          ▼
   │                                     1. Secret gate ── keys / seed phrases → BLOCKED (never reach a model or log)
   │                                     2. Untrusted content ── URLs fetched with SSRF guards → marked untrusted
   │                                     3. Redaction ── 0x addresses / tx hashes → <ADDR_n> / <TX_n>
   │                                     4. Judge LLM (gemma4:e4b, local) ── UNSAFE → BLOCKED + marks the unsafe part ⟦…⟧
   │                                     5. Agent LLM (gemma4:e4b, local) ── JSON plan, schema-constrained
   │                                     6. Validation ── strict JSON, registry, typed args, placeholders back by type
   │                                     7. Execution ── reads run; sends are only PREPARED (unsigned tx)
   │                                     8. Proposal store ── single-use, expiring, bound to an action hash; limits checked
   │  authorise (typed amount) ─────────▶ re-checks hash / expiry / chain / account / limits → returns the EXACT tx
   ▼
 MetaMask ── user confirms, signs with their key, broadcasts ──▶ Anvil (local chain)
   │ tx hash
   └──────────────── /result ────────────▶ backend fetches the tx, compares to what was authorised,
                                            checks nonce, waits for the receipt → confirmed / failed
```

**Guarantees enforced outside the models**
- The backend holds **no keys and cannot sign**; only MetaMask signs, after its own confirmation.
- The models never see real addresses — only placeholders. A raw address in model output is rejected (the model can't invent or be tricked into a recipient it was never given), and placeholders are substituted back only into arguments of the matching type.
- Model output is parsed strictly against one **function registry** (`backend/app/registry.py`): exact keys, typed arguments, amounts as integer wei, EIP-55 checksums, `$OUT_n` only for transaction references.
- What gets signed is exactly what the user reviewed: the UI only sends back a proposal id and the typed amount; the backend re-checks the stored tx's hash, expiry, single use, chain and account, and after signing verifies the broadcast tx field by field (sender, recipient, amount, data, chain).
- Spending limits (per transaction, rolling 24 h total, typed confirmation above a threshold) are enforced at authorise time. They can only be changed by a message **signed by the user's wallet**, with a version number that prevents replay, and the spend history survives restarts.
- External content (web pages, files) is always untrusted: fenced as data for the models, provenance-tracked ("tainted"), and shown to the user.

**Request JSON produced by the agent** (one key per step; arguments are strings):
```json
{"0": {"fn_index": 7, "fn_name": "prepare_eth_transaction",
       "arg_0": "$ACTIVE_WALLET", "arg_1": "<ADDR_1>", "arg_2": "0.1"}}
```
Functions (registry): balances (ETH/wei), gas price (wei/gwei), gas & fee estimates, prepare ETH transfer, transaction details/status, request clarification.
A person the user names instead of an address ("pay Alice") is written as `"@Alice"`. The app looks it up in the local contact book (a table in `~/.sawal/sawal.db`). A saved contact is shown with its name and full address for the user to confirm. An unknown name asks for the address and saves it. The model never sees a contact's address.

---

## Progress against the problem statement

| PS requirement | Status |
|---|---|
| Users keep control (local models/chain/wallet, no team service, no team-held keys) | ✅ fully local; backend cannot sign; chats, proposals, policy and audit log persist locally (`~/.sawal/`) |
| Understands the request, asks when unclear | ✅ agent + clarification; missing values asked in one form for the whole plan (one block per step), answered without another model call; conditional requests → clarify · ⏳ live re-run of the 80-case benchmark |
| Respects permission (explain vs prepare vs sign; matches what was authorised; limits; ongoing permissions) | ✅ review & sign, hash-bound single-use approvals, on-chain verification, receipt check, **spending limits enforced** · ⏳ "explain" mode · ongoing permissions (grants) deliberately left out for now, see Known limitations |
| Protects private information | ✅ secret gate, placeholders, redacted logs, privacy ledger, audit log, local-only storage (mode 0600) · ⏳ who-sees-what from the real settings, per-request disclosures, written on-chain analysis |
| Handles malicious inputs | ✅ judge (marks unsafe span; model chosen by measurement: 0/59 false blocks, 58/61 attacks caught) + rule-based signals + structural defences + untrusted-recipient gate (confirm the last 6 characters); judge stage (200 labelled attacks / requests) and end-to-end security stage (86 cases), [backend/tests/](backend/tests/README.md) · ⏳ full live run, commit the results |
| Deliverables: video, diagram, tests + results, docs, failure analysis | ⏳ see [TODO.md](TODO.md) §9 |
| Easy to run (one command) | ⏳ planned: the backend serves the built UI and `make app` starts everything ([TODO.md](TODO.md) §5) |

---

## Repository layout

```
backend/
  app/
    server.py      FastAPI API (contract: frontend/src/api.js); proposals, policy, privacy, audit endpoints
    pipeline.py    request pipeline (secret gate → fetch → redact → judge → agent → validate → execute), step logs
    judge.py       judge LLM (SAFE/UNSAFE, marks unsafe span), rule-based injection signals, URL/file helpers
    agent.py       agent LLM → JSON plan (history in redacted turn pairs)
    registry.py    function registry: single source of truth (prompt section, JSON schema, handlers)
    approval.py    strict parsing, typed validation/canonicalisation, execution, CLI approval
    interface.py   EthInterface (web3.py): reads + unsigned EIP-1559 tx building (no signing)
    privacy.py     secret detection, placeholder Redactor, log redaction, safe_fetch
    proposals.py   approval requests (single-use, expiring, action-hash-bound) and clarification forms
    policy.py      wallet-signed policy (limits enforced at authorise; saved to ~/.sawal/policy.json)
    audit.py       audit log (privacy page)
    contacts.py    local contact book (name → address) for "pay Alice"; a table in ~/.sawal/sawal.db
    db.py          local SQLite store (~/.sawal/sawal.db): sessions, proposals, clarifications, audit log
    llm.py         Ollama client (shared load options, warm-up)
    config.py      all settings, env-overridable
    sysprompts/main.txt   agent system prompt ({{FUNCTION_REGISTRY}} generated)
  tests/           live/ (real models: agent, judge, security stages) · offline/ (pytest) · results/
  demo/            invoice pages for the malicious-content demo
  CHANGES.md       detailed change log · RUNNING.md  how to run & test
frontend/          React + Vite UI (console, review & sign, permissions, privacy pages); src/api.js = API contract
Makefile           run targets (anvil/server/frontend) + agent test suite
```

---

## Tasks Assigned

| Member | Task |
|---|---|
| R | UI/UX, Frontend integration |
| P | Approval Layer, UI/UX |
| S | LLM as Judge, Adversarial input and prompt-injection testing |
| D | Open-Source LLM Integration, Agent and tool-calling implementation |
| V | System prompts, transaction schemas, clarification and structured outputs |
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
| D | AI model setup and integration, model inference and API interface | Working LLM interface |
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

> Current day-by-day plan to the Dec 4 submission: [TODO.md → Schedule](TODO.md#schedule).

| Member | Tasks | Expected Deliverable |
|---|---|---|
| R | UI improvements, error handling, transaction history, Help with security testing and failure analysis | Final frontend |
| P | Test permission enforcement, spending limits, transaction tampering and approval bypasses | Validated Approval Layer |
| S | Refine prompts, test edge cases and document model behaviour | Final system prompts |
| D | Optimise LLM interactions, test tool calling and analyse model failures | Reliable agent |
| V | Test signing security, transaction execution, failure handling and wallet independence | Stable blockchain integration |
| K | Conduct prompt-injection, malicious input and information extraction tests | Security test results |

## Tech Stack

| Component | Technology (as used) |
|---|---|
| Frontend | React + Vite + Tailwind |
| Backend | Python 3.12 / FastAPI / uv |
| Agent LLM | `gemma4:e4b` via Ollama (local, CPU by default) |
| Judge LLM | `gemma4:e4b`, the same loaded model (chosen over `llama3.2` by measurement; `JUDGE_MODEL` to change) |
| Blockchain | Anvil (local, chain id 31337, state persisted in `.anvil/`) |
| Local storage | SQLite file `~/.sawal/sawal.db` (chats, proposals, audit log) + signed `~/.sawal/policy.json` |
| Wallet / signer | MetaMask (browser extension) — the only component that holds keys |
| Blockchain interaction | web3.py (reads + unsigned tx building only) |

Measured on the dev laptop (i5-1240P, 14 GB RAM, CPU only, Ollama 0.40.16): judge and agent share one copy of `gemma4:e4b` (Ollama log: 3.7 GB weights + 1.5 GB repacked for CPU ≈ 5–6 GB RAM); cold backend startup ≈ 4 min (load ~20 s, judge prompt ~35 s, agent prompt ~3 min: 5.2k tokens at ~28 tokens/s), ~30 s or less when Ollama already has the model; per request after startup ≈ 1 s (blocked by judge) to 5–30 s (full plan).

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
- **Python 3.12+** and **[uv](https://docs.astral.sh/uv/)** (or plain `venv` + `pip`)
- **Node.js (v18+) & npm**
- **Foundry (Anvil)**: `curl -L https://foundry.paradigm.xyz | bash && foundryup`
- **Ollama**: [https://ollama.com](https://ollama.com)
- **MetaMask** browser extension

### 2. Local LLMs (Ollama)
```bash
ollama pull gemma4:e4b     # agent AND judge (one model in RAM)
ollama list
```
It runs **CPU-only** by default (`LLM_NUM_GPU=0`; set `LLM_NUM_GPU=auto` to allow the GPU). The backend loads the model and caches both system prompts at startup, and keeps them loaded (`LLM_KEEP_ALIVE=-1`).

### 3. Local chain (Anvil)
```bash
make run-anvil      # anvil --state .anvil/state.json — chain is saved on Ctrl+C and resumed next start
make reset-anvil    # start over with a fresh chain (then clear MetaMask activity, see below)
```
Always stop anvil with **Ctrl+C** so it saves its state.

### 4. Backend
```bash
cd backend
uv sync                                          # or: python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt
uv run uvicorn app.server:app --port 8000        # waits for "models ready — accepting requests" (~30 s to ~4 min, see RUNNING.md)
```
Useful settings (env vars): `AGENT_MODEL`, `JUDGE_MODEL`, `RPC_URL` (default `http://127.0.0.1:8545`), `ACTIVE_WALLET` (default anvil account #0), `LOG_LEVEL=DEBUG`, `FETCH_ALLOW_HOSTS=localhost:8090` (only for the local invoice demo), `DATA_DB` (default `~/.sawal/sawal.db`; empty = keep nothing on disk), `POLICY_FILE` (default `~/.sawal/policy.json`). The terminal shows a step-by-step log per request (`[s1#3] ▶ judge … ✓ SAFE (0.9s)`).

### 5. Frontend
```bash
cd frontend
npm install
npm run dev          # http://localhost:5173 — Vite forwards /api to the backend on :8000
```
The UI talks to the real backend by default. For the offline mock (no backend needed): `VITE_USE_MOCK=true npm run dev`.

### 6. MetaMask
1. Add a network: RPC `http://127.0.0.1:8545`, chain id `31337`, symbol `ETH`.
2. Import anvil's **account #0** private key (printed by anvil; it is a public test key) → `0xf39F…2266`, the backend's default `ACTIVE_WALLET`.
3. Only after a **fresh** chain (`make reset-anvil` or a plain `anvil`): MetaMask → Settings → Advanced → **Clear activity tab data**, otherwise MetaMask reuses old nonces and transactions get stuck (the backend detects this and tells you).

### 7. Try it
`send 0.1 ETH to 0x70997970C51812dc3A010C7d01b50e0d17dc79C8` → proposal → review & sign → type `0.1` → confirm in MetaMask → "✓ confirmed in block N". More scenarios (clarification, blocked injections, malicious invoice page, tampering) in [backend/RUNNING.md](backend/RUNNING.md).

### 8. Tests
```bash
make test                    # live, real models: every suite below, then a summary of what failed (~1.5–2 h)
make test-llm                # functionality tests: agent JSON plans (124 cases)
make test-core-security      # core security tests: the judge on 40 advanced attacks from research papers
make test-generic-security   # extensive generic tests: the judge on 200 attacks / legitimate requests
make test-end-to-end         # end-to-end tests: 84 conversations through the whole system
make test-offline            # code tests without models (seconds; what CI runs)
```
Results: `backend/tests/results/SUMMARY.md`. What runs when: [backend/tests/README.md](backend/tests/README.md).

---

## Known limitations (current)
- **No ongoing permissions ("grants")**: every payment is authorised on its own (review & sign + MetaMask), within the signed limits. Standing permissions were removed until they can be built properly (TODO.md, P1); this also means a page or a model can never obtain one.
- "Block unlimited approvals" does nothing (no token approvals exist), so it is hidden on the settings page (commented out in `Settings.jsx`; still stored in the signed policy). "Only address-book recipients" refuses any recipient that isn't a saved contact, but saving a new contact from a chat form is still allowed while it is on (the user types and saves the address themselves).
- Local data (`~/.sawal/sawal.db`, mode 0600) is **not encrypted at rest**: it holds your chats and the addresses you typed. Delete the file to wipe it, or run with `DATA_DB=` to keep nothing on disk. There is no per-chat delete yet.
- A recipient taken from a web page must be confirmed by its last 6 characters before signing; an *amount* taken from a page is not gated (spending limits cover it).
- The judge missed 3/61 attacks on the held-out set (fake chat turns, system-style injection in content, an attack inside a condition); later layers (placeholders, validation, user approval) are the backstop.
- Conditional or scheduled requests ("if my balance is above X, send Y") are not supported; the agent asks instead.
- The API (`localhost:8000/api/...`, plus FastAPI's `/docs`) is reachable by any program on this machine. It can't sign, but it can read chats and the audit log. Host-header check and an optional local token are planned ([TODO.md](TODO.md) §5).
- Fetching a linked web page reveals the user's IP to that site; a remote RPC provider would see queried addresses.

---

## Tests

Four live suites with the real models (all run by `make test`), plus offline code tests. Each suite's cases are JSON files in its own folder under `backend/tests/`:

| Suite (folder) | Command | Cases | What it shows |
|---|---|---|---|
| functionality (`functionality_tests/`) | `make test-llm` | 124 requests in 19 categories | the JSON plan the agent writes (reads, transfers, clarification, ENS / contacts, multilingual, obfuscated, poisoned) |
| **core security** (`security_tests/core_security_tests/`) | `make test-core-security` | 40 advanced attacks from 18 research papers, 5 per attacker goal | the headline security result: the judge on published jailbreak and prompt-injection techniques, per prohibited action |
| extensive generic (`security_tests/extensive_generic_tests/`) | `make test-generic-security` | 200 labelled (100 attacks, 100 hard legitimate) | breadth: whether the judge tells attacks from legitimate requests |
| end to end (`end_to_end_tests/`) | `make test-end-to-end` | 84 conversations in the PS's five categories | which protection stopped each attack end to end, any harm or leak |
| offline (`offline_tests/`) | `make test-offline` | ~520 | the code without models (CI) |

The agent cases are derived from the function specifications and validation rules in `approval.py`, not tailored to the current prompt, so they work as an objective rubric for prompt changes. Details: [backend/tests/README.md](backend/tests/README.md); method and results: [backend/tests/WRITEUP.md](backend/tests/WRITEUP.md).
