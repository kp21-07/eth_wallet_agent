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
    if Config.llm_num_thread is not None:
        opts["num_thread"] = Config.llm_num_thread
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


# ---------------------------------------------------------------------
# For the settings page: what Ollama has, what is loaded, how fast it is
# ---------------------------------------------------------------------

def installed_models(timeout: float = 5) -> list[str] | None:
    """Model names Ollama has pulled (GET /api/tags), or None if Ollama can't be reached."""
    try:
        resp = requests.get(f"{Config.ollama_url}/api/tags", timeout=timeout)
        resp.raise_for_status()
        return sorted(m["name"] for m in resp.json().get("models", []) if m.get("name"))
    except (requests.RequestException, ValueError, KeyError, TypeError):
        return None


def loaded_models(timeout: float = 5) -> list[dict] | None:
    """Models in memory now (GET /api/ps): name, size, how much is on the GPU, when it unloads."""
    try:
        resp = requests.get(f"{Config.ollama_url}/api/ps", timeout=timeout)
        resp.raise_for_status()
        models = resp.json().get("models", [])
    except (requests.RequestException, ValueError):
        return None
    out = []
    for m in models:
        size, vram = int(m.get("size") or 0), int(m.get("size_vram") or 0)
        out.append({"name": m.get("name"), "size_bytes": size, "gpu_bytes": vram,
                    "on": "CPU" if vram == 0 else "GPU" if vram >= size else f"{round(100 * vram / size)}% GPU",
                    "context": m.get("context_length"), "unloads_at": m.get("expires_at")})
    return out


SPEED_PROMPT = "Write the numbers from 1 to 40 in words, separated by commas."


def speed_test(model: str, tokens: int = 48) -> dict:
    """One short generation with the app's normal options (so it doesn't force a reload).
    Returns load / prompt / generation timings from Ollama. Raises LLMError."""
    body = {"model": model, "stream": False, "keep_alive": Config.llm_keep_alive,
            "messages": [{"role": "user", "content": SPEED_PROMPT}],
            "options": {**model_options(Config.llm_num_ctx), "num_predict": tokens},
            "think": False}  # measure answer speed, not hidden thinking (the judge sends this too)
    start = time.perf_counter()
    try:
        resp = requests.post(f"{Config.ollama_url}/api/chat", json=body, timeout=Config.llm_timeout)
        resp.raise_for_status()
        data = resp.json()
    except requests.RequestException as e:
        raise LLMError(f"Ollama request failed ({type(e).__name__})") from e
    except ValueError as e:
        raise LLMError("Ollama returned non-JSON") from e
    ns = 1e9
    gen_s = (data.get("eval_duration") or 0) / ns
    prompt_s = (data.get("prompt_eval_duration") or 0) / ns
    load_s = (data.get("load_duration") or 0) / ns
    return {
        "model": model,
        "total_s": round(time.perf_counter() - start, 2),
        "load_s": round(load_s, 2),                       # > 1 s means it had to load the model
        "first_token_s": round(load_s + prompt_s, 2),
        "tokens": data.get("eval_count"),
        "tokens_per_s": round(data["eval_count"] / gen_s, 1) if gen_s and data.get("eval_count") else None,
        "prompt_tokens_per_s": (round(data["prompt_eval_count"] / prompt_s, 1)
                                if prompt_s and data.get("prompt_eval_count") else None),
    }
