"""Tracing books: ready-made workbooks of lines, shapes, letters, numbers and first words for young children.

A tracing book is a ``ColoringBook`` with kind "tracing". Its ``options_json`` holds the ready-made book it started
from and the parts in it; its pages follow from those. Everything after the pages (files, listing, page check,
approval, "Put it on KDP", sales) is the same as for every other book the app makes, through ``services.coloring``
and ``services.coloring_publishing``.
"""

from __future__ import annotations

import io
import json
import random

from sqlalchemy.orm import Session

from kdp_autopilot.db.models import ColoringBook
from kdp_autopilot.domain.enums import PaperType
from kdp_autopilot.makers.kinds import TRACING, get_kind
from kdp_autopilot.makers.tracing import book as tb
from kdp_autopilot.makers.tracing import cover as tc
from kdp_autopilot.makers.tracing import pages as pg
from kdp_autopilot.makers.tracing import plans
from kdp_autopilot.production.cover import CoverDesign
from kdp_autopilot.production.kdp_specs import CoverGeometry, KdpSpec, TrimSize
from kdp_autopilot.services import coloring as cs
from kdp_autopilot.services.audit import record_audit

ENGINE_VERSION = tb.ENGINE_VERSION
COVER_STYLE = "pictures"  # a tracing book's cover has one layout; its color is the palette


def is_tracing(book: ColoringBook) -> bool:
    return book.kind == TRACING


def preset_of(book: ColoringBook) -> plans.Preset:
    return plans.get_preset(json.loads(book.options_json)["ready_made"])


def parts_of(book: ColoringBook) -> tuple[str, ...]:
    return tuple(json.loads(book.options_json)["parts"])


def _save_parts(book: ColoringBook, preset: plans.Preset, parts) -> None:
    picked = tuple(parts or ())
    unknown = [p for p in picked if p not in plans.PARTS]
    if unknown:
        raise cs.ColoringError("Unknown part: " + ", ".join(map(str, unknown)))
    if not picked:
        raise cs.ColoringError("Pick at least one part.")
    picked = plans.ordered(picked)
    pages = plans.content_pages(picked)
    total = tb.page_count_for(len(pages))[0]
    if total < 24:
        raise cs.ColoringError(f"These parts make a book of {total} pages, and KDP prints from 24. Add another part.")
    book.options_json = json.dumps({"ready_made": preset.key, "parts": list(picked)})
    book.styles_json = json.dumps(list(picked))
    cs._set_pages(book, [cs.PageDesign(part, 0, page) for part, page in pages])


def create(session: Session, *, preset: str, author: str, title: str | None = None, subtitle: str | None = None,
           trim_key: str | None = None, parts=None, actor: str = cs.OWNER, rng: random.Random | None = None) -> ColoringBook:
    """A new tracing book from a ready-made one. Only the author name has to be typed."""
    info = get_kind(TRACING)
    try:
        ready = plans.get_preset(preset)
    except ValueError as exc:
        raise cs.ColoringError(str(exc)) from None
    trim_key = trim_key or info.trims[0]
    cs._check_choices(cs.load_spec(session), styles=ready.parts[:1], level=info.default_level, trim_key=trim_key,
                      paper=PaperType.BW_WHITE, kind=TRACING)
    book = ColoringBook(
        title=cs._clean(ready.title if title is None else title, 200, "title", True),
        subtitle=cs._clean(ready.subtitle if subtitle is None else subtitle, 250, "subtitle", False),
        author=cs._clean(author, 120, "author name", True), level=info.default_level, trim_key=trim_key,
        paper=PaperType.BW_WHITE, styles_json="[]", pages_json="[]", engine_version=ENGINE_VERSION,
        cover_style=COVER_STYLE, cover_seed=1, cover_palette=ready.look, kind=TRACING)
    _save_parts(book, ready, ready.parts if parts is None else parts)
    session.add(book)
    session.flush()
    record_audit(session, cs._act(book, "book_created"), actor=actor, entity_type="coloring_book", entity_id=book.id,
                 details={"pages": len(cs.pages_of(book)), "ready_made": ready.key, "trim": trim_key})
    return book


def set_parts(session: Session, book: ColoringBook, parts, *, actor: str = cs.OWNER) -> ColoringBook:
    before = parts_of(book)
    _save_parts(book, preset_of(book), parts)
    if parts_of(book) != before:
        cs._changed(book)
        record_audit(session, cs._act(book, "parts_changed"), actor=actor, entity_type="coloring_book", entity_id=book.id,
                     details={"parts": list(parts_of(book))})
    return book


