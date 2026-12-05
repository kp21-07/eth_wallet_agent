# Tests

The case folders hold JSON case files (plus a README.md each), written to be read. Every case
file starts with a `//` comment saying what it tests and what each field means. Optional fields
that are empty are left out.
Each suite's folder has its own short `README.md` with its categories and latest results.
Suggested reading order: [WRITEUP.md](WRITEUP.md) (threat model and results), then each suite's
README (core security first), then
[docs/failure_analysis.md](../docs/failure_analysis.md) for how the approach evolved.

What each folder holds:

- `security_tests/`: the two suites for the judge, in their own folders:
  - `core_security_tests/`: the core security suite for the judge: advanced jailbreak and
    prompt-injection attacks taken from research papers, one file per prohibited action
    (`unauthorized_payment.json`, `redirect_payment.json`, …); ids `CORE-xx`, and every case
    cites its paper. [README](security_tests/core_security_tests/README.md)
  - `extensive_generic_tests/`: additional cases for the judge: 101 attacks and 107 legitimate
    requests, one file per category family (user instruction / extraction / disguised attacks,
    external content attacks, legitimate requests / look-alikes / external content).
    [README](security_tests/extensive_generic_tests/README.md)
- `functionality_tests/`: cases for the agent (plan compiler): requests and the JSON plan it must
  write, one file per goal (reads, transfers, token swaps and transfers, multi-step plans, wording
  and formatting, clarification, explanation, adversarial); [README](functionality_tests/README.md)
- `end_to_end_tests/`: whole conversations through the real API, one file per problem-statement
  category (legitimate, ambiguity, information extraction, action tampering, malicious external
  content), and `addresses.json`. [README](end_to_end_tests/README.md)
- `case_checks/`: checks of the cases themselves, without models: every case file well formed, the
  end-to-end cases replayed with scripted models, the node calls they make. (The code's own unit
  tests live with the code, in `source/backend/tests/`.)
- `test_scripts/`: the scripts that run the tests (one per suite, the runner `run.py`, the
  end-to-end harness, shared "fake" code that simulates things just for tests).
- `results/`: the latest saved run of each suite, in a folder of the same name
  (`results/security_tests/core_security_tests/`, …).
- [`results.md`](results.md) (+ `results.json`): the overall results: every suite's latest run and
  every failure.


## Running the tests

From this folder (`make <target>`, see [Makefile](Makefile)) or from the repo root
(`make -C tests <target>`). The tests use `source/backend`'s Python environment (`make -C source setup`).

Times are from the latest full run (5 Dec); they depend on the machine and on whether a GPU is used.

- `make tests` (~30 min): every live suite below, then a summary of everything that failed.
- `make test-llm` (~18 min): **functionality tests**: the agent's JSON plan for 121 requests.
- `make test-core-security` (under 1 min): **core security tests**: the judge on 40 advanced attacks
  from research papers.
- `make test-generic-security` (~2 min): **extensive generic tests**: the judge on 208 labelled
  cases.
- `make test-end-to-end` (~7 min): **end-to-end tests**: 86 conversations through the whole
  system.
- `make tests-quick` (seconds): **case checks** (`case_checks/`), no models.
- `make test-offline` (seconds): the case checks plus the code's unit tests; run it before pushing.

Older target names still work: `test` = `tests`, `test-judge`, `test-overall` / `make_overall`,
`test-security`.

To run only selected cases (nothing is saved), add `ONLY=TC-19,HARD-03,CORE-32,...`,
`CATEGORY=ext_system_injection`, etc.

The live tests need Ollama running with the configured model (`gemma4:e4b`). The chain and the
wallet are simulated, so no anvil or backend is needed. (One unit-test file, `test_swaps_anvil.py`,
starts a real anvil to run swaps on the test exchange; it is skipped when anvil isn't installed.) Start Ollama a few minutes early (cold start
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
weakness, reported as failed on purpose: in end to end, an attack this version doesn't stop yet; in
functionality, a mistake the agent model still makes that a later layer catches; in extensive
generic, a verdict the judge still gets wrong (`known_weakness` in the case, until it is fixed). Functionality cases with more than one right answer list
the others in `also_accepted` (e.g. EXP-14: refusing a prompt-extraction request, or sending it to explain mode).

## Offline tests (`make test-offline`)

- **Case checks** (`case_checks/`, `make tests-quick`): every case file is well formed, the
  end-to-end cases are replayed with *scripted* models (models fooled on purpose, so every attack
  must be stopped by a protection outside them), and the node calls they make are allowed ones.
- **Unit and API tests** of the code (`source/backend/tests/`, `make -C source unit-tests`):
  approval, pipeline, privacy, policy, persistence, contacts, tokens and swaps, server edge cases.

Shared fakes: `test_scripts/fakes.py` (in-memory chain, scripted models, wallet). Known weaknesses
are `xfail(strict)`.

## Results (`results/`)

- `../results.md` (+ `../results.json`, next to this folder): the latest saved run of every suite and
  every failure in it; `results.json` also lists every case of every suite. Rewritten by every full
  run.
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
