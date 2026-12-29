"""Every page of the tracing books.

A page is a function of the space inside the margins, ``draw(w, h)``, and returns ink. All of them share one frame:
a round heading, one line to read aloud, the thing to trace, a short tip for the grown-up and a star to color when
the page is done. The marks are the same everywhere: a black dot is where the pencil starts, an arrow shows the way,
a small square is where it stops.
"""

from __future__ import annotations

import math
import random
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache

from reportlab.lib.utils import simpleSplit

from kdp_autopilot.makers.layout import BookText
from kdp_autopilot.makers.tracing import letters as lt
from kdp_autopilot.makers.tracing import plans
from kdp_autopilot.makers.tracing.ink import (
    BLACK,
    WHITE,
    Disc,
    Op,
    Point,
    Shape,
    Word,
    along,
    arc,
    bend,
    heart_points,
    length,
    place,
    round_rect,
    spaced,
    star_points,
)
from kdp_autopilot.makers.tracing.pictures import picture, spiral
from kdp_autopilot.production.fonts import FontFamily, get_family, register_reportlab

FONT_KEY = "vera"
DOTS, SOFT, FAINT = "#5c5c5c", "#8a8a8a", "#b4b4b4"
STEP, DOT = 9.5, 2.2  # the big dots of the line pages

PageFn = Callable[[float, float], list[Op]]


def family() -> FontFamily:
    return get_family(FONT_KEY)


@lru_cache(maxsize=4096)
def measure(text: str, size: float, style: str = "regular") -> float:
    from reportlab.pdfbase.pdfmetrics import stringWidth

    register_reportlab(family())
    return stringWidth(text, family().rl_name(style), size)


def lines_of(text: str, width: float, size: float, style: str = "regular") -> list[str]:
    register_reportlab(family())
    return simpleSplit(text, family().rl_name(style), size, width)


@dataclass(frozen=True)
class Area:
    """The part of a page that is free for the exercise."""

    x: float
    y: float
    w: float
    h: float

    @property
    def right(self) -> float:
        return self.x + self.w

    @property
    def bottom(self) -> float:
        return self.y + self.h

    @property
    def cx(self) -> float:
        return self.x + self.w / 2

    def rows(self, count: int, gap: float = 0.0) -> list[Area]:
        h = (self.h - gap * (count - 1)) / count
        return [Area(self.x, self.y + k * (h + gap), self.w, h) for k in range(count)]

    def cols(self, count: int, gap: float = 0.0) -> list[Area]:
        w = (self.w - gap * (count - 1)) / count
        return [Area(self.x + k * (w + gap), self.y, w, self.h) for k in range(count)]

    def grid(self, rows: int, cols: int, gap: float = 0.0) -> list[Area]:
        return [c for r in self.rows(rows, gap) for c in r.cols(cols, gap)]

    def cut_top(self, h: float) -> tuple[Area, Area]:
        return Area(self.x, self.y, self.w, h), Area(self.x, self.y + h, self.w, self.h - h)

    def inset(self, d: float) -> Area:
        return Area(self.x + d, self.y + d, self.w - 2 * d, self.h - 2 * d)


# ------------------------------------------------------------------------------------------ marks

def stop_square(x: float, y: float, r: float = 5.5) -> Shape:
    return Shape(((x - r, y - r), (x + r, y - r), (x + r, y + r), (x - r, y + r)), True, 1.6, WHITE)


def trace(points: list[Point], *, step: float = STEP, r: float = DOT, arrows: int = 1, stop: bool = True,
          start: bool = True, dots: bool = True, number: int | None = None, mark: float = 6.0, at: float = 0.5,
          corners: bool = False) -> list[Op]:
    """A line to trace: evenly spaced dots with a start dot, arrows on the way and a stop square. ``corners`` treats
    the points as corners and puts a dot on each of them."""
    total = length(points)
    ops: list[Op] = []
    keep_off: list[tuple[float, float, float]] = []
    if start:
        keep_off.append((*points[0], mark + r))
    if stop:
        keep_off.append((*points[-1], mark + r))
    heads: list[Op] = []
    if dots:
        for k in range(arrows):
            x, y, angle = along(points, total * (k + at) / arrows)
            heads.append(lt.arrow(x, y, angle, 9.5))
            keep_off.append((x, y, 8.5))
        runs = [[a, b] for a, b in zip(points, points[1:])] if corners else [points]
        seen: list[Point] = []
        for run in runs:
            for x, y in spaced(run, step):
                if (all(math.dist((x, y), (a, b)) > d for a, b, d in keep_off)
                        and all(math.dist((x, y), q) > step * 0.4 for q in seen[-1:] + seen[:1])):
                    seen.append((x, y))
                    ops.append(Disc(x, y, r, DOTS))
    ops += heads
    if stop:
        ops.append(stop_square(*points[-1], mark * 0.85))
    if start:
        ops += lt.start_dot(*points[0], mark * (1.15 if number else 1.0), number)
    return ops


def road(points: list[Point], width: float, **kwargs) -> list[Op]:
    """A road with a dotted middle line."""
    return [Shape(tuple(points), False, width, None, BLACK), Shape(tuple(points), False, width - 3.6, None, WHITE),
            *trace(points, **kwargs)]


def pic(name: str, x: float, y: float, w: float, h: float, line: float = 1.7, align: str = "middle") -> list[Op]:
    return place(picture(name), x, y, w, h, line=line, align=align)


def box(a: Area, r: float = 10.0, width: float = 1.6, dash: tuple[float, float] | None = None,
        stroke: str = BLACK) -> Shape:
    return Shape(tuple(round_rect(a.x, a.y, a.w, a.h, r)), True, width, None, stroke, dash)


def line(x1: float, y1: float, x2: float, y2: float, width: float = 1.2, stroke: str = BLACK,
         dash: tuple[float, float] | None = None) -> Shape:
    return Shape(((x1, y1), (x2, y2)), False, width, None, stroke, dash)


def text_block(text: str, x: float, y: float, width: float, size: float, *, style: str = "regular", align: str = "left",
               leading: float = 1.35, fill: str = BLACK) -> tuple[list[Op], float]:
    ops: list[Op] = []
    ax = {"left": x, "center": x + width / 2, "right": x + width}[align]
    for row in lines_of(text, width, size, style):
        ops.append(Word(ax, y, row, size, style, align, fill))
        y += size * leading
    return ops, y


# ------------------------------------------------------------------------------------------ the frame

def heading(text: str, x: float, y: float, height: float, width: float, align: str = "left") -> list[Op]:
    height = min(height, height * width / max(lt.text_width(text, height), 1.0))
    return lt.solid(text, x, y, height, 0.15, align=align)


def frame(w: float, h: float, title: str, say: str = "", tip: str = "", *, star: bool = True) -> tuple[list[Op], Area]:
    """Heading, read-aloud line, tip and star, and the area left for the exercise."""
    ops = heading(title, 3, 27, 23, w - 6)
    top = 44.0
    if say:
        rows = lines_of(say, w - 58, 11, "italic")
        ops.append(Word(1, 54, "Say it:", 9, "bold", fill=DOTS))
        for k, row in enumerate(rows):
            ops.append(Word(44, 54 + k * 14, row, 11, "italic"))
        top = 54 + 14 * (len(rows) - 1) + 12
    foot = 34.0
    if star:
        ops.append(Shape(tuple(star_points(w - 15, h - 14, 14, 0.5)), True, 1.5, WHITE))
        ops.append(Word(w - 36, h - 9, "I did it!", 10.5, "bold", "right"))
    if tip:
        rows = lines_of("For grown-ups: " + tip, w - (130 if star else 0), 8.5)
        y = h - 4 - (len(rows) - 1) * 11
        foot = max(foot, len(rows) * 11 + 10)
        for k, row in enumerate(rows):
            ops.append(Word(0, y + k * 11, row, 8.5, fill=DOTS))
    return ops, Area(0, top, w, h - top - foot)


# ------------------------------------------------------------------------------------------ writing lines

def guides(x: float, w: float, base: float, tall: float, *, tail: bool = True, shade: bool = False,
           top: bool = True) -> list[Op]:
    """Four writing lines: top, dashed middle, the line letters sit on, and a light one for tails."""
    ops: list[Op] = []
    if shade:
        ops.append(Shape(((x, base - tall / 2), (x + w, base - tall / 2), (x + w, base), (x, base)), True, 0.0, "#efefef"))
    if top:
        ops.append(line(x, base - tall, x + w, base - tall, 0.8, SOFT))
    ops += [line(x, base - tall / 2, x + w, base - tall / 2, 0.8, SOFT, (4, 4)),
            line(x, base, x + w, base, 1.5, "#4a4a4a")]
    if tail:
        ops.append(line(x, base + tall / 2, x + w, base + tall / 2, 0.7, FAINT, (1, 3)))
    return ops


def letter_row(text: str, x: float, w: float, base: float, tall: float, count: int, mode: str) -> list[Op]:
    """``count`` copies of a letter or word across a row. Modes: dotted, fading (fewer dots each time) and start
    (only the start dots)."""
    ops: list[Op] = []
    size = lt.text_width(text, tall)
    slot = w / count
    r = max(2.4, tall * 0.055)
    for k in range(count):
        left = x + slot * k + (slot - size) / 2
        strokes = [s for _, found in lt.pen(text, left, base, tall) for s in found]
        real = [s for s in strokes if length([p for run in s for p in run]) > 1e-6]
        if mode != "start":
            keep = 1.0 if mode == "dotted" else 1.0 + 0.5 * k
            ops += lt.dotted(strokes, max(4.6, tall * 0.082), max(1.25, tall * 0.021), gray=DOTS, keep=keep)
        numbered = len(real) > 1 and len(text) == 1 and tall >= 60 and (k == 0 or mode == "start")
        for (px, py), n in lt.starts(strokes if numbered else real[:1] if len(text) == 1 else real[:1], r * 1.25):
            ops += lt.start_dot(px, py, r * (1.3 if numbered else 1.0), n if numbered else None)
    return ops


# ------------------------------------------------------------------------------------------ front pages

