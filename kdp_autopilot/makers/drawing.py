"""A tiny page drawing for puzzle and journal pages, with a PDF renderer (ReportLab) and a picture renderer (Pillow).

Coordinates are points (1/72 inch) from the top-left corner of the page, y pointing down, so the same
drawing makes the print PDF page and the small preview on screen. Text is drawn with the app's embedded
TrueType font, never with a standard PDF font, so KDP's "fonts embedded" rule always holds.

Item types:

* ``Line`` - a straight line (optionally dashed, grey and with round ends, for answer highlights).
* ``Rect`` - a rectangle outline, optionally filled with grey.
* ``Dot``  - a small filled circle (dot-grid pages).
* ``Ring`` - a circle outline (check circles, day circles).
* ``Text`` - one line of text on a baseline, aligned left, centre or right.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
from typing import Union

from PIL import Image, ImageDraw, ImageFont

from kdp_autopilot.production.fonts import FontFamily, register_reportlab


@dataclass(frozen=True)
class Line:
    x1: float
    y1: float
    x2: float
    y2: float
    width: float = 0.75
    gray: float = 0.0  # 0 is black, 1 is white
    dash: tuple[float, float] | None = None
    round_cap: bool = False


@dataclass(frozen=True)
class Rect:
    x: float
    y: float
    w: float
    h: float
    width: float = 0.75
    gray: float = 0.0
    fill: float | None = None  # grey level of the fill, or None for an outline only
    stroke: bool = True


@dataclass(frozen=True)
class Dot:
    x: float
    y: float
    r: float
    gray: float = 0.0


@dataclass(frozen=True)
class Ring:
    x: float
    y: float
    r: float
    width: float = 0.75
    gray: float = 0.0


@dataclass(frozen=True)
class Text:
    x: float
    y: float  # baseline
    text: str
    size: float
    style: str = "regular"  # regular / bold / italic
    align: str = "left"  # left / center / right
    gray: float = 0.0


Item = Union[Line, Rect, Dot, Ring, Text]


@dataclass
class Drawing:
    """One page (or one part of a page): its size in points and what to draw."""

    width: float
    height: float
    items: list[Item] = field(default_factory=list)

    def add(self, *items: Item) -> None:
        self.items.extend(items)

    def shifted(self, dx: float, dy: float) -> list[Item]:
        return [shift(item, dx, dy) for item in self.items]


def shift(item: Item, dx: float, dy: float) -> Item:
    if isinstance(item, Line):
        return Line(item.x1 + dx, item.y1 + dy, item.x2 + dx, item.y2 + dy, item.width, item.gray, item.dash,
                    item.round_cap)
    if isinstance(item, Rect):
        return Rect(item.x + dx, item.y + dy, item.w, item.h, item.width, item.gray, item.fill, item.stroke)
    if isinstance(item, Dot):
        return Dot(item.x + dx, item.y + dy, item.r, item.gray)
    if isinstance(item, Ring):
        return Ring(item.x + dx, item.y + dy, item.r, item.width, item.gray)
    return Text(item.x + dx, item.y + dy, item.text, item.size, item.style, item.align, item.gray)


def scaled(items: list[Item], factor: float) -> list[Item]:
    """Every item made ``factor`` times bigger or smaller around the top-left corner (for answer thumbnails)."""
    out: list[Item] = []
    for i in items:
        if isinstance(i, Line):
            out.append(Line(i.x1 * factor, i.y1 * factor, i.x2 * factor, i.y2 * factor, max(i.width * factor, 0.3),
                            i.gray, None if i.dash is None else (i.dash[0] * factor, i.dash[1] * factor),
                            i.round_cap))
        elif isinstance(i, Rect):
            out.append(Rect(i.x * factor, i.y * factor, i.w * factor, i.h * factor, max(i.width * factor, 0.3),
                            i.gray, i.fill, i.stroke))
        elif isinstance(i, Dot):
            out.append(Dot(i.x * factor, i.y * factor, max(i.r * factor, 0.3), i.gray))
        elif isinstance(i, Ring):
            out.append(Ring(i.x * factor, i.y * factor, i.r * factor, max(i.width * factor, 0.3), i.gray))
        else:
            out.append(Text(i.x * factor, i.y * factor, i.text, i.size * factor, i.style, i.align, i.gray))
    return out


def bounds(items: list[Item], family: FontFamily | None = None) -> tuple[float, float, float, float] | None:
    """(left, top, right, bottom) of everything drawn. Text is measured with the font when one is given."""
    xs: list[float] = []
    ys: list[float] = []
    for i in items:
        if isinstance(i, Line):
            pad = i.width / 2
            xs += [min(i.x1, i.x2) - pad, max(i.x1, i.x2) + pad]
            ys += [min(i.y1, i.y2) - pad, max(i.y1, i.y2) + pad]
        elif isinstance(i, Rect):
            pad = i.width / 2 if i.stroke else 0
            xs += [i.x - pad, i.x + i.w + pad]
            ys += [i.y - pad, i.y + i.h + pad]
        elif isinstance(i, (Dot, Ring)):
            pad = i.width / 2 if isinstance(i, Ring) else 0
            xs += [i.x - i.r - pad, i.x + i.r + pad]
            ys += [i.y - i.r - pad, i.y + i.r + pad]
        else:
            width = text_width(i.text, i.size, i.style, family) if family else len(i.text) * i.size * 0.6
            left = {"left": i.x, "center": i.x - width / 2, "right": i.x - width}[i.align]
            xs += [left, left + width]
            ys += [i.y - i.size * 0.8, i.y + i.size * 0.25]
    if not xs:
        return None
    return min(xs), min(ys), max(xs), max(ys)


def text_width(text: str, size: float, style: str, family: FontFamily) -> float:
    from reportlab.pdfbase.pdfmetrics import stringWidth

    register_reportlab(family)
    return stringWidth(text, family.rl_name(style if style in ("bold", "italic") else "regular"), size)


def fit_size(text: str, size: float, minimum: float, width: float, style: str, family: FontFamily) -> float:
    """The biggest font size, from ``size`` down to ``minimum``, at which ``text`` fits in ``width``."""
    while size > minimum and text_width(text, size, style, family) > width:
        size -= 0.5
    return size


# ------------------------------------------------------------------------------------------ PDF

def draw_pdf(canvas, items: list[Item], page_height: float, family: FontFamily, dx: float = 0.0,
             dy: float = 0.0) -> None:
    """Draw the items on a ReportLab canvas. ``dx``/``dy`` move them (top-left based) before drawing."""
    register_reportlab(family)
    canvas.saveState()
    canvas.setLineJoin(1)

    def py(y: float) -> float:
        return page_height - (y + dy)

    for i in items:
        if isinstance(i, Line):
            canvas.setStrokeGray(i.gray)
            canvas.setLineWidth(i.width)
            canvas.setLineCap(1 if i.round_cap else 0)
            canvas.setDash(list(i.dash) if i.dash else [])
            canvas.line(i.x1 + dx, py(i.y1), i.x2 + dx, py(i.y2))
            canvas.setDash([])
        elif isinstance(i, Rect):
            canvas.setLineWidth(i.width)
            canvas.setStrokeGray(i.gray)
            if i.fill is not None:
                canvas.setFillGray(i.fill)
            canvas.rect(i.x + dx, py(i.y + i.h), i.w, i.h, stroke=1 if i.stroke else 0,
                        fill=1 if i.fill is not None else 0)
        elif isinstance(i, Dot):
            canvas.setFillGray(i.gray)
            canvas.circle(i.x + dx, py(i.y), i.r, stroke=0, fill=1)
        elif isinstance(i, Ring):
            canvas.setLineWidth(i.width)
            canvas.setStrokeGray(i.gray)
            canvas.circle(i.x + dx, py(i.y), i.r, stroke=1, fill=0)
        else:
            canvas.setFillGray(i.gray)
            canvas.setFont(family.rl_name(i.style if i.style in ("bold", "italic") else "regular"), i.size)
            x, y = i.x + dx, py(i.y)
            if i.align == "center":
                canvas.drawCentredString(x, y, i.text)
            elif i.align == "right":
                canvas.drawRightString(x, y, i.text)
            else:
                canvas.drawString(x, y, i.text)
    canvas.restoreState()


# ------------------------------------------------------------------------------------------ picture

@lru_cache(maxsize=64)
def _font(path: str, size_px: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(path, max(size_px, 4))


def render_png(items: list[Item], width: float, height: float, family: FontFamily, width_px: int = 360,
               supersample: int = 2) -> Image.Image:
    """A greyscale picture of the items, ``width_px`` wide, for the screen and for tests."""
    scale = width_px / width * supersample
    size = (max(int(round(width * scale)), 1), max(int(round(height * scale)), 1))
    image = Image.new("L", size, 255)
    draw = ImageDraw.Draw(image)

    def g(value: float) -> int:
        return int(round(255 * value))

    def w(value: float) -> int:
        return max(int(round(value * scale)), 1)

    for i in items:
        if isinstance(i, Line):
            draw.line([(i.x1 * scale, i.y1 * scale), (i.x2 * scale, i.y2 * scale)], fill=g(i.gray), width=w(i.width))
            if i.round_cap:
                r = i.width * scale / 2
                for x, y in ((i.x1, i.y1), (i.x2, i.y2)):
                    draw.ellipse([x * scale - r, y * scale - r, x * scale + r, y * scale + r], fill=g(i.gray))
        elif isinstance(i, Rect):
            box = [i.x * scale, i.y * scale, (i.x + i.w) * scale, (i.y + i.h) * scale]
            draw.rectangle(box, fill=None if i.fill is None else g(i.fill),
                           outline=g(i.gray) if i.stroke else None, width=w(i.width) if i.stroke else 0)
        elif isinstance(i, Dot):
            r = max(i.r * scale, 1)
            draw.ellipse([i.x * scale - r, i.y * scale - r, i.x * scale + r, i.y * scale + r], fill=g(i.gray))
        elif isinstance(i, Ring):
            r = i.r * scale
            draw.ellipse([i.x * scale - r, i.y * scale - r, i.x * scale + r, i.y * scale + r], outline=g(i.gray),
                         width=w(i.width))
        else:
            path = {"bold": family.bold, "italic": family.italic}.get(i.style, family.regular)
            font = _font(str(path), int(round(i.size * scale)))
            anchor = {"left": "ls", "center": "ms", "right": "rs"}[i.align]
            draw.text((i.x * scale, i.y * scale), i.text, fill=g(i.gray), font=font, anchor=anchor)
    if supersample > 1:
        image = image.resize((max(size[0] // supersample, 1), max(size[1] // supersample, 1)), Image.LANCZOS)
    return image
