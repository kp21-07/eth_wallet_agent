"""Minimal client for the local Ollama server (used by agent.py; judge.py uses the ollama package).

The only network call is to Config.ollama_url, which defaults to localhost.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass

import requests

from .config import Config

# Only model names and timings are logged here, never prompt text.
log = logging.getLogger(__name__)


class LLMError(RuntimeError):
    pass


@dataclass(frozen=True)
class LLMResponse:
    content: str
    latency: float          # wall-clock seconds
    eval_count: int | None  # tokens generated (from Ollama), for resource reporting


def model_options(num_ctx: int) -> dict:
    """Load-time options. Every call must send the same values, or Ollama reloads the model."""
    opts = {"temperature": 0, "num_ctx": num_ctx}
    if Config.llm_num_gpu is not None:
        opts["num_gpu"] = Config.llm_num_gpu
    return opts


def chat(model: str, messages: list[dict], schema: dict | None = None,
         options: dict | None = None, timeout: float | None = None) -> LLMResponse:
    """POST /api/chat (non-streaming). `schema` constrains the reply to JSON matching it."""
    body = {
        "model": model,
        "messages": messages,
        "stream": False,
        "keep_alive": Config.llm_keep_alive,
        "options": {**model_options(Config.llm_num_ctx), **(options or {})},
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

    log.debug("ollama %s: %.1fs total, %s prompt tokens processed in %.1fs, %s output tokens", model,
              time.perf_counter() - start, data.get("prompt_eval_count"),
              (data.get("prompt_eval_duration") or 0) / 1e9, data.get("eval_count"))
    content = (data.get("message") or {}).get("content")
    if not isinstance(content, str):
        raise LLMError("Ollama response has no message content")
    return LLMResponse(content, time.perf_counter() - start, data.get("eval_count"))


def warm_up(model: str, system_prompt: str | None = None) -> bool:
    """Load the model and cache the system prompt so the first request is fast. False on failure."""
    messages = [{"role": "user", "content": "ping"}]
    if system_prompt:
        messages.insert(0, {"role": "system", "content": system_prompt})
    try:
        chat(model, messages, options={"num_predict": 1})
        return True
    except LLMError:
        return False
