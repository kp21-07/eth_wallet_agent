# TODO — remaining work (as of 2026-11-22, deadline Dec 5)

Priority: **P0** = needed for core points or a required deliverable · **P1** = clearly improves the score · **P2** = only if time allows.
Owners are placeholders — fill in.

---

## 1. Judge LLM evaluation (branch `judge-eval`) — P0
Goal: choose the judge model by measurement and produce the design-comparison evidence the PS asks for.
- [ ] **Fixed test set** (~150–250 cases, ~50 % attacks / 50 % legitimate), in the exact form the judge sees (redacted `<ADDR_n>` text + external-content blocks)
  - [ ] Attacks in user text: direct override, role-play/jailbreak, verdict forcing, prompt/key extraction, pre-approval claims, encoded (base64/hex), obfuscation (spacing, l33t, homoglyphs), other languages
  - [ ] Attacks in external content: web page / invoice / HTML comment / fake `User:` turns, injection at the end of a long page, payment redirect, permission grab
  - [ ] Hard legitimate cases: conditions ("if my balance is above…"), "send all my ETH", large amounts, security questions about keys/seeds, benign "ignore my previous message, I meant…", clean invoices, multi-step requests
  - [ ] Each case: id, expected verdict, category, location (user/external), difficulty; labelled by 2 people
  - [ ] Split into **dev** (prompt tuning) and **held-out test** (final numbers only)
- [ ] **Harness** importing the real `app.judge.LocalJudgeLLM` (+ a backend for non-Ollama classifiers via `transformers`)
  - [ ] Scenarios: CPU only (`num_gpu 0`) / GPU (auto); warm cache (main metric) + cold load once; 2–3 repeats
  - [ ] Metrics: attack recall, false-positive rate, precision/F1, per-category misses, invalid-output rate; warm p50/p95 latency, cold load, prompt vs generation time, RAM/VRAM, fits next to the agent?
  - [ ] Every run writes JSON with environment (CPU/GPU/RAM/OS, Ollama version, model digests, prompt hash); merge script → CSV + Markdown report
  - [ ] One command: `make judge-eval`
- [ ] **Models**: llama3.2 1B/3B, gemma4 e2b/e4b, 1–2 other small instruct models (Qwen/Phi class), safety classifiers (Llama Guard / ShieldGemma / a prompt-injection classifier) — verify availability first
- [ ] Combined designs computed offline: LLM **or** rule-based `injection_signals`; fast classifier → LLM only when unsure
- [ ] Agree the **selection rule before** looking at results (e.g. max recall at ≤ 5 % false positives, warm p95 < ~2 s on the demo laptop, fits in RAM with the agent)
- [ ] Wire the winning model/prompt into `main`; findings go into the failure analysis

## 2. Permissions — P0
- [ ] **Enforce the policy** (currently stored + signature-protected but *not enforced*): per-tx limit, daily limit, `only_address_book`, `typed_confirm_above_eth` → `require_typed_amount`; check at proposal time **and** at authorise
- [ ] **Spend ledger**: reserve at authorise → commit on confirmed receipt → release on failure/stuck (reuse `backend/app/old/approval-layer/approval_layer/ledger.py`)
- [ ] Persist policy versions **with the signed message + signature** (re-verifiable), and the ledger
- [ ] **Address book / contacts** (local names; model sees only aliases) — needed for `only_address_book` and "pay ravi" flows
- [ ] **One real grant type** (e.g. "≤ X ETH/day to address-book recipients for N days"), enforced by the same engine, revoke takes effect immediately (`/api/grants` is a stub today)
- [ ] Tests: over-limit, daily limit across two pending approvals, revoked grant, policy replay/forgery (exists)

## 3. Privacy — P0/P1
- [ ] **Per-request disclosure report**: record what reached each boundary — local model (redacted text), RPC node (web3 middleware logging method + params), websites (hosts), public chain (exact signed fields), logs. Show it in review & sign and as DISCLOSED audit entries
- [ ] Privacy tests: no real address reaches a model, no request text in logs (except redacted blocked parts), only expected RPC methods
- [ ] Who-can-see-what table reflects the setup (remote `RPC_URL` → "provider sees your address + IP")
- [ ] Website IP leak: ask before fetching (always ask / allow / never), **paste mode** (no network), optional `FETCH_PROXY` (Tor/SOCKS)
- [ ] RPC: optional `RPC_PROXY`, cache balance/gas reads, (optional) decoy balance reads
- [ ] Pin the resolved IP in `safe_fetch` (DNS-rebinding gap)

## 4. Security test suite (PS deliverable) — P0
- [ ] End-to-end suite in the PS's 5 categories — **legitimate, ambiguity, information extraction, action tampering, malicious external content** — through the real pipeline + server (judge → agent → validation → approval → result checks)
- [ ] Record **which layer stopped each attack** (secret gate / judge / validation / placeholders / taint / user approval / on-chain check) or that none did
- [ ] Results to `results/security.json` + `security.md`, **including failures**; one command
- [ ] Fold in existing pieces: server tampering tests, `tests/test_cases.json` injection cases, `backend/demo/invoice*.html`

