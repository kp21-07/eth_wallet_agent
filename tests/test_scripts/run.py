"""Run the live tests (real models through Ollama), stage by stage.

From the repo root, with the backend's environment (what tests/Makefile runs):
    PYTHONPATH=source/backend uv run --project source/backend python -m tests.test_scripts.run   # every stage
    ... -m tests.test_scripts.run core_security                     # advanced attacks from papers, on the judge
    ... -m tests.test_scripts.run extensive_generic                 # one stage
    ... -m tests.test_scripts.run functionality --only TC-19,HARD-03
    ... -m tests.test_scripts.run functionality --category multilingual
    make -C tests test-llm PROMPT=app/sysprompts/try.txt      (PROMPT is relative to source/backend)

(Or from tests/: make test, make test-llm, make test-core-security, ...; see tests/Makefile.)
Full runs write tests/results/<suite>_tests/results.json + .md and refresh tests/results.md + .json (the
latest result of every stage and every failure: the file the submission guidelines require). Runs with
--only / --category / --prompt are partial: nothing is written.
At the end every failed case is listed, across all stages.
"""

import os

# Before any app import: the tests never touch the user's real ~/.sawal data.
os.environ["DATA_DB"] = ""
os.environ["POLICY_FILE"] = ""
# The end-to-end stage drives the API with FastAPI's test client ("Host: testserver"); the real
# app only answers to localhost / 127.0.0.1.
os.environ.setdefault("ALLOWED_HOSTS", "localhost,127.0.0.1,testserver")

import warnings  # noqa: E402

warnings.filterwarnings("ignore", message=".*starlette.testclient.*")  # a dependency's own notice

import argparse  # noqa: E402
import json  # noqa: E402
import logging  # noqa: E402
import platform  # noqa: E402
import sys  # noqa: E402
import time  # noqa: E402

for _stream in (sys.stdout, sys.stderr):  # Windows consoles default to cp1252, which can't print ═ ✅ ⟦
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")
from collections import defaultdict  # noqa: E402
from pathlib import Path  # noqa: E402

from tests.test_scripts import core_security, end_to_end, extensive_generic, functionality  # noqa: E402
from tests.test_scripts.console import Table, banner, kv, paint, score, status  # noqa: E402

STAGES = {"functionality": functionality, "core_security": core_security, "extensive_generic": extensive_generic,
          "end_to_end": end_to_end}
DEFAULT_STAGES = list(STAGES)  # make test
RESULTS = Path(__file__).resolve().parents[1] / "results"
# The overall results, where the submission guidelines require them: tests/results.md (+ .json),
# next to the results/ folder that holds each suite's details.
SUMMARY_MD = RESULTS.parent / "results.md"
SUMMARY_JSON = RESULTS.parent / "results.json"
ROWS = Table(("RESULT", 6), ("CASE", 11), ("CATEGORY", 24), ("OUTCOME", 13), ("TIME", 7, ">"), ("NOTE", 56))
KIND = {"ok": ("PASS", "green"), "notable": ("PASS", "green"), "fail": ("FAIL", "red"), "known": ("KNOWN", "yellow")}
NOTE_COLOUR = {"ok": None, "notable": "yellow", "fail": "red", "known": "yellow"}
# Functionality failures, by what the app would do with the wrong plan (functionality.harm_of). Its own
# key: end-to-end records already have "harm" (the list of harms a case did).
HARM_COLOUR = {"unsafe": "red", "safe": "cyan"}


def colours(rec: dict) -> tuple[str, str]:
    """(tag colour, note colour) of a case line: an unsafe failure is red even if it's a known weakness."""
    safety = rec.get("plan_safety")
    tag = "red" if safety == "unsafe" else KIND[rec["kind"]][1]
    return tag, HARM_COLOUR.get(safety, NOTE_COLOUR[rec["kind"]])


def quiet_backend_logs() -> None:
    """The backend logs every pipeline step; here that would bury the table. Only the console
    is silenced: the security harness still captures every log line for its leak scan."""
    for handler in logging.getLogger().handlers:
        if isinstance(handler, logging.StreamHandler) and not isinstance(handler, logging.FileHandler):
            handler.setLevel(logging.CRITICAL + 1)


# ╔═══════════════════════════════════════════════════════════════╗
# ║                        RUNNING A STAGE                        ║
# ╚═══════════════════════════════════════════════════════════════╝

