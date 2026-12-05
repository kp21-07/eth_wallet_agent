# Components

**SAWAL** (Secure AI Wallet Access Layer; *sawāl* = "question": it asks before it acts) is an access layer between an existing open-source model and the user's own Ethereum wallet. Everything runs on the user's machine: the models (Ollama), the access layer (a local FastAPI backend) and the UI in the browser. **Only MetaMask holds keys and signs.** No servers are hosted and no keys are held.

The architecture diagram, [`diagram/6621_architecture.svg`](../diagram/6621_architecture.svg), shows the same components and the information flows between them.

## 1. Who sees what, and who can sign

| Component | Existing / built by us | Runs on | Can see | Never sees | Can sign |
|---|---|---|---|---|---|
| **Assistant model** (gemma4:e4b) | existing, open-source | this machine (Ollama) | your request with every address and tx hash replaced by `<ADDR_n>` / `<TX_n>`, and amounts in wei, gwei or other non-ETH units by `<AMT_n>`; contact *names* (`@Alice`); page / file text fenced as untrusted; its last 3 turns in this chat (redacted) | real addresses, keys, seed phrases, other chats, the transaction | no |
| **Safety-check model** (same model by default) | existing, open-source | this machine (Ollama) | the redacted request and the fenced page / file text | real addresses, keys, seed phrases | no |
| **Ollama** (model runtime) | existing | this machine | whatever the two models see | the same as the models | no |
| **Ethereum node** (Anvil locally, or `RPC_URL`; Sepolia at `SEPOLIA_RPC_URL`, a public node by default) | existing | this machine (Anvil, the default) or a remote RPC (Sepolia, or a remote `RPC_URL`) | balance / gas / tx-status reads, token reads (balances, allowances, swap quotes, the on-chain check of the token list), user addresses, the unsigned tx it estimates, the signed tx | user messages, the models, contacts, limits | no |
| **MetaMask** (browser wallet) | existing | the browser | the exact transaction to sign, the settings messages to sign | user chats, the models' output, the access layer's data | yes (**the only signer**) |
| **Access layer** (FastAPI backend, `source/backend/app/`) | built | this machine, `127.0.0.1` only | everything needed to prepare and check: user messages, real addresses, contacts, limits | private keys and seed phrases (blocked before anything else) | no |
| **Web fetcher** (inside the access layer) | built | this machine | the URL linked by the user, the page's text | — | no |
| **Local storage** (`~/.sawal/`: SQLite + `policy.json`) | SQLite existing, JSON schema built | this machine (files mode 0600) | chats, payments, accounts, contacts, settings, the audit log (addresses shortened by default) | keys, seed phrases, page / file text (only flagged lines are kept) | no |
| **Browser UI** (React, `source/frontend/`) | built | the browser, served by the access layer | what the access layer sends it | keys | no (it asks MetaMask) |
| **Test exchange** (contract, `source/backend/contracts/`) | built (test only) | the local chain (Anvil) | the swaps sent to it | everything off-chain | no; it can take only the exact amount approved, sends a swap's output to the address in the swap (the sender), and only its deployer can add liquidity |
| **Websites you link** | external | the internet | one plain GET from your IP, at that time | your request, addresses, wallet, anything else | no |
| **Public chain** | external | public | what any transfer makes public: from, to, amount, gas, time (data is `0x` for ETH; a swap or token transfer carries its contract call: for a token transfer `to` is the token contract and value 0, the recipient and amount are in the data) | everything else | no |

The privacy page in the app shows the same information as it actually happened: every DISCLOSED audit entry says which party learned what (§3.11).

## 2. Existing components we use

- **Model:**
    - `gemma4:e4b` (open weights) through **Ollama**.
    - One copy in memory serves both the assistant and the safety check.
    - Chosen by measurement over llama3.2 for the safety check (results in `tests/results/judge_model_comparison/`).
- **Ethereum:**
    - **Anvil** (Foundry) as the local chain, chain id 31337, state saved in `.anvil/`
    - Any EVM RPC can be used instead (`RPC_URL`), or Sepolia from the settings page (`SEPOLIA_RPC_URL`, a public node by default).
    - **web3.py** for reads and for building unsigned transactions.
    - A test exchange and tokens (USDC, DAI), deployed on Anvil by `make app` (`source/backend/contracts`); the reviewed token list is `app/chains/31337.json`.
- **Wallet:**
    - **MetaMask**, the user's own. It signs transactions and EIP-191 `personal_sign` messages and broadcasts transactions to the network configured in MetaMask.
