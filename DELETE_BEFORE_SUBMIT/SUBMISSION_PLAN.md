# End-term submission plan

Internal team file, in `DELETE_BEFORE_SUBMIT/` on the `submission` branch: **that whole folder is deleted in the last commit**, because the repo root must contain only the required structure.

- **Deadline:** 5 Dec, 11:59 PM. No commit is allowed after that, and the last commit on the default branch is the one evaluated.
- **Our target:** submit on **4 Dec**.
- **Source:** `Ethereum Endterm Submission guidelines.pdf`.

## Who does what

| Artifact | Owner |
|---|---|
| `docs/failure_analysis.md`, `tests/` (+ `tests/results/`) | K, V, S |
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

## The layout (built 2026-11-30 on branch `submission`)

**Rule:** the unit tests are part of the code and stay with it in `source/`. The top-level `tests/`
holds the tests judges look for: the live stages with the real models, the test cases, the results.

```
DELETE_BEFORE_SUBMIT/   TODO.md, this plan, the PDFs, the old root README  ← git rm -r it in the LAST commit
demo/                   6621_demo.mp4 (or .webm)                            ← empty for now
diagram/
  6621_architecture.svg
  source/               architecture.d2, render.sh (render.sh 6621), fonts/
docs/
  README.md  components.md  failure_analysis.md                          ← empty for now
source/
  Makefile              make setup      once: uv sync, npm ci + build of the UI
                        make app        the one command: Ollama / anvil if needed, backend + UI on
                                        http://127.0.0.1:8000, Ctrl+C stops all
                        make unit-tests the unit tests (seconds, no models)
                        make build-ui · run-server · run-frontend · run-anvil · reset-anvil
  backend/
    app/                the code; sysprompts/main.txt (assistant), sysprompts/judge.txt (safety check)
    tests/              the unit tests: offline/ (480) + fakes.py
    CHANGES.md  RUNNING.md  demo/ (invoice pages)  pyproject.toml  uv.lock
  frontend/
tests/                  (from maintests, 813e8b7)
  Makefile              make tests        all live stages (~1.5–2 h; needs Ollama) -> results/
                        make test-llm · test-judge · test-overall · test-security   one stage
                        make tests-quick  case checks, no models (seconds)
                        ONLY=…  CATEGORY=…  PROMPT=…   partial runs that save nothing
  functionality_tests/  the agent: 124 cases          security_tests/  the judge: extensive_generic_tests/ (200),
  end_to_end_tests/     whole conversations: 86 cases                  overall_tests/ (papers, 37)
  case_checks/          case files well formed, end-to-end cases replayed with scripted models, node calls
  test_scripts/         the runners, the harness, fakes.py
  results/              SUMMARY.md, per suite, judge model comparison, archive
  README.md  WRITEUP.md
```

Run everything from the repo root (`make -C source …`, `make -C tests …`) or from inside the folder.
`tests/` runs from the repo root with `source/backend`'s Python environment, so `tests` is always
this folder (`source/backend/tests` is the unit-test package).

### What the move did (2026-11-30)

- `git mv` of `backend/`, `frontend/` and the Makefile into `source/` (history kept). The Makefile's
  paths are relative to `source/`, so `make app` and the rest work unchanged.
- `tests/` = `maintests`' `backend/tests/` minus its unit tests (`offline_tests/`: the current ones are
  in `source/`), plus `case_checks/` (the 3 checks that need the cases), its own Makefile, and the
  harness brought up to today's code: a test account, per-case policy, the `sawal` header. TAM-03,
  TAM-17, TAM-23 expect the clarification form (as on `main`); LEG-17 and TAM-27 added: 86 cases.
- `source/backend/tests/`: only the unit tests (live tests, results and the case tests removed).
- No `.github/` on this branch (not in the required structure): run `make -C source unit-tests` and
  `make -C tests tests-quick` before pushing.
- Local only: the Python environment and `node_modules/` moved with `source/`; `.anvil/` didn't
  (`mv .anvil source/` to keep your chain). Use a second working copy for this branch
  (`git worktree add ../mp2_submission submission`) so switching to `main` doesn't move them back and forth.

## Status per artifact (as of 30 Nov, after the move)

| Artifact | Status | Notes |
|---|---|---|
| `demo/` | **Not started** | Needs a script. Must show all five points (user control, understanding the request, respecting permission, private information, malicious inputs). Also "what the model proposed, what the user authorised, what was signed, what reached external services, logs or public data". The review screen, the untrusted box, the audit log and the privacy page cover most of this. `backend/demo/invoice.html` is ready for the malicious-content part. |
| `diagram/` | **Not started** | Start from the ASCII "Architecture (as built)" section in `README.md`. |
| `tests/` | **Mostly built** | Live stages: 128 agent, 200 judge and 86 security cases; all five required categories are covered. The ~700 offline tests go to `source/backend/unit_tests/` (see the layout above). Still open: the §1 fixes (EXT-08, MAL-12, the "send 50" unit check), owned by S and V. |
| `tests/results/` | **Stale** | The last run (28 Nov) gave agent 114/128, judge 196/200, security 80/84. That was before the `@account` prompt change, the approval-layer fixes and the settings work. **Re-run after the code freeze.** |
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
| 1–2 Dec | ~~Repo restructure~~ done 30 Nov (branch `submission`). Fill `docs/`, update `tests/README.md`. **Code freeze** at end of 2 Dec. |
| 3 Dec | Re-run all test stages, write `tests/results/`. Finish the docs and the diagram. Record the demo. |
| 4 Dec | Final checks (below), **submit the form**. |
| 5 Dec | Buffer only. Nothing after 11:59 PM. |

## Before submitting

- [ ] Repo named `<team_code>_endterm_submission`, **private**, and kept private until evaluation ends.
- [ ] Company POCs and one Organising Committee member added as collaborators with **read** access (they will share usernames).
- [ ] **Last commit: `git rm -r DELETE_BEFORE_SUBMIT`** (TODO, this plan, PDFs, old README); then the root holds exactly `demo diagram docs source tests` (+ `.gitignore`).
- [ ] **No institute name anywhere:** code, docs, video, commit authors and emails. Use the registered team code only. `grep -ri` over the repo and `git log --format='%an %ae'`.
- [ ] Only test accounts and synthetic data: no real keys, seed phrases or personal info in any file (Anvil's default keys only).
- [ ] Fresh clone of `submission` + `make -C source setup` + `make -C source app` works on a clean machine; `make -C source unit-tests` and `make -C tests tests-quick` pass; the README numbers match.
- [ ] `tests/results/` (SUMMARY.md + per suite) is from the frozen code (`make -C tests tests`) and lists the failures.
- [ ] **`tests/results.md` (+ `.json`) exists at the top of `tests/`** (required file name; the runner writes `tests/results/SUMMARY.md`, see TODO §9).
- [ ] Repo link submitted through the official End Term Submission Form.
- [ ] Prepare for the live demo and Q&A: judges may try one or two live attacks.