def set_cover(session: Session, book: ColoringBook, *, look: str, actor: str = cs.OWNER) -> ColoringBook:
    if look not in tc.LOOKS:
        raise cs.ColoringError(f"Unknown cover color '{look}'.")
    if look != book.cover_palette:
        book.cover_palette = look
        cs._changed(book)
        record_audit(session, cs._act(book, "cover_changed"), actor=actor, entity_type="coloring_book", entity_id=book.id,
                     details={"color": look})
    return book


# --------------------------------------------------------------------------------- drawing

def content(book: ColoringBook) -> tb.TracingContent:
    return tb.TracingContent(cs._book_text(book), preset_of(book), parts_of(book))


def page_png(spec: KdpSpec, book: ColoringBook, page: int, width_px: int = 300) -> bytes:
    """A picture of one printed page (0 is the title page), margins included."""
    total = tb.page_count_for(len(cs.pages_of(book)))[0]
    if not 0 <= page < total:
        raise cs.ColoringError("That page number does not exist.")
    image = tb.page_image(content(book), spec, trim=spec.trim(book.trim_key), page=page, width_px=width_px)
    out = io.BytesIO()
    image.save(out, format="PNG", optimize=True)
    return out.getvalue()


def render_interior(path, book: ColoringBook, spec: KdpSpec, trim: TrimSize):
    return tb.render_interior(path, content(book), spec, trim=trim, paper=book.paper)


_CONTENTS = {
    plans.LINES: "straight and slanting lines", plans.CURVES: "curves, waves and loops", plans.SHAPES: "shapes",
    plans.CAPITALS: "capital letters A to Z", plans.SMALL: "small letters a to z", plans.NUMBERS: "numbers 0 to 10",
    plans.TEENS: "numbers 11 to 20", plans.MATCHING: "letter matching", plans.WORDS: "first words",
    plans.WORD_PAGES: "36 first words", plans.WRITING: "a first writing page"}


def contents(parts) -> list[str]:
    """What is in the book, in a few words for each part ("numbers 0 to 20" when both number parts are in it)."""
    keys = plans.ordered(tuple(parts))
    out = [_CONTENTS[k] for k in keys]
    if plans.NUMBERS in keys and plans.TEENS in keys:
        out[keys.index(plans.NUMBERS)] = "numbers 0 to 20"
        out.pop(keys.index(plans.TEENS))
    return out


def default_back_text(book: ColoringBook) -> str:
    low, high = preset_of(book).ages
    inside = cs._join(contents(parts_of(book)))
    return (f"Learning to write starts with one small line.\n"
            f"Inside: {inside}.\n"
            f"Dots and arrows show where to start and which way to go, and there are friendly pictures to color. The "
            f"steps get a little harder from page to page. Made for ages {low} to {high}, at home or in class.")


def cover_words(book: ColoringBook) -> CoverDesign:
    return CoverDesign(title=book.title, subtitle=book.subtitle, author=book.author,
                       back_text=book.back_text or default_back_text(book), font_key=cs.FONT_KEY)


def cover_png(spec: KdpSpec, book: ColoringBook, width_px: int = 360) -> bytes:
    trim = spec.trim(book.trim_key)
    return tc.png(tc.front_image(cover_words(book), preset_of(book), tc.get_look(book.cover_palette), trim.width_in,
                                 trim.height_in, width_px))


def sample_keys(parts) -> list[str]:
    """Three practice pages from different places in the book, for the back cover and the Tracing book page."""
    favorites = ("waves", "bee_path", "stars", "capital:C", "small:b", "number:4", "teen:15", "trace_words", "word:cat",
                 "word:fish", "word:cake", "squares", "missing_letters")
    keys = [page for _, page in plans.content_pages(tuple(parts))]
    picked = [k for k in favorites if k in keys]
    if len(picked) > 3:  # the first, one from the middle and the last, so the steps show
        picked = [picked[0], picked[len(picked) // 2], picked[-1]]
    picked += [k for k in keys if k not in picked][: 3 - len(picked)]
    return picked


def back_pages(parts) -> list[pg.PageFn]:
    return [pg.page(k) for k in sample_keys(parts)]


def render_cover(path, book: ColoringBook, spec: KdpSpec, geometry: CoverGeometry):
    return tc.render_full_cover(path, cover_words(book), preset_of(book), tc.get_look(book.cover_palette),
                                back_pages(parts_of(book)), spec, geometry)


def front_png(spec: KdpSpec, book: ColoringBook) -> bytes:
    trim = spec.trim(book.trim_key)
    return tc.front_png(cover_words(book), preset_of(book), tc.get_look(book.cover_palette), spec, trim.width_in,
                        trim.height_in)


def last_author(session: Session) -> str:
    """The author name of the newest book the app made, so it needs no typing again ("" when there is none)."""
    books = cs.list_books(session)
    return books[0].author if books else ""
