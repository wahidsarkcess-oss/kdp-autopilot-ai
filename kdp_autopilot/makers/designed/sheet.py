"""The page a designed journal is written on: colors, fonts, simple shapes, and the parts every page uses.

A ``Sheet`` collects what is printed over the flowers, in points from the top-left corner of the live area (the
page inside its margins). The same list makes the print PDF and the picture on the screen.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from reportlab.lib.utils import simpleSplit
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont

from kdp_autopilot.makers.designed.themes import Theme
from kdp_autopilot.production import glyphs
from kdp_autopilot.production.fonts import FONT_DIR, LORA, register_reportlab

# Lora and Nothing You Could Do are free fonts under the SIL Open Font License (their licenses sit next to them);
# it allows printing and selling books that use them.
SCRIPT_FILE = FONT_DIR / "NothingYouCouldDo-Regular.ttf"
SCRIPT = "KDP-script"


def register_fonts() -> None:
    register_reportlab(LORA)
    if SCRIPT not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont(SCRIPT, str(SCRIPT_FILE)))


def font_name(style: str) -> str:
    return SCRIPT if style == "script" else LORA.rl_name(style)


def font_file(style: str) -> Path:
    return {"script": SCRIPT_FILE, "bold": LORA.bold, "italic": LORA.italic}.get(style, LORA.regular)


def text_width(text: str, size: float, style: str = "regular", spacing: float = 0.0) -> float:
    register_fonts()
    return pdfmetrics.stringWidth(text, font_name(style), size) + spacing * max(len(text) - 1, 0)


def wrap(text: str, size: float, width: float, style: str = "regular") -> list[str]:
    register_fonts()
    return simpleSplit(text, font_name(style), size, width)


# ------------------------------------------------------------------------------------------ colors

@dataclass(frozen=True)
class Colors:
    ink: str
    accent: str
    accent2: str
    soft: str
    soft2: str
    rule: str
    tint: str
    grey: bool = False
    plain: bool = False  # a look without flowers: no small leaves between the words


def colors_of(theme: Theme, grey: bool) -> Colors:
    if grey:  # black-and-white paper: solid dark words, light panels, and lines dark enough to print cleanly
        return Colors("#1f1f1f", "#1f1f1f", "#3a3a3a", "#efefef", "#f5f5f5", "#8c8c8c", "#ffffff", True,
                      theme.plain)
    return Colors(theme.ink, theme.accent, theme.accent2, theme.soft, theme.soft2, theme.rule, theme.tint,
                  plain=theme.plain)


# ------------------------------------------------------------------------------------------ what can be drawn

@dataclass(frozen=True)
class Words:
    x: float
    y: float  # baseline
    text: str
    size: float
    style: str = "regular"  # regular / bold / italic / script
    color: str = "#000000"
    align: str = "left"
    spacing: float = 0.0


@dataclass(frozen=True)
class Rule:
    x1: float
    y1: float
    x2: float
    y2: float
    width: float = 0.6
    color: str = "#000000"
    dash: tuple[float, float] | None = None


@dataclass(frozen=True)
class Panel:
    x: float
    y: float
    w: float
    h: float
    fill: str | None = None
    stroke: str | None = None
    width: float = 0.7
    radius: float = 5.0


@dataclass(frozen=True)
class Circle:
    x: float
    y: float
    r: float
    fill: str | None = None
    stroke: str | None = None
    width: float = 0.7


@dataclass(frozen=True)
class Outline:
    points: tuple[tuple[float, float], ...]
    fill: str | None = None
    stroke: str | None = None
    width: float = 0.7


Op = Words | Rule | Panel | Circle | Outline


@dataclass(frozen=True)
class Moment:
    """Where a page is in the book, and the words it prints."""

    month: int = 1
    week: int = 1
    day: int = 1
    questions: tuple[str, ...] = ()
    line: str = ""  # the handwritten line at the foot
    texts: dict = field(default_factory=dict)  # the journal's own words (see plans.Preset.texts)


@dataclass
class Sheet:
    w: float
    h: float
    c: Colors
    spacing: float  # distance between lines to write on
    at: Moment = field(default_factory=Moment)
    foot: float = 34.0  # kept free at the bottom for the plants and the handwritten line
    ops: list[Op] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)  # what did not fit

    @property
    def k(self) -> float:
        """Words grow a little on bigger pages."""
        return max(0.92, min(self.w / 351, 1.3))

    @property
    def bottom(self) -> float:
        return self.h - self.foot * self.k

    # -------------------------------------------------------------------------------- words

    def words(self, x: float, y: float, text: str, size: float, style: str = "regular", color: str | None = None,
              align: str = "left", width: float | None = None, spacing: float = 0.0) -> float:
        """One line of words; made smaller when it is wider than ``width``. Returns its width."""
        size *= self.k
        spacing *= self.k
        if width is not None:
            while size > 6 and text_width(text, size, style, spacing) > width:
                size -= 0.25
                spacing *= 0.97
            if text_width(text, size, style, spacing) > width + 0.5:
                self.problems.append(text)
        self.ops.append(Words(x, y, text, size, style, color or self.c.ink, align, spacing))
        return text_width(text, size, style, spacing)

    def block(self, x: float, y: float, text: str, size: float, width: float, style: str = "regular",
              color: str | None = None, align: str = "left", leading: float = 1.42, inset: float = 0.0) -> float:
        """Wrapped words from the baseline ``y`` (``inset``: share of the width kept free on both sides). Returns
        the baseline after the last line."""
        x, width = x + width * inset, width * (1 - 2 * inset)
        for line in wrap(text, size * self.k, width, style):
            self.ops.append(Words({"left": x, "center": x + width / 2, "right": x + width}[align], y, line,
                                  size * self.k, style, color or self.c.ink, align))
            y += size * self.k * leading
        return y

    def header(self, title: str, over: str = "", *, y: float = 0.0, size: float = 23.0) -> float:
        """The page's name, centered, with a small line of capitals above and a sprig below. Returns the next y."""
        k = self.k
        inner = self.w - 2 * 46 * k
        if over:
            self.words(self.w / 2, y + 8.5 * k, over.upper(), 7.6, "regular", self.c.accent2, "center", inner, 1.9)
        self.words(self.w / 2, y + 34 * k, title, size, "regular", self.c.accent, "center", inner)
        self.sprig(self.w / 2, y + 47 * k)
        return y + 62 * k

    def sprig(self, x: float, y: float) -> None:
        k, c = self.k, self.c.accent2
        if self.c.plain:
            for side in (-1, 1):
                self.ops.append(Rule(x + side * 7 * k, y, x + side * 44 * k, y, 0.5, c))
            self.ops.append(Outline(((x, y - 3.4 * k), (x + 2.6 * k, y), (x, y + 3.4 * k), (x - 2.6 * k, y)), self.c.accent))
            return
        for side in (-1, 1):
            self.ops.append(Rule(x + side * 17 * k, y, x + side * 44 * k, y, 0.5, c))
            self.ops.append(Outline(leaf_outline(x + side * 4 * k, y, 0 if side > 0 else math.pi, 10 * k, 4.4 * k),
                                    c))
        self.ops.append(Circle(x, y, 1.5 * k, self.c.accent))

    def footer(self, text: str | None = None) -> None:
        text = self.at.line if text is None else text
        if text:
            self.words(self.w / 2, self.h - 7 * self.k, text, 11.5, "script", self.c.accent, "center",
                       self.w - 2 * 62 * self.k)

    # -------------------------------------------------------------------------------- things to fill in

    def field(self, x: float, y: float, label: str, width: float) -> None:
        """A label with a line to write on, together ``width`` wide."""
        used = self.words(x, y, label, 8.8, "italic", self.c.accent2, width=width * 0.62)
        self.ops.append(Rule(x + used + 5, y + 2, x + width, y + 2, 0.6, self.c.rule))

    def fields(self, y: float, *items: tuple[str, float]) -> float:
        """A row of fields; each takes its share of the width. Returns the next y."""
        gap = 14 * self.k
        total = sum(share for _, share in items)
        x, room = 0.0, self.w - gap * (len(items) - 1)
        for label, share in items:
            width = room * share / total
            self.field(x, y + 10 * self.k, label, width)
            x += width + gap
        return y + 22 * self.k

    def lines(self, x: float, y: float, w: float, bottom: float) -> int:
        """Lines to write on from ``y`` (exclusive) to ``bottom``. Returns how many."""
        n = max(int((bottom - y + 0.5) / self.spacing), 0)
        step = (bottom - y) / n if n else 0  # spread out, so the last line sits at the bottom
        for i in range(n):
            self.ops.append(Rule(x, y + step * (i + 1), x + w, y + step * (i + 1), 0.6, self.c.rule))
        return n

    def dots(self, x: float, y: float, count: int, r: float, gap: float, *, low: str = "", high: str = "",
             numbers: bool = False) -> float:
        """Circles to fill in. Returns the x after the last."""
        if low:
            x += self.words(x, y + 2.8 * self.k, low, 7.4, "italic", self.c.ink) + 5 * self.k
        for i in range(count):
            cx = x + r + i * (2 * r + gap)
            self.ops.append(Circle(cx, y, r, None, self.c.accent2, 0.75))
            if numbers:
                self.ops.append(Words(cx, y + r * 0.38, str(i + 1), r * 1.08, "regular", self.c.ink, "center"))
        x += count * (2 * r + gap)
        if high:
            x += 5 * self.k - gap + self.words(x + 5 * self.k - gap, y + 2.8 * self.k, high, 7.4, "italic", self.c.ink)
        return x

    def boxes(self, x: float, y: float, w: float, bottom: float, labels: tuple[str, ...] = ()) -> None:
        """Tick boxes, each with a printed label or a line to write on, down to ``bottom``."""
        n = max(int((bottom - y + 0.5) / self.spacing), 0)
        step = (bottom - y) / n if n else 0
        side = min(self.spacing * 0.46, 9.5)
        for i in range(n):
            ly = y + step * (i + 1)
            self.ops.append(Panel(x, ly - side - 0.5, side, side, None, self.c.accent2, 0.75, 1.6))
            if i < len(labels):
                self.words(x + side + 6, ly - 1.5, labels[i], 8.8, width=w - side - 6)
            else:
                self.ops.append(Rule(x + side + 6, ly, x + w, ly, 0.6, self.c.rule))

    def label(self, x: float, y: float, text: str, width: float, *, hint: str = "") -> float:
        """A question or heading above a place to write; may take two lines. Returns the y the writing starts from."""
        size = 10.2
        for line in wrap(text, size * self.k, width, "bold"):
            self.ops.append(Words(x, y + 9.5 * self.k, line, size * self.k, "bold", self.c.accent2))
            y += size * self.k * 1.25
        if hint:
            y = self.block(x, y + 7.5 * self.k, hint, 7.8, width, "italic") - 7.8 * self.k * 1.0
        return y

    def ask(self, x: float, y: float, w: float, h: float, text: str, *, hint: str = "", panel: bool = False) -> None:
        """A question with lines under it, filling the space given; on a soft panel if asked."""
        if panel:
            self.ops.append(Panel(x, y, w, h, self.c.soft, None, 0, 7))
            x, y, w, h = x + 10, y + 7, w - 20, h - 15
        top = self.label(x, y, text, w, hint=hint)
        if self.lines(x, top + 1, w, y + h) == 0:
            self.problems.append(text)

    def share(self, top: float, bottom: float, weights: tuple[float, ...], gap: float) -> list[tuple[float, float]]:
        """(y, height) of parts sharing the space by weight."""
        room = bottom - top - gap * (len(weights) - 1)
        out, y = [], top
        for weight in weights:
            h = room * weight / sum(weights)
            out.append((y, h))
            y += h + gap
        return out

    def table(self, y: float, bottom: float, columns: tuple[tuple[str, float], ...], *, x: float = 0.0,
              w: float | None = None, rows: tuple[str, ...] = (), row_h: float | None = None) -> None:
        """A table with a soft heading row. ``columns``: (heading, share of the width). ``rows`` prints first cells."""
        w = self.w if w is None else w
        head = 19 * self.k
        height = row_h or self.spacing * 1.06
        n = len(rows) or max(int((bottom - y - head) / height), 1)
        height = (bottom - y - head) / n
        self.ops.append(Panel(x, y, w, head, self.c.soft, None, 0, 4))
        total = sum(share for _, share in columns)
        edges = [x]
        for _, share in columns:
            edges.append(edges[-1] + w * share / total)
        for (name, _), left, right in zip(columns, edges, edges[1:]):
            self.words((left + right) / 2, y + head * 0.66, name, 8.2, "bold", self.c.accent2, "center",
                       right - left - 5)
        for i in range(n):
            ly = y + head + height * (i + 1)
            self.ops.append(Rule(x, ly, x + w, ly, 0.6, self.c.rule))
            if rows:
                self.words(x + 3, ly - height / 2 + 3, rows[i], 8.6, "italic", width=edges[1] - x - 6)
        for edge in edges[1:-1]:
            self.ops.append(Rule(edge, y + head, edge, y + head + height * n, 0.5, self.c.rule))


