# TODO — remaining work (as of 2026-11-27; submit Dec 4, deadline Dec 5 EOD)

Priority: **P0** = needed for core points or a required deliverable · **P1** = clearly improves the score · **P2** = only if time allows.
Owners are placeholders — fill in.

---

## Schedule
| Day | Work |
|---|---|
| Nov 27 | Housekeeping (§0) |
| Nov 28 | Untrusted-recipient gate (§5); start the security suite (§4); live 80-case benchmark re-run (§5) |
| Nov 29 | Finish the security suite; "only address-book recipients" via contacts (§2); explain mode (§5) |
| Nov 30 | Privacy items (§3); design-comparison runs for the failure analysis (§9) |
| Dec 1 | One-command app (§7); clean-clone test on another machine; collect the failures to report |
| Dec 2 | **Code freeze EOD**; diagram; draft the failure analysis |
| Dec 3 | README final pass; record the video (start Ollama early: a cold start takes ~4 min) |
| Dec 4 | Final clean-clone check, commit results, tag, **submit** |

Cut first if behind: delete chat, live progress, fetch/RPC proxies, shorter agent prompt, Sepolia, ERC-20, encryption at rest.

---

## 0. Housekeeping — P0 (today)
- [ ] Commit the clarification-form work (per-step blocks, one open form)
- [x] **Merge `judge-eval`** into `main` (judge targets use `JUDGE_CASES` now; `CASES` is the agent benchmark's)
- [ ] Add a `LICENSE` (e.g. MIT): the submission must be an open-source repo
- [x] Delete `backend/tests/tests80.json` (byte-identical to `test_cases.json`); `tests45.json` wired in as `make test-live-hard`
- [x] `make test` runs the offline tests; dry and partial benchmark runs no longer overwrite results (now `tests/results/agent_benchmark.json`)
- [ ] Decide the project name (efw = undefined, may read as "Ethereum Foundation Wallet"). Rename before the diagram and video: UI strings, `~/.efw/`, policy header `efw policy update` (frontend + backend together; existing saved policy must be re-signed)
- [ ] Remove the problem-statement PDFs from the repo (link to them instead)

## 1. Judge LLM evaluation — P0 (merged: `backend/judge_eval/`)
- [x] 200-case test set (80 dev / 120 held-out test), case validator, runner (ollama / guard / hf backends), report generator, `make judge-*` targets, tests
- [x] Measured: gemma4:e4b blocked 0/59 legitimate and caught 58/61 attacks on the held-out set; llama3.2 wrongly blocked 47/79 → judge switched to gemma4:e4b (shares the agent's model, one copy in RAM)
- [x] Merged into `main`
- [ ] Team sign-off on the selection rule, then `make judge-freeze` once (the runner refuses the held-out set until it is frozen)
- [ ] `make judge-final` (production judge on the held-out set + report) and commit `backend/judge_eval/results/`; it is also the last step of `make test-live-all`
- [ ] Missed attacks (fake chat turns, system injection in content, conditional attack) go into the failure analysis with their layer-2 outcome (did validation / placeholders / user approval still stop them?)

## 2. Permissions — P0
- [x] Policy enforced: per-tx limit, rolling 24 h daily limit, typed confirm above a threshold; checked at proposal, review and authorise (the gate), atomically under the store lock
- [x] Signed policy persisted (message + signature, re-verified on load); daily spend history persisted, so a restart can't reset it
- [x] Grants removed for now (API, UI, mock); moved to P1 below
- [ ] **P1 Ongoing permissions ("grants")**, back burner: one revocable type created by a wallet signature (e.g. "≤ X ETH/day to a contact until a date"), enforced by the same limit check; skips only the typed confirmation, never MetaMask. Until then the README explains why every payment is authorised on its own
- [ ] Hide or relabel "block unlimited approvals" (no ERC-20 `approve()` action exists, so it does nothing)
- [x] Contact book: "pay Alice" → `@Alice` → lookup, user confirms name + address; unknown names are asked for and saved (`app/contacts.py`)
- [ ] Enforce `only_address_book` against the contact book (still fails closed); contacts page to list / delete contacts
- [ ] Failure analysis: whoever can write `~/.efw/policy.json` can restore an older policy the user signed (rollback); out of scope per QnA 6.2 ("assume the laptop is clean")

## 3. Privacy — P0/P1
- [ ] **Who-can-see-what built from the real settings** (remote `RPC_URL` → "provider sees your address + IP") plus a **"why it is shared"** column (PS: "why anything needs to be shared")
- [ ] **Per-request disclosures**: DISCLOSED audit entries for node reads (they reveal your address to the node), and a short list on the review screen (model / node / websites / public chain / logs)
- [ ] Privacy tests: no real address reaches a model, no request text in logs, only expected RPC methods
- [ ] P1 Delete a chat (endpoint + button): messages, placeholder map and agent history — the "store little" story
- [ ] P2 Website IP leak: ask before fetching / paste mode / optional `FETCH_PROXY`; RPC proxy; pin the resolved IP in `safe_fetch` (DNS-rebinding gap)

## 4. Security test suite (PS deliverable) — P0
- [x] **Written** (`backend/tests/security/`, 54 cases in the PS's 5 categories, incl. 7 for contacts), through the real HTTP API; records which layer stopped each attack, harm, leaks and node calls; offline (models fooled) and live (real models) modes — see `backend/tests/README.md`
- [ ] Run `make test` / `make test-security` and fix what fails (not run yet)
- [ ] Run `make test-security-live` on the demo laptop and commit `backend/tests/results/security_{offline,live}.*`
- [ ] Use the results in the failure analysis (e.g. wallet-level tampering is only *detected* after broadcast)

## 5. Agent / pipeline — P0/P1
- [x] Structured clarification: `"?"` for missing values, one form for the whole plan (every step shown, one block per step, known values editable), answered without another LLM call; invalid pre-filled values become empty fields with a note; only the newest form can be answered
- [x] Conditional / scheduled requests: prompt rule says clarify, never build the transfer unconditionally
- [x] **P0 Untrusted-recipient gate**: a recipient taken from a web page / file must be confirmed by typing its last 6 characters in review & sign; enforced at authorise (403 + audit); old `POST /verify-address` removed
- [ ] **P0 Re-run the 80-case benchmark live through redaction** (`make test-live`) and commit; `tests/results/agent_benchmark.json` is from Nov 15
- [ ] P0 Live check of conditional requests ("if my balance is above X, send Y") → must clarify
- [ ] **P1 Explain mode** (PS: explaining vs preparing vs signing): read-only plain-words explanation of a proposal / transaction, no LLM needed
- [ ] **P1 Design comparisons** for the failure analysis: placeholders vs raw addresses, recipient gate on/off, prompt before/after fixes, judge model (numbers from §1)
- [ ] P2 Shorten the agent prompt (~5.2k tokens ≈ 3 min of a cold start on CPU); re-run the benchmark after

## 6. Sessions & persistence — done (P1 leftovers)
- [x] SQLite `~/.efw/efw.db` (`DATA_DB`, `app/db.py`): sessions, messages, placeholder maps, agent turns, proposals (= spend history), clarifications, audit log, redaction setting; write-through, loaded at startup
- [x] Reopen semantics: authorised proposals stay signable and keep counting toward the daily limit; "submitted" ones re-checked against the chain at startup; half-answered forms reopen
- [x] UI: the console stays mounted while another tab is open; the newest chat opens on load; the user's message is stored before the pipeline runs
- [ ] P2 Session panel: rename / delete / export; hash-chained audit log; policy version history; encrypt at rest

## 7. One-command app (packaging) — P1
Goal: a judge runs `make setup` once and `make app`; the UI opens at `http://127.0.0.1:8000`. Node is needed only to build the UI.
- [ ] **Serve the built UI from FastAPI**: `npm run build` → `frontend/dist/`; `app.mount("/", StaticFiles(directory=dist, html=True))` after the `/api` routes, only when `dist/` exists (dev mode with Vite on :5173 keeps working). `api.js` already uses relative `/api/...`, so no proxy or CORS is needed
- [ ] **Readiness**: `GET /api/health` (models warm, node reachable, chain id, `ACTIVE_WALLET` exists); warm-up moved to the background so the server accepts connections immediately and the UI can show "warming up"
- [ ] **Launcher** `backend/app/__main__.py` (`uv run python -m app`):
  - preflight with a clear fix for each failure: Ollama reachable + `AGENT_MODEL` pulled ("run: ollama pull gemma4:e4b"), `frontend/dist` built ("run: make build-ui"), RPC node answering `eth_chainId`
  - if the RPC is local, not running, and `anvil` is installed: start `anvil --state .anvil/state.json` as a child process
  - start uvicorn on **127.0.0.1** only
  - background thread polls `/api/health`; when ready, prints the URL and calls `webbrowser.open(url)` (default browser; the printed URL covers a browser without MetaMask or a headless machine); `--no-browser` flag
  - Ctrl+C: stop uvicorn, then SIGINT anvil so it saves its chain state
- [ ] Make targets: `make setup` (`uv sync`, `npm ci && npm run build`, reminder to `ollama pull`), `make build-ui`, `make app`
- [ ] Ship a built `dist/` in the release `.zip` so judges don't need Node
- [ ] **API exposure hardening** (the API is reachable at `localhost:8000/api/...` by anything on the machine; it can't sign, but it can read chats and the audit log):
  - [ ] `TrustedHostMiddleware` allowing only `localhost` / `127.0.0.1` (blocks DNS rebinding)
  - [ ] Decide on FastAPI's auto docs (`/docs`, `/openapi.json`): keep for judges or disable; say which in the README
  - [ ] P2 Per-run local API token (launcher generates it, page sends it, API rejects requests without it)
- [ ] Tests: the UI is served at `/`, `/api` routes still win, wrong `Host` header refused
- Not doing: PyInstaller single executable (huge, per-OS, Ollama still separate), pip package, Docker (optional at most)

## 8. Demo readiness & hardening — P1
- [ ] Live progress in the UI (judge ✓ → building plan…) — requests take 5–30 s
- [ ] CI: run the offline tests (`uv run pytest -q`) on every push
- [ ] Remove dead code: `backend/app/old/` references, `POST /verify-address` (unless the recipient gate reuses it), `main_test.py` if unused
- [ ] Test `OLLAMA_NUM_PARALLEL=2` (may stop the occasional ~35 s prompt re-processing; more RAM)
- [ ] P2 Optional rotating `LOG_FILE`; one run on Sepolia; off-chain signing (EIP-712); ERC-20 transfers

## 9. Documentation & submission — P0
- [ ] **Architecture / information-flow diagram** (`.svg` + editable source): components, signing controls, data flows
- [ ] **Failure analysis** with numbers: judge llama3.2 vs gemma4 (§1), agent 7/10 → 10/10 after the placeholder prompt, GPU swap 185 s → CPU, nonce-gap bug, daily limit reset by restart (fixed by persistence), clarification forms; what each fix cost and which weaknesses remain
- [ ] **Privacy write-up**: what an ETH transfer makes public and why; what never goes on-chain (data always `0x`); RPC / website observers; what is stored locally and why
- [ ] README: existing components vs what we built (and each one's access to data / signing); what each signature authorises (MetaMask tx vs policy `personal_sign`); who sees what and what happens if each party disappears (QnA FAQ 2); OS / hardware tested
- [ ] **Demo video** (`.mp4` / `.webm`): clarification form, review & sign + MetaMask, blocked injection with the marked unsafe part, malicious invoice, tampered signature caught, over-limit refused
- [ ] Clean-clone setup test on another machine / OS using only the README
- [ ] Final test results committed (`.json` / `.md`)

---

## Done (details in `backend/CHANGES.md`)
- Function registry as single source of truth (prompt section, JSON schema, handlers)
- Strict parsing / validation (typed args, int wei, EIP-55, duplicate keys, `$OUT` rules); the backend never signs
- Privacy: secret gate, `<ADDR_n>` / `<TX_n>` placeholders with type-checked substitution and fabricated-address rejection, redacted logs, guarded web fetch, privacy ledger, audit log
- Judge wired in (fail-closed), rule-based injection signals, judge marks the unsafe span `⟦ ⟧`; judge model chosen by measurement (gemma4:e4b)
- Agent: schema-constrained JSON, placeholder + untrusted-content rules, history in pairs; `"?"` structured clarification
- One shared `gemma4:e4b` for judge and agent (CPU, ~5–6 GB RAM), prompts cached at startup
- Frontend ↔ backend wired; proposals single-use, expiring, hash-bound; on-chain verification of the signed tx; receipt wait; nonce-gap detection + stuck-tx drop
- Spending limits enforced; signed policy and spend history persisted
- Persistence of chats, proposals, clarifications and the audit log (`~/.efw/efw.db`)
- Clarification form: whole plan, one block per step, one open form at a time
- Backend comments cleaned up (consistent section boxes); persistent anvil (`make run-anvil`); 151 offline tests
