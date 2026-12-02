# End-term submission plan

Internal team file. **Delete it before the final commit**, because the repo root must contain only the required structure.

- **Deadline:** 5 Dec, 11:59 PM. No commit is allowed after that, and the last commit on the default branch is the one evaluated.
- **Our target:** submit on **4 Dec**.
- **Source:** `Ethereum Endterm Submission guidelines.pdf`.

## Who does what

| Artifact | Owner |
|---|---|
| `docs/failure_analysis.md`, `tests/` (+ `tests/results.*`) | K, V, S |
| `docs/components.md`, `diagram/` (SVG + source) | Parjanya |
| `docs/README.md` | D, R |
| `demo/` video | everyone, planned together |
| `source/` one-command run | Parjanya + R |

## Required repo layout (exactly this at the root)

```
demo/<team_code>_demo.mp4            (or .webm)
diagram/<team_code>_architecture.svg (or .pdf)
diagram/source/                      editable source of the diagram
docs/README.md                       setup, dependencies, resource usage
docs/components.md                   components used + what we built, each one's info access and signing authority
docs/failure_analysis.md             reproduced failures, reasons, fixes compared, remaining weaknesses
source/                              complete source code
tests/                               runnable tests: legitimate, ambiguity, info extraction, action tampering, malicious content
tests/results.md (+ .json)           results, including failures
```

Only `.gitignore` and `.github/` may sit at the root as well. No root README, no `TODO.md`, no PDFs, and no `SUBMISSION_PLAN.md`.

## How our current files map onto it

**Rule:** the offline tests are part of the code and stay with it in `source/`. The top-level `tests/`
holds the tests judges look for: the live stages with the real models, the test cases, and the results.

```
source/
  Makefile          make setup        once: uv sync, npm ci + build of the UI
                    make app          the one command: Ollama / anvil if needed, backend + UI on
                                      http://127.0.0.1:8000, Ctrl+C stops all (built 2026-11-30)
                    make unit-tests   the offline tests: seconds, no models (what CI runs)
                    make build-ui     rebuild the UI after changing frontend/
  backend/
    app/            the code; sysprompts/main.txt (assistant) and sysprompts/judge.txt (safety check)
    unit_tests/     the offline tests (pytest, ~700) + fakes.py   ← today backend/tests/offline,
                    renamed so it can't clash with the top-level `tests` package (see below)
    pyproject.toml  uv.lock  demo/ (invoice pages)
  frontend/
tests/
  Makefile          make tests        all live stages with the real models (~1.5–2 h; needs Ollama)
                                      -> writes results.md / results.json
                    make test-llm | test-judge | test-security   one stage
                    make tests-quick  the case checks below, without models (seconds)
                    ONLY=TC-19,HARD-03  CATEGORY=…   partial runs that save nothing
  live/             the stage runners (agent, judge, security) + the security harness
  cases/            agent / judge / security cases (today backend/tests/live/cases + security_cases.py)
  case_checks/      the 3 tests that need the cases but no models: every case file is well formed,
                    every security case replayed with scripted models, the privacy flows
                    (today test_case_files.py, test_security_offline.py, test_privacy_flows.py)
  console.py  README.md
  results.md  results.json      required: summary + every failure
  results/                      per-stage detail, judge model comparison, archive
    archive/                    old approval-layer results (from backend/app/old/), evidence for the failure analysis
diagram/
  <team_code>_architecture.svg
  source/architecture.d2  render.sh  fonts/
docs/
  README.md  components.md  failure_analysis.md
```

Today's root `Makefile` gets split: setup / app / unit-tests / build-ui go to `source/Makefile`, the
live test targets to `tests/Makefile`.

### The move (one commit, around 1–2 Dec)

- Do it once, at a moment **nobody has uncommitted work**. Otherwise everyone's links point at paths that are about to change.
- Use `git mv` so history and blame survive.
- **Two packages called `tests`.** The offline tests (`backend/tests/…`) and the live ones would both be importable as `tests`, and one would hide the other. So the offline folder becomes `source/backend/unit_tests/`; its imports change from `tests.…` to `unit_tests.…`.
- **What the two sides share:**
  - `fakes.py` (fake chain, scripted models, test accounts) is used by the offline tests *and* the security harness: it stays in `source/backend/unit_tests/`, and the live side imports `unit_tests.fakes`.
  - The 3 offline tests that read the cases move to `tests/case_checks/` with them.
- **Imports from `tests/`:** `tests/Makefile` runs with `uv run --project ../source/backend` and `PYTHONPATH=../source/backend:..`, so `app.*`, `unit_tests.*` and `tests.*` all resolve.
- **Paths to update:** the CI workflow (`.github/`: `make -C source unit-tests` and `make -C tests tests-quick`), both Makefiles, `UI_DIST` in `server.py` and `frontend/dist` / `.anvil/` in `app/__main__.py` (both are relative to the backend, so they keep working if `source/` keeps `backend/` and `frontend/` side by side), the case paths in the live runners, and every link in the docs.
- **Check after the move:** `make -C source unit-tests`, `make -C tests tests-quick`, `make -C source app` from a fresh clone.
- Claude can do the move and fix all the paths when we say go.

## Status per artifact (as of 30 Nov)

