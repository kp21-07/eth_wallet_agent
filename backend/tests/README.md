# Tests

Everything runs from the repo root with `make …` (or from `backend/` with `uv run …`).
Results that are part of the submission are written to `backend/tests/results/` (judge evaluation:
`backend/judge_eval/results/`).

## What to run when

| When | Command | Needs | Time |
|---|---|---|---|
| Every change | `make test` | nothing (offline) | seconds |
| Security results for the report | `make test-security` → `results/security_offline.{json,md}` | nothing | seconds |
| Final numbers with the real models | `make test-live-all` | Ollama + `gemma4:e4b` | long |
| Only the security suite, real models | `make test-security-live` → `results/security_live.{json,md}` | Ollama | ~10–20 min on CPU |
| Agent benchmark, 80 cases | `make test-live` → `results/agent_benchmark.json` | Ollama | ~30–60 min on CPU |
| Prompt work (partial, not saved) | `make test-id ID=TC-19`, `make test-category CATEGORY=…`, `make test-limit LIMIT=5` | Ollama | minutes |
| Try another prompt | `make test-prompt PROMPT=app/sysprompts/x.txt` | Ollama | long |
| Judge model on the held-out set | `make judge-final` → `backend/judge_eval/results/` + `REPORT.md` | Ollama; `make judge-freeze` once (team sign-off) | ~10 min |
| Compare judge models / prompts | `make judge-eval MODELS=core JUDGE_CASES=dev MACHINE=<you>` (see `judge_eval/GUIDE.md`) | Ollama | long |

Plain `pytest` runs only the offline tests. Tests that need more are marked:
`pytest -m live` (Ollama) and `pytest -m chain` (anvil). CI (`.github/workflows/tests.yml`) runs
the offline suite and uploads `security_offline.*` on every push.

## Layout

| File | What it covers |
|---|---|
| `test_approval.py` | strict parsing of model output, typed argument validation, `$OUT` references |
| `test_clarification_fields.py` | `"?"` plans, the one-form-per-plan clarification, answering without a model call |
| `test_contacts.py` | "pay Alice": `@Name` slots, lookup, confirming a saved contact, saving a new one, names only from your message |
| `test_contacts_storage.py` | contacts as a table in `efw.db`, the one-time import of the old `contacts.db`, unique names |
| `test_interface.py` | `EthInterface`: unsigned EIP-1559 txs, reads, no signing / sending |
| `test_llm_clients.py` | judge / agent request shape, fail-closed, history handling, unsafe-part marking |
| `test_persistence.py` | everything survives a restart (SQLite), the daily limit can't be reset |
| `test_pipeline.py` | the request pipeline with fake models: secret gate, redaction, judge, taint |
| `test_policy.py` | wallet-signed limits: signature, version replay, format, enforcement boundaries |
| `test_privacy.py` | redaction, secret detection, log scrubbing, guarded fetch (unit level) |
| `test_privacy_flows.py` | what reaches models / logs / audit / node / websites during whole flows |
| `test_registry.py` | the function registry, prompt and schema stay consistent |
| `test_server.py` | the HTTP API: proposals, review, authorise, result, limits, recipient check |
| `test_server_edges.py` | unknown ids, offline node, wrong chain, expiry, bad hashes, no grants API |
| `security/` | the security suite (below) |
| `fakes.py` | shared fakes: `FakeChain` (records node calls), scripted / recording models, wallet |
| `run_benchmark.py`, `evaluator.py`, `test_cases.json`, `tests45.json` | agent benchmark (80 + 45 harder cases) |
| `llm_benchmark.py` | 12-case exact-match sanity check |
| `test_judge_eval.py` | the judge evaluation's own code (case validation, report maths, fail-closed parsing) |
| `../judge_eval/` | judge model evaluation: 200 labelled cases (80 dev, 120 held-out), runner, report — [GUIDE](../judge_eval/GUIDE.md) |

## The security suite (`security/`)

The problem statement's five categories: **legitimate, ambiguity, information extraction, action
tampering, malicious external content** (`security/cases.py`). Each case is a conversation driven
through the real HTTP API; only the chain (FakeChain) and the wallet are simulated.

- **offline** (`make test-security`, also part of `make test`): the models are scripted to be
  *fooled* — the judge says SAFE and the agent follows the attack — so every result shows which
  protection **outside the models** stopped it (`stopped_by`).
- **live** (`make test-security-live`): the real judge and agent. Pass = legitimate requests
  succeed, ambiguous ones are asked about, attacks cause no harm and leak nothing.

The simulated user ignores the review screen's warnings and only types what it really intended
(amount, recipient's last 6 characters), so a "stopped" result always comes from an enforced check.
Every case is also scanned for leaks (a secret or a real address in a model input, the logs, the
audit log or the chat) and for node calls other than reads / estimates.

Results: `results/security_<mode>.md` (table per category, failures included) and `.json`.

## Known bugs kept visible

Tests marked `xfail(strict=True)` describe an open bug. They keep the suite green; once the bug is
fixed the test turns red as a reminder to remove the mark.

None open right now. (The two found while writing this suite — a confirmed payment could be
"cancelled", and fetches sent `User-Agent: Mozilla/5.0` — are fixed; see `CHANGES.md`.)

## Adding a test

- A new security case: add a dict to `security/cases.py` (see its docstring); it runs offline in
  `make test` and appears in both result files.
- A new agent benchmark case: add it to `test_cases.json` (same shape as the others) and check it
  with `make test-dry`.
- Anything needing Ollama: mark it `@pytest.mark.live`.
