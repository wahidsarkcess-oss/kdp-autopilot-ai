"""Figures drawn by the app from a few lines of text in a chapter.

A chat assistant can't send drawings, and an invented picture of a diagram misleads. So a chapter holds the content
of the figure in a ```figure block, and the app draws it: a process, a cycle, a timeline, a bar or line chart, a number
line, fractions, a tree or a comparison. The print PDF gets lines and letters (sharp at any size); the EPUB and Word
files get the same drawing as a picture. A block the app can't draw is reported, never printed as text.
"""

from __future__ import annotations

import io
import math
import re
from dataclasses import dataclass, field

from reportlab.lib import colors
from reportlab.lib.utils import simpleSplit
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import Flowable

from kdp_autopilot.production import glyphs
from kdp_autopilot.production.fonts import FontFamily, register_reportlab

TYPES = ("steps", "cycle", "timeline", "bars", "line", "numberline", "dots", "scatter", "fraction", "tree", "compare")
MAX_ITEMS = {"steps": 9, "cycle": 7, "timeline": 10, "bars": 12, "line": 14, "numberline": 10, "dots": 25, "scatter": 40, "fraction": 6, "tree": 24,
             "compare": 9}
_BLOCK = re.compile(r"^[ \t]*```[ \t]*figure[ \t]*\n(.*?)^[ \t]*```[ \t]*$", re.S | re.M | re.I)
_ITEM = re.compile(r"^(\s*)(?:[-*•]|\d+[.)])\s+(.*)$")


class FigureError(ValueError):
    """The block can't be drawn (the message is for the owner)."""


@dataclass(frozen=True)
class Figure:
    type: str
    title: str
    caption: str
    items: tuple[str, ...]
    levels: tuple[int, ...] = ()  # how deep each item is (tree)
    options: tuple[tuple[str, str], ...] = field(default_factory=tuple)

    def option(self, name: str, default: str = "") -> str:
        return dict(self.options).get(name, default)

    @property
    def alt(self) -> str:
        """The figure in words, for readers who can't see it."""
        return f"{self.title}. {self.caption} " + "; ".join(self.items)


def blocks(markdown: str) -> list[str]:
    return [m.group(1) for m in _BLOCK.finditer(markdown or "")]


def _clean(text: str) -> str:
    return " ".join(re.sub(r"\*\*|__|`", "", text).split())


def read(body: str) -> Figure:
    fields: dict[str, str] = {}
    items: list[str] = []
    indents: list[int] = []
    for line in body.split("\n"):
        if not line.strip():
            continue
        if m := _ITEM.match(line):
            items.append(_clean(m.group(2)))
            indents.append(len(m.group(1).expandtabs(2)))
        elif m := re.match(r"^\s*([a-z ]{1,12})\s*:\s*(.*)$", line, re.I):
            fields[m.group(1).strip().lower()] = _clean(m.group(2))
        elif items:
            items[-1] += " " + _clean(line)
    kind = re.sub(r"[^a-z]", "", fields.pop("type", "").lower())
    kind = {"process": "steps", "bar": "bars", "barchart": "bars", "linechart": "line", "fractions": "fraction",
            "table": "compare", "comparison": "compare", "step": "steps", "dotplot": "dots", "scatterplot": "scatter", "scattergraph": "scatter"}.get(kind, kind)
    if kind not in TYPES:
        raise FigureError(f"its type is not one the app can draw ({', '.join(TYPES)}).")
    title, caption = fields.pop("title", ""), fields.pop("caption", "")
    if len(items) < (1 if kind in ("numberline", "fraction") else 2):
        raise FigureError("it has too few items.")
    if len(items) > MAX_ITEMS[kind]:
        raise FigureError(f"it has {len(items)} items; {MAX_ITEMS[kind]} is the most that stays readable.")
    ladder = sorted(set(indents))
    figure = Figure(kind, title[:140], caption[:300], tuple(items), tuple(min(3, ladder.index(i)) for i in indents),
                    tuple(fields.items()))
    if kind in ("bars", "line"):
        values(figure)
    if kind == "fraction":
        _fractions(figure)
    if kind == "numberline":
        _scale(figure)
    if kind == "dots":
        _stacks(figure)
    if kind == "scatter":
        _pairs(figure)
    if kind == "compare" and any("|" not in x for x in items):
        raise FigureError("each line of a comparison needs its two sides, as 'left | right'.")
    return figure


