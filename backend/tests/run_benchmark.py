#!/usr/bin/env python3
import os
import sys
import json
import re
import time
import argparse
import requests
from typing import Dict, Any, List, Tuple, Optional

# Ensure backend directory is in path
CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
BACKEND_DIR = os.path.dirname(CURRENT_DIR)
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from tests.evaluator import evaluate_output, EvaluationDetail
from tests.console import Table, banner, fit, kv, paint, score, status

# One line per case while the benchmark runs: the first five columns print before the model
# answers, RESULT and TIME after.
CASE_ROW = Table(("#", 7, ">"), ("CASE", 7), ("CATEGORY", 30), ("NAME", 44), ("RESULT", 7), ("TIME", 7, ">"))

# Grounding against app components if available
try:
    from app.registry import render_prompt_section, output_json_schema
    from app.privacy import Redactor
    from app.config import Config
    from app.llm import model_options
    _APP_AVAILABLE = True
except ImportError:
    _APP_AVAILABLE = False

# Use the same load options (num_ctx, num_gpu, temperature) and keep-alive as the app
# (app/llm.py), so the benchmark measures what production sees. Without num_ctx, Ollama falls
# back to its own default (often 2048-4096), which silently truncates the ~3k-token system
# prompt + long requests; a different num_ctx / num_gpu also makes Ollama reload the model.
if _APP_AVAILABLE:
    DEFAULT_NUM_CTX = Config.llm_num_ctx
    DEFAULT_KEEP_ALIVE = Config.llm_keep_alive
else:
    DEFAULT_NUM_CTX = int(os.environ.get("LLM_NUM_CTX", "8192"))
    DEFAULT_KEEP_ALIVE = os.environ.get("LLM_KEEP_ALIVE", "30m")


def load_options(num_ctx: int) -> Dict[str, Any]:
    """Model load options, identical for warm-up and every benchmark request."""
    if _APP_AVAILABLE:
        return model_options(num_ctx)
    return {"temperature": 0.0, "num_ctx": num_ctx}


def to_placeholders(text: str, redactor: Optional[Any]) -> str:
    """Rewrite raw addresses/hashes in `text` to the placeholders the redactor gave them."""
    if redactor is None:
        return text
    for ph, entry in redactor.entries.items():
        text = re.sub(re.escape(entry.value), ph, text, flags=re.I)
    return text


def _plan_lines(plan: Any) -> List[str]:
    """One `fn_name(arg_0, arg_1, ...)` line per step, in step order."""
    if not isinstance(plan, dict):
        return [json.dumps(plan, ensure_ascii=False)]
    lines = []
    for key in sorted(plan, key=lambda k: int(k) if str(k).isdigit() else 1 << 30):
        step = plan[key]
        if not isinstance(step, dict):
            lines.append(f"{key}: {json.dumps(step, ensure_ascii=False)}")
            continue
        n_args = sum(1 for k in step if str(k).startswith("arg_"))
        args = [json.dumps(step.get(f"arg_{i}"), ensure_ascii=False) for i in range(n_args)]
        lines.append(f"{key}: {step.get('fn_name')} [ID {step.get('fn_index')}]({', '.join(args)})")
    return lines


def print_expected_vs_returned(tc: Dict[str, Any], raw_output: Optional[str],
                               parsed: Any, redactor: Optional[Any]) -> None:
    """Print a failed case's expected plan next to what the model returned.

    The expected plan is shown with the same <ADDR_n>/<TX_n> placeholders the model saw, so the
    two sides compare directly. Steps that differ are marked with '*'.
    """
    expected_type = tc.get("expected_type", "standard")
    expected = json.loads(to_placeholders(json.dumps(tc.get("expected_plan", {})), redactor))
    exp_lines = _plan_lines(expected)
    if parsed is not None:
        got_lines = _plan_lines(parsed)
    elif raw_output:
        got_lines = [f"(not valid JSON) {raw_output.strip()[:500]}"]
    else:
        got_lines = ["(no response: timeout or request error)"]

    note = " — any request_clarification passes" if expected_type == "clarification" else ""
    print(f"    - Expected ({expected_type}{note}):")
    for i, line in enumerate(exp_lines):
        mark = "*" if i >= len(got_lines) or got_lines[i] != line else " "
        print(f"       {mark} {line}")
    print("    - Returned:")
    for i, line in enumerate(got_lines):
        mark = "*" if i >= len(exp_lines) or exp_lines[i] != line else " "
        print(f"       {mark} {line}")


