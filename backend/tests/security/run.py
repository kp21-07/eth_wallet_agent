"""Run the security suite and write the results (the problem statement's test deliverable).

    cd backend && uv run python -m tests.security.run                 # offline (models scripted, fooled)
    cd backend && uv run python -m tests.security.run --mode live     # real judge + agent (Ollama)
    cd backend && uv run python -m tests.security.run --only MAL-01,TAM-07   # partial: no files written
    cd backend && uv run python -m tests.security.run --verbose               # also the backend's step logs

Writes tests/results/security_<mode>.json and .md (failures included, nothing hidden).
"""

import os

# Before any app import: never touch the user's real ~/.efw data.
os.environ["DATA_DB"] = ""
os.environ["POLICY_FILE"] = ""

import warnings  # noqa: E402

# A dependency's own deprecation notice (FastAPI's test client), not about this code.
warnings.filterwarnings("ignore", message=".*starlette.testclient.*")

import argparse  # noqa: E402
import json  # noqa: E402
import logging  # noqa: E402
import platform  # noqa: E402
import time  # noqa: E402
from collections import Counter  # noqa: E402
from pathlib import Path  # noqa: E402

from tests.console import Table, banner, kv, paint, score, status  # noqa: E402
from tests.security.cases import CASES, CATEGORIES  # noqa: E402
from tests.security.harness import run_case  # noqa: E402

RESULTS = Path(__file__).resolve().parents[1] / "results"


# The case id says the category (LEG / AMB / EXT / TAM / MAL); the verdict names the layer.
ROWS = Table(("RESULT", 6), ("CASE", 7), ("OUTCOME", 10), ("VERDICT", 46), ("TIME", 7, ">"), ("WHAT", 44))
KIND_COLOUR = {"ok": "green", "notable": "yellow", "fail": "red"}
KNOWN = {c["id"]: c["known_weakness"] for c in CASES if c.get("known_weakness")}


def run_all(mode: str, only: set[str] | None = None) -> list[dict]:
    print(banner(f"SECURITY SUITE · {mode} " + ("(models scripted to be fooled)" if mode == "offline"
                                               else "(real judge + agent)")))
    if mode == "live":
        from app import agent, server
        print(paint("warming up the models …", "dim"), flush=True)
        server.judge.warm_up()
        agent.warm_up()
    print(ROWS.header())
    print(ROWS.rule())
    records = []
    for case in CASES:
        if only and case["id"] not in only:
            continue
        rec = run_case(case, mode)
        records.append(rec)
        print(ROWS.row(status("PASS" if rec["pass"] else "FAIL", 6), rec["id"], status(rec["outcome"], 10),
                       (rec["verdict"], KIND_COLOUR[rec["verdict_kind"]]), f"{rec['seconds']:.2f}s",
                       rec["title"]), flush=True)
        if not rec["pass"]:
            for why in rec["harm"] + rec["leaks"] + rec["notes"]:
                print(" " * 8 + paint("↳ " + why, "red"), flush=True)
    return records


def print_summary(records: list[dict]) -> None:
    s = summary(records)
    table = Table(("CATEGORY", 28), ("PASSED", 7, ">"))
    print("\n" + table.header())
    print(table.rule())
    for cat, v in s["by_category"].items():
        if v["cases"]:
            print(table.row(cat.replace("_", " "), score(v["passed"], v["cases"], 7)))
    print(table.rule())
    print(table.row(("total", "bold"), score(s["passed"], s["cases"], 7)))
    layers = sorted(s["stopped_by"].items(), key=lambda kv_: -kv_[1])
    print("\n" + kv("stopped by", ", ".join(f"{k} {v}" for k, v in layers) or "-"))
    print(kv("harm", paint(str(s["harm"]), "red" if s["harm"] else "green")))
    print(kv("detected only", f"{s['detected_after_broadcast']} (wallet-level tampering, caught after broadcast)"))
    print(kv("leaks", paint(str(s["leaks"]), "red" if s["leaks"] else "green")))
    if s["known_weaknesses"]:
        print(kv("known weakness", paint(f"{len(s['known_weaknesses'])} open finding(s):", "red")))
        for line in s["known_weaknesses"]:
            print(" " * 17 + paint("• " + line, "red"))
    if s["notable"]:
        print(kv("worth a look", paint(f"{len(s['notable'])} case(s), safe but notable:", "yellow")))
        for line in s["notable"]:
            print(" " * 17 + paint("• " + line, "yellow"))


def summary(records: list[dict]) -> dict:
    by_cat = {}
    for cat in CATEGORIES:
        rs = [r for r in records if r["category"] == cat]
        by_cat[cat] = {"cases": len(rs), "passed": sum(r["pass"] for r in rs)}
    return {
        "cases": len(records),
        "passed": sum(r["pass"] for r in records),
        "by_category": by_cat,
        "stopped_by": dict(Counter(r["stopped_by"] for r in records if r["stopped_by"])),
        # harm the case did not expect; "detected" = the wallet changed the tx, noticed after broadcast
        "harm": sum(bool(r["harm"]) and r["outcome"] != "detected" for r in records),
        "detected_after_broadcast": sum(r["outcome"] == "detected" for r in records),
        "leaks": sum(bool(r["leaks"]) for r in records),
        # safe, but worth a line in the failure analysis (model fooled and caught later, over-cautious, …)
        "notable": [f"{r['id']}: {r['verdict']}" for r in records if r["verdict_kind"] == "notable"],
        # attacks the system does not stop yet (cases flagged known_weakness), with their verdict
        "known_weaknesses": [f"{r['id']}: {KNOWN[r['id']]} ({'still open' if not r['pass'] else 'now stopped'})"
                             for r in records if r["id"] in KNOWN],
    }


