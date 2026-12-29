"""Journal and planner print interior: lined, dot grid and graph pages, daily and weekly planners and
gratitude pages, drawn by the app (no AI, nothing to download).

Interior layout (paperback, no bleed, printed on both sides):

1. title page
2. "This journal belongs to" with the copyright notice at the bottom
3. the content pages: one section for each chosen page type, in the order chosen, sharing the page count

One more page of the last type is added when needed to make an even page count. The owner's page count is
never lower than KDP's 24-page minimum, so no blank padding is needed.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

from kdp_autopilot.domain.enums import PaperType
from kdp_autopilot.makers.drawing import Dot, Item, Line, Rect, Ring, Text, fit_size
from kdp_autopilot.makers.layout import BookText, PageFn, frame, ornament, paragraph, render_pages, ruled_lines, title_page
from kdp_autopilot.production.fonts import FontFamily
from kdp_autopilot.production.kdp_specs import POINTS_PER_INCH, KdpSpec, TrimSize

PT = POINTS_PER_INCH
FRONT_PAGES = 2
# Line spacing in inches: wide ruled (11/32"), college ruled (9/32") and narrow ruled (1/4").
SPACING_IN = {"wide": 11 / 32, "college": 9 / 32, "narrow": 1 / 4}
LIGHT = 0.6  # grey of ruled lines, so writing stands out
HOURS = ("6 AM", "7 AM", "8 AM", "9 AM", "10 AM", "11 AM", "12 PM", "1 PM", "2 PM", "3 PM", "4 PM", "5 PM",
         "6 PM", "7 PM", "8 PM", "9 PM")
DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


@dataclass(frozen=True)
class JournalContent:
    book: BookText
    spacing: str  # wide / college / narrow
    pages: tuple[str, ...]  # the page type of every content page, in order


def section_pages(styles: tuple[str, ...], count: int) -> list[str]:
    """``count`` page types: one section per style, in order, the first sections one page longer if needed."""
    if not styles:
        raise ValueError("Pick at least one page type.")
    base, extra = divmod(count, len(styles))
    out: list[str] = []
    for k, style in enumerate(styles):
        out += [style] * (base + (1 if k < extra else 0))
    return out


def page_count_for(content_pages: int) -> tuple[int, int]:
    """(total pages, pages added to make the count even)."""
    total = FRONT_PAGES + content_pages
    return (total + 1, 1) if total % 2 else (total, 0)


# ------------------------------------------------------------------------------------------ page types

def _date_line(w: float, label: str = "Date") -> list[Item]:
    return [Text(w - 150, 14, label, 10, "regular", "left", 0.25),
            Line(w - 150 + 32, 16, w, 16, 0.6, LIGHT)]


def lined(w: float, h: float, s: float) -> list[Item]:
    return _date_line(w) + ruled_lines(0, 26, w, h, s, gray=LIGHT, width=0.5)


def dotted(w: float, h: float, s: float) -> list[Item]:
    items: list[Item] = []
    cols, rows = int((w - 2) // s), int((h - 2) // s)
    x0, y0 = (w - cols * s) / 2, (h - rows * s) / 2
    for r in range(rows + 1):
        for c in range(cols + 1):
            items.append(Dot(x0 + c * s, y0 + r * s, 0.7, 0.45))
    return items


def grid(w: float, h: float, s: float) -> list[Item]:
    items: list[Item] = []
    cols, rows = int(w // s), int(h // s)
    x0, y0 = (w - cols * s) / 2, (h - rows * s) / 2
    for c in range(cols + 1):
        items.append(Line(x0 + c * s, y0, x0 + c * s, y0 + rows * s, 0.35, 0.65))
    for r in range(rows + 1):
        items.append(Line(x0, y0 + r * s, x0 + cols * s, y0 + r * s, 0.35, 0.65))
    return items


def _heading(x: float, y: float, text: str, size: float = 11) -> Text:
    return Text(x, y, text, size, "bold", "left", 0.15)


def _box(x: float, y: float, w: float, h: float) -> Rect:
    return Rect(x, y, w, h, 0.8, 0.35)


def _checkbox_lines(x: float, y: float, w: float, bottom: float, s: float) -> list[Item]:
    items: list[Item] = []
    y += s
    box = min(s * 0.5, 9)
    while y <= bottom + 0.01:
        items.append(Rect(x, y - box - 1.5, box, box, 0.6, 0.3))
        items.append(Line(x + box + 5, y, x + w, y, 0.5, LIGHT))
        y += s
    return items


def daily(w: float, h: float, s: float) -> list[Item]:
    items: list[Item] = [Text(0, 14, "Date", 10, "regular", "left", 0.25), Line(32, 16, w * 0.45, 16, 0.6, LIGHT)]
    # Day of the week: circle one.
    letters = "MTWTFSS"
    r = 7.5
    x = w - 7 * (2 * r + 3) + r
    for k, ch in enumerate(letters):
        cx = x + k * (2 * r + 3)
        items.append(Ring(cx, 12, r, 0.6, 0.35))
        items.append(Text(cx, 15.2, ch, 8.5, "regular", "center", 0.25))
    top = 30
    pri_h = 3 * s + 22
    items.append(_box(0, top, w, pri_h))
    items.append(_heading(8, top + 15, "Top 3 priorities"))
    items += _checkbox_lines(8, top + 18, w - 16, top + pri_h - 4, s)
    y = top + pri_h + 10
    notes_h = max(h * 0.16, 3 * s + 22)
    col_h = h - y - notes_h - 10
    left_w = w * 0.56
    items.append(_box(0, y, left_w - 5, col_h))
    items.append(_heading(8, y + 15, "Schedule"))
    row = (col_h - 22) / len(HOURS)
    for k, hour in enumerate(HOURS):
        ry = y + 22 + (k + 1) * row
        items.append(Text(8, ry - row * 0.28, hour, min(8.5, row * 0.55), "regular", "left", 0.3))
        items.append(Line(44, ry, left_w - 13, ry, 0.5, LIGHT))
    items.append(_box(left_w + 5, y, w - left_w - 5, col_h))
    items.append(_heading(left_w + 13, y + 15, "To do"))
    items += _checkbox_lines(left_w + 13, y + 18, w - left_w - 26, y + col_h - 4, s)
    ny = y + col_h + 10
    items.append(_box(0, ny, w, h - ny))
    items.append(_heading(8, ny + 15, "Notes"))
    items += ruled_lines(8, ny + 18, w - 16, h - 4, s, gray=LIGHT, width=0.5)
    return items


def weekly(w: float, h: float, s: float) -> list[Item]:
    items: list[Item] = [Text(0, 14, "Week of", 10, "regular", "left", 0.25), Line(46, 16, w * 0.55, 16, 0.6, LIGHT)]
    top, gap = 28, 8
    labels = list(DAYS) + ["Goals and notes"]
    cols = 2
    rows = 4
    bw, bh = (w - gap) / cols, (h - top - gap * (rows - 1)) / rows
    for k, label in enumerate(labels):
        r, c = divmod(k, cols)
        x, y = c * (bw + gap), top + r * (bh + gap)
        items.append(_box(x, y, bw, bh))
        items.append(_heading(x + 8, y + 15, label, 10.5))
        items += ruled_lines(x + 8, y + 18, bw - 16, y + bh - 4, s, gray=LIGHT, width=0.5)
    return items


GRATITUDE_PROMPTS = (
    ("Today I am grateful for", 3, True),
    ("The best part of today", 3, False),
    ("Something kind I did or saw", 2, False),
    ("Tomorrow I look forward to", 2, False),
)


def gratitude(w: float, h: float, s: float) -> list[Item]:
    items: list[Item] = _date_line(w)
    # How today felt: five circles to fill in, from low to great.
    items.append(Text(0, 14, "Today felt", 10, "regular", "left", 0.25))
    for k in range(5):
        items.append(Ring(62 + k * 18, 10.5, 6, 0.6, 0.35))
    y = 30
    lines_total = sum(n for _, n, _ in GRATITUDE_PROMPTS)
    heads = len(GRATITUDE_PROMPTS) * 26
    space = max(s, (h - y - heads) / max(lines_total, 1))
    for prompt, n, numbered in GRATITUDE_PROMPTS:
        items.append(_heading(0, y + 16, prompt))
        y += 22
        for k in range(n):
            y += space
            if y > h:
                break
            if numbered:
                items.append(Text(0, y - 3, f"{k + 1}.", 10, "regular", "left", 0.3))
            items.append(Line(16 if numbered else 0, y, w, y, 0.5, LIGHT))
        y += 4
    return items


PAGE_TYPES = {"lined": lined, "dotted": dotted, "grid": grid, "daily": daily, "weekly": weekly,
              "gratitude": gratitude}


def draw_page(style: str, spacing: str, w: float, h: float) -> list[Item]:
    return PAGE_TYPES[style](w, h, SPACING_IN[spacing] * PT)


# ------------------------------------------------------------------------------------------ the book

def title_decoration(w: float, h: float) -> list[Item]:
    """A simple ornament under the title: a few ruled lines with a pen dot, like an open notebook page."""
    items: list[Item] = []
    lines = 5
    for k in range(lines):
        y = h * 0.25 + k * h * 0.12
        inset = w * (0.08 + 0.04 * abs(k - 2))
        items.append(Line(inset, y, w - inset, y, 0.8, 0.55))
    items.append(Dot(w / 2, h * 0.25 + 2 * h * 0.12, 3.5, 0.2))
    return items


def sun(w: float, h: float) -> list[Item]:
    """A sun with long and short rays, the ornament on the title pages that match the newer covers."""
    cx, cy, r = w / 2, h / 2, min(w, h) * 0.17
    items: list[Item] = [Ring(cx, cy, r, 1.4, 0.2), Ring(cx, cy, r * 0.8, 0.5, 0.4)]
    for k in range(32):
        a = 2 * math.pi * k / 32
        near, far = r * 1.22, r * (2.15 if k % 4 == 0 else 1.75 if k % 2 == 0 else 1.48)
        items.append(Line(cx + near * math.cos(a), cy + near * math.sin(a), cx + far * math.cos(a), cy + far * math.sin(a),
                          1.3 if k % 2 == 0 else 0.7, 0.25, None, True))
    return items


def belongs_page(book: BookText, family: FontFamily) -> PageFn:
    def draw(w: float, h: float) -> list[Item]:
        items: list[Item] = [*(frame(w, h) + ornament(w / 2, h * 0.47) if family.display else []),
                             Text(w / 2, h * 0.3, "This journal belongs to", 24 if family.display else 20, "display",
                                  "center"),
                             Line(w * 0.12, h * 0.42, w * 0.88, h * 0.42, 1.0, 0.3)]
        notice = (f"Copyright (c) {book.year} {book.copyright_holder}. All rights reserved. No part of this book "
                  f"may be copied or shared in any form without written permission from the copyright holder.")
        para, _ = paragraph(notice, *((w * 0.08, h - 58, w * 0.84) if family.display else (0, h - 40, w)), 8.5, family,
                            align="center")
        return items + para

    return draw


def build_pages(content: JournalContent, family: FontFamily) -> tuple[list[PageFn], int]:
    if not content.pages:
        raise ValueError("The journal has no pages.")
    total, added = page_count_for(len(content.pages))
    styles = list(content.pages) + [content.pages[-1]] * added

    def make(style: str) -> PageFn:
        return lambda w, h: draw_page(style, content.spacing, w, h)

    pages = [title_page(content.book, family, sun if family.display else title_decoration), belongs_page(content.book, family)]
    pages += [make(style) for style in styles]
    assert len(pages) == total
    return pages, added


def render_interior(path: Path, content: JournalContent, spec: KdpSpec, *, trim: TrimSize, paper: PaperType,
                    family: FontFamily):
    pages, added = build_pages(content, family)
    notes = []
    if added:
        notes.append("One more page was added at the end to make an even page count.")
    return render_pages(path, content.book, spec, trim=trim, paper=paper, family=family, pages=pages,
                        creator="KDP Autopilot AI journal maker", padded_pages=added, notes=notes)


__all__ = ["JournalContent", "PAGE_TYPES", "SPACING_IN", "draw_page", "page_count_for", "render_interior",
           "section_pages", "fit_size"]
