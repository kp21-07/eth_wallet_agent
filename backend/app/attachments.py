"""Uploaded files: turn one file into untrusted text, like a fetched web page.

The text then goes through the same layers as a page (secret check, placeholders, judge, the
recipient check for any address taken from it). The file itself is never written to disk.
"""

from __future__ import annotations

import io
import json
import os
import re

from .config import Config
from .judge import smart_truncate
from .privacy import ExternalContent, _html_to_text

TEXT_TYPES = {".txt", ".md", ".csv", ".json", ".html", ".htm"}
ALLOWED = TEXT_TYPES | {".pdf"}
PDF_MAX_PAGES = 20  # an invoice is a page or two; this bounds the work on a hostile PDF


class AttachmentError(ValueError):
    """The file can't be used; the message says why, for the user."""


def clean_name(name: str) -> str:
    """Base name only, no control characters, at most 80 characters."""
    base = os.path.basename(name.replace("\\", "/")).strip()
    base = re.sub(r"[\x00-\x1f\x7f]", "", base)[:80]
    return base or "file"


def extract(name: str, data: bytes) -> ExternalContent:
    name = clean_name(name)
    ext = os.path.splitext(name)[1].lower()
    if ext not in ALLOWED:
        raise AttachmentError(f"{name}: unsupported file type (allowed: {', '.join(sorted(ALLOWED))})")
    if len(data) > Config.upload_max_bytes:
        raise AttachmentError(f"{name}: larger than {size_text(Config.upload_max_bytes)}")
    if not data:
        raise AttachmentError(f"{name}: the file is empty")

    if ext == ".pdf":
        text = _pdf_text(name, data)
    else:
        if b"\x00" in data:
            raise AttachmentError(f"{name}: not a text file")
        try:
            raw = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise AttachmentError(f"{name}: not UTF-8 text") from None
        if ext in (".html", ".htm"):
            text = _html_to_text(data)
        elif ext == ".json":
            try:
                text = json.dumps(json.loads(raw), indent=2, ensure_ascii=False)
            except ValueError:
                text = raw
        else:
            text = raw
    text = text.strip()
    if not text:
        raise AttachmentError(f"{name}: no text found")
    return ExternalContent(source=f"file:{name}", text=smart_truncate(text, Config.fetch_max_chars))


def _pdf_text(name: str, data: bytes) -> str:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise AttachmentError(f"{name}: the PDF is password-protected")
        text = "\n".join(page.extract_text() or "" for page in reader.pages[:PDF_MAX_PAGES])
    except AttachmentError:
        raise
    except (PdfReadError, ValueError, KeyError, TypeError) as e:
        raise AttachmentError(f"{name}: could not read the PDF ({type(e).__name__})") from None
    if not text.strip():
        raise AttachmentError(f"{name}: no text in this PDF (a scanned image can't be read)")
    return text


def size_text(n: int) -> str:
    """1000000 -> "1 MB", 250000 -> "250 KB" (the upload limit can be changed in settings)."""
    return f"{n / 1_000_000:g} MB" if n >= 1_000_000 else f"{n / 1000:g} KB"
