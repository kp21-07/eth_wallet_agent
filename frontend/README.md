# efw frontend (console page)

React + Vite + Tailwind, plain JavaScript. It runs locally in the browser and talks
to the Python (FastAPI) backend at `http://127.0.0.1:8000`.

## Run it

```bash
cd frontend
npm install
npm run dev        # opens http://localhost:5173
```

By default it uses **mock data**, so it works without the backend. Type these in
the console to see each state:

| Type this | You see |
|---|---|
| `pay 0x9b2E4c1a77d0e3f5b6a8c9d0e1f2a3b4c5d6c41D 0.05 eth` | proposal to ravi.eth (in address book), 6 checks |
| `pay 0x1111111111111111111111111111111111111111 0.05 eth` | proposal with "new address" warning |
| `pay 0.05 eth` | asks "what address should I send it to?" — type the address |
| `pay 0x…` (no amount) | asks "how much ETH should I send?" — type e.g. `0.05` |
| `pay the invoice at example-studio.test/inv-0042` | untrusted content + blocked injection (click "details") |
| `/` | command menu (↑ ↓ to move, Tab to complete, Enter to run) |

## Commands

Typed in the console, handled in the frontend (no backend endpoint needed).
List them in [src/commands.js](src/commands.js), handle them in `runCommand` in
[src/components/Console.jsx](src/components/Console.jsx).

| Command | Does |
|---|---|
| `/help` | list commands |
| `/balance` | show wallet balance |
| `/address` | show your full wallet address |
| `/cancel` | cancel all open proposals in this session |
| `/permissions` | open the permissions & limits page |
| `/privacy` | open the privacy page (who can see what + audit log) |
| `/new` | start a new session |
| `/clear` | clear the screen (history is kept on the backend) |

## Files

```
src/
  api.js            <- ALL backend calls + the JSON formats. Backend team: start here.
  mockBackend.js    <- fake answers used while USE_MOCK = true
  wallet.js         <- sends the approved tx to MetaMask (window.ethereum)
  commands.js       <- list of / commands
  App.jsx           <- page layout (top bar, sidebar, console, status bar)
  components/
    Console.jsx     <- chat list + input box, sends messages
    Message.jsx     <- how each message type is drawn (user, clarify, proposal, untrusted, info, error)
    ReviewSign.jsx  <- review & sign screen (3 columns, typed amount, sign)
    Permissions.jsx <- permissions page: grant requests, active grants, spending limits
    Privacy.jsx     <- privacy page: who-can-see-what, local setup, audit log + export
    Icons.jsx       <- small SVG icons (check, x, alert, enter …)
    TopBar.jsx  Sidebar.jsx  StatusBar.jsx
  index.css         <- colour palette
```

## For the backend team

1. Read the comments at the top of `src/api.js`. They list every endpoint, the
   request JSON and the response JSON, plus the 5 message types the console can draw.
2. Implement those endpoints in FastAPI on port 8000 (Vite forwards `/api/*` there).
3. Set `USE_MOCK = false` in `src/api.js`.

Endpoints:

| Method | Path | Purpose |
|---|---|---|
| GET  | `/api/wallet` | network, address, balance, model, signer |
| GET  | `/api/sessions` | session list |
| POST | `/api/sessions` | new session |
| GET  | `/api/sessions/{id}/messages` | chat history |
| POST | `/api/sessions/{id}/messages` | user text in → efw replies out (runs judge → LLM → approval layer) |
| POST | `/api/proposals/{id}/cancel` | cancel an approval request |
| GET  | `/api/policy` | global limits + policy version |
| POST | `/api/policy` | new limits, **signed by the user in MetaMask** → backend checks signer + version |
| GET  | `/api/grants` | pending grant requests + active grants |
| POST | `/api/grants/{id}/revoke` | revoke a grant immediately |
| POST | `/api/grants/requests/{id}/approve` or `/deny` | answer a grant request |
| GET  | `/api/privacy` | who-can-see-what ledger (built from current settings) + local settings |
| POST | `/api/privacy/settings` | turn log redaction on / off |
| GET  | `/api/audit-log` | audit log entries, oldest first |
| GET  | `/api/proposals/{id}/review` | data for review & sign: proposed / authorised / will-be-signed + exact tx |
| POST | `/api/proposals/{id}/authorise` | user typed amount → backend re-checks everything, returns the exact tx |
| POST | `/api/proposals/{id}/result` | tx hash from MetaMask (or the error) → verify on chain, write audit log |

## Signing flow

```
review screen ──authorise──> backend re-checks (hash, expiry, single-use, policy, typed amount)
              <──── exact tx ─
              ──── tx ──────> MetaMask popup → user confirms → MetaMask signs + broadcasts
              <── tx hash ───
              ──result(hash)─> backend checks the on-chain tx matches, writes ledger + audit log
```

The frontend never sees keys and never builds the tx itself; it passes the backend's
tx to MetaMask unchanged ([src/wallet.js](src/wallet.js)). In mock mode no MetaMask is
needed, and a fake hash is returned.