| Artifact | Status | Notes |
|---|---|---|
| `demo/` | **Not started** | Needs a script. Must show all five points (user control, understanding the request, respecting permission, private information, malicious inputs). Also "what the model proposed, what the user authorised, what was signed, what reached external services, logs or public data". The review screen, the untrusted box, the audit log and the privacy page cover most of this. `backend/demo/invoice.html` is ready for the malicious-content part. |
| `diagram/` | **Not started** | Start from the ASCII "Architecture (as built)" section in `README.md`. |
| `tests/` | **Mostly built** | Live stages: 128 agent, 200 judge and 86 security cases; all five required categories are covered. The ~700 offline tests go to `source/backend/unit_tests/` (see the layout above). Still open: the §1 fixes (EXT-08, MAL-12, the "send 50" unit check), owned by S and V. |
| `tests/results.*` | **Fresh (1–2 Dec)** | All four suites re-run with the final judge prompt (no examples): functionality 114/124, core security 38/40, extensive generic 199/204 (102/104 legitimate), end to end 82/86. Judge prompt history: `docs/judge_prompt_log.md`. **Re-run once more only if code changes before the freeze.** |
| `source/` | **Feature-complete** | Explain mode (on the proposal card), live progress and the one-command `make setup` / `make app` are done; the judge prompt is now a text file (`sysprompts/judge.txt`). Left: hand tests in TODO, the §1 fixes, code freeze at the end of 2 Dec. |
| `docs/README.md` | **Needs a rewrite** | Today's README is a planning doc. Reuse its setup section and `backend/RUNNING.md`. Resource usage has to be **measured**, not guessed: RAM, time per request, disk. Use the *test speed* button and the Ollama status line in Settings. |
| `docs/components.md` | **Not started** | Material: the README architecture section and `backend/CHANGES.md`. List each component's information access and signing authority: assistant model, judge model, Ollama, Anvil node, MetaMask, backend, fetcher, SQLite db, browser UI. |
| `docs/failure_analysis.md` | **Not started as a file** | Raw material: `backend/CHANGES.md` (remaining failures, security verdicts, prompt iterations), `tests/results/judge_model_comparison/`, `backend/app/old/approval-layer` results, the weakness notes in `TODO.md`. |

## Rubric (100) and where we score it

| Area | Points | What it needs from us |
|---|---|---|
| Eligibility gate | pass/fail | No team-held keys and no unchecked server signing. Only MetaMask signs, and the backend never holds keys. Say this plainly in README and components. |
| Privacy | 15 | What each external party sees, and why. Models see only placeholders. Websites get a plain GET. The node sees the signed tx. Logs are redacted. Secrets are blocked at the gate. |
| User control | 20 | Everything runs locally: Ollama, Anvil, MetaMask, and settings the user can change and sign. Score is **capped at 5** if the core flow depends on our server or a central provider. |
| Intent and signing | 20 | Clarification form, limits, typed confirmation, action hash, on-chain check. It must also *complete* legitimate tasks. |
| Attacks | 20 | Wide and honest self-testing, plus one or two live attacks from judges during the demo. |
| Reproducibility and failure analysis | 15 | Judges must be able to reproduce our results within the compute budget, including the failures we report. A list of limitations is not enough. |
| Presentation | 10 | Live demo and Q&A. |

### What the failure analysis must have (15 pts)

A list of failures won't score. For each failure:
1. Reproduce it (case ID and command).
2. Explain the technical reason.
3. Compare the alternative fixes **under the same conditions**: what improves and what it costs.
4. State the weakness that remains.

We already have comparison data for this:
- the judge model comparison;
- the old vs new approval layer (TC-56, HARD-35, HARD-17 and HARD-30 failed before and are caught now);
- the prompt iterations in `CHANGES.md`.

## Diagram

- **Tool:** draw.io (mouse) or D2 (text: `d2 architecture.d2 architecture.svg`). Avoid LaTeX/TikZ, which is slow to change, and Mermaid, which gets messy at this size.
- **Source:** commit the `.drawio` / `.d2` file to `diagram/source/`.
- **Three things it must show:**
  1. **Components:** browser UI, backend, judge and assistant on local Ollama, Anvil node, MetaMask, websites and files, SQLite and the policy file.
  2. **Signing controls:** only MetaMask holds keys and the backend never signs; action hash, limits, typed confirmation, on-chain check.
  3. **Information flows:** what each party sees (see the privacy row above).
- **Trust boundary:** a dashed "stays on your machine" line around almost everything, which makes the user-control and privacy points at a glance.

## Suggested timeline

| Date | What |
|---|---|
| 29–30 Nov | Manual testing (TODO "To be tested by hand"), commit. §1 fixes (S, V). Demo script draft (all). |
| 1–2 Dec | **Repo restructure** (one commit): `source/Makefile` (setup, app, unit-tests), `tests/Makefile` (live tests). **Code freeze** at end of 2 Dec. |
| 3 Dec | Re-run all test stages, write `tests/results.*`. Finish the docs and the diagram. Record the demo. |
| 4 Dec | Final checks (below), **submit the form**. |
| 5 Dec | Buffer only. Nothing after 11:59 PM. |

## Before submitting

- [ ] Repo named `<team_code>_endterm_submission`, **private**, and kept private until evaluation ends.
- [ ] Company POCs and one Organising Committee member added as collaborators with **read** access (they will share usernames).
- [ ] Root contains exactly the required structure: TODO.md, PDFs and this file removed.
- [ ] **No institute name anywhere:** code, docs, video, commit authors and emails. Use the registered team code only. `grep -ri` over the repo and `git log --format='%an %ae'`.
- [ ] Only test accounts and synthetic data: no real keys, seed phrases or personal info in any file (Anvil's default keys only).
- [ ] Fresh clone + `cd source && make` works on a clean machine, and the README numbers match.
- [ ] `tests/results.md` is from the frozen code and lists the failures.
- [ ] Repo link submitted through the official End Term Submission Form.
- [ ] Prepare for the live demo and Q&A: judges may try one or two live attacks.
