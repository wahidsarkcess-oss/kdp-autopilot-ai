"""The print interior of a designed journal.

Layout (paperback, printed on both sides, with bleed because the plants run off the page):

1. title page with a wreath
2. "This journal belongs to" with the copyright notice at the bottom
3. the pages of the plan, in order
4. notes pages, only as many as the paper's minimum and an even page count need

Color paper gets watercolor pictures at 300 dpi or more on a softly tinted page; black-and-white paper gets the
same plants as vector ink lines on plain paper. Words, lines and boxes are always vector and stay inside the
margins; only the plants reach the edge. Each picture is stored once in the PDF and used on many pages.
"""

from __future__ import annotations

import io
import math
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas

from kdp_autopilot.coloring.book import OUTER_IN, InteriorResult, margins_for
from kdp_autopilot.domain.enums import PaperType
from kdp_autopilot.makers.designed import flora, pages, paint
from kdp_autopilot.makers.designed.plans import NOTES, Plan, Preset, expand
from kdp_autopilot.makers.designed.sheet import (
    LORA,
    Colors,
    Moment,
    Panel,
    Rule,
    Sheet,
    bounds,
    colors_of,
    draw_image,
    draw_pdf,
    font_name,
    register_fonts,
    text_width,
    word_boxes,
    wrap,
)
from kdp_autopilot.makers.designed.themes import Theme, arrange
from kdp_autopilot.makers.layout import BookText
from kdp_autopilot.production.kdp_specs import (
    POINTS_PER_INCH,
    InteriorGeometry,
    KdpSpec,
    TrimSize,
    interior_geometry,
)

PT = POINTS_PER_INCH
FRONT_PAGES = 2
VARIANTS = {"vine": 3, "corner": 2, "opposite": 2, "quiet": 2}  # different drawings of one arrangement in a book
GREY_PAPER = (PaperType.BW_WHITE, PaperType.BW_CREAM)


@dataclass(frozen=True)
class DesignedContent:
    book: BookText
    theme: Theme
    preset: Preset
    plan: Plan
    spacing: float  # points between lines
    seed: int
    own_questions: tuple[str, ...] = ()


def is_grey(paper: PaperType) -> bool:
    return paper in GREY_PAPER


def page_count_for(content_pages: int, minimum: int) -> tuple[int, int]:
    """(total pages, notes pages added at the end)."""
    total = max(FRONT_PAGES + content_pages, minimum)
    total += total % 2
    return total, total - FRONT_PAGES - content_pages


def geometry_for(spec: KdpSpec, trim: TrimSize, total: int) -> InteriorGeometry:
    plain = margins_for(spec, total)
    floor = max(OUTER_IN, spec.min_outside_margin_bleed_in)
    margins = replace(plain, outside=max(plain.outside, floor), top=max(plain.top, floor),
                      bottom=max(plain.bottom, floor))
    return interior_geometry(spec, trim, True, margins)


def content_pages(content: DesignedContent, minimum: int) -> tuple[list[tuple[str, Moment]], int]:
    """Every page after the two front pages, and how many notes pages were added."""
    listed = expand(content.plan, content.preset, content.own_questions)
    if not listed:
        raise ValueError("The journal has no pages. Add some to its page plan.")
    note = content.preset.note
    listed = [(style, replace(at, texts={**at.texts, "note": note})) for style, at in listed]
    _, added = page_count_for(len(listed), minimum)
    last = listed[-1][1]
    style = content.plan.notes_style if content.plan.notes_style in NOTES else NOTES[0]
    lines = content.preset.lines
    listed += [(style, replace(last, line=lines[(len(listed) + i) % len(lines)])) for i in range(added)]
    return listed, added


# ------------------------------------------------------------------------------------------ the first two pages