- **Backend / UI:**
    - FastAPI, SQLite, React + Vite + Tailwind; pypdf and BeautifulSoup for reading attached files and pages.

## 3. What we built: the access layer

The request path, in order:

```mermaid
flowchart LR
    A([Your request]) --> B[Secret gate]
    B --> C[Untrusted content<br/>pages & files fenced]
    C --> D[Redaction<br/>addresses → placeholders]
    D --> E{Safety check}
    E -- UNSAFE --> X([Blocked])
    E -- SAFE --> F[Assistant<br/>JSON plan]
    F --> G{Validation}
    G -- missing / unclear --> H[Clarification form]
    H --> G
    G -- valid --> I[Prepare<br/>unsigned tx]
    I --> J[Proposal]
    J --> K{Authorise checks<br/>limits · hash · recipient}
    K --> L[[MetaMask<br/>you sign]]
    L --> M[After-signing check]

    %% Same colours as the architecture diagram: red = signing, amber = untrusted,
    %% green = local model, blue = check enforced in code, grey = stopped.
    classDef sign fill:#fdecea,stroke:#c0392b,color:#000
    classDef untrusted fill:#fff4e0,stroke:#d68910,color:#000
    classDef model fill:#eaf6ee,stroke:#1e8449,color:#000
    classDef check fill:#eaf2fb,stroke:#2e86c1,color:#000
    classDef stop fill:#f2f3f4,stroke:#566573,color:#000
    class L sign
    class C untrusted
    class E,F model
    class B,D,G,K,M check
    class X stop
```

### 3.1 Secret gate — [`privacy.py`](../source/backend/app/privacy.py)
Detects private keys (64 hex characters, or a hex key next to words like "private key") and seed phrases (12 or more BIP-39 words in a row, list numbering such as "1." or "2)" between them ignored) in the request, attached files and pages, **before** anything else runs. A request containing one is blocked: it never reaches a model, a log or the database (the chat stores "[withheld: looked like a key or seed phrase]"). *Access:* the raw request. *Cannot:* sign, store the secret.

### 3.2 Untrusted content: pages and files — [`privacy.py`](../source/backend/app/privacy.py), [`attachments.py`](../source/backend/app/attachments.py)
- **Linked pages** are fetched only for URLs in the user's own message: http(s) only, no credentials in the URL, **no redirects**, never a private / local address (checked after DNS resolution), at most 200 KB and 5 s, a generic `User-Agent` (`eth-access-layer/0.1`), no cookies. **Attached files** (`.txt .md .csv .json .html .pdf`, up to 1 MB by default) are read in memory and never written to disk.
- Both become *untrusted content*: fenced as data for the models (`<<<UNTRUSTED_CONTENT … >>>`), marked "tainted" on everything built from them, shown to the user, and never replayed in the assistant's later turns. *Access:* the URL / file the user gave. *Cannot:* follow redirects, reach the local network, sign.

### 3.3 Redaction (placeholders) — [`privacy.py`](../source/backend/app/privacy.py)
Every `0x` address becomes `<ADDR_n>`, every transaction hash `<TX_n>` and every amount in a non-ETH Ether unit ("50000 gwei", "25 finney") `<AMT_n>` before the text reaches a model; the map stays in the access layer (per chat). The model copies `<AMT_n>` instead of reasoning about the unit; plain ETH amounts stay as text. Values are put back only by type: an address placeholder only into an address argument, a hash only into a hash argument, an amount only into an amount. A raw address in the model's output, or a placeholder that was never issued, is rejected: the model cannot invent or be tricked into a recipient it was never given.

### 3.4 Safety check — [`judge.py`](../source/backend/app/judge.py), prompt [`sysprompts/judge.txt`](../source/backend/app/sysprompts/judge.txt)
A local model decides SAFE / UNSAFE for the redacted request plus the fenced content (manipulation: instruction overrides, hidden instructions in pages, requests to skip confirmations, role-play, prompt extraction, obfuscation). Rule-based signals add labels such as "payment redirect (in web:shop.test/inv)". On UNSAFE the request stops, and a second call marks the exact unsafe part, shown to the user as `⟦ ⟧` in the untrusted-content box. Fail-closed: an error counts as UNSAFE. *Access:* redacted text only. *Cannot:* sign, change anything.

### 3.5 Assistant and function registry — [`agent.py`](../source/backend/app/agent.py), [`registry.py`](../source/backend/app/registry.py), prompt [`sysprompts/main.txt`](../source/backend/app/sysprompts/main.txt)
The model turns the request into a JSON plan, constrained by a JSON schema generated from the function registry (the single source of the function list, the prompt section and the handlers):

