"""Upload and download safety helpers (used from Phase 2 on).

* Uploaded files are checked by extension, size and content before use.
* File names are sanitised before they are stored or shown.
* Text exported for spreadsheets is protected against formula injection.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import PurePath

MAX_FILENAME_LENGTH = 120
_UNSAFE = re.compile(r"[^A-Za-z0-9._ -]+")
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


class UploadError(ValueError):
    """The uploaded file was refused."""


@dataclass(frozen=True)
class CheckedUpload:
    filename: str  # sanitised
    text: str


def sanitize_filename(name: str, default: str = "file") -> str:
    """Return a safe file name: no folders, no control or odd characters, bounded length."""
    base = PurePath(str(name).replace("\\", "/")).name
    base = unicodedata.normalize("NFKD", base).encode("ascii", "ignore").decode("ascii")
    base = _UNSAFE.sub("_", base).strip(" ._")
    base = re.sub(r"_+", "_", base)
    if not base:
        base = default
    if len(base) > MAX_FILENAME_LENGTH:
        stem, dot, ext = base.rpartition(".")
        if dot and len(ext) <= 10:
            base = stem[: MAX_FILENAME_LENGTH - len(ext) - 1] + "." + ext
        else:
            base = base[:MAX_FILENAME_LENGTH]
    return base


def check_text_upload(
    name: str,
    data: bytes,
    *,
    allowed_extensions: Iterable[str],
    max_bytes: int,
) -> CheckedUpload:
    """Validate an uploaded text file and decode it as UTF-8."""
    safe = sanitize_filename(name)
    allowed = {e.lower().lstrip(".") for e in allowed_extensions}
    ext = safe.rpartition(".")[2].lower() if "." in safe else ""
    if ext not in allowed:
        raise UploadError(f"Only {', '.join('.' + e for e in sorted(allowed))} files are accepted")
    if not data:
        raise UploadError("The file is empty")
    if len(data) > max_bytes:
        raise UploadError(f"The file is larger than {max_bytes // 1024} KB")
    if b"\x00" in data:
        raise UploadError("The file contains binary data and is not a text file")
    if data[:4] == b"PK\x03\x04":
        raise UploadError("This looks like an Excel or zip file. Save it as CSV first")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise UploadError("The file is not UTF-8 text. Save it as 'CSV UTF-8'") from None
    return CheckedUpload(filename=safe, text=text)


def spreadsheet_safe(value: object) -> object:
    """Prefix text that a spreadsheet would run as a formula with an apostrophe."""
    if isinstance(value, str) and value.startswith(_FORMULA_PREFIXES):
        return "'" + value
    return value
