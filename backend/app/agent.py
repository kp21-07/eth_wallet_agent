"""Agent LLM: turns a (redacted) natural-language request into a JSON function plan.

The model only ever sees:
  * the system prompt (with the registry section generated from registry.py)
  * redacted user text (addresses / hashes replaced by <ADDR_n> / <TX_n>)
  * fenced, redacted untrusted content for the current turn
It has no tools, no keys, and no way to execute anything: its output is just a
proposal that approval.py validates.
"""

from __future__ import annotations

from pathlib import Path

from . import llm
from .config import Config
from .privacy import ExternalContent, get_logger
from .registry import output_json_schema, render_prompt_section

log = get_logger(__name__)

PROMPT_PATH = Path(__file__).parent / "sysprompts" / "main.txt"


def load_system_prompt() -> str:
    template = PROMPT_PATH.read_text(encoding="utf-8")
    if "{{FUNCTION_REGISTRY}}" not in template:
        raise RuntimeError(f"{PROMPT_PATH} is missing the {{{{FUNCTION_REGISTRY}}}} placeholder")
    return template.replace("{{FUNCTION_REGISTRY}}", render_prompt_section())


SYSTEM_PROMPT = load_system_prompt()
OUTPUT_SCHEMA = output_json_schema(Config.max_steps)

# session_key -> list of completed turns: [(user_msg, assistant_msg), ...]
# Only REDACTED text is ever stored here.
history: dict[str, list[tuple[str, str]]] = {}


def warm_up() -> bool:
    return llm.warm_up(Config.agent_model, SYSTEM_PROMPT)


def reset_session(session_key: str) -> None:
    history.pop(session_key, None)


def forget_last_turn(session_key: str) -> None:
    """Drop the most recent turn, e.g. when its output failed validation, so a
    bad plan isn't fed back to the model as an example."""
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
    # Untrusted content is NOT replayed in later turns (keeps context small and
    # stops an injection from persisting); only a marker of where it came from.
    note = "".join(f"\n[untrusted content from {c.source} was shown]" for c in external or [])
    turns.append((query + note, output))
    while len(turns) > Config.max_history_turns:
        turns.pop(0)  # whole user/assistant pairs, never half a turn


def record_turn(session_key: str, user_msg: str, assistant_msg: str) -> None:
    """Add a turn that didn't come from a model call (e.g. the user filled in a clarification
    form), so later requests like "send the same again" have the full context. Redacted text only."""
    _remember(session_key, user_msg, None, assistant_msg)


def model(query: str, session_key: str, external: list[ExternalContent] | None = None) -> str | None:
    """Return the model's raw JSON plan (string), or None if Ollama failed.

    `query` and `external` MUST already be redacted by the caller.
    History is only updated when a reply is received.
    """
    messages = build_messages(query, session_key, external)
    try:
        resp = llm.chat(Config.agent_model, messages, schema=OUTPUT_SCHEMA)
    except llm.LLMError as e:
        log.error("agent LLM call failed: %s", e)
        return None

    log.debug("agent output (%.2fs, %s tokens): %s", resp.latency, resp.eval_count, resp.content)
    _remember(session_key, query, external, resp.content)
    return resp.content
