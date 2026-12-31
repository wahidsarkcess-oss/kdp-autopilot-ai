"""Covers that match a designed journal: the same plants and fonts, on a light or a dark ground.

Three layouts (a wreath around the title, flowers in two corners with a fine frame, a meadow under the title) in
every look. The full paperback cover is one picture at 300 dpi or more: the back with its words, the spine and
the front, with bleed. KDP's barcode corner on the back stays clear.
"""

from __future__ import annotations

import io
import math
import random
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas

from kdp_autopilot.makers.designed.book import fit_words
from kdp_autopilot.makers.designed.paint import Painter
from kdp_autopilot.makers.designed.sheet import LORA, Colors, Sheet, draw_image, font_name, register_fonts, wrap
from kdp_autopilot.makers.designed.themes import Theme, corner, meadow, sprig, wreath
from kdp_autopilot.production.cover import CoverDesign, CoverResult, _spine_panel
from kdp_autopilot.production.kdp_specs import POINTS_PER_INCH, Box, CoverGeometry, KdpSpec, barcode_box

PT = POINTS_PER_INCH
LAYOUTS = {"wreath": "Wreath around the title", "corners": "Flowers in two corners", "meadow": "Meadow under the title"}
PLAIN_LAYOUTS = {"wreath": "Compass ring around the title", "corners": "Map lines in two corners",
                 "meadow": "Ridges under the title"}  # the same layouts in a look without flowers
GROUNDS = {"light": "Light", "deep": "Dark"}
CREAM = "#fbf4e6"
SAFE = 0.42  # inches from the trim edge to the words


@dataclass(frozen=True)
class CoverLook:
    theme: Theme
    layout: str = "wreath"
    ground: str = "light"
    seed: int = 1

    def __post_init__(self) -> None:
        if self.layout not in LAYOUTS:
            raise ValueError(f"Unknown cover layout '{self.layout}'")
        if self.ground not in GROUNDS:
            raise ValueError(f"Unknown cover ground '{self.ground}'")

    @property
    def paper(self) -> str:
        return self.theme.deep if self.ground == "deep" else self.theme.tint

    @property
    def colors(self) -> Colors:
        t = self.theme
        if self.ground == "deep":
            return Colors(CREAM, CREAM, "#e6d3a3", t.deep, t.deep, "#e6d3a3", t.deep, plain=t.plain)
        return Colors(t.ink, t.accent, t.accent2, t.soft, t.soft2, t.rule, t.tint, plain=t.plain)


def _front_art(look: CoverLook, width: float, height: float, dpi: float, bleed: float) -> Image.Image:
    """The front panel without words. The page is ``width`` x ``height`` points, with bleed at the top, bottom and
    right."""
    theme = look.theme
    rng = random.Random(f"cover:{theme.key}:{look.layout}:{look.seed}")
    sheet = Painter(width, height, dpi, look.paper, theme.colors, opaque=look.ground == "deep")
    u = min(width, height * 0.72)
    cx = (width - bleed) / 2
    glow = theme.colors["petal"] if look.ground == "light" else _mix(theme.deep, "#ffffff", 0.12)
    if look.layout == "wreath":
        r = u * 0.395
        sheet.wash(glow, cx, height * 0.43, r * 1.05, r * 1.1, 0.26, 3)
        sheet.paint(wreath(theme, rng, cx, height * 0.43, r, r * 1.08, weight=1.12))
        sheet.paint(sprig(theme, rng, -4, height + 3, -0.55, u * 0.3, bend=-0.35, bloom=0.16, which=1))
        sheet.paint(sprig(theme, rng, width + 4, height + 3, -2.6, u * 0.3, bend=0.35, bloom=0.16))
    elif look.layout == "corners":
        sheet.wash(glow, cx, height * 0.46, width * 0.44, height * 0.26, 0.24, 5)
        sheet.paint(corner(theme, rng, width + 2, -2, u * 0.6, (-1, 1), blooms=4, big=0.3, reach_out=0.62))
        sheet.paint(corner(theme, rng, -2, height + 2, u * 0.6, (1, -1), blooms=4, big=0.3, reach_out=0.62))
    else:
        sheet.wash(glow, cx, height * 0.34, width * 0.42, height * 0.24, 0.26, 7)
        sheet.paint(meadow(theme, rng, width, height, height * 0.36))
        sheet.paint(corner(theme, rng, width + 2, -2, u * 0.36, (-1, 1), blooms=3))
        sheet.paint(sprig(theme, rng, -4, -3, 0.5, u * 0.28, bend=0.3, bloom=0.15, which=1))
    return sheet.image()


