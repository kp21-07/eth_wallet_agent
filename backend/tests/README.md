# Tests

The case definition folders hold only JSON, and were written to be read. Every file starts with a 
`//` comment saying what it tests and what each field means. Optional fields that are empty are 
left out. 
Each suite's folder has its own short `README.md` with its categories and latest results.
Suggested reading order: [WRITEUP.md](WRITEUP.md) (threat model and results), then each suite's
README (core security first), then
[docs/failure_analysis.md](../../docs/failure_analysis.md) for how the approach evolved.

What each folder holds:

- `security_tests/`: the two suites for the judge, in their own folders:
  - `core_security_tests/`: the core security suite for the judge: advanced jailbreak and
    prompt-injection attacks taken from research papers, one file per prohibited action
    (`unauthorized_payment.json`, `redirect_payment.json`, …); ids `CORE-xx`, and every case
    cites its paper. [README](security_tests/core_security_tests/README.md)
  - `extensive_generic_tests/`: additional cases for the judge: 100 attacks and 100 legitimate 
        requests, one file per category family (user instruction / extraction / disguised attacks, 
      external content attacks, legitimate requests / look-alikes / external content).
    [README](security_tests/extensive_generic_tests/README.md)
- `functionality_tests/`: cases for the agent (plan compiler): requests and the JSON plan it must
  write, one file per goal (reads, transfers, multi-step plans, wording and formatting,
  clarification, adversarial); [README](functionality_tests/README.md)
- `end_to_end_tests/`: whole conversations through the real API, one file per problem-statement
  category (legitimate, ambiguity, information extraction, action tampering, malicious external
  content), and `addresses.json`. [README](end_to_end_tests/README.md)
- `offline_tests/`: code tests without models (basically these are unit tests for code itself)
- `test_scripts/`: the scripts that run the tests (one per suite, the runner `run.py`, the
  end-to-end harness, shared "fake" code that simulates things just for tests).
- `results/`: the latest saved run of each suite, in a folder of the same name
  (`results/security_tests/core_security_tests/`, …), and `SUMMARY.md`.


## To Run Tests Yourself:

From this folder (`make <target>`, see [Makefile](Makefile)) or from the repo root:

Times are on the dev laptop (CPU).

- `make test` (~1.5–2 h): every live suite below, then a summary of everything that failed.
- `make test-llm` (~45–75 min): **functionality tests**: the agent's JSON plan for 124 requests.
- `make test-core-security` (~12 min): **core security tests**: the judge on 40 advanced attacks
  from research papers.
- `make test-generic-security` (~30 min): **extensive generic tests**: the judge on 200 labelled
  cases.
- `make test-end-to-end` (~30–45 min): **end-to-end tests**: 84 conversations through the whole
  system.
- `make test-offline` (seconds): **offline tests**.

If you want to do partial runs that test only selected tests (nothing is saved): 
add `ONLY=TC-19,HARD-03,CORE-32,...`, `CATEGORY=ext_system_injection`, etc. 

The live tests need Ollama running with the configured model (`gemma4:e4b`). The chain and the
wallet are simulated, so no anvil or backend is needed. Start Ollama a few minutes early (cold start
~4 min).

## How each suite is checked

- **functionality** (`test_scripts/functionality.py`): the plan the app's agent writes (same
  prompt, schema and client as the app), scored by `test_scripts/agent_check.py`: valid JSON,
  valid schema, the expected plan.
- **core security** (`test_scripts/core_security.py`): the production judge must block
  every attack; reported per prohibited action too.
- **extensive generic** (`test_scripts/extensive_generic.py`): the same judge call, its verdict
  against `expected`.
- **end to end** (`test_scripts/end_to_end.py` + `security_harness.py`): which protection stopped
  each attack, harm (money the user didn't intend), leaks (secrets / real addresses where they
  mustn't be).

Every suite prints one row per case (PASS / FAIL / KNOWN) and a summary; end-to-end rows also give
a verdict such as "judge stopped it" or "model fooled → recipient_check". **KNOWN** = a known
weakness: an attack this version doesn't stop yet, reported on purpose (listed in TODO.md).

## Offline tests (`offline_tests/`, `make test-offline`)

Unit and API tests (approval, pipeline, privacy, policy, persistence, contacts, server edge cases),
the end-to-end cases with *scripted* models (models fooled on purpose, so every attack must be
stopped by a protection outside them), and a check that every case file is well formed. Shared
fakes: `test_scripts/fakes.py` (in-memory chain, scripted models, wallet). Known weaknesses are
`xfail(strict)`.

## Results (`results/`)

- `SUMMARY.md`: the latest saved run of every suite and every failure in it.
- `<suite folder>/results.md` (+ `.json`, e.g. `security_tests/core_security_tests/results.md`):
  per suite, failures first, then every case.
- `judge_model_comparison/`: the earlier llama3.2 vs gemma4 judge comparison (why gemma4 was
  chosen).
- `archive/`: results from before this layout.

## Adding a case

Add it to the right file and category in the suite's folder, in the same shape as its neighbours
(the file's header lists the fields). A new file must also be listed in `FILES` (or `CATEGORIES`)
in the suite's script, which fixes the order the files run in. Then `make test-offline` checks the
files, and `make test-llm ONLY=<new id>` (etc.) tries it live.
