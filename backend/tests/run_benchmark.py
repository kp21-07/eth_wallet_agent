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

# Grounding against app components if available
try:
    from app.registry import render_prompt_section, output_json_schema
    from app.privacy import Redactor
    from app.config import Config
    _APP_AVAILABLE = True
except ImportError:
    _APP_AVAILABLE = False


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
            print("  [WARN] {{FUNCTION_REGISTRY}} found in prompt but app.registry not imported", file=sys.stderr)

    return text


def load_test_cases(cases_path: str) -> List[Dict[str, Any]]:
    resolved_path = resolve_path(cases_path)
    if not os.path.exists(resolved_path):
        raise FileNotFoundError(f"Test cases file not found at: {resolved_path}")
    with open(resolved_path, "r", encoding="utf-8") as f:
        return json.load(f)


def warm_up_model(url: str, model_name: str, system_prompt: str) -> None:
    payload = {
        "model": model_name,
        "stream": False,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": "ping"}
        ],
        "options": {"num_predict": 1}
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
    timeout: int = 300
) -> Tuple[Optional[str], float]:
    payload: Dict[str, Any] = {
        "model": model_name,
        "stream": False,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt}
        ],
        "format": schema if schema else "json",
        "options": {
            "temperature": 0.0,
        }
    }
    t0 = time.time()
    try:
        resp = requests.post(url, json=payload, timeout=timeout)
        elapsed = time.time() - t0
        resp.raise_for_status()
        data = resp.json()
        content = data.get("message", {}).get("content", "")
        return content, elapsed
    except Exception as e:
        elapsed = time.time() - t0
        print(f"  [ERROR] Model query failed: {e}", file=sys.stderr)
        return None, elapsed