def leaf_outline(x: float, y: float, angle: float, length: float, width: float) -> tuple[tuple[float, float], ...]:
    n = 14
    side = [(length * i / n, width / 2 * math.sin(math.pi * (i / n) ** 0.75)) for i in range(n + 1)]
    pts = side + [(px, -py) for px, py in side[::-1]]
    c, s = math.cos(angle), math.sin(angle)
    return tuple((x + px * c - py * s, y + px * s + py * c) for px, py in pts)


def heart_outline(x: float, y: float, size: float) -> tuple[tuple[float, float], ...]:
    pts = []
    for i in range(40):
        t = 2 * math.pi * i / 40
        pts.append((x + size * 16 * math.sin(t) ** 3 / 32,
                    y - size * (13 * math.cos(t) - 5 * math.cos(2 * t) - 2 * math.cos(3 * t) - math.cos(4 * t)) / 32))
    return tuple(pts)


# ------------------------------------------------------------------------------------------ bounds and output

def bounds(ops: list[Op]) -> tuple[float, float, float, float] | None:
    xs: list[float] = []
    ys: list[float] = []
    for op in ops:
        if isinstance(op, Words):
            w = text_width(op.text, op.size, op.style, op.spacing)
            left = {"left": op.x, "center": op.x - w / 2, "right": op.x - w}[op.align]
            xs += [left, left + w]
            ys += [op.y - op.size * 0.75, op.y + op.size * 0.25]
        elif isinstance(op, Rule):
            xs += [op.x1, op.x2]
            ys += [op.y1 - op.width / 2, op.y2 + op.width / 2]
        elif isinstance(op, Panel):
            xs += [op.x, op.x + op.w]
            ys += [op.y, op.y + op.h]
        elif isinstance(op, Circle):
            xs += [op.x - op.r, op.x + op.r]
            ys += [op.y - op.r, op.y + op.r]
        else:
            xs += [p[0] for p in op.points]
            ys += [p[1] for p in op.points]
    return (min(xs), min(ys), max(xs), max(ys)) if xs else None


