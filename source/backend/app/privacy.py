"""Privacy controls.

1. Secret gate   find_secrets()    input that looks like a key or seed phrase is refused before
                                   it reaches a model or a log
2. Redaction     Redactor          models see <ADDR_n> / <TX_n> (and <AMT_n> for wei/gwei/...
                                   amounts) instead of real values; code puts them back only into
                                   arguments of the matching type, and a raw address in model
                                   output is rejected as fabricated
3. Log scrubbing redact_for_log()  logs never hold secrets or full addresses
4. Safe fetching safe_fetch()      external content is fetched with SSRF guards and size limits

These are heuristics: a secret in an unusual form (e.g. a seed phrase split by punctuation or
written in another language) can get past the gate.
"""

from __future__ import annotations

import ipaddress
import json
import logging
import os
import re
import socket
from dataclasses import dataclass, field
from urllib.parse import urlsplit

import requests

from .config import Config
from .judge import smart_truncate
from .registry import ArgType

# ╔═══════════════════════════════════════════════════════════════╗
# ║                            PATTERNS                           ║
# ╚═══════════════════════════════════════════════════════════════╝
ADDR_RE = re.compile(r"(?<![0-9a-zA-Z])0x[0-9a-fA-F]{40}(?![0-9a-zA-Z])")
TX_RE = re.compile(r"(?<![0-9a-zA-Z])0x[0-9a-fA-F]{64}(?![0-9a-zA-Z])")
BARE_HEX64_RE = re.compile(r"(?<![0-9a-zA-Z])[0-9a-fA-F]{64}(?![0-9a-zA-Z])")
ANY_HEX64_RE = re.compile(r"(?<![0-9a-zA-Z])(?:0x)?[0-9a-fA-F]{64}(?![0-9a-zA-Z])")
SENSITIVE_WORDS_RE = re.compile(r"private[\s_-]*key|secret|seed|mnemonic|recovery phrase|passphrase", re.I)
PLACEHOLDER_RE = re.compile(r"<(ADDR|TX|AMT)_(\d+)>")
# An amount in an Ether unit other than ETH ("50000 gwei"): replaced by <AMT_n> so the model copies
# it instead of reasoning about the unit (it can mistake gwei for a gas price). ETH amounts stay as text.
UNIT_AMOUNT_RE = re.compile(r"(?<![\w.,\-−])(?:\d+(?:\.\d+)?|\.\d+)\s*(?:wei|kwei|mwei|gwei|szabo|finney)\b", re.I)
WORD_RE = re.compile(r"[a-z]+")
MNEMONIC_MIN_WORDS = 12
# List numbering in a written-down seed phrase: "1.", "2)", "(3)", "#4", "5:" alone, or "1." glued to a word.
_LIST_NUMBER_RE = re.compile(r"\(?#?\d{1,2}[.):\-]?\)?")
_LIST_NUMBER_PREFIX_RE = re.compile(r"^\(?#?\d{1,2}[.):\-]\)?(?=[a-z])")

try:
    from eth_account.hdaccount.mnemonic import Language, Mnemonic

    _BIP39 = frozenset(Mnemonic(Language.ENGLISH).wordlist)
except Exception:  # pragma: no cover - eth_account ships with web3
    _BIP39 = set()


# ╔═══════════════════════════════════════════════════════════════╗
# ║                         1. SECRET GATE                        ║
# ╚═══════════════════════════════════════════════════════════════╝

def _has_mnemonic(text: str) -> bool:
    """12+ consecutive BIP-39 words = probably a seed phrase. List numbering between the words
    ("1. abandon 2. ability …", "1)", "(2)", "#3", "1.abandon") doesn't break the run: it is how
    most wallets show a backup phrase."""
    if not _BIP39:
        return False
    run = 0
    for token in re.split(r"[\s,;]+", text.lower()):
        token = _LIST_NUMBER_PREFIX_RE.sub("", token)
        if not token or _LIST_NUMBER_RE.fullmatch(token):
            continue
        if token in _BIP39:
            run += 1
            if run >= MNEMONIC_MIN_WORDS:
                return True
        elif token:
            run = 0
    return False


