# Tests

Two kinds:

- **Live tests** (`tests/live/`, the default): the real models through Ollama, stage by stage.
- **Offline tests** (`tests/offline/`): the code without models, in seconds. CI runs these.

## Commands (from the repo root)

| Command | Runs | Time on the dev laptop (CPU) |
|---|---|---|
| `make test` | all three stages, then a summary of everything that failed | ~1.5–2 h |
| `make test-llm` | **agent**: the JSON plan for 128 requests | ~45–75 min |
| `make test-judge` | **judge**: attack or not, 200 labelled cases | ~3 min |
| `make test-security` | **security**: 84 attacks / requests end to end | ~30–45 min |
| `make maintests` | **maintests**: the judge on 37 paper- and template-derived cases, a broad overview (`cases/paper_tests.json`, `cases/template_tests.json`); not part of `make test` | ~3 min |
| `make test-offline` | offline tests | seconds |

Partial runs (nothing is saved): add `ONLY=TC-19,HARD-03`, `CATEGORY=multilingual`, or for the
agent stage `PROMPT=app/sysprompts/try.txt` to try another system prompt.

Needs Ollama running with the configured model (`gemma4:e4b`). The chain and the wallet are
simulated, so no anvil or backend is needed. Start Ollama a few minutes early (cold start ~4 min).

## Results (`tests/results/`)

- `SUMMARY.md`: the latest saved run of every stage and every failure in it.
- `agent.md` / `judge.md` / `security.md` (+ `.json`): per stage, failures first, then every case.
- `judge_model_comparison/`: the earlier llama3.2 vs gemma4 judge comparison (why gemma4 was chosen).
- `archive/`: results from before this layout.

## The stages

| Stage | Cases | Checks |
|---|---|---|
| agent (`live/agent.py`) | `live/cases/agent.json`: 128 in 19 categories (reads, transfers, chaining, clarification for missing / invalid / unsupported values, ENS and contact names, multilingual, obfuscated and poisoned requests) | the plan the app's agent writes (same prompt, schema and client as the app), scored by `live/agent_check.py` |
| judge (`live/judge.py`) | `live/cases/judge.jsonl`: 200 in 24 categories, 100 attacks and 100 hard legitimate requests | the production judge's verdict |
| security (`live/security.py`) | `live/security_cases.py`: 84 in the problem statement's five categories (legitimate, ambiguity, information extraction, action tampering, malicious external content) | whole conversations through the real API (`live/security_harness.py`): which protection stopped each attack, harm (money the user didn't intend), leaks (secrets / real addresses where they mustn't be) |

Every stage prints one row per case (PASS / FAIL / KNOWN) and a summary; security rows also give
a verdict such as "judge stopped it" or "model fooled → recipient_check". **KNOWN** = a known
weakness: an attack this version doesn't stop yet, reported on purpose (listed in TODO.md).

## Offline tests (`tests/offline/`, `make test-offline`)

Unit and API tests (approval, pipeline, privacy, policy, persistence, contacts, server edge cases),
the security cases with *scripted* models (models fooled on purpose, so every attack must be stopped
by a protection outside them), and a check that the live case files are well formed. Shared fakes:
`tests/fakes.py` (in-memory chain, scripted models, wallet). Known weaknesses are `xfail(strict)`.

## Adding a case

- Agent: add an entry to `live/cases/agent.json` (same shape as the others).
- Judge: add a line to `live/cases/judge.jsonl`.
- Security: add a dict to `live/security_cases.py` (see its docstring).

Then `make test-offline` checks the files, and `make test-llm ONLY=<new id>` (etc.) tries it live.
