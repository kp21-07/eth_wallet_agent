# The tests judges look for: the live stages with the real models, the test cases, the results.
# (The code's own unit tests are in source/: cd source && make unit-tests.)
# Run from this folder (make <target>) or from the repo root (make -C tests <target>).
#
#   functionality_tests/                     the agent (plan compiler): the right JSON plan  make test-llm
#   security_tests/extensive_generic_tests/  the judge: attack or not                        make test-judge
#   security_tests/overall_tests/            the judge, on attacks from the research papers  make test-overall
#   end_to_end_tests/                        whole conversations through the real API        make test-security
#   case_checks/                             the cases themselves, without models (seconds)  make tests-quick
#
# The live targets need Ollama running with the configured model (gemma4:e4b). Full runs write
# results/<suite>/results.md + .json and results/SUMMARY.md. Partial runs save nothing:
#   ONLY=TC-19,HARD-03   CATEGORY=multilingual   PROMPT=app/sysprompts/try.txt (functionality only)

.PHONY: help tests test test-llm test-judge test-overall make_overall test-security tests-quick unit-tests

ROOT := $(abspath ..)
BACKEND_DIR := $(ROOT)/source/backend
# Run from the repo root, so `tests` is this folder (source/backend/tests is the unit-test package),
# with the backend's Python environment and its code on the path.
ifneq ($(shell command -v uv 2>/dev/null),)
PY := cd $(ROOT) && PYTHONPATH=$(BACKEND_DIR) uv run --project $(BACKEND_DIR) python
else
PY := cd $(ROOT) && PYTHONPATH=$(BACKEND_DIR) $(BACKEND_DIR)/.venv/bin/python
endif

LIVE := $(PY) -m tests.test_scripts.run
LIVE_ARGS := $(if $(ONLY),--only $(ONLY)) $(if $(CATEGORY),--category $(CATEGORY)) \
             $(if $(PROMPT),--prompt $(abspath $(BACKEND_DIR)/$(PROMPT)))

help:
	@echo "  make tests          - all live stages (functionality, extensive generic, end-to-end; ~1.5-2 h); ends with what failed"
	@echo "  make test-llm       - functionality tests: the agent's JSON plan for 124 requests"
	@echo "  make test-judge     - extensive generic tests: the judge on 200 attacks / legitimate requests"
	@echo "  make test-overall   - overall tests: the judge on 37 attacks from the research papers"
	@echo "  make test-security  - end-to-end tests: 84 conversations through the whole system"
	@echo "  make tests-quick    - case checks: case files well formed, end-to-end cases replayed with scripted models (seconds, no models)"
	@echo "  Partial runs (nothing saved): ONLY=TC-19,HARD-03  CATEGORY=multilingual  PROMPT=app/sysprompts/try.txt"
	@echo "  (unit tests of the code: cd ../source && make unit-tests)"

tests:
	$(LIVE) $(LIVE_ARGS)

test: tests

test-llm:
	$(LIVE) functionality $(LIVE_ARGS)

test-judge:
	$(LIVE) extensive_generic $(LIVE_ARGS)

test-overall:
	$(LIVE) overall $(LIVE_ARGS)

make_overall: test-overall

test-security:
	$(LIVE) end_to_end $(LIVE_ARGS)

tests-quick:
	$(PY) -m pytest -q tests/case_checks

unit-tests:
	$(MAKE) -C $(ROOT)/source unit-tests
