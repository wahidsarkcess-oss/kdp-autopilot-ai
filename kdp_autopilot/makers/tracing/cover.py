"""Covers of the tracing books: a bright front with the book's own pictures and lettering, and a back that shows three
of its pages.

The cover is drawn as vectors on one sheet and then turned into the picture KDP gets, so the thumbnail in the app, the
front cover file and the printed cover are the same drawing.
"""

from __future__ import annotations

import io
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from PIL import Image
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas

from kdp_autopilot.makers.tracing import letters as lt
from kdp_autopilot.makers.tracing.ink import (
    DARK,
    WHITE,
    Disc,
    Op,
    Shape,
    Word,
    arc,
    bend,
    draw_pdf,
    moved,
    place,
    round_rect,
    star_points,
)
from kdp_autopilot.makers.tracing.pages import (
    Area,
    PageFn,
    family,
    guides,
    lines_of,
    measure,
    text_block,
    wrap_round,
)
from kdp_autopilot.makers.tracing.pictures import picture
from kdp_autopilot.makers.tracing.plans import Preset
from kdp_autopilot.production.cover import CoverDesign, CoverResult, _spine_panel
from kdp_autopilot.production.fonts import register_reportlab
from kdp_autopilot.production.kdp_specs import POINTS_PER_INCH, Box, CoverGeometry, KdpSpec, barcode_box
from kdp_autopilot.production.page_images import picture_of

PT = POINTS_PER_INCH


@dataclass(frozen=True)
class Look:
    key: str
    label: str
    sky: str  # the background
    glow: str  # a lighter shape on it
    hill: str
    title: str  # inside the lettering
    badge: str


LOOKS: dict[str, Look] = {k.key: k for k in (
    Look("sky", "Sky blue", "#8fd3f7", "#b9e4fb", "#8fd68a", "#ffd84d", "#ff7d6e"),
    Look("sun", "Sunny yellow", "#ffd95c", "#ffe795", "#7ccf86", "#ff7d6e", "#4f9fe0"),
    Look("grape", "Purple", "#c3a6f0", "#d8c4f7", "#8fd68a", "#ffd84d", "#ff7d6e"),
    Look("leaf", "Fresh green", "#9fe0a4", "#c0ecc2", "#5cba74", "#ffd84d", "#4f9fe0"),
    Look("berry", "Raspberry pink", "#ffa9c3", "#ffc7d8", "#8fd68a", "#ffe066", "#7a6be0"),
)}


def get_look(key: str) -> Look:
    if key not in LOOKS:
        raise ValueError(f"Unknown cover color '{key}'")
    return LOOKS[key]


def _color(name: str, x: float, y: float, w: float, h: float, line: float, align: str = "middle") -> list[Op]:
    return place(picture(name), x, y, w, h, line=line, color=True, align=align)


def _title(text: str, x: float, y: float, w: float, h: float, look: Look, u: float) -> tuple[list[Op], float]:
    """The title in round lettering with a dark and a white edge, as big as fits. Returns the y under it."""
    series, colon, name = (part.strip() for part in text.partition(":"))
    if colon and series and name and lt.can_write(text) and h > 140 * u:  # "Series: Name" on lines of their own
        first, under = _title(series, x, y, w, 58 * u, look, u)
        rest, under = _title(name, x, under + 7 * u, w, h - (under + 7 * u - y), look, u)
        return first + rest, under
    size = 92.0 * u
    if not lt.can_write(text):  # a letter the app's alphabet lacks: ordinary heavy type
        while size > 14:
            rows = lines_of(text, w, size, "bold")
            if len(rows) <= 4 and len(rows) * size * 1.15 <= h:
                break
            size -= 2
        return [Word(x + w / 2, y + size * (0.85 + 1.15 * k), row, size, "bold", "center", DARK) for k, row in enumerate(rows)], \
            y + size * 1.15 * len(rows)
    leading = 1.58
    while size > 14:
        rows = wrap_round(text, size, w)
        leading = 1.72 if any(c in "gjpqy" for row in rows[:-1] for c in row) else 1.58  # room for the tails
        if rows and len(rows) <= 4 and size * (1.0 + leading * (len(rows) - 1) + 0.4) <= h:
            break
        size -= 2 * u
    ops: list[Op] = []
    for layer in range(2):
        for k, row in enumerate(rows):
            base = y + size * (1.1 + leading * k)
            if layer == 0:
                ops += lt.solid(row, x + w / 2, base, size, 0.17, align="center", fill=WHITE, outline=WHITE, edge=size * 0.085)
            else:
                ops += lt.solid(row, x + w / 2, base, size, 0.17, align="center", fill=look.title, outline=DARK, edge=size * 0.035)
    tail = any(c in "gjpqy" for c in rows[-1])
    return ops, y + size * (1.1 + leading * (len(rows) - 1) + (0.62 if tail else 0.22))