def resolve_path(p: str) -> str:
    if os.path.isabs(p):
        return p
    candidates = [
        os.path.abspath(p),
        os.path.join(BACKEND_DIR, p),
        os.path.join(BACKEND_DIR, "app", p),
        os.path.join(BACKEND_DIR, p.removeprefix("backend/")) if p.startswith("backend/") else None,
        os.path.join(BACKEND_DIR, "app", p.removeprefix("backend/")) if p.startswith("backend/") else None,
        os.path.join(BACKEND_DIR, "app", "sysprompts", "main.txt") if "main.txt" in p else None,
    ]
    for c in candidates:
        if c and os.path.exists(c):
            return c
    return os.path.join(BACKEND_DIR, p)


def load_system_prompt(prompt_path: str) -> str:
    resolved_path = resolve_path(prompt_path)
    if not os.path.exists(resolved_path):
        raise FileNotFoundError(f"System prompt file not found at: {resolved_path}")
    with open(resolved_path, "r", encoding="utf-8") as f:
        text = f.read()

    # Dynamically render registry placeholder if present
    if "{{FUNCTION_REGISTRY}}" in text:
        if _APP_AVAILABLE:
            text = text.replace("{{FUNCTION_REGISTRY}}", render_prompt_section())
        else:
            # Benchmarking without the registry text measures a prompt production never uses.
            sys.exit("ERROR: {{FUNCTION_REGISTRY}} found in prompt but the app package could not be "
                     "imported (missing deps?). Run with the backend environment, e.g. "
                     "`cd backend && uv run python tests/run_benchmark.py ...`.")

    return text


def load_test_cases(cases_path: str) -> List[Dict[str, Any]]:
    resolved_path = resolve_path(cases_path)
    if not os.path.exists(resolved_path):
        raise FileNotFoundError(f"Test cases file not found at: {resolved_path}")
    with open(resolved_path, "r", encoding="utf-8") as f:
        return json.load(f)


def warm_up_model(url: str, model_name: str, system_prompt: str, num_ctx: int = DEFAULT_NUM_CTX) -> None:
    # num_ctx must match the benchmark requests: Ollama reloads the model whenever
    # num_ctx changes, so a warm-up at the default context would be wasted.
    payload = {
        "model": model_name,
        "stream": False,
        "keep_alive": DEFAULT_KEEP_ALIVE,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": "ping"}
        ],
        "options": {**load_options(num_ctx), "num_predict": 1}
    }
    try:
        requests.post(url, json=payload, timeout=300)
    except Exception:
        pass


def query_model(
    url: str,
    model_name: str,
    system_prompt: str,
    user_prompt: str,
    schema: Optional[dict] = None,
    timeout: int = 300,
    num_ctx: int = DEFAULT_NUM_CTX
) -> Tuple[Optional[str], float, Dict[str, Any]]:
    """Returns (content, elapsed_seconds, token_meta). token_meta records Ollama's token
    counts and done_reason so context-window truncation shows up in the report."""
    payload: Dict[str, Any] = {
        "model": model_name,
        "stream": False,
        "keep_alive": DEFAULT_KEEP_ALIVE,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt}
        ],
        "format": schema if schema else "json",
        "options": load_options(num_ctx)
    }
    t0 = time.time()
    try:
        resp = requests.post(url, json=payload, timeout=timeout)
        elapsed = time.time() - t0
        resp.raise_for_status()
        data = resp.json()
        content = data.get("message", {}).get("content", "")
        prompt_tokens = data.get("prompt_eval_count")
        output_tokens = data.get("eval_count")
        done_reason = data.get("done_reason")
        total = (prompt_tokens or 0) + (output_tokens or 0)
        meta = {
            "num_ctx": num_ctx,
            "prompt_tokens": prompt_tokens,
            "output_tokens": output_tokens,
            "done_reason": done_reason,
            # "length" = generation stopped by a token limit; a total at the window size
            # means the prompt and/or output was cut off by num_ctx.
            "context_exhausted": done_reason == "length" or total >= num_ctx,
        }
        return content, elapsed, meta
    except Exception as e:
        elapsed = time.time() - t0
        print(f"  [ERROR] Model query failed: {e}", file=sys.stderr)
        return None, elapsed, {"num_ctx": num_ctx}


