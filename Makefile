.PHONY: help setup app build-ui unit-tests test test-llm test-generic-security test-end-to-end test-offline test-core-security \n        run-server run-cli run-frontend run-anvil reset-anvil ollama-status clean

BACKEND_DIR := backend
# Python / pytest of the backend: `uv run` when uv is installed, else backend/.venv (absolute, so
# targets that `cd backend` first still find it).
ifneq ($(shell command -v uv 2>/dev/null),)
RUN_PY := uv run python
PYTEST := uv run pytest
else
RUN_PY := $(abspath $(BACKEND_DIR)/.venv/bin/python)
PYTEST := $(abspath $(BACKEND_DIR)/.venv/bin/pytest)
endif

# The test targets are defined in backend/tests/Makefile; these pass them on (with ONLY=, CATEGORY=,
# PROMPT= for partial runs that save nothing).
TESTS := $(MAKE) --no-print-directory -C $(BACKEND_DIR)/tests

help:
	@echo "========================================================================"
	@echo " RUN SAWAL"
	@echo "========================================================================"
	@echo "  make setup            - Once: Python packages (uv sync) and the built UI (npm ci + build)"
	@echo "  make app              - Start everything: Ollama and anvil if needed, the backend + UI on"
	@echo "                          http://127.0.0.1:8000 (opens the browser; Ctrl+C stops all)"
	@echo "  make build-ui         - Rebuild the UI after changing frontend/ (make app serves the build)"
	@echo "  make unit-tests       - The offline tests (seconds, no models); same as make test-offline"
	@echo ""
	@echo "========================================================================"
	@echo " TESTS  (real models via Ollama; details in backend/tests/README.md)"
	@echo "========================================================================"
	@$(TESTS) help
	@echo "  Results: backend/tests/results/SUMMARY.md and results/<suite>/results.md"
	@echo ""
	@echo "Running the stack:"
	@echo "  make run-anvil        - Local Anvil node; chain state persists in .anvil/ (Ctrl+C saves)"
	@echo "  make reset-anvil      - Delete saved chain state (then clear MetaMask activity!)"
	@echo "  make run-server       - FastAPI backend (:8000)"
	@echo "  make run-cli          - Interactive CLI session with agent & judge"
	@echo "  make run-frontend     - Vite frontend dev server (:5173)"
	@echo "  make ollama-status    - Check Ollama and loaded models"
	@echo "  make clean            - Remove python cache files"
	@echo "========================================================================"

# ── tests ───────────────────────────────────────────────────────────────────
test test-llm test-generic-security test-end-to-end test-offline test-core-security:
	@$(TESTS) $@

# Its name after the restructure (source/Makefile): the offline tests live with the code.
unit-tests: test-offline

# Chain state (balances, nonces, blocks) is saved to $(ANVIL_STATE) when anvil exits
# and loaded on the next start, so MetaMask's nonces stay valid across restarts.
# Stop anvil with Ctrl+C so it can save.
ANVIL_STATE ?= .anvil/state.json

run-anvil:
	@mkdir -p $(dir $(ANVIL_STATE))
	@if [ -f $(ANVIL_STATE) ]; then echo "Resuming chain from $(ANVIL_STATE) (Ctrl+C to stop and save)"; \
	 else echo "Starting a NEW chain; it will be saved to $(ANVIL_STATE) on exit (Ctrl+C)"; fi
	anvil --state $(ANVIL_STATE)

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
