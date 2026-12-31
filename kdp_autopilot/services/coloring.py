"""Book makers: pattern coloring books, puzzle books and journals or planners, all drawn by the app itself.

The three kinds share one record (``ColoringBook``, its ``kind`` says which), these functions and the KDP
steps after them. What differs per kind (page types, levels, sizes, words) is in ``kdp_autopilot.makers.kinds``.
The notes below describe coloring books; puzzle books store (puzzle type, seed, word theme) per page and
journals store the page type per page.

The owner picks pattern styles, a detail level, how many designs, the trim size
and the paper, and types the title and author. Each design page is stored as a
(style, seed) pair; the pattern engine redraws it identically from those two
values, so "New design" on one page just picks a new seed.

"Make the book files" writes, into ``<data_dir>/coloring/<book id>/``:

* the print interior PDF (one design per right-hand page, blank backs),
* the full paperback cover PDF (back, spine and front, with bleed),
* the front cover PNG (for the listing and the owner's own use).

Each file's SHA-256 is recorded so a later download can tell when a file on
disk was changed or lost. The app never uploads anything to KDP; the owner
publishes the files themselves.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import random
import re
import shutil
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from kdp_autopilot.coloring.book import (
    BAND_COLORS,
    PALETTES,
    ColoringContent,
    FileCheck,
    PageDesign,
    check_files,
    colored_art,
    design_size,
    page_count_for,
    render_interior,
)
from kdp_autopilot.coloring.patterns import ENGINE_VERSION, LEVELS, STYLE_KEYS, STYLES, draw_design, new_seed
from kdp_autopilot.coloring.scene import render_image
from kdp_autopilot.db.models import ColoringBook, MakerIdentifier
from kdp_autopilot.factory.guards import is_stand_in
from kdp_autopilot.makers import journal_book as jb
from kdp_autopilot.makers import large_print as lp
from kdp_autopilot.makers import puzzle_book as pb
from kdp_autopilot.makers import puzzles as pz
from kdp_autopilot.makers import wordlists
from kdp_autopilot.makers.drawing import render_png
from kdp_autopilot.makers.kinds import COLORING, JOURNAL, KINDS, PAGE_KINDS, PUZZLE, TRACING, KindInfo, get_kind
from kdp_autopilot.makers.layout import BookText, live_size
from kdp_autopilot.domain.enums import CheckStatus, CoverTemplate, PaperType
from kdp_autopilot.production.cover import CoverDesign, front_cover_files, preview_png, render_full_cover
from kdp_autopilot.production.fonts import get_family
from kdp_autopilot.production.kdp_specs import KdpSpec, TrimSize, cover_geometry
from kdp_autopilot.services import book_covers as bc
from kdp_autopilot.services.audit import record_audit
from kdp_autopilot.services.production import load_spec

OWNER = "owner"
FILES_DIR = "coloring"
DEFAULT_DESIGNS = 30
DEFAULT_LEVEL = "medium"
FONT_KEY = "vera"  # the older lettering; see services.book_covers for the newer one
# Trim sizes that suit coloring books, largest first. Only those in the KDP size data are offered.
COLORING_TRIMS = KINDS[COLORING].trims
# Coloring books are black ink on white paper. Cream paper is offered too; color paper would only cost more.
COLORING_PAPERS = KINDS[COLORING].papers
MIN_CUSTOM_WORDS, MAX_CUSTOM_WORDS = 6, 300
MAX_OWN_LISTS, MAX_LIST_WORDS = 100, 60
MAZE_ANSWERS = 2  # in build_json: 2 since the answers show the very mazes of the book (v0.30)
FILE_KINDS = {
    "interior": ("interior.pdf", "application/pdf", "Print interior (PDF)"),
    "cover": ("cover.pdf", "application/pdf", "Full paperback cover (PDF)"),
    "front": ("front-cover.png", "image/png", "Front cover picture (PNG)"),
}
STYLE_LABELS = {s.key: s.label for s in STYLES}
LEVEL_LABELS = {lv.key: lv.label for lv in LEVELS}


class ColoringError(ValueError):
    """A request was refused (shown to the owner as is)."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


# --------------------------------------------------------------------------------- choices

def kind_of(book: ColoringBook) -> KindInfo:
    return get_kind(getattr(book, "kind", None))


def offered_trims(spec: KdpSpec, kind: str = COLORING) -> list[TrimSize]:
    keys = {t.key: t for t in spec.trim_sizes}
    return [keys[k] for k in get_kind(kind).trims if k in keys]


def _check_choices(spec: KdpSpec, *, styles, level, trim_key, paper, kind: str = COLORING,
                   designed: bool = False) -> tuple[str, ...]:
    info = get_kind(kind)
    known = dict(info.designed_styles if designed else info.styles)
    what = {COLORING: "pattern style", PUZZLE: "puzzle type"}.get(info.key, "page type")
    styles = tuple(dict.fromkeys(s for s in styles if s))
    if not styles:
        raise ColoringError(f"Pick at least one {what}.")
    unknown = [s for s in styles if s not in known]
    if unknown:
        raise ColoringError(f"Unknown {what}: " + ", ".join(unknown))
    if level not in info.level_labels:
        raise ColoringError(f"Unknown {info.level_word.lower()} '{level}'.")
    if trim_key not in {t.key for t in offered_trims(spec, info.key)}:
        raise ColoringError(f"Trim size '{trim_key}' is not offered for {info.plural.lower()}.")
    if paper not in info.papers + (info.designed_papers if designed else ()):
        if info.key in PAGE_KINDS and PaperType.BW_WHITE not in info.papers:
            raise ColoringError(f"{info.plural} are printed in color: choose standard or premium color paper.")
        raise ColoringError(f"{info.plural} use black-and-white paper (white or cream).")
    return styles


def _clean(text: str | None, limit: int, what: str, required: bool) -> str | None:
    value = " ".join((text or "").split())
    if required and not value:
        raise ColoringError(f"The {what} is required.")
    if len(value) > limit:
        raise ColoringError(f"The {what} can be up to {limit} characters.")
    if what == "author name" and is_stand_in(value):
        raise ColoringError(f'"{value}" would be printed on the cover. Type your own name or a pen name.')
    return value or None


def _check_count(count: int, kind: str = COLORING) -> int:
    info = get_kind(kind)
    try:
        count = int(count)
    except (TypeError, ValueError):
        raise ColoringError(f"The number of {info.items} must be a whole number.") from None
    if not info.min_count <= count <= info.max_count:
        raise ColoringError(f"A {info.name} can have {info.min_count} to {info.max_count} {info.items}.")
    return count


def style_label(book: ColoringBook, style: str) -> str:
    return kind_of(book).style_labels.get(style, style)


def level_label(book: ColoringBook) -> str:
    return kind_of(book).level_labels.get(book.level, book.level)


