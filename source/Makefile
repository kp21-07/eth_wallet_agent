.PHONY: help setup app build-ui unit-tests reset-data run-server run-cli run-frontend run-anvil reset-anvil \
        deploy-exchange build-contracts ollama-status clean

BACKEND_DIR := backend
# Python / pytest of the backend: `uv run` when uv is installed, else backend/.venv. Every target
# that uses them runs in backend/ first; the paths stay relative so the printed commands never show
# the folders above this project.
ifneq ($(shell command -v uv 2>/dev/null),)
RUN_PY := uv run python
PYTEST := uv run pytest
else
RUN_PY := .venv/bin/python
PYTEST := .venv/bin/pytest
endif

help:
	@echo "========================================================================"
	@echo " RUN SAWAL"
	@echo "========================================================================"
	@echo "  make setup            - Once: Python packages (uv sync) and the built UI (npm ci + build)"
	@echo "  make app              - Start everything: Ollama and anvil if needed, the backend + UI on"
	@echo "                          http://127.0.0.1:8000 (opens the browser; Ctrl+C stops all)"
	@echo "  make build-ui         - Rebuild the UI after changing frontend/ (make app serves the build)"
	@echo "  make unit-tests       - The unit tests (seconds, no models)"
	@echo ""
	@echo "  The live tests with the real models, the test cases and the results are in ../tests:"
	@echo "  make -C ../tests help"
	@echo ""
	@echo "Running the stack:"
	@echo "  make run-anvil        - Local Anvil node; chain state persists in .anvil/ (Ctrl+C saves)"
	@echo "  make reset-anvil      - Delete saved chain state (then clear MetaMask activity!)"
	@echo "  make reset-data       - Delete SAWAL's saved data (chats, payments, accounts, contacts,"
	@echo "                          audit log, settings, signed limits); asks first"
	@echo "  make deploy-exchange  - Put the test exchange + USDC/DAI on the running anvil (make app does it)"
	@echo "  make build-contracts  - Recompile backend/contracts (needs Foundry's forge; output is committed)"
	@echo "  make run-server       - FastAPI backend (:8000)"
	@echo "  make run-cli          - Interactive CLI session with agent & judge"
	@echo "  make run-frontend     - Vite frontend dev server (:5173)"
	@echo "  make ollama-status    - Check Ollama and loaded models"
	@echo "  make clean            - Remove python cache files"
	@echo "========================================================================"

# ── tests ───────────────────────────────────────────────────────────────────
# The unit tests: the code's own tests, no models / node / network (backend/tests/offline).
# The live tests with the real models are in ../tests (make -C ../tests tests).
unit-tests:
	cd $(BACKEND_DIR) && $(PYTEST) -q

# Chain state (balances, nonces, blocks) is saved to $(ANVIL_STATE) when anvil exits
# and loaded on the next start, so MetaMask's nonces stay valid across restarts.
# Stop anvil with Ctrl+C so it can save.
ANVIL_STATE ?= .anvil/state.json

run-anvil:
	@mkdir -p $(dir $(ANVIL_STATE))
	@if [ -f $(ANVIL_STATE) ]; then echo "Resuming chain from $(ANVIL_STATE) (Ctrl+C to stop and save)"; \
	 else echo "Starting a NEW chain; it will be saved to $(ANVIL_STATE) on exit (Ctrl+C)"; fi
	anvil --state $(ANVIL_STATE)

# Token swaps on anvil: deploys the test exchange and tokens at the addresses in
# backend/app/chains/31337.json (only checks if they are already there). `make app` does this itself.
deploy-exchange:
	cd $(BACKEND_DIR) && $(RUN_PY) -m app.exchange_setup

# Recompile the test contracts and refresh the committed ABI + bytecode. Only needed after changing
# backend/contracts/src; changing the bytecode can move nothing (addresses depend on deployer + nonce).
build-contracts:
	cd $(BACKEND_DIR)/contracts && forge build && cd .. && $(RUN_PY) contracts/export_artifacts.py

reset-anvil:
	@rm -f $(ANVIL_STATE)
	@echo "Chain state deleted. The next 'make run-anvil' starts a fresh chain (all nonces back to 0)."
	@echo "NOW reset MetaMask too: Settings -> Advanced -> Clear activity tab data"
	@echo "(otherwise MetaMask keeps using old nonces and transactions get stuck)."

# ── one command (make setup once, then make app) ──────────────────────────────────────────────
setup:
	@command -v uv >/dev/null || { echo "uv not found: install it from https://docs.astral.sh/uv/ (one line), then run make setup again"; exit 1; }
	@command -v npm >/dev/null || { echo "npm not found: install Node.js 20+ (https://nodejs.org), then run make setup again"; exit 1; }
	cd $(BACKEND_DIR) && uv sync
	cd frontend && npm ci && npm run build
	@echo ""
	@echo "Setup done. Start SAWAL with:  make app"
	@command -v ollama >/dev/null || echo "Also needed: Ollama (https://ollama.com)."
	@command -v anvil >/dev/null || echo "Also needed for the local chain: Foundry's anvil (https://getfoundry.sh)."

build-ui:
	cd frontend && npm run build

app:
	cd $(BACKEND_DIR) && $(RUN_PY) -m app

# Start fresh: deletes ~/.sawal's database and signed limits after you type "delete" (app/reset.py).
reset-data:
	cd $(BACKEND_DIR) && $(RUN_PY) -m app.reset

run-server:
	cd $(BACKEND_DIR) && uv run uvicorn app.server:app --port 8000

run-cli:
	cd $(BACKEND_DIR) && $(RUN_PY) -m app.main_test

run-frontend:
	cd frontend && npm run dev

ollama-status:
	@echo "=== Ollama Server Status ==="
	@curl -s http://localhost:11434/api/tags | grep -q "models" && echo "[OK] Ollama API is reachable." || echo "[FAIL] Ollama API not reachable on port 11434."
	@echo "=== Loaded Models ==="
	@ollama ps || true

clean:
	find . -type d -name "__pycache__" -exec rm -rf {} +
	find . -type f -name "*.pyc" -delete
	@echo "Cleaned cache files."
