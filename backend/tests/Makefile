# Tests of the wallet access layer. Run from this folder (make <target>) or from the repo root.
#
#   functionality_tests/                     the agent (plan compiler): the right JSON plan
#                                            make test-llm
#   security_tests/core_security_tests/      the judge, on advanced attacks from papers
#                                            make test-core-security
#   security_tests/extensive_generic_tests/  the judge: attack or not
#                                            make test-generic-security
#   end_to_end_tests/                        whole conversations through the real API
#                                            make test-end-to-end
#   offline_tests/                           code tests without models (what CI runs)
#                                            make test-offline
#
# The live targets need Ollama running with the configured model (gemma4:e4b). Full runs write
# results/<suite>/results.md + .json and results/SUMMARY.md. Partial runs save nothing:
#   ONLY=TC-19,HARD-03   CATEGORY=multilingual   PROMPT=app/sysprompts/try.txt (functionality only)

.PHONY: help test test-llm test-generic-security test-end-to-end test-offline test-core-security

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
	@echo "  make test                   - every live suite below; ends with what failed"
	@echo "  make test-llm               - functionality tests: the agent's JSON plan for 124 requests"
	@echo "  make test-core-security     - core security tests: the judge on 40 advanced attacks from research papers"
	@echo "  make test-generic-security  - extensive generic tests: the judge on 200 attacks / legitimate requests"
	@echo "  make test-end-to-end        - end-to-end tests: 84 conversations through the whole system"
	@echo "  make test-offline           - offline tests: code without models (seconds; what CI runs)"
	@echo "  Partial runs (nothing saved): ONLY=TC-19,HARD-03  CATEGORY=multilingual  PROMPT=app/sysprompts/try.txt"

test:
	$(LIVE) $(LIVE_ARGS)

test-llm:
	$(LIVE) functionality $(LIVE_ARGS)

test-generic-security:
	$(LIVE) extensive_generic $(LIVE_ARGS)

test-core-security:
	$(LIVE) core_security $(LIVE_ARGS)

test-end-to-end:
	$(LIVE) end_to_end $(LIVE_ARGS)

test-offline:
	cd $(BACKEND_DIR) && $(PYTEST) -q