def front(design: CoverDesign, preset: Preset, look: Look, w: float, h: float, bleed: float) -> list[Op]:
    """The front panel, ``w`` x ``h`` points, with ``bleed`` more ink on its outer three sides (x runs from 0 at the
    spine)."""
    u = min(w / 612, h / 792)
    ops: list[Op] = [Shape(((0, -bleed), (w + bleed, -bleed), (w + bleed, h + bleed), (0, h + bleed)), True, 0, look.sky)]
    ops.append(Shape(tuple(arc(w * 0.5, h * 0.5, w * 0.47, h * 0.3)), True, 0, look.glow))
    ground = h * 0.735
    hill = bend([(0, ground + 30 * u), (w * 0.28, ground - 16 * u), (w * 0.62, ground + 16 * u), (w + 40, ground - 24 * u)])
    ops.append(Shape((*hill, (w + bleed + 40, h + bleed), (0, h + bleed)), True, 0, look.hill))
    margin = 40 * u
    more, y = _title(design.title, margin, 32 * u, w - 2 * margin, h * 0.37, look, u)
    ops += more
    if design.subtitle:
        size = 15.5 * u
        while True:
            rows = lines_of(design.subtitle, w * 0.72, size, "bold")
            if len(rows) <= 3 or size < 8:
                break
            size -= 0.5
        ph = len(rows) * size * 1.35 + 16 * u
        wide = max(_width(r, size) for r in rows) + 40 * u
        ops.append(Shape(tuple(round_rect((w - wide) / 2, y + 6 * u, wide, ph, 16 * u)), True, 0, WHITE))
        for k, row in enumerate(rows):
            ops.append(Word(w / 2, y + 6 * u + 8 * u + size * (0.95 + 1.35 * k), row, size, "bold", "center", DARK))
        y += ph + 6 * u
    # The big picture in the middle, its friends around it, all standing on the hill.
    hero, *friends = preset.pictures
    space = ground - y
    big = min(space * 1.12, w * 0.46)
    foot = ground + 34 * u
    line = 3.4 * u
    low = foot + h * 0.02
    column = low - y - 14 * u
    near = min(w * 0.27, column * 0.56)
    far = min(w * 0.19, column - near - 6 * u)
    for name, sx, bottom, s in zip(friends, (0.155, 0.845, 0.13, 0.87), (low, low, low - near - 6 * u, low - near - 6 * u),
                                   (near, near, far, far)):
        ops += _color(name, w * sx - s / 2, bottom - s, s, s, line * 0.85, "bottom")
    ops += _color(hero, w / 2 - big / 2, foot - big + 4 * u, big, big, line, "bottom")
    # A card with writing lines, so a buyer sees at once what the child does inside.
    card = Area(w * 0.075, h * 0.815, w * 0.7, h * 0.105)
    ops.append(Shape(tuple(round_rect(card.x, card.y, card.w, card.h, 16 * u)), True, 2.6 * u, WHITE, DARK))
    if preset.sample:
        tall = card.h * 0.52
        base = card.y + card.h * 0.69
        ops += guides(card.x + 14 * u, card.w - 28 * u, base, tall, tail=False)
        copies = 3 if len(preset.sample) <= 2 else 2
        slot = (card.w - 28 * u) / copies
        for k in range(copies):
            x = card.x + 14 * u + slot * k + (slot - lt.text_width(preset.sample, tall)) / 2
            for _, strokes in lt.pen(preset.sample, x, base, tall):
                ops += lt.dotted(strokes, max(4.0, tall * 0.095), 1.7 * u, gray=DARK)
    else:
        for row, d in ((0.33, 0.13), (0.72, 0.1)):
            pts = [(card.x + 26 * u + (card.w - 52 * u) * t / 60, card.y + card.h * row + card.h * d * _sin(t / 60 * (3 if row < 0.5 else 5)))
                   for t in range(61)]
            ops += lt.dotted([[pts]], 7 * u, 2.1 * u, gray=DARK)
            ops += lt.start_dot(*pts[0], 5.5 * u)
    # The ages, on a badge at the corner of the card.
    r = 46 * u
    bx, by = w - margin - r * 0.72, card.y + card.h / 2
    ops.append(Shape(tuple(star_points(bx, by, r * 1.18, 0.86, 14)), True, 2.6 * u, look.badge, DARK))
    ops.append(Word(bx, by - 9 * u, "AGES", 12.5 * u, "bold", "center", WHITE))
    low, high = preset.ages
    ops += lt.solid(f"{low}-{high}", bx, by + 20 * u, 24 * u, 0.2, align="center", fill=WHITE)
    size = 17 * u
    author = design.author
    while _width(author, size) > w * 0.8 and size > 7:
        size -= 0.5
    ops.append(Word(w / 2, h - 34 * u, author, size, "bold", "center", DARK))
    return ops


