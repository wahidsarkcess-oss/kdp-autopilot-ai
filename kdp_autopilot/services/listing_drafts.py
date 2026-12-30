"""What the owner typed on the listing form and has not saved yet (v0.33).

The form's boxes are kept together as one draft per book (``services/drafts.py``), so they are private to the
signed-in owner and part of backups and of the online copy like any other draft. A draft is never a listing: it is
not checked, not counted by an approval, and becomes a listing only when the owner presses *Check and save listing*.

``base`` says what the text was typed on: the saved listing's number and a short fingerprint of the book. When it no
longer matches, the text still comes back, with a warning.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from kdp_autopilot.services import drafts

SCOPE = "listing-form:"
TICKS = ("rights", "ai")  # the owner's own statements: brought back only while nothing they are about has changed
Values = dict[str, Any]


def scope(book_id: str) -> str:
    return SCOPE + book_id


def encode(values: Values) -> str:
    return json.dumps(values, sort_keys=True, ensure_ascii=False)


def make_base(listing_no: int | None, facts: Any) -> str:
    """The saved listing (0 for none) and a fingerprint of the book facts the form was drawn from."""
    digest = hashlib.sha256(json.dumps(facts, sort_keys=True, default=str).encode()).hexdigest()[:12]
    return f"{listing_no or 0}:{digest}"


def base_listing(base: str | None) -> int | None:
    number = (base or "").partition(":")[0]
    return int(number) if number.isdigit() else None


def _fits(value: Any, like: Any) -> Any:
    """``value`` as the same kind of thing as ``like``, or None when it is something else."""
    if isinstance(like, bool):
        return value if isinstance(value, bool) else None
    if isinstance(like, (int, float)):
        return type(like)(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None
    if isinstance(like, str):
        return value if isinstance(value, str) else None
    if isinstance(like, list):
        return value if isinstance(value, list) and all(isinstance(x, str) for x in value) else None
    if isinstance(like, dict):
        return ({k: v for k, v in value.items() if isinstance(v, bool)} if isinstance(value, dict) else None)
    return None


def decode(text: str, baseline: Values, *, choices: dict[str, list] | None = None,
           limits: dict[str, tuple[float, float]] | None = None) -> Values | None:
    """The kept boxes, on top of ``baseline`` for any box the draft lacks or holds something unusable for (the
    rules may have changed since). None when the text is not a kept form at all."""
    try:
        data = json.loads(text)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    out = dict(baseline)
    for name, like in baseline.items():
        value = _fits(data.get(name), like)
        if value is None or (choices and name in choices and value not in choices[name]):
            continue
        if limits and name in limits:
            low, high = limits[name]
            value = type(like)(min(max(value, low), high))
        if isinstance(like, list):  # the keyword boxes: as many as the form has
            value = (value + [""] * len(like))[:len(like)]
        out[name] = value
    return out


def waiting(session: Session) -> dict[str, datetime]:
    """Every book with listing text that was typed and not saved: book id -> when it was kept."""
    out = {}
    for name in drafts.draft_scopes(session):
        if name.startswith(SCOPE) and (draft := drafts.load_draft(session, name)) is not None:
            out[name[len(SCOPE):]] = draft.saved_at
    return out
