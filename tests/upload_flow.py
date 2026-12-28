"""Shared helper: one finished book of every kind, with a saved listing, ready to be looked through and approved."""

from __future__ import annotations

import io
import json
import random

from PIL import Image, ImageDraw

from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import PaperType
from kdp_autopilot.listing.coloring import ai_items, rights_items
from kdp_autopilot.services import coloring as cs
from kdp_autopilot.services import coloring_publishing as cp
from kdp_autopilot.services import designed_journals as dj
from kdp_autopilot.services import kdp_upload as ku
from kdp_autopilot.services import why_books as wbs
from tests import kdp_flow as kf
from tests.page_flow import look_through

WRITTEN, DESIGNED = "written", "designed"
KINDS = (WRITTEN, "coloring", "puzzle", "journal", DESIGNED, "why", "lessons", "facts", "wyr")
AUTHOR = "Ama Mensah"
JOURNAL_PLAN = {"months": 1, "weeks": 2, "front": ["welcome", "about_me"],
                "month_start": ["month_overview", "mood_tracker"], "week": ["weekly_reflection", "weekly_checkin"],
                "daily": "shift_log", "days": 5, "month_end": ["month_review"], "back": ["letter"], "notes": 2}


def picture(seed: int = 1) -> bytes:
    rng = random.Random(seed)
    img = Image.new("RGB", (1536, 1024), (rng.randrange(60, 200), rng.randrange(60, 200), 230))
    ImageDraw.Draw(img).ellipse([200, 200, 500, 500], fill=(240, 60, 60))
    out = io.BytesIO()
    img.save(out, "PNG")
    return out.getvalue()


def _why(factory, root) -> str:
    from tests import test_why_book as tw

    with session_scope(factory) as s:
        book_id = wbs.create_from_plan(s, tw.answer(tw.plan(4)), author=AUTHOR, subject="animals and space").id
    return _fill(factory, root, book_id)


def _page_book(factory, root, kind: str) -> str:
    from tests import test_page_books as tp

    with session_scope(factory) as s:
        book_id = wbs.create_from_plan(s, json.dumps(tp.plan(kind, 4)), author=AUTHOR, subject="everyday life",
                                       fmt=kind, paper=PaperType.PREMIUM_COLOR_WHITE).id
    return _fill(factory, root, book_id)


def _fill(factory, root, book_id: str) -> str:
    with session_scope(factory) as s:
        book = wbs.get(s, book_id)
        for i in range(len(wbs.pages(book))):
            wbs.set_picture(s, book, i, f"p{i}.png", picture(i), root)
            wbs.set_checked(s, book, i, True)
    return book_id


def _made(factory, root, kind: str) -> str:
    if kind == "why":
        return _why(factory, root)
    if kind in ("lessons", "facts", "wyr"):
        return _page_book(factory, root, kind)
    with session_scope(factory) as s:
        if kind == DESIGNED:
            return dj.create(s, preset="new_nurse", title="Shift by Shift", author=AUTHOR, plan=JOURNAL_PLAN,
                             paper=PaperType.STANDARD_COLOR_WHITE,
                             rng=random.Random(5)).id
        values = {"coloring": dict(title="Calm Patterns", styles=["mandala", "geometric"], designs=6),
                  "puzzle": dict(title="Animal Word Search", styles=["word_search", "sudoku", "maze"], level="easy",
                                 designs=9, trim_key="8.5x11", themes=["animals", "fruit"]),
                  "journal": dict(title="My Daily Planner", styles=["daily", "lined"], level="college", designs=30,
                                  trim_key="6x9")}[kind]
        return cs.create_book(s, kind=kind, author=AUTHOR, rng=random.Random(4), **values).id


def ready(factory, root, kind: str, **changes) -> str:
    """A book of this kind with every file made and a listing that passes. Returns its id."""
    if kind == WRITTEN:
        return kf.ready_book(factory, root)["project"]
    book_id = _made(factory, root, kind)
    with session_scope(factory) as s:
        cs.build_files(s, cs.get_book(s, book_id), root)
    with session_scope(factory) as s:
        data = cp.draft_for(s, book_id, root).listing
        update = {"rights_checklist": {k: True for k, _ in rights_items(cs.get_book(s, book_id).kind)},
                  "ai_checklist": {k: True for k, _ in ai_items(data.ai_text, data.ai_images)},
                  "description_confirmed": True, **changes}
        cp.save_listing(s, root, book_id, data.model_copy(update=update))
    return book_id


def approved(factory, root, kind: str, **changes) -> tuple[str, str]:
    """(book id, owner token) of a book the owner has looked through and approved."""
    book_id = ready(factory, root, kind, **changes)
    token = kf.owner_token(factory)
    look_through(factory, root, book_id, token)
    kf.fresh(factory, token)
    with session_scope(factory) as s:
        ku.service_for(s, book_id).approve(s, book_id, token, root)
    return book_id, token