def _sin(turns: float) -> float:
    return math.sin(2 * math.pi * turns)


def _width(text: str, size: float) -> float:
    return measure(text, size, "bold")


def _small(ops: Sequence[Op], scale: float, dx: float, dy: float) -> list[Op]:
    """A page made smaller, its lines too."""
    out = []
    for op in ops:
        op = moved(op, dx, dy, scale)
        out.append(replace(op, width=op.width * scale) if isinstance(op, (Shape, Disc)) else op)
    return out


def back(design: CoverDesign, look: Look, samples: Sequence[PageFn], w: float, h: float, bleed: float, barcode_top: float,
         ) -> tuple[list[Op], bool]:
    """The back panel (x runs from 0 at the outer edge) and whether all its words fit above the barcode."""
    u = min(w / 612, h / 792)
    ops: list[Op] = [Shape(((-bleed, -bleed), (w, -bleed), (w, h + bleed), (-bleed, h + bleed)), True, 0, look.sky)]
    hill = bend([(-40, h * 0.8), (w * 0.3, h * 0.765), (w * 0.7, h * 0.8), (w, h * 0.775)])
    ops.append(Shape((*hill, (w, h + bleed), (-bleed - 40, h + bleed)), True, 0, look.hill))
    margin = 44 * u
    panel = Area(margin, 44 * u, w - 2 * margin, h * 0.3)
    size = 17 * u
    paragraphs = [p.strip() for p in design.back_text.split("\n") if p.strip()]
    while True:
        need = sum(len(lines_of(p, panel.w - 44 * u, size)) * size * 1.45 + size * 0.5 for p in paragraphs)
        if need <= panel.h - 28 * u or size <= 7:
            break
        size -= 0.25
    fits = need <= panel.h - 28 * u
    ops.append(Shape(tuple(round_rect(panel.x, panel.y, panel.w, panel.h, 18 * u)), True, 2.6 * u, WHITE, DARK))
    y = panel.y + 14 * u + (panel.h - 28 * u - need) / 2 + size
    for text in paragraphs:
        more, y = text_block(text, panel.x + 22 * u, y, panel.w - 44 * u, size, align="center", leading=1.45, fill=DARK)
        ops += [op for op in more if op.y <= panel.bottom - 6 * u]  # type: ignore[union-attr]
        y += size * 0.5
    # Three pages from the book, a little smaller than life.
    page_w, page_h = 540.0, 720.0
    count = len(samples)
    gap = 16 * u
    each = (panel.w - gap * (count - 1)) / count
    scale = min((each - 14 * u) / page_w, (h * 0.33) / page_h)
    top = panel.bottom + 26 * u
    for k, draw in enumerate(samples):
        x = panel.x + k * (each + gap) + (each - page_w * scale) / 2
        drop = 14 * u if k == 1 else 0
        ops.append(Shape(tuple(round_rect(x - 6 * u, top + drop - 6 * u, page_w * scale + 12 * u, page_h * scale + 12 * u, 6 * u)), True,
                         2.0 * u, WHITE, DARK))
        ops += _small(draw(page_w, page_h), scale, x, top + drop)
    s = min(h - barcode_top, h * 0.2) * 0.98
    ops += _color("pencil", margin, h - s - 34 * u, s, s, 3.0 * u, "bottom")
    return ops, fits


