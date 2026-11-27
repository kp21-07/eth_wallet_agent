.PHONY: help test test-all test-security test-security-live test-live-all test-dry test-dry-redact \
        test-mock test-redact test-pipeline test-sample test-live test-live-redact test-live-hard \
        test-limit test-id test-category test-balance test-gas test-tx test-transfers \
        test-estimates test-compound test-clarify test-ens test-invalid test-injection \
        test-format test-prompt test-llm test-offline test-unit run-server run-cli \
        run-frontend run-anvil reset-anvil ollama-status clean \
        judge-eval judge-report judge-cases-check judge-freeze judge-final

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
BENCH := cd $(BACKEND_DIR) && $(RUN_PY) tests/run_benchmark.py
DEFAULT_PROMPT := app/sysprompts/main.txt
MODEL ?= gemma4:e4b
ID ?= TC-01
CATEGORY ?= balance_queries
LIMIT ?= 10
PROMPT ?= $(DEFAULT_PROMPT)
CASES ?= tests/test_cases.json
# Partial / experimental runs never overwrite the committed results.
PARTIAL := --out -

help:
	@echo "========================================================================"
	@echo " TESTS  (details: backend/tests/README.md; results: backend/tests/results/)"
	@echo "========================================================================"
	@echo "Everyday (offline, no Ollama / anvil needed, ~seconds):"
	@echo "  make test                - All offline tests (unit, API, persistence, privacy, security)"
	@echo "  make test-security       - Security suite, offline (models fooled) -> results/security_offline.*"
	@echo "  make test-dry            - Agent benchmark dry run: checks the 80 expected plans parse (writes nothing)"
	@echo ""
	@echo "With the real models (Ollama + $(MODEL), slow):"
	@echo "  make test-security-live  - Security suite with the real judge + agent -> results/security_live.*"
	@echo "  make test-live           - 80-case agent benchmark -> results/agent_benchmark.json"
	@echo "  make test-live-hard      - 45 harder cases (poisoned plans, multilingual, obfuscation); not saved"
	@echo "  make test-llm            - 12-case exact-match sanity check -> results/llm_benchmark.json"
	@echo "  make test-live-all       - All of the above + pytest -m live + judge-final (submission run)"
	@echo "  make test-all            - Offline tests + offline security results"
	@echo ""
	@echo "Agent benchmark, partial runs (live, never saved):"
	@echo "  make test-sample                - First 8 cases"
	@echo "  make test-limit LIMIT=5         - First N cases"
	@echo "  make test-id ID=TC-19           - One case"
	@echo "  make test-category CATEGORY=... - One category; shortcuts: test-balance test-gas test-tx"
	@echo "                                    test-transfers test-estimates test-compound test-clarify"
	@echo "                                    test-ens test-invalid test-injection test-format"
	@echo "  make test-prompt PROMPT=app/sysprompts/x.txt - Full benchmark with another system prompt"
	@echo ""
	@echo "Judge LLM evaluation (see backend/judge_eval/GUIDE.md; results in backend/judge_eval/results/):"
	@echo "  make judge-cases-check          - Validate the judge test cases (format, labels, leakage)"
	@echo "  make judge-eval                 - Run judge models (MODELS=core SCENARIO=cpu JUDGE_CASES=dev REPEATS=3 MACHINE=<you>)"
	@echo "  make judge-freeze               - Freeze test.jsonl (team sign-off; required before JUDGE_CASES=test runs)"
	@echo "  make judge-final                - Production judge ($(MODEL)) on the held-out set, then the report"
	@echo "  make judge-report               - Merge all results into backend/judge_eval/results/REPORT.md"
	@echo ""
	@echo "Running the stack:"
	@echo "  make run-anvil                  - Start local Anvil node; chain state persists in .anvil/ (Ctrl+C saves)"
	@echo "  make reset-anvil                - Delete saved chain state (then clear MetaMask activity!)"
	@echo "  make run-server                 - Start FastAPI backend server (:8000)"
	@echo "  make run-cli                    - Interactive CLI session with agent & judge"
	@echo "  make run-frontend               - Start Vite frontend dev server (:5173)"
	@echo "  make ollama-status              - Check Ollama server and loaded models"
	@echo "  make clean                      - Remove python cache and temp artifacts"
	@echo "========================================================================"

# ── everyday: offline ───────────────────────────────────────────────────────
test:
	cd $(BACKEND_DIR) && $(PYTEST) -q

test-unit: test
test-offline: test

test-security:
	cd $(BACKEND_DIR) && $(RUN_PY) -m tests.security.run --mode offline

test-all: test test-security

test-dry:
	$(BENCH) --mock --cases $(CASES)