def title_sheet(book: BookText, w: float, h: float, colors: Colors, wreath_center: tuple[float, float],
                wreath: float) -> Sheet:
    """The title inside the wreath. ``wreath_center`` is in live-area points."""
    s = Sheet(w, h, colors, 20)
    cx, cy = wreath_center
    room = wreath * 1.34  # width of the words inside the ring
    size, lines = fit_words(book.title, "regular", room, wreath * 1.0, 34 * s.k, 12)
    sub_size, sub = (0.0, [])
    if book.subtitle:
        sub_size, sub = fit_words(book.subtitle, "italic", room * 0.94, wreath * 0.5, 11.5 * s.k, 7)
    height = len(lines) * size * 1.16 + (len(sub) * sub_size * 1.4 + 26 if sub else 0)
    y = cy - height / 2 + size * 0.86
    for line in lines:
        s.words(cx, y, line, size / s.k, "regular", colors.accent, "center")
        y += size * 1.16
    if sub:
        y += 1
        s.sprig(cx, y - size * 0.32)
        y += 26 - size * 0.3
        for line in sub:
            s.words(cx, y, line, sub_size / s.k, "italic", colors.ink, "center")
            y += sub_size * 1.4
    if y > cy + wreath * 0.94 and len(lines) + len(sub) > 6:
        s.problems.append("Title page")
    s.words(w / 2, h - 12 * s.k, book.author, 12.5, "regular", colors.accent2, "center", w, 0.6)
    return s


def fit_words(text: str, style: str, width: float, height: float, size: float, minimum: float,
              leading: float = 1.16) -> tuple[float, list[str]]:
    """The biggest size at which the words fit the box, with lines of about the same length."""
    while True:
        lines = wrap(text, size, width, style)
        if (len(lines) * size * leading <= height and all(text_width(x, size, style) <= width for x in lines)) \
                or size <= minimum:
            break
        size -= 0.5
    if len(lines) > 1:  # no short last line: narrow the box while the number of lines stays the same
        narrow = width
        while narrow > width * 0.5:
            trial = wrap(text, size, narrow - 4, style)
            if len(trial) != len(lines) or any(text_width(x, size, style) > width for x in trial):
                break
            narrow, lines = narrow - 4, trial
    return size, lines


def belongs_sheet(book: BookText, w: float, h: float, colors: Colors) -> Sheet:
    s = Sheet(w, h, colors, 20, foot=70)
    k = s.k
    y = h * 0.27
    s.words(w / 2, y, "This journal belongs to", 21, "regular", colors.accent, "center", w * 0.86)
    s.sprig(w / 2, y + 16 * k)
    s.ops.append(Rule(w * 0.14, y + 58 * k, w * 0.86, y + 58 * k, 0.8, colors.rule))
    s.field(w * 0.14, y + 92 * k, "Begun on", w * 0.33)
    s.field(w * 0.53, y + 92 * k, "Finished on", w * 0.33)
    s.words(w / 2, y + 132 * k, "If you find this book, please close it and give it back.", 9, "italic", colors.ink,
            "center", w * 0.86)
    notice = (f"Copyright © {book.year} {book.copyright_holder}. All rights reserved. No part of this book may be "
              f"copied or shared in any form without written permission from the copyright holder.")
    lines = wrap(notice, 7.4 * k, w * 0.6)
    s.block(w * 0.2, h - (len(lines) - 1) * 7.4 * k * 1.42 - 6 * k, notice, 7.4, w * 0.6, align="center")
    return s


# ------------------------------------------------------------------------------------------ the plants of a page

@dataclass(frozen=True)
class Art:
    name: str
    variant: int


def art_for(style: str, index: int) -> Art:
    name = {"title": "title", "belongs": "opposite"}.get(style) or pages.PLANTS[style][0]
    return Art(name, index % VARIANTS.get(name, 1))


Boxes = tuple[tuple[int, int, int, int], ...]
TRIES = 14  # drawings to choose from, so that no leaf lies over a word


@lru_cache(maxsize=24)
def _shapes(theme: Theme, art: Art, width: float, height: float, seed: int, bleed: float, words: Boxes = ()):
    """The plants of a background: the first drawing that leaves the words of its pages free (or the one that
    covers the fewest)."""
    best, fewest = None, None
    for k in range(TRIES if words else 1):
        shapes = tuple(arrange(theme, art.name, width, height, seed * 7 + art.variant + k * 100_003, bleed=bleed))
        covered = _covered(shapes, words)
        if best is None or covered < fewest:
            best, fewest = shapes, covered
        if not covered:
            break
    return best


def _covered(shapes, words: Boxes) -> int:
    """How many of the word boxes a leaf or petal reaches into."""
    if not words:
        return 0
    points = np.concatenate([np.asarray(s.points) for s in shapes])
    x, y = points[:, 0], points[:, 1]
    return sum(bool(((x > x0) & (x < x1) & (y > y0) & (y < y1)).any()) for x0, y0, x1, y1 in words)


