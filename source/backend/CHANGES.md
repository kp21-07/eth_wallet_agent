# Changelog

What was built, in order. How to run it: `RUNNING.md` and `docs/README.md`. What each part can see and sign: `docs/components.md`. What still fails: `docs/failure_analysis.md`.

## 2026-11-13 · Core pipeline
- **One list of actions** (`app/registry.py`): every action the assistant can call, with typed arguments. The prompt section, the model's output schema and the handlers are all generated from it.
- **The model never sees real values.** Addresses, transaction hashes and amounts are replaced by placeholders (`<ADDR_n>`, `<TX_n>`, `<AMT_n>`) before any model call and put back by code afterwards. A raw address in the model's output is rejected.
- **The backend never signs.** The old server-side signing path was removed. Approved payments go to the browser as unsigned transactions, and MetaMask signs them.
- **Safety check (judge)** runs on every request, on the redacted text with external content fenced off. If it fails, the request is blocked.
- **Safer fetching:** links are fetched only from the user's own message (no redirects, no private addresses, size and time limits). Local file paths are never read.
- ETH amounts are integers in wei everywhere; settings come from environment variables (`app/config.py`).

## 2026-11-13 · Approval layer and UI wiring
- **Proposals** (`app/proposals.py`): each holds the exact unsigned transaction and its hash. The UI only sends back an id and the typed amount. Lifecycle: pending → authorised → submitted → confirmed, plus cancelled (also on expiry) / failed / mismatch / stuck.
- **Signed spending limits** (`app/policy.py`): max per transaction and per day, changed only with a MetaMask signature and a higher version number.
- **Audit log** (`app/audit.py`): every proposal, check, signature, block and disclosure.

## 2026-11-14 · Frontend
- Chat console, proposal cards, **review & sign** screen (typed amount, recipient check), privacy page, audit log, slash commands.

## 2026-11-19 · Models and logging
- **CPU-friendly setup:** the assistant and the judge use one local model (gemma4:e4b) with identical load options, so Ollama keeps a single copy in memory. Both system prompts are pre-processed at startup.
- **Step-by-step backend log** with per-step timings.
- **Block reasons:** a rule-based scan names the kind of attack (instruction override, fake system message, payment redirect, …), and the judge quotes the exact unsafe text, shown marked in the UI.

## 2026-11-20 · Signed is not done
- After MetaMask signs, the backend checks the transaction against what was authorised (**mismatch** if it differs), checks the nonce, and waits for the receipt before saying "confirmed".
- Anvil keeps its state between restarts (`.anvil/`), so MetaMask's nonces stay valid.

## 2026-11-22 · Clarification forms
- A missing value becomes a form field instead of a free-text question. Answers complete the plan **without another model call**.

## 2026-11-27 · Persistence
- Chats, proposals, the spending history and the audit log are kept in a local SQLite database (`~/.sawal/sawal.db`, mode 0600), so a restart can't reset the daily limit.
- One form for the whole plan: every step is shown, known values pre-filled.

## 2026-11-28 · Untrusted recipients, contacts
- **Untrusted-recipient check:** if the recipient came from a web page or file, signing needs its last 6 characters, typed by the user.
- **Address book:** "pay Alice" looks up the saved contact and asks the user to confirm the full address. Unknown names are asked for and can be saved.
- Fixes: a payment already sent to the wallet can no longer be cancelled; fetched pages see a generic User-Agent.

## 2026-11-29 · Accounts, settings, files, privacy
- **Settings page** (also the first-run screen): your accounts (adding one needs a signature from it), limits per account, shared limits, the address book.
- **Model settings:** model, CPU/GPU, threads, context sizes, all checked when saved. Changing the safety-check model needs a MetaMask signature.
- **File attachments** (`.txt .md .csv .json .html .htm .pdf`, up to 1 MB): read in memory and handled exactly like a fetched page (untrusted, judged, recipient check).
- **Values you didn't write go to the form:** invalid addresses, wrong placeholder kinds, and amounts the user never wrote are asked for instead of guessed.
- **Privacy ledger:** what each party (node, model, website, public chain) saw and why; "who will see this payment" on review & sign; privacy export.
- **Chats:** delete (keeps the spending history so limits still count) and rename.
- **Explain on review & sign:** a fixed-template description of what signing does, built from the stored transaction, never by a model.
- **Startup screen** with live loading steps; live progress under each card; messages can be queued while a request runs.
- Renamed to **SAWAL** (Secure AI Wallet Access Layer). Old `~/.efw/` data and signed messages are migrated or still accepted.
- Tests reorganised: unit tests in `source/backend/tests/`, live suites in `tests/`.

## 2026-11-30 · One command
- `make setup` once, then `make app`: starts Ollama and anvil if needed, serves the built UI at `http://127.0.0.1:8000`, opens the browser. Host-header check against DNS rebinding.
- The judge's instructions live in `app/sysprompts/judge.txt`.
- `make reset-data` wipes the local database and signed limits.

## 2026-12-01 · GPU by default
- `LLM_NUM_GPU=auto`: Ollama uses a GPU when it finds one, otherwise the CPU.

## 2026-12-02 · Network switch
- **NETWORK** setting (settings page): Anvil (`RPC_URL`) or Sepolia (`SEPOLIA_RPC_URL`), a fixed list in `app/networks.py`; mainnet isn't offered. MetaMask is asked to switch with it.

## 2026-12-02 · Token swaps
- **Swaps between ETH, USDC and DAI** on a local test exchange: `read_token_balance` (13), `quote_swap` (14) and `prepare_swap` (15). Tokens are named by symbol only; every contract address comes from a reviewed per-chain token list (`app/chains/31337.json`), checked against the chain. Token amounts are integers in the token's smallest units.
- **Built by the backend, not the model:** minimum received from the signed slippage setting, a deadline, output always to the sender. Selling a token first adds an approval for exactly that amount (never unlimited), and the swap waits for it.
- **Checked before signing:** the card, review and authorise decode the transaction data and compare it with the token list and the quote; an expired deadline or a moved price is refused.
- **Limits:** a swap counts what it sells, at its ETH value. New signed setting: max slippage (default 1%).
- **Test exchange on Anvil:** `make app` (or `make deploy-exchange`) deploys the test contracts (`contracts/`) at fixed addresses.
- **Guards from trying the real model:** the amount sold must be written next to the token sold, tokens must be named by the user, and nothing is built while an address the user wrote is left unused.
- Fix: the signed-transaction check accepted empty data in place of the expected data.

## 2026-12-04 · More actions
- **Explanations** (`request_explanation`) can sit beside other steps ("explain gas and send 0.1 ETH to …").
- **Drafts** (`draft_eth_transaction`): fee estimates for a payment without creating one.
- Amounts in any Ether unit (wei … ether), exact to the wei.
- Typing `@` in the chat box picks a contact; picking it counts as confirmation.

## 2026-12-05 · Token transfers
- **Send USDC or DAI** to an address or contact (`prepare_token_transfer`, 16), checked against the recipient inside the transfer and counted at its ETH value toward the limits.
- The top bar shows ETH, USDC and DAI balances.
- Failed functionality cases are labelled safe or unsafe by replaying the model's plan through the pipeline.
- Home and project paths are hidden in `make` output, logs and setup errors.
- Fix: a seed phrase written as a numbered list ("1. abandon 2. ability …", also "1)" and "1.abandon") is now caught by the secret gate; list numbering no longer breaks the word count.