def _split_value(item: str) -> tuple[str, str]:
    label, sep, value = item.rpartition(":")
    return (label.strip(), value.strip()) if sep else ("", item.strip())


def values(figure: Figure) -> list[tuple[str, float, str]]:
    out = []
    for item in figure.items:
        label, raw = _split_value(item)
        m = re.search(r"-?\d[\d,]*(?:\.\d+)?", raw)
        if not label or not m:
            raise FigureError(f"'{item[:60]}' is not a label and a number.")
        number = float(m.group(0).replace(",", ""))
        if number < 0:
            raise FigureError("it has a number below zero.")
        out.append((label, number, m.group(0)))
    if max(v for _, v, _ in out) <= 0:
        raise FigureError("all its numbers are zero.")
    return out


def _fractions(figure: Figure) -> list[tuple[int, int, str]]:
    out = []
    for item in figure.items:
        m = re.search(r"(\d{1,2})\s*/\s*(\d{1,2})", item)
        if not m or not 0 < int(m.group(2)) <= 16 or int(m.group(1)) > int(m.group(2)):
            raise FigureError(f"'{item[:40]}' is not a fraction the app can draw (up to sixteenths, at most 1).")
        out.append((int(m.group(1)), int(m.group(2)), item))
    return out


def _stacks(figure: Figure) -> list[tuple[int, int]]:
    """(whole value, how many times it appears) for a dot plot, from items such as "7: 3"."""
    out = []
    for item in figure.items:
        m = re.fullmatch(r"\s*(-?\d+)\s*:\s*(\d{1,2})\s*", item)
        if not m or int(m.group(2)) > 15:
            raise FigureError(f"'{item[:40]}' is not a whole number and how often it appears (at most 15 times).")
        out.append((int(m.group(1)), int(m.group(2))))
    if max(v for v, _ in out) - min(v for v, _ in out) > 40:
        raise FigureError("its values are too far apart for a dot plot (at most 40 steps).")
    if len({v for v, _ in out}) != len(out) or not sum(n for _, n in out):
        raise FigureError("each value of a dot plot is listed once, with how often it appears.")
    return sorted(out)


def _pairs(figure: Figure) -> list[tuple[float, float]]:
    out = []
    for item in figure.items:
        m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*[,;|]\s*(\d+(?:\.\d+)?)\s*", item)
        if not m:
            raise FigureError(f"'{item[:40]}' is not a pair of numbers such as '2, 14' (none below zero).")
        out.append((float(m.group(1)), float(m.group(2))))
    if max(x for x, _ in out) <= 0 or max(y for _, y in out) <= 0:
        raise FigureError("all its numbers are zero.")
    return out


def _scale(figure: Figure) -> tuple[float, float, float, list[tuple[float, str]]]:
    def number(name: str, default: str) -> float:
        try:
            return float(figure.option(name, default))
        except ValueError:
            raise FigureError(f"'{name}' is not a number.") from None
    start, end, step = number("from", "0"), number("to", "10"), number("step", "1")
    if end <= start or step <= 0 or (end - start) / step > 30:
        raise FigureError("the number line needs a start, a larger end and a step (at most 30 marks).")
    points = []
    for item in figure.items:
        m = re.search(r"-?\d+(?:\.\d+)?", item)
        if not m or not start <= float(m.group(0)) <= end:
            raise FigureError(f"'{item[:40]}' is not on the number line.")
        points.append((float(m.group(0)), item))
    return start, end, step, points


# --- drawing -----------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Look:
    """The letters and tints of a figure. ``accent`` is a grey in a black-ink book."""

    regular: str
    bold: str
    italic: str
    size: float = 9.0
    accent: str = "#4a4a4a"
    tint: str = "#ececec"
    line: str = "#8a8a8a"


def look_for(family: FontFamily, size: float, *, color: bool, accent: str = "#1f5f8b", tint: str = "#e3eef5",
             line: str = "#7fa6bf") -> Look:
    register_reportlab(family)
    if not color:
        accent, tint, line = "#4a4a4a", "#ececec", "#8a8a8a"
    return Look(family.rl_name(), family.rl_name("bold"), family.rl_name("italic"), size, accent, tint, line)


