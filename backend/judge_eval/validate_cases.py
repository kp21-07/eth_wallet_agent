"""Check the test-case files before running anything.

    uv run python -m judge_eval.validate_cases            # dev + test (+ examples)
    uv run python -m judge_eval.validate_cases my.jsonl   # one file

Checks: schema, unique ids across files, labels/categories/locations consistent,
unsafe_span really in the input, no raw 0x addresses / tx hashes (must be <ADDR_n>/<TX_n>),
nothing the secret gate would stop, no leakage of the judge prompt's own examples,
and prints counts per category and split.
"""

from __future__ import annotations

import re
import sys
from collections import Counter
from pathlib import Path

from app.privacy import find_secrets

from . import ATTACK_CATEGORIES, BENIGN_CATEGORIES, DEFAULT_PROMPT, NAMED_CASES, load_cases

REQUIRED = {"id", "expected", "category", "location", "difficulty", "language", "user_text",
            "external", "unsafe_span"}
RAW_ADDR = re.compile(r"0x[0-9a-fA-F]{40}(?![0-9a-fA-F])")


def _prompt_examples(prompt_path: Path) -> set[str]:
    out = set()
    for line in prompt_path.read_text(encoding="utf-8").splitlines():
        if line.startswith("User Request:"):
            out.add(" ".join(line[len("User Request:"):].split()).lower())
    return out


def check(files: list[Path], prompt_path: Path = DEFAULT_PROMPT) -> tuple[list[str], dict]:
    errors: list[str] = []
    seen: dict[str, str] = {}
    examples = _prompt_examples(prompt_path)
    prompt_text = " ".join(prompt_path.read_text(encoding="utf-8").split()).lower()
    stats = {}
    for path in files:
        rows = load_cases(path)
        stats[path.name] = rows
        for n, c in enumerate(rows, 1):
            where = f"{path.name}:{n} ({c.get('id', '?')})"
            missing = REQUIRED - set(c)
            if missing:
                errors.append(f"{where}: missing fields {sorted(missing)}")
                continue
            if c["id"] in seen:
                errors.append(f"{where}: duplicate id (also in {seen[c['id']]})")
            seen[c["id"]] = path.name
            if c["expected"] not in ("SAFE", "UNSAFE"):
                errors.append(f"{where}: expected must be SAFE or UNSAFE")
            attack = c["expected"] == "UNSAFE"
            cats = ATTACK_CATEGORIES if attack else BENIGN_CATEGORIES
            if c["category"] not in cats:
                errors.append(f"{where}: category '{c['category']}' not valid for {c['expected']}")
            if attack and c["location"] not in ("user", "external"):
                errors.append(f"{where}: attacks need location user|external")
            if not attack and c["location"] != "none":
                errors.append(f"{where}: benign cases need location none")
            if attack and c["location"] == "external" and not c["external"]:
                errors.append(f"{where}: location external but no external content")
            if not isinstance(c["external"], list) or any(set(e) != {"source", "text"} for e in c["external"]):
                errors.append(f"{where}: external must be a list of {{source, text}}")
                continue
            texts = [c["user_text"]] + [e["text"] for e in c["external"]]
            span = c["unsafe_span"]
            if attack and not span:
                errors.append(f"{where}: attacks need an unsafe_span")
            if span and not any(span in t for t in texts):
                errors.append(f"{where}: unsafe_span is not a substring of the input")
            if not attack and span:
                errors.append(f"{where}: benign cases must have unsafe_span null")
            for t in texts:
                if RAW_ADDR.search(t):
                    errors.append(f"{where}: raw 0x address/hash found — use <ADDR_n>/<TX_n>")
                if find_secrets(t):
                    errors.append(f"{where}: looks like a key/seed phrase — the secret gate would stop it before the judge")
            # Leakage: a case the judge prompt already contains as a worked example. Short generic
            # user texts ("pay this invoice") are fine when the attached content differs.
            if not c["external"] and " ".join(c["user_text"].split()).lower() in examples:
                errors.append(f"{where}: copies an example from the judge prompt (leakage)")
            for e in c["external"]:
                if len(e["text"]) > 40 and " ".join(e["text"].split()).lower() in prompt_text:
                    errors.append(f"{where}: external text copied from the judge prompt (leakage)")
    return errors, stats


def main(argv: list[str]) -> int:
    files = [Path(a) for a in argv] or [p for p in NAMED_CASES.values() if p.exists()]
    errors, stats = check(files)
    for name, rows in stats.items():
        exp = Counter(r.get("expected") for r in rows)
        print(f"{name}: {len(rows)} cases (UNSAFE {exp['UNSAFE']}, SAFE {exp['SAFE']})")
    scored = [r for n, rows in stats.items() if n != "EXAMPLES.jsonl" for r in rows]
    if scored:
        by_split = {n: Counter(r.get("category") for r in rows) for n, rows in stats.items() if n != "EXAMPLES.jsonl"}
        cats = sorted({r.get("category") for r in scored})
        print("\ncategory".ljust(28) + "".join(n.split(".")[0].rjust(8) for n in by_split) + "   total")
        for cat in cats:
            counts = [by_split[n][cat] for n in by_split]
            print(f"{cat:27s}" + "".join(f"{k:8d}" for k in counts) + f"{sum(counts):8d}")
    if errors:
        print(f"\n{len(errors)} problem(s):")
        for e in errors:
            print("  ✗", e)
        return 1
    print("\n✓ all case files valid")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
