"""What the owner typed on a book's own forms and has not saved yet (v0.34).

The listing form has kept its text since v0.33 (``listing_drafts``). This does the same for the forms that hold a
book's back cover text, and for the owner's own journal questions. A form's draft holds only the boxes that were
changed, each with what was saved in it at that time. So a box the owner never touched always shows the saved book,
and the app can tell when a changed box was saved again somewhere else.

A draft is never a book: nothing here touches a saved book, its files or its approval.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from kdp_autopilot.services import drafts
from kdp_autopilot.services.listing_drafts import _fits

DETAILS = "details-form:"  # the Book details of a made book: title, author, back cover text...
QUESTIONS = "questions-form:"  # the owner's own weekly questions of a designed journal
ANSWER = "journal-words:"  # Claude's answer with new words for a journal for the owner's own readers
FILES = "files-form:"  # Create a book, "Make the cover and book files"
COVER = "cover-form:"  # the cover design in Cover Studio
MADE_BOOK = (DETAILS, QUESTIONS)
Values = dict[str, Any]


@dataclass(frozen=True)
class Kept:
    changed: Values  # only the boxes that differ from the saved book
    was: Values  # what was saved in them when they were changed

    def stale(self, saved: Values) -> bool:
        """One of them was saved again after this was typed."""
        return any(self.was.get(name) != saved[name] for name in self.changed)


def changes(values: Values, saved: Values) -> Values:
    return {name: value for name, value in values.items() if value != saved[name]}


def encode(changed: Values, was: Values) -> str:
    return json.dumps({"now": changed, "was": {name: was[name] for name in changed}}, sort_keys=True,
                      ensure_ascii=False)


def decode(text: str, saved: Values, *, choices: dict[str, list] | None = None,
           limits: dict[str, tuple[float, float]] | None = None) -> Kept | None:
    """The changed boxes that this form still has and can still show; None when nothing of them is left."""
    try:
        data = json.loads(text)
        now, was = data["now"], data["was"]
        names = [n for n in saved if n in now]
    except (ValueError, KeyError, TypeError):
        return None
    if not isinstance(now, dict) or not isinstance(was, dict):
        return None
    out: Values = {}
    for name in names:
        value, options = now[name], (choices or {}).get(name)
        if options is not None:
            if isinstance(saved[name], list):  # several can be picked: those that still exist, in the owner's order
                if not isinstance(value, list):
                    continue
                value = [o for v in value for o in options if o == v]
            elif value in options and not isinstance(value, bool):
                value = options[options.index(value)]  # the option itself (an enum, say), not its stored name
            else:
                continue
        else:
            value = _fits(value, saved[name])
            if value is None:
                continue
        if limits and name in limits:
            low, high = limits[name]
            value = type(saved[name])(min(max(value, low), high))
        out[name] = value
    out = changes(out, saved)
    return Kept(out, {name: was.get(name) for name in out}) if out else None


def waiting(session: Session, *prefixes: str) -> set[str]:
    """The books with unsaved text on one of these forms."""
    return {name[len(p):] for name in drafts.draft_scopes(session) for p in prefixes if name.startswith(p)}


def forget_book(session: Session, book_id: str) -> None:
    """The book is deleted for good."""
    for prefix in (*MADE_BOOK, ANSWER):
        drafts.clear_draft(session, prefix + book_id)