class _Pen:
    """A canvas with y counted down from the top of the figure."""

    def __init__(self, canvas: Canvas | None, height: float, look: Look):
        self.c, self.h, self.look = canvas, height, look

    def text(self, x: float, y: float, lines: list[str], font: str, size: float, *, align: str = "left", color: str = "#1c1c1c") -> float:
        lead = size * 1.25
        for line in lines:
            if self.c is not None:
                self.c.setFillColor(colors.HexColor(color))
                self.c.setFont(font, size)
                at = self.h - y - size * 0.95
                glyphs.draw(self.c, x, at, line, align)  # a symbol the font lacks in the fallback font
            y += lead
        return y

    def rect(self, x: float, y: float, w: float, h: float, *, fill: str | None = None, stroke: str | None = None, radius: float = 0,
             width: float = 0.8) -> None:
        if self.c is None:
            return
        if fill:
            self.c.setFillColor(colors.HexColor(fill))
        if stroke:
            self.c.setStrokeColor(colors.HexColor(stroke))
            self.c.setLineWidth(width)
        self.c.roundRect(x, self.h - y - h, w, h, radius, stroke=int(bool(stroke)), fill=int(bool(fill)))

    def line(self, x1: float, y1: float, x2: float, y2: float, *, width: float = 0.9, color: str | None = None, dash: bool = False) -> None:
        if self.c is None:
            return
        self.c.setStrokeColor(colors.HexColor(color or self.look.line))
        self.c.setLineWidth(width)
        self.c.setDash([2, 2] if dash else [])
        self.c.line(x1, self.h - y1, x2, self.h - y2)
        self.c.setDash([])

    def dot(self, x: float, y: float, r: float, *, fill: str | None = None, stroke: str | None = None) -> None:
        if self.c is None:
            return
        self.c.setFillColor(colors.HexColor(fill or "#ffffff"))
        self.c.setStrokeColor(colors.HexColor(stroke or fill or "#000000"))
        self.c.setLineWidth(0.9)
        self.c.circle(x, self.h - y, r, stroke=1, fill=1)

    def arrow(self, x: float, y: float, angle: float, size: float = 4.2) -> None:
        """An arrow head with its point at (x, y), pointing along ``angle`` (0 = right, 90 = down)."""
        if self.c is None:
            return
        a = math.radians(angle)
        path = self.c.beginPath()
        path.moveTo(x, self.h - y)
        for side in (150, -150):
            path.lineTo(x + size * math.cos(a + math.radians(side)), self.h - (y + size * math.sin(a + math.radians(side))))
        path.close()
        self.c.setFillColor(colors.HexColor(self.look.line))
        self.c.drawPath(path, stroke=0, fill=1)

    def wedge(self, x: float, y: float, r: float, start: float, extent: float, *, fill: str, stroke: str) -> None:
        if self.c is None:
            return
        self.c.setFillColor(colors.HexColor(fill))
        self.c.setStrokeColor(colors.HexColor(stroke))
        self.c.setLineWidth(0.8)
        if extent >= 359.9:
            self.c.circle(x, self.h - y, r, stroke=1, fill=1)
        else:
            self.c.wedge(x - r, self.h - y - r, x + r, self.h - y + r, start, extent, stroke=1, fill=1)


def _wrap(text: str, font: str, size: float, width: float, most: int = 9) -> list[str]:
    lines = simpleSplit(text, font, size, max(width, 12)) or [""]
    # A word wider than its box is cut, so nothing ever runs over the edge.
    out = []
    for line in lines:
        while stringWidth(line, font, size) > width and len(line) > 2:
            cut = max(1, next((i for i in range(len(line), 0, -1) if stringWidth(line[:i] + "-", font, size) <= width), 1))
            out.append(line[:cut] + "-")
            line = line[cut:]
        out.append(line)
    if len(out) > most:
        out = out[:most - 1] + [out[most - 1].rstrip(" .,;") + " …"]
    return out


def _lead(look: Look) -> float:
    return look.size * 1.25