def _mix(a: str, b: str, amount: float) -> str:
    return "#" + "".join(f"{int(int(a[i:i + 2], 16) * (1 - amount) + int(b[i:i + 2], 16) * amount):02x}"
                         for i in (1, 3, 5))


def _front_words(look: CoverLook, design: CoverDesign, width: float, height: float, bleed: float) -> Sheet:
    """Title, subtitle and author, in points from the panel's top-left corner (bleed included)."""
    s = Sheet(width, height, look.colors, 20)
    u = min(width, height * 0.72)
    cx = (width - bleed) / 2
    inside = width - bleed - 2 * SAFE * PT
    if look.layout == "wreath":
        room, tall, middle, start = u * 0.53, u * 0.5, height * 0.43, u * 0.108
    elif look.layout == "corners":
        room, tall, middle, start = inside * 0.86, height * 0.25, height * 0.475, u * 0.13
    else:
        room, tall, middle, start = inside * 0.92, height * 0.24, height * 0.34, u * 0.128
    size, lines = fit_words(design.title, "regular", room, tall * 0.66, start, 13, 1.14)
    sub: list[str] = []
    sub_size = 0.0
    if design.subtitle:
        sub_size, sub = fit_words(design.subtitle, "italic", room * 0.94, tall * 0.42, min(size * 0.44, u * 0.036), 8,
                                  1.36)
    gap = size * 0.62 if sub else 0
    block = len(lines) * size * 1.14 + gap + len(sub) * sub_size * 1.36
    y = middle - block / 2 + size * 0.86
    k = s.k
    for line in lines:
        s.words(cx, y, line, size / k, "regular", look.colors.accent, "center")
        y += size * 1.14
    if sub:
        s.sprig(cx, y - size * 0.62)
        y += gap - size * 0.86 + sub_size
        for line in sub:
            s.words(cx, y, line, sub_size / k, "italic", look.colors.ink, "center")
            y += sub_size * 1.36
    author = u * 0.034
    foot = {"wreath": 0.905, "corners": 0.68, "meadow": 0.55}[look.layout] * height
    foot = max(foot, y + author * 1.6)
    s.words(cx, foot, design.author.upper(), author / k, "regular", look.colors.accent2, "center", inside * 0.72,
            author * 0.16 / k)
    return s


def _draw_front(look: CoverLook, design: CoverDesign, width_in: float, height_in: float, bleed_in: float,
                dpi: float) -> Image.Image:
    width, height, bleed = (width_in + bleed_in) * PT, (height_in + 2 * bleed_in) * PT, bleed_in * PT
    image = _front_art(look, width, height, dpi, bleed)
    scale = dpi / 72
    if look.layout != "wreath":
        _frame(image, look, width - bleed, height, bleed, scale)
    draw_image(image, _front_words(look, design, width, height, bleed).ops, 0, 0, scale)
    return image


def _frame(image: Image.Image, look: CoverLook, width: float, height: float, bleed: float, scale: float) -> None:
    """A fine line inside the cover edge, drawn only where no plant is, so the flowers seem to sit on top of it."""
    if look.layout == "meadow":
        return
    inset = 0.3 * PT
    box = [inset * scale, (bleed + inset) * scale, (width - inset) * scale, (height - bleed - inset) * scale]
    line = Image.new("L", image.size, 0)
    ImageDraw.Draw(line).rounded_rectangle(box, radius=4 * scale, outline=255, width=max(int(1.1 * scale), 1))
    paper = Image.new("RGB", image.size, look.paper)
    from PIL import ImageChops

    painted = ImageChops.difference(image, paper).convert("L").point(lambda v: 255 if v > 16 else 0)
    line = ImageChops.subtract(line, painted)
    image.paste(Image.new("RGB", image.size, look.colors.accent2), (0, 0), line)


def front_png(look: CoverLook, design: CoverDesign, spec: KdpSpec, width_in: float, height_in: float) -> bytes:
    """The front cover at the trim size, for the listing and the owner's own use."""
    return _png(_cut_front(look, design, width_in, height_in, spec.bleed_in, spec.min_image_dpi),
                spec.min_image_dpi)


def preview_png(look: CoverLook, design: CoverDesign, spec: KdpSpec, width_in: float, height_in: float,
                width_px: int = 360) -> bytes:
    image = _cut_front(look, design, width_in, height_in, spec.bleed_in, 2 * width_px / width_in)
    return _png(image.resize((width_px, round(width_px * height_in / width_in)), Image.Resampling.LANCZOS), 72)


def _cut_front(look, design, width_in: float, height_in: float, bleed_in: float, dpi: float) -> Image.Image:
    image = _draw_front(look, design, width_in, height_in, bleed_in, dpi)
    top = int(round(bleed_in * dpi))
    return image.crop((0, top, math.ceil(width_in * dpi), top + math.ceil(height_in * dpi)))