def words_on(art: Art, geometry: InteriorGeometry, listed) -> Boxes:
    """Where the pages that use this background have words, seen from a right-hand page."""
    if art.name == "title":  # the wreath is built around the title
        return ()
    width = geometry.page_width * PT
    found = set()
    for page_no, (style, index, make) in enumerate(listed, start=1):
        if art_for(style, index) != art:
            continue
        left, top, w, h = _place(geometry, page_no)
        for x0, y0, x1, y1 in word_boxes(make(w, h).ops):
            x0, x1 = left + x0 - 1.5, left + x1 + 1.5
            if page_no % 2 == 0:
                x0, x1 = width - x1, width - x0
            found.add((math.floor(x0), math.floor(top + y0), math.ceil(x1), math.ceil(top + y1)))
    return tuple(sorted(found))


# A theme holds a dict, which can't be a cache key by itself, so themes are compared by their name.
Theme.__hash__ = lambda self: hash(self.key)  # type: ignore[method-assign,assignment]


def painted(theme: Theme, art: Art, width: float, height: float, seed: int, bleed: float, dpi: float,
            words: Boxes = ()) -> Image.Image:
    """The watercolor background of a right-hand page."""
    shapes = list(_shapes(theme, art, width, height, seed, bleed, words))
    sheet = paint.Painter(width, height, dpi, theme.tint, theme.colors)
    if art.name == "title":
        sheet.wash(theme.colors["petal"], (width - bleed) / 2, height * 0.42, width * 0.36, width * 0.38, 0.22, 3)
    return sheet.paint(shapes).image()


class _Plants:
    """Puts each background in the PDF once and draws it on any page, mirrored on left-hand pages."""

    def __init__(self, canvas: Canvas, content: DesignedContent, geometry: InteriorGeometry, dpi: float, grey: bool,
                 listed):
        self.c, self.content, self.grey, self.dpi = canvas, content, grey, dpi
        self.geometry, self.listed = geometry, listed
        self.w, self.h = geometry.page_width * PT, geometry.page_height * PT
        self.bleed = geometry.bleed_in * PT
        self.known: set[Art] = set()

    def draw(self, art: Art, left_hand: bool) -> None:
        name = f"plants-{art.name}-{art.variant}"
        if art not in self.known:
            self._store(art, name)
            self.known.add(art)
        self.c.saveState()
        if left_hand:
            self.c.transform(-1, 0, 0, 1, self.w, 0)
        self.c.doForm(name)
        self.c.restoreState()

    def _store(self, art: Art, name: str) -> None:
        content = self.content
        words = words_on(art, self.geometry, self.listed)
        self.c.beginForm(name, 0, 0, self.w, self.h)
        if self.grey:
            paint.ink_pdf(self.c, list(_shapes(content.theme, art, self.w, self.h, content.seed, self.bleed, words)),
                          self.h)
        else:
            data = io.BytesIO()
            painted(content.theme, art, self.w, self.h, content.seed, self.bleed, self.dpi, words).save(
                data, format="JPEG", quality=90, subsampling=0)
            data.seek(0)
            self.c.drawImage(ImageReader(data), 0, 0, width=self.w, height=self.h)
        self.c.endForm()


def _place(geometry: InteriorGeometry, page_no: int) -> tuple[float, float, float, float]:
    """Left, top, width and height of the live area on the PDF page, in points."""
    box = geometry.live_area(page_no)
    return box.x * PT, (geometry.page_height - box.top) * PT, box.width * PT, box.height * PT


def sheets(content: DesignedContent, spec: KdpSpec, trim: TrimSize, paper: PaperType):
    """(geometry, notes pages added, [(style, index of that style, function drawing its Sheet)])."""
    listed, added = content_pages(content, spec.paper[paper].min_pages)
    total = FRONT_PAGES + len(listed)
    geometry = geometry_for(spec, trim, total)
    colors = colors_of(content.theme, is_grey(paper))
    counts: dict[str, int] = {}
    out = []

    def add(style: str, make) -> None:
        name = art_for(style, 0).name
        out.append((style, counts.get(name, 0), make))
        counts[name] = counts.get(name, 0) + 1

    def title(w: float, h: float) -> Sheet:
        left, top, _, _ = _place(geometry, 1)
        width, height = geometry.page_width * PT, geometry.page_height * PT
        ring = min(width, height * 0.72) * 0.375
        return title_sheet(content.book, w, h, colors,
                           ((width - geometry.bleed_in * PT) / 2 - left, height * 0.42 - top), ring)

    add("title", title)
    add("belongs", lambda w, h: belongs_sheet(content.book, w, h, colors))
    for style, at in listed:
        add(style, lambda w, h, style=style, at=at: pages.draw(style, w, h, colors, content.spacing, at))
    return geometry, added, out