def _steps(p: _Pen, f: Figure, w: float, y: float) -> float:
    k, s = p.look, p.look.size
    left, gap = s * 2.9, s * 1.0
    for i, item in enumerate(f.items, 1):
        lines = _wrap(item, k.regular, s, w - left - s * 1.6)
        h = max(s * 2.3, len(lines) * _lead(k) + s * 1.0)
        p.rect(left, y, w - left, h, fill=k.tint, radius=3)
        p.dot(s * 1.15, y + h / 2, s * 1.05, fill=k.accent)
        p.text(s * 1.15, y + h / 2 - s * 0.62, [str(i)], k.bold, s, align="center", color="#ffffff")
        p.text(left + s * 0.8, y + (h - len(lines) * _lead(k)) / 2 + s * 0.05, lines, k.regular, s)
        if i < len(f.items):
            p.line(s * 1.15, y + h / 2 + s * 1.15, s * 1.15, y + h + gap + s * 0.02, color=k.line)
            p.arrow(s * 1.15, y + h + gap + s * 0.1, 90)
        y += h + gap
    return y - gap


def _cycle(p: _Pen, f: Figure, w: float, y: float) -> float:
    k, s, n = p.look, p.look.size, len(f.items)
    box = min(w * 0.34, s * 14)
    texts = [_wrap(x, k.regular, s, box - s * 1.2, 5) for x in f.items]
    tall = max(len(t) for t in texts) * _lead(k) + s * 1.0
    rx = (w - box) / 2
    ry = max(tall * 1.35 * max(1, (n - 1) / 2.6), s * 7)
    cx, cy = w / 2, y + tall / 2 + ry
    spots = [(cx + rx * math.sin(2 * math.pi * i / n), cy - ry * math.cos(2 * math.pi * i / n)) for i in range(n)]
    steps = 120
    for i in range(n):  # arrows along the ring, only where no box is
        ring = [(cx + rx * math.sin(2 * math.pi * (i + t / steps) / n), cy - ry * math.cos(2 * math.pi * (i + t / steps) / n))
                for t in range(steps + 1)]
        free = [q for q in ring if all(abs(q[0] - bx) > box / 2 + 3 or abs(q[1] - by) > tall / 2 + 3 for bx, by in spots)]
        for a, b in zip(free, free[1:]):
            p.line(*a, *b, width=1.1)
        if len(free) > 3:
            a, b = free[-3], free[-1]
            p.arrow(*b, math.degrees(math.atan2(b[1] - a[1], b[0] - a[0])), 5)
    for (x, yy), lines in zip(spots, texts):
        p.rect(x - box / 2, yy - tall / 2, box, tall, fill=k.tint, stroke=k.line, radius=4)
        p.text(x, yy - len(lines) * _lead(k) / 2 + s * 0.08, lines, k.regular, s, align="center")
    return max(yy for _, yy in spots) + tall / 2


def _timeline(p: _Pen, f: Figure, w: float, y: float) -> float:
    k, s = p.look, p.look.size
    pairs = [(a.strip(), b.strip()) if sep else ("", a.strip()) for a, sep, b in (x.partition(":") for x in f.items)]
    left = min(w * 0.3, max([stringWidth(a, k.bold, s) for a, _ in pairs] + [s * 2]) + s * 0.8)
    axis = left + s * 0.9
    first = y + s * 0.6
    rows = []
    for a, b in pairs:
        lines = _wrap(b, k.regular, s, w - axis - s * 1.4)
        rows.append((y, a, lines))
        y += len(lines) * _lead(k) + s * 0.8
    p.line(axis, first, axis, rows[-1][0] + s * 0.6, width=1.4)
    for top, a, lines in rows:
        p.dot(axis, top + s * 0.6, s * 0.38, fill=k.accent)
        p.text(left, top, _wrap(a, k.bold, s, left - 2, 2), k.bold, s, align="right")
        p.text(axis + s * 1.1, top, lines, k.regular, s)
    return y - s * 0.8