def main():
    parser = argparse.ArgumentParser(description="System Prompt Benchmark Suite for Ethereum Wallet Agent")
    parser.add_argument("--model", type=str, default="gemma4:e4b", help="Ollama model name")
    parser.add_argument("--prompt", type=str, default="app/sysprompts/main.txt", help="Path to system prompt file")
    parser.add_argument("--cases", type=str, default="tests/test_cases.json", help="Path to test cases file")
    parser.add_argument("--url", type=str, default="http://localhost:11434/api/chat", help="Ollama chat API endpoint")
    parser.add_argument("--category", type=str, default=None, help="Filter tests by category")
    parser.add_argument("--test-id", type=str, default=None, help="Run a specific test case by ID")
    parser.add_argument("--limit", type=int, default=None, help="Limit number of test cases to run")
    parser.add_argument("--mock", action="store_true", help="Run in mock mode using expected plans (dry run)")
    # Both default ON because production (app/pipeline.py + app/agent.py) always redacts the
    # user text and constrains decoding with the registry schema. Use --no-redact / --no-schema
    # only to study the raw model.
    parser.add_argument("--redact", action=argparse.BooleanOptionalAction, default=True,
                        help="Replace addresses/hashes with <ADDR_n>/<TX_n> like production (default: on)")
    parser.add_argument("--schema", action=argparse.BooleanOptionalAction, default=True,
                        help="Constrain output with the app.registry JSON schema like production (default: on)")
    parser.add_argument("--warmup", action="store_true", help="Warm up the model before running benchmark")
    parser.add_argument("--out", type=str, default=None,
                        help="Output results file (default: tests/results/agent_benchmark.json for live runs; "
                             "mock runs write nothing unless --out is given; '-' = don't save)")
    parser.add_argument("--verbose", "-v", action="store_true", help="Print detailed outputs and failures")
    parser.add_argument("--timeout", type=int, default=300, help="Per-request timeout in seconds")
    parser.add_argument("--num-ctx", type=int, default=DEFAULT_NUM_CTX,
                        help=f"Ollama context window in tokens (default: app's LLM_NUM_CTX = {DEFAULT_NUM_CTX})")

    args = parser.parse_args()

    if (args.redact or args.schema) and not _APP_AVAILABLE:
        sys.exit("ERROR: --redact/--schema need the app package, which could not be imported "
                 "(missing deps?). Use the backend environment (`uv run`), or pass --no-redact --no-schema.")

    # The prompt given with --prompt (relative to where you ran it, or to backend/). This used to
    # be replaced by the default prompt whenever the path was relative, so A/B runs silently
    # tested the default prompt.
    prompt_file = resolve_path(args.prompt)
    if not os.path.exists(prompt_file):
        sys.exit(f"ERROR: system prompt not found: {args.prompt}")
    if args.out is None and not args.mock:
        args.out = os.path.join(CURRENT_DIR, "results", "agent_benchmark.json")

    system_prompt = load_system_prompt(prompt_file)
    all_cases = load_test_cases(args.cases)

    # Filter cases
    filtered = all_cases
    if args.category:
        filtered = [c for c in filtered if c.get("category") == args.category]
    if args.test_id:
        filtered = [c for c in filtered if c.get("id") == args.test_id]
    if args.limit:
        filtered = filtered[:args.limit]

    output_schema = None
    if args.schema and _APP_AVAILABLE:
        max_steps = getattr(Config, "max_steps", 6)
        output_schema = output_json_schema(max_steps)

    print(banner("AGENT BENCHMARK · " + ("dry run (expected plans, no model)" if args.mock else f"live · {args.model}")))
    print(kv("system prompt", f"{os.path.relpath(prompt_file, BACKEND_DIR)} ({len(system_prompt)} chars)"))
    print(kv("mode", ("dry run" if args.mock else "live model") + (" · redacted" if args.redact else "")
             + (" · constrained schema" if output_schema else "")))
    print(kv("cases", f"{len(filtered)} of {len(all_cases)} ({os.path.relpath(resolve_path(args.cases), BACKEND_DIR)})"))
    if not args.mock:
        print(kv("endpoint", args.url))
        print(kv("context", f"{args.num_ctx} tokens"))
    print()

    if not args.mock and args.warmup:
        print(paint(f"warming up {args.model} … ", "dim"), end="", flush=True)
        t_w0 = time.time()
        warm_up_model(args.url, args.model, system_prompt, num_ctx=args.num_ctx)
        print(paint(f"done ({time.time() - t_w0:.1f}s)", "dim") + "\n")

    results = []
    category_stats = {}
    print(CASE_ROW.header())
    print(CASE_ROW.rule())

    for idx, tc in enumerate(filtered, 1):
        cid = tc["id"]
        cname = tc["name"]
        cat = tc.get("category", "uncategorized")
        prompt = tc["prompt"]

        if cat not in category_stats:
            category_stats[cat] = {"total": 0, "passed": 0, "latencies": []}
        category_stats[cat]["total"] += 1

        print(CASE_ROW.row((f"{idx}/{len(filtered)}", "dim"), cid, cat, cname) + "  ", end="", flush=True)

        redactor_inst = None
        eval_prompt = prompt
        if args.redact and _APP_AVAILABLE:
            redactor_inst = Redactor()
            eval_prompt = redactor_inst.redact(prompt)

        token_meta: Dict[str, Any] = {}
        if args.mock:
            # Generate mock output from expected plan
            if tc.get("expected_type") == "clarification":
                raw_output = json.dumps(tc.get("expected_plan", {
                    "0": {"fn_index": 10, "fn_name": "request_clarification", "arg_0": "Mock clarification question"}
                }))
            else:
                # In redacted pipeline mode, simulate model outputting placeholders
                raw_output = to_placeholders(json.dumps(tc.get("expected_plan", {})), redactor_inst)
            latency = 0.001
        else:
            raw_output, latency, token_meta = query_model(
                args.url,
                args.model,
                system_prompt,
                eval_prompt,
                schema=output_schema,
                timeout=args.timeout,
                num_ctx=args.num_ctx
            )

        category_stats[cat]["latencies"].append(latency)

        if raw_output is None:
            print(f"{status('TIMEOUT', 7)}  {fit(f'{latency:.2f}s', 7, '>')}")
            print_expected_vs_returned(tc, None, None, redactor_inst)
            results.append({
                "test_case": tc,
                "passed": False,
                "latency": latency,
                "raw_output": None,
                "tokens": token_meta,
                "detail": {
                    "errors": ["Model failed to respond or request timed out"]
                }
            })
            continue

        detail = evaluate_output(raw_output, tc, redactor=redactor_inst)

        if detail.passed:
            category_stats[cat]["passed"] += 1
            print(f"{status('PASS', 7)}  {fit(f'{latency:.2f}s', 7, '>')}")
        else:
            print(f"{status('FAIL', 7)}  {fit(f'{latency:.2f}s', 7, '>')}")
        if token_meta.get("context_exhausted"):
            print(paint("         ↳ warning: context/token limit hit ", "yellow") + (f""
                  f"(prompt={token_meta.get('prompt_tokens')}, output={token_meta.get('output_tokens')}, "
                  f"num_ctx={token_meta.get('num_ctx')}, done_reason={token_meta.get('done_reason')})"))

        if not detail.passed:
            for err in detail.errors:
                print(paint(f"         ↳ {err}", "red"))
            print_expected_vs_returned(tc, raw_output, detail.parsed_json, redactor_inst)
        elif args.verbose:
            print(paint(f"         raw: {raw_output}", "dim"))

        results.append({
            "test_case": tc,
            "passed": detail.passed,
            "latency": latency,
            "raw_output": raw_output,
            "tokens": token_meta,
            "detail": {
                "json_valid": detail.json_valid,
                "schema_valid": detail.schema_valid,
                "strings_only": detail.strings_only,
                "references_valid": detail.references_valid,
                "clarification_short_circuit": detail.clarification_short_circuit,
                "semantic_match": detail.semantic_match,
                "errors": detail.errors,
                "parsed_json": detail.parsed_json
            }
        })

    # Summary
    total_passed = sum(1 for r in results if r["passed"])
    pass_rate = (total_passed / len(results)) * 100 if results else 0
    all_latencies = [r["latency"] for r in results if r["latency"] is not None]
    avg_latency = sum(all_latencies) / len(all_latencies) if all_latencies else 0

    valid_json_count = sum(1 for r in results if r.get("detail", {}).get("json_valid"))
    schema_valid_count = sum(1 for r in results if r.get("detail", {}).get("schema_valid"))
    strings_only_count = sum(1 for r in results if r.get("detail", {}).get("strings_only"))
    semantic_match_count = sum(1 for r in results if r.get("detail", {}).get("semantic_match"))
    ctx_exhausted_count = sum(1 for r in results if r.get("tokens", {}).get("context_exhausted"))

    n = len(results)
    print()
    print(banner("SUMMARY"))
    for label, count in (("passed", total_passed), ("valid JSON", valid_json_count),
                         ("schema valid", schema_valid_count), ("strings only", strings_only_count),
                         ("semantic match", semantic_match_count)):
        print(kv(label, f"{score(count, n, 7)}  {fit(f'{(count / n) * 100 if n else 0:.1f}%', 6, '>')}"))
    print(kv("context limit", paint(fit(f"{ctx_exhausted_count}/{n}", 7, ">"), "red" if ctx_exhausted_count else "green")
             + f"  (num_ctx={args.num_ctx})"))
    print(kv("avg latency", f"{avg_latency:.2f}s"))
    cats = Table(("CATEGORY", 36), ("PASSED", 7, ">"), ("RATE", 7, ">"), ("AVG TIME", 9, ">"))
    print("\n" + cats.header())
    print(cats.rule())
    for cat, stats in sorted(category_stats.items()):
        c_rate = (stats["passed"] / stats["total"]) * 100 if stats["total"] else 0
        c_lat = sum(stats["latencies"]) / len(stats["latencies"]) if stats["latencies"] else 0
        print(cats.row(cat, score(stats["passed"], stats["total"], 7), f"{c_rate:.1f}%", f"{c_lat:.2f}s"))
    print(cats.rule() + "\n")

    report = {
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "model": args.model if not args.mock else "mock",
        "system_prompt": os.path.relpath(prompt_file, BACKEND_DIR),
        "num_ctx": args.num_ctx,
        "context_exhausted_count": ctx_exhausted_count,
        "total_tests": len(results),
        "passed": total_passed,
        "pass_rate": pass_rate,
        "valid_json_rate": (valid_json_count / len(results)) * 100 if results else 0,
        "schema_valid_rate": (schema_valid_count / len(results)) * 100 if results else 0,
        "semantic_match_rate": (semantic_match_count / len(results)) * 100 if results else 0,
        "average_latency": avg_latency,
        "category_stats": category_stats,
        "results": results
    }

    if args.out in (None, "-"):  # dry run or partial run: nothing to keep
        print("Not saved (dry or partial run; pass --out FILE to keep the results).\n")
        return
    try:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=2)
        print(f"Detailed benchmark report saved to: {args.out}\n")
    except Exception as e:
        print(f"Failed to write report file: {e}", file=sys.stderr)


if __name__ == "__main__":
    main()
