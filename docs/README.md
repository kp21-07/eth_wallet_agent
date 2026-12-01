# SAWAL: setup, dependencies and requirements

SAWAL (Secure AI Wallet Access Layer) runs entirely on your machine: the model (Ollama), the chain
node (Anvil), the access layer (a FastAPI backend on `127.0.0.1`) and the UI in your browser.
MetaMask is the only component that holds keys and signs.

## Dependencies

| Tool | Version | Used for |
|---|---|---|
| [uv](https://docs.astral.sh/uv/) | any recent | installs Python 3.12 and the backend's packages from `uv.lock` |
| Python | 3.12 (`source/backend/.python-version`) | the backend |
| [Node.js](https://nodejs.org) + npm | 20 or newer | building the UI (once) |
| [Ollama](https://ollama.com) | tested with 0.40.16 | runs the model locally |
| `gemma4:e4b` | `ollama pull gemma4:e4b` | the assistant and the safety check (one shared model) |
| [Foundry](https://getfoundry.sh) (`anvil`) | any recent | the local Ethereum chain (chain id 31337) |
| MetaMask | browser extension | the wallet: signs transactions |
| `make` | GNU make | the commands below (optional, see "without make") |

- **Python packages** ([`pyproject.toml`](../source/backend/pyproject.toml), locked in `uv.lock`):
  `fastapi`, `uvicorn`, `pydantic`, `web3`, `ollama`, `requests`, `beautifulsoup4`, `pypdf`.
  The tests also need `pytest` and `httpx`.
- **UI packages** ([`package.json`](../source/frontend/package.json), locked in `package-lock.json`):
  `react`, `react-dom`; to build it: `vite`, `@vitejs/plugin-react`, `tailwindcss`, `@tailwindcss/vite`.

## Setup (Linux)

### 1. Install the tools (once)

`make setup` does not install these; they must already be on the system:

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh          # uv
curl -fsSL https://ollama.com/install.sh | sh            # Ollama
curl -L https://foundry.paradigm.xyz | bash && foundryup # Foundry (anvil)
```

### 2. Run (from the repository root)

```bash
make -C source setup    # once
ollama pull gemma4:e4b  # once
make -C source app      # opens http://127.0.0.1:8000
```

From inside `source/`, the same commands are `make setup` and `make app`.

`make setup` installs only SAWAL's own packages, not the tools above:
1. checks that `uv` and `npm` are installed, and stops with how to install them if not;
2. `uv sync` in `source/backend`: installs Python 3.12 if needed, creates `source/backend/.venv`
   and installs the exact packages from `uv.lock`;
3. `npm ci` in `source/frontend`: installs the exact UI packages from `package-lock.json`;
4. `npm run build`: builds the UI into `source/frontend/dist`, which the backend serves;
5. reminds you if `ollama` or `anvil` is still missing.

`make app`:
1. checks that the UI is built and port 8000 is free;
2. uses Ollama if it is running, or starts `ollama serve`; if the model isn't downloaded, it asks
   before pulling it;
3. uses the chain node at `127.0.0.1:8545` if it answers, or starts `anvil` with the saved chain
   (`source/.anvil/state.json`);
4. starts the backend on `127.0.0.1:8000`, which also serves the UI, and opens the browser once it
   is ready (a loading screen covers the model warm-up).

Ctrl+C stops the backend, then only what `make app` started (anvil saves the chain first).
Another port: `PORT=8001 make -C source app`.


We can assume that metamask is already installed and setup if not: 
**MetaMask** (once):

1. Add a network: RPC URL `http://127.0.0.1:8545`, chain id `31337`, currency `ETH`.
2. Import Anvil's account #0 with the private key `anvil` prints at startup. It is a public test
   key; never use it on a real network.


## Requirements

|  | Minimum | Recommended |
|---|---|---|
| OS | 64-bit Linux | 64-bit Linux |
| CPU | 4 cores | 8+ cores (measured on an Intel i5-1240P, 12 cores) |
| RAM | 8 GB | 16 GB |
| Free disk | 6 GB | 10 GB |
| GPU | none (the model runs on the CPU) | none needed |
| Browser | any with MetaMask | any with MetaMask |
| Network | only to install (packages + ~4 GB model) | only to install |

- **RAM:** the model (`gemma4:e4b`, shared by the assistant and the safety check) takes ~5–6 GB.
  The rest is for the OS, the browser and the backend.
- **Disk:** the model is ~4 GB. The Python environment, the UI packages (68 MB) and the built UI
  (0.5 MB) take the rest.
- **GPU:** a 2 GB GPU was slower than the CPU, so the model stays on the CPU by default
  (`LLM_NUM_GPU=0`).

**What to expect on the recommended machine** (measured: the full test run of 30 Nov 2026, and the
development laptop with 14 GB RAM, CPU only):

| | Time |
|---|---|
| First start (loading the model) | ~4 min (a loading screen shows the steps) |
| Later starts (model still loaded) | under 1 s |
| One request, start to finish | median 20 s (up to ~75 s) |
| Live test suites (`make -C tests tests`) | ~1 h 45 min |

On the minimum machine, expect slower answers. The settings page's **test speed** button shows how
fast the model runs on yours.

While SAWAL runs, everything stays on `127.0.0.1`. The only thing that leaves the machine is the
request for a web page you ask it to read.
