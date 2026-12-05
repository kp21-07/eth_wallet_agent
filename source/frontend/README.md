# SAWAL frontend

React + Vite + Tailwind, plain JavaScript. It runs in the browser and talks to the local FastAPI
backend at `http://127.0.0.1:8000`. The frontend never sees keys and never builds a transaction:
it passes the backend's exact transaction to MetaMask ([src/wallet.js](src/wallet.js)).

## Run it

Normally you don't run it separately: `make setup` builds it and `make app` serves it (see
`docs/README.md`). To work on the UI with live reload:

```bash
cd source/frontend
npm ci
npm run dev                          # http://localhost:5173, forwards /api to :8000
VITE_USE_MOCK=true npm run dev       # without a backend: fake answers from mockBackend.js
```

After changing the UI, `make -C source build-ui` rebuilds what `make app` serves.

## Commands

Typed in the chat box, handled in the frontend ([src/commands.js](src/commands.js), `runCommand`
in [src/components/Console.jsx](src/components/Console.jsx)).

| Command | Does |
|---|---|
| `/help` | list commands |
| `/balance` | show the ETH balance (USDC / DAI balances are in the top bar) |
| `/address` | show your full wallet address |
| `/cancel` | cancel all open proposals in this chat |
| `/settings` | open the settings page |
| `/privacy` | open the privacy page (who can see what + audit log) |
| `/new` | start a new chat |
| `/clear` | clear the screen (history is kept on the backend) |

## Files

```
src/
  main.jsx            <- entry point: loads the UI font (bundled, no Google Fonts) and styles, mounts App
  api.js              <- every backend call and its JSON format (the API contract)
  mockBackend.js      <- fake answers used with VITE_USE_MOCK=true
  wallet.js           <- hands the approved tx to MetaMask (window.ethereum), signs messages, asks MetaMask to switch network
  commands.js         <- the / commands
  App.jsx             <- page layout (top bar, sidebar, console, status bar)
  components/
    Console.jsx       <- chat, input box, attachments, @contact picker, message queue
    Message.jsx       <- how each message type is drawn (clarify form, proposal: payment, token transfer, swap, approval; untrusted, info, error)
    Progress.jsx      <- live steps of a request
    ReviewSign.jsx    <- review & sign: what signing does, typed amount, recipient check, exchange / token contract, who will see it
    Settings.jsx      <- settings page (also the first-run screen), limits for all accounts
    Accounts.jsx      <- your accounts and their limits (signed in MetaMask)
    AddressBook.jsx   <- saved contacts
    ModelSettings.jsx <- model & speed, pages and files, network, connection
    Privacy.jsx       <- privacy page: who can see what, audit log, export
    Startup.jsx       <- loading screen while the models warm up
    Fields.jsx        <- shared form fields and collapsible sections
    TopBar.jsx        <- your address and ETH / USDC / DAI balances
    Sidebar.jsx  StatusBar.jsx  Logo.jsx  Icons.jsx
  index.css           <- colour palette
```

## Backend API

`src/api.js` documents every endpoint with its request and response JSON; with the backend running,
FastAPI's own list is at `http://127.0.0.1:8000/docs`.

## Signing flow

```
review screen ──authorise──> backend re-checks (hash, expiry, single-use, limits, typed amount)
              <──── exact tx ─
              ──── tx ──────> MetaMask popup → user confirms → MetaMask signs + broadcasts
              <── tx hash ───
              ──result(hash)─> backend checks the on-chain tx matches, writes the audit log
```