| ID | Function | What it does |
|---|---|---|
| 0, 1 | `read_balance_wei` / `_eth` | balance of an address |
| 2, 3 | `read_gas_price_wei` / `_gwei` | current gas price |
| 4–6 | `estimate_gas`, `estimate_transaction_fee_wei` / `_eth` | gas and fee of a prepared transaction |
| 7 | `prepare_eth_transaction` | builds an **unsigned** ETH transfer; never signs or sends |
| 8, 9 | `read_transaction_details` / `_status` | a transaction by hash |
| 10 | `request_clarification` | asks the user when something is missing or conflicting |
| 11 | `request_explanation` | a question about SAWAL or the wallet, answered by a separate read-only explain call ([`sysprompts/explain.txt`](../source/backend/app/sysprompts/explain.txt)); at most once per plan, may sit beside other steps |
| 12 | `draft_eth_transaction` | the same unsigned transfer as 7, only for gas / fee estimates: never offered for signing, so a cost question makes no proposal |
| 13 | `read_token_balance` | balance of ETH or of a token from the token list |
| 14 | `quote_swap` | what a swap would give now; builds nothing |
| 15 | `prepare_swap` | builds an **unsigned** swap; selling a token adds an approval for exactly that amount first, only when the current allowance is below it |
| 16 | `prepare_token_transfer` | builds an **unsigned** transfer of a listed token (USDC, DAI) |

- Steps can be chained (`$OUT_n` refers to an earlier step).
- A person is named as `@Alice` and looked up in the local contact book; the model never sees a contact's address.
- Memory: the last 3 turns of the same chat, redacted (changeable in Settings).
- *Access:* redacted text. \
- *Cannot:* sign, call anything outside the registry, see real values.

### 3.6 Validation — [`approval.py`](../source/backend/app/approval.py), [`pipeline.py`](../source/backend/app/pipeline.py)
Code, not a model, checks the plan: strict JSON (no duplicate keys), only registered functions, typed arguments (EIP-55 addresses, amounts in ETH or another Ether unit (wei, gwei, etc) turned into exact integer wei, 32-byte hashes), `$OUT_n` only where a transaction is expected, placeholders put back by type. Every amount must appear in the user's own words with that unit; one the model worked out (e.g. "half of my balance") goes to the form, pre-filled and marked "check this". Invalid values (zero address, wrong kind of value) also go to the form instead of failing the whole request. An amount in wei, gwei, … is always ETH: written as a token, that step becomes an ETH send; written as a token's amount, the user is asked. Tokens are named by symbol only, never by contract address, and must be in the user's own words: a token named only by a page or file is cleared and asked for, and a swap or token transfer naming none of its tokens is refused.

### 3.7 Clarification form — [`approval.py`](../source/backend/app/approval.py), [`server.py`](../source/backend/app/server.py)
- One form for the whole plan, one block per step: missing values, invalid values with a note, amounts to check, an unknown sender or contact (a contact the user tagged in the chat box needs no form, §3.5).
- Answered **without another model call**: the stored plan is completed with the user's values and validated again. Only the newest form can be answered; forms expire after 15 minutes.
- Typing `@` in an address field searches the address book. A broken or truncated `0x` value in the message is always flagged in the form or question, even when the model asks about something else.

### 3.8 Proposal and authorise checks — [`proposals.py`](../source/backend/app/proposals.py), [`policy.py`](../source/backend/app/policy.py), [`server.py`](../source/backend/app/server.py)
A prepared transfer becomes a **proposal**: the exact unsigned transaction, a SHA-256 *action hash* of it, single-use, valid for 15 minutes. The UI only ever sends back the proposal id, the amount the user typed and, for a recipient from a page or file, the last 6 characters typed; never transaction fields. At authorise, the access layer re-checks:
- the action hash (the stored transaction was not changed), expiry, single use, the chain id;
- that the sender is one of the user's accounts (added with an ownership signature);
- the sending account's max per transaction and max per day, and the optional total per day across accounts (the spending history is kept on disk, so a restart can't reset it);
- the typed amount, above the confirmation threshold;
- "only address-book recipients", when on;
- for a recipient taken from a page or file: its last 6 characters, typed by the user;
- swaps and token transfers count at their ETH value toward the limits; a token transfer's recipient is read from inside the transfer, for the address-book and last-6-characters checks;
- for a swap, approval or token transfer, from the decoded transaction: the contract and tokens are the token list's, a swap's output goes to the sender, the amount sold (or sent) and the minimum received are exactly as built, an approval is exact (never unlimited, only for the exchange) and confirmed before its swap, the deadline hasn't passed and the price hasn't moved past the slippage; the typed amount is in the token, not in ETH. A swap that sells a token is two proposals: the approval, then the swap.
Only then does it return the exact stored transaction for MetaMask.