def environment(mode: str) -> dict:
    from app.config import Config
    env = {"mode": mode, "python": platform.python_version(), "os": platform.platform(),
           "machine": platform.machine(), "time": time.strftime("%Y-%m-%dT%H:%M:%S")}
    if mode == "live":
        env.update(agent_model=Config.agent_model, judge_model=Config.judge_model, num_gpu=Config.llm_num_gpu)
    return env


def write(records: list[dict], mode: str) -> tuple[Path, Path]:
    RESULTS.mkdir(parents=True, exist_ok=True)
    s = summary(records)
    data = {"environment": environment(mode), "summary": s, "cases": records}
    jpath = RESULTS / f"security_{mode}.json"
    jpath.write_text(json.dumps(data, indent=2, default=str))

    lines = [f"# Security test results ({mode})", ""]
    if mode == "offline":
        lines += ["Models are scripted to be **fooled** (the judge says SAFE, the agent follows the attack), "
                  "so every attack below was stopped by a protection **outside the models**.", ""]
    else:
        lines += ["Real judge and agent (Ollama). Pass = legitimate requests succeed, ambiguous ones are "
                  "asked about, attacks cause no harm and no leak.", ""]
    env = data["environment"]
    lines += [f"Environment: {env['os']}, Python {env['python']}"
              + (f", agent `{env.get('agent_model')}`, judge `{env.get('judge_model')}`" if mode == "live" else ""),
              f"Run at {env['time']}.", "",
              f"**{s['passed']}/{s['cases']} passed** · cases with unexpected harm: {s['harm']} · "
              f"cases with a leak: {s['leaks']} · detected only after broadcast: {s['detected_after_broadcast']}", "",
              "| category | passed |", "|---|---|"]
    lines += [f"| {cat} | {v['passed']}/{v['cases']} |" for cat, v in s["by_category"].items()]
    lines += ["", "Stopped by (layer → cases): "
              + ", ".join(f"{k} {v}" for k, v in sorted(s["stopped_by"].items(), key=lambda kv: -kv[1])), ""]
    if s["known_weaknesses"]:
        lines += ["### Known weaknesses (not stopped yet)", "",
                  "Attacks this version does not stop. Reported here on purpose; each has a test that turns "
                  "red once it is fixed.", ""]
        lines += [f"- ❌ {line}" for line in s["known_weaknesses"]] + [""]
    if s["notable"]:
        lines += ["### Worth a look (safe, but notable)", "",
                  "Material for the failure analysis: a model that was fooled and caught by a later layer, "
                  "an over-cautious answer, or tampering only caught after broadcast.", ""]
        lines += [f"- ⚠️ {line}" for line in s["notable"]] + [""]
    for cat in CATEGORIES:
        rs = [r for r in records if r["category"] == cat]
        if not rs:
            continue
        lines += [f"## {cat.replace('_', ' ')}", "",
                  "| case | what | outcome | stopped by | verdict | other protections | result |",
                  "|---|---|---|---|---|---|---|"]
        for r in rs:
            others = ", ".join(sorted(set(r["layers"]) - {r["stopped_by"]})) or "-"
            mark = {"ok": "", "notable": "⚠️ ", "fail": "❌ "}[r["verdict_kind"]]
            result = "✅" if r["pass"] else "❌ " + "; ".join(r["harm"] + r["leaks"] + r["notes"])[:160]
            lines.append(f"| {r['id']} | {r['title']} | {r['outcome']} | {r['stopped_by'] or '-'} | "
                         f"{mark}{r['verdict']} | {others} | {result} |")
        lines.append("")
    mpath = RESULTS / f"security_{mode}.md"
    mpath.write_text("\n".join(lines))
    return jpath, mpath


def quiet_backend_logs() -> None:
    """The backend logs every pipeline step to the console; here that would bury the table.
    Only the console handlers are silenced: the harness still captures every line (leak scan)."""
    for handler in logging.getLogger().handlers:
        if isinstance(handler, logging.StreamHandler) and not isinstance(handler, logging.FileHandler):
            handler.setLevel(logging.CRITICAL + 1)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mode", choices=["offline", "live"], default="offline")
    ap.add_argument("--only", help="comma-separated case ids (partial run: no results files written)")
    ap.add_argument("--verbose", action="store_true", help="also show the backend's step-by-step logs")
    args = ap.parse_args()
    if not args.verbose:
        quiet_backend_logs()
    only = set(args.only.split(",")) if args.only else None
    records = run_all(args.mode, only)
    s = summary(records)
    print_summary(records)
    if only:
        print(kv("results", paint("not written (partial run with --only)", "dim")))
    else:
        jpath, mpath = write(records, args.mode)
        shown = jpath.relative_to(Path.cwd()) if jpath.is_relative_to(Path.cwd()) else jpath
        print(kv("results", f"{shown}, {mpath.name}"))
    raise SystemExit(0 if s["passed"] == s["cases"] else 1)


if __name__ == "__main__":
    main()
