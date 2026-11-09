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
| `pay ravi 0.05 eth for the logo design work` | clarification "which ravi?" |
| `1` (or click the option) | proposal card with 6 checks |
| `pay the invoice at example-studio.test/inv-0042` | untrusted content + blocked injection (click "details") |
| then "verify address", paste `0xAb12c3d4e5f60718293a4b5c6d7e8f9012ab77Ef` | verified → review & sign appears |
| then "verify address", paste anything else | "does not match — do not pay" |

## Files

```
src/
  api.js            <- ALL backend calls + the JSON formats. Backend team: start here.
  mockBackend.js    <- fake answers used while USE_MOCK = true
  wallet.js         <- sends the approved tx to MetaMask (window.ethereum)
  App.jsx           <- page layout (top bar, sidebar, console, status bar)
  components/
    Console.jsx     <- chat list + input box, sends messages
    Message.jsx     <- how each message type is drawn (user, clarify, proposal, untrusted, info, error)
    ReviewSign.jsx  <- review & sign screen (3 columns, typed amount, sign)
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
| POST | `/api/proposals/{id}/verify-address` | user pastes the address the sender gave them → backend compares |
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