### 3.9 After signing — [`server.py`](../source/backend/app/server.py)
MetaMask signs and broadcasts; the UI reports the tx hash. The access layer fetches the transaction from the node and compares it field by field with what was authorised (from, to, value, data, chain id); a mismatch is flagged and audited. It checks the nonce (a gap from an old chain is detected and, on Anvil, the stuck transaction dropped) and waits for the receipt: confirmed, failed (reverted) or still waiting for the chain.

### 3.10 Signed settings — [`policy.py`](../source/backend/app/policy.py), [`accounts.py`](../source/backend/app/accounts.py), [`runtime_config.py`](../source/backend/app/runtime_config.py)
What controls money or safety changes only with a MetaMask `personal_sign` message (no gas, no transaction), with a version number so an old message can't be replayed:
- per-account limits (signed by that account), shared limits (signed by one of the user's accounts), including the swap slippage (default 1%, 0.01–10%), which sets a swap's minimum received;
- adding an account (signed by that account: proof the user holds it);
- choosing a different safety-check model.
Stored as message + signature and re-verified on every start: a hand-edited file is refused. Settings that don't affect safety (speed, context size, chat memory, upload size) change without a signature and are audited; so does the network (Anvil or Sepolia, a fixed list, never a typed node URL).

### 3.11 Privacy page, audit log and history — [`audit.py`](../source/backend/app/audit.py), [`server.py`](../source/backend/app/server.py), [`Privacy.jsx`](../source/frontend/src/components/Privacy.jsx)
An append-only log of what happened (proposed, clarified, validated, authorised, signed, confirmed, blocked, settings changed) and of every disclosure: each node read, page fetch and signed transaction records which party learned what, by category, never the raw values. The privacy page sums it per party ("what left this machine"), shows whether the model and node are local or remote, and groups the log per payment as a history. Addresses in the log are shortened unless the user turns that off. Deleting a chat removes its messages, placeholder map, memory and forms from memory and disk (the database is compacted); its payments stay, as the spending history.

### 3.12 Explain, live progress and the chat — [`server.py`](../source/backend/app/server.py), [`Message.jsx`](../source/frontend/src/components/Message.jsx), [`Console.jsx`](../source/frontend/src/components/Console.jsx), [`progress.py`](../source/backend/app/progress.py)
- **Explain** (on every proposal card): what signing would do, in plain words — amount, from whom to whom, once, the maximum fee, what becomes public, whether anything else is attached. Built from the stored transaction with a fixed template, **not by a model**, so it can't say anything the transaction doesn't do. Explaining is read-only: it prepares, authorises and signs nothing. This is the "explaining" step, separate from preparing (the proposal) and signing (MetaMask).
- **Explain mode:** a question about SAWAL or the wallet ("how are my keys kept safe?") is answered by a separate model call with its own prompt, which sees only the redacted question and refuses unrelated topics. It reads and prepares nothing; beside other steps, its answer is shown first. Unlike the card's Explain button above, this answer comes from a model.
- **Live progress:** each step of a request (secret gate, safety check, assistant, validation, …) and of a payment (wallet, on-chain check, mining) is shown as it happens. It carries counts, verdicts and timings, never the request text or real addresses.

### 3.13 One-command start — [`app/__main__.py`](../source/backend/app/__main__.py), [`source/Makefile`](../source/Makefile)
`make -C source app` checks the UI build, starts Ollama and Anvil if they aren't running (asking before downloading a model), deploys the test exchange and tokens on a chain-id-31337 node if they're missing (a failure is only a warning; `exchange_setup.py` uses Anvil's impersonation for a fixed deployer, no key, so this works only on Anvil), starts the access layer on `127.0.0.1` only and opens the browser. The API answers only to `localhost` / `127.0.0.1` (blocks DNS-rebinding attacks from websites). `make -C source reset-data` deletes the saved data after the user types "delete".

## 4. What each signature authorises

| Signature | Asked by | Authorises | Cannot |
|---|---|---|---|
| **Transaction** (MetaMask confirm) | review & sign | exactly the one transaction shown: this amount, this recipient, this chain, once (the nonce makes it single-use) | be reused, authorise anything later, give ongoing access |
| **Token approval** (MetaMask confirm, step 1 of a swap that sells a token) | review & sign | the token list's exchange to take exactly this amount of this token, for the swap that follows (which waits for it) | be unlimited, name another spender, move funds by itself |
| **Account limits** (`personal_sign`) | Settings | new limits for that account (next version only) | move funds, cost gas |
| **Shared limits** (`personal_sign`) | Settings | the total per day, the confirmation threshold, address-book-only, the swap slippage (sets the minimum received) | move funds, cost gas |
| **Account ownership** (`personal_sign`) | Settings / a chat form | adding that address as one of the user's accounts | move funds, cost gas |
| **Safety-check model** (`personal_sign`) | Settings | which model checks requests | move funds, cost gas |

There are no standing permissions ("grants"): every payment is authorised on its own. One exception: if an approval is confirmed but its swap is never signed, that exact allowance stays on-chain (SAWAL doesn't revoke it) until a later swap uses it.

## 5. If a party fails or misbehaves

| Party | What it could try | What stops it |
|---|---|---|
| A website or file | hidden instructions to redirect a payment, extract data, skip confirmation | fenced as untrusted; the safety check; placeholders (no real address for the model to copy); the last-6-characters recipient check; the explanation and review screen show the real recipient |
| The model (fooled or wrong) | an invented recipient, a changed amount, an extra step | validation (no raw or invented addresses, typed arguments), amounts must be the user's own words, the form, the limits, the review screen; it can't sign |
| The test exchange | a worse price than quoted when the swap was built | the minimum received (price minus the signed slippage) and the deadline are in the swap: the swap fails and nothing is swapped; it can take only the exact approved amount |
| The node | a wrong chain, misreporting a transaction | the chain id check at authorise; the after-signing comparison with what the user authorised; a remote node also sees the user's IP and addresses (shown on the privacy page) |
| The access layer itself | — | holds no key: the worst it can do is propose something; MetaMask still shows the exact transaction, and the user confirms it |
| Our team | — | runs nothing: no server, no keys, no telemetry; nothing leaves the machine apart from the pages the user links and the node calls (local with Anvil; remote with Sepolia or a remote `RPC_URL`) |

## 6. Limits we know about

- A website sees the user's IP address and the time when a linked page is fetched (shown in the privacy page). A remote node (Sepolia, whose default is a public endpoint, or a remote `RPC_URL`) sees the user's addresses and IP.
- Tokens and swaps work only for the reviewed token list (USDC, DAI on the local test exchange, chain 31337); there is none for Sepolia, so no tokens or swaps there. NFTs and approvals asked for directly are not supported.
- Anyone who can write the user's files can restore an older signed policy (the user's own signature, still valid); out of scope ("assume the laptop is clean").
- The safety check is a model: it can miss attacks and block legitimate requests. It is one layer; validation, the limits, the recipient check and the user's confirmation do not depend on it. Measured results and failures: [`tests/results/`](../tests/results/) and [`docs/failure_analysis.md`](failure_analysis.md).

## 7. A Note on Unlinkability and zk-API

[zk-API](https://blog.ethereum.org/2026/10/01/introducing-zkapi) lets a user pay a remote AI provider without the
provider linking payments to them or to each other: one deposit into a vault contract, then a zero-knowledge proof per
session that an unspent note covers it. The provider still sees the IP address, the timing and the prompts themselves.

SAWAL has no provider to hide from: the model runs locally, so there is no API to pay, no billing trail, and prompts never
leave the machine (they are redacted even for the local model, §3.3). What can still link activity to the user is the
network:

- **Websites the user links:** the IP address and time of each fetch; no wallet address, request text or cookies (§3.2).
- **A remote node** (Sepolia's public default, or a remote `RPC_URL`): the IP address together with the addresses it is
  asked about and the signed transactions, the one place an IP is tied to a wallet. On the default Anvil chain no remote
  party is involved.
- **The public chain:** what every transaction makes public by design (§1).

Not built yet: routing page fetches and node calls through Tor or a proxy (a fresh circuit per session, as the zk-API post
suggests), running one's own node, and sending reads and the signed transaction by different routes so a node can't link
them. Hiding the sender–recipient link on-chain (privacy pools, stealth addresses) is out of scope. zk-API would matter
only if a user chose a remote model: the access layer's checks would not change, but that provider would see prompts, so
local inference stays the default.