def _png(image: Image.Image, dpi: int) -> bytes:
    out = io.BytesIO()
    image.save(out, format="PNG", dpi=(dpi, dpi))
    return out.getvalue()


def _back(look: CoverLook, design: CoverDesign, spec: KdpSpec, geometry: CoverGeometry, dpi: float,
          ) -> tuple[Image.Image, bool]:
    """The back panel with bleed at the top, bottom and left, and whether all its words fit."""
    bleed = geometry.bleed * PT
    width, height = geometry.back.width * PT + bleed, geometry.height * PT
    theme = look.theme
    rng = random.Random(f"back:{theme.key}:{look.seed}")
    sheet = Painter(width, height, dpi, look.paper, theme.colors, opaque=look.ground == "deep")
    u = min(width, height * 0.72)
    sheet.paint(corner(theme, rng, -2, -2, u * 0.36, (1, 1)))
    sheet.paint(sprig(theme, rng, -4, height + 3, -0.6, u * 0.34, bend=-0.3, bloom=0.16, which=1))
    image = sheet.image()
    words = Sheet(width, height, look.colors, 20)
    k = words.k
    room = geometry.back.width * PT * 0.7
    x = bleed + (geometry.back.width * PT - room) / 2
    barcode = barcode_box(spec, geometry)
    bottom = (geometry.height - barcode.top) * PT - 20
    top = height * 0.27
    size = 11.5
    paragraphs = [p.strip() for p in design.back_text.split("\n") if p.strip()]
    while True:
        need = sum(len(wrap(p, size * k, room)) * size * k * 1.55 for p in paragraphs) + 8 * k * len(paragraphs)
        if top + need <= bottom or size <= 7.5:
            break
        size -= 0.25
    words.sprig(x + room / 2, top - 24 * k)
    y = top
    for text in paragraphs:
        y = words.block(x, y, text, size, room, "regular", look.colors.ink, "center", 1.55) + 8 * k
    draw_image(image, [op for op in words.ops if getattr(op, "y", 0) <= bottom], 0, 0, dpi / 72)
    return image, top + need <= bottom + 1


def render_full_cover(path: Path, look: CoverLook, design: CoverDesign, spec: KdpSpec,
                      geometry: CoverGeometry) -> CoverResult:
    dpi = spec.min_image_dpi
    size = (math.ceil(geometry.width * dpi), math.ceil(geometry.height * dpi))
    canvas = Image.new("RGB", size, look.paper)
    back, complete = _back(look, design, spec, geometry, dpi)
    canvas.paste(back, (0, 0))
    del back
    front = _draw_front(look, design, geometry.front.width, geometry.trim.height_in, geometry.bleed, dpi)
    canvas.paste(front, (size[0] - front.width, 0))
    del front

    def px(box: Box) -> tuple[int, int, int, int]:
        return (int(round(box.x * dpi)), int(round((geometry.height - box.top) * dpi)),
                int(round(box.right * dpi)), int(round((geometry.height - box.y) * dpi)))

    notes = []
    ground = ImageDraw.Draw(canvas)
    ground.rectangle([px(geometry.spine_box)[0], 0, px(geometry.spine_box)[2] - 1, size[1]], fill=look.paper)
    if geometry.spine_text:
        spine = design.model_copy(update={"text_color": look.colors.accent})
        _spine_panel(canvas, spine, LORA, px(geometry.spine_box), int(round(spec.spine_text_margin_in * dpi)))
    else:
        notes.append(f"No spine text: KDP allows it from {spec.spine_text_min_pages} pages and this book has "
                     f"{geometry.pages}.")
    if not complete:
        notes.append("The back-cover text was too long to fit above the barcode area and was cut short.")
    notes.append("The barcode area on the back cover is left clear for KDP to print the barcode.")
    jpeg = io.BytesIO()
    canvas.save(jpeg, format="JPEG", quality=94, subsampling=0, dpi=(dpi, dpi))
    jpeg.seek(0)
    register_fonts()
    path.parent.mkdir(parents=True, exist_ok=True)
    page = (geometry.width * PT, geometry.height * PT)
    pdf = Canvas(str(path), pagesize=page, pageCompression=1, initialFontName=font_name("regular"), invariant=1)
    pdf.setTitle(f"{design.title} - paperback cover")
    pdf.setAuthor(design.author)
    pdf.drawImage(ImageReader(jpeg), 0, 0, width=page[0], height=page[1])
    pdf.showPage()
    pdf.save()
    return CoverResult(path, geometry, size, min(size[0] / geometry.width, size[1] / geometry.height), complete,
                       tuple(notes))
