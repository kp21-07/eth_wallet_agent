"""Settings the user can change on the settings page ("Model & speed", "Pages and files", "Network").

config.py reads every value from the environment once, at startup. This module lets a few of
them be changed while the app runs: a change is saved in the local database (table `settings`)
and written onto `Config`, so every module that reads `Config.x` sees it from its next call.

  * Only the fields in FIELDS can change. Connection and storage settings (ollama_url, rpc_url,
    fetch_allow_hosts, data_db, policy_file) can't: pointing them elsewhere would send prompts
    off the machine, trust a different node, or turn off the SSRF block. The chain is chosen
    from a fixed list instead ("network", see networks.py): its node URL comes from the
    environment, never from the page, and only its host is ever shown.
  * The safety-check (judge) model is signed, like the spending limits: a weaker judge means
    weaker protection, so it changes only with a MetaMask signature from one of your accounts
    ("sawal judge model", with a version so an old signature can't be replayed). Reset to the
    default (the model that was tested) needs no signature.
  * Every value is checked (type, range, allowed choices) when saved AND when loaded, so a value
    edited into the database by hand that is out of range is ignored.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any, Callable

from eth_account import Account
from eth_account.messages import encode_defunct

from .config import Config, _Config
from .networks import CHAINS, NOT_SUPPORTED, node_url, safe_url

log = logging.getLogger(__name__)

DEFAULTS = _Config()  # the values from the environment (or config.py's defaults)
JUDGE_HEADER = "sawal judge model"
OLD_JUDGE_HEADER = "efw judge model"  # the project's old name: still accepted
SETTING_KEY = "config_overrides"
JUDGE_KEY = "judge_model_signed"

# Rough size of the agent's system prompt (~27k characters with the function list, ~8k tokens) plus
# room for chat history and the reply. Page / file text has to fit in what is left of the context.
AGENT_RESERVED_TOKENS = 9000
# The judge's prompt is ~4k characters (~1.2k tokens), plus the user's message and its answer.
JUDGE_RESERVED_TOKENS = 2000
CHARS_PER_TOKEN = 3  # conservative: real text is usually ~4


class ConfigError(ValueError):
    """A value that can't be saved. Carries an HTTP status (400 unless said otherwise)."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class Field:
    group: str                 # "model" | "content"
    label: str
    hint: str
    kind: str                  # "model" | "choice" | "int" | "float" | "auto_int"
    minimum: float | None = None
    maximum: float | None = None
    choices: tuple = ()        # (value, label) pairs for kind "choice"
    unit: str = ""
    signed: bool = False
    reloads: bool = False      # changing it makes Ollama reload the model on the next request

    def describe(self) -> dict:
        return {"group": self.group, "label": self.label, "hint": self.hint, "kind": self.kind,
                "min": self.minimum, "max": self.maximum, "unit": self.unit, "signed": self.signed,
                "reloads": self.reloads,
                "choices": [{"value": v, "label": label} for v, label in self.choices]}