def title_page(book: BookText, preset: plans.Preset) -> PageFn:
    def draw(w: float, h: float) -> list[Op]:
        ops: list[Op] = []
        size = 44.0
        rows = [book.title]
        writes = lt.can_write(book.title)
        while size > 18:
            rows = wrap_round(book.title, size, w * 0.94) if writes else lines_of(book.title, w * 0.94, size, "bold")
            if rows and len(rows) <= 3:
                break
            size -= 2
        y = 30 + size
        for row in rows:
            ops += (lt.solid(row, w / 2, y, size, 0.16, align="center") if writes else
                    [Word(w / 2, y, row, size, "bold", "center")])
            y += size * 1.62
        y -= size * 0.7
        if book.subtitle:
            more, y = text_block(book.subtitle, w * 0.1, y + 6, w * 0.8, 14, style="italic", align="center")
            ops += more
        foot = h - 150
        room = foot - y - 22
        ops += pic("pencil cheering", w / 2 - room * 0.4, y + 8, room * 0.8, room, 2.2)
        for name, x in ((preset.pictures[1], 0.13), (preset.pictures[2], 0.87)):
            s = min(w * 0.24, room * 0.55)
            ops += pic(name, w * x - s / 2, y + room * 0.45, s, s, 1.8)
        ops.append(box(Area(w * 0.04, foot, w * 0.92, 96), 16, 2.2))
        ops += lt.solid("This book belongs to", w / 2, foot + 28, 14, 0.15, align="center")
        ops.append(line(w * 0.14, foot + 74, w * 0.86, foot + 74, 1.4))
        ops.append(Word(w / 2, h - 14, book.author, 13, "regular", "center"))
        return ops
    return draw


def wrap_round(text: str, height: float, width: float) -> list[str]:
    """Lines of the app's own lettering, about equally long ([] when one word is wider than the line)."""
    words = text.split()

    def fill(limit: float) -> list[str]:
        rows: list[str] = []
        for word in words:
            if lt.text_width(word, height) > limit:
                return []
            trial = f"{rows[-1]} {word}" if rows else word
            if rows and lt.text_width(trial, height) <= limit:
                rows[-1] = trial
            else:
                rows.append(word)
        return rows

    best = fill(width)
    limit = width
    while best:  # the narrowest column that still needs no more lines
        limit -= height * 0.1
        tighter = fill(limit)
        if not tighter or len(tighter) > len(best):
            break
        best = tighter
    return best


def copyright_page(book: BookText) -> PageFn:
    def draw(w: float, h: float) -> list[Op]:
        ops: list[Op] = pic("snail", w * 0.36, h * 0.28, w * 0.28, w * 0.28, 1.8)
        y = h * 0.62
        for size, style, text in (
                (10.5, "bold", f"Copyright © {book.year} {book.copyright_holder}. All rights reserved."),
                (9.5, "regular", "No part of this book may be reproduced or shared in any form without written permission "
                                 "from the copyright holder. You may copy pages for use with your own child or class."),
                (9.5, "regular", "Use a pencil or a crayon. Felt pens can show through to the next page."),
                (9.5, "regular", "This book is for practice and fun. It is not a test, and every child learns at their own "
                                 "pace.")):
            more, y = text_block(text, w * 0.08, y, w * 0.84, size, style=style, align="center")
            ops += more
            y += 9
        return ops
    return draw


def _plan_in_two_lines(parts: tuple[str, ...]) -> tuple[str, str]:
    """What Pip says the book is about."""
    lines = any(p in parts for p in (plans.LINES, plans.CURVES))
    shapes = plans.SHAPES in parts
    letters = any(p in parts for p in (plans.CAPITALS, plans.SMALL, plans.MATCHING))
    numbers = any(p in parts for p in (plans.NUMBERS, plans.TEENS))
    words = any(p in parts for p in (plans.WORDS, plans.WORD_PAGES, plans.WRITING))
    if (lines or shapes) and (letters or numbers or words):
        return ("We'll draw lines and wiggles," if lines else "We'll trace shapes,",
                "trace shapes, and learn to write." if lines and shapes else "and learn to write.")
    if lines or shapes:
        return ("We'll draw lines and wiggles" if lines else "We'll trace shapes big and small",
                "and trace lots of shapes." if lines and shapes else "and color the pictures.")
    named = [n for n, on in (("letters", letters), ("numbers", numbers), ("words", words)) if on]
    what = " and ".join([", ".join(named[:-1]), named[-1]] if len(named) > 1 else named)
    return (f"We'll trace {what},", "count and color together.") if numbers else (f"We'll trace {what}", "and color the pictures.")


def welcome(parts: tuple[str, ...]) -> PageFn:
    return lambda w, h: _welcome(w, h, _plan_in_two_lines(parts))


def _welcome(w: float, h: float, plan: tuple[str, str]) -> list[Op]:
    ops, a = frame(w, h, "Hello, little writer!", "", "Let your child choose the colors. Going over the lines is fine: at "
                   "this stage, holding the pencil and having fun matter most.")
    bubble_h = a.h * 0.34
    edge = round_rect(a.x + 6, a.y + 6, a.w - 12, bubble_h, 26)
    ops.append(Shape(tuple(edge), True, 2.2, WHITE))
    tail = [(a.cx - 34, a.y + 5 + bubble_h), (a.cx - 6, a.y + bubble_h + 34), (a.cx + 2, a.y + 5 + bubble_h)]
    ops += [Shape(tuple(tail), False, 2.2, WHITE), line(a.cx - 32, a.y + 6 + bubble_h, a.cx, a.y + 6 + bubble_h, 4, WHITE)]
    rows = ("Hello! I'm Pip the Pencil.", "I'm so happy you're here.", *plan, "Are you ready?")
    size = min(17.0, bubble_h / 11.5)
    gap = (bubble_h - 24) / len(rows)
    for k, row in enumerate(rows):
        fit = min(size, size * (a.w - 50) / lt.text_width(row, size))
        ops += lt.solid(row, a.cx, a.y + 14 + gap * (k + 0.68), fit, 0.14, align="center")
    ops += pic("pencil cheering", a.x, a.y + bubble_h + 40, a.w, a.h - bubble_h - 78, 2.6)
    ops += lt.solid("Color me!", a.cx, a.bottom - 6, 13, 0.14, align="center")
    return ops


def how_to(w: float, h: float) -> list[Op]:
    ops, a = frame(w, h, "How to use this book", star=False)
    ops.append(Word(1, 56, "For grown-ups", 12, "bold", fill=DOTS))
    y = 82.0
    steps = (("Warm up", "Wiggle fingers, clap, or draw the shape in the air with a finger."),
             ("Trace", "Follow the dots with a pencil or crayon, from the start dot."),
             ("Try", "Have a go in the empty space. It doesn't have to be neat."),
             ("Celebrate", "Color the star at the bottom of the page."))
    for k, (name, what) in enumerate(steps, 1):
        ops += lt.start_dot(11, y - 4, 10, k)
        ops += lt.solid(name, 32, y, 13, 0.15)
        more, y2 = text_block(what, 124, y, w - 126, 11)
        ops += more
        y = max(y2, y + 15) + 15
    y += 8
    ops += lt.solid("The marks", 2, y + 10, 16, 0.15)
    y += 38
    for x, mark, word in ((0.0, lt.start_dot(12, y, 7), "Start here"), (w * 0.34, [lt.arrow(w * 0.34 + 12, y, 0, 17)], "Go this way"),
                          (w * 0.68, [stop_square(w * 0.68 + 12, y, 6.5)], "Stop here")):
        ops += mark
        ops.append(Word(x + 28, y + 4.5, word, 12, "bold"))
    y += 34
    ops += trace([(12, y), (w - 12, y)], arrows=2)
    y += 38
    ops += lt.solid("Helpful habits", 2, y + 10, 16, 0.15)
    y += 36
    for text in ("Five to ten minutes is plenty. Stop while your child is still enjoying it.",
                 "Praise the effort (“You kept going!”) more than neat lines.",
                 "A thick pencil, a chunky crayon or a triangle pencil is easier for small hands.",
                 "Pinch the pencil between thumb and pointer finger and let it rest on the middle finger. Feet flat, "
                 "back straight, and the other hand holds the page still.",
                 "Left-handed? Tilt the page a little to the right and hold the pencil a little higher up.",
                 "Work through the pages in order, because each one builds on the one before.",
                 "Schools teach some letters in slightly different ways. If your child's school uses another style, "
                 "follow the school."):
        ops.append(Disc(5, y - 3.6, 2.2))
        more, y = text_block(text, 16, y, w - 18, 11)
        ops += more
        y += 6
    left = h - y
    if left > 90:
        ops += pic("pencil", w * 0.36, y, w * 0.28, min(left, 170.0) - 6, 2.0)
    return ops


def tap_dots(w: float, h: float) -> list[Op]:
    ops, a = frame(w, h, "Tap, tap, tap!", "Can you fill the puddle with raindrops? Tap gently with your pencil.",
                   "Dots are the easiest marks to make. They are a good way to warm up the hand and the pencil grip.")
    for k, c in enumerate(Area(a.x, a.y, a.w, a.h * 0.2).cols(3, 14)):
        ops += pic("cloud", c.x, c.y + (6 if k == 1 else 0), c.w, c.h - 6, 2.0)
    rng = random.Random(7)
    for k in range(16):
        x, y = a.x + a.w * (0.06 + 0.88 * k / 15), a.y + a.h * (0.235 + 0.075 * rng.random())
        ops.append(Shape(tuple(bend([(x, y - 9), (x + 5, y + 2), (x, y + 7), (x - 5, y + 2)], True)), True, 1.4, WHITE))
    p = Area(a.x + 8, a.y + a.h * 0.36, a.w - 16, a.h * 0.62)
    edge = [(0.02, 0.5), (0.08, 0.2), (0.27, 0.08), (0.5, 0.02), (0.74, 0.07), (0.93, 0.2), (0.985, 0.5), (0.92, 0.82),
            (0.72, 0.95), (0.48, 0.985), (0.24, 0.94), (0.07, 0.8)]
    ops.append(Shape(tuple(bend([(p.x + p.w * x, p.y + p.h * y) for x, y in edge], True)), True, 2.4, WHITE))
    for x, y in ((0.3, 0.22), (0.38, 0.3), (0.26, 0.34)):
        ops.append(Disc(p.x + p.w * x, p.y + p.h * y, 2.6))
    return ops