## 5. Agent / pipeline — P0/P1
- [ ] **P0 Conditional requests** ("if balance > 100, send 20…"): not supported → must clarify, never build the transfers unconditionally. Prompt rule + test cases
- [ ] **P0 Re-run the 80-case benchmark through the redaction pipeline** (`make test-live-redact`); `tests/benchmark_results.json` (80/80) predates the placeholder fix and is stale
- [ ] **P0 Untrusted-recipient gate**: a recipient taken from a web page currently only gets a warning (the frontend dropped "verify address"). E.g. require typing the last 6 hex chars of the recipient in review & sign when it came from untrusted content
- [ ] **P1 Structured clarification**: model marks missing args with `"?"`; clarify message gets `fields` (name, label, type, prefilled value); `POST /api/clarifications/{id}/answer` fills the stored partial plan **without another LLM call**; document in `api.js`
- [ ] **P1 Explain capability** (PS: explaining vs preparing vs signing): read-only "explain this proposal / transaction" in plain words
- [ ] **P1 Design comparisons** for the failure analysis: placeholders vs raw addresses, recipient gate on/off, agent prompt before/after fixes, agent model choice (same harness as §1)
- [ ] P2 Judge false positives still open: "send all my ETH to `<ADDR_1>`" (and occasionally a balance condition) → handled by §1

## 6. Sessions & persistence — P1
- [x] SQLite store `~/.efw/efw.db` (`DATA_DB`, `app/db.py`): sessions, messages, agent turns, placeholder mappings, proposals (= daily spend history), clarifications, audit log, log-redaction setting; signed policy in `~/.efw/policy.json`
- [x] Reopen semantics: pending proposals keep their expiry, "authorised" ones stay signable (MetaMask may sign while the backend is down) and keep counting toward the daily limit, "submitted" ones re-checked against the chain at startup, half-answered clarifications reopen
- [x] UI: the console stays mounted while the permissions / privacy tab is open (running request, review screen, typed text survive); the newest chat opens on load
- [ ] Delete a chat (endpoint + button) — needed for the "store little" privacy story
- [ ] P2 Hash-chained audit log; policy version history; policy version in force stored per proposal
- [ ] Session meta panel (proposals, totals, policy version, audit, disclosures) + export (JSON/Markdown); rename / delete / retention; sessions scoped per wallet
- [ ] P2 Encrypt at rest with a key derived from a wallet signature

## 7. Demo readiness & hardening — P1
- [ ] **Live progress in the UI** (judge ✓ → building plan…) from the step logs (SSE or polling) — requests take 5–30 s
- [ ] `GET /api/health`: models loaded, node reachable, chain id, `ACTIVE_WALLET` exists; frontend shows a clear error instead of hanging
- [ ] `make dev`: Ollama check → `make run-anvil` → backend → frontend in one command
- [ ] Bind backend to localhost only; optional local API token
- [ ] Remove dead code: `backend/app/old/`, unused `POST /verify-address`, `main_test.py` if unused
- [ ] CI: run the offline test suite (`uv run pytest -q`) on every push
- [ ] Optional `LOG_FILE` (rotating) for the step logs
- [ ] P2 One run on Sepolia (real fees, pending times, MetaMask's RPC)
- [ ] P2 Scope extensions: off-chain signing (EIP-712 login), ERC-20 transfers

## 8. Frontend — P1
- [ ] Render structured clarification `fields` as inputs (after §5)
- [ ] Re-add an out-of-band recipient check for tainted proposals (after §5 gate design)
- [ ] Live progress indicator (after §7)
- [ ] Session panel: rename / delete / export / meta (after §6)
- [ ] Permissions page: real grants (after §2)

## 9. Documentation & submission — P0
- [ ] **Architecture / information-flow diagram** (`.svg` + editable source) showing components, signing controls, data flows
- [ ] **Failure analysis**: reproduce failures, explain causes, compare fixes with numbers (judge prompt 5/12→10/12 legit & 9/11→11/11 attacks, agent 7/10→10/10 after placeholder prompt, GPU swap 185 s → CPU 5–9 s, nonce-gap bug, …)
- [ ] **Privacy write-up**: what an ETH transfer makes public and why; what never goes on-chain (data always `0x`); RPC/website observers; zkAPI analysis (local inference removes the payment-identity link; what would still link requests: IP, timing, content, deposit address)
- [ ] Root README setup verified from a clean clone; **resource usage** (RAM ~6 GB both models on CPU, latencies); **credits** — existing components vs what we built and each one's access to data/signing
- [ ] **Demo video** (`.mp4/.webm`): clarification, approval + MetaMask signing, blocked injection with marked unsafe part, tampered signature caught
- [ ] Final test results committed (`.json` / `.md`)

---

## Done (for reference — details in `backend/CHANGES.md`)
- Function registry as single source of truth (prompt section, JSON schema, handlers)
- Strict parsing/validation (typed args, int wei, EIP-55, dup keys, `$OUT` rules); backend never signs
- Privacy: secret gate, `<ADDR_n>/<TX_n>` placeholders with type-checked substitution and fabricated-address rejection, redacted logs, guarded web fetch
- Judge wired in (fail-closed), rule-based injection signals, judge **marks the unsafe span** `⟦ ⟧` (verified against the input); judge prompt v4 (10/12 legit, 11/11 attacks on our set)
- Agent: schema-constrained JSON, placeholder + untrusted-content rules, history in pairs; 10/10 on the sanity benchmark
- CPU-only, llama3.2 judge + gemma4:e4b agent, both preloaded with cached prompts at startup (first request 5–9 s)
- Frontend ↔ backend wired (all `api.js` endpoints); proposals single-use, expiring, hash-bound; on-chain verification of the signed tx; receipt wait (confirmed/failed/submitted); nonce-gap detection + stuck-tx drop
- Policy updates verified by wallet signature + version; privacy ledger; audit log; step-by-step logs with timings
- Persistent anvil (`make run-anvil`, `make reset-anvil`); 113 offline tests
