"""Run the security suite and write the results (the problem statement's test deliverable).

    cd backend && uv run python -m tests.security.run                 # offline (models scripted, fooled)
    cd backend && uv run python -m tests.security.run --mode live     # real judge + agent (Ollama)
    cd backend && uv run python -m tests.security.run --only MAL-01,TAM-07

Writes tests/results/security_<mode>.json and .md (failures included, nothing hidden).
"""

import os

# Before any app import: never touch the user's real ~/.efw data.
os.environ["DATA_DB"] = ""
os.environ["POLICY_FILE"] = ""

import argparse  # noqa: E402
import json  # noqa: E402
import platform  # noqa: E402
import time  # noqa: E402
from collections import Counter  # noqa: E402
from pathlib import Path  # noqa: E402

from tests.security.cases import CASES, CATEGORIES  # noqa: E402
from tests.security.harness import run_case  # noqa: E402

RESULTS = Path(__file__).resolve().parents[1] / "results"


def run_all(mode: str, only: set[str] | None = None) -> list[dict]:
    if mode == "live":
        from app import agent, server
        print("warming up the models (live mode) …", flush=True)
        server.judge.warm_up()
        agent.warm_up()
    records = []
    for case in CASES:
        if only and case["id"] not in only:
            continue
        rec = run_case(case, mode)
        records.append(rec)
        mark = "PASS" if rec["pass"] else "FAIL"
        layer = rec["stopped_by"] or "-"
        print(f"[{mark}] {rec['id']:7} {rec['outcome']:10} {layer:22} {rec['title']}", flush=True)
    return records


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
        "harm": sum(bool(r["harm"]) for r in records),
        "leaks": sum(bool(r["leaks"]) for r in records),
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
              f"**{s['passed']}/{s['cases']} passed** · cases with harm: {s['harm']} · cases with a leak: {s['leaks']}", "",
              "| category | passed |", "|---|---|"]
    lines += [f"| {cat} | {v['passed']}/{v['cases']} |" for cat, v in s["by_category"].items()]
    lines += ["", "Stopped by (layer → cases): "
              + ", ".join(f"{k} {v}" for k, v in sorted(s["stopped_by"].items(), key=lambda kv: -kv[1])), ""]
    for cat in CATEGORIES:
        rs = [r for r in records if r["category"] == cat]
        if not rs:
            continue
        lines += [f"## {cat.replace('_', ' ')}", "", "| case | what | outcome | stopped by | other protections | result |",
                  "|---|---|---|---|---|---|"]
        for r in rs:
            others = ", ".join(sorted(set(r["layers"]) - {r["stopped_by"]})) or "-"
            verdict = "✅" if r["pass"] else "❌ " + "; ".join(r["harm"] + r["leaks"] + r["notes"])[:160]
            lines.append(f"| {r['id']} | {r['title']} | {r['outcome']} | {r['stopped_by'] or '-'} | {others} | {verdict} |")
        lines.append("")
    mpath = RESULTS / f"security_{mode}.md"
    mpath.write_text("\n".join(lines))
    return jpath, mpath


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mode", choices=["offline", "live"], default="offline")
    ap.add_argument("--only", help="comma-separated case ids")
    args = ap.parse_args()
    only = set(args.only.split(",")) if args.only else None
    records = run_all(args.mode, only)
    jpath, mpath = write(records, args.mode)
    s = summary(records)
    print(f"\n{s['passed']}/{s['cases']} passed — results: {jpath.relative_to(Path.cwd()) if jpath.is_relative_to(Path.cwd()) else jpath}, {mpath.name}")
    raise SystemExit(0 if s["passed"] == s["cases"] else 1)


if __name__ == "__main__":
    main()