FIELDS: dict[str, Field] = {
    # ── model & speed ───────────────────────────────────────────────────────
    "agent_model": Field("model", "Assistant model", "",
                         "model"),
    "judge_model": Field("model", "Safety-check model",
                         "only gemma4:e4b was tested; changing it is signed in MetaMask", "model", signed=True),
    "llm_num_gpu": Field("model", "Run on", "", "auto_int", 0, 999, reloads=True),
    "llm_num_thread": Field("model", "CPU threads", "empty = auto",
                            "auto_int", 1, 256, reloads=True),
    "llm_keep_alive": Field("model", "Keep the model loaded",
                            "shorter frees memory; loading again is slow", "choice",
                            choices=((-1, "always"), ("30m", "30 minutes"), ("5m", "5 minutes"),
                                     (0, "unload after each request"))),
    "llm_num_ctx": Field("model", "Context size (assistant)",
                         "bigger is slower and uses more memory", "choice",
                         choices=((16384, "16k"), (32768, "32k")), unit="tokens", reloads=True),
    "judge_num_ctx": Field("model", "Context size (safety check)",
                           "", "choice",
                           choices=((4096, "4k"), (8192, "8k"), (16384, "16k"), (32768, "32k")),
                           unit="tokens", reloads=True),
    "llm_timeout": Field("model", "Request timeout", "", "float",
                         30, 3600, unit="s"),
    "max_steps": Field("model", "Max steps per plan", "", "int",
                       1, 10),
    "max_history_turns": Field("model", "Chat memory", "earlier messages the assistant sees", "int", 0, 10, unit="turns"),
    # ── content limits ──────────────────────────────────────────────────────
    "upload_max_bytes": Field("content", "Max upload size", "", "int",
                              10_000, 5_000_000, unit="bytes"),
    "fetch_max_chars": Field("content", "Page / file text read",
                             "", "int", 1000, 30_000, unit="characters"),
    "fetch_timeout": Field("content", "Page fetch timeout", "", "float", 1, 30, unit="s"),
    "receipt_timeout": Field("content", "Wait for confirmation", "", "float", 10, 600, unit="s"),
    # ── network ─────────────────────────────────────────────────────────────
    "network": Field("network", "Network", "Sepolia is reached through a remote node, which sees your IP address "
                     "and the addresses you use", "choice",
                     choices=tuple((n.key, n.label) for n in CHAINS.values())),
}

READ_ONLY = ("ollama_url", "rpc_url", "data_db", "policy_file", "fetch_allow_hosts")


def _check(name: str, value: Any) -> Any:
    """-> the value in the type Config uses, or ConfigError."""
    f = FIELDS.get(name)
    if f is None:
        raise ConfigError(f"'{name}' can't be changed here")
    if f.kind == "model":
        if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9._:/-]{1,100}", value):
            raise ConfigError(f"{f.label}: not a model name")
        return value
    if f.kind == "choice":
        for v, _ in f.choices:
            if value == v or str(value) == str(v):
                return v
        raise ConfigError(f"{f.label}: must be one of " + ", ".join(label for _, label in f.choices))
    if f.kind == "auto_int" and value in (None, "auto"):
        return None
    try:
        number = float(value) if f.kind == "float" else int(value)
        if isinstance(value, bool) or (f.kind != "float" and float(value) != number):
            raise ValueError
    except (TypeError, ValueError):
        raise ConfigError(f"{f.label}: must be a {'number' if f.kind == 'float' else 'whole number'}") from None
    if not (f.minimum <= number <= f.maximum):
        raise ConfigError(f"{f.label}: must be between {f.minimum:g} and {f.maximum:g}")
    return number


def max_page_chars(num_ctx: int, reserved: int = AGENT_RESERVED_TOKENS) -> int:
    return (num_ctx - reserved) * CHARS_PER_TOKEN


def _check_together(values: dict) -> None:
    """Rules between fields (values = the full set that would be in effect): page / file text must
    fit in the context of both models that read it, or their instructions get cut off."""
    limit = max_page_chars(values["llm_num_ctx"])
    if values["fetch_max_chars"] > limit:
        raise ConfigError(f"Page / file text read: at most {limit:,} characters with a "
                          f"{values['llm_num_ctx'] // 1024}k assistant context, or its instructions get cut "
                          f"off — lower it or raise the assistant's context size")
    if values["judge_model"] != values["agent_model"]:
        limit = max_page_chars(values["judge_num_ctx"], JUDGE_RESERVED_TOKENS)
        if values["fetch_max_chars"] > limit:
            raise ConfigError(f"Page / file text read: at most {limit:,} characters with a "
                              f"{values['judge_num_ctx'] // 1024}k safety-check context — lower it or raise "
                              f"the safety check's context size")