def word_boxes(ops: list[Op]) -> list[tuple[float, float, float, float]]:
    """The printed words and the circles to fill in, as boxes: what no plant may cover."""
    out = []
    for op in ops:
        if isinstance(op, Words) and op.text.strip():
            width = text_width(op.text, op.size, op.style, op.spacing)
            x = op.x - {"left": 0.0, "center": width / 2, "right": width}[op.align]
            out.append((x, op.y - op.size * 0.74, x + width, op.y + op.size * 0.22))
        elif isinstance(op, Circle) and op.stroke:
            out.append((op.x - op.r, op.y - op.r, op.x + op.r, op.y + op.r))
    return out


def _rgb(colour: str) -> tuple[int, int, int]:
    return tuple(int(colour[i:i + 2], 16) for i in (1, 3, 5))  # type: ignore[return-value]


def draw_pdf(canvas, ops: list[Op], left: float, top: float, page_height: float, *, grey: bool = False) -> None:
    register_fonts()

    def fill(colour: str) -> None:
        if grey:
            canvas.setFillGray(_rgb(colour)[0] / 255)
        else:
            canvas.setFillColorRGB(*(v / 255 for v in _rgb(colour)))

    def stroke(colour: str) -> None:
        if grey:
            canvas.setStrokeGray(_rgb(colour)[0] / 255)
        else:
            canvas.setStrokeColorRGB(*(v / 255 for v in _rgb(colour)))

    def py(y: float) -> float:
        return page_height - top - y

    canvas.saveState()
    canvas.setLineJoin(1)
    for op in ops:
        if isinstance(op, Words):
            fill(op.color)
            width = text_width(op.text, op.size, op.style, op.spacing)
            x = left + {"left": op.x, "center": op.x - width / 2, "right": op.x - width}[op.align]
            canvas.setFont(font_name(op.style), op.size)
            glyphs.draw(canvas, x, py(op.y), op.text, char_space=op.spacing)
            continue
        if isinstance(op, Rule):
            stroke(op.color)
            canvas.setLineWidth(op.width)
            canvas.setDash(list(op.dash) if op.dash else [])
            canvas.line(left + op.x1, py(op.y1), left + op.x2, py(op.y2))
            canvas.setDash([])
            continue
        if op.fill:
            fill(op.fill)
        if op.stroke:
            stroke(op.stroke)
            canvas.setLineWidth(op.width)
        flags = {"stroke": 1 if op.stroke else 0, "fill": 1 if op.fill else 0}
        if isinstance(op, Panel):
            canvas.roundRect(left + op.x, py(op.y + op.h), op.w, op.h, min(op.radius, op.w / 2, op.h / 2), **flags)
        elif isinstance(op, Circle):
            canvas.circle(left + op.x, py(op.y), op.r, **flags)
        else:
            path = canvas.beginPath()
            path.moveTo(left + op.points[0][0], py(op.points[0][1]))
            for x, y in op.points[1:]:
                path.lineTo(left + x, py(y))
            path.close()
            canvas.drawPath(path, **flags)
    canvas.restoreState()