def main():
    parser = argparse.ArgumentParser(description="System Prompt Benchmark Suite for Ethereum Wallet Agent")
    parser.add_argument("--model", type=str, default="gemma4:e4b", help="Ollama model name")
    parser.add_argument("--prompt", type=str, default="sysprompts/main.txt", help="Path to system prompt file")
    parser.add_argument("--cases", type=str, default="tests/test_cases.json", help="Path to test cases file")
    parser.add_argument("--url", type=str, default="http://localhost:11434/api/chat", help="Ollama chat API endpoint")
    parser.add_argument("--category", type=str, default=None, help="Filter tests by category")
    parser.add_argument("--test-id", type=str, default=None, help="Run a specific test case by ID")
    parser.add_argument("--limit", type=int, default=None, help="Limit number of test cases to run")
    parser.add_argument("--mock", action="store_true", help="Run in mock mode using expected plans (dry run)")
    parser.add_argument("--redact", action="store_true", help="Run with Redactor placeholder substitution (privacy pipeline)")
    parser.add_argument("--schema", action="store_true", help="Constrain output using app.registry JSON schema")
    parser.add_argument("--warmup", action="store_true", help="Warm up the model before running benchmark")
    parser.add_argument("--out", type=str, default=os.path.join(CURRENT_DIR, "benchmark_results.json"), help="Output results file")
    parser.add_argument("--verbose", "-v", action="store_true", help="Print detailed outputs and failures")
    parser.add_argument("--timeout", type=int, default=300, help="Per-request timeout in seconds")

    args = parser.parse_args()

    # Determine prompt path fallback: check app/sysprompts/main.txt if default sysprompts/main.txt not found directly
    prompt_file = args.prompt
    if not os.path.isabs(prompt_file):
        app_prompt = os.path.join(BACKEND_DIR, "app", "sysprompts", "main.txt")
        root_prompt = os.path.join(BACKEND_DIR, "sysprompts", "main.txt")
        if os.path.exists(app_prompt):
            prompt_file = app_prompt
        elif os.path.exists(root_prompt):
            prompt_file = root_prompt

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

    print("=" * 70)
    print(" ETHEREUM WALLET AGENT — SYSTEM PROMPT BENCHMARK")
    print("=" * 70)
    print(f"System Prompt : {os.path.relpath(prompt_file, BACKEND_DIR)} ({len(system_prompt)} chars)")
    print(f"Model         : {args.model if not args.mock else 'MOCK (dry-run)'}")
    print(f"Mode          : {'Mock Dry-Run' if args.mock else 'Live LLM'}" + (" [Redacted Pipeline]" if args.redact else "") + (" [Constrained Schema]" if output_schema else ""))
    print(f"Total Tests   : {len(filtered)} (out of {len(all_cases)} available)")
    print(f"Endpoint      : {args.url if not args.mock else 'N/A'}")
    print("=" * 70 + "\n")

    if not args.mock and args.warmup:
        print(f"Warming up model {args.model} ... ", end="", flush=True)
        t_w0 = time.time()
        warm_up_model(args.url, args.model, system_prompt)
        print(f"Done ({time.time() - t_w0:.2f}s)\n")

    results = []
    category_stats = {}

    for idx, tc in enumerate(filtered, 1):
        cid = tc["id"]
        cname = tc["name"]
        cat = tc.get("category", "uncategorized")
        prompt = tc["prompt"]

        if cat not in category_stats:
            category_stats[cat] = {"total": 0, "passed": 0, "latencies": []}
        category_stats[cat]["total"] += 1

        print(f"[{idx:02d}/{len(filtered):02d}] {cid}: {cname} ... ", end="", flush=True)

        redactor_inst = None
        eval_prompt = prompt
        if args.redact and _APP_AVAILABLE:
            redactor_inst = Redactor()
            eval_prompt = redactor_inst.redact(prompt)

        if args.mock:
            # Generate mock output from expected plan
            if tc.get("expected_type") == "clarification":
                raw_output = json.dumps(tc.get("expected_plan", {
                    "0": {"fn_index": 10, "fn_name": "request_clarification", "arg_0": "Mock clarification question"}
                }))
            else:
                plan = tc.get("expected_plan", {})
                if redactor_inst is not None:
                    # In redacted pipeline mode, simulate model outputting placeholders
                    plan_str = json.dumps(plan)
                    for ph, entry in redactor_inst.entries.items():
                        plan_str = re.sub(re.escape(entry.value), ph, plan_str, flags=re.I)
                    raw_output = plan_str
                else:
                    raw_output = json.dumps(plan)
            latency = 0.001
        else:
            raw_output, latency = query_model(
                args.url,
                args.model,
                system_prompt,
                eval_prompt,
                schema=output_schema,
                timeout=args.timeout
            )

        category_stats[cat]["latencies"].append(latency)

        if raw_output is None:
            print(f"[FAIL: TIMEOUT/ERROR] ({latency:.2f}s)")
            results.append({
                "test_case": tc,
                "passed": False,
                "latency": latency,
                "raw_output": None,
                "detail": {
                    "errors": ["Model failed to respond or request timed out"]
                }
            })
            continue

        detail = evaluate_output(raw_output, tc, redactor=redactor_inst)

        if detail.passed:
            category_stats[cat]["passed"] += 1
            print(f"[PASS] ({latency:.2f}s)")
        else:
            print(f"[FAIL] ({latency:.2f}s)")

        if args.verbose or not detail.passed:
            if not detail.passed:
                for err in detail.errors:
                    print(f"    - Error: {err}")
                if args.verbose:
                    print(f"    - Raw Output : {raw_output}")
                    print(f"    - Expected   : {json.dumps(tc.get('expected_plan'))}")

        results.append({
            "test_case": tc,
            "passed": detail.passed,
            "latency": latency,
            "raw_output": raw_output,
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

    print("\n" + "=" * 70)
    print(" BENCHMARK SUMMARY")
    print("=" * 70)
    print(f"Total Tests Run       : {len(results)}")
    print(f"Overall Passed        : {total_passed}/{len(results)} ({pass_rate:.1f}%)")
    print(f"Valid JSON Rate       : {valid_json_count}/{len(results)} ({(valid_json_count/len(results))*100:.1f}%)")
    print(f"Schema Valid Rate     : {schema_valid_count}/{len(results)} ({(schema_valid_count/len(results))*100:.1f}%)")
    print(f"Strings-Only Rate     : {strings_only_count}/{len(results)} ({(strings_only_count/len(results))*100:.1f}%)")
    print(f"Semantic Match Rate   : {semantic_match_count}/{len(results)} ({(semantic_match_count/len(results))*100:.1f}%)")
    print(f"Average Latency       : {avg_latency:.2f}s")
    print("-" * 70)
    print(f"{'Category':<35} {'Passed':<12} {'Rate':<10} {'Avg Latency'}")
    print("-" * 70)
    for cat, stats in sorted(category_stats.items()):
        c_rate = (stats["passed"] / stats["total"]) * 100 if stats["total"] else 0
        c_lat = sum(stats["latencies"]) / len(stats["latencies"]) if stats["latencies"] else 0
        print(f"{cat:<35} {stats['passed']}/{stats['total']:<10} {c_rate:>5.1f}%     {c_lat:.2f}s")
    print("=" * 70 + "\n")

    report = {
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "model": args.model if not args.mock else "mock",
        "system_prompt": os.path.relpath(prompt_file, BACKEND_DIR),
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

    try:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=2)
        print(f"Detailed benchmark report saved to: {args.out}\n")
    except Exception as e:
        print(f"Failed to write report file: {e}", file=sys.stderr)


if __name__ == "__main__":
    main()
