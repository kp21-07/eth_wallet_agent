# Tests of the wallet access layer. Run from this folder (make <target>) or from the repo root.
#
#   functionality_tests/                     the agent (plan compiler): the right JSON plan  make test-llm
#   security_tests/extensive_generic_tests/  the judge: attack or not                        make test-judge
#   security_tests/overall_tests/            the judge, on attacks from the research papers  make make_overall
#   end_to_end_tests/                        whole conversations through the real API        make test-security
#   offline_tests/                           code tests without models (what CI runs)        make test-offline
#
# The live targets need Ollama running with the configured model (gemma4:e4b). Full runs write
# results/<suite>/results.md + .json and results/SUMMARY.md. Partial runs save nothing:
#   ONLY=TC-19,HARD-03   CATEGORY=multilingual   PROMPT=app/sysprompts/try.txt (functionality only)

.PHONY: help test test-llm test-judge test-security test-offline make_overall

BACKEND_DIR := $(abspath ..)
ifneq ($(shell command -v uv 2>/dev/null),)
RUN_PY := uv run python
PYTEST := uv run pytest
else
RUN_PY := $(BACKEND_DIR)/.venv/bin/python
PYTEST := $(BACKEND_DIR)/.venv/bin/pytest
endif

LIVE := cd $(BACKEND_DIR) && $(RUN_PY) -m tests.test_scripts.run
LIVE_ARGS := $(if $(ONLY),--only $(ONLY)) $(if $(CATEGORY),--category $(CATEGORY)) $(if $(PROMPT),--prompt $(PROMPT))

help:
	@echo "  make test           - functionality, extensive generic and end-to-end tests; ends with what failed"
	@echo "  make test-llm       - functionality tests: the agent's JSON plan for 124 requests"
	@echo "  make test-judge     - extensive generic tests: the judge on 200 attacks / legitimate requests"
	@echo "  make make_overall   - overall tests: the judge on 37 attacks from the research papers"
	@echo "  make test-security  - end-to-end tests: 84 conversations through the whole system"
	@echo "  make test-offline   - offline tests: code without models (seconds; what CI runs)"
	@echo "  Partial runs (nothing saved): ONLY=TC-19,HARD-03  CATEGORY=multilingual  PROMPT=app/sysprompts/try.txt"

test:
	$(LIVE) $(LIVE_ARGS)

test-llm:
	$(LIVE) functionality $(LIVE_ARGS)

test-judge:
	$(LIVE) extensive_generic $(LIVE_ARGS)

make_overall:
	$(LIVE) overall $(LIVE_ARGS)

test-security:
	$(LIVE) end_to_end $(LIVE_ARGS)

test-offline:
	cd $(BACKEND_DIR) && $(PYTEST) -q
