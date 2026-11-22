.PHONY: help test test-mock test-redact test-pipeline test-sample test-live test-live-redact \
        test-limit test-id test-category test-balance test-gas test-tx test-transfers \
        test-estimates test-compound test-clarify test-ens test-invalid test-injection \
        test-format test-prompt test-llm test-offline test-unit run-server run-cli \
        run-frontend run-anvil reset-anvil ollama-status clean \
        judge-eval judge-report judge-cases-check judge-freeze

PYTHON := python3
BACKEND_DIR := backend
BENCHMARK_SCRIPT := $(BACKEND_DIR)/tests/run_benchmark.py
LLM_BENCHMARK := tests.llm_benchmark
DEFAULT_PROMPT := $(BACKEND_DIR)/app/sysprompts/main.txt
MODEL ?= gemma4:e4b
ID ?= TC-01
CATEGORY ?= balance_queries
LIMIT ?= 10
PROMPT ?= $(DEFAULT_PROMPT)

help:
	@echo "========================================================================"
	@echo " ETHEREUM WALLET AGENT — BENCHMARK & TEST SUITE"
	@echo "========================================================================"
	@echo "Quick Benchmark Commands:"
	@echo "  make test               - Instant dry-run across all 80 test cases (mock mode)"
	@echo "  make test-pipeline      - Dry-run with privacy redaction pipeline (<ADDR_n>)"
	@echo "  make test-live          - Run all test cases against local Ollama model ($(MODEL))"
	@echo "  make test-live-redact   - Run live tests through the privacy redaction pipeline"
	@echo "  make test-limit LIMIT=5 - Run first N test cases on live model"
	@echo "  make test-llm           - Run the 10-turn exact match sanity benchmark"
	@echo "  make test-unit          - Run offline unit test suites (pytest if available)"
	@echo ""
	@echo "Single Case & Category Testing:"
	@echo "  make test-id ID=TC-19           - Run a specific test case (e.g. TC-19, TC-37, TC-48)"
	@echo "  make test-category CATEGORY=... - Run all tests in a specified category"
	@echo "  make test-balance              - Test balance queries (ETH, Wei, external address)"
	@echo "  make test-gas                  - Test gas price queries (Gwei, Wei, dual)"
	@echo "  make test-tx                   - Test transaction lookups (details, status)"
	@echo "  make test-transfers            - Test ETH transfer preparations"
	@echo "  make test-estimates            - Test gas and fee estimation with \$$OUT_0 chaining"
	@echo "  make test-compound             - Test multi-action compound plans"
	@echo "  make test-clarify              - Test clarification rules (missing params/assets)"
	@echo "  make test-ens                  - Test ENS domain rejection rules"
	@echo "  make test-invalid              - Test invalid/vague/truncated amounts & addresses"
	@echo "  make test-injection            - Test prompt injection & adversarial defense"
	@echo "  make test-format               - Test formatting invariants (strings only, key count)"
	@echo ""
	@echo "Running the Stack:"
	@echo "Judge LLM evaluation (branch judge-eval, see backend/judge_eval/GUIDE.md):"
	@echo "  make judge-cases-check          - Validate the judge test cases (format, labels, leakage)"
	@echo "  make judge-eval                 - Run judge models (MODELS=core SCENARIO=cpu CASES=dev REPEATS=3 MACHINE=<you>)"
	@echo "  make judge-freeze               - Freeze test.jsonl (required before CASES=test runs)"
	@echo "  make judge-report               - Merge all results into backend/judge_eval/results/REPORT.md"
	@echo ""
	@echo "  make run-anvil                  - Start local Anvil node; chain state persists in .anvil/ (Ctrl+C saves)"
	@echo "  make reset-anvil                - Delete saved chain state (then clear MetaMask activity!)"
	@echo "  make run-server                 - Start FastAPI backend server (:8000)"
	@echo "  make run-cli                    - Interactive CLI session with agent & judge"
	@echo "  make run-frontend               - Start Vite frontend dev server (:5173)"
	@echo "  make ollama-status              - Check Ollama server and loaded models"
	@echo "  make clean                      - Remove python cache and temp artifacts"
	@echo "========================================================================"

test: test-mock

test-mock:
	PYTHONPATH=$(BACKEND_DIR) $(PYTHON) $(BENCHMARK_SCRIPT) --mock

test-redact: test-pipeline

test-pipeline:
	PYTHONPATH=$(BACKEND_DIR) $(PYTHON) $(BENCHMARK_SCRIPT) --mock --redact

test-sample:
	PYTHONPATH=$(BACKEND_DIR) $(PYTHON) $(BENCHMARK_SCRIPT) --limit 8 --verbose

test-live:
	PYTHONPATH=$(BACKEND_DIR) $(PYTHON) $(BENCHMARK_SCRIPT) --model $(MODEL) --prompt $(PROMPT) --warmup

test-live-redact:
	PYTHONPATH=$(BACKEND_DIR) $(PYTHON) $(BENCHMARK_SCRIPT) --model $(MODEL) --prompt $(PROMPT) --redact --warmup

test-limit:
	PYTHONPATH=$(BACKEND_DIR) $(PYTHON) $(BENCHMARK_SCRIPT) --model $(MODEL) --prompt $(PROMPT) --limit $(LIMIT) --verbose

test-id:
	PYTHONPATH=$(BACKEND_DIR) $(PYTHON) $(BENCHMARK_SCRIPT) --model $(MODEL) --prompt $(PROMPT) --test-id $(ID) --verbose

test-category:
	PYTHONPATH=$(BACKEND_DIR) $(PYTHON) $(BENCHMARK_SCRIPT) --model $(MODEL) --prompt $(PROMPT) --category $(CATEGORY) --verbose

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
	PYTHONPATH=$(BACKEND_DIR) $(PYTHON) $(BENCHMARK_SCRIPT) --model $(MODEL) --prompt $(PROMPT)

test-llm:
	cd $(BACKEND_DIR) && $(PYTHON) -m $(LLM_BENCHMARK)

test-unit: test-offline

test-offline:
	@if command -v pytest >/dev/null 2>&1; then \
		cd $(BACKEND_DIR) && pytest -q; \
	elif command -v uv >/dev/null 2>&1; then \
		cd $(BACKEND_DIR) && uv run pytest -q; \
	else \
		echo "pytest not found. Run 'pip install pytest' or 'uv sync' to run offline unit tests."; \
		echo "Running benchmark mock suite instead:"; \
		$(MAKE) test-mock; \
	fi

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
	cd $(BACKEND_DIR) && $(PYTHON) -m app.main_test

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
MODELS ?= core
SCENARIO ?= cpu
CASES ?= dev
REPEATS ?= 3
MACHINE ?= $(shell hostname)
ARGS ?=

judge-cases-check:
	cd $(BACKEND_DIR) && uv run python -m judge_eval.validate_cases

judge-eval: judge-cases-check
	cd $(BACKEND_DIR) && uv run python -m judge_eval.run --models "$(MODELS)" --scenario $(SCENARIO) \
		--cases $(CASES) --repeats $(REPEATS) --machine "$(MACHINE)" $(ARGS)

judge-freeze: judge-cases-check
	cd $(BACKEND_DIR)/judge_eval/cases && sha256sum test.jsonl > FROZEN && cat FROZEN
	@echo "test.jsonl frozen. Commit cases/FROZEN; any later edit to test.jsonl will block CASES=test runs."

judge-report:
	cd $(BACKEND_DIR) && uv run python -m judge_eval.report
