"""Reading the case folders (tests/<suite>_tests/*.json).

The files are JSON with // comments (the descriptions for the reader), in one of two shapes:
  {"<category>": [case, ...], ...}   cases grouped by category: the category is put back on each case
  [case, ...]                        a plain list: `key`, if given, is set to the file name
Optional fields left out for readability get their default back.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parents[1]
DEFAULTS = {"external": [], "notes": ""}
_STRING_OR_COMMENT = re.compile(r'"(?:\\.|[^"\\])*"|//[^\n]*')


def read(path: Path):
    text = path.read_text(encoding="utf-8")
    return json.loads(_STRING_OR_COMMENT.sub(lambda m: m[0] if m[0][0] == '"' else "", text))


def load(folder: str, files: list[str], key: str | None = "category", defaults: dict = DEFAULTS,
         other: tuple[str, ...] = ()) -> list[dict]:
    """The cases of `folder`, file by file in the given order. Every .json in it must be listed,
    in `files` or in `other` (data files that hold no cases)."""
    found = {p.stem for p in (TESTS_DIR / folder).glob("*.json")} - set(other)
    assert found == set(files), f"{folder}: files {sorted(found)} != expected {sorted(files)}"
    cases = []
    for stem in files:
        doc = read(TESTS_DIR / folder / f"{stem}.json")
        if isinstance(doc, dict):
            cases += [{**defaults, **c, key: group} for group, cs in doc.items() for c in cs]
        else:
            cases += [{**defaults, **c, **({key: stem} if key else {})} for c in doc]
    return cases