@lru_cache(maxsize=96)
def _pil_font(path: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(path, max(size, 4))


def draw_image(image: Image.Image, ops: list[Op], left: float, top: float, scale: float) -> None:
    """Draw the same page on a picture; ``scale`` is pixels per point."""
    draw = ImageDraw.Draw(image)

    def px(width: float) -> int:
        return max(int(round(width * scale)), 1)

    def at(x: float, y: float) -> tuple[float, float]:
        return (left + x) * scale, (top + y) * scale

    for op in ops:
        if isinstance(op, Words):
            font = _pil_font(str(font_file(op.style)), int(round(op.size * scale)))
            x, y = at(op.x, op.y)
            if not op.spacing:
                draw.text((x, y), op.text, fill=op.color, font=font,
                          anchor={"left": "ls", "center": "ms", "right": "rs"}[op.align])
                continue
            width = text_width(op.text, op.size, op.style, op.spacing) * scale
            x -= {"left": 0, "center": width / 2, "right": width}[op.align]
            for ch in op.text:
                draw.text((x, y), ch, fill=op.color, font=font, anchor="ls")
                x += font.getlength(ch) + op.spacing * scale
        elif isinstance(op, Rule):
            draw.line([at(op.x1, op.y1), at(op.x2, op.y2)], fill=op.color, width=px(op.width))
        elif isinstance(op, Panel):
            draw.rounded_rectangle([at(op.x, op.y), at(op.x + op.w, op.y + op.h)], radius=op.radius * scale,
                                   fill=op.fill, outline=op.stroke, width=px(op.width) if op.stroke else 0)
        elif isinstance(op, Circle):
            draw.ellipse([at(op.x - op.r, op.y - op.r), at(op.x + op.r, op.y + op.r)], fill=op.fill,
                         outline=op.stroke, width=px(op.width) if op.stroke else 0)
        else:
            pts = [at(*p) for p in op.points]
            draw.polygon(pts, fill=op.fill)
            if op.stroke:
                draw.line([*pts, pts[0]], fill=op.stroke, width=px(op.width), joint="curve")


def moved(ops: list[Op], dx: float, dy: float) -> list[Op]:
    out: list[Op] = []
    for op in ops:
        if isinstance(op, Rule):
            out.append(replace(op, x1=op.x1 + dx, x2=op.x2 + dx, y1=op.y1 + dy, y2=op.y2 + dy))
        elif isinstance(op, Outline):
            out.append(replace(op, points=tuple((x + dx, y + dy) for x, y in op.points)))
        else:
            out.append(replace(op, x=op.x + dx, y=op.y + dy))
    return out