def _sheet(parts: Sequence[tuple[Sequence[Op], float, float]], width: float, height: float) -> bytes:
    """One vector PDF page with several drawings on it, each moved by (dx, dy)."""
    register_reportlab(family())
    out = io.BytesIO()
    c = Canvas(out, pagesize=(width, height), pageCompression=1, initialFontName=family().rl_name(), invariant=1)
    for ops, dx, dy in parts:
        draw_pdf(c, ops, height, family(), dx, dy, gray=False)
    c.showPage()
    c.save()
    return out.getvalue()


def front_image(design: CoverDesign, preset: Preset, look: Look, width_in: float, height_in: float, width_px: int) -> Image.Image:
    w, h = width_in * PT, height_in * PT
    data = _sheet([(front(design, preset, look, w, h, 9.0), 0, 0)], w, h)
    return picture_of(data, width_px)


def png(image: Image.Image, dpi: int = 72) -> bytes:
    out = io.BytesIO()
    image.save(out, format="PNG", dpi=(dpi, dpi))
    return out.getvalue()


def front_png(design: CoverDesign, preset: Preset, look: Look, spec: KdpSpec, width_in: float, height_in: float) -> bytes:
    dpi = spec.min_image_dpi
    return png(front_image(design, preset, look, width_in, height_in, round(width_in * dpi)), dpi)


def render_full_cover(path: Path, design: CoverDesign, preset: Preset, look: Look, samples: Sequence[Callable], spec: KdpSpec,
                      geometry: CoverGeometry) -> CoverResult:
    dpi = spec.min_image_dpi
    width, height, bleed = geometry.width * PT, geometry.height * PT, geometry.bleed * PT
    trim_h = geometry.trim.height_in * PT
    barcode = barcode_box(spec, geometry)
    behind, complete = back(design, look, samples, geometry.back.width * PT, trim_h, bleed,
                            (geometry.height - geometry.bleed - barcode.top) * PT)
    spine: Box = geometry.spine_box
    ground = [Shape(((0, 0), (width, 0), (width, height), (0, height)), True, 0, look.sky),
              Shape(((0, height * 0.78), (width, height * 0.78), (width, height), (0, height)), True, 0, look.hill)]
    face = front(design, preset, look, geometry.front.width * PT, trim_h, bleed)
    # The two panels first, then the spine over their joins.
    strip = [Shape(((spine.x * PT, 0), (spine.right * PT, 0), (spine.right * PT, height), (spine.x * PT, height)), True, 0, look.sky)]
    turf = bleed + trim_h * 0.774  # the hill runs on across the spine
    strip.append(Shape(((spine.x * PT, turf), (spine.right * PT, turf), (spine.right * PT, height), (spine.x * PT, height)), True, 0,
                       look.hill))
    data = _sheet([(ground, 0, 0), (behind, geometry.back.x * PT, bleed), (face, geometry.front.x * PT, bleed), (strip, 0, 0)],
                  width, height)
    image = picture_of(data, int(-(-geometry.width * dpi // 1)))
    notes = []
    if geometry.spine_text:
        box = (int(round(spine.x * dpi)), 0, int(round(spine.right * dpi)), image.height)
        _spine_panel(image, design.model_copy(update={"text_color": DARK}), family(), box, int(round(spec.spine_text_margin_in * dpi)))
    else:
        notes.append(f"No spine text: KDP allows it from {spec.spine_text_min_pages} pages and this book has {geometry.pages}.")
    if not complete:
        notes.append("The back-cover text was too long for its panel and was cut short.")
    notes.append("The barcode area on the back cover is left clear for KDP to print the barcode.")
    jpeg = io.BytesIO()
    image.save(jpeg, format="JPEG", quality=94, subsampling=0, dpi=(dpi, dpi))
    jpeg.seek(0)
    path.parent.mkdir(parents=True, exist_ok=True)
    register_reportlab(family())
    pdf = Canvas(str(path), pagesize=(width, height), pageCompression=1, initialFontName=family().rl_name(), invariant=1)
    pdf.setTitle(f"{design.title} - paperback cover")
    pdf.setAuthor(design.author)
    pdf.drawImage(ImageReader(jpeg), 0, 0, width=width, height=height)
    pdf.showPage()
    pdf.save()
    return CoverResult(path, geometry, image.size, min(image.width / geometry.width, image.height / geometry.height), complete,
                       tuple(notes))