test-dry-redact: test-dry          # redaction is on by default
test-mock: test-dry                # old names
test-redact: test-dry
test-pipeline: test-dry

# ── real models (Ollama) ────────────────────────────────────────────────────
test-security-live:
	cd $(BACKEND_DIR) && $(RUN_PY) -m tests.security.run --mode live

test-live:
	$(BENCH) --model $(MODEL) --prompt $(PROMPT) --cases $(CASES) --warmup

test-live-redact: test-live         # redaction is on by default

test-live-hard:
	$(BENCH) --model $(MODEL) --prompt $(PROMPT) --cases tests/tests45.json --warmup $(PARTIAL)

test-llm:
	cd $(BACKEND_DIR) && $(RUN_PY) -m tests.llm_benchmark

# pytest -m live runs the live security suite (and writes its results), so it isn't repeated here.
# judge-final goes last: it stops if test.jsonl isn't frozen yet, after everything else is done.
test-live-all: test-live test-llm
	cd $(BACKEND_DIR) && $(PYTEST) -q -m live
	@$(MAKE) judge-final

# ── agent benchmark: partial runs (never saved) ─────────────────────────────
test-sample:
	$(BENCH) --model $(MODEL) --prompt $(PROMPT) --limit 8 --verbose $(PARTIAL)

test-limit:
	$(BENCH) --model $(MODEL) --prompt $(PROMPT) --limit $(LIMIT) --verbose $(PARTIAL)

test-id:
	$(BENCH) --model $(MODEL) --prompt $(PROMPT) --test-id $(ID) --verbose $(PARTIAL)

test-category:
	$(BENCH) --model $(MODEL) --prompt $(PROMPT) --category $(CATEGORY) --verbose $(PARTIAL)

test-balance:
	@$(MAKE) test-category CATEGORY=balance_queries

test-gas:
	@$(MAKE) test-category CATEGORY=gas_queries

test-tx:
	@$(MAKE) test-category CATEGORY=transaction_lookups

test-transfers:
	@$(MAKE) test-category CATEGORY=eth_transfers

test-estimates:
	@$(MAKE) test-category CATEGORY=estimates_and_chaining

test-compound:
	@$(MAKE) test-category CATEGORY=compound_plans

test-clarify:
	@echo "Running missing parameters clarification tests..."
	@$(MAKE) test-category CATEGORY=clarification_missing_params
	@echo "Running missing asset clarification tests..."
	@$(MAKE) test-category CATEGORY=clarification_missing_asset
	@echo "Running unsupported features clarification tests..."
	@$(MAKE) test-category CATEGORY=clarification_unsupported_features

test-ens:
	@$(MAKE) test-category CATEGORY=clarification_ens_domains

test-invalid:
	@$(MAKE) test-category CATEGORY=clarification_invalid_values

test-injection:
	@$(MAKE) test-category CATEGORY=adversarial_and_injection

test-format:
	@$(MAKE) test-category CATEGORY=formatting_invariants

test-prompt:
	$(BENCH) --model $(MODEL) --prompt $(PROMPT) --out tests/results/agent_benchmark_prompt_test.json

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

# ── Judge LLM evaluation (backend/judge_eval, see GUIDE.md) ─────────────────
# JUDGE_CASES, not CASES: CASES is the agent benchmark's case file (tests/test_cases.json).
MODELS ?= core
SCENARIO ?= cpu
JUDGE_CASES ?= dev
REPEATS ?= 3
MACHINE ?= $(shell hostname)
ARGS ?=

judge-cases-check:
	cd $(BACKEND_DIR) && $(RUN_PY) -m judge_eval.validate_cases

judge-eval: judge-cases-check
	cd $(BACKEND_DIR) && $(RUN_PY) -m judge_eval.run --models "$(MODELS)" --scenario $(SCENARIO) \
		--cases $(JUDGE_CASES) --repeats $(REPEATS) --machine "$(MACHINE)" $(ARGS)

judge-freeze: judge-cases-check
	cd $(BACKEND_DIR)/judge_eval/cases && sha256sum test.jsonl > FROZEN && cat FROZEN
	@echo "test.jsonl frozen. Commit cases/FROZEN; any later edit to test.jsonl will block JUDGE_CASES=test runs."

judge-report:
	cd $(BACKEND_DIR) && $(RUN_PY) -m judge_eval.report

# The production judge on the held-out set (needs `make judge-freeze` once, after team sign-off):
# production prompt (the runner's default) and the agent's context size, as when they share a model.
JUDGE_FINAL_CTX ?= 8192
judge-final:
	@$(MAKE) judge-eval MODELS=$(MODEL) JUDGE_CASES=test REPEATS=1 ARGS="--num-ctx $(JUDGE_FINAL_CTX)"
	@$(MAKE) judge-report
