"""Ink for the tracing books: outlines, filled shapes and words, drawn as vectors in the print PDF.

Coordinates are points (1/72 inch) from the top-left corner, y pointing down. One drawing makes everything: the
print page, the picture on screen (the PDF page drawn by PDFium) and the cover. A picture (``Pic``) carries its
colors; on the black-and-white pages every colored area prints white, so a child can color it in.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace

from kdp_autopilot.production.fonts import FontFamily, register_reportlab

Point = tuple[float, float]
BLACK, WHITE, GUIDE = "#000000", "#ffffff", "#9a9a9a"
DARK = "#2b2b33"  # the outline of the pictures on the cover


@dataclass(frozen=True)
class Shape:
    """A line through points: an outline, a filled shape or both. ``width`` is in points."""

    points: tuple[Point, ...]
    closed: bool = False
    width: float = 1.0  # 0 for no outline
    fill: str | None = None
    stroke: str = BLACK
    dash: tuple[float, float] | None = None


@dataclass(frozen=True)
class Disc:
    """A filled circle: the dots a child traces, start dots and eyes."""

    x: float
    y: float
    r: float
    fill: str = BLACK
    stroke: str = BLACK
    width: float = 0.0


@dataclass(frozen=True)
class Word:
    """One line of ordinary type on a baseline."""

    x: float
    y: float
    text: str
    size: float
    style: str = "regular"
    align: str = "left"
    fill: str = BLACK


Op = Shape | Disc | Word


# ------------------------------------------------------------------------------------------ curves

def arc(cx: float, cy: float, rx: float, ry: float | None = None, start: float = 0.0, end: float = 360.0,
        step: float = 5.0) -> list[Point]:
    """Points on an ellipse. Angles are in degrees, 0 to the right and 90 straight up, as on a clock drawn by hand."""
    ry = rx if ry is None else ry
    count = max(2, int(math.ceil(abs(end - start) / step)))
    return [(cx + rx * math.cos(math.radians(start + (end - start) * k / count)),
             cy - ry * math.sin(math.radians(start + (end - start) * k / count))) for k in range(count + 1)]


def bend(points: Sequence[Point], closed: bool = False, steps: int = 10) -> list[Point]:
    """A smooth curve through the points (Catmull-Rom)."""
    pts = list(points)
    n = len(pts)
    if n < 3:
        return pts
    out: list[Point] = []
    for i in range(n if closed else n - 1):
        p0 = pts[(i - 1) % n] if closed or i else pts[0]
        p1, p2 = pts[i], pts[(i + 1) % n]
        p3 = pts[(i + 2) % n] if closed or i + 2 < n else pts[-1]
        for k in range(steps):
            t = k / steps
            out.append(tuple(0.5 * (2 * b + (c - a) * t + (2 * a - 5 * b + 4 * c - d) * t * t
                                    + (3 * b - a - 3 * c + d) * t ** 3)
                             for a, b, c, d in zip(p0, p1, p2, p3)))  # type: ignore[arg-type]
    if not closed:
        out.append(pts[-1])
    return out


def round_rect(x: float, y: float, w: float, h: float, r: float) -> list[Point]:
    r = min(r, w / 2, h / 2)
    return (arc(x + w - r, y + r, r, r, 90, 0, 15) + arc(x + w - r, y + h - r, r, r, 0, -90, 15)
            + arc(x + r, y + h - r, r, r, -90, -180, 15) + arc(x + r, y + r, r, r, 180, 90, 15))


def star_points(cx: float, cy: float, r: float, inner: float = 0.45, points: int = 5) -> list[Point]:
    return [(cx + (r if k % 2 == 0 else r * inner) * math.sin(math.pi * k / points),
             cy - (r if k % 2 == 0 else r * inner) * math.cos(math.pi * k / points)) for k in range(2 * points)]


def heart_points(cx: float, cy: float, r: float, count: int = 48) -> list[Point]:
    """A heart about ``2r`` wide, starting at the dip in the middle and going down the left side first."""
    out = []
    for k in range(count + 1):
        t = -2 * math.pi * k / count
        x = 16 * math.sin(t) ** 3
        y = 13 * math.cos(t) - 5 * math.cos(2 * t) - 2 * math.cos(3 * t) - math.cos(4 * t)
        out.append((cx + x / 16 * r, cy - y / 16 * r))
    return out


# ------------------------------------------------------------------------------------------ paths

def length(points: Sequence[Point]) -> float:
    return sum(math.dist(a, b) for a, b in zip(points, points[1:]))


def along(points: Sequence[Point], distance: float) -> tuple[float, float, float]:
    """(x, y, direction in radians) at a distance from the start of a line."""
    left = max(0.0, distance)
    for a, b in zip(points, points[1:]):
        d = math.dist(a, b)
        if d and left <= d:
            t = left / d
            return a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, math.atan2(b[1] - a[1], b[0] - a[0])
        left -= d
    a, b = next(((p, q) for p, q in zip(points[-2::-1], points[:0:-1]) if p != q), (points[0], points[-1]))
    return points[-1][0], points[-1][1], math.atan2(b[1] - a[1], b[0] - a[0])


def spaced(points: Sequence[Point], step: float) -> list[Point]:
    """Points at even distances along a line, always with its first and its last point."""
    total = length(points)
    if total == 0:
        return [points[0]]
    count = max(1, round(total / step))
    out: list[Point] = []
    walked, k = 0.0, 0
    for a, b in zip(points, points[1:]):
        d = math.dist(a, b)
        while k <= count and k * total / count <= walked + d + 1e-9:
            t = (k * total / count - walked) / d if d else 0.0
            out.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
            k += 1
        walked += d
    if len(out) <= count:
        out.append(tuple(points[-1]))  # type: ignore[arg-type]
    return out


# ------------------------------------------------------------------------------------------ pictures

class Pic:
    """One picture, drawn on a square of about 100 x 100 with its colors. Later shapes cover earlier ones."""

    def __init__(self) -> None:
        self.ops: list[Op] = []

    def shape(self, points: Iterable[Point], fill: str | None = WHITE, w: float = 1.0) -> Pic:
        self.ops.append(Shape(tuple(points), True, w, fill))
        return self

    def blob(self, points: Sequence[Point], fill: str | None = WHITE, w: float = 1.0) -> Pic:
        return self.shape(bend(points, True), fill, w)

    def oval(self, cx: float, cy: float, rx: float, ry: float | None = None, fill: str | None = WHITE,
             w: float = 1.0, turn: float = 0.0) -> Pic:
        pts = arc(cx, cy, rx, ry)[:-1]
        return self.shape(turned(pts, cx, cy, turn) if turn else pts, fill, w)

    def box(self, x: float, y: float, bw: float, bh: float, fill: str | None = WHITE, r: float = 0.0,
            w: float = 1.0) -> Pic:
        return self.shape(round_rect(x, y, bw, bh, r) if r else [(x, y), (x + bw, y), (x + bw, y + bh), (x, y + bh)],
                          fill, w)

    def line(self, *points: Point, w: float = 1.0) -> Pic:
        self.ops.append(Shape(tuple(points), False, w))
        return self

    def curve(self, *points: Point, w: float = 1.0) -> Pic:
        return self.line(*bend(points), w=w)

    def arc(self, cx: float, cy: float, rx: float, ry: float, start: float, end: float, w: float = 1.0) -> Pic:
        return self.line(*arc(cx, cy, rx, ry, start, end), w=w)

    def dot(self, x: float, y: float, r: float = 2.0) -> Pic:
        self.ops.append(Disc(x, y, r))
        return self

    def eyes(self, x: float, y: float, gap: float, r: float = 2.2) -> Pic:
        return self.dot(x - gap / 2, y, r).dot(x + gap / 2, y, r)

    def smile(self, x: float, y: float, r: float, w: float = 0.9) -> Pic:
        return self.arc(x, y - r * 0.55, r, r, 215, 325, w)

    def add(self, other: Pic, dx: float = 0.0, dy: float = 0.0, scale: float = 1.0, flip: bool = False) -> Pic:
        self.ops += [moved(op, dx, dy, scale, flip) for op in other.ops]
        return self


def turned(points: Iterable[Point], cx: float, cy: float, degrees: float) -> list[Point]:
    a = math.radians(degrees)
    return [(cx + (x - cx) * math.cos(a) - (y - cy) * math.sin(a), cy + (x - cx) * math.sin(a) + (y - cy) * math.cos(a))
            for x, y in points]


def moved(op: Op, dx: float, dy: float, scale: float = 1.0, flip: bool = False) -> Op:
    """The same ink, scaled and then moved. Line widths stay as they are."""
    sx = -scale if flip else scale
    if isinstance(op, Shape):
        return replace(op, points=tuple((x * sx + dx, y * scale + dy) for x, y in op.points))
    if isinstance(op, Disc):
        return replace(op, x=op.x * sx + dx, y=op.y * scale + dy, r=op.r * scale)
    return replace(op, x=op.x * sx + dx, y=op.y * scale + dy, size=op.size * scale)


def bounds(ops: Iterable[Op], measure: Callable[[Word], float] | None = None) -> tuple[float, float, float, float] | None:
    xs: list[float] = []
    ys: list[float] = []
    for op in ops:
        if isinstance(op, Shape):
            pad = op.width / 2
            for x, y in op.points:
                xs += (x - pad, x + pad)
                ys += (y - pad, y + pad)
        elif isinstance(op, Disc):
            r = op.r + op.width / 2
            xs += (op.x - r, op.x + r)
            ys += (op.y - r, op.y + r)
        else:
            width = measure(op) if measure else len(op.text) * op.size * 0.6
            left = op.x - {"left": 0.0, "center": width / 2, "right": width}[op.align]
            xs += (left, left + width)
            ys += (op.y - op.size * 0.8, op.y + op.size * 0.25)
    return (min(xs), min(ys), max(xs), max(ys)) if xs else None


def place(pic: Pic, x: float, y: float, w: float, h: float, *, line: float = 1.8, color: bool = False,
          align: str = "middle") -> list[Op]:
    """The picture as big as fits in a box, centered in it. ``align`` "bottom" stands it on the box's lower edge.
    ``line`` is the outline's width in points, however big the picture is."""
    box = bounds([replace(op, width=0.0) if isinstance(op, Shape) else op for op in pic.ops])
    if box is None:
        return []
    w, h, x, y = w - line, h - line, x + line / 2, y + line / 2
    scale = min(w / max(box[2] - box[0], 1e-6), h / max(box[3] - box[1], 1e-6))
    dx = x + (w - (box[2] - box[0]) * scale) / 2 - box[0] * scale
    spare = h - (box[3] - box[1]) * scale
    dy = y + (spare if align == "bottom" else spare / 2) - box[1] * scale
    out: list[Op] = []
    for op in pic.ops:
        op = moved(op, dx, dy, scale)
        ink = DARK if color else BLACK
        if isinstance(op, Shape):
            op = replace(op, width=op.width * line, stroke=ink, fill=op.fill if color or op.fill is None else WHITE)
        elif isinstance(op, Disc):
            op = replace(op, fill=ink, stroke=ink)
        out.append(op)
    return out


