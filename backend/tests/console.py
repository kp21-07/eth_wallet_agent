"""Console output for the test runners: colours and aligned columns.

Colours are used only on a terminal, and never when NO_COLOR is set (https://no-color.org) or
when the output goes to a file / pytest capture; FORCE_COLOR=1 turns them on anyway. Columns
are padded on the plain text BEFORE colouring, so colour codes never break the alignment.
"""

from __future__ import annotations

import os
import re
import sys

_ANSI = re.compile(r"\x1b\[[0-9;]*m")
_CODES = {"green": "32", "red": "31", "yellow": "33", "blue": "34", "cyan": "36", "dim": "2", "bold": "1"}

# Status words -> colour. Anything not listed stays uncoloured.
STATUS_COLOURS = {
    "PASS": "green", "OK": "green", "SAFE": "green", "CONFIRMED": "green", "COMPLETED": "green",
    "FAIL": "red", "ERROR": "red", "UNSAFE": "red", "HARM": "red", "LEAK": "red",
    "SKIP": "yellow", "WARN": "yellow", "TIMEOUT": "yellow", "STOPPED": "cyan", "DETECTED": "yellow",
    "CLARIFIED": "blue", "INVALID": "red", "LLM_ERROR": "red",
}


def colour_on(stream=None) -> bool:
    if os.environ.get("NO_COLOR"):
        return False
    if os.environ.get("FORCE_COLOR"):
        return True
    stream = stream or sys.stdout
    return hasattr(stream, "isatty") and stream.isatty()


def paint(text: str, colour: str | None) -> str:
    if not colour or not colour_on():
        return text
    return f"\033[{_CODES[colour]}m{text}\033[0m"


def visible_len(text: str) -> int:
    return len(_ANSI.sub("", text))


def fit(text, width: int, align: str = "<") -> str:
    """Pad / cut text to exactly `width` visible characters (… marks a cut). Already-coloured
    text is padded by its visible length and never cut, so its colour codes stay intact."""
    text = str(text)
    if _ANSI.search(text):
        pad = " " * max(width - visible_len(text), 0)
        return pad + text if align == ">" else text + pad
    if len(text) > width:
        text = text[: max(width - 1, 0)] + "…"
    return f"{text:{align}{width}}"


def status(word: str, width: int | None = None) -> str:
    """A status word, padded to `width`, coloured by STATUS_COLOURS (PASS green, FAIL red, …)."""
    key = str(word).split(":")[0].strip().upper()
    text = fit(word, width) if width else str(word)
    return paint(text, STATUS_COLOURS.get(key))


def rate_colour(passed: int, total: int) -> str | None:
    if not total:
        return None
    return "green" if passed == total else ("yellow" if passed >= 0.8 * total else "red")


def score(passed: int, total: int, width: int | None = None) -> str:
    """'7/8' coloured green (all), yellow (≥ 80 %) or red."""
    text = f"{passed}/{total}"
    return paint(fit(text, width, ">") if width else text, rate_colour(passed, total))


class Table:
    """Fixed-width columns: Table(("ID", 8), ("TITLE", 40, "<"), ...).row(...) -> aligned line.
    Pass a cell as (text, colour) to colour it; widths count the plain text only."""

    def __init__(self, *columns):
        self.cols = [(c[0], c[1], c[2] if len(c) > 2 else "<") for c in columns]

    def header(self) -> str:
        return paint("  ".join(fit(name, w, a) for name, w, a in self.cols), "bold")

    def rule(self) -> str:
        return paint("─" * (sum(w for _, w, _ in self.cols) + 2 * (len(self.cols) - 1)), "dim")

    def row(self, *cells) -> str:
        out = []
        for (_, w, a), cell in zip(self.cols, cells):
            text, colour = cell if isinstance(cell, tuple) else (cell, None)
            out.append(paint(fit(text, w, a), colour))
        return "  ".join(out)


def banner(title: str, width: int = 78) -> str:
    return "\n".join([paint("═" * width, "dim"), paint(f" {title}", "bold"), paint("═" * width, "dim")])


def kv(key: str, value, width: int = 16) -> str:
    return f"{paint(fit(key, width), 'dim')} {value}"