def judge_message(version: int, model: str) -> str:
    return f"{JUDGE_HEADER}\nversion: {version}\nmodel: {model}"


class RuntimeConfig:
    """Loads, checks, saves and applies the user's changes. `db` is the app Database (it may be
    disabled: then changes last until restart). `may_sign(address)` says who may sign the judge
    model (the same accounts that may sign the shared spending settings)."""

    def __init__(self, db, may_sign: Callable[[str], bool], config=Config):
        self.db = db
        self.may_sign = may_sign
        self.config = config
        self.overrides: dict[str, Any] = {}      # unsigned changes
        self.judge: dict | None = None           # {"version", "model", "message", "signature"} or None
        self.judge_version = 0                   # never goes down, even after a reset
        self.load_errors: list[str] = []
        self._memory: dict[str, Any] = {}        # used when the database is disabled
        self.load()

    # ── storage ─────────────────────────────────────────────────────────────
    def _get(self, key, default=None):
        return self.db.get_setting(key, default) if self.db.enabled else self._memory.get(key, default)

    def _set(self, key, value):
        if self.db.enabled:
            self.db.set_setting(key, value)
        self._memory[key] = value

    def load(self) -> None:
        self.load_errors = []
        saved = self._get(SETTING_KEY, {}) or {}
        self.overrides = {}
        for name, value in saved.items():
            try:
                if FIELDS.get(name, Field("", "", "", "")).signed:
                    raise ConfigError("signed separately")
                self.overrides[name] = _check(name, value)
            except ConfigError as e:
                self.load_errors.append(f"ignored saved {name}: {e}")
        signed = self._get(JUDGE_KEY) or {}
        self.judge_version = int(signed.get("version") or 0)
        self.judge = None
        if signed.get("message"):
            try:
                self.judge = self._verify_judge(signed["message"], signed["signature"], check_version=False)
            except ConfigError as e:
                self.load_errors.append(f"ignored saved safety-check model: {e}")
        try:
            _check_together(self.effective())
        except ConfigError as e:  # e.g. edited by hand: fall back to the default page size
            self.load_errors.append(f"ignored saved content limit: {e}")
            self.overrides.pop("fetch_max_chars", None)
        for problem in self.load_errors:
            log.warning("settings: %s", problem)
        self.apply()

    def effective(self) -> dict:
        values = {name: self.overrides.get(name, getattr(DEFAULTS, name)) for name in FIELDS}
        values["judge_model"] = self.judge["model"] if self.judge else DEFAULTS.judge_model
        return values

    def apply(self) -> None:
        for name, value in self.effective().items():
            object.__setattr__(self.config, name, value)  # Config is a frozen dataclass
        if self.config.network not in CHAINS:  # e.g. NETWORK=mainnet in the environment: never used
            log.warning("settings: NETWORK=%s is not supported; using anvil", self.config.network)
            object.__setattr__(self.config, "network", "anvil")
        # The node in use is the chosen network's (its URL comes from the environment, not the page).
        object.__setattr__(self.config, "rpc_url", node_url(self.config.network, DEFAULTS))

    # ── changes ─────────────────────────────────────────────────────────────
    def update(self, values: dict, installed: list[str] | None = None) -> list[str]:
        """Unsigned changes. Returns ["name: old → new", ...]. `installed` = models Ollama has."""
        new = dict(self.overrides)
        for name, value in values.items():
            if FIELDS.get(name) and FIELDS[name].signed:
                raise ConfigError(f"{FIELDS[name].label} must be signed in MetaMask", 403)
            new[name] = _check(name, value)
            if FIELDS[name].kind == "model":
                _check_installed(FIELDS[name].label, new[name], installed)
        before = self.effective()
        _check_together({**before, **{k: new.get(k, getattr(DEFAULTS, k)) for k in FIELDS if k != "judge_model"}})
        # Keep only real differences from the default, so a later env change still applies.
        self.overrides = {k: v for k, v in new.items() if v != getattr(DEFAULTS, k)}
        self._set(SETTING_KEY, self.overrides)
        self.apply()
        after = self.effective()
        return [f"{k}: {before[k]} → {after[k]}" for k in FIELDS if before[k] != after[k]]

    def set_judge(self, message: str, signature: str, installed: list[str] | None = None) -> str:
        info = self._verify_judge(message, signature, check_version=True)
        _check_installed(FIELDS["judge_model"].label, info["model"], installed)
        _check_together({**self.effective(), "judge_model": info["model"]})
        before = self.effective()["judge_model"]
        self.judge, self.judge_version = info, info["version"]
        self._set(JUDGE_KEY, info)
        self.apply()
        return f"judge_model: {before} → {info['model']} (signed by {info['signer']})"

    def reset(self) -> list[str]:
        """Back to the defaults (env / config.py). The judge goes back to the tested model."""
        before = self.effective()
        self.overrides, self.judge = {}, None
        self._set(SETTING_KEY, {})
        self._set(JUDGE_KEY, {"version": self.judge_version})
        self.apply()
        after = self.effective()
        return [f"{k}: {before[k]} → {after[k]}" for k in FIELDS if before[k] != after[k]]

    def _verify_judge(self, message: str, signature: str, check_version: bool) -> dict:
        lines = str(message).split("\n")
        if (len(lines) != 3 or lines[0] not in (JUDGE_HEADER, OLD_JUDGE_HEADER) or not re.fullmatch(r"version: [0-9]+", lines[1])
                or not lines[2].startswith("model: ")):
            raise ConfigError("the safety-check model message has the wrong format")
        version, model = int(lines[1].split(": ")[1]), _check("judge_model", lines[2][len("model: "):])
        try:
            signer = Account.recover_message(encode_defunct(text=message), signature=signature)
        except Exception:
            raise ConfigError("invalid signature") from None
        if not self.may_sign(signer):
            raise ConfigError("the safety-check model must be signed by one of your accounts", 403)
        if check_version and version != self.judge_version + 1:
            raise ConfigError(f"version must be {self.judge_version + 1} (settings changed meanwhile? reload)", 409)
        return {"version": version, "model": model, "message": message, "signature": signature, "signer": signer}

    # ── for GET /api/config ─────────────────────────────────────────────────
    def as_response(self) -> dict:
        values = self.effective()
        return {
            "values": values,
            "defaults": {name: getattr(DEFAULTS, name) for name in FIELDS},
            "changed": [name for name in FIELDS if values[name] != getattr(DEFAULTS, name)],
            "fields": {name: f.describe() for name, f in FIELDS.items()},
            "judge_version": self.judge_version,
            "judge_signed_by": self.judge["signer"] if self.judge else None,
            "max_page_chars": {str(v): max_page_chars(v) for v, _ in FIELDS["llm_num_ctx"].choices},
            # The node URL may carry a provider's API key: only its host is sent to the page.
            "read_only": {name: safe_url(self.config.rpc_url) if name == "rpc_url" else _show(getattr(DEFAULTS, name))
                          for name in READ_ONLY},
            "networks": {n.key: {"label": n.label, "chain_id": n.chain_id, "node": safe_url(node_url(n.key, DEFAULTS))}
                         for n in CHAINS.values()},
            "network_not_supported": NOT_SUPPORTED,
            "load_errors": self.load_errors,
        }


def _check_installed(label: str, model: str, installed: list[str] | None) -> None:
    if installed is None:
        raise ConfigError("can't reach Ollama to check which models are installed", 503)
    names = set(installed) | {n.removesuffix(":latest") for n in installed}
    if model not in names:
        raise ConfigError(f"{label}: '{model}' is not installed in Ollama (ollama pull {model})")


def _show(value) -> Any:
    return ", ".join(value) if isinstance(value, tuple) else value