# --------------------------------------------------------------------------------- word search options

def is_large_print(book: ColoringBook) -> bool:
    """A puzzle book set in large print (v0.30). Kept with the word lists, so the database stays as it was."""
    if book.kind != PUZZLE or not getattr(book, "options_json", None):
        return False
    return json.loads(book.options_json).get("print") == "large"


def _puzzle_options(themes: list[str], words: list[str], large: bool) -> str:
    return json.dumps({"themes": themes, "custom_words": words, **({"print": "large"} if large else {})})


def _check_large_print(kind: str, large: bool, trim_key: str) -> None:
    if large and kind != PUZZLE:
        raise ColoringError("Only puzzle books can be set in large print.")
    if large and trim_key not in lp.TRIMS:
        sizes = " or ".join(t.replace("x", " x ") for t in lp.TRIMS)
        raise ColoringError(f"Large print needs a bigger page. Choose {sizes} in, or normal print.")


def _check_words_fit(themes: list[str], words: list[str], styles, level: str, large: bool) -> None:
    """Own words longer than the grid is wide can't be hidden in it."""
    if "word_search" in styles:
        size = pz.word_search_level(level, large).size
        short = [n[0] for row in words if (n := wordlists.named(row)) and sum(len(w) <= size for w in n[1]) < MIN_CUSTOM_WORDS]
        if short:
            raise ColoringError(f"This grid takes words of up to {size} letters. These lists need more short words, so that at least "
                                f"{MIN_CUSTOM_WORDS} of each fit: {', '.join(short[:8])}" + ("…" if len(short) > 8 else "."))
    if wordlists.CUSTOM not in themes or "word_search" not in styles:
        return
    size = pz.word_search_level(level, large).size
    fit = [w for w in words if len(w) <= size]
    if len(fit) < MIN_CUSTOM_WORDS:
        raise ColoringError(f"This grid takes words of up to {size} letters, and only {len(fit)} of your own words fit. "
                            f"Add shorter words, so that at least {MIN_CUSTOM_WORDS} fit"
                            + (", or choose normal print." if large else ", or choose a harder level."))


def options_of(book: ColoringBook) -> dict:
    data = json.loads(book.options_json) if getattr(book, "options_json", None) else {}
    return {"themes": list(data.get("themes") or [wordlists.THEME_KEYS[0]]),
            "custom_words": list(data.get("custom_words") or [])}


def word_lists_prompt(topic: str, lists: int, *, longest: int = 12, words: int = 20, readers: str = "") -> str:
    """A prompt for a free Claude chat that answers with named lists ``_check_lists`` can read."""
    return f"""Make the word lists for a word search book.

Topic of the book: {" ".join(topic.split())[:200] or "(general interest)"}
Who solves it: {" ".join(readers.split())[:200] or "adults who enjoy word searches"}

Write exactly {lists} lists. Each list is one puzzle with its own theme inside the topic, so that no two puzzles feel the same. Go from familiar themes to more surprising ones.

Rules
1. Each list has {words} words. Every word clearly belongs to its theme, is spelled correctly and is known to these readers.
2. Each word has 4 to {longest} letters, A to Z only: no numbers, hyphens, apostrophes or accents. A name of two words is fine when it has at most {longest} letters together.
3. Don't use a word in more than one list. Inside a list, no word may hold another word of the list (not CAR and CARPET), and don't give both the singular and the plural.
4. Theme names have at most 32 characters and no colon.
5. No brand names, characters from films, books or games, song titles, or names of living people. Nothing offensive in any reading.

Answer with the {lists} lists only, one on each line, exactly like this:
Theme name: word, word, word
"""


def lists_text(custom_words: list[str]) -> str:
    """The own words as the owner types them: named lists on their own lines, loose words with commas."""
    if any(":" in w for w in custom_words):
        return "\n".join(f"{n[0]}: {', '.join(n[1])}" for w in custom_words if (n := wordlists.named(w)))
    return ", ".join(custom_words)


def _check_lists(text: str) -> tuple[list[str], list[str]]:
    """Named lists ("Famous rivers: Nile, Volta"): the word searches take them in turn, one list for each puzzle."""
    rows, dropped = wordlists.read_named(text)
    if dropped:
        raise ColoringError("These can't go in a word search (letters only, 3 to 14 letters; a list name has up to 40 characters): "
                            + ", ".join(dropped[:10]))
    named = [wordlists.named(row) for row in rows]
    if len(named) > MAX_OWN_LISTS:
        raise ColoringError(f"You can add up to {MAX_OWN_LISTS} lists.")
    short = [name for name, words in named if len(words) < MIN_CUSTOM_WORDS]
    if short:
        raise ColoringError(f"Each list needs at least {MIN_CUSTOM_WORDS} words. Too short: " + ", ".join(short[:8]))
    long = [name for name, words in named if len(words) > MAX_LIST_WORDS]
    if long:
        raise ColoringError(f"A list can have up to {MAX_LIST_WORDS} words. Too long: " + ", ".join(long[:8]))
    return [wordlists.OWN_LIST + name for name, _ in named], rows


def list_hints(book: ColoringBook) -> list[str]:
    """What the owner may want to change in their named lists: words that stand in more than one of them."""
    named = [n for row in options_of(book)["custom_words"] if (n := wordlists.named(row))]
    where: dict[str, list[str]] = {}
    for name, words in named:
        for word in words:
            where.setdefault(word, []).append(name)
    twice = {w: names for w, names in where.items() if len(names) > 1}
    if not twice:
        return []
    shown = "; ".join(f"{w} ({', '.join(names)})" for w, names in list(twice.items())[:6])
    return [f"{len(twice)} word(s) stand in more than one list: {shown}{'…' if len(twice) > 6 else '.'}"]


def _theme_order(themes: list[str], rng: random.Random) -> list[str]:
    order = list(themes)
    if not any(t.startswith(wordlists.OWN_LIST) for t in order):  # the owner's lists stay in the order they were given
        rng.shuffle(order)
    return order


def _check_options(themes, custom_words) -> tuple[list[str], list[str]]:
    themes = list(dict.fromkeys(t for t in (themes or []) if t))
    raw = custom_words or ""
    text = "\n".join(raw) if isinstance(raw, (list, tuple)) else raw
    if ":" in text:
        return _check_lists(text)
    themes = [t for t in themes if not t.startswith(wordlists.OWN_LIST)]
    words, dropped = wordlists.clean_words(custom_words or "")
    if dropped:
        raise ColoringError("These words can't go in a word search (use letters only, 3 to 14 letters): "
                            + ", ".join(dropped[:10]))
    if len(words) > MAX_CUSTOM_WORDS:
        raise ColoringError(f"You can add up to {MAX_CUSTOM_WORDS} of your own words.")
    if words and wordlists.CUSTOM not in themes:
        themes.append(wordlists.CUSTOM)
    if wordlists.CUSTOM in themes and len(words) < MIN_CUSTOM_WORDS:
        raise ColoringError(f"Add at least {MIN_CUSTOM_WORDS} of your own words, or untick 'Your own words'.")
    unknown = [t for t in themes if t != wordlists.CUSTOM and t not in wordlists.THEMES]
    if unknown:
        raise ColoringError("Unknown word list: " + ", ".join(unknown))
    if not themes:
        raise ColoringError("Pick at least one word list for the word searches.")
    return themes, words