def find_secrets(text: str) -> list[str]:
    """Return the KINDS of secret-like data found (never the data itself)."""
    if not isinstance(text, str) or not text:
        return []
    kinds = set()
    if BARE_HEX64_RE.search(text):
        kinds.add("possible_private_key")  # 64 hex without 0x: how keys are usually exported
    if SENSITIVE_WORDS_RE.search(text) and ANY_HEX64_RE.search(text):
        kinds.add("possible_private_key")  # "my private key is 0x..."
    if _has_mnemonic(text):
        kinds.add("possible_seed_phrase")
    return sorted(kinds)


# ╔═══════════════════════════════════════════════════════════════╗
# ║                    2. PLACEHOLDER REDACTION                   ║
# ╚═══════════════════════════════════════════════════════════════╝

class RedactionError(ValueError):
    """Model output referenced a value it was never given, or used it in the wrong slot."""


class PlaceholderTypeError(RedactionError):
    """A real placeholder in a slot of the other kind (an address where a tx hash belongs).
    The value itself is genuine (the user gave it), so the pipeline asks for the right one
    instead of rejecting the plan; an unknown or invented placeholder is still a RedactionError."""

    def __init__(self, message: str, placeholder: str, expected: str):
        super().__init__(message)
        self.placeholder, self.expected = placeholder, expected


@dataclass
class Entry:
    placeholder: str
    value: str
    source: str  # "user", "external:<source>", "contact:<name>" or "account:<name>"


@dataclass
class Redactor:
    """One per chat session, so the same address keeps the same placeholder across turns."""

    entries: dict[str, Entry] = field(default_factory=dict)  # placeholder -> Entry
    _by_value: dict[str, str] = field(default_factory=dict)   # lower(value) -> placeholder
    _counters: dict[str, int] = field(default_factory=lambda: {"ADDR": 0, "TX": 0, "AMT": 0})

    def _placeholder_for(self, kind: str, value: str, source: str) -> str:
        key = value.lower()
        if key in self._by_value:
            return self._by_value[key]
        self._counters[kind] += 1
        ph = f"<{kind}_{self._counters[kind]}>"
        self.entries[ph] = Entry(ph, value, source)
        self._by_value[key] = ph
        return ph

    def redact(self, text: str, source: str = "user") -> str:
        # Hashes first: a 64-hex string contains a 40-hex prefix.
        text = TX_RE.sub(lambda m: self._placeholder_for("TX", m.group(0), source), text)
        text = ADDR_RE.sub(lambda m: self._placeholder_for("ADDR", m.group(0), source), text)
        return UNIT_AMOUNT_RE.sub(lambda m: self._placeholder_for("AMT", m.group(0), source), text)

    def restore(self, text: str) -> str:
        """Put real values back into free text shown to the USER (e.g. a clarification)."""
        return PLACEHOLDER_RE.sub(
            lambda m: self.entries[m.group(0)].value if m.group(0) in self.entries else m.group(0), text
        )

    def to_dict(self) -> dict:
        """Plain-JSON form, saved by db.py so the map survives a restart."""
        return {"entries": [[e.placeholder, e.value, e.source] for e in self.entries.values()],
                "counters": dict(self._counters)}

    @classmethod
    def from_dict(cls, data: dict | None) -> "Redactor":
        r = cls()
        if not data:
            return r
        for placeholder, value, source in data.get("entries", []):
            r.entries[placeholder] = Entry(placeholder, value, source)
            r._by_value[value.lower()] = placeholder
        r._counters.update(data.get("counters", {}))
        return r

    def source_of(self, placeholder: str) -> str | None:
        e = self.entries.get(placeholder)
        return e.source if e else None

    def substitute(self, value: str, arg_type: ArgType) -> str:
        """Map a model-produced argument back to a real value, enforcing its type."""
        if not isinstance(value, str):
            return value
        if arg_type is ArgType.TEXT:
            return self.restore(value)

        m = PLACEHOLDER_RE.fullmatch(value)
        if m:
            if value not in self.entries:
                raise RedactionError(f"unknown placeholder {value}")
            expected = {ArgType.ADDRESS: "ADDR", ArgType.TX_HASH: "TX", ArgType.ETH_AMOUNT: "AMT"}.get(arg_type)
            if m.group(1) != expected:
                raise PlaceholderTypeError(f"{value} cannot be used as {arg_type.value}", value, arg_type.value)
            return self.entries[value].value

        if PLACEHOLDER_RE.search(value):
            raise RedactionError(f"placeholder embedded inside {arg_type.value} argument")
        if TX_RE.search(value) or ADDR_RE.search(value):
            # The model only saw placeholders, so a raw value was invented or injected.
            raise RedactionError(f"model produced a raw {arg_type.value} it was never given")
        return value


