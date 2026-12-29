"""The newer covers and lettering (v0.28) of coloring books, puzzle books, simple journals and page books.

A book keeps the look it was made with. ``cover_style`` says which: one of the layouts of ``makers.covers`` for the
newer look, or a pattern style ("mandala", "geometric"...) for a book from before, whose cover and pages are still
drawn exactly as they were. Nothing changes a saved book until the owner chooses a new cover design for it.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path

from kdp_autopilot.coloring.patterns import draw_design, get_level
from kdp_autopilot.db.models import ColoringBook
from kdp_autopilot.makers import journal_book as jb
from kdp_autopilot.makers.covers import art, fronts
from kdp_autopilot.makers.covers import book as cover_files
from kdp_autopilot.makers.covers.board import Board
from kdp_autopilot.makers.covers.colors import SETS, SHARED, get_set
from kdp_autopilot.makers.drawing import Dot, Item, Line, Rect, Ring, Text
from kdp_autopilot.makers.kinds import COLORING, JOURNAL, PAGE_KINDS, PUZZLE
from kdp_autopilot.production.cover import CoverDesign, CoverResult
from kdp_autopilot.production.fonts import FIRA, FIRA_ROUND, FIRA_SERIF, FIRA_SLAB, FontFamily, get_family
from kdp_autopilot.production.kdp_specs import CoverGeometry, KdpSpec

OLD_FONT = "vera"  # the lettering of every book from before the newer look
DEFAULT_LAYOUT = {COLORING: "half-colored", PUZZLE: "big-puzzle", JOURNAL: "horizon", **{k: "photos" for k in PAGE_KINDS}}
DEFAULT_COLORS = {COLORING: "bright", PUZZLE: "ocean", JOURNAL: "sunset"}


def layouts(kind: str) -> dict[str, str]:
    """The cover designs a kind of book can have: key -> name for the owner."""
    return fronts.layouts_for(kind)


def color_sets(kind: str) -> dict[str, str]:
    """The colors a kind of book can have. A page book's colors are also those of its pages, so it has fewer."""
    return {k: s.label for k, s in SETS.items() if kind not in PAGE_KINDS or k in SHARED}


def is_new(book: ColoringBook) -> bool:
    return book.cover_style in fronts.layouts_for(book.kind)


# ------------------------------------------------------------------------------------------ lettering of the pages

_LETTERING: dict[str, FontFamily] = {"serif": FIRA_SERIF, "slab": FIRA_SLAB, "round": FIRA_ROUND}


def family_of(book: ColoringBook) -> FontFamily:
    """The lettering of the book's pages: the older one, or Fira Sans with titles that match the cover."""
    if _large_print(book):  # large print is set in a plain letter without serifs, titles too
        return FIRA
    if not is_new(book):
        return get_family(OLD_FONT)
    from kdp_autopilot.quality.page_check import missing_characters

    family = _LETTERING[_job(book, "").face]
    words = f"{book.title}\n{book.subtitle or ''}\n{book.author}"
    if book.kind in PAGE_KINDS:
        words += "\n" + "\n".join(str(v) for page in json.loads(book.pages_json) for v in page.values()
                                  if isinstance(v, str))
    # A letter the title lettering lacks (Twi has a few): titles in Fira Sans Bold, which has it.
    return FIRA if family.display and missing_characters(words, family.display) else family


def _large_print(book: ColoringBook) -> bool:
    from kdp_autopilot.services import coloring as cs  # imported here: it builds on this module

    return cs.is_large_print(book)


# ------------------------------------------------------------------------------------------ the cover

def _job(book: ColoringBook, back_text: str, *, layout: str | None = None, colors: str | None = None,
         pictures: Sequence[bytes] = (), own_picture: bool = False) -> fronts.Job:
    pages = json.loads(book.pages_json) if book.kind in (COLORING, PUZZLE, JOURNAL) else []
    options = json.loads(book.options_json) if book.options_json else {}
    return fronts.Job(
        title=book.title, subtitle=book.subtitle, author=book.author, back_text=back_text, kind=book.kind,
        layout=layout or book.cover_style, colors=get_set(colors or book.cover_palette), seed=book.cover_seed,
        styles=tuple(json.loads(book.styles_json)), level=book.level,
        pages=tuple((p["style"], int(p["seed"]), p.get("theme")) for p in pages),
        custom_words=tuple(options.get("custom_words") or ()), pictures=tuple(pictures), own_picture=own_picture,
        large_print=_large_print(book))