# --------------------------------------------------------------------------------- pages

def styles_of(book: ColoringBook) -> tuple[str, ...]:
    return tuple(json.loads(book.styles_json))


def pages_of(book: ColoringBook) -> list[PageDesign]:
    return [PageDesign(p["style"], int(p["seed"]), p.get("theme")) for p in json.loads(book.pages_json)]


def _set_pages(book: ColoringBook, pages: list[PageDesign]) -> None:
    book.pages_json = json.dumps([{"style": p.style, "seed": p.seed, **({"theme": p.theme} if p.theme else {})}
                                  for p in pages])


def _style_cycle(styles: tuple[str, ...], count: int, rng: random.Random, start: int = 0) -> list[str]:
    # Styles take turns so a mixed book never runs several pages of one style in a row.
    order = list(styles)
    rng.shuffle(order)
    return [order[(start + i) % len(order)] for i in range(count)]


def _fresh_pages(styles: tuple[str, ...], count: int, rng: random.Random, start: int = 0, *,
                 kind: str = COLORING, themes: list[str] | None = None) -> list[PageDesign]:
    if kind == JOURNAL:
        # Journals come in sections (all the lined pages, then all the planner pages...), in the order chosen.
        return [PageDesign(style, 0) for style in jb.section_pages(styles, count)]
    pages = []
    theme_order = _theme_order(themes or [wordlists.THEME_KEYS[0]], rng)
    searches = 0
    for style in _style_cycle(styles, count, rng, start):
        theme = None
        if kind == PUZZLE and style == "word_search":
            theme = theme_order[(start + searches) % len(theme_order)]
            searches += 1
        pages.append(PageDesign(style, new_seed(rng), theme))
    return pages


def _act(book: ColoringBook, what: str) -> str:
    """Audit action name: "coloring.files_made", "puzzle.files_made", "journal.files_made"."""
    return f"{kind_of(book).key}.{what}"


# --------------------------------------------------------------------------------- books

def create_book(session: Session, *, title: str, author: str, subtitle: str | None = None,
                styles=None, level: str | None = None, designs: int | None = None,
                trim_key: str | None = None, paper: PaperType = PaperType.BW_WHITE, actor: str = OWNER,
                rng: random.Random | None = None, kind: str = COLORING, themes=None,
                custom_words=None, large_print: bool = False) -> ColoringBook:
    info = get_kind(kind)
    if info.key in PAGE_KINDS:
        raise ColoringError(f"A {info.name} starts from its plan: open the Why book page.")
    if info.key == TRACING:
        raise ColoringError("A tracing book starts from a ready-made one: open the Tracing book page.")
    styles = info.default_styles if styles is None else styles
    level = level or info.default_level
    trim_key = trim_key or info.trims[0]
    spec = load_spec(session)
    styles = _check_choices(spec, styles=styles, level=level, trim_key=trim_key, paper=paper, kind=info.key)
    _check_large_print(info.key, large_print, trim_key)
    count = _check_count(info.default_count if designs is None else designs, info.key)
    options = None
    picked_themes = None
    if info.key == PUZZLE:
        picked_themes, words = _check_options(themes or [wordlists.THEME_KEYS[0]], custom_words)
        _check_words_fit(picked_themes, words, styles, level, large_print)
        options = _puzzle_options(picked_themes, words, large_print)
    rng = rng or random.SystemRandom()
    book = ColoringBook(
        title=_clean(title, 200, "title", True), subtitle=_clean(subtitle, 250, "subtitle", False),
        author=_clean(author, 120, "author name", True), level=level, trim_key=trim_key, paper=paper,
        styles_json=json.dumps(list(styles)), pages_json="[]", engine_version=ENGINE_VERSION,
        cover_style=bc.DEFAULT_LAYOUT[info.key], cover_seed=new_seed(rng), cover_palette=bc.DEFAULT_COLORS[info.key],
        kind=info.key,
        options_json=options,
    )
    _set_pages(book, _fresh_pages(styles, count, rng, kind=info.key, themes=picked_themes))
    session.add(book)
    session.flush()
    details = {"designs": count, "styles": list(styles), "level": level, "trim": trim_key}
    if info.key != COLORING:
        details = {info.items: count, "types": list(styles), "level": level, "trim": trim_key}
    if large_print:
        details["large_print"] = True
    record_audit(session, _act(book, "book_created"), actor=actor, entity_type="coloring_book",
                 entity_id=book.id, details=details)
    return book


# --------------------------------------------------------------------------------- series ("make another")

BASED_ON_KEY = "book.based_on:"  # user_settings key + new book id -> the id of the book it was made from
_VOLUME_RE = re.compile(r"(?i)(\b(?:vol(?:ume)?\.?)\s*)(\d{1,3})\s*$")


def next_volume_title(title: str) -> str:
    """'Calm Mandalas' -> 'Calm Mandalas, Volume 2'; 'Calm Mandalas Vol. 2' -> 'Calm Mandalas Vol. 3'."""
    title = " ".join((title or "").split())
    match = _VOLUME_RE.search(title)
    if match:
        return title[:match.start(2)] + str(int(match.group(2)) + 1)
    suffix = ", Volume 2"
    return title[:200 - len(suffix)].rstrip(" ,") + suffix


