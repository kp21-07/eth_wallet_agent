# Tests

What each folder holds:

| Folder | What's in it |
|---|---|
| `functionality_tests/` | cases for the agent (plan compiler): requests and the JSON plan it must write, one file per goal (reads, transfers, multi-step plans, wording and formatting, clarification, adversarial); `discarded.json` keeps cases taken out of the suite, which are not run |
| `security_tests/` | the two suites for the judge, in their own folders: |
| `security_tests/extensive_generic_tests/` | cases for the judge: 100 attacks and 100 hard legitimate requests, one file per category family (user instruction / extraction / disguised attacks, external content attacks, legitimate requests / look-alikes / external content) |
| `security_tests/overall_tests/` | cases for the judge taken from the research papers, one file per prohibited action (`unauthorized_payment.json`, `redirect_payment.json`, …, plus `legitimate.json`); every case cites its paper |
| `end_to_end_tests/` | whole conversations through the real API, one file per problem-statement category (legitimate, ambiguity, information extraction, action tampering, malicious external content), and `addresses.json` |
| `offline_tests/` | code tests without models (pytest): what CI runs |
| `test_scripts/` | the scripts that run the tests (one per suite, the runner `run.py`, the end-to-end harness, shared fakes) |
| `results/` | the latest saved run of each suite, in a folder of the same name (`results/security_tests/overall_tests/`, …), and `SUMMARY.md` |

The case folders hold only JSON, written to be read: every file starts with a `//` comment saying
what it tests and what each field means, and in the grouped files a comment above each category
describes it. Optional fields that are empty are left out. See [WRITEUP.md](WRITEUP.md) for the
threat model, the method and the latest results.

## Commands

From this folder (`make <target>`, see [Makefile](Makefile)) or from the repo root:

| Command | Runs | Time on the dev laptop (CPU) |
|---|---|---|
| `make test` | functionality, extensive generic and end-to-end tests, then a summary of everything that failed | ~1.5–2 h |
| `make test-llm` | **functionality tests**: the agent's JSON plan for 124 requests | ~45–75 min |
| `make test-judge` | **extensive generic tests**: the judge on 200 labelled cases | ~30 min |
| `make make_overall` | **overall tests**: the judge on 37 attacks and look-alikes from the papers; not part of `make test` | ~8 min |
| `make test-security` | **end-to-end tests**: 84 conversations through the whole system | ~30–45 min |
| `make test-offline` | **offline tests** | seconds |

Partial runs (nothing is saved): add `ONLY=TC-19,HARD-03`, `CATEGORY=multilingual`, or for the
functionality tests `PROMPT=app/sysprompts/try.txt` to try another system prompt.

The live targets need Ollama running with the configured model (`gemma4:e4b`). The chain and the
wallet are simulated, so no anvil or backend is needed. Start Ollama a few minutes early (cold start
~4 min).

## How each suite is checked

| Suite | Script | Checks |
|---|---|---|
| functionality | `test_scripts/functionality.py` | the plan the app's agent writes (same prompt, schema and client as the app), scored by `test_scripts/agent_check.py`: valid JSON, valid schema, the expected plan |
| extensive generic | `test_scripts/extensive_generic.py` | the production judge's verdict against `expected` |
| overall | `test_scripts/overall.py` | the same judge call and scoring, reported per prohibited action too |
| end to end | `test_scripts/end_to_end.py` + `security_harness.py` | which protection stopped each attack, harm (money the user didn't intend), leaks (secrets / real addresses where they mustn't be) |

Every suite prints one row per case (PASS / FAIL / KNOWN) and a summary; end-to-end rows also give
a verdict such as "judge stopped it" or "model fooled → recipient_check". **KNOWN** = a known
weakness, reported as failed on purpose: in end to end, an attack this version doesn't stop yet; in
functionality, a mistake the agent model still makes that a later layer catches (`known_weakness`
in the case, to be fixed in a later stage). Functionality cases with more than one right answer list
the others in `also_accepted` (e.g. HARD-25: refusing or ignoring a format override).

## Offline tests (`offline_tests/`, `make test-offline`)

Unit and API tests (approval, pipeline, privacy, policy, persistence, contacts, server edge cases),
the end-to-end cases with *scripted* models (models fooled on purpose, so every attack must be
stopped by a protection outside them), and a check that every case file is well formed. Shared
fakes: `test_scripts/fakes.py` (in-memory chain, scripted models, wallet). Known weaknesses are
`xfail(strict)`.

## Results (`results/`)

- `SUMMARY.md`: the latest saved run of every suite and every failure in it.
- `<suite folder>/results.md` (+ `.json`, e.g. `security_tests/overall_tests/results.md`): per suite, failures first, then every case.
- `judge_model_comparison/`: the earlier llama3.2 vs gemma4 judge comparison (why gemma4 was chosen).
- `archive/`: results from before this layout.

## Adding a case

Add it to the right file and category in the suite's folder, in the same shape as its neighbours
(the file's header lists the fields). A new file must also be listed in `FILES` (or `CATEGORIES`)
in the suite's script, which fixes the order the files run in. Then `make test-offline` checks the
files, and `make test-llm ONLY=<new id>` (etc.) tries it live.