def _pictures(files_root: Path | None, book: ColoringBook) -> tuple[list[bytes], bool]:
    if files_root is None or book.kind not in PAGE_KINDS:
        return [], False
    from kdp_autopilot.services import why_books

    return why_books.cover_pictures(files_root, book)[:6], why_books.cover_picture(book) is not None


def preview_png(spec: KdpSpec, book: ColoringBook, *, files_root: Path | None = None, layout: str | None = None,
                colors: str | None = None, width_px: int = 360) -> bytes:
    """The front cover for the screen, also in another design or other colors than the book's."""
    trim = spec.trim(book.trim_key)
    pictures, own = _pictures(files_root, book)
    job = _job(book, "", layout=layout or (None if is_new(book) else DEFAULT_LAYOUT[book.kind]), colors=colors,
               pictures=pictures, own_picture=own)
    return cover_files.encoded(cover_files.front_image(job, trim.width_in, trim.height_in, width_px))


def front_png(spec: KdpSpec, book: ColoringBook, files_root: Path) -> bytes:
    trim = spec.trim(book.trim_key)
    pictures, own = _pictures(files_root, book)
    image = cover_files.front_image(_job(book, "", pictures=pictures, own_picture=own), trim.width_in, trim.height_in,
                                    round(trim.width_in * spec.min_image_dpi))
    return cover_files.encoded(image, dpi=spec.min_image_dpi)


def render_cover(path: Path, book: ColoringBook, words: CoverDesign, spec: KdpSpec, geometry: CoverGeometry,
                 files_root: Path) -> CoverResult:
    pictures, own = _pictures(files_root, book)
    job = _job(book, words.back_text, pictures=pictures, own_picture=own)
    return cover_files.render_full_cover(path, job, _samples(book, job), spec, geometry)


# ------------------------------------------------------------------------------------------ pages shown on the back

def _samples(book: ColoringBook, job: fronts.Job) -> list[cover_files.Sample]:
    """Three pages of the book for the back cover, spread through the book and of different types where it has them."""
    if book.kind not in (COLORING, PUZZLE, JOURNAL) or not job.pages:
        return []
    count = len(job.pages)
    order = [count // 4, count // 2, (3 * count) // 4, *range(count)]
    picked: list[int] = []
    for i in order:  # first one of each type, then any other page
        if len(picked) < 3 and job.pages[i][0] not in {job.pages[k][0] for k in picked}:
            picked.append(i)
    for i in order:
        if len(picked) < 3 and i not in picked and (book.kind != JOURNAL or not picked):
            picked.append(i)
    return [_sample(book, job, job.pages[i]) for i in picked]


def _sample(book: ColoringBook, job: fronts.Job, page: tuple[str, int, str | None]) -> cover_files.Sample:
    style, seed, _ = page

    def coloring(b: Board, w: float, h: float) -> None:
        full = 540.0  # the design as it is on a page, made smaller
        with b.at(0, 0, scale=w / full):
            scene = draw_design(style, seed, book.level, full, full * h / w)
            art.scene_lines(b, scene, get_level(book.level).line_width * 1.25, "#23232e")

    def puzzle(b: Board, w: float, h: float) -> None:
        with b.at(0, (h - w) / 2):
            fronts.draw_board(b, job, page, w, easy=False)

    def journal(b: Board, w: float, h: float) -> None:
        full = 380.0
        with b.at(0, 0, scale=w / full):
            _items(b, jb.draw_page(style, book.level, full, full * h / w))

    return {COLORING: coloring, PUZZLE: puzzle}.get(book.kind, journal)


def _items(b: Board, items: list[Item]) -> None:
    def tone(gray: float) -> str:
        level = f"{round(255 * gray * 0.85):02x}"  # a little darker than in the book, as it is so much smaller
        return f"#{level}{level}{level}"

    for i in items:
        if isinstance(i, Line):
            b.path([(i.x1, i.y1), (i.x2, i.y2)], tone(i.gray), i.width * 1.5)
        elif isinstance(i, Rect):
            b.rect(i.x, i.y, i.w, i.h, None if i.fill is None else tone(i.fill), tone(i.gray) if i.stroke else None,
                   i.width * 1.3)
        elif isinstance(i, Dot):
            b.disc(i.x, i.y, i.r * 1.3, tone(i.gray))
        elif isinstance(i, Ring):
            b.disc(i.x, i.y, i.r, None, tone(i.gray), i.width * 1.3)
        elif isinstance(i, Text):
            b.words(i.x, i.y, i.text, "sans-bold" if i.style in ("bold", "display") else "sans", i.size, tone(i.gray),
                    align=i.align)