def make_another(session: Session, source: ColoringBook, *, title: str, subtitle: str | None = None,
                 trim_key: str | None = None, level: str | None = None, designs: int | None = None,
                 actor: str = OWNER, rng: random.Random | None = None) -> ColoringBook:
    """A new book like ``source``: the same kind, styles (puzzle types, page types), word lists, author, paper,
    cover colors and back text, with every page drawn new. Size, detail level and count can change."""
    if source.kind in PAGE_KINDS:
        raise ColoringError(f"A {kind_of(source).name}'s next volume starts from a new plan on the Why book page.")
    if source.kind == TRACING:
        raise ColoringError("Start another tracing book on the Tracing book page.")
    options = options_of(source)
    designed = _designed(source)
    if designed is not None:  # the same look, plan and questions, with every plant drawn again
        design = designed.design_of(source)
        book = designed.create(session, preset=design.preset.key, title=title, subtitle=subtitle,
                               author=source.author, look=design.theme.key, plan=design.plan, words=design.words,
                               questions=design.questions, level=level or source.level,
                               trim_key=trim_key or source.trim_key, paper=source.paper, actor=actor, rng=rng)
    else:
        book = create_book(session, kind=source.kind, title=title, subtitle=subtitle, author=source.author,
                           styles=list(styles_of(source)), level=level or source.level,
                           designs=designs if designs is not None else len(pages_of(source)),
                           trim_key=trim_key or source.trim_key, paper=source.paper, actor=actor, rng=rng,
                           themes=options.get("themes"), custom_words=options.get("custom_words"),
                           large_print=is_large_print(source))
    if designed is not None or bc.is_new(source):  # a book from before the newer covers gets one in the same colors
        book.cover_style = source.cover_style
    book.cover_palette = source.cover_palette
    book.back_text = source.back_text
    from kdp_autopilot.db.models import UserSetting

    session.add(UserSetting(key=BASED_ON_KEY + book.id, value=source.id))
    session.flush()
    record_audit(session, _act(book, "book_made_from"), actor=actor, entity_type="coloring_book", entity_id=book.id,
                 details={"from": source.id, "from_title": source.title})
    return book


def based_on(session: Session, book_id: str) -> ColoringBook | None:
    """The book this one was made from with "Make another like this", if it still exists."""
    from kdp_autopilot.db.models import UserSetting

    row = session.scalar(select(UserSetting).where(UserSetting.key == BASED_ON_KEY + book_id))
    return session.get(ColoringBook, row.value) if row is not None else None


def list_books(session: Session, kind: str | None = None, *, include_hidden: bool = False) -> list[ColoringBook]:
    """The owner's books, newest change first; books the owner deleted but that are kept (see hide_book) are left
    out unless include_hidden."""
    query = select(ColoringBook).order_by(ColoringBook.updated_at.desc())
    if kind is not None:
        query = query.where(ColoringBook.kind == get_kind(kind).key)
    books = list(session.scalars(query))
    if include_hidden:
        return books
    hidden = hidden_ids(session)
    return [b for b in books if b.id not in hidden]


# A book approved for KDP keeps its approval history (the database refuses to remove it), so when the owner deletes
# it, it is hidden from every list instead, with its files, and can be restored. No schema change: the mark is a
# user setting, as for written books.
HIDDEN_KEY = "deleted_made_book:"


def hidden_ids(session: Session) -> set[str]:
    from kdp_autopilot.db.models import UserSetting

    keys = session.scalars(select(UserSetting.key).where(UserSetting.key.startswith(HIDDEN_KEY)))
    return {k[len(HIDDEN_KEY):] for k in keys}


def list_hidden(session: Session) -> list[tuple[ColoringBook, str]]:
    """(book, when it was deleted), most recent first."""
    from kdp_autopilot.db.models import UserSetting

    out = []
    for row in session.scalars(select(UserSetting).where(UserSetting.key.startswith(HIDDEN_KEY))):
        book = session.get(ColoringBook, row.key[len(HIDDEN_KEY):])
        if book is not None:
            out.append((book, json.loads(row.value).get("deleted_at", "")))
    return sorted(out, key=lambda item: item[1], reverse=True)


def hide_book(session: Session, book: ColoringBook, *, actor: str = OWNER) -> None:
    """Delete a book from the owner's lists while keeping its files and approval history."""
    from kdp_autopilot.db.models import UserSetting

    if book.id in hidden_ids(session):
        raise ColoringError("This book is already deleted.")
    when = datetime.now(timezone.utc).isoformat(timespec="seconds")
    session.add(UserSetting(key=HIDDEN_KEY + book.id, value=json.dumps({"deleted_at": when,
                                                                        "title": (book.title or "")[:300]})))
    session.flush()
    record_audit(session, _act(book, "book_deleted_kept"), actor=actor, entity_type="coloring_book",
                 entity_id=book.id, details={"title": (book.title or "")[:200]})


def restore_book(session: Session, book_id: str, *, actor: str = OWNER) -> ColoringBook:
    from kdp_autopilot.db.models import UserSetting

    row = session.scalar(select(UserSetting).where(UserSetting.key == HIDDEN_KEY + book_id))
    book = session.get(ColoringBook, book_id)
    if row is None or book is None:
        raise ColoringError("This book is not in the deleted books.")
    session.delete(row)
    session.flush()
    record_audit(session, _act(book, "book_restored"), actor=actor, entity_type="coloring_book",
                 entity_id=book.id, details={"title": (book.title or "")[:200]})
    return book


def get_book(session: Session, book_id: str, kind: str | None = None) -> ColoringBook:
    book = session.get(ColoringBook, book_id)
    if book is None or (kind is not None and book.kind != kind):
        raise ColoringError(f"That {get_kind(kind).name if kind else 'book'} was not found.")
    return book


def _changed(book: ColoringBook) -> None:
    # Any change to what the files would show means the last files no longer match.
    book.built_at = None


def update_details(session: Session, book: ColoringBook, *, title: str, author: str, subtitle: str | None,
                   level: str, trim_key: str, paper: PaperType, back_text: str | None = None,
                   large_print: bool | None = None, actor: str = OWNER) -> ColoringBook:
    """``large_print`` is for puzzle books; None leaves the print size as it is."""
    spec = load_spec(session)
    was_large = is_large_print(book)
    large = was_large if large_print is None else large_print
    _check_large_print(book.kind, large, trim_key)
    _check_choices(spec, styles=styles_of(book), level=level, trim_key=trim_key, paper=paper, kind=book.kind,
                   designed=_designed(book) is not None)
    values = dict(title=_clean(title, 200, "title", True), subtitle=_clean(subtitle, 250, "subtitle", False),
                  author=_clean(author, 120, "author name", True), level=level, trim_key=trim_key, paper=paper,
                  back_text=_clean(back_text, 1500, "back cover text", False))
    if any(getattr(book, k) != v for k, v in values.items()):
        for key, value in values.items():
            setattr(book, key, value)
        _changed(book)
        record_audit(session, _act(book, "details_changed"), actor=actor, entity_type="coloring_book",
                     entity_id=book.id, details={"level": level, "trim": trim_key, "paper": paper.value})
    if large != was_large:
        options = options_of(book)
        book.options_json = _puzzle_options(options["themes"], options["custom_words"], large)
        _changed(book)
        record_audit(session, _act(book, "print_size_changed"), actor=actor, entity_type="coloring_book",
                     entity_id=book.id, details={"large_print": large})
    return book


def _designed(book: ColoringBook):
    """The designed-journal functions when this journal has a design, else None (every other book)."""
    if book.kind != JOURNAL or not getattr(book, "options_json", None):
        return None
    from kdp_autopilot.services import designed_journals  # imported here: it builds on this module

    return designed_journals if designed_journals.is_designed(book) else None


