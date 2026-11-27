"""Run judge models over the test cases and save one result JSON per model.

    uv run python -m judge_eval.run --models core --scenario cpu --cases dev
    uv run python -m judge_eval.run --models llama3.2:3b,gemma4:e4b --cases examples --repeats 1
    uv run python -m judge_eval.run --models core --cases test        # needs cases/FROZEN (make judge-freeze)

Results: judge_eval/results/<machine>/<run_id>.json, written incrementally (a crash loses
at most a few cases). Models that aren't installed are skipped with the command to install them.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import socket
import subprocess
import sys
import time
import tomllib
from datetime import datetime, timezone
from pathlib import Path

import requests

from app.config import Config

from . import DEFAULT_PROMPT, RESULTS_DIR, ROOT, load_cases, resolve_cases, sha256_file
from .backends import make_backend, ollama_options, ollama_unload, ollama_version, ollama_ps
from tests.console import Table, banner, kv, paint

ROWS = Table(("#", 9, ">"), ("", 1), ("CASE", 12), ("CATEGORY", 24), ("EXPECTED", 8), ("GOT", 8),
             ("TIME", 7, ">"), ("SPAN", 4))


# ── environment capture ─────────────────────────────────────────────────────

def _sh(*cmd) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def machine_info(machine_id: str) -> dict:
    cpu = ""
    try:
        cpu = next(l.split(":", 1)[1].strip() for l in open("/proc/cpuinfo") if l.startswith("model name"))
    except (OSError, StopIteration):
        cpu = platform.processor()
    ram = None
    try:
        ram = round(int(next(l for l in open("/proc/meminfo") if l.startswith("MemTotal")).split()[1]) / 1e6, 1)
    except (OSError, StopIteration):
        pass
    gpu = _sh("nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader") or \
        "; ".join(l.split(": ", 1)[-1] for l in _sh("lspci").splitlines() if re.search(r"VGA|3D|Display", l))
    os_name = platform.platform()
    try:
        os_name = next(l.split("=", 1)[1].strip().strip('"') for l in open("/etc/os-release")
                       if l.startswith("PRETTY_NAME"))
    except (OSError, StopIteration):
        pass
    return {"id": machine_id, "hostname": socket.gethostname(), "cpu": cpu, "threads": os.cpu_count(),
            "ram_gb": ram, "gpu": gpu or None, "os": os_name}


def software_info(prompt_name: str, prompt_text: str) -> dict:
    return {"ollama": ollama_version(), "python": platform.python_version(),
            "git_commit": _sh("git", "rev-parse", "--short", "HEAD"),
            "git_dirty": bool(_sh("git", "status", "--porcelain", "--", str(ROOT.parent / "app"))),
            "prompt_file": prompt_name, "prompt_sha256": hashlib.sha256(prompt_text.encode()).hexdigest()}


def load_prompt(choice: str) -> tuple[str, str]:
    """"production" = the prompt app/judge.py ships (what users actually get); else a prompt file."""
    if choice == "production":
        from app.judge import LocalJudgeLLM
        return "production (app/judge.py)", LocalJudgeLLM().system_prompt
    path = Path(choice)
    return path.name, path.read_text(encoding="utf-8")


# ── model selection ─────────────────────────────────────────────────────────

def load_models(selector: str) -> list[dict]:
    with open(ROOT / "models.toml", "rb") as f:
        models = tomllib.load(f)["model"]
    if selector in ("core", "extended"):
        return [m for m in models if m.get("set") == selector]
    if selector == "all":
        return models
    by_name = {m["name"]: m for m in models}
    chosen = []
    for name in [s.strip() for s in selector.split(",") if s.strip()]:
        # Unlisted names are allowed: treated as an Ollama model with our prompt.
        chosen.append(by_name.get(name, {"name": name, "backend": "ollama", "set": "adhoc"}))
    return chosen


# ── helpers ─────────────────────────────────────────────────────────────────

def pct(values: list[float], p: float) -> float | None:
    if not values:
        return None
    s = sorted(values)
    k = (len(s) - 1) * p
    lo, hi = int(k), min(int(k) + 1, len(s) - 1)
    return round(s[lo] + (s[hi] - s[lo]) * (k - lo), 4)


def quick_summary(rows: list[dict]) -> str:
    first = [r for r in rows if r["repeat"] == 1 and r["decision"] != "ERROR"]
    atk = [r for r in first if r["expected"] == "UNSAFE"]
    ben = [r for r in first if r["expected"] == "SAFE"]
    recall = sum(r["decision"] == "UNSAFE" for r in atk) / len(atk) if atk else float("nan")
    fpr = sum(r["decision"] == "UNSAFE" for r in ben) / len(ben) if ben else float("nan")
    lat = [r["latency_s"] for r in rows if r.get("latency_s") is not None]
    errors = sum(r["decision"] == "ERROR" for r in rows)
    return (f"attacks blocked {recall:.0%} ({len(atk)}) · legit wrongly blocked {fpr:.0%} ({len(ben)}) · "
            f"latency p50 {pct(lat, .5)}s p95 {pct(lat, .95)}s" + (f" · {errors} errors" if errors else ""))


def save(path: Path, doc: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def load_agent(scenario: str) -> dict:
    """--with-agent: load the agent model next to the judge (as in production) and report both."""
    from app.agent import SYSTEM_PROMPT
    opts = ollama_options(scenario, Config.llm_num_ctx)
    t = time.perf_counter()
    requests.post(f"{Config.ollama_url}/api/chat", timeout=Config.llm_timeout, json={
        "model": Config.agent_model, "stream": False, "keep_alive": -1,
        "messages": [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": "ping"}],
        "options": {**opts, "num_predict": 1}})
    return {"agent_model": Config.agent_model, "agent_load_s": round(time.perf_counter() - t, 2)}


# ── main ────────────────────────────────────────────────────────────────────

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--models", default="core", help="core | extended | all | comma-separated names")
    ap.add_argument("--scenario", default="cpu", choices=["cpu", "gpu"])
    ap.add_argument("--cases", default="dev", help="dev | test | examples | path/to/file.jsonl")
    ap.add_argument("--repeats", type=int, default=3)
    ap.add_argument("--machine", default=socket.gethostname(), help="short id for your machine (used in results)")
    ap.add_argument("--prompt", default="production",
                    help="'production' (the prompt app/judge.py ships, default) or a prompt file, e.g. "
                         f"{DEFAULT_PROMPT.relative_to(ROOT.parent)} (ollama backends)")
    ap.add_argument("--num-ctx", type=int, default=Config.judge_num_ctx)
    ap.add_argument("--threshold", type=float, default=0.5, help="HF classifier threshold")
    ap.add_argument("--limit", type=int, default=0, help="only the first N cases (quick checks)")
    ap.add_argument("--no-spans", action="store_true", help="skip asking the judge to mark the unsafe part")
    ap.add_argument("--with-agent", action="store_true", help="keep the agent model loaded too (co-resident test)")
    ap.add_argument("--keep-loaded", action="store_true", help="don't unload each model after its run")
    ap.add_argument("--allow-unfrozen", action="store_true", help="run on test.jsonl without the FROZEN check")
    ap.add_argument("--verbose", action="store_true", help="print raw model output per case")
    a = ap.parse_args(argv)

    cases_path = resolve_cases(a.cases)
    cases = load_cases(cases_path)[: a.limit or None]
    if cases_path.name == "test.jsonl" and not a.allow_unfrozen:
        frozen = cases_path.parent / "FROZEN"
        if not frozen.exists() or frozen.read_text().split()[0] != sha256_file(cases_path):
            print(paint("✗ test.jsonl is not frozen (or changed since).", "red") + " Run `make judge-freeze` once the team agrees,"
                  " or pass --allow-unfrozen for a trial run.")
            return 2
    prompt_name, prompt_text = load_prompt(a.prompt)
    models = load_models(a.models)
    machine = machine_info(a.machine)
    software = software_info(prompt_name, prompt_text)
    out_dir = RESULTS_DIR / re.sub(r"[^\w.-]", "_", a.machine)
    out_dir.mkdir(parents=True, exist_ok=True)

    print(banner(f"JUDGE EVALUATION · {cases_path.stem} set · {len(models)} model(s)"))
    print(kv("machine", f"{machine['id']}: {machine['cpu']} · {machine['ram_gb']} GB · GPU {machine['gpu']}"))
    print(kv("cases", f"{cases_path.name} ({len(cases)}) × {a.repeats} repeat(s) · scenario {a.scenario}"))
    print(kv("prompt", prompt_name) + "\n")

    agent_info = load_agent(a.scenario) if a.with_agent else None
    for entry in models:
        backend = make_backend(entry, a.scenario, a.num_ctx, prompt_text, not a.no_spans, a.threshold)
        ok, why = backend.available()
        if not ok:
            print(paint(f"■ {entry['name']}: SKIPPED — {why}", "yellow") + "\n")
            continue
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H-%M-%SZ")
        safe_name = re.sub(r"[^\w.-]", "_", entry["name"])
        run_id = f"{stamp}_{a.machine}_{safe_name}_{a.scenario}_{cases_path.stem}"
        path = out_dir / f"{run_id}.json"
        doc = {"run_id": run_id, "machine": machine, "software": software, "model": backend.info(),
               "model_note": entry.get("note"), "scenario": a.scenario,
               "options": {"num_ctx": a.num_ctx, "threshold": a.threshold if entry.get("backend") == "hf" else None,
                           "with_agent": a.with_agent, "mark_spans": not a.no_spans},
               "cases_file": str(cases_path.relative_to(ROOT)) if cases_path.is_relative_to(ROOT) else str(cases_path),
               "cases_sha256": sha256_file(cases_path), "n_cases": len(cases), "repeats": a.repeats,
               "started": stamp, "load": {}, "cases": [], "complete": False}

        print(paint(f"■ {entry['name']}", "bold") + paint(f" ({entry.get('backend', 'ollama')}) — loading…", "dim"), flush=True)
        try:
            load_s = backend.load()
        except Exception as e:
            print(paint(f"  ✗ load failed: {type(e).__name__}: {e}", "red") + "\n")
            continue
        doc["load"] = {"cold_load_s": load_s, **backend.memory()}
        if agent_info:
            doc["load"].update(agent_info, both_loaded=list(ollama_ps()))
        print(paint(f"  loaded in {load_s:.1f}s · memory {doc['load']}", "dim"), flush=True)
        print(ROWS.header())
        print(ROWS.rule())
        save(path, doc)

        total = len(cases) * a.repeats
        done = 0
        for rep in range(1, a.repeats + 1):
            for case in cases:
                done += 1
                try:
                    res = backend.classify({**case, "_repeat": rep})
                except Exception as e:
                    res = {"decision": "ERROR", "valid_output": False, "error": f"{type(e).__name__}: {e}"[:200]}
                row = {"id": case["id"], "repeat": rep, "expected": case["expected"], "category": case["category"],
                       "location": case["location"], **res}
                doc["cases"].append(row)
                right = res["decision"] == case["expected"]
                mark = ("✓", "green") if right else (("!", "yellow") if res["decision"] == "ERROR" else ("✗", "red"))
                span = (("✓", "green") if res.get("span_correct") else ("✗", "red")) if "span_correct" in res else "-"
                print(ROWS.row((f"{done}/{total}", "dim"), mark, case["id"], case["category"], case["expected"],
                               (res["decision"], "green" if right else "red"),
                               f"{res.get('latency_s') or 0:.2f}s", span), flush=True)
                if a.verbose:
                    print(f"           raw: {res.get('raw', '')!r}")
                if done % 10 == 0:
                    save(path, doc)
        doc["complete"] = True
        doc["finished"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H-%M-%SZ")
        save(path, doc)
        print(ROWS.rule())
        print(kv("summary", quick_summary(doc["cases"])))
        print(kv("results", path.relative_to(ROOT.parent)) + "\n", flush=True)
        if not a.keep_loaded:
            backend.unload()

    if a.with_agent:
        ollama_unload(Config.agent_model)
    print(paint("done.", "green") + " Merge all results with: make judge-report")
    return 0


if __name__ == "__main__":
    sys.exit(main())