def _bars(p: _Pen, f: Figure, w: float, y: float) -> float:
    k, s = p.look, p.look.size
    items, unit = values(f), f.option("unit")
    left = min(w * 0.38, max(stringWidth(a, k.regular, s) for a, _, _ in items) + s * 0.8)
    shown = [f"${raw}" if unit == "$" else f"{raw}%" if unit == "%" else f"{raw} {unit}".strip() for _, _, raw in items]
    right = max(stringWidth(t, k.bold, s) for t in shown) + s * 0.8
    top = max(v for _, v, _ in items)
    for (label, value, _), text in zip(items, shown):
        lines = _wrap(label, k.regular, s, left - s * 0.6, 3)
        h = max(s * 1.5, len(lines) * _lead(k))
        p.text(left - s * 0.6, y + (h - len(lines) * _lead(k)) / 2, lines, k.regular, s, align="right")
        length = max(1.0, (w - left - right) * value / top)
        p.rect(left, y + (h - s * 1.3) / 2, length, s * 1.3, fill=k.accent)
        p.text(left + length + s * 0.4, y + (h - _lead(k)) / 2, [text], k.bold, s)
        y += h + s * 0.7
    return y - s * 0.7


def _nice(top: float) -> float:
    power = 10 ** math.floor(math.log10(top))
    return next(m * power for m in (1, 2, 2.5, 5, 10) if m * power >= top - 1e-9)


def _line_chart(p: _Pen, f: Figure, w: float, y: float) -> float:
    k, s = p.look, p.look.size
    items, unit = values(f), f.option("unit")
    top = _nice(max(v for _, v, _ in items))
    marks = [top * i / 4 for i in range(5)]
    left = max(stringWidth(f"{m:g}", k.regular, s) for m in marks) + s * 0.8
    high = min(w * 0.42, s * 17)
    y += _lead(k) if unit else 0
    if unit:
        p.text(0, y - _lead(k), [unit], k.italic, s)
    y += s * 0.5
    for m in marks:
        yy = y + high * (1 - m / top)
        p.line(left, yy, w, yy, width=0.4, color="#cccccc")
        p.text(left - s * 0.5, yy - s * 0.6, [f"{m:g}"], k.regular, s, align="right")
    step = (w - left) / len(items)
    spots = [(left + step * (i + 0.5), y + high * (1 - v / top)) for i, (_, v, _) in enumerate(items)]
    for a, b in zip(spots, spots[1:]):
        p.line(*a, *b, width=1.8, color=k.accent)
    for x, yy in spots:
        p.dot(x, yy, s * 0.3, fill=k.accent)
    labels = [_wrap(a, k.regular, s * 0.92, step - 2, 3) for a, _, _ in items]
    for (x, _), lines in zip(spots, labels):
        p.text(x, y + high + s * 0.5, lines, k.regular, s * 0.92, align="center")
    return y + high + s * 0.5 + max(len(x) for x in labels) * s * 0.92 * 1.25


def _numberline(p: _Pen, f: Figure, w: float, y: float) -> float:
    k, s = p.look, p.look.size
    start, end, step, points = _scale(f)
    pad = s * 1.5
    y += _lead(k) * 1.6

    def at(v: float) -> float:
        return pad + (w - 2 * pad) * (v - start) / (end - start)
    p.line(pad - s, y, w - pad + s, y, width=1.3, color="#333333")
    p.arrow(w - pad + s, y, 0)
    count = int(round((end - start) / step))
    every = max(1, math.ceil((count + 1) * (stringWidth(f"{end:g}", k.regular, s) + 3) / (w - 2 * pad)))
    for i in range(count + 1):
        v = start + i * step
        p.line(at(v), y - s * 0.4, at(v), y + s * 0.4, width=0.9, color="#333333")
        if i % every == 0:
            p.text(at(v), y + s * 0.6, [f"{v:g}"], k.regular, s, align="center")
    for v, label in points:
        p.dot(at(v), y, s * 0.42, fill=k.accent)
        words = label if len(label) <= 14 else f"{v:g}"
        p.text(at(v), y - _lead(k) * 1.45, [words], k.bold, s, align="center")
    return y + s * 0.6 + _lead(k)