def is_designed(book: ColoringBook) -> bool:
    """A journal with painted pages and a page plan (see services.designed_journals)."""
    return _designed(book) is not None


def _tracing(book: ColoringBook):
    """The tracing-book functions when this is a tracing book, else None."""
    if book.kind != TRACING:
        return None
    from kdp_autopilot.services import tracing_books  # imported here: it builds on this module

    return tracing_books


def _not_designed(book: ColoringBook) -> None:
    if _designed(book) is not None:
        raise ColoringError("A designed journal's pages follow its page plan: change the plan on the Journal and "
                            "planner page.")


def _not_why(book: ColoringBook) -> None:
    if book.kind == TRACING:
        raise ColoringError("A tracing book's pages follow its parts: change them on the Tracing book page.")
    if book.kind in PAGE_KINDS:
        raise ColoringError(f"A {kind_of(book).name}'s pages are written, not drawn: change them on the Why book "
                            "page.")


def set_styles(session: Session, book: ColoringBook, styles, *, actor: str = OWNER,
               rng: random.Random | None = None) -> ColoringBook:
    """Change the pattern styles (puzzle types, page types). Every page gets a new design in the new mix."""
    _not_why(book)
    _not_designed(book)
    spec = load_spec(session)
    styles = _check_choices(spec, styles=styles, level=book.level, trim_key=book.trim_key, paper=book.paper,
                            kind=book.kind)
    if styles == styles_of(book):
        return book
    rng = rng or random.SystemRandom()
    book.styles_json = json.dumps(list(styles))
    _set_pages(book, _fresh_pages(styles, len(pages_of(book)), rng, kind=book.kind,
                                  themes=options_of(book)["themes"]))
    _changed(book)
    record_audit(session, _act(book, "styles_changed"), actor=actor, entity_type="coloring_book", entity_id=book.id,
                 details={"styles": list(styles)})
    return book


def set_design_count(session: Session, book: ColoringBook, designs: int, *, actor: str = OWNER,
                     rng: random.Random | None = None) -> ColoringBook:
    """Add new designs at the end, or drop designs from the end. Journals share the new count between their
    sections again."""
    _not_why(book)
    _not_designed(book)
    count = _check_count(designs, book.kind)
    pages = pages_of(book)
    if count == len(pages):
        return book
    rng = rng or random.SystemRandom()
    if book.kind == JOURNAL:
        pages = _fresh_pages(styles_of(book), count, rng, kind=JOURNAL)
    elif count < len(pages):
        pages = pages[:count]
    else:
        pages += _fresh_pages(styles_of(book), count - len(pages), rng, start=len(pages), kind=book.kind,
                              themes=options_of(book)["themes"])
    _set_pages(book, pages)
    _changed(book)
    record_audit(session, _act(book, "design_count_changed"), actor=actor, entity_type="coloring_book",
                 entity_id=book.id, details={"designs": count})
    return book


def redraw_page(session: Session, book: ColoringBook, index: int, *, style: str | None = None,
                actor: str = OWNER, rng: random.Random | None = None) -> PageDesign:
    """Give one page a new design (optionally in another style). A puzzle page gets a new puzzle."""
    _not_why(book)
    info = kind_of(book)
    if info.key == JOURNAL:
        raise ColoringError("Journal pages are drawn the same way every time, so there is nothing to redraw.")
    pages = pages_of(book)
    if not 0 <= index < len(pages):
        raise ColoringError(f"That {info.item} number does not exist.")
    style = style or pages[index].style
    if style not in info.style_labels:
        raise ColoringError(f"Unknown {'pattern style' if info.key == COLORING else 'puzzle type'} '{style}'.")
    rng = rng or random.SystemRandom()
    seed = new_seed(rng)
    while seed == pages[index].seed:
        seed = new_seed(rng)
    theme = pages[index].theme
    if info.key == PUZZLE and style == "word_search" and not theme:
        theme = rng.choice(options_of(book)["themes"])
    if style != "word_search":
        theme = None
    pages[index] = PageDesign(style, seed, theme)
    _set_pages(book, pages)
    _changed(book)
    record_audit(session, _act(book, "design_redrawn"), actor=actor, entity_type="coloring_book", entity_id=book.id,
                 details={"design": index + 1, "style": style})
    return pages[index]


def redraw_all(session: Session, book: ColoringBook, *, actor: str = OWNER,
               rng: random.Random | None = None) -> ColoringBook:
    _not_why(book)
    if book.kind == JOURNAL:
        raise ColoringError("Journal pages are drawn the same way every time, so there is nothing to redraw.")
    rng = rng or random.SystemRandom()
    _set_pages(book, _fresh_pages(styles_of(book), len(pages_of(book)), rng, kind=book.kind,
                                  themes=options_of(book)["themes"]))
    _changed(book)
    record_audit(session, _act(book, "all_redrawn"), actor=actor, entity_type="coloring_book", entity_id=book.id)
    return book


def set_word_lists(session: Session, book: ColoringBook, themes, custom_words, *, actor: str = OWNER,
                   rng: random.Random | None = None) -> ColoringBook:
    """Puzzle books: change the word lists. Every word search page gets a new puzzle from the new lists."""
    if book.kind != PUZZLE:
        raise ColoringError("Only puzzle books have word lists.")
    themes, words = _check_options(themes, custom_words)
    large = is_large_print(book)
    _check_words_fit(themes, words, styles_of(book), book.level, large)
    if {"themes": themes, "custom_words": words} == options_of(book):
        return book
    book.options_json = _puzzle_options(themes, words, large)
    rng = rng or random.SystemRandom()
    order = _theme_order(themes, rng)
    pages, k = [], 0
    for page in pages_of(book):
        if page.style == "word_search":
            page = PageDesign(page.style, new_seed(rng), order[k % len(order)])
            k += 1
        pages.append(page)
    _set_pages(book, pages)
    _changed(book)
    record_audit(session, _act(book, "word_lists_changed"), actor=actor, entity_type="coloring_book",
                 entity_id=book.id, details={"themes": themes, "own_words": len(words)})
    return book