def _stops(parts: tuple[str, ...]) -> list[tuple[str, str]]:
    """(icon, label) of each star on the star path: one for each part. A book with only a few parts gets a star for
    every few pages of letters, numbers or words, so a star is never far away."""
    parts = plans.ordered(parts)
    stops: list[tuple[str, str]] = []
    for key in parts:
        part = plans.PARTS[key]
        names = [page_key.partition(":")[2] for page_key in part.pages]
        if len(parts) > 4 or not all(names) or len(names) < 9:
            stops.append((part.icon, part.title))
            continue
        groups = 6 if len(names) > 30 else 3 if len(names) > 20 else 2
        for g in range(groups):
            some = names[len(names) * g // groups:len(names) * (g + 1) // groups]
            stops.append((some[0], f"{some[0]} to {some[-1]}"))
    return stops


def progress(parts: tuple[str, ...]) -> PageFn:
    stops = _stops(parts)

    def draw(w: float, h: float) -> list[Op]:
        ops, a = frame(w, h, "My star path", "Each time you finish a part of the book, color a star!",
                       "Come back to this page after each part. Seeing the path fill up is what keeps children going.", star=False)
        count = len(stops) + 1
        cols = 2 if count < 6 else 3
        rows = math.ceil(count / cols)
        size = min(a.w / cols, a.h / rows)
        spots: list[Point] = []
        for k in range(count):
            r, c = divmod(k, cols)
            c = c if r % 2 == 0 else cols - 1 - c
            spots.append((a.x + a.w * (c + 0.5) / cols, a.y + a.h * (r + 0.46) / rows))
        ops += [Shape(tuple(bend(spots)), False, 26, None, BLACK), Shape(tuple(bend(spots)), False, 22, None, WHITE),
                Shape(tuple(bend(spots)), False, 1.6, None, SOFT, (1.5, 8))]
        r = size * 0.36
        for k, (x, y) in enumerate(spots):
            if k == len(spots) - 1:
                ops.append(Disc(x, y, r * 0.98, WHITE))
                ops += pic("trophy", x - r, y - r, 2 * r, 2 * r, 2.0)
                continue
            icon, label = stops[k]
            ops.append(Shape(tuple(star_points(x, y, r * 1.16, 0.6)), True, 2.4, WHITE))
            inner = r * 0.58
            if lt.can_write(icon) and len(icon) <= 2:
                ops += lt.solid(icon, x, y + inner * 0.62, inner * 1.05, 0.17, align="center")
            else:
                ops += pic(icon, x - inner * 0.8, y - inner * 0.68, inner * 1.6, inner * 1.5, 1.4)
            ops += lt.solid(label, x, y + r * 1.16 + 13, 11, 0.16, align="center", outline=WHITE, edge=5)
        return ops
    return draw


# ------------------------------------------------------------------------------------------ lines

def across(w: float, h: float) -> list[Op]:
    ops, a = frame(w, h, "Across we go", "Help each caterpillar crawl across to its leaf.",
                   "Lines across always go from left to right, the way we read.")
    for row in a.rows(6):
        y = row.y + row.h / 2
        s = min(row.h * 0.8, 74)
        ops += pic("caterpillar", row.x, y - s / 2, s * 1.1, s) + pic("leaf", row.right - s * 0.9, y - s / 2, s * 0.86, s)
        ops += trace([(row.x + s * 1.1 + 16, y), (row.right - s * 0.9 - 14, y)], arrows=2)
    return ops


def raindrops(w: float, h: float) -> list[Op]:
    ops, a = frame(w, h, "Raindrops fall down", "Drip, drop! Start at the cloud and stop at the puddle.",
                   "Lines down always start at the top. Gently remind your child if they start at the bottom.")
    for k, c in enumerate(a.cols(6, 8)):
        up = 0 if k % 2 == 0 else 26
        s = c.w
        ops += pic("cloud", c.x, c.y + up, s, s * 0.8)
        ops += pic("puddle", c.x + 2, c.bottom - s * 0.42 - up, s - 4, s * 0.4)
        ops += trace([(c.cx, c.y + up + s * 0.8 + 14), (c.cx, c.bottom - s * 0.42 - up - 14)], arrows=2)
    return ops


def slides(w: float, h: float) -> list[Op]:
    ops, a = frame(w, h, "Down the slide", "Wheee! Slide down from the top.",
                   "Slanting lines are harder than straight ones. Children need them later for letters such as A, V and x.")
    for c in a.grid(3, 2, 22):
        s = min(c.w, c.h * 1.25)
        x, y, sh = c.x + (c.w - s) / 2, c.y, c.h - 4
        ops += [line(x + 6, y + 14, x + 6, y + sh, 2.4), line(x + 30, y + 14, x + 30, y + sh, 2.4)]
        ops += [line(x + 6, y + 14 + (sh - 14) * k / 6, x + 30, y + 14 + (sh - 14) * k / 6, 1.8) for k in range(1, 6)]
        ops += road([(x + 40, y + 20), (x + s - 20, y + sh - 18)], 36)
    return ops


def kites(w: float, h: float) -> list[Op]:
    ops, a = frame(w, h, "Kites drifting down", "Bring each kite down to its friend.",
                   "This slant goes the other way, from the top right to the bottom left.")
    friends = ("teddy", "rabbit", "monkey", "cat", "dog", "frog")
    for c, who in zip(a.grid(2, 3, 14), friends):
        s = c.w * 0.46
        ops += pic("kite", c.right - s * 0.86, c.y, s * 0.86, s * 1.15) + pic(who, c.x, c.bottom - s - 4, s, s, align="bottom")
        ops += trace([(c.right - s * 0.62, c.y + s * 1.15 + 6), (c.x + s * 0.72, c.bottom - s - 14)])
    return ops


def crosses(w: float, h: float) -> list[Op]:
    ops, a = frame(w, h, "Treasure map", "X marks the treasure! Make the first line, then cross it.",
                   "Both lines of a cross start at the top. Say “one” and “two” with the numbers.")
    m = a.inset(6)
    edge = [(0.0, 0.05), (0.2, 0.0), (0.5, 0.03), (0.8, 0.0), (1.0, 0.04), (0.985, 0.3), (1.0, 0.6), (0.985, 0.96),
            (0.8, 1.0), (0.5, 0.975), (0.2, 1.0), (0.0, 0.96), (0.015, 0.6), (0.0, 0.3)]
    ops.append(Shape(tuple(bend([(m.x + m.w * x, m.y + m.h * y) for x, y in edge], True)), True, 2.4, WHITE))
    cells = m.inset(20).grid(3, 3, 12)
    art = {0: "island", 4: "treasure", 6: "boat"}
    for k, c in enumerate(cells):
        if k in art:
            ops += pic(art[k], c.x + 4, c.y + c.h * 0.1, c.w - 8, c.h * 0.8, 1.8)
            continue
        d = min(c.w, c.h) * 0.33
        x, y = c.cx, c.y + c.h / 2
        ops += trace([(x - d, y - d), (x + d, y + d)], number=1, stop=False, at=0.3)
        ops += trace([(x + d, y - d), (x - d, y + d)], number=2, stop=False, at=0.3)
    return ops


def grass(w: float, h: float) -> list[Op]:
    ops, a = frame(w, h, "Short grass", "Short, short, short! Grow some grass for the rabbit.",
                   "In the last row there are only start dots. That is your child's first try alone.")
    top, rest = a.cut_top(a.h * 0.25)
    ops += (pic("rabbit", a.x + a.w * 0.16, top.y, a.w * 0.24, top.h, align="bottom")
            + pic("flower", a.x + a.w * 0.6, top.y + 8, a.w * 0.2, top.h - 8, align="bottom"))
    ops.append(line(a.x, top.bottom, a.right, top.bottom, 2))
    for k, row in enumerate(rest.rows(3)):
        ground = row.bottom - 6
        tall = row.h * 0.62
        ops.append(line(row.x, ground, row.right, ground, 2))
        for c in row.cols(9):
            ops += trace([(c.cx, ground - tall), (c.cx, ground - 9)], arrows=0, stop=False, dots=k < 2, mark=5)
    return ops


def trees(w: float, h: float) -> list[Op]:
    ops, a = frame(w, h, "Tall, tall trees", "Go slowly, all the way down to the ground.",
                   "Long lines take concentration. It is fine to stop halfway and carry on.")
    ground = a.bottom - 6
    ops.append(line(a.x, ground, a.right, ground, 2.4))
    for k, c in enumerate(a.cols(5, 10)):
        s = c.w * 0.92
        y = a.y + (0 if k % 2 == 0 else a.h * 0.07)
        ops += pic("tree top", c.x + (c.w - s) / 2, y, s, s * 0.92)
        ops += trace([(c.cx, y + s * 0.92 + 12), (c.cx, ground - 10)], arrows=3)
    return ops


def stop_go(w: float, h: float) -> list[Op]:
    ops, a = frame(w, h, "Stop and go", "Start at the dot. Stop at the square. Can you stop right on it?",
                   "The last three rows have no dots to follow. Draw one with your finger first, together.")
    s = 84.0
    for k, row in enumerate(a.rows(6)):
        y = row.y + row.h / 2
        ops += pic("lamp" if k % 3 == 0 else ("car", "bus", "van", "train")[k % 4], row.x, y - row.h * 0.4, s, row.h * 0.8)
        gap = (0.02, 0.14, 0.26)[k % 3] * row.w
        ops += trace([(row.x + s + 22, y), (row.right - 10 - gap, y)], arrows=1, dots=k < 3)
    return ops


def fence(w: float, h: float) -> list[Op]:
    ops, a = frame(w, h, "Build a fence", "Posts go down first. Then rails go across.",
                   "First all the posts, then the rails: down before across is also the order for letters such as E, F and H.")
    top, rest = a.cut_top(a.h * 0.36)
    ops += (pic("sheep", a.x + 6, top.y + 6, a.w * 0.42, top.h - 12, 1.9, "bottom")
            + pic("gate", a.right - a.w * 0.34, top.y + 6, a.w * 0.32, top.h - 12, 1.9, "bottom"))
    f = Area(rest.x + 6, rest.y + 18, rest.w - 12, rest.h - 22)
    ops.append(line(f.x, f.bottom, f.right, f.bottom, 2.2))
    for c in f.cols(6):
        ops += trace([(c.cx, f.y + 6), (c.cx, f.bottom - 10)], arrows=2, stop=False, at=0.42)
    for k in (0.3, 0.68):
        y = f.y + f.h * k
        ops += trace([(f.x + 8, y), (f.right - 8, y)], arrows=3)
    return ops


def ladders(w: float, h: float) -> list[Op]:
    ops, a = frame(w, h, "Climb the ladder", "Make the ladders so they can climb down!",
                   "First the two long sides from top to bottom, then the steps from left to right.")
    for c, who in zip(a.cols(2, 30), ("cat", "monkey")):
        s = c.w * 0.5
        wall = Area(c.x + 4, c.y + s + 2, c.w - 8, c.h - s - 4)
        ops += pic(who, c.x + (c.w - s) / 2, c.y, s, s, 1.9, "bottom")
        ops += [line(wall.x, wall.y, wall.right, wall.y, 2.6), line(wall.x, wall.y, wall.x, wall.bottom, 2.2),
                line(wall.right, wall.y, wall.right, wall.bottom, 2.2), line(wall.x, wall.bottom, wall.right, wall.bottom, 2.2)]
        l, r = c.cx - c.w * 0.21, c.cx + c.w * 0.21
        for x in (l, r):
            ops += trace([(x, wall.y + 14), (x, wall.bottom - 10)], arrows=2, stop=False, at=0.55)
        for k in range(5):
            y = wall.y + wall.h * (0.17 + 0.165 * k)
            ops += trace([(l + 12, y), (r - 12, y)], arrows=1, stop=False, mark=4.5)
    return ops


def garage(w: float, h: float) -> list[Op]:
    ops, a = frame(w, h, "Drive to the garage", "Drive along the road. Turn at each corner!",
                   "Let your child pause at each corner. Stopping and turning is what makes neat squares later.")
    s = a.w * 0.22
    x0, x1, x2, x3 = a.x + 34, a.x + a.w * 0.36, a.x + a.w * 0.66, a.right - 34
    y0, y1, y2, y3 = a.bottom - s * 0.7 - 34, a.y + a.h * 0.3, a.y + a.h * 0.72, a.y + s + 26
    points = [(x0, y0), (x0, y1), (x1, y1), (x1, y2), (x2, y2), (x2, y1 - 40), (x3, y1 - 40), (x3, y3)]
    points[-1] = (x3, a.y + s + 18)
    ops += [Shape(tuple(points), False, 46, None, BLACK), Shape(tuple(points), False, 42, None, WHITE)]
    ops += trace(points, arrows=0, corners=True)
    for p, q in zip(points, points[1:]):
        if math.dist(p, q) > 60:
            x, y, angle = along([p, q], math.dist(p, q) * 0.55)
            ops += [Disc(x, y, 9, WHITE), lt.arrow(x, y, angle, 11)]
    ops += pic("car", a.x, a.bottom - s * 0.7, s * 1.1, s * 0.66, 1.9) + pic("garage", a.right - s, a.y, s, s, 1.9)
    ops += pic("tree", a.x + a.w * 0.42, a.y + a.h * 0.08, a.w * 0.16, a.h * 0.26) + pic("house", a.x + a.w * 0.74, a.bottom - a.h * 0.24,
                                                                                          a.w * 0.22, a.h * 0.22)
    return ops


def line_challenge(w: float, h: float) -> list[Op]:
    ops, a = frame(w, h, "Line challenge", "You learned so many lines! Trace them, then try by yourself.",
                   "If one row feels hard, go back to its page another day. A little and often works best.")
    names = ("fish", "cloud", "slide", "kite", "grass")
    for k, (row, name) in enumerate(zip(a.rows(5), names)):
        s = 70.0
        y, d = row.y + row.h / 2, row.h * 0.33
        ops += pic(name, row.x, y - d, s, 2 * d)
        lane = Area(row.x + s + 18, row.y, row.w - s - 18, row.h)
        if k:
            ops.append(line(row.x, row.y, row.right, row.y, 0.8, FAINT))
        if k == 0:
            for j, yy in enumerate((y - d * 0.55, y + d * 0.55)):
                ops += trace([(lane.x + 6, yy), (lane.right - 12, yy)], dots=j == 0)
            continue
        for j, c in enumerate(lane.cols(8)):
            slant = {1: 0.0, 2: c.w * 0.36, 3: -c.w * 0.36, 4: 0.0}[k]
            tall = d * (0.6 if k == 4 else 1.0)
            ops += trace([(c.cx - slant, y + d - 2 * tall), (c.cx + slant, y + d)], dots=j < 4, stop=k != 4, arrows=0, mark=4.6)
    return ops


# ------------------------------------------------------------------------------------------ curves

def rainbow(w: float, h: float) -> list[Op]:
    ops, a = frame(w, h, "Rainbow curves", "Up, over and down. Paint a rainbow!",
                   "Afterwards, your child can color the bands of the rainbow.")
    top, rest = a.cut_top(a.h * 0.6)
    r = min(top.w / 2 - 24, top.h - 58)
    base = top.y + r + 12
    for k in range(5):
        ops += trace(arc(a.cx, base, r - k * r * 0.17, r - k * r * 0.17, 180, 0, 3), arrows=1, at=0.5)
    s = r * 0.72
    for x in (a.cx - r + r * 0.34, a.cx + r - r * 0.34):
        ops += pic("cloud", x - s * 0.62, base + 10, s * 1.24, s * 0.72, 2.0)
    for c in rest.cols(2, 30):
        r2 = min(c.w / 2 - 12, c.h - 40)
        yy = c.bottom - 16
        for k in range(3):
            ops += trace(arc(c.cx, yy, r2 - k * r2 * 0.28, r2 - k * r2 * 0.28, 180, 0, 4), arrows=1)
    return ops


def smiles(w: float, h: float) -> list[Op]:
    ops, a = frame(w, h, "Happy smiles", "Give every face a big smile!",
                   "The last two faces have only a start dot and a stop square, for a try alone.")
    for k, c in enumerate(a.grid(3, 2, 14)):
        s = min(c.w, c.h)
        x, y = c.cx, c.y + c.h / 2
        ops += pic("face", x - s / 2, y - s / 2, s, s, 2.2)
        ops += trace(arc(x, y - s * 0.02, s * 0.27, s * 0.26, 192, 348, 4), dots=k < 4)
    return ops


def _wave(x0: float, x1: float, y: float, d: float, count: int) -> list[Point]:
    n = count * 24
    return [(x0 + (x1 - x0) * k / n, y - d * math.sin(2 * math.pi * count * k / n)) for k in range(n + 1)]


def waves(w: float, h: float) -> list[Op]:
    ops, a = frame(w, h, "Sail across the sea", "Rock the boat up and down across the waves.",
                   "A slow, smooth line matters more than speed.")
    for k, row in enumerate(a.rows(5)):
        y = row.y + row.h / 2
        s = min(row.h * 0.8, 84)
        ops += pic("boat", row.x, y - s / 2, s * 0.95, s) + pic("island", row.right - s * 0.95, y - s / 2, s * 0.95, s)
        ops += trace(_wave(row.x + s + 12, row.right - s - 12, y, row.h * (0.3 - 0.035 * k), 2 + k // 2 if k < 4 else 4), arrows=2, at=0.62)
    return ops


def zigzags(w: float, h: float) -> list[Op]:
    ops, a = frame(w, h, "Mountain zigzags", "Up the mountain, down the mountain. Make sharp points!",
                   "Pause at each corner before changing direction.")
    top, rest = a.cut_top(a.h * 0.22)
    for k, c in enumerate(top.cols(3, 10)):
        ops += pic("mountain", c.x, c.y, c.w, c.h, 2.0, "bottom")
    for k, row in enumerate(rest.rows(3, 12)):
        s = min(row.h * 0.62, 88)
        base = row.bottom - 10
        ops += pic("goat", row.x, base - s, s, s, align="bottom") + pic("flag", row.right - s * 0.7, base - s, s * 0.66, s, align="bottom")
        peaks = 3 + k
        x0, x1 = row.x + s + 12, row.right - s * 0.7 - 14
        pts = [(x0 + (x1 - x0) * j / (2 * peaks), base - (row.h * 0.7 if j % 2 else 0)) for j in range(2 * peaks + 1)]
        ops += trace(pts, arrows=0, corners=True)
        for j in (0, 1):
            x, y, angle = along(pts[j:j + 2], math.dist(pts[j], pts[j + 1]) * 0.5)
            ops += [Disc(x, y, 7, WHITE), lt.arrow(x, y, angle, 9.5)]
    return ops


def hops(w: float, h: float) -> list[Op]:
    ops, a = frame(w, h, "Frog hops", "Hop, hop, hop! Help the frog jump across the pond.",
                   "Each hop goes up, over and down, like the hump of the letter n.")
    for k, row in enumerate(a.rows(3, 16)):
        count = 3 + k
        base = row.bottom - 34
        s = 74.0
        ops += pic("frog", row.x, base - s + 26, s, s)
        x0 = row.x + s + 18
        step = (row.right - 34 - x0) / count
        for j in range(count + 1):
            ops += pic("lily pad", x0 + j * step - 28, base + 8, 56, 24)
        pts: list[Point] = []
        for j in range(count):
            pts += arc(x0 + (j + 0.5) * step, base - 4, step / 2, min(row.h - 48, step * 0.95), 180, 0, 5)
        ops += trace(pts, arrows=count, at=0.5)
    return ops


def _loops(x0: float, x1: float, y: float, r: float, count: int) -> list[Point]:
    """Joined loops that go up, round to the left and on, like the letter e."""
    n = 40 * count
    out = []
    for k in range(n + 1):
        t = 2 * math.pi * count * k / n
        out.append((x0 + (x1 - x0) * k / n + r * 0.72 * math.sin(t), y - r * (1 - math.cos(t)) / 1.0 + r))
    return out


def loops(w: float, h: float) -> list[Op]:
    ops, a = frame(w, h, "Busy bee loops", "Loop-the-loop! Fly the bee home.",
                   "Each loop goes up, round to the left and down again, without lifting the pencil.")
    for k, row in enumerate(a.rows(3, 14)):
        s = 84.0
        y = row.y + row.h / 2
        ops += pic("bee", row.x, y - s / 2 + 12, s, s) + pic("hive", row.right - s, y - s / 2 + 6, s, s)
        ops += trace(_loops(row.x + s + 14, row.right - s - 14, y, row.h * (0.36 - 0.04 * k), 3 + k), arrows=3 + k, at=0.3)
    return ops


def bubbles(w: float, h: float) -> list[Op]:
    ops, a = frame(w, h, "Bubble circles", "Start at the top and go round to the left. Pop!",
                   "Starting at the top and going round to the left is the way to write many round letters later.")
    ops += pic("bubble wand", a.x + 4, a.bottom - a.h * 0.34, a.w * 0.2, a.h * 0.34, 2.0)
    spots = ((0.2, 0.17, 0.155), (0.56, 0.14, 0.12), (0.86, 0.2, 0.125), (0.4, 0.4, 0.11), (0.7, 0.46, 0.145), (0.15, 0.5, 0.09),
             (0.42, 0.71, 0.125), (0.79, 0.81, 0.155))
    for x, y, r in spots:
        cx, cy, rr = a.x + a.w * x, a.y + a.h * y, a.w * r
        ops += trace(arc(cx, cy, rr, rr, 90, 450, 4), arrows=2, stop=False, at=0.25)
        ops += [Shape(tuple(arc(cx, cy, rr * 0.72, rr * 0.72, 30, 65)), False, 1.2, None, SOFT)]
    return ops


def spirals(w: float, h: float) -> list[Op]:
    ops, a = frame(w, h, "Snail spirals", "Round and round, into the middle. Give each snail a shell!",
                   "This is a hard one. Tracing with a finger first helps a lot.")
    for c in a.grid(2, 2, 18):
        s = min(c.w, c.h)
        x, y = c.x + (c.w - s) / 2, c.y + (c.h - s) / 2
        ops += place(picture("snail body"), x, y + s * 0.24, s, s * 0.74, line=2.0)
        ops += trace(spiral(x + s * 0.62, y + s * 0.5, s * 0.31, 2.4), arrows=2, at=0.3)
    return ops


def bounces(w: float, h: float) -> list[Op]:
    ops, a = frame(w, h, "Bouncing balls", "Boing, boing! Bounce the ball into the basket.",
                   "Tall bounces first, then small quick ones.")
    for k, row in enumerate(a.rows(3, 14)):
        base = row.bottom - 10
        ops.append(line(row.x, base + 4, row.right, base + 4, 1.8))
        ops += pic("ball", row.x + 2, base - 54, 52, 52) + pic("basket", row.right - 78, base - 82, 78, 82, align="bottom")
        count = (2, 4, 6)[k]
        x0, x1 = row.x + 70, row.right - 98
        step = (x1 - x0) / count
        tall = row.h * (0.82, 0.6, 0.38)[k]
        pts: list[Point] = []
        for j in range(count):
            pts += arc(x0 + (j + 0.5) * step, base - 6, step / 2, tall, 180, 0, 5)
        ops += trace(pts, arrows=min(count, 4))
    return ops


def bee_path(w: float, h: float) -> list[Op]:
    ops, a = frame(w, h, "Help the bee", "Follow the path to the flower. Try to stay inside the lines!",
                   "Wobbles are normal. Praise your child for reaching the flower.")
    s = 96.0
    q = a.inset(26)
    pts = bend([(q.x + s * 0.9, q.y + 20), (q.x + q.w * 0.62, q.y + 6), (q.right - 4, q.y + q.h * 0.15), (q.x + q.w * 0.76, q.y + q.h * 0.3),
                (q.x + q.w * 0.3, q.y + q.h * 0.28), (q.x + 8, q.y + q.h * 0.44), (q.x + q.w * 0.3, q.y + q.h * 0.58),
                (q.x + q.w * 0.72, q.y + q.h * 0.52), (q.right - 6, q.y + q.h * 0.66), (q.x + q.w * 0.66, q.y + q.h * 0.8),
                (q.x + q.w * 0.26, q.y + q.h * 0.78), (q.x + q.w * 0.1, q.y + q.h * 0.92), (q.x + q.w * 0.42, q.y + q.h * 0.99),
                (q.right - s * 0.95, q.y + q.h * 0.96)])
    ops += road(pts, 46, arrows=7)
    ops += pic("bee", a.x, a.y - 2, s, s, 1.9) + pic("flower", a.right - s * 0.86, a.bottom - s * 1.2, s * 0.86, s * 1.2, 1.9, "bottom")
    ops += pic("leaf", a.x + a.w * 0.42, a.y + a.h * 0.375, 52, 44) + pic("cloud", a.x + 4, a.y + a.h * 0.17, 74, 50)
    ops += pic("butterfly", a.right - 70, a.y + a.h * 0.36, 62, 56) + pic("ladybird", a.x + 8, a.y + a.h * 0.64, 46, 46)
    return ops


def garden_path(w: float, h: float) -> list[Op]:
    ops, a = frame(w, h, "Walk home", "Walk to the house. Then help the puppy go home!",
                   "Say the turns out loud together: up, round, along.")
    top, low = a.rows(2, 16)
    s = top.h * 0.38
    pts = bend([(top.x + s * 0.55, top.bottom - s - 14), (top.x + s * 0.7, top.y + top.h * 0.3), (top.x + top.w * 0.33, top.y + 34),
                (top.x + top.w * 0.45, top.y + top.h * 0.5), (top.x + top.w * 0.5, top.bottom - 34), (top.x + top.w * 0.68, top.bottom - 32),
                (top.right - s * 0.72, top.y + s + 30)])
    ops += road(pts, 44, arrows=4)
    ops += pic("gate", top.x + 2, top.bottom - s, s, s, 1.9, "bottom") + pic("house", top.right - s * 1.2, top.y, s * 1.2, s * 1.1, 1.9)
    ops += pic("flower", top.right - 60, top.bottom - 84, 52, 80) + pic("tree", top.x + top.w * 0.56, top.y + 6, 78, 96)
    ops.append(line(a.x, low.y - 8, a.right, low.y - 8, 0.9, FAINT))
    s = low.h * 0.36
    y = low.y + low.h * 0.52
    ops += pic("dog", low.x, y - s / 2, s, s, 1.9) + pic("dog house", low.right - s, y - s / 2, s, s, 1.9)
    wave = _wave(low.x + s + 14, low.right - s - 14, y, low.h * 0.2, 2)
    ops += trace(wave, arrows=2)
    total = length(wave)
    for k in range(9):
        x, yy, angle = along(wave, total * (k + 0.75) / 9.5)
        side = 26 if k % 2 else -26
        x, yy = x - math.sin(angle) * side, yy + math.cos(angle) * side
        ops.append(Shape(tuple(arc(x, yy, 6, 5)), True, 1.2, WHITE))
        for t in (-0.7, 0, 0.7):
            ops.append(Shape(tuple(arc(x + 9.5 * math.cos(angle + t), yy + 9.5 * math.sin(angle + t), 2.4, 2.4)), True, 1.1, WHITE))
    return ops


def patterns(w: float, h: float) -> list[Op]:
    ops, a = frame(w, h, "Pattern party", "Finish each pattern. Now make up your very own!",
                   "Any pattern your child invents is a success. Ask them to tell you about it.")
    rows = a.rows(4, 12)
    for k, (row, name) in enumerate(zip(rows, ("fish", "mountain", "bee"))):
        s = 72.0
        y = row.y + row.h / 2
        ops += [box(row, 12, 1.4), *pic(name, row.x + 8, y - s / 2, s, s)]
        x0, x1 = row.x + s + 24, row.x + s + 24 + (row.w - s - 40) * 0.52
        d = row.h * 0.28
        if k == 0:
            pts = _wave(x0, x1, y, d, 2)
        elif k == 1:
            pts = [(x0 + (x1 - x0) * j / 6, y + (-d if j % 2 else d)) for j in range(7)]
        else:
            pts = _loops(x0 + 8, x1, y, d, 3)
        ops += trace(pts, stop=False, arrows=1 if k != 1 else 0, corners=k == 1, at=0.55)
        ops.append(line(x1 + 14, y + d + 8, row.right - 14, y + d + 8, 0.9, FAINT, (2, 5)))
    ops.append(box(rows[3], 12, 2.0))
    ops += lt.solid("My own pattern!", rows[3].x + 14, rows[3].y + 24, 12, 0.15)
    return ops


# ------------------------------------------------------------------------------------------ shapes

def _polygon(points: list[Point], number: bool = True, small: bool = False) -> list[Op]:
    """A closed shape with straight sides: dots on every corner, a start dot and an arrow on every side."""
    ops = trace([*points, points[0]], arrows=0, corners=True, stop=False, mark=5.5 if small else 6.5)
    for a, b in zip(points, [*points[1:], points[0]]):
        d = math.dist(a, b)
        if d > 46:
            x, y, angle = along([a, b], d * 0.52)
            ops += [Disc(x, y, 8, WHITE), lt.arrow(x, y, angle, 9.5)]
    return ops


def _round(points: list[Point], arrows: int = 2) -> list[Op]:
    return trace(points, arrows=arrows, stop=False, at=0.28 if arrows == 2 else 0.5)


def _shape_page(title: str, say: str, tip: str, art: tuple[str, ...], make: Callable[[float, float, float], list[Op]], sizes=(1.0, 0.8, 0.62),
                turns: int = 2) -> PageFn:
    def draw(w: float, h: float) -> list[Op]:
        ops, a = frame(w, h, title, say, tip)
        top, rest = a.cut_top(a.h * 0.2)
        for c, name in zip(top.cols(len(art), 16), art):
            ops += pic(name, c.x, c.y, c.w, c.h - 8, 1.8)
        mid, low = rest.cut_top(rest.h * 0.72)
        for row, size in zip(mid.rows(2), (sizes[0], sizes[-1])):
            count = 3
            for k, c in enumerate(row.cols(count)):
                r = min(c.w, c.h) * 0.43 * (size if row.y == mid.y else size) * (1 - 0.06 * k)
                ops += make(c.cx, c.y + c.h / 2, r)
        for c in low.inset(4).cols(turns, 18):
            ops.append(box(c, 12, 1.6, (6, 5), DOTS))
            ops += lt.solid("My turn", c.x + 12, c.y + 20, 10, 0.15)
        return ops
    return draw


def _square(cx: float, cy: float, r: float) -> list[Op]:
    s = r * 0.92
    return _polygon([(cx - s, cy - s), (cx - s, cy + s), (cx + s, cy + s), (cx + s, cy - s)])


def _triangle(cx: float, cy: float, r: float) -> list[Op]:
    return _polygon([(cx, cy - r), (cx - r * 1.05, cy + r * 0.86), (cx + r * 1.05, cy + r * 0.86)])


circles = _shape_page("Circles", "Start at the top. Go round and come back home!",
                      "Going round to the left is the same movement as in the letters o, c, a, d and g.",
                      ("orange", "yo-yo", "ball"), lambda x, y, r: _round(arc(x, y, r, r, 90, 450, 4)))
squares = _shape_page("Squares", "Four sides, all the same. Stop at every corner.",
                      "Children often round off the corners at first. Encourage a tiny pause at each one.",
                      ("quilt", "present", "robot"), _square)
triangles = _shape_page("Triangles", "Three sides and three points. Down, across, up!",
                        "Start at the top point and slide down to the left.", ("boat", "house", "ice cream"), _triangle)


def rectangles(w: float, h: float) -> list[Op]:
    ops, a = frame(w, h, "Rectangles", "Two long sides and two short sides. Like a door!",
                   "The sides are in the same order as the square: down, across, up, back.")
    top, rest = a.cut_top(a.h * 0.2)
    for c, name in zip(top.cols(3, 16), ("bus", "train", "bed")):
        ops += pic(name, c.x, c.y, c.w, c.h - 8, 1.8)
    tall, more = rest.cut_top(rest.h * 0.42)
    for c in tall.cols(4):
        x, y, rx, ry = c.cx, c.y + c.h / 2, c.w * 0.27, c.h * 0.44
        ops += _polygon([(x - rx, y - ry), (x - rx, y + ry), (x + rx, y + ry), (x + rx, y - ry)])
    wide, low = more.cut_top(more.h * 0.46)
    for c in wide.cols(2):
        x, y, rx, ry = c.cx, c.y + c.h / 2 + 2, c.w * 0.43, c.h * 0.36
        ops += _polygon([(x - rx, y - ry), (x - rx, y + ry), (x + rx, y + ry), (x + rx, y - ry)])
    for c in low.inset(4).cols(2, 18):
        ops.append(box(c, 12, 1.6, (6, 5), DOTS))
        ops += lt.solid("My turn", c.x + 12, c.y + 20, 10, 0.15)
    return ops


def ovals(w: float, h: float) -> list[Op]:
    ops, a = frame(w, h, "Ovals and diamonds", "An oval is a stretched circle. A diamond is a kite shape!",
                   "The oval goes round to the left, like the circle. The diamond starts at its top point.")
    top, low = a.rows(2, 10)
    for k, c in enumerate(top.cols(4, 6)):
        r = c.w * 0.4
        ops += _round(arc(c.cx, top.y + top.h * 0.43, r, min(r * 1.45, top.h * 0.4), 90, 450, 4))
    ops += pic("empty nest", a.cx - 74, top.bottom - 66, 148, 64)
    for k, c in enumerate(low.cols(4, 6)):
        rx, ry, y = c.w * 0.42, min(c.w * 0.62, low.h * 0.36), low.y + low.h * 0.4
        ops += _polygon([(c.cx, y - ry), (c.cx - rx, y), (c.cx, y + ry), (c.cx + rx, y)])
        x = c.cx
        tail = bend([(x, y + ry + 8), (x + 9, y + ry + 24), (x - 6, y + ry + 40), (x + 6, min(y + ry + 58, low.bottom - 2))])
        ops.append(Shape(tuple(tail), False, 1.5))
    return ops


def stars(w: float, h: float) -> list[Op]:
    ops, a = frame(w, h, "Stars and hearts", "Twinkle, twinkle! Then make a heart for someone you love.",
                   "The star is the hardest shape in this book. Tracing it is enough for now.")
    top, low = a.rows(2, 12)
    r = min(a.w / 4 - 8, top.h / 2 - 4)
    for c in top.cols(2, 12):
        cy = c.y + c.h / 2 + r * 0.06
        five = [(c.cx + r * math.sin(4 * math.pi * k / 5), cy - r * math.cos(4 * math.pi * k / 5)) for k in range(5)]
        ops += trace([*five, five[0]], arrows=0, corners=True, stop=False, mark=6.5)
        for p, q in zip(five, [*five[1:], five[0]]):  # one line: down, up, across, down and back
            x, y, angle = along([p, q], math.dist(p, q) * 0.24)
            ops += [Disc(x, y, 8, WHITE), lt.arrow(x, y, angle, 9.5)]
    for c in low.cols(2, 12):
        rr = min(c.w * 0.42, low.h * 0.43)
        pts = heart_points(c.cx, c.y + c.h * 0.44, rr)
        half = len(pts) // 2
        ops += trace(pts[:half + 1], number=1, stop=False, arrows=1)
        ops += trace(pts[::-1][:half + 1], start=False, stop=False, arrows=1)
        x, y, _ = along(pts[::-1], 21)
        ops += lt.start_dot(x, y, 7, 2)
    return ops


def shape_match(w: float, h: float) -> list[Op]:
    ops, a = frame(w, h, "Match the shapes", "Find the twin! Draw a line to join each pair.",
                   "Ask your child to name each shape while joining it.")
    rr = min(a.h / 10.6, a.w * 0.15)

    def draw(name: str, x: float, y: float) -> Shape:
        points = {"circle": lambda: arc(x, y, rr, rr), "square": lambda: [(x - rr * 0.9, y - rr * 0.9), (x + rr * 0.9, y - rr * 0.9), (x + rr * 0.9, y + rr * 0.9), (x - rr * 0.9, y + rr * 0.9)],
                  "triangle": lambda: [(x, y - rr), (x + rr * 1.05, y + rr * 0.85), (x - rr * 1.05, y + rr * 0.85)],
                  "rectangle": lambda: [(x - rr * 1.25, y - rr * 0.65), (x + rr * 1.25, y - rr * 0.65), (x + rr * 1.25, y + rr * 0.65), (x - rr * 1.25, y + rr * 0.65)],
                  "heart": lambda: heart_points(x, y - 2, rr)}[name]()
        return Shape(tuple(points), True, 2.8, WHITE)

    left, right = ("circle", "square", "triangle", "rectangle", "heart"), ("triangle", "heart", "circle", "square", "rectangle")
    for row, l, r in zip(a.rows(5), left, right):
        y = row.y + row.h / 2
        ops += [draw(l, a.x + rr * 1.4 + 6, y), draw(r, a.right - rr * 1.4 - 6, y), Disc(a.x + rr * 3.1 + 6, y, 5.5), Disc(a.right - rr * 3.1 - 6, y, 5.5)]
    return ops


def shape_house(w: float, h: float) -> list[Op]:
    ops, a = frame(w, h, "Draw with shapes", "Shapes can make pictures! Trace the house, then make your own.",
                   "Ask which shapes are in the house: a square, a triangle, rectangles.")
    top, low = a.rows(2, 12)
    s = min(top.h * 0.56, a.w * 0.36)
    x, y = a.cx, top.bottom - s / 2 - 4
    ops += _polygon([(x - s * 0.62, y - s / 2), (x - s * 0.62, y + s / 2), (x + s * 0.62, y + s / 2), (x + s * 0.62, y - s / 2)])
    ops += _polygon([(x, top.y + 10), (x - s * 0.8, y - s / 2 - 12), (x + s * 0.8, y - s / 2 - 12)])
    ops += _polygon([(x - s * 0.15, y - s * 0.02), (x - s * 0.15, y + s / 2 - 13), (x + s * 0.17, y + s / 2 - 13), (x + s * 0.17, y - s * 0.02)], small=True)
    for dx in (-0.4, 0.4):
        d = s * 0.12
        ops += _polygon([(x + s * dx - d, y - s * 0.28), (x + s * dx - d, y - s * 0.28 + 2 * d), (x + s * dx + d, y - s * 0.28 + 2 * d), (x + s * dx + d, y - s * 0.28)], small=True)
    ops += pic("sun", a.x + 4, top.y + 4, 92, 92, 1.9) + pic("tree", a.right - 96, top.bottom - 150, 92, 146, 1.9, "bottom")
    ops.append(box(low, 14, 2.0))
    ops += lt.solid("My shape picture", low.x + 14, low.y + 25, 13, 0.15)
    ops += pic("robot", low.right - 52, low.y + 8, 44, 48, 1.3) + pic("rocket", low.right - 98, low.y + 8, 42, 48, 1.3)
    return ops


# ------------------------------------------------------------------------------------------ letters

def _steps(strokes: tuple[str, ...], x: float, y: float, width: float) -> tuple[list[Op], float]:
    ops: list[Op] = []
    for n, what in enumerate(strokes, 1):
        rows = lines_of(what, width - 20, 10.5)
        if len(strokes) > 1:
            ops += lt.start_dot(x + 6, y - 3.6, 6, n)
        for row in rows:
            ops.append(Word(x + (18 if len(strokes) > 1 else 0), y, row, 10.5))
            y += 14
        y += 3
    return ops, y


def picture_word(word: str, letter: str, cx: float, y: float, width: float, size: float) -> list[Op]:
    """The word under a picture, its letter in heavy type and the rest in light type."""
    size = min(size, size * width / lt.text_width(word, size))
    x = cx - lt.text_width(word, size) / 2
    ops: list[Op] = []
    done = False
    for k, char in enumerate(word):
        heavy = not done and char.lower() == letter.lower()
        done = done or heavy
        ops += lt.solid(char, x, y, size, 0.2 if heavy else 0.085, fill=BLACK)
        x += lt._advance(char, word[k + 1] if k + 1 < len(word) else " ") * size
    return ops


def letter_page(char: str, small: bool) -> PageFn:
    word, art, strokes, say = (plans.SMALL_WORDS if small else plans.CAPITAL_WORDS)[char]

    def draw(w: float, h: float) -> list[Op]:
        line_ = say if char == "x" and small else f"{say} {char} is for {word}."
        tip = ("Circle the letter in the word under the picture." if small else "Trace the big letter with a finger first, following the "
               "numbers.")
        if small and char in "bd":
            tip = "b and d are easily mixed up. The d starts with its round part, like c."
        ops, a = frame(w, h, f"{char} is for {word}" if not (small and char == "x") else "x is in fox", line_, tip)
        top, rows = a.cut_top(a.h * 0.42)
        left = Area(top.x, top.y, top.w * 0.5, top.h)
        # Only the lines this letter needs, so the big letter is as big as the space allows.
        up = 1.0 if not small or char in "bdfhkltij" else 0.5
        down = 0.5 if small and char in "gjpqy" else 0.0
        g = lt.GLYPHS[char]
        steps_h = _steps(strokes, 0, 0, left.w - 8)[1]
        weight = 0.15 if not small else 0.11 if up + down <= 1 else 0.13
        tall = min((left.h - steps_h - 22) / (up + down + weight), (left.w - 34) / max(g.width + weight, 0.3), 300.0)
        spare = left.h - steps_h - 22 - tall * (up + down + weight)
        base = left.y + 2 + spare / 2 + tall * (up + weight / 2)
        ops += guides(left.x, left.w - 8, base, tall, tail=down > 0, shade=small, top=up == 1.0)
        ops += lt.model(char, left.x + (left.w - 8 - g.width * tall) / 2, base, tall, weight=weight)
        ops += _steps(strokes, left.x + 2, base + tall * (down + weight / 2) + 18, left.w - 8)[0]
        right = Area(left.right + 10, top.y, top.right - left.right - 10, top.h - 6)
        ops += pic(art, right.x, right.y + 4, right.w, right.h - 62, 2.2)
        ops += picture_word(word, char, right.cx, right.bottom - 20, right.w, 26)
        # Three rows to write.
        labels = ("Trace", "Fewer dots", "My turn")
        deep = 1.5 if small and char in "gjpqy" else 1.08
        gap = 19.0
        size = min((rows.h - 3 * gap) / 3 / deep, 86.0)
        need = 5 * max(lt.text_width(char, size), size * 0.2) + 5 * size * 0.18
        count = 5
        if need > w:
            size *= w / need
        block = 3 * size * deep + 3 * gap
        y = rows.y + (rows.h - block) / 2
        for k, (label, mode) in enumerate(zip(labels, ("dotted", "fading", "start"))):
            base = y + gap + size
            ops.append(Word(0, base - size - 7, label, 8, "bold", fill=DOTS))
            ops += guides(0, w, base, size, tail=small and char in "gjpqy", shade=small)
            ops += letter_row(char, 0, w, base, size, count, mode)
            y += gap + size * deep
        return ops
    return draw


# ------------------------------------------------------------------------------------------ numbers

_COUNT_ROWS = {0: (1,), 1: (1,), 2: (2,), 3: (3,), 4: (2, 2), 5: (3, 2), 6: (3, 3), 7: (4, 3), 8: (4, 4), 9: (3, 3, 3), 10: (5, 5)}


def number_page(n: int) -> PageFn:
    name, art, strokes, say = plans.NUMBER_WORDS[n]

    def draw(w: float, h: float) -> list[Op]:
        ops, a = frame(w, h, f"{n} {name}", say, "Count out loud together and touch each picture once.")
        top, rows = a.cut_top(a.h * 0.44)
        left = Area(top.x, top.y, top.w * 0.42, top.h)
        steps_h = _steps(strokes, 0, 0, left.w - 6)[1]
        text = str(n)
        tall = min((left.h - steps_h - 22) / 1.15, 230.0)
        width = lt.text_width(text, tall)
        if width > left.w - 44:
            tall *= (left.w - 44) / width
        base = left.y + 2 + (left.h - steps_h - 22 - tall * 1.15) / 2 + tall * 1.075
        ops += guides(left.x, left.w - 8, base, tall, tail=False)
        x = left.x + (left.w - 8 - lt.text_width(text, tall)) / 2
        for char in text:
            ops += lt.model(char, x, base, tall)
            x += lt._advance(char, "0") * tall
        ops += _steps(strokes, left.x + 2, base + tall * 0.075 + 18, left.w - 8)[0]
        right = Area(left.right + 6, top.y + 2, top.right - left.right - 6, top.h - 12)
        ops.append(box(right, 14, 1.8))
        layout = _COUNT_ROWS[n]
        for row, count in zip(right.inset(10).rows(len(layout), 8), layout):
            cell = row.w / max(max(layout), 1)
            pad = (row.w - cell * count) / 2
            for k in range(count):
                ops += pic(art, row.x + pad + cell * k + 3, row.y, cell - 6, row.h, 1.7)
        # Rows to write, then ten circles to color.
        circles_h = 56.0
        write = Area(rows.x, rows.y, rows.w, rows.h - circles_h)
        gap = 20.0
        size = min((write.h - 3 * gap) / 3 / 1.06, 80.0)
        count = 5 if n < 10 else 4
        y = write.y + (write.h - 3 * size * 1.06 - 3 * gap) / 2
        for label, mode in (("Trace", "dotted"), ("Fewer dots", "fading"), ("My turn", "start")):
            base = y + gap + size
            ops.append(Word(0, base - size - 7, label, 8, "bold", fill=DOTS))
            ops += guides(0, w, base, size, tail=False)
            ops += letter_row(text, 0, w, base, size, count, mode)
            y += gap + size * 1.06
        what = (f"Color {n} circle{'' if n == 1 else 's'}." if n else "Color no circles. Zero!") if n < 10 else "Color all 10 circles."
        ops.append(Word(0, write.bottom + 12, what, 10.5, "bold"))
        r = min(15.0, w / 26)
        for k in range(10):
            ops.append(Shape(tuple(arc(w * (k + 0.5) / 10, write.bottom + 18 + r + 2, r, r)), True, 1.8, WHITE))
        return ops
    return draw


def teen_page(n: int) -> PageFn:
    name = plans.TEEN_NAMES[n]

    def draw(w: float, h: float) -> list[Op]:
        ones = n - 10
        say = f"Ten and {plans.NUMBER_WORDS[ones][0]} more make {name}." if n < 20 else "Ten and ten more make twenty. You did it!"
        ops, a = frame(w, h, f"{n} {name}", say, "Fill the first box of ten together, then count on from ten.")
        top, rows = a.cut_top(a.h * 0.44)
        left = Area(top.x, top.y, top.w * 0.46, top.h)
        text = str(n)
        tall = min(left.h - 40, 200.0)
        if (width := lt.text_width(text, tall)) > left.w - 60:
            tall *= (left.w - 60) / width
        base = left.y + (left.h + tall) / 2 - 8
        ops += guides(left.x, left.w - 8, base, tall, tail=False)
        x = left.x + (left.w - 8 - lt.text_width(text, tall)) / 2
        for char in text:
            ops += lt.model(char, x, base, tall)
            x += lt._advance(char, "0") * tall
        right = Area(left.right + 8, top.y + 4, top.right - left.right - 8, top.h - 14)
        art = plans.NUMBER_WORDS[(n - 11) % 9 + 1][1]
        ops.append(Word(right.x, right.y + 9, f"Count and color {n}.", 10.5, "bold"))
        frames = Area(right.x, right.y + 18, right.w, right.h - 18).rows(2, 12)
        for f, (ten, filled) in enumerate(zip(frames, (10, ones))):
            cell = min(ten.w / 5, ten.h / 2)
            ox, oy = ten.x + (ten.w - cell * 5) / 2, ten.y + (ten.h - cell * 2) / 2
            for k in range(10):
                r, c = divmod(k, 5)
                x, y = ox + c * cell, oy + r * cell
                ops.append(Shape(((x, y), (x + cell, y), (x + cell, y + cell), (x, y + cell)), True, 1.5, WHITE))
                if k < filled:
                    ops += pic(art, x + 4, y + 4, cell - 8, cell - 8, 1.2)
        gap = 20.0
        size = min((rows.h - 4 * gap) / 4 / 1.06, 72.0)
        y = rows.y + (rows.h - 4 * size * 1.06 - 4 * gap) / 2
        for label, mode in (("Trace", "dotted"), ("Trace", "dotted"), ("Fewer dots", "fading"), ("My turn", "start")):
            base = y + gap + size
            ops.append(Word(0, base - size - 7, label, 8, "bold", fill=DOTS))
            ops += guides(0, w, base, size, tail=False)
            ops += letter_row(text, 0, w, base, size, 4, mode)
            y += gap + size * 1.06
        return ops
    return draw


# ------------------------------------------------------------------------------------------ matching and words

def letter_pairs(w: float, h: float) -> list[Op]:
    ops, a = frame(w, h, "Letter friends", "Every big letter has a little letter friend. Let's find them!",
                   "If your child gets stuck, turn back to that letter's page and compare.")
    top, low = a.cut_top(a.h * 0.62)
    ops.append(Word(0, top.y + 8, "Draw a line from each big letter to its small letter.", 10.5, "bold"))
    grid = Area(top.x, top.y + 20, top.w, top.h - 30)
    size = grid.h / 8 * 0.58
    for row, big, little in zip(grid.rows(8), "ABDGMRST", "samtdrbg"):
        base = row.y + row.h * 0.72
        ops += lt.solid(big, a.x + a.w * 0.18, base, size, 0.14, align="center")
        ops += lt.solid(little, a.x + a.w * 0.82, base - (size * 0.25 if little == "g" else 0), size, 0.14, align="center")
        ops += [Disc(a.x + a.w * 0.3, base - size * 0.45, 4.6), Disc(a.x + a.w * 0.7, base - size * 0.45, 4.6)]
    ops.append(line(a.x, low.y, a.right, low.y, 0.9, FAINT))
    ops.append(Word(0, low.y + 20, "Circle the small letter that matches the big one.", 10.5, "bold"))
    for c, (big, choice) in zip(Area(low.x, low.y + 32, low.w, low.h - 36).grid(2, 2, 44), (("E", "ceo"), ("H", "nhk"), ("N", "nmu"), ("Q", "pgq"))):
        s = min(c.h * 0.46, 38.0)
        base = c.y + c.h * 0.72
        ops.append(box(Area(c.x, base - s * 1.32, s * 1.5, s * 1.66), 8, 1.6))
        ops += lt.solid(big, c.x + s * 0.75, base, s, 0.14, align="center")
        for k, letter in enumerate(choice):
            ops += lt.solid(letter, c.x + s * 1.5 + (c.w - s * 1.5) * (k + 0.6) / 3, base, s, 0.12, align="center")
    return ops


def missing_letters(w: float, h: float) -> list[Op]:
    ops, a = frame(w, h, "Letter trains", "Chug along the train. Which letter is missing?",
                   "Say the letters out loud, then write the missing one on the lines.")
    for row, letters in zip(a.rows(6), ("AB_D", "EF_H", "KL_N", "ab_d", "mn_p", "wx_z")):
        base = row.bottom - 20
        ops += pic("train", row.x, base - row.h * 0.72, row.h * 0.84, row.h * 0.78, 1.7, "bottom")
        x0 = row.x + row.h * 0.84 + 6
        cw = (row.right - x0) / 4
        for k, char in enumerate(letters):
            x, y, ch = x0 + k * cw + 6, base - row.h * 0.66, row.h * 0.58
            ops.append(Shape(tuple(round_rect(x, y, cw - 12, ch, 6)), True, 1.8, WHITE))
            ops.append(line(x - 12, y + ch - 10, x, y + ch - 10, 2.2))
            for dx in (0.26, 0.74):
                ops.append(Shape(tuple(arc(x + (cw - 12) * dx, y + ch + 5, 7.5, 7.5)), True, 1.6, WHITE))
            s = ch * 0.5
            if char == "_":
                ops += guides(x + 8, cw - 28, y + ch * 0.68, s, tail=letters[0].islower())
            else:
                ops += lt.solid(char, x + (cw - 12) / 2, y + ch * 0.68, s, 0.14, align="center")
    return ops


def trace_words(w: float, h: float) -> list[Op]:
    ops, a = frame(w, h, "Trace the words", "Trace each letter from left to right. Then the next word.",
                   "Say each sound as your child writes the letter: c, a, t. Leave a finger space between the words.")
    for word, row in zip(("cat", "dog", "sun", "hat"), a.rows(4)):
        s = min(row.h * 0.86, 104.0)
        ops += pic(word, row.x, row.y + (row.h - s) / 2, s, s, 1.8)
        x = row.x + s + 14
        size = min(row.h * 0.54, 68.0)
        base = row.y + row.h * 0.66
        ops += guides(x, row.right - x, base, size)
        ops += letter_row(word, x, row.right - x, base, size, 2, "dotted")
    return ops


def copy_words(w: float, h: float) -> list[Op]:
    ops, a = frame(w, h, "Copy the words", "You are writing real words now!",
                   "The first letter has a start dot. The rest is all your child's own work.")
    top, low = a.cut_top(a.h * 0.62)
    for word, row in zip(("cat", "dog", "sun", "hat"), top.rows(4)):
        size = min(row.h * 0.5, 58.0)
        base = row.y + row.h * 0.64
        ops += lt.solid(word, row.x + 4, base, size * 0.86, 0.12)
        x = row.x + row.w * 0.3
        ops += guides(x, row.right - x, base, size)
        for half in (0, 1):
            strokes = lt.pen(word[0], x + 16 + half * (row.right - x) / 2, base, size)[0][1]
            ops += lt.start_dot(*strokes[0][0][0], 3.4)
    ops.append(line(a.x, low.y + 4, a.right, low.y + 4, 0.9, FAINT))
    ops.append(Word(0, low.y + 24, "Draw a line from each word to its picture.", 10.5, "bold"))
    b = Area(low.x, low.y + 32, low.w, low.h - 34)
    for c, word, art in zip(b.cols(4), ("cat", "dog", "sun", "hat"), ("sun", "hat", "dog", "cat")):
        ops += lt.solid(word, c.cx, b.y + 22, 19, 0.14, align="center")
        ops += [Disc(c.cx, b.y + 38, 4.2), Disc(c.cx, b.bottom - b.h * 0.4 - 8, 4.2)]
        s = min(b.h * 0.4, c.w - 14)
        ops += pic(art, c.cx - s / 2, b.bottom - s, s, s, 1.6)
    return ops


def word_page(word: str) -> PageFn:
    art = dict(plans.WORD_LIST)[word]

    def draw(w: float, h: float) -> list[Op]:
        sounds = "Say the word. Then trace it and say it again."
        ops, a = frame(w, h, word, sounds, "Say each sound as your child writes the letter, then say the whole word.")
        top, rest = a.cut_top(a.h * 0.32)
        ops += pic(art, top.x + 6, top.y + 4, top.w * 0.44, top.h - 14, 2.2)
        right = Area(top.x + top.w * 0.48, top.y, top.w * 0.52, top.h)
        size = min(96.0, right.h * 0.5)
        size = min(size, size * (right.w - 12) / lt.text_width(word, size))
        base = right.y + right.h * 0.62
        ops += guides(right.x, right.w, base, size)
        ops += lt.solid(word, right.cx, base, size, 0.12, align="center")
        write, hunt = rest.cut_top(rest.h - 78)
        gap = 19.0
        size = min((write.h - 3 * gap) / 3 / 1.5, 74.0)
        size = min(size, size * (w - 40) / (2 * lt.text_width(word, size)))
        y = write.y + max(0.0, (write.h - 3 * size * 1.5 - 3 * gap) / 2)
        count = 3 if 3 * (lt.text_width(word, size) + size * 0.5) <= w else 2
        for label, mode in (("Trace", "dotted"), ("Fewer dots", "fading"), ("My turn", "start")):
            base = y + gap + size
            ops.append(Word(0, base - size - 7, label, 8, "bold", fill=DOTS))
            ops += guides(0, w, base, size, shade=True)
            ops += letter_row(word, 0, w, base, size, count, mode)
            y += gap + size * 1.5
        ops.append(line(0, hunt.y + 2, w, hunt.y + 2, 0.9, FAINT))
        ops.append(Word(0, hunt.y + 20, f"Word hunt: circle every “{word}”.", 10.5, "bold"))
        row = _hunt(word)
        s = min(20.0, 20.0 * (w - 60) / (sum(lt.text_width(v, 20.0) for v in row) + 1))
        spare = (w - sum(lt.text_width(v, s) for v in row)) / len(row)
        x = spare / 2
        for v in row:
            ops += lt.solid(v, x, hunt.y + 54, s, 0.13)
            x += lt.text_width(v, s) + spare
        return ops
    return draw


def _hunt(word: str) -> list[str]:
    """Five words of about the same length: this one twice or three times among others, the same in every printing."""
    rng = random.Random(f"hunt:{word}")
    others = [v for v, _ in plans.WORD_LIST if v != word and abs(len(v) - len(word)) <= 1]
    alike = [v for v in others if v[0] == word[0] or v[-1] == word[-1]] or others
    row = [word, word, rng.choice(alike), *rng.sample(others, 3)]
    row = [word, word, *list(dict.fromkeys(row[2:]))[:3]]
    rng.shuffle(row)
    return row


def my_favorite(w: float, h: float) -> list[Op]:
    ops, a = frame(w, h, "My favorite thing", "Draw your favorite animal or toy. What is it called?",
                   "Any try counts, even one letter. If your child asks, write the word on scrap paper for them to copy.")
    top, low = a.cut_top(a.h * 0.5)
    b = Area(top.x, top.y + 2, top.w, top.h - 12)
    ops.append(box(b, 14, 2.0))
    ops += lt.solid("My picture", b.x + 14, b.y + 25, 13, 0.15)
    for k, name in enumerate(("teddy", "cat", "ball")):
        ops += pic(name, b.right - 46 - 46 * k, b.y + 8, 40, 40, 1.2)
    size = min((low.h - 24) / 3 / 1.62, 62.0)
    y = low.y + 8
    for k in range(3):
        base = y + size
        ops += guides(0, w, base, size)
        if k == 0:
            text = "I like my"
            s = size
            strokes = [s2 for _, found in lt.pen(text, 6, base, s) for s2 in found]
            ops += lt.dotted(strokes, max(4.6, s * 0.082), max(1.25, s * 0.021), gray=DOTS)
        y += size * 1.62
    return ops


def certificate(w: float, h: float) -> list[Op]:
    ops: list[Op] = []
    outer, inner = Area(4, 4, w - 8, h - 8), Area(52, 52, w - 104, h - 104)
    ops += [box(outer, 18, 2.6), box(inner, 14, 1.8)]
    marks = ("star", "heart", "pencil")
    across_n, down_n = 9, 12
    spots = [(outer.x + 24 + (outer.w - 48) * k / (across_n - 1), y) for y in (outer.y + 24, outer.bottom - 24) for k in range(across_n)]
    spots += [(x, outer.y + 24 + (outer.h - 48) * k / (down_n - 1)) for x in (outer.x + 24, outer.right - 24) for k in range(1, down_n - 1)]
    for k, (x, y) in enumerate(spots):
        kind = marks[k % 2]
        points = star_points(x, y + 1, 15, 0.5) if kind == "star" else heart_points(x, y, 12)
        ops.append(Shape(tuple(points), True, 1.6, WHITE))
    c = inner
    ops += lt.solid("Hooray!", c.cx, c.y + 70, 46, 0.17, align="center")
    size = min(c.h * 0.32, 200.0)
    ops += pic("pencil cheering", c.cx - size, c.y + 92, size, size, 2.0) + pic("trophy", c.cx + size * 0.06, c.y + 98, size * 0.86, size * 0.92, 2.0)
    y = c.y + 92 + size + 50
    ops += lt.solid("This certificate is for", c.cx, y, 17, 0.14, align="center")
    y += 66
    ops.append(line(c.x + 34, y, c.right - 34, y, 1.6))
    y += 40
    for row in ("for tracing, writing", "and never giving up."):
        ops += lt.solid(row, c.cx, y, 15, 0.14, align="center")
        y += 28
    y = c.bottom - 44
    half = (c.w - 90) / 2
    for x, word in ((c.x + 30, "Date"), (c.x + 60 + half, "Signed")):
        ops.append(line(x, y, x + half, y, 1.2))
        ops.append(Word(x, y + 14, word, 10, fill=DOTS))
    return ops


def grown_ups(parts: tuple[str, ...]) -> PageFn:
    skills = ["Holds the pencil comfortably", "Starts at the dot and follows the arrows"]
    rows = {plans.LINES: "Draws straight lines down, across and slanting", plans.CURVES: "Draws curves, waves and loops",
            plans.SHAPES: "Traces and draws simple shapes", plans.CAPITALS: "Writes the capital letters",
            plans.SMALL: "Writes the small letters", plans.NUMBERS: "Writes the numbers 0 to 10",
            plans.TEENS: "Writes the numbers 11 to 20", plans.MATCHING: "Matches big and small letters",
            plans.WORDS: "Copies short words", plans.WORD_PAGES: "Copies short words", plans.WRITING: "Tries to write alone"}
    skills += [rows[p] for p in plans.ordered(parts)]

    def draw(w: float, h: float) -> list[Op]:
        ops, a = frame(w, h, "For grown-ups", star=False)
        more, y = text_block("Tick what you have seen your child do. This is a snapshot, not a test, and every child grows at "
                             "their own pace.", 1, 58, w - 4, 11)
        ops += more
        y += 14
        col = 74.0
        names = ("Just starting", "Growing", "Confident")
        for k, name in enumerate(names):
            ops.append(Word(w - col * (3 - k) + col / 2, y, name, 9.5, "bold", "center"))
        y += 8
        step = min(34.0, (h * 0.52) / len(skills))
        for skill in skills:
            ops.append(line(0, y, w, y, 0.8, SOFT))
            ops.append(Word(2, y + step * 0.62, skill, 10.5))
            for k in range(3):
                x = w - col * (3 - k) + col / 2
                ops.append(Shape(tuple(round_rect(x - 7, y + step / 2 - 7, 14, 14, 3)), True, 1.3, WHITE))
            y += step
        ops.append(line(0, y, w, y, 0.8, SOFT))
        y += 34
        asks = ("What my child enjoyed most", "Things to practice again", "Our next step")
        space = (h - 40 - y) / len(asks)
        for ask in asks:
            ops.append(Word(1, y, ask, 11, "bold"))
            for k in (1, 2):
                ops.append(line(0, y + space * 0.33 * k + 4, w, y + space * 0.33 * k + 4, 0.8, SOFT))
            y += space
        more, _ = text_block("Good next steps: write the names of family members, label drawings, or go back to favorite pages.",
                             1, h - 16, w - 4, 9, fill=DOTS)
        return ops + more
    return draw


# ------------------------------------------------------------------------------------------ page keys

_PLAIN: dict[str, PageFn] = {
    fn.__name__: fn for fn in (across, raindrops, slides, kites, crosses, grass, trees, stop_go, fence, ladders, garage, line_challenge,
                               rainbow, smiles, waves, zigzags, hops, loops, bubbles, spirals, bounces, bee_path, garden_path,
                               patterns, rectangles, ovals, stars, shape_match, shape_house, letter_pairs, missing_letters,
                               trace_words, copy_words, my_favorite)}
_PLAIN.update(circles=circles, squares=squares, triangles=triangles)


def page(key: str) -> PageFn:
    """The page a key of the plan stands for."""
    if key in _PLAIN:
        return _PLAIN[key]
    kind, _, value = key.partition(":")
    makers: dict[str, Callable[[], PageFn]] = {
        "capital": lambda: letter_page(value, False), "small": lambda: letter_page(value, True),
        "number": lambda: number_page(int(value)), "teen": lambda: teen_page(int(value)), "word": lambda: word_page(value)}
    if kind not in makers:
        raise ValueError(f"Unknown tracing page '{key}'")
    return makers[kind]()


def book_pages(book: BookText, preset: plans.Preset, parts: tuple[str, ...]) -> list[PageFn]:
    """Every page of a book in order, always an even number."""
    parts = plans.ordered(parts)
    front = [title_page(book, preset), copyright_page(book), welcome(parts), how_to, tap_dots, progress(parts)]
    body = [page(key) for _, key in plans.content_pages(parts)]
    pages = [*front, *body, certificate, grown_ups(parts)]
    if len(pages) % 2:
        pages.insert(-2, notes)
    return pages


def notes(w: float, h: float) -> list[Op]:
    """One more page when a book would end on an odd page: a big empty frame."""
    ops, a = frame(w, h, "My drawing page", "Draw anything you like!", "Ask your child to tell you about the picture.")
    ops.append(box(a.inset(3), 16, 2.2))
    return ops