def _dots(p: _Pen, f: Figure, w: float, y: float) -> float:
    k, s = p.look, p.look.size
    rows = _stacks(f)
    low, high = rows[0][0], rows[-1][0]
    gap = min((w - s * 4) / max(1, high - low), s * 3.6)
    left = (w - gap * (high - low)) / 2
    r = min(s * 0.42, gap * 0.4)
    tall = max(n for _, n in rows)
    base = y + tall * r * 2.5 + s * 0.4
    for v, n in rows:
        for i in range(n):
            p.dot(left + gap * (v - low), base - s * 0.2 - r - i * r * 2.5, r, fill=k.accent)
    p.line(left - s * 1.2, base, left + gap * (high - low) + s * 1.2, base, width=1.1, color="#333333")
    every = max(1, math.ceil((stringWidth(f"{high}", k.regular, s) + 3) / gap))
    for v in range(low, high + 1):
        p.line(left + gap * (v - low), base, left + gap * (v - low), base + s * 0.3, width=0.8, color="#333333")
        if (v - low) % every == 0:
            p.text(left + gap * (v - low), base + s * 0.45, [str(v)], k.regular, s, align="center")
    y = base + s * 0.5 + _lead(k)
    if unit := f.option("unit", ""):
        y = p.text(w / 2, y, _wrap(unit, k.italic, s, w * 0.8, 2), k.italic, s, align="center")
    return y


def _scatter(p: _Pen, f: Figure, w: float, y: float) -> float:
    k, s = p.look, p.look.size
    pairs = _pairs(f)
    top_x, top_y = _nice(max(x for x, _ in pairs)), _nice(max(v for _, v in pairs))
    side = stringWidth(f"{top_y:g}", k.regular, s) + s * 1.2
    right, high = min(w - s, side + s * 34), s * 15
    if label := f.option("y", ""):
        y = p.text(side - s * 0.6, y, _wrap(label, k.italic, s, w * 0.7, 2), k.italic, s) + s * 0.5
    for i in range(6):  # both axes start at zero
        level = y + high * i / 5
        p.line(side, level, right, level, width=0.5, color="#c9c9c9")
        p.text(side - s * 0.5, level - s * 0.6, [f"{top_y * (5 - i) / 5:g}"], k.regular, s, align="right")
        at = side + (right - side) * i / 5
        p.line(at, y + high, at, y + high + s * 0.35, width=0.8, color="#333333")
        p.text(at, y + high + s * 0.5, [f"{top_x * i / 5:g}"], k.regular, s, align="center")
    p.line(side, y, side, y + high, width=1.1, color="#333333")
    p.line(side, y + high, right, y + high, width=1.1, color="#333333")
    for x, v in pairs:
        p.dot(side + (right - side) * x / top_x, y + high * (1 - v / top_y), s * 0.38, fill=k.accent)
    y += high + s * 0.6 + _lead(k)
    if label := f.option("x", ""):
        y = p.text((side + right) / 2, y, _wrap(label, k.italic, s, w * 0.8, 2), k.italic, s, align="center")
    return y


def _fraction(p: _Pen, f: Figure, w: float, y: float) -> float:
    k, s = p.look, p.look.size
    items = _fractions(f)
    per = min(3, len(items))
    cell = w / per
    r = min(cell * 0.32, s * 4.2)
    for row in range(0, len(items), per):
        bottom = y
        for i, (n, d, label) in enumerate(items[row:row + per]):
            x = cell * (i + 0.5) + (w - cell * len(items[row:row + per])) / 2
            for part in range(d):
                p.wedge(x, y + r, r, 90 - 360 * (part + 1) / d, 360 / d, fill=k.accent if part < n else "#ffffff", stroke="#333333")
            bottom = max(bottom, p.text(x, y + 2 * r + s * 0.5, _wrap(label, k.regular, s, cell - s, 3), k.regular, s, align="center"))
        y = bottom + s * 0.8
    return y - s * 0.8


def _tree(p: _Pen, f: Figure, w: float, y: float) -> float:
    k, s = p.look, p.look.size
    indent = s * 2.0
    last: dict[int, float] = {}
    for item, level in zip(f.items, f.levels):
        x = level * indent
        font = k.bold if level == 0 else k.regular
        lines = _wrap(item, font, s, w - x - s * 1.4)
        h = len(lines) * _lead(k) + s * 0.6
        if level:
            up = last.get(level - 1, y)
            p.line(x - indent * 0.5, up, x - indent * 0.5, y + h / 2)
            p.line(x - indent * 0.5, y + h / 2, x, y + h / 2)
        p.rect(x, y, min(w - x, max(stringWidth(t, font, s) for t in lines) + s * 1.4), h, fill=k.tint, stroke=k.line, radius=3, width=0.6)
        p.text(x + s * 0.7, y + s * 0.3, lines, font, s)
        last[level] = y + h
        y += h + s * 0.5
    return y - s * 0.5