def set_cover(session: Session, book: ColoringBook, *, style: str | None = None, palette: str | None = None,
              new_design: bool = False, actor: str = OWNER, rng: random.Random | None = None) -> ColoringBook:
    designed = _designed(book)
    if designed is not None:
        designed.set_cover(session, book, layout=style, ground=palette, new_drawing=new_design, actor=actor, rng=rng)
        return book
    if (tracing := _tracing(book)) is not None:
        return tracing.set_cover(session, book, look=palette or book.cover_palette, actor=actor)
    style = style or book.cover_style
    palette = palette or book.cover_palette
    newer = style in bc.layouts(book.kind)
    if book.kind in PAGE_KINDS and style == book.cover_style:
        pass  # a page book's cover shows its own pictures; only the colors change here
    elif not newer and style not in STYLE_KEYS:
        raise ColoringError(f"Unknown cover design '{style}'.")
    if palette not in (bc.color_sets(book.kind) if newer else PALETTES):
        raise ColoringError(f"Unknown color set '{palette}'.")
    seed = book.cover_seed
    if new_design:
        rng = rng or random.SystemRandom()
        seed = new_seed(rng)
    if (style, palette, seed) != (book.cover_style, book.cover_palette, book.cover_seed):
        book.cover_style, book.cover_palette, book.cover_seed = style, palette, seed
        _changed(book)
        record_audit(session, _act(book, "cover_changed"), actor=actor, entity_type="coloring_book",
                     entity_id=book.id, details={"style": style, "palette": palette})
    return book


def delete_book(session: Session, book: ColoringBook, files_root: Path, *, actor: str = OWNER) -> None:
    """Delete a book with its files and its unapproved KDP listings. A book approved for KDP is kept."""
    from kdp_autopilot.services import coloring_publishing as cp  # imported here: it builds on this module

    problem = cp.deletion_problem(session, book.id)
    if problem:
        raise ColoringError(problem)
    cp.delete_records(session, book.id, files_root)
    folder = _book_dir(files_root, book.id)
    session.query(MakerIdentifier).filter(MakerIdentifier.book_id == book.id).delete()
    from kdp_autopilot.db.models import UserSetting

    from kdp_autopilot.services import drafts, kept_forms, listing_drafts

    session.query(UserSetting).filter(UserSetting.key == BASED_ON_KEY + book.id).delete()
    drafts.clear_draft(session, listing_drafts.scope(book.id))  # listing text typed and never saved
    kept_forms.forget_book(session, book.id)  # and the same on the book's own page
    record_audit(session, _act(book, "book_deleted"), actor=actor, entity_type="coloring_book", entity_id=book.id,
                 details={"title": book.title})
    session.delete(book)
    session.flush()
    if folder.exists():
        shutil.rmtree(folder)
    if book.kind in PAGE_KINDS:
        from kdp_autopilot.services import why_books

        why_books.delete_pictures(files_root, book.id)


# --------------------------------------------------------------------------------- previews

def design_preview_png(style: str, seed: int, level: str, width_pt: float, height_pt: float,
                       width_px: int = 300) -> bytes:
    """A small picture of one design, for the screen."""
    from kdp_autopilot.coloring.patterns import get_level

    scene = draw_design(style, seed, level, width_pt, height_pt)
    # At least about one screen pixel wide, so fine lines stay visible in a small preview.
    line = max(get_level(level).line_width, width_pt / width_px)
    image = render_image(scene, width_px, line)
    out = io.BytesIO()
    image.save(out, format="PNG", optimize=True)
    return out.getvalue()


def page_size_pt(spec: KdpSpec, book: ColoringBook) -> tuple[float, float]:
    if book.kind == COLORING:
        return design_size(spec, spec.trim(book.trim_key))
    return live_size(spec, spec.trim(book.trim_key), page_count_preview_for(spec, book)[0])


def _book_text(book: ColoringBook) -> BookText:
    return BookText(title=book.title, subtitle=book.subtitle, author=book.author, copyright_holder=book.author,
                    year=_now().year)


def puzzle_content(book: ColoringBook) -> pb.PuzzleContent:
    pages = tuple(pb.PuzzlePage(p.style, p.seed, p.theme) for p in pages_of(book))
    return pb.PuzzleContent(_book_text(book), book.level, pages, tuple(options_of(book)["custom_words"]),
                            is_large_print(book))


def journal_content(book: ColoringBook) -> jb.JournalContent:
    return jb.JournalContent(_book_text(book), book.level, tuple(p.style for p in pages_of(book)))


def page_preview_png(spec: KdpSpec, book: ColoringBook, index: int, *, solved: bool = False,
                     width_px: int = 300) -> bytes:
    """A small picture of one page of the book (a design, a puzzle or its answer, a journal page)."""
    pages = pages_of(book)
    if not 0 <= index < len(pages):
        raise ColoringError(f"That {kind_of(book).item} number does not exist.")
    page = pages[index]
    if book.kind in PAGE_KINDS:
        raise ColoringError(f"A {kind_of(book).name}'s page previews need its pictures: use services.why_books.")
    if (designed := _designed(book)) is not None:
        return designed.page_png(spec, book, index + 2, width_px)  # after the title and "belongs to" pages
    if (tracing := _tracing(book)) is not None:
        return tracing.page_png(spec, book, index + tracing.tb.FRONT_PAGES, width_px)
    w, h = page_size_pt(spec, book)
    if book.kind == COLORING:
        return design_preview_png(page.style, page.seed, book.level, w, h, width_px)
    family = bc.family_of(book)
    if book.kind == PUZZLE:
        content = puzzle_content(book)
        if solved:
            items = pb.draw_puzzle(content.pages[index], book.level, w, h, family, solved=True,
                                   custom=content.custom_words, compact=True, large=content.large,
                                   maze=pb.page_maze_shape(book.level, w, h, content.large))
        else:
            items = pb.puzzle_page(index + 1, content.pages[index], book.level, family, content.custom_words,
                                   content.large)(w, h)
    else:
        items = jb.draw_page(page.style, book.level, w, h)
    image = render_png(items, w, h, family, width_px)
    out = io.BytesIO()
    image.save(out, format="PNG", optimize=True)
    return out.getvalue()


def _join(words: list[str]) -> str:
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]


def default_back_text(book: ColoringBook) -> str:
    if book.kind in PAGE_KINDS:
        from kdp_autopilot.services import why_books

        return why_books.default_back_text(book)
    if (designed := _designed(book)) is not None:
        return designed.default_back_text(book)
    if (tracing := _tracing(book)) is not None:
        return tracing.default_back_text(book)
    count = len(pages_of(book))
    if book.kind == PUZZLE:
        kinds = _join([{"word_search": "word searches", "sudoku": "sudoku puzzles", "maze": "mazes"}[s]
                       for s in styles_of(book)])
        level = {"easy": "Easy puzzles, good for beginners and children.",
                 "medium": "Medium puzzles that give a good challenge.",
                 "hard": "Hard puzzles for real puzzle fans."}[book.level]
        size = f" Every letter and number inside is {lp.POINTS:g} point or bigger." if is_large_print(book) else ""
        return (f"{count} {'large-print ' if size else ''}puzzles to solve: {kinds}. One puzzle on every page, with all "
                f"the answers at the back of the book. {level}{size}")
    if book.kind == JOURNAL:
        kinds = _join([style_label(book, s).lower() for s in styles_of(book)])
        return (f"{count} pages to fill: {kinds}. A simple, uncluttered layout with room to write, plan and "
                f"reflect every day. Makes a thoughtful gift.")
    styles = [STYLE_LABELS[s].split(" - ")[0].lower() for s in styles_of(book)]
    kinds = styles[0] if len(styles) == 1 else ", ".join(styles[:-1]) + " and " + styles[-1]
    level = {"easy": "Big shapes and bold lines make it a good first coloring book.",
             "medium": "A relaxing amount of detail for teens and adults.",
             "detailed": "Fine lines and small shapes for patient, relaxing coloring."}[book.level]
    return (f"{count} original designs to color: {kinds}. Every design is printed on its own page with a blank "
            f"back, so markers and pens won't spoil the next picture. {level}")


