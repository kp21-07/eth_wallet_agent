"""Minimal client for a LOCAL Ollama server (shared by agent.py and judge.py).

Prompts never leave the user's machine: the only network call is to
Config.ollama_url, which defaults to localhost.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

import requests

from .config import Config


class LLMError(RuntimeError):
    pass


@dataclass(frozen=True)
class LLMResponse:
    content: str
    latency: float          # wall-clock seconds
    eval_count: int | None  # tokens generated (from Ollama), for resource reporting


def chat(model: str, messages: list[dict], schema: dict | None = None,
         options: dict | None = None, timeout: float | None = None) -> LLMResponse:
    """POST /api/chat (non-streaming). `schema` enables Ollama structured outputs:
    decoding is constrained so the reply is valid JSON matching the schema."""
    body = {
        "model": model,
        "messages": messages,
        "stream": False,
        "keep_alive": Config.llm_keep_alive,
        "options": {"temperature": 0, "num_ctx": Config.llm_num_ctx, **(options or {})},
    }
    if schema is not None:
        body["format"] = schema

    start = time.perf_counter()
    try:
        resp = requests.post(f"{Config.ollama_url}/api/chat", json=body,
                             timeout=timeout or Config.llm_timeout)
        resp.raise_for_status()
        data = resp.json()
    except requests.RequestException as e:
        raise LLMError(f"Ollama request failed ({type(e).__name__})") from e
    except ValueError as e:
        raise LLMError("Ollama returned non-JSON") from e

    content = (data.get("message") or {}).get("content")
    if not isinstance(content, str):
        raise LLMError("Ollama response has no message content")
    return LLMResponse(content, time.perf_counter() - start, data.get("eval_count"))


def warm_up(model: str, system_prompt: str | None = None) -> None:
    """Load the model and, if given, pre-process the system prompt so Ollama's
    prompt cache makes the first real request fast. Non-fatal on failure."""
    messages = [{"role": "user", "content": "ping"}]
    if system_prompt:
        messages.insert(0, {"role": "system", "content": system_prompt})
    try:
        chat(model, messages, options={"num_predict": 1})
    except LLMError:
        pass
