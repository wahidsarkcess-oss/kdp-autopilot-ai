"""The print interior of a tracing book: title, copyright, a welcome, how to use the book, a warm-up, the star path,
the practice pages, a certificate and a page for grown-ups. Black ink on white paper, printed on both sides, no bleed.
"""

from __future__ import annotations

import io
from dataclasses import dataclass
from pathlib import Path

from PIL import Image
from reportlab.pdfgen.canvas import Canvas

from kdp_autopilot.coloring.book import InteriorResult, margins_for
from kdp_autopilot.domain.enums import PaperType
from kdp_autopilot.makers.layout import BookText, live_box
from kdp_autopilot.makers.tracing import pages as pg
from kdp_autopilot.makers.tracing import plans
from kdp_autopilot.makers.tracing.ink import Op, bounds, draw_pdf
from kdp_autopilot.production.fonts import register_reportlab
from kdp_autopilot.production.kdp_specs import POINTS_PER_INCH, KdpSpec, TrimSize
from kdp_autopilot.production.page_images import picture_of

PT = POINTS_PER_INCH
ENGINE_VERSION = 1  # of the tracing pages; stored with each build
FRONT_PAGES, END_PAGES = 6, 2
INSET = 3.0  # points between the margin and the widest line, so nothing sits right on it


@dataclass(frozen=True)
class TracingContent:
    book: BookText
    preset: plans.Preset
    parts: tuple[str, ...]


def page_count_for(practice_pages: int) -> tuple[int, int]:
    """(total pages, pages added to make the count even)."""
    total = FRONT_PAGES + practice_pages + END_PAGES
    return (total + 1, 1) if total % 2 else (total, 0)


def _page_ops(draw: pg.PageFn, w: float, h: float) -> list[Op]:
    return draw(w - 2 * INSET, h)


def _measure(op) -> float:
    return pg.measure(op.text, op.size, op.style)


def render_interior(path: Path, content: TracingContent, spec: KdpSpec, *, trim: TrimSize, paper: PaperType) -> InteriorResult:
    pages = pg.book_pages(content.book, content.preset, content.parts)
    total = len(pages)
    added = page_count_for(len(plans.content_pages(content.parts)))[1]
    width, height = trim.width_in * PT, trim.height_in * PT
    font = pg.family()
    register_reportlab(font)
    path.parent.mkdir(parents=True, exist_ok=True)
    c = Canvas(str(path), pagesize=(width, height), pageCompression=1, initialFontName=font.rl_name(), invariant=1)
    c.setTitle(content.book.title)
    c.setAuthor(content.book.author)
    c.setSubject(content.book.subtitle or content.book.title)
    c.setCreator("KDP Autopilot AI tracing book maker")
    outside: list[int] = []
    for number, draw in enumerate(pages, start=1):
        left, top, w, h = live_box(spec, trim, total, number)
        ops = _page_ops(draw, w, h)
        box = bounds(ops, _measure)
        if box is None or box[0] < -INSET or box[1] < 0 or box[2] > w - INSET or box[3] > h + 0.5:
            outside.append(number)
        draw_pdf(c, ops, height, font, left + INSET, top)
        c.showPage()
    c.save()
    limits = spec.paper[paper]
    notes = ["One drawing page was added near the end to make an even page count."] if added else []
    if total > limits.max_pages:
        notes.append(f"The book has {total} pages; the paper allows up to {limits.max_pages}.")
    if total < limits.min_pages:
        notes.append(f"The book has {total} pages; the paper needs at least {limits.min_pages}. Add another part.")
    live = live_box(spec, trim, total, 1)
    return InteriorResult(path, total, list(range(1, total + 1)), added, margins_for(spec, total),
                          (live[0] / PT, (height - live[1] - live[3]) / PT, live[2] / PT, live[3] / PT), outside, notes)


def page_image(content: TracingContent, spec: KdpSpec, *, trim: TrimSize, page: int, width_px: int) -> Image.Image:
    """One page (0 is the first) as the PDF prints it, margins included."""
    pages = pg.book_pages(content.book, content.preset, content.parts)
    width, height = trim.width_in * PT, trim.height_in * PT
    left, top, w, h = live_box(spec, trim, len(pages), page + 1)
    font = pg.family()
    register_reportlab(font)
    out = io.BytesIO()
    c = Canvas(out, pagesize=(width, height), pageCompression=0, initialFontName=font.rl_name(), invariant=1)
    draw_pdf(c, _page_ops(pages[page], w, h), height, font, left + INSET, top)
    c.showPage()
    c.save()
    return picture_of(out.getvalue(), width_px)
