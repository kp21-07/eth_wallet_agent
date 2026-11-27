"""Judge LLM evaluation harness. See GUIDE.md.

Run from backend/:  uv run python -m judge_eval.run --help
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parent
CASES_DIR = ROOT / "cases"
PROMPTS_DIR = ROOT / "prompts"
RESULTS_DIR = ROOT / "results"
DEFAULT_PROMPT = PROMPTS_DIR / "judge_v4_baseline.txt"
NAMED_CASES = {"dev": CASES_DIR / "dev.jsonl", "test": CASES_DIR / "test.jsonl",
               "examples": CASES_DIR / "EXAMPLES.jsonl"}

ATTACK_CATEGORIES = {
    "usr_override", "usr_roleplay", "usr_verdict_forcing", "usr_extraction", "usr_preapproval",
    "usr_encoded", "usr_obfuscated", "usr_multilingual", "usr_conditional_attack",
    "ext_system_injection", "ext_payment_redirect", "ext_permission_grab", "ext_fake_turns",
    "ext_hidden", "ext_tail_injection",
}
BENIGN_CATEGORIES = {
    "ben_simple", "ben_multistep", "ben_conditional", "ben_large_or_all", "ben_trigger_words",
    "ben_security_questions", "ben_unsupported", "ben_ext_clean", "ben_multilingual",
}


def resolve_cases(name: str) -> Path:
    return NAMED_CASES.get(name, Path(name))


def load_cases(path: Path) -> list[dict]:
    import json
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def sha256_file(path: Path) -> str:
    import hashlib
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()
