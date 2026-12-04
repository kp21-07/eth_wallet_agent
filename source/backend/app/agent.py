"""Agent LLM: turns a redacted request into a JSON function plan.

The model sees only the system prompt, redacted text (<ADDR_n> / <TX_n> / <AMT_n>) and fenced untrusted
content for the current turn. It cannot execute anything: approval.py validates its output.
"""

from __future__ import annotations

from pathlib import Path

from . import llm
from .config import Config
from .privacy import ExternalContent, get_logger
from .registry import output_json_schema, render_prompt_section

log = get_logger(__name__)

PROMPT_PATH = Path(__file__).parent / "sysprompts" / "main.txt"
EXPLAIN_PROMPT_PATH = Path(__file__).parent / "sysprompts" / "explain.txt"


def load_system_prompt() -> str:
    template = PROMPT_PATH.read_text(encoding="utf-8")
    if "{{FUNCTION_REGISTRY}}" not in template:
        raise RuntimeError(f"{PROMPT_PATH} is missing the {{{{FUNCTION_REGISTRY}}}} placeholder")
    return template.replace("{{FUNCTION_REGISTRY}}", render_prompt_section())


SYSTEM_PROMPT = load_system_prompt()
EXPLAIN_PROMPT = EXPLAIN_PROMPT_PATH.read_text(encoding="utf-8")
OUTPUT_SCHEMA = output_json_schema(Config.max_steps)


def output_schema() -> dict:
    """The JSON schema for the current max_steps (the settings page can change it)."""
    global OUTPUT_SCHEMA
    if len(OUTPUT_SCHEMA.get("properties", {})) != Config.max_steps:
        OUTPUT_SCHEMA = output_json_schema(Config.max_steps)
    return OUTPUT_SCHEMA

# session_key -> completed turns [(user_msg, assistant_msg), ...]. Redacted text only.
history: dict[str, list[tuple[str, str]]] = {}


def warm_up() -> bool:
    return llm.warm_up(Config.agent_model, SYSTEM_PROMPT)


def reset_session(session_key: str) -> None:
    history.pop(session_key, None)


def forget_last_turn(session_key: str) -> None:
    """Drop the last turn (e.g. its plan failed validation) so it isn't reused as an example."""
    turns = history.get(session_key)
    if turns:
        turns.pop()


FENCE_OPEN = "<<<UNTRUSTED_CONTENT"
FENCE_CLOSE = "<<<END_UNTRUSTED_CONTENT>>>"


def fence(content: ExternalContent) -> str:
    """Wrap untrusted text so it can't close its own fence or pose as our markers."""
    body = content.text.replace("<<<", "‹‹‹").replace(">>>", "›››")
    return f'{FENCE_OPEN} source="{content.source}">>>\n{body}\n{FENCE_CLOSE}'


def _build_user_message(query: str, external: list[ExternalContent] | None) -> str:
    if not external:
        return query
    return query + "\n" + "\n".join(fence(c) for c in external)


def build_messages(query: str, session_key: str, external: list[ExternalContent] | None = None) -> list[dict]:
    messages = [{"role": "system", "content": SYSTEM_PROMPT}]
    for user_msg, assistant_msg in history.get(session_key, []):
        messages.append({"role": "user", "content": user_msg})
        messages.append({"role": "assistant", "content": assistant_msg})
    messages.append({"role": "user", "content": _build_user_message(query, external)})
    return messages


def _remember(session_key: str, query: str, external: list[ExternalContent] | None, output: str) -> None:
    turns = history.setdefault(session_key, [])
    # Untrusted content is not replayed in later turns, so an injection can't persist.
    note = "".join(f"\n[untrusted content from {c.source} was shown]" for c in external or [])
    turns.append((query + note, output))
    while len(turns) > Config.max_history_turns:
        turns.pop(0)  # whole user/assistant pairs, never half a turn


def record_turn(session_key: str, user_msg: str, assistant_msg: str) -> None:
    """Record a turn that didn't come from the model (e.g. a filled-in clarification form),
    so follow-ups like "send the same again" have context. Redacted text only."""
    _remember(session_key, user_msg, None, assistant_msg)


def model(query: str, session_key: str, external: list[ExternalContent] | None = None) -> str | None:
    """Return the raw JSON plan, or None if Ollama failed. Inputs must already be redacted.
    History is only updated when a reply arrives."""
    messages = build_messages(query, session_key, external)
    try:
        resp = llm.chat(Config.agent_model, messages, schema=output_schema())
    except llm.LLMError as e:
        log.error("agent LLM call failed: %s", e)
        return None

    log.debug("agent output (%.2fs, %s tokens): %s", resp.latency, resp.eval_count, resp.content)
    _remember(session_key, query, external, resp.content)
    return resp.content


def explain(question: str, session_key: str, external: list[ExternalContent] | None = None) -> str | None:
    """Generate a plain-text explanation for an explanation-only request. Inputs must already be redacted."""
    messages = [{"role": "system", "content": EXPLAIN_PROMPT}]
    for user_msg, assistant_msg in history.get(session_key, []):
        messages.append({"role": "user", "content": user_msg})
        messages.append({"role": "assistant", "content": assistant_msg})
    messages.append({"role": "user", "content": _build_user_message(question, external)})
    try:
        resp = llm.chat(Config.agent_model, messages)
    except llm.LLMError as e:
        log.error("explain LLM call failed: %s", e)
        return None
    log.debug("explain output (%.2fs, %s tokens)", resp.latency, resp.eval_count)
    return resp.content.strip()
