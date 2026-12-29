"""Shared page layout for puzzle books and journals: margins, text blocks, the title page and the PDF writer.

Each page is a function that draws inside the page's live area (the page inside its margins) and returns a
list of drawing items. ``render_pages`` places every page on the right side of the spread (wider inside
margin on the binding side), writes the PDF with embedded fonts and records any page that drew past its
margins, so the file checks can report it.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from reportlab.lib.utils import simpleSplit
from reportlab.pdfgen.canvas import Canvas

from kdp_autopilot.coloring.book import InteriorResult, balanced, margins_for
from kdp_autopilot.domain.enums import PaperType
from kdp_autopilot.makers.drawing import Dot, Item, Line, Rect, Text, bounds, draw_pdf, fit_size
from kdp_autopilot.makers.large_print import measure
from kdp_autopilot.production.fonts import STYLES, FontFamily, register_reportlab
from kdp_autopilot.production.kdp_specs import POINTS_PER_INCH, KdpSpec, TrimSize

PT = POINTS_PER_INCH
PageFn = Callable[[float, float], list[Item]]


@dataclass(frozen=True)
class BookText:
    title: str
    subtitle: str | None
    author: str
    copyright_holder: str
    year: int


def live_box(spec: KdpSpec, trim: TrimSize, total_pages: int, page_no: int) -> tuple[float, float, float, float]:
    """(left, top, width, height) in points of the area inside the margins of a page (odd pages are on the right)."""
    m = margins_for(spec, total_pages)
    left = m.inside if page_no % 2 == 1 else m.outside
    width = trim.width_in - m.inside - m.outside
    return left * PT, m.top * PT, width * PT, (trim.height_in - m.top - m.bottom) * PT


def live_size(spec: KdpSpec, trim: TrimSize, total_pages: int) -> tuple[float, float]:
    _, _, w, h = live_box(spec, trim, total_pages, 1)
    return w, h


def paragraph(text: str, x: float, y: float, width: float, size: float, family: FontFamily, *,
              style: str = "regular", leading: float = 1.4, align: str = "left") -> tuple[list[Item], float]:
    """Wrapped text from the baseline ``y`` down. Returns the items and the y of the next free line."""
    register_reportlab(family)
    font = family.rl_name(style if style in STYLES else "regular")
    items: list[Item] = []
    ax = {"left": x, "center": x + width / 2, "right": x + width}[align]
    for line in simpleSplit(text, font, size, width):
        items.append(Text(ax, y, line, size, style, align))
        y += size * leading
    return items, y


def title_lines(text: str, width: float, size: float, minimum: float, max_lines: int, style: str,
                family: FontFamily) -> tuple[list[str], float]:
    register_reportlab(family)
    font = family.rl_name(style)
    while True:
        lines = simpleSplit(text, font, size, width)
        if len(lines) <= max_lines or size <= minimum:
            return lines, size
        size -= 1


def title_page(book: BookText, family: FontFamily, decoration: Callable[[float, float], list[Item]] | None = None,
               ) -> PageFn:
    def draw(w: float, h: float) -> list[Item]:
        items: list[Item] = frame(w, h) if family.display else []
        lines, size = title_lines(book.title, w * (0.86 if family.display else 1), 38 if family.display else 32, 16,
                                  3, "display", family)
        if family.display:
            lines = balanced(book.title, family.rl_name("display"), size, lines, w * 0.86)
        y = h * 0.2
        for line in lines:
            items.append(Text(w / 2, y, line, size, "display", "center"))
            y += size * 1.2
        if book.subtitle:
            sub, s2 = title_lines(book.subtitle, w * (0.8 if family.display else 0.9), 15, 10, 3, "italic", family)
            y += 4
            for line in sub:
                items.append(Text(w / 2, y, line, s2, "italic", "center"))
                y += s2 * 1.3
        if family.display:
            items += ornament(w / 2, y + 8)
            y += 14
        if decoration is not None:
            top = y + 24
            size_pt = min(w * 0.7, h * 0.86 - top - (34 if family.display else 30))
            if size_pt > 60:
                items += [_shift(i, (w - size_pt) / 2, top) for i in decoration(size_pt, size_pt)]
        author = fit_size(book.author, 14, 9, w * (0.86 if family.display else 1), "regular", family)
        items.append(Text(w / 2, h * (0.93 if family.display else 0.94), book.author, author, "regular", "center"))
        return items

    return draw


def frame(w: float, h: float) -> list[Item]:
    """A fine double line around the page, for title pages."""
    return [Rect(1.5, 1.5, w - 3, h - 3, 1.4, 0.15), Rect(7, 7, w - 14, h - 14, 0.5, 0.35)]


def ornament(cx: float, y: float, gray: float = 0.25) -> list[Item]:
    """Two short lines with three dots between them."""
    return [Line(cx - 62, y, cx - 14, y, 0.9, gray), Line(cx + 14, y, cx + 62, y, 0.9, gray),
            Dot(cx - 7, y, 1.4, gray), Dot(cx, y, 2.4, gray), Dot(cx + 7, y, 1.4, gray)]


def _shift(item: Item, dx: float, dy: float) -> Item:
    from kdp_autopilot.makers.drawing import shift

    return shift(item, dx, dy)


def text_page(blocks: list[tuple[str, float, str]], family: FontFamily, *, start: float = 0.08,
              leading: float = 1.4) -> PageFn:
    """A page of text blocks: (style, size, text). Headings are bold blocks."""

    def draw(w: float, h: float) -> list[Item]:
        items: list[Item] = []
        y = h * start
        for style, size, text in blocks:
            if style == "bold":
                y += size * 0.6
            new, nxt = paragraph(text, 0, y + size, w, size, family, style=style, leading=leading)
            items += new
            y = nxt - size * leading + size * 0.35 + size * 0.7
        return items

    return draw


def ruled_lines(x: float, y: float, w: float, bottom: float, spacing: float, *, gray: float = 0.55,
                width: float = 0.5) -> list[Item]:
    out: list[Item] = []
    y += spacing
    while y <= bottom + 0.01:
        out.append(Line(x, y, x + w, y, width, gray))
        y += spacing
    return out


def notes_page(family: FontFamily, spacing: float = 0.3125 * PT, heading: str = "Notes", *,
               large: bool = False) -> PageFn:
    def draw(w: float, h: float) -> list[Item]:
        if large:  # half an inch between dark lines
            return [Text(0, 24, heading, 26, "display")] + ruled_lines(0, 38, w, h, 0.5 * PT, gray=0.2, width=1.0)
        return [Text(0, 18, heading, 16, "display")] + ruled_lines(0, 30, w, h, spacing)

    return draw


def render_pages(path: Path, book: BookText, spec: KdpSpec, *, trim: TrimSize, paper: PaperType,
                 family: FontFamily, pages: list[PageFn], creator: str, padded_pages: int = 0,
                 notes: list[str] | None = None) -> InteriorResult:
    total = len(pages)
    if total % 2:
        raise ValueError("A paperback interior needs an even number of pages.")
    margins = margins_for(spec, total)
    width, height = trim.width_in * PT, trim.height_in * PT
    register_reportlab(family)
    path.parent.mkdir(parents=True, exist_ok=True)
    c = Canvas(str(path), pagesize=(width, height), pageCompression=1, initialFontName=family.rl_name(),
               invariant=1)
    c.setTitle(book.title)
    c.setAuthor(book.author)
    c.setSubject(book.subtitle or book.title)
    c.setCreator(creator)
    out_of_bounds: list[int] = []
    text: set[tuple[float, float]] = set()
    for page_no, draw in enumerate(pages, start=1):
        left, top, w, h = live_box(spec, trim, total, page_no)
        items = draw(w, h)
        drawn = bounds(items, family)
        if drawn is None or drawn[0] < -0.5 or drawn[1] < -0.5 or drawn[2] > w + 0.5 or drawn[3] > h + 0.5:
            out_of_bounds.append(page_no)
        text.update((i.size, i.gray) for i in items if isinstance(i, Text))
        draw_pdf(c, items, height, family, left, top)
        c.showPage()
    c.save()
    limits = spec.paper[paper]
    notes = list(notes or [])
    if total > limits.max_pages:
        notes.append(f"The book has {total} pages; the paper allows up to {limits.max_pages}.")
    box = live_box(spec, trim, total, 1)
    return InteriorResult(path, total, list(range(1, total + 1)), padded_pages, margins,
                          (box[0] / PT, (height - box[1] - box[3]) / PT, box[2] / PT, box[3] / PT),
                          out_of_bounds, notes, text=measure(text))