def render_interior(path: Path, content: DesignedContent, spec: KdpSpec, *, trim: TrimSize,
                    paper: PaperType) -> InteriorResult:
    geometry, added, listed = sheets(content, spec, trim, paper)
    grey = is_grey(paper)
    width, height = geometry.page_width * PT, geometry.page_height * PT
    register_fonts()
    path.parent.mkdir(parents=True, exist_ok=True)
    c = Canvas(str(path), pagesize=(width, height), pageCompression=1, initialFontName=font_name("regular"),
               invariant=1)
    c.setTitle(content.book.title)
    c.setAuthor(content.book.author)
    c.setSubject(content.book.subtitle or content.book.title)
    c.setCreator("KDP Autopilot AI journal maker")
    plants = _Plants(c, content, geometry, max(spec.min_image_dpi, 72), grey, listed)
    outside: list[int] = []
    crowded: list[int] = []
    for page_no, (style, index, make) in enumerate(listed, start=1):
        left, top, w, h = _place(geometry, page_no)
        sheet = make(w, h)
        drawn = bounds(sheet.ops)
        if drawn is None or drawn[0] < -0.5 or drawn[1] < -0.5 or drawn[2] > w + 0.5 or drawn[3] > h + 0.5:
            outside.append(page_no)
        if sheet.problems:
            crowded.append(page_no)
        plants.draw(art_for(style, index), page_no % 2 == 0)
        draw_pdf(c, sheet.ops, left, top, height, grey=grey)
        c.showPage()
    c.save()
    total = len(listed)
    notes = []
    if added:
        notes.append(f"{added} notes page{'s were' if added > 1 else ' was'} added at the end, to reach an even "
                     "page count and the paper's minimum.")
    limits = spec.paper[paper]
    if total > limits.max_pages:
        notes.append(f"The book has {total} pages; the paper allows up to {limits.max_pages}.")
    box = geometry.live_area(1)
    return InteriorResult(path, total, list(range(1, total + 1)), added, geometry.margins,
                          (box.x, box.y, box.width, box.height), outside, notes, bleed=True, crowded=crowded)


# ------------------------------------------------------------------------------------------ on the screen

def page_image(content: DesignedContent, spec: KdpSpec, *, trim: TrimSize, paper: PaperType, page: int,
               width_px: int = 420) -> Image.Image:
    """A picture of one page as it will be cut (page 0 is the title page)."""
    geometry, _, listed = sheets(content, spec, trim, paper)
    if not 0 <= page < len(listed):
        raise ValueError("That page number does not exist.")
    style, index, make = listed[page]
    page_no = page + 1
    width, height, bleed = geometry.page_width * PT, geometry.page_height * PT, geometry.bleed_in * PT
    scale = width_px / (trim.width_in * PT)
    art = art_for(style, index)
    words = words_on(art, geometry, listed)
    if is_grey(paper):
        shapes = list(_shapes(content.theme, art, width, height, content.seed, bleed, words))
        image = paint.ink_image(shapes, width, height, int(round(width * scale))).convert("RGB")
    else:
        image = painted(content.theme, art, width, height, content.seed, bleed, 72 * scale, words)
    if page_no % 2 == 0:
        image = image.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    left, top, w, h = _place(geometry, page_no)
    draw_image(image, make(w, h).ops, left, top, scale)
    x = bleed * scale if page_no % 2 == 0 else 0
    return image.crop((int(round(x)), int(round(bleed * scale)), int(round(x)) + width_px,
                       int(round(bleed * scale + trim.height_in * PT * scale))))


__all__ = ["DesignedContent", "LORA", "Panel", "content_pages", "flora", "geometry_for", "page_count_for",
           "page_image", "render_interior", "sheets"]