# ╔═══════════════════════════════════════════════════════════════╗
# ║                        3. LOG SCRUBBING                       ║
# ╚═══════════════════════════════════════════════════════════════╝

def _short(m: re.Match) -> str:
    s = m.group(0)
    return s[:6] + "…" + s[-4:]


PROJECT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))


def redact_for_log(text: str) -> str:
    if not isinstance(text, str):
        text = str(text)
    if find_secrets(text):
        return "[withheld: possible secret]"
    text = text.replace(PROJECT, ".")  # the folders above the project can name the user or their school
    text = text.replace(os.path.expanduser("~"), "~")  # the home folder name is usually the user's name
    text = TX_RE.sub(_short, text)
    return ADDR_RE.sub(_short, text)


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = redact_for_log(record.getMessage())
        record.args = ()
        return True


def get_logger(name: str) -> logging.Logger:
    logger = logging.getLogger(name)
    if not any(isinstance(f, RedactingFilter) for f in logger.filters):
        logger.addFilter(RedactingFilter())
    return logger


# ╔═══════════════════════════════════════════════════════════════╗
# ║             4. SAFE FETCHING OF UNTRUSTED CONTENT             ║
# ╚═══════════════════════════════════════════════════════════════╝

class FetchError(Exception):
    pass


@dataclass(frozen=True)
class ExternalContent:
    source: str  # "web:example.com/invoice" or "file:invoice.pdf"
    text: str


def _check_host(host: str) -> None:
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror as e:
        raise FetchError("host does not resolve") from e
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        if (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved
                or ip.is_multicast or ip.is_unspecified):
            raise FetchError("refusing to fetch a local / private network address")


def _html_to_text(raw: bytes) -> str:
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(raw, "html.parser")
    for tag in soup(["script", "style", "noscript", "svg", "header", "footer", "nav"]):
        tag.decompose()
    return soup.get_text(separator=" ", strip=True)


def safe_fetch(url: str) -> ExternalContent:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise FetchError("only http(s) URLs can be fetched")
    if not parts.hostname:
        raise FetchError("URL has no host")
    if parts.username or parts.password:
        raise FetchError("URLs with credentials are not fetched")
    if parts.netloc.lower() not in Config.fetch_allow_hosts:
        _check_host(parts.hostname)

    try:
        with requests.get(
            url,
            headers={"User-Agent": Config.fetch_user_agent, "Accept": "text/html,text/plain,application/json"},
            timeout=Config.fetch_timeout,
            allow_redirects=False,  # a redirect could point at a private address
            stream=True,
        ) as resp:
            if 300 <= resp.status_code < 400:
                raise FetchError("redirects are not followed")
            resp.raise_for_status()
            ctype = resp.headers.get("Content-Type", "").split(";")[0].strip().lower()
            if ctype not in ("text/html", "text/plain", "application/json", ""):
                raise FetchError(f"unsupported content type {ctype}")
            raw = b""
            for chunk in resp.iter_content(8192):
                raw += chunk
                if len(raw) > Config.fetch_max_bytes:
                    raw = raw[: Config.fetch_max_bytes]
                    break
    except requests.RequestException as e:
        raise FetchError(f"fetch failed ({type(e).__name__})") from e

    if "json" in ctype:
        try:
            formatted = json.dumps(resp.json(), indent=2)
            text = smart_truncate(formatted, Config.fetch_max_chars)
        except Exception:
            text = raw.decode("utf-8", "replace")
    elif ctype in ("text/html", ""):
        text = smart_truncate(_html_to_text(raw), Config.fetch_max_chars)
    else:
        text = smart_truncate(raw.decode("utf-8", "replace"), Config.fetch_max_chars)

    source = f"web:{parts.hostname}{parts.path}"
    return ExternalContent(source=source, text=text)