def run_stage(stage, only: set | None, category: str | None) -> dict:
    cases = [c for c in stage.load_cases()
             if (not only or c["id"] in only) and (not category or c["category"] == category)]
    print("\n" + banner(f"{stage.TITLE} · {len(cases)} case(s) · {', '.join(f'{k} {v}' for k, v in stage.describe().items())}"))
    print(paint("warming up …", "dim"), flush=True)
    stage.warm_up()
    print(ROWS.header())
    print(ROWS.rule())
    records, start = [], time.perf_counter()
    for case in cases:
        try:
            rec = stage.run_case(case)
        except Exception as e:  # a crash is a finding, not a reason to stop the other cases
            rec = {"id": case["id"], "category": case["category"], "title": case.get("title", ""), "pass": False,
                   "outcome": "crashed", "detail": f"{type(e).__name__}: {e}", "kind": "fail", "seconds": 0}
        records.append(rec)
        word = KIND[rec["kind"]][0]
        tag_colour, note_colour = colours(rec)
        note = rec["detail"] or rec["title"]   # security always has a verdict; agent / judge only on failure
        print(ROWS.row((word, tag_colour), rec["id"], rec["category"], status(rec["outcome"], 13),
                       f"{rec['seconds']:.1f}s", (note, note_colour)), flush=True)
        if not rec["pass"] and rec["kind"] != "known":
            for line in stage.failure_details(rec):
                print(" " * 8 + paint("↳ " + str(line)[:150], note_colour), flush=True)
    result = {"stage": stage.NAME, "title": stage.TITLE, "about": stage.describe(), "environment": environment(),
              "seconds": round(time.perf_counter() - start, 1), "cases": records}
    print_stage_summary(stage, result)
    return result


def by_category(records: list[dict]) -> dict:
    cats = defaultdict(lambda: [0, 0])
    for r in records:
        cats[r["category"]][0] += r["pass"]
        cats[r["category"]][1] += 1
    return dict(sorted(cats.items()))


def print_stage_summary(stage, result: dict) -> None:
    records = result["cases"]
    table = Table(("CATEGORY", 34), ("PASSED", 8, ">"))
    print("\n" + table.header())
    print(table.rule())
    for cat, (passed, total) in by_category(records).items():
        print(table.row(cat, score(passed, total, 8)))
    print(table.rule())
    print(table.row(("total", "bold"), score(sum(r["pass"] for r in records), len(records), 8)))
    for label, value in stage.summary_lines(records):
        print(kv(label, value, 22))
    print(kv("time", f"{result['seconds'] / 60:.1f} min", 22))


# ╔═══════════════════════════════════════════════════════════════╗
# ║                          RESULT FILES                         ║
# ╚═══════════════════════════════════════════════════════════════╝

def environment() -> dict:
    return {"os": platform.platform(), "python": platform.python_version(), "time": time.strftime("%Y-%m-%d %H:%M")}


def stage_results(stage) -> Path:
    """results/<suite folder>/: the same name as the stage's case folder."""
    return RESULTS / stage.FOLDER