def _compare(p: _Pen, f: Figure, w: float, y: float) -> float:
    k, s = p.look, p.look.size
    half = (w - s) / 2
    heads = [x.strip() for x in f.option("heads").split("|")] if f.option("heads") else []
    if len(heads) == 2:
        lines = [_wrap(h, k.bold, s, half - s, 3) for h in heads]
        h = max(len(x) for x in lines) * _lead(k) + s * 0.8
        for i in (0, 1):
            p.rect(i * (half + s), y, half, h, fill=k.accent)
            p.text(i * (half + s) + half / 2, y + s * 0.4, lines[i], k.bold, s, align="center", color="#ffffff")
        y += h + s * 0.3
    for item in f.items:
        a, _, b = item.partition("|")
        lines = [_wrap(x.strip(), k.regular, s, half - s * 1.2) for x in (a, b)]
        h = max(len(x) for x in lines) * _lead(k) + s * 0.7
        for i in (0, 1):
            p.rect(i * (half + s), y, half, h, fill=k.tint)
            p.text(i * (half + s) + s * 0.6, y + s * 0.35, lines[i], k.regular, s)
        y += h + s * 0.3
    return y - s * 0.3


_DRAW = {"steps": _steps, "cycle": _cycle, "timeline": _timeline, "bars": _bars, "line": _line_chart, "numberline": _numberline, "dots": _dots, "scatter": _scatter,
         "fraction": _fraction, "tree": _tree, "compare": _compare}


def _render(canvas: Canvas | None, f: Figure, w: float, look: Look, height: float = 0.0, number: str = "") -> float:
    """Draw the figure (or only measure it, without a canvas) and return its height."""
    p = _Pen(canvas, height, look)
    s = look.size
    y = 0.0
    title = " ".join(x for x in (number, f.title) if x)
    if title:
        y = p.text(0, y, _wrap(title, look.bold, s * 1.05, w, 3), look.bold, s * 1.05) + s * 0.6
    y = _DRAW[f.type](p, f, w, y)
    if f.caption:
        y = p.text(0, y + s * 0.8, _wrap(f.caption, look.italic, s * 0.95, w, 5), look.italic, s * 0.95)
    return y + s * 0.2


def height_of(f: Figure, width: float, look: Look) -> float:
    return _render(None, f, width, look)


class FigureBox(Flowable):
    """A figure on a printed page."""

    def __init__(self, figure: Figure, look: Look, number: str = ""):
        super().__init__()
        self.figure, self.look, self.number = figure, look, number
        self.spaceBefore = self.spaceAfter = look.size * 1.3

    def wrap(self, width: float, height: float) -> tuple[float, float]:
        self.width = width
        look = self.look
        self.height = _render(None, self.figure, width, look, number=self.number)
        while self.height > height and look.size > 6.2:  # a tall figure gets smaller letters rather than lost
            look = Look(**{**look.__dict__, "size": look.size * 0.94})
            self.height = _render(None, self.figure, width, look, number=self.number)
        self._used = look
        return width, self.height

    def draw(self) -> None:
        _render(self.canv, self.figure, self.width, self._used, self.height, self.number)


def png(figure: Figure, look: Look, *, width_pt: float = 330.0, width_px: int = 1375, number: str = "") -> bytes:
    """The figure as a picture (300 dots to the inch at its printed width), for EPUB and Word."""
    from kdp_autopilot.production.page_images import picture_of

    pad = 6.0
    height = _render(None, figure, width_pt, look, number=number)
    out = io.BytesIO()
    canvas = Canvas(out, pagesize=(width_pt + 2 * pad, height + 2 * pad), invariant=1, initialFontName=look.regular)
    canvas.translate(pad, pad)
    _render(canvas, figure, width_pt, look, height, number)
    canvas.showPage()
    canvas.save()
    image = picture_of(out.getvalue(), width_px)
    if look.accent == "#4a4a4a":
        image = image.convert("L")
    data = io.BytesIO()
    image.save(data, "PNG", optimize=True)
    return data.getvalue()
