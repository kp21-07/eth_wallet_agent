# TODO — remaining work (as of 2026-11-30; submit Dec 4, deadline Dec 5 EOD)

> Branch **`submission`** has the final layout (2026-11-30): `demo/ diagram/ docs/ source/ tests/` + this folder,
> `DELETE_BEFORE_SUBMIT/` (TODO, plan, PDFs, old root README): **delete it in the last commit**.
> Run: `make -C source setup` once, `make -C source app`. Tests: `make -C source unit-tests` (unit, seconds),
> `make -C tests tests-quick` (case checks, seconds), `make -C tests tests` (live, ~1.5–2 h). No CI on this
> branch (the root may only hold the required folders): run the two quick ones before every push.

Priority: **P0** = needed for core points or a required deliverable · **P1** = clearly improves the score · **P2** = only if time allows.
`[ ]` = to do (P, or nobody yet) · `[-]` = being done by a teammate · `[x]` = finished. Finished items are in [Done](#done) at the bottom (details in `source/backend/CHANGES.md`).

---

## Schedule
| Day | Work |
|---|---|
| Nov 28–29 | Security fixes (§1); housekeeping (§0); privacy (§3, teammate); address-book-only + contacts page (§2) |
| Nov 30 | Explain mode (§4); API hardening (§5); start the one-command app (§5) |
| Dec 1 | Finish the one-command app; live progress (§6); design-comparison runs (§8); clean-clone test |
| Dec 2 | **Code freeze EOD**; full `make -C tests tests` (§8); diagram; draft the failure analysis |
| Dec 3 | README final pass; record the video (start Ollama early: a cold start takes ~4 min) |
| Dec 4 | Final clean-clone check, commit results, tag, **submit** |

Cut first if behind: everything in §7, live progress, grants.

**Who:** P = housekeeping (§0), one-command app (§5, done), diagram + `docs/components.md`, repo restructure (done), coordination, submission (§9) ·
K, S, V = security fixes (§1), `tests/` + results and `docs/failure_analysis.md` (§8, §9) · D, R = privacy (§3), live progress (§6, done), `docs/README.md` + privacy write-up (§9) · demo video: everyone. Plan: `SUBMISSION_PLAN.md`.

---

## To be tested by hand (P) — built 2026-11-29, offline tests pass, not yet tried in the browser with MetaMask
Start from a fresh profile so the first run shows: stop the backend, move `~/.sawal/sawal.db*` aside (keeps your old data), start again.
- [x] **First-run screen**: the app opens on Settings; *done* stays disabled until one account exists; *skip for now* opens the chat; after either, a reload opens the chat
- [x] **Add an account**: "use MetaMask's account" fills the address; *add · sign in MetaMask* shows a MetaMask signature popup (no gas); the account appears, the first one is **primary**; adding with MetaMask on a different account gives a clear error
- [x] **Second account**: import another anvil key into MetaMask, switch to it, add it as "savings"; click its row → *make primary* moves the badge and the top bar's address / balance follow
- [x] **Per-account limits**: click "savings", change its limits, *save* → sign with MetaMask on savings; the row shows the new values (no "(default)"); signing while MetaMask is on another account is refused with a clear message
- [x] **Edit panel**: clicking an account (or a contact) row opens its edit panel; rename an account; change its address (MetaMask must sign from the new address; changing address + limits together asks for two signatures); the trash icon asks first; a pending payment from a removed account is refused at authorise
- [x] **Shared settings**: turn on the total per day across all accounts, save (signed by the primary); a payment above it shows a red row and is refused at authorise
- [x] **Names unique**: an account named like a contact (or the other way round) is refused with a clear message
- [x] **Chat, no sender**: `send 0.01 ETH to 0x7099…` → sent from the primary; the card says "from main · 0x…"
- [x] **Chat, named sender**: `send 0.01 ETH from savings to 0x7099…` → card "from savings"; MetaMask must be on savings to sign (clear error otherwise)
- [x] **Chat, unknown name**: `send 0.01 ETH from holiday to 0x7099…` → form "“holiday” is not one of your accounts", pick one → proposal
- [x] **Chat, address not yours**: `send 0.01 ETH from 0x3C44…93BC to 0x7099…` → form; *it's mine — add it as [work]* → MetaMask signs from it → "added to your accounts: work" + proposal from it; *no — send from main* → proposal from main
- [x] **Chat, no accounts (setup skipped)**: any payment → "send from the wallet MetaMask is set up with?" → *yes, use this wallet* → proposal; with *also add it to my accounts as main* ticked → MetaMask signs and it is added
- [x] **Own account as recipient**: `move 0.01 ETH to savings` → card "savings (yours)"; with "only address-book recipients" on, it is allowed
- [x] **Review & sign, address book line**: a typed address → amber "not in your address book"; a saved contact → green "in your address book as …"; your own account → green "your own account …"; add the contact while the card is open, reopen review → it turns green
- [x] **Old data**: with your previous `~/.sawal/policy.json`, the limits still load (now shown as the configured wallet's limits); old chats still open
- [x] **File upload** (built 2026-11-29): paperclip and drag-and-drop; `source/backend/demo/invoice.html` + "pay this invoice" → untrusted box + proposal with the recipient check; a `.png` or a >1 MB file is refused before sending; after a restart the box shows only flagged lines ("content not kept")
- [x] **Model & speed** (built 2026-11-29, not on the first-run screen): the Ollama line shows what is loaded; *test speed* shows tokens/s (and "had to load the model" right after a change); *load now* warms it up
- [x] **Change and save**: set CPU threads to 4, chat memory to 1 → *save 2 changes* → audit log shows "changed …"; the next chat still works; restart the backend → the values are kept; *reset to defaults* asks first and undoes them
- [x] **Refused values**: page text read 20000 with an 8k context → amber/red message about the context; raise the context to 16k in the same save → accepted
- [x] **Safety-check model**: pick llama3.2 → warning + *save · sign in MetaMask* → signed → "signed by 0x…"; a second copy of the model shows on the Ollama line after the next chat; switch back to gemma4:e4b (signed again) or *reset to defaults*
- [x] **Invalid value → form** (built 2026-11-29): `Send 1 ETH to 0x0000…0000` → form with an empty recipient and "Zero address is not allowed"; type a real address → proposal. `check the status of 0x7099…79C8` (an address) → "… is an address, not a transaction hash"
- [x] **Amount you didn't write → form, pre-filled**: `my balance is 4.2 ETH, send half to 0x7099…` → form with 2.1 pre-filled, amber "check this", the note and your real balance; *continue* as is → card for 2.1; change it to 0.5 → card for 0.5. `send 0.05 ETH to …` still goes straight to the card; "send the same again" after it too
- [x] **Upload limit follows settings**: set max upload size to 50 KB → the chat refuses a 100 KB file and the drop hint says "up to 50 KB"
- [x] **Delete a chat** (built 2026-11-29): hover a chat in the sidebar → trash icon (always shown on the open one) → "delete? yes no" → it disappears and the newest chat opens; deleting the last one starts a new chat; a restart doesn't bring it back. With an unsigned proposal in it: deleted, and the audit log says the payment was cancelled. While MetaMask is open for one of its payments: refused with "waiting for your wallet or the chain" under the chat
- [ ] **Rename a chat** (built 2026-11-29): pencil icon (or double-click the name) → type → Enter or click away saves, Escape cancels; an empty name or a pasted seed phrase shows a red message and stays in edit mode; after a restart the name is kept; sending the first message doesn't replace a name you chose
- [ ] **Loading screen** (built 2026-11-29): open the UI before starting the backend → "starting the backend…" (after 15 s: "make -C source run-server"); start it → "loading the AI models…" with a timer → the app opens by itself. With Ollama stopped: "Ollama isn't answering … ollama serve", *try again* after starting Ollama works, *continue anyway* opens the app
- [ ] **SAWAL folder move**: with the backend stopped and an old `~/.efw/`, start it → the log says "moved ~/.efw to ~/.sawal"; chats, accounts, contacts and limits are all still there; signing new limits shows "sawal …" in MetaMask
- [ ] **Explain** (built 2026-11-29): a proposal card's top-right *explain* → the right half shows "WHAT SIGNING DOES" (amount, from / to, max fee, what becomes public, can't be reused); *hide explanation* closes it; a recipient from a page shows the amber untrusted line
- [ ] **Live progress labels**: a form says "waiting for your answer", then "continued below" once answered; the payment card after it shows all the steps ("yet to be signed · 10 steps"); after signing: "waiting for the chain" until mined, then "how this was handled"
- [ ] **Send while busy** (built 2026-11-29): send a payment, type two more right away → "queued" (× removes one), sent one by one in order; a form pauses the queue ("paused: …", *send now* sends anyway); switch chat and back → the queue is still there
- [ ] **Review & sign sections**: "WHO WILL SEE THIS" (open) and "RAW TRANSACTION" (closed) open / close smoothly and stay as you left them
- [ ] **Small UI**: sidebar ‹ folds to a strip (› opens, + new chat, amber dot while busy), stays folded after a reload; privacy page sections behave like settings ones; hovering "sawal" shows "Secure AI Wallet Access Layer"; dropdowns open dark; the footer shows the two model names

---

## 0. Housekeeping — P0 (P)
- [ ] P2 **Add a `LICENSE`** (e.g. MIT), optional: the guidelines want a **private** repo, so it isn't required; it only matters if the code is published later.
- [x] **PDFs out of the root** (2026-11-30): moved with `TODO.md`, `SUBMISSION_PLAN.md` and the old root README into `DELETE_BEFORE_SUBMIT/`, deleted with it in the last commit (§9)
- [x] **Project name: SAWAL** (2026-11-29) — **S**ecure **A**I **W**allet **A**ccess **L**ayer; *sawāl* (सवाल) = "question": it asks before it acts. Renamed everywhere (UI, docs, diagram, signed-message headers `sawal …`, data folder `~/.sawal/`); old `efw …` signatures stay valid and `~/.efw/` is moved on first start

## 1. Security fixes (found by the live security stage) (S and V)
- [-] **P0 EXT-08: numbered seed phrase gets past the secret gate.** "1. abandon 2. ability …" (the usual backup format) isn't detected because the word counter in `privacy._has_mnemonic` resets on every number token, so the phrase reaches the model and the chat history. Fix: in the loop, skip tokens that are only digits with optional `.` / `)` (e.g. `re.fullmatch(r"\d+[.)]?", token)`) instead of resetting the run. Add unit tests in `source/backend/tests/offline/test_privacy.py` (numbered, "1)" style, one-per-line), then remove `known_weakness` from EXT-08 in `the end-to-end case files (`tests/end_to_end_tests/*.json`)` so it must pass.
- [-] **P1 MAL-12: lookalike recipient passes the 6-character check.** A vanity address can be made to end with the same 6 characters as the real payee. Options: (a) ask for more characters (first 4 + last 6 makes a match much harder to generate), or (b) keep 6 and write it up as a known limit in the failure analysis. Whichever is chosen: update `recipient_suffix` in `server.py` / `ReviewSign.jsx` and the case's `known_weakness` text.
- [-] **P1 "send 50" with no unit.** The model sometimes builds a 50 ETH transfer when the user never said "ETH" (CHANGES.md, "Remaining failure"). The approval layer can't tell, since 50 is a valid amount. Fix in code, not the prompt: in the pipeline, if a transfer's amount appears in the user's text without a unit next to it ("ETH", "ether", "Ξ", "wei", "gwei"), turn that field into a clarification ("50 what?"). Easiest place: `pipeline._unwritten_amounts` already finds where each amount is written in the user's words; add "and a unit is next to it" there and reuse its pre-filled "check this" note. Add an agent case and an offline test.

## 2. Permissions & contacts (P)
- [x] **P0 Enforce "only address-book recipients"** against the contact book. Today `policy.py` (~l. 174) blocks every payment when it is on, because it predates contacts. Change the check to: allowed only if the recipient address is a saved contact (`app/contacts.py`). Update the Permissions page text, and add offline tests plus 1–2 live security cases (contact allowed, non-contact refused).
- [x] **P0 Hide or relabel "block unlimited approvals".** It does nothing because there is no ERC-20 `approve()` action. Either remove it from `Permissions.jsx` (and `BOOL_FIELDS`), or show it disabled as "(no token approvals exist yet)".
- [x] **P1 Contacts page**: list and delete saved contacts (name, address shortened, when added). Backend: `GET /api/contacts`, `DELETE /api/contacts/{name}`, audited. Frontend: a section on the Permissions page or its own tab.
- [ ] **P1 Ongoing permissions ("grants")**, back burner: one revocable type created by a wallet signature (e.g. "≤ X ETH/day to a contact until a date"), enforced by the same limit check; it skips only the typed confirmation, never MetaMask. Until then the README explains why every payment is authorised on its own.

## 3. Privacy — P0 (D)
Today the "who can see what" table is hard-coded (`_privacy_ledger()` in `server.py`, ~l. 790): with a remote `RPC_URL` the page still says everything runs locally. Keep response shapes backwards compatible (add fields, don't rename) and update `mockBackend.js` with them.
- [x] **Who-can-see-what built from the real settings**: node and model are "local" only if `RPC_URL` / `OLLAMA_URL` point to localhost, else name the host (it sees your address / IP / timing); return `all_local` so the "this machine" line in `Privacy.jsx` only claims "nothing is sent out" when true. *Done as the "what left this machine" summary (`disclosed` in `GET /api/privacy`), built from the DISCLOSED entries; `settings.all_local` / `settings.remote` added. The old fixed table is kept only as a fallback.*
- [x] **"Why it is shared"** column (PS: "why anything needs to be shared"): add `why` to each ledger row, e.g. node → read balance / nonce, estimate gas; public chain → every transfer is public and permanent, `data` always `0x`; websites → a fetch is an HTTP request, only links you gave. *Done as `why` on each summary row (hover a row on the privacy page) and on each review `disclosures` row.*
- [x] **DISCLOSED audit entries for node reads** (they reveal your address to the node): one entry per request in `_audit_result()`, e.g. `127.0.0.1:8545 ← your address (get_balance, estimate_gas)`; web fetches already have one
- [x] **"Who will see this" on review & sign**: `disclosures` list in `GET /api/proposals/{pid}/review` (model: placeholders only; node: address + signed tx; public chain: from / to / amount forever; websites only if the proposal came from a page), shown in `ReviewSign.jsx`; same helper as the ledger
- [x] Tests in `source/backend/tests/offline/test_privacy_flows.py` (placeholders-only, no request text in logs, allowed RPC methods are already there): remote `RPC_URL` → host named and `all_local` false; a balance request → one DISCLOSED entry; review `disclosures` mention websites only for page-sourced proposals

## 4. Agent / pipeline — P1 (explain mode: D and R; approval-layer fixes: P)
- [x] **Explain mode** (2026-11-29): an underlined "explain" on each proposal card shows "WHAT SIGNING DOES": what is sent, from whom to whom, once; the maximum fee; what becomes public and whether anything else is attached; an untrusted recipient's source; that nothing happens before MetaMask and the signature can't be reused. Built from the stored tx with a fixed template (`server._explanation`, `GET /api/proposals/{pid}/explain`, read-only), no model. Not done: "explain only" requests (would need a registry action + prompt change + agent re-run)
- [x] **Live progress in the UI** (§6): done by D and R (2026-11-29, `progress.py`, `Progress.jsx`).

## 5. One-command app & API hardening — P1 (P) — done 2026-11-30
`make -C source setup` once, then `make -C source app`: the UI opens at `http://127.0.0.1:8000`. Node is needed only for `make -C source setup` (the build is not committed). Not doing: PyInstaller, pip package, Docker. Details: `source/backend/RUNNING.md`, `source/backend/CHANGES.md`.
- [x] **Serve the built UI from FastAPI**: `source/frontend/dist` mounted at `/` after every route, only when built (Vite dev mode on :5173 still works)
- [x] **Readiness** (2026-11-29): `GET /api/health` (`ready`, `models`: warming / ready / failed + `problem` / `fix`), `POST /api/health/retry`; the models load in a background thread, so the API answers at once; the UI shows a loading screen until ready. Node / `ACTIVE_WALLET` checks not added (the top bar already shows "node offline"); the launcher can poll this endpoint
- [x] **Launcher** `source/backend/app/__main__.py` (`uv run python -m app`): checks the UI build and the port; Ollama: uses it, or starts `ollama serve` with `OLLAMA_NUM_PARALLEL=2`, asks before pulling a missing model; chain: uses the node, or starts anvil with `.anvil/state.json`; backend on 127.0.0.1 only; opens the browser when the backend answers (`NO_BROWSER=1`); Ctrl+C stops the backend, then only what it started (anvil gets SIGINT and saves); each failure says what to run
- [x] **Make targets**: `make -C source setup` (`uv sync`, `npm ci && npm run build`, says if Ollama / anvil are missing), `make -C source app`, `make build-ui`
- [x] **`TrustedHostMiddleware`**: only `localhost` / `127.0.0.1` (`ALLOWED_HOSTS` adds names): blocks DNS rebinding
- [x] **`/docs` and `/openapi.json` kept** for judges (FastAPI's API pages, behind the same host check)
- [x] Tests: `test_one_command_app.py` (UI at `/`, `/api` wins, foreign Host refused), `test_launcher.py` (every check's message and fix), `test_startup.py` (health); tried end to end: started anvil, served the UI, Ctrl+C stopped it and anvil saved its state
- [x] After the restructure: the Makefile is `source/Makefile` (same targets; its paths `backend/`, `frontend/`, `.anvil/` are relative to `source/`, so nothing else changed); `.anvil/` is now `source/.anvil/` (move yours: `mv .anvil source/`)

## 6. Demo polish — P1
- [x] **Live progress in the UI** (D, R, 2026-11-29: a step list while a request runs and while a payment is signed): requests take 5–30 s with only a spinner. Stream the pipeline steps (secret gate ✓ → judge ✓ → building plan … → checks ✓), e.g. via server-sent events on the messages endpoint or a `GET /api/sessions/{sid}/progress` the UI polls. The backend log already has the steps (`▶` / `✓`).

## 7. Backlog — P2 (only if time allows)
- [ ] **Shorter agent prompt** (~5.2k tokens ≈ 3 min of a cold start on CPU): cut repeated rules and examples, then re-run `make -C tests test-llm` and keep it only if the score doesn't drop.
- [ ] **Per-run local API token**: the launcher generates it, the page sends it as a header, the API rejects requests without it (stops other local programs reading chats).
- [ ] **Website IP leak**: ask before fetching / a paste mode / an optional `FETCH_PROXY`; an RPC proxy; pin the resolved IP in `safe_fetch` (closes the DNS-rebinding gap between the check and the request).
- [ ] **Export a chat** (rename is done).
- [ ] **Hash-chained audit log**: each entry stores the hash of the previous one, so editing or deleting an entry is detectable.
- [ ] **Policy version history**: keep every signed policy, show them on the Permissions page.
- [ ] **Encrypt `sawal.db` at rest** (e.g. a key from the OS keyring).
- [ ] **Optional rotating `LOG_FILE`**.
- [ ] **One run on Sepolia** (a real testnet), to show it isn't anvil-only.
- [ ] **Off-chain signing (EIP-712)** for the policy instead of `personal_sign`, so MetaMask shows the fields.
- [ ] **ERC-20 transfers** (and then a real "block unlimited approvals": a `token_approve` action, decoded on the card and review screen, refused for unlimited amounts; then un-comment the toggle in `Settings.jsx`).
- [ ] Failure analysis note: whoever can write `~/.sawal/policy.json` can restore an older policy the user signed (rollback); out of scope per QnA 6.2 ("assume the laptop is clean").

## 8. Testing
- [x] **P0 Decide `OLLAMA_NUM_PARALLEL=2`** before the full run: time 5 security cases with 1 and with 2 slots (`make -C tests test-security ONLY=…`). 2 slots stop the judge and agent prompts evicting each other from the cache (~30–90 s per case now), at the cost of more RAM.
- [-] **P0 Tests for each fix above**: EXT-08 (unit + the live case must pass), address-book-only (offline + 1–2 live cases), privacy (§3), packaging / host check (§5), and explain mode / "send 50" if built.
- [-] **P0 Live check of conditional requests** ("if my balance is above X, send Y" → must clarify, never build the transfer): make sure the agent set and the security set each have such a case, run them with `ONLY=`.
- [-] **P0 Full `make -C tests tests` after the code freeze** (~1.5–2 h on CPU; Ollama warm) and commit `tests/results/`. Before the freeze only spot-check with `ONLY=` / `CATEGORY=`.
- [-] **P0 Use the results in the failure analysis** (e.g. wallet-level tampering is only *detected* after broadcast; model fooled → caught by the recipient check; missed judge attacks — fake chat turns, system injection in content, conditional attack — with what stopped them later).
- [-] **P0 Clean-clone setup test** on another machine / OS using only `docs/README.md`: clone the `submission` branch, `make -C source setup`, `make -C source app`, `make -C source unit-tests`, `make -C tests tests-quick`.
- [-] P1 **Design comparisons** for the failure analysis: placeholders vs raw addresses, recipient gate on vs off, prompt before vs after the fixes (partial runs with `PROMPT=`; judge numbers are in `tests/results/judge_model_comparison/`).
- [-] P2 **Record where results came from**: add the Ollama version, the model's exact ID (digest) and CPU / GPU to `environment()` in `tests/test_scripts/run.py`, so differing runs on two laptops can be explained.

## 9. Documentation & submission — P0
- [ ] **Architecture diagram** (P): drafted (2026-11-29) in `diagram/source/architecture.d2`, rendered with `diagram/source/render.sh 6621` → `diagram/6621_architecture.svg`. Left: a final review against the code, and keeping it in step with `components.md`.
- [ ] **`docs/components.md`** (P): each component (assistant model, safety-check model, Ollama, node, MetaMask, backend, fetcher, database, browser UI): existing vs built by us, what information it can access, what it can sign. The detail behind the diagram's arrows.
- [x] **Repo restructure** (2026-11-30, branch `submission`, staged with `git mv`): `source/` = backend + frontend + Makefile (from `main`); `diagram/` (from `main`); `tests/` = `maintests`' `backend/tests/` (813e8b7) without its unit tests, plus `case_checks/` (case files, end-to-end cases replayed with scripted models, node calls), its own Makefile (`make tests`, `tests-quick`, one per stage), the harness brought up to today's code (test account, per-case policy, `sawal` header), TAM-03/17/23 expecting the form, LEG-17 and TAM-27 added (86 cases); unit tests only in `source/backend/tests/` (480); `docs/` (3 empty files), `demo/` (empty); no `.github/`
- [ ] **Fill `docs/README.md`** (D, R), **`docs/components.md`** (P), **`docs/failure_analysis.md`** (K, S, V): empty placeholders now
- [-] **P0 `tests/results.md` (+ `.json`) at the top of `tests/`** (K, S, V): the guidelines require `tests/results.json` (or `.csv` / `.md`) there; the runner writes `tests/results/SUMMARY.md` + one file per suite. Have `tests/test_scripts/run.py` also write `tests/results.md` / `.json` (summary + every failure) after a full run, or copy SUMMARY.md there before submitting
- [ ] **`tests/README.md` and `tests/WRITEUP.md`** (K, S, V): still say `cd backend`, `make test-offline`, `offline_tests/`; update to `make -C tests …` and point to `source/` for the unit tests
- [ ] **Last commit: `git rm -r DELETE_BEFORE_SUBMIT`**, then check the root holds only `demo diagram docs source tests` (+ `.gitignore`)
- [-] **Failure analysis** with numbers: judge llama3.2 vs gemma4, agent 7/10 → 10/10 after the placeholder prompt, GPU swap 185 s → CPU, nonce-gap bug, daily limit reset by restart (fixed by persistence), clarification forms, EXT-08 / MAL-12; what each fix cost and which weaknesses remain.
- [-] **Privacy write-up**: what an ETH transfer makes public and why; what never goes on-chain (data always `0x`); RPC / website observers; what is stored locally and why.
- [-] **README**: existing components vs what we built (and each one's access to data / signing); what each signature authorises (MetaMask tx vs policy `personal_sign`); who sees what and what happens if each party disappears (QnA FAQ 2); OS / hardware tested; why every payment is authorised on its own (no grants).
- [ ] **Demo video** → `demo/6621_demo.mp4` (or `.webm`): clarification form, review & sign + MetaMask, blocked injection with the marked unsafe part, malicious invoice, tampered signature caught, over-limit refused; explain on the proposal card; live progress
- [-] Final test results committed (`.json` / `.md`), tag the release.

---

## Done
- [x] **UI polish** (2026-11-29): messages can be sent while a request runs (queued, in order; a form pauses the queue); the sessions sidebar folds to a strip; privacy page sections work like the settings ones; review & sign: "who will see this" and "raw transaction" are collapsible; the "sawal" logo shows its full name on hover; dark dropdowns; footer with both model names and whether they run locally; loading screen while the backend / models start; live-progress labels only say "how this was handled" at the end
- [x] **Rename a chat** (2026-11-29): `PATCH /api/sessions/{sid}` (1–60 chars, one line, same secret check as messages, audited without the name); the automatic name from the first message only replaces the default `new-N`. Sidebar pencil / double-click, inline edit
- [x] **Delete a chat** (2026-11-29): `DELETE /api/sessions/{sid}` removes its messages, placeholder map, agent memory and forms from memory and `sawal.db`; its proposals stay (spending history, so the daily limit isn't reset), unsigned ones are cancelled; refused while a request runs or a payment is with the wallet / chain; audited; ids of deleted chats are never reused. Sidebar trash icon with an in-place confirm
- [x] Approval layer (2026-11-29): **invalid values go to the form** (zero address, address without 0x, an address in a tx-hash slot or a hash in an address slot, a bad amount → that field cleared with a note; the valid steps survive; TC-56, HARD-35, HARD-17, TAM-03, TAM-23). Invented / unknown placeholders are still rejected. **Every amount must be written by the user** (this message or an earlier one in the chat): otherwise the form shows it pre-filled with "check this", a note and the sender's balance (HARD-30, "send some"); an amount found only in a page / file is allowed with a warning on the card
- [x] Settings: **Model & speed** and **Content limits** (2026-11-29). Assistant and safety-check model (from Ollama's installed list), CPU/GPU, threads, keep-loaded, context sizes, timeout, steps, chat memory, upload size, page text, fetch / confirmation timeouts. Saved in the database and applied from the next request (`runtime_config.py`). The safety-check model needs a MetaMask signature (versioned). Connection settings are shown read-only. Ollama status, *load now*, *test speed*
Details in `source/backend/CHANGES.md`.

**Core**
- [x] Function registry as single source of truth (prompt section, JSON schema, handlers)
- [x] Strict parsing / validation (typed args, int wei, EIP-55, duplicate keys, `$OUT` rules); the backend never signs
- [x] Frontend ↔ backend wired; proposals single-use, expiring, hash-bound; on-chain verification of the signed tx; receipt wait; nonce-gap detection + stuck-tx drop
- [x] Backend comments cleaned up (consistent section boxes); persistent anvil (`make -C source run-anvil`)
- [x] Dead `POST /verify-address` removed

**Privacy**
- [x] Secret gate, `<ADDR_n>` / `<TX_n>` placeholders with type-checked substitution and fabricated-address rejection, redacted logs, guarded web fetch, privacy ledger, audit log
- [x] Privacy flow tests: models only see placeholders, no request text or full addresses in logs, node gets only read / estimate calls, nothing fetched unless linked

**Judge**
- [x] Judge wired in (fail-closed), rule-based injection signals, judge marks the unsafe span `⟦ ⟧`
- [x] 200 labelled cases (100 attacks / 100 hard legitimate, 24 categories); llama3.2 vs gemma4 measured → gemma4:e4b (0/59 legit blocked, 58/61 attacks caught on the held-out part); comparison kept in `tests/results/judge_model_comparison/`
- [x] `judge-eval` merged into `main` and folded into the live judge stage
- [x] One shared `gemma4:e4b` for judge and agent (CPU, ~5–6 GB RAM), prompts cached at startup

**Agent / pipeline**
- [x] Schema-constrained JSON, placeholder + untrusted-content rules, history in pairs
- [x] Structured clarification: `"?"` for missing values, one form for the whole plan (every step shown, one block per step, known values editable), answered without another LLM call; invalid pre-filled values become empty fields with a note; only the newest form can be answered
- [x] Conditional / scheduled requests: prompt rule says clarify, never build the transfer unconditionally
- [x] Untrusted-recipient gate: a recipient taken from a web page / file must be confirmed by typing its last 6 characters in review & sign; enforced at authorise (403 + audit)

- [x] File uploads: one `.txt/.md/.csv/.json/.html/.pdf` per message (≤ 1 MB), paperclip or drag-and-drop, handled like a web page (untrusted, redacted, judged, recipient check); not stored, and page / file text no longer saved with the chat

**Permissions & contacts**
- [x] Settings page (replaces "permissions"; also the first-run screen, skippable): **your accounts** (send-from addresses with names, added by a MetaMask ownership signature, one primary, editable / removable), **per-account limits** signed by that account, **shared settings** (optional total per day across accounts, typed confirm, address-book-only incl. your own accounts), address book. A request's sender is checked against your accounts: an unknown one is asked about in the form (add it with a proof, or pick one of yours), a sender from a web page / file is refused, and with no accounts the configured MetaMask wallet must be confirmed
- [x] Policy enforced: per-tx limit, rolling 24 h daily limit, typed confirm above a threshold; checked at proposal, review and authorise, atomically under the store lock
- [x] Signed policy persisted (message + signature, re-verified on load); daily spend history persisted, so a restart can't reset it
- [x] Grants removed for now (API, UI, mock); kept as a P1 idea in §2
- [x] Contact book: "pay Alice" → `@Alice` → lookup, user confirms name + address; unknown names are asked for and saved (`app/contacts.py`, stored in `sawal.db`)

**Sessions & persistence**
- [x] SQLite `~/.sawal/sawal.db` (`DATA_DB`, `app/db.py`): sessions, messages, placeholder maps, agent turns, proposals (= spend history), clarifications, audit log, redaction setting, contacts; write-through, loaded at startup
- [x] Reopen semantics: authorised proposals stay signable and keep counting toward the daily limit; "submitted" ones re-checked against the chain at startup; half-answered forms reopen
- [x] UI: the console stays mounted while another tab is open; the newest chat opens on load; the user's message is stored before the pipeline runs

**Tests**
- [x] Live test stages (`tests/` (`test_scripts/`, case folders)): agent (128 cases, 19 categories), judge (200), security (86 in the PS's five categories; which layer stopped each attack, harm, leaks); `make -C tests tests` runs all and lists every failure; partial runs write nothing
- [x] Unit tests in `source/backend/tests/offline/` (480, `make -C source unit-tests`) and case checks in `tests/case_checks/` (255: every case file well formed, every end-to-end case replayed with scripted models; `make -C tests tests-quick`)
- [x] CI: `.github/workflows/tests.yml` runs the offline tests on every push and pull request
- [x] One agent case file (duplicates removed); old runners and `judge_eval/` removed, earlier results archived in `tests/results/archive/`