def cover_design(book: ColoringBook) -> CoverDesign:
    if (designed := _designed(book)) is not None:
        return designed.cover_words(book)
    if (tracing := _tracing(book)) is not None:
        return tracing.cover_words(book)
    if bc.is_new(book):  # drawn by makers.covers; the words, and the colors for whoever needs them
        colors = bc.get_set(book.cover_palette)
        return CoverDesign(title=book.title, subtitle=book.subtitle, author=book.author,
                           back_text=book.back_text or default_back_text(book), background_color=colors.ground,
                           text_color=colors.title, accent_color=colors.accent, font_key="fira")
    band = BAND_COLORS[book.cover_palette]
    return CoverDesign(title=book.title, subtitle=book.subtitle, author=book.author,
                       back_text=book.back_text or default_back_text(book), template=CoverTemplate.TOP_BAND,
                       background_color=band, text_color="#ffffff", accent_color=band, font_key=FONT_KEY)


def cover_level(book: ColoringBook) -> str:
    """Detail of the colored pattern on the cover (puzzle books and journals use the medium coloring level)."""
    return book.level if book.kind == COLORING else "medium"


def cover_preview_png(spec: KdpSpec, book: ColoringBook, width_px: int = 360) -> bytes:
    if (designed := _designed(book)) is not None:
        return designed.cover_png(spec, book, width_px)
    if (tracing := _tracing(book)) is not None:
        return tracing.cover_png(spec, book, width_px)
    if bc.is_new(book):
        return bc.preview_png(spec, book, width_px=width_px)
    trim = spec.trim(book.trim_key)
    art = colored_art(book.cover_style, book.cover_seed, cover_level(book), trim.width_in, trim.height_in,
                      150, book.cover_palette, max_pixels=width_px * 2)
    return preview_png(cover_design(book), get_family(FONT_KEY), spec, trim.width_in, trim.height_in,
                       background=art, width_px=width_px)


# --------------------------------------------------------------------------------- build

@dataclass
class BuildSummary:
    page_count: int
    padded_pages: int
    checks: list[FileCheck]
    notes: list[str]
    files: dict[str, dict]

    @property
    def passed(self) -> bool:
        return all(c.status != CheckStatus.FAIL for c in self.checks)


def _book_dir(files_root: Path, book_id: str) -> Path:
    if not re.fullmatch(r"[0-9a-f-]{36}", book_id or ""):
        raise ColoringError("Bad book id.")
    return Path(files_root) / FILES_DIR / book_id


def file_slug(title: str, fallback: str = "coloring-book") -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:50].strip("-")
    return slug or fallback


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build_files(session: Session, book: ColoringBook, files_root: Path, *, actor: str = OWNER) -> BuildSummary:
    """Write the interior PDF, full cover PDF and front cover PNG, check them and record them."""
    spec = load_spec(session)
    designed = _designed(book)
    tracing = _tracing(book)
    _check_choices(spec, styles=styles_of(book), level=book.level, trim_key=book.trim_key, paper=book.paper,
                   kind=book.kind, designed=designed is not None)
    trim = spec.trim(book.trim_key)
    newer = designed is None and tracing is None and bc.is_new(book)
    family = bc.family_of(book)
    pages = pages_of(book)
    folder = _book_dir(files_root, book.id)
    folder.parent.mkdir(parents=True, exist_ok=True)
    slug = file_slug(book.title, kind_of(book).label.lower().replace(" ", "-"))
    names = {kind: f"{slug}-{suffix}" for kind, (suffix, _, _) in FILE_KINDS.items()}

    work = Path(tempfile.mkdtemp(dir=folder.parent, prefix=".build-"))
    extra_checks: list[FileCheck] = []
    try:
        if book.kind in PAGE_KINDS:
            from kdp_autopilot.services import why_books

            why, extra_checks = why_books.render_interior(work / names["interior"], book, spec, files_root,
                                                          year=_now().year)
            interior = why.result
        elif book.kind == PUZZLE:
            try:
                interior = pb.render_interior(work / names["interior"], puzzle_content(book), spec, trim=trim,
                                              paper=book.paper, family=family)
            except ValueError as exc:
                raise ColoringError(str(exc)) from None
        elif designed is not None:
            interior = designed.db.render_interior(work / names["interior"], designed.content(book), spec, trim=trim,
                                                   paper=book.paper)
        elif tracing is not None:
            interior = tracing.render_interior(work / names["interior"], book, spec, trim)
        elif book.kind == JOURNAL:
            interior = jb.render_interior(work / names["interior"], journal_content(book), spec, trim=trim,
                                          paper=book.paper, family=family)
        else:
            content = ColoringContent(title=book.title, subtitle=book.subtitle, author=book.author,
                                      level=book.level, pages=tuple(pages), copyright_holder=book.author,
                                      year=_now().year)
            interior = render_interior(work / names["interior"], content, spec, trim=trim, paper=book.paper,
                                       family=family)
        geometry = cover_geometry(spec, trim, interior.page_count, book.paper)
        if designed is not None or tracing is not None or newer:
            art = None  # its cover is drawn as a whole, with its own pages, plants or pictures
        elif book.kind in PAGE_KINDS:
            art = why_books.cover_art(files_root, spec, book, trim.width_in + spec.bleed_in,
                                      trim.height_in + 2 * spec.bleed_in, spec.min_image_dpi)
        else:
            art = colored_art(book.cover_style, book.cover_seed, cover_level(book), trim.width_in + spec.bleed_in,
                              trim.height_in + 2 * spec.bleed_in, spec.min_image_dpi, book.cover_palette)
        design = cover_design(book)
        if designed is not None:
            look = designed.cover_look(book)
            cover = designed.dc.render_full_cover(work / names["cover"], look, design, spec, geometry)
            front_png = designed.dc.front_png(look, design, spec, trim.width_in, trim.height_in)
        elif tracing is not None:
            cover = tracing.render_cover(work / names["cover"], book, spec, geometry)
            front_png = tracing.front_png(spec, book)
        elif newer:
            cover = bc.render_cover(work / names["cover"], book, design, spec, geometry, files_root)
            front_png = bc.front_png(spec, book, files_root)
        else:
            cover = render_full_cover(work / names["cover"], design, family, spec, geometry, art)
            front_png = front_cover_files(design, family, spec, trim.width_in, trim.height_in, art).png
        (work / names["front"]).write_bytes(front_png)
        checks = check_files(spec, trim, book.paper, interior, work / names["cover"], work / names["front"],
                             layout="designs" if book.kind == COLORING else "pages") + extra_checks
        if book.kind == PUZZLE:
            checks += _print_checks(book, design, interior)
        if designed is not None:
            checks += designed.word_checks(session, book)

        # Swap the new files in only once they are all written.
        old = folder.with_name(f".old-{book.id}")
        if old.exists():
            shutil.rmtree(old)
        if folder.exists():
            os.replace(folder, old)
        os.replace(work, folder)
        if old.exists():
            shutil.rmtree(old, ignore_errors=True)
    finally:
        if work.exists():
            shutil.rmtree(work, ignore_errors=True)

    files = {}
    for kind, name in names.items():
        path = folder / name
        files[kind] = {"name": name, "rel_path": f"{FILES_DIR}/{book.id}/{name}", "sha256": _sha256(path),
                       "size": path.stat().st_size}
    notes = list(interior.notes) + list(cover.notes)
    if interior.padded_pages and book.kind == COLORING:
        notes.append(f"{interior.padded_pages} blank page(s) were added at the end to reach the paper's minimum "
                     f"of {spec.paper[book.paper].min_pages} pages.")
    summary = BuildSummary(page_count=interior.page_count, padded_pages=interior.padded_pages, checks=checks,
                           notes=notes, files=files)
    engine = ENGINE_VERSION
    if book.kind in PAGE_KINDS:
        from kdp_autopilot.makers.why_book import ENGINE_VERSION as engine
    if designed is not None:
        engine = designed.ENGINE_VERSION
    if tracing is not None:
        engine = tracing.ENGINE_VERSION
    book.build_json = json.dumps({
        "page_count": summary.page_count, "padded_pages": summary.padded_pages, "designs": len(pages),
        "engine_version": engine, "trim": book.trim_key, "paper": book.paper.value,
        "spine_in": round(geometry.spine, 4), "checks": [c.to_dict() for c in checks], "notes": notes,
        "files": files, "bleed": interior.bleed,
        **({"maze_answers": MAZE_ANSWERS} if book.kind == PUZZLE else {}),
        **({"large_print_pt": round(interior.text.smallest, 2)} if is_large_print(book) and interior.text.ok else {}),
    })
    book.engine_version = engine
    book.built_at = _now()
    record_audit(session, _act(book, "files_made"), actor=actor, entity_type="coloring_book", entity_id=book.id,
                 details={"pages": summary.page_count, kind_of(book).items: len(pages), "passed": summary.passed,
                          "files": {k: v["sha256"] for k, v in files.items()}})
    from kdp_autopilot.services import page_look  # imported here: it reads this module's records

    printed = page_look.made_files(files_root, book)
    if printed is not None:
        summary.notes.extend(page_look.report_for(session, printed).problems)
    return summary


