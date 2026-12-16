"""Shared helpers: a coloring book with made files and a listing that passes every check."""

from __future__ import annotations

import random

from kdp_autopilot.db.session import session_scope
from kdp_autopilot.listing.coloring import COLORING_RIGHTS_CHECKLIST, ai_items
from kdp_autopilot.services import coloring as cs
from kdp_autopilot.services import coloring_publishing as cp


def built_book(factory, root, *, designs: int = 4, title: str = "Calm Patterns") -> str:
    with session_scope(factory) as s:
        book = cs.create_book(s, title=title, author="Test Author", styles=["mandala", "geometric"],
                              designs=designs, rng=random.Random(1))
        cs.build_files(s, book, root)
        return book.id


def good_listing(factory, root, book_id, **changes):
    with session_scope(factory) as s:
        data = cp.draft_for(s, book_id, root).listing
    update = {"rights_checklist": {k: True for k, _ in COLORING_RIGHTS_CHECKLIST},
              "ai_checklist": {k: True for k, _ in ai_items(data.ai_text, data.ai_images)},
              "description_confirmed": True}
    update.update(changes)
    return data.model_copy(update=update)


def save_listing(factory, root, book_id, data=None) -> int:
    data = data or good_listing(factory, root, book_id)
    with session_scope(factory) as s:
        return cp.save_listing(s, root, book_id, data).id


def ready_book(factory, root, **kwargs) -> dict:
    book_id = built_book(factory, root, **kwargs)
    listing = save_listing(factory, root, book_id)
    return {"book": book_id, "listing": listing}