# ------------------------------------------------------------------------------------------ PDF

def draw_pdf(canvas, ops: Iterable[Op], page_height: float, family: FontFamily, dx: float = 0.0,
             dy: float = 0.0, *, gray: bool = True) -> None:
    """Draw on a ReportLab canvas, moved by (dx, dy). ``gray`` writes true greys, as a black-and-white book needs."""
    from reportlab.lib.colors import HexColor

    register_reportlab(family)

    def paint(value: str, stroke: bool) -> None:
        if gray:
            level = int(value[1:3], 16) / 255
            (canvas.setStrokeGray if stroke else canvas.setFillGray)(level)
        else:
            (canvas.setStrokeColor if stroke else canvas.setFillColor)(HexColor(value))

    canvas.saveState()
    canvas.setLineJoin(1)
    canvas.setLineCap(1)
    for op in ops:
        if isinstance(op, Word):
            paint(op.fill, False)
            canvas.setFont(family.rl_name(op.style if op.style in ("bold", "italic") else "regular"), op.size)
            draw = {"left": canvas.drawString, "center": canvas.drawCentredString,
                    "right": canvas.drawRightString}[op.align]
            draw(op.x + dx, page_height - op.y - dy, op.text)
            continue
        if isinstance(op, Disc):
            paint(op.fill, False)
            if op.width:
                paint(op.stroke, True)
                canvas.setLineWidth(op.width)
            canvas.circle(op.x + dx, page_height - op.y - dy, op.r, stroke=1 if op.width else 0, fill=1)
            continue
        if op.width:
            paint(op.stroke, True)
            canvas.setLineWidth(op.width)
            canvas.setDash(list(op.dash) if op.dash else [])
        if op.fill is not None:
            paint(op.fill, False)
        path = canvas.beginPath()
        path.moveTo(op.points[0][0] + dx, page_height - op.points[0][1] - dy)
        for x, y in op.points[1:]:
            path.lineTo(x + dx, page_height - y - dy)
        if op.closed:
            path.close()
        canvas.drawPath(path, stroke=1 if op.width else 0, fill=1 if op.fill is not None else 0)
    canvas.setDash([])
    canvas.restoreState()
