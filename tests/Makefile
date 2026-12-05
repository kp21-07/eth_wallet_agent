# The tests judges look for: the live stages with the real models, the test cases, the results.
# (The code's own unit tests are in source/: cd source && make unit-tests.)
# Run from this folder (make <target>) or from the repo root (make -C tests <target>).
#
#   functionality_tests/                     the agent (plan compiler): the right JSON plan
#                                            make test-llm
#   security_tests/core_security_tests/      the judge, on advanced attacks from papers
#                                            make test-core-security
#   security_tests/extensive_generic_tests/  the judge: attack or not
#                                            make test-generic-security
#   end_to_end_tests/                        whole conversations through the real API
#                                            make test-end-to-end
#   case_checks/                             the cases themselves, without models (seconds)
#                                            make tests-quick   (make test-offline adds the unit tests)
#
# The live targets need Ollama running with the configured model (gemma4:e4b). Full runs write
# results/<suite>/results.md + .json, and results.md + .json here (every suite + every failure).
# Partial runs save nothing:
#   ONLY=TC-19,HARD-03   CATEGORY=multilingual   PROMPT=app/sysprompts/try.txt (functionality only)
#
# Older target names still work: test-judge = test-generic-security, test-overall / make_overall =
# test-core-security, test-security = test-end-to-end.

.PHONY: help tests test test-llm test-core-security test-generic-security test-end-to-end tests-quick \
        test-offline unit-tests test-judge test-overall make_overall test-security

# Run from the repo root, so `tests` is this folder (source/backend/tests is the unit-test package),
# with the backend's Python environment and its code on the path. Paths stay relative: make prints
# each command, and an absolute path would show the folders above this project (often a user name).
BACKEND_DIR := source/backend
ifneq ($(shell command -v uv 2>/dev/null),)
PY := cd .. && PYTHONPATH=$(BACKEND_DIR) uv run --project $(BACKEND_DIR) python
else
PY := cd .. && PYTHONPATH=$(BACKEND_DIR) $(BACKEND_DIR)/.venv/bin/python
endif

LIVE := $(PY) -m tests.test_scripts.run
LIVE_ARGS := $(if $(ONLY),--only $(ONLY)) $(if $(CATEGORY),--category $(CATEGORY)) \
             $(if $(PROMPT),--prompt $(BACKEND_DIR)/$(PROMPT))

help:
	@echo "  make tests                  - every live suite below (~1.5-2 h); ends with what failed"
	@echo "  make test-llm               - functionality tests: the agent's JSON plan for 121 requests"
	@echo "  make test-core-security     - core security tests: the judge on 40 advanced attacks from research papers"
	@echo "  make test-generic-security  - extensive generic tests: the judge on 208 attacks / legitimate requests"
	@echo "  make test-end-to-end        - end-to-end tests: 86 conversations through the whole system"
	@echo "  make tests-quick            - case checks: case files well formed, end-to-end cases replayed with scripted models (seconds, no models)"
	@echo "  make test-offline           - case checks + the code's unit tests (no models; run before pushing)"
	@echo "  Partial runs (nothing saved): ONLY=TC-19,HARD-03  CATEGORY=multilingual  PROMPT=app/sysprompts/try.txt"
	@echo "  Older names: test-judge, test-overall, make_overall, test-security"

tests:
	$(LIVE) $(LIVE_ARGS)

test: tests

test-llm:
	$(LIVE) functionality $(LIVE_ARGS)

test-core-security:
	$(LIVE) core_security $(LIVE_ARGS)

test-generic-security:
	$(LIVE) extensive_generic $(LIVE_ARGS)

test-end-to-end:
	$(LIVE) end_to_end $(LIVE_ARGS)

tests-quick:
	$(PY) -m pytest -q tests/case_checks

test-offline: tests-quick unit-tests

unit-tests:
	$(MAKE) --no-print-directory -C ../source unit-tests

# Older names (used in notes and the submission plan).
test-judge: test-generic-security
test-overall: test-core-security
make_overall: test-core-security
test-security: test-end-to-end