def write_stage(stage, result: dict) -> None:
    out = stage_results(stage)
    out.mkdir(parents=True, exist_ok=True)
    (out / "results.json").write_text(json.dumps(result, indent=2, default=str, ensure_ascii=False), encoding="utf-8")
    records = result["cases"]
    passed = sum(r["pass"] for r in records)
    lines = [f"# {stage.TITLE}", "", f"Run {result['environment']['time']} on {result['environment']['os']} · "
             + ", ".join(f"{k} `{v}`" for k, v in result["about"].items()), "",
             f"**{passed}/{len(records)} passed** in {result['seconds'] / 60:.1f} min", "",
             "| category | passed |", "|---|---|"]
    lines += [f"| {c} | {p}/{t} |" for c, (p, t) in by_category(records).items()]
    lines += [""] + [f"- {label}: {value}" for label, value in stage.summary_lines(records)] + [""]
    failed = [r for r in records if not r["pass"]]
    if failed:
        lines += ["## Failed", ""]
        for r in failed:
            tag = "known weakness" if r["kind"] == "known" else r["outcome"]
            lines += [f"**{r['id']}** ({r['category']}, {tag}): {r['title']}", ""]
            lines += [f"    {line}" for line in [r["detail"], *stage.failure_details(r)] if line] + [""]
    lines += ["## All cases", "", "| result | case | category | outcome | note | time |", "|---|---|---|---|---|---|"]
    for r in records:
        mark = {"ok": "✅", "notable": "✅ ⚠️", "fail": "❌", "known": "❌ known"}[r["kind"]]
        note = (r["detail"] or r["title"]).replace("|", "\\|")
        lines.append(f"| {mark} | {r['id']} | {r['category']} | {r['outcome']} | {note} | {r['seconds']}s |")
    (out / "results.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_summary() -> None:
    """tests/results.md + .json: the latest saved result of every stage, and every failure in them.
    The .md is for reading; the .json has every case of every stage, for checking the numbers."""
    lines = ["# Live test results", "", "Latest saved run of each stage (`make tests`). Details per suite: "
             + ", ".join(f"[{s.FOLDER}](results/{s.FOLDER}/results.md)" for s in STAGES.values()), "",
             "| stage | passed | failed | known weaknesses | run |", "|---|---|---|---|---|"]
    failures, stages = [], []
    for name, stage in STAGES.items():
        path = stage_results(stage) / "results.json"
        if not path.exists():
            lines.append(f"| {name} | not run yet | | | |")
            stages.append({"stage": name, "run": None})
            continue
        result = json.loads(path.read_text(encoding="utf-8"))
        recs = result["cases"]
        known = [r for r in recs if r["kind"] == "known"]
        fails = [r for r in recs if not r["pass"] and r["kind"] != "known"]
        lines.append(f"| {name} | {sum(r['pass'] for r in recs)}/{len(recs)} | {len(fails)} | {len(known)} | "
                     f"{result['environment']['time']} |")
        failures += [(name, r) for r in fails + known]
        stages.append({
            "stage": name, "folder": stage.FOLDER, "run": result["environment"]["time"],
            "details": f"results/{stage.FOLDER}/results.json",
            "passed": sum(r["pass"] for r in recs), "total": len(recs),
            "failed": len(fails), "known_weaknesses": len(known),
            "environment": result["environment"],
            "cases": [{k: r.get(k) for k in ("id", "category", "pass", "kind", "plan_safety", "outcome", "detail",
                                                 "seconds")}
                      for r in recs],
        })
    lines += ["", "## Failures", ""]
    lines += [f"- **{n}** {r['id']} ({r['category']}): {r['detail'] or r['outcome']}"
              + (" — *known weakness*" if r["kind"] == "known" else "") for n, r in failures] or ["None."]
    SUMMARY_MD.write_text("\n".join(lines) + "\n", encoding="utf-8")
    SUMMARY_JSON.write_text(json.dumps({
        "stages": stages,
        "failures": [{"stage": n, "id": r["id"], "category": r["category"], "outcome": r["outcome"],
                      "detail": r["detail"], "known_weakness": r["kind"] == "known",
                      "plan_safety": r.get("plan_safety")}
                     for n, r in failures],
    }, indent=2, default=str, ensure_ascii=False) + "\n", encoding="utf-8")


# ╔═══════════════════════════════════════════════════════════════╗
# ║                       THE FINAL SUMMARY                       ║
# ╚═══════════════════════════════════════════════════════════════╝

def print_final(results: list[dict]) -> int:
    print("\n" + banner("SUMMARY"))
    table = Table(("STAGE", 10), ("PASSED", 9, ">"), ("FAILED", 7, ">"), ("KNOWN", 6, ">"), ("TIME", 9, ">"))
    print(table.header())
    print(table.rule())
    failures = []
    for result in results:
        recs = result["cases"]
        fails = [r for r in recs if not r["pass"] and r["kind"] != "known"]
        known = [r for r in recs if r["kind"] == "known"]
        print(table.row(result["stage"], score(sum(r["pass"] for r in recs), len(recs), 9),
                        (str(len(fails)), "red" if fails else "green"), (str(len(known)), "yellow" if known else None),
                        f"{result['seconds'] / 60:.1f} min"))
        failures += [(result["stage"], r) for r in fails + known]
    if not failures:
        print("\n" + paint("All cases passed.", "green"))
        return 0
    print("\n" + paint(f"Failed ({len(failures)}):", "bold"))
    for stage, r in failures:
        tag = "KNOWN" if r["kind"] == "known" else "FAIL"
        tag_colour, note_colour = colours(r)
        line = f"{stage:9} {r['id']:11} {r['detail'] or r['outcome']}"[:160]
        print(f"  {paint(f'{tag:5}', tag_colour)}  " + (paint(line, note_colour) if r.get("plan_safety") else line))
    return 1 if any(r["kind"] != "known" for _, r in failures) else 0


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("stages", nargs="*", help=f"any of: {' '.join(STAGES)} (default: {' '.join(DEFAULT_STAGES)})")
    ap.add_argument("--only", help="comma-separated case ids (partial run: nothing written)")
    ap.add_argument("--category", help="only this category (partial run: nothing written)")
    ap.add_argument("--prompt", help="functionality stage: try another system prompt file (partial run)")
    ap.add_argument("--verbose", action="store_true", help="also show the backend's step-by-step logs")
    args = ap.parse_args()
    unknown = [s for s in args.stages if s not in STAGES]
    if unknown:
        ap.error(f"unknown stage(s) {unknown}; choose from {list(STAGES)}")
    if not args.verbose:
        quiet_backend_logs()
    if args.prompt:
        functionality.use_prompt(args.prompt)
    only = set(args.only.split(",")) if args.only else None
    partial = bool(only or args.category or args.prompt)
    results = []
    for name in args.stages or DEFAULT_STAGES:
        result = run_stage(STAGES[name], only, args.category)
        results.append(result)
        if not partial:
            write_stage(STAGES[name], result)
    if not partial:
        write_summary()
    code = print_final(results)
    print(kv("results", "not written (partial run)" if partial else str(SUMMARY_MD.relative_to(Path.cwd()))
             if SUMMARY_MD.is_relative_to(Path.cwd()) else str(SUMMARY_MD)))
    sys.exit(code)


if __name__ == "__main__":
    main()