def _print_checks(book: ColoringBook, design: CoverDesign, interior) -> list[FileCheck]:
    """The words "large print" belong on a cover only when the pages were measured to be large print."""
    if is_large_print(book):
        text = interior.text
        return [FileCheck("Large print", CheckStatus.PASS if text.ok else CheckStatus.FAIL,
                          f"The smallest text inside is {text.smallest:g} point"
                          + (", all of it black. " if text.all_black else ", and some of it is gray. ")
                          + f"KDP's large-print box asks for {lp.KDP_POINTS} point or more; this app uses at least "
                            f"{lp.POINTS:g}.")]
    said = lp.claims(design.title, design.subtitle, design.back_text)
    if not said:
        return []
    return [FileCheck("Large print", CheckStatus.FAIL,
                      f"The cover says “{said[0]}”, but this book is in normal print. Choose large print under Book "
                      "details, or take these words out of the title, subtitle and back cover text.")]


def old_maze_answers(book: ColoringBook) -> bool:
    """Files made before v0.30 of a puzzle book with mazes: some answers at the back show another maze."""
    build = last_build(book)
    return bool(book.kind == PUZZLE and book.built_at is not None and build and build.get("maze_answers") != MAZE_ANSWERS
                and any(p.style == "maze" for p in pages_of(book)))


OLD_MAZE_ANSWERS = ("The maze answers in these files are wrong: some show another maze than the one in the book. The mazes "
                    "themselves are fine. Press 'Make the book files' again for the right answers.")


def last_build(book: ColoringBook) -> dict | None:
    return json.loads(book.build_json) if book.build_json else None


def read_file(files_root: Path, book: ColoringBook, kind: str) -> tuple[str, bytes, str]:
    """(file name, bytes, media type) of a made file, after checking it is the file that was made."""
    build = last_build(book)
    if kind not in FILE_KINDS or not build or kind not in build["files"]:
        raise ColoringError("That file has not been made yet.")
    entry = build["files"][kind]
    folder = _book_dir(files_root, book.id).resolve()
    path = (Path(files_root) / entry["rel_path"]).resolve()
    if folder not in path.parents:
        raise ColoringError("That file is outside the book's folder.")
    if not path.is_file():
        raise ColoringError(f"{entry['name']} is missing from the data folder. Make the files again.")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != entry["sha256"]:
        raise ColoringError(f"{entry['name']} was changed after it was made. Make the files again.")
    return entry["name"], data, FILE_KINDS[kind][1]


def page_count_preview_for(spec: KdpSpec, book: ColoringBook) -> tuple[int, int]:
    count = len(pages_of(book))
    if book.kind in PAGE_KINDS:
        from kdp_autopilot.makers import why_book as wb
        from kdp_autopilot.services import why_books

        total, _, padding = wb.page_count_for(spec, spec.trim(book.trim_key), tuple(why_books.pages(book)),
                                              book.paper, book.kind)
        return total, padding
    if book.kind == PUZZLE:
        kinds = [p.style for p in pages_of(book)]
        total, _, padding = pb.layout_counts(spec, spec.trim(book.trim_key), kinds, book.paper, is_large_print(book))
        return total, padding
    if (designed := _designed(book)) is not None:
        return designed.page_total(spec, book)
    if (tracing := _tracing(book)) is not None:
        return tracing.tb.page_count_for(count)
    if book.kind == JOURNAL:
        return jb.page_count_for(count)
    return page_count_for(spec, count, book.paper)


def page_count_preview(session: Session, book: ColoringBook) -> tuple[int, int]:
    """(total pages, pages added at the end) the interior will have."""
    return page_count_preview_for(load_spec(session), book)
