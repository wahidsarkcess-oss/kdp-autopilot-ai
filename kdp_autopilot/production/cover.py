"""Cover generator: front cover PNG, Kindle cover JPG and the paperback full-cover PDF.

Covers are drawn with Pillow as one raster image at the resolution the KDP
spec profile asks for (300 dpi by default), so the same layout code makes
every cover file. The paperback full cover is that image placed on a PDF page
of the exact full-cover size (back + spine + front + bleed), computed from
the interior's real page count.

Layout rules:
* title, subtitle and author stay inside the front panel's safe area;
* spine text is drawn only when the page count allows it, inside the spine
  margins, reading top to bottom;
* back-cover text stays inside the back panel's safe area and above the
  area KDP keeps clear for the barcode.
"""

from __future__ import annotations

import io
import math
import re
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps
from pydantic import BaseModel, Field, field_validator
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas

from kdp_autopilot.domain.enums import CoverTemplate
from kdp_autopilot.production.fonts import FontFamily, register_reportlab
from kdp_autopilot.production.kdp_specs import POINTS_PER_INCH, Box, CoverGeometry, KdpSpec, barcode_box

HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
# KDP only asks for a small safe margin, but words that sit right on it look like a mistake on the printed cover.
BACK_TEXT_INSET_IN = 0.5


class CoverDesign(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    subtitle: str | None = Field(default=None, max_length=300)
    author: str = Field(min_length=1, max_length=120)
    back_text: str = Field(default="", max_length=2000)
    template: CoverTemplate = CoverTemplate.CENTERED
    background_color: str = "#1f3a5f"
    text_color: str = "#ffffff"
    accent_color: str = "#8c2f39"
    font_key: str = "vera"
    # A drawn cover (v0.28, makers.covers): which design, which color set ("" for the three colors above) and which
    # variation of the drawing. Without ``art`` the cover is a plain template, as every cover was before.
    art: str = ""
    color_set: str = ""
    art_seed: int = Field(default=1, ge=1, le=2_000_000_000)

    @field_validator("art")
    @classmethod
    def _known_art(cls, value: str) -> str:
        from kdp_autopilot.makers.covers.fronts import layouts_for

        if value and value not in layouts_for("written"):
            raise ValueError(f"unknown cover design '{value}'")
        return value

    @field_validator("color_set")
    @classmethod
    def _known_colors(cls, value: str) -> str:
        from kdp_autopilot.makers.covers.colors import SETS

        if value and value not in SETS:
            raise ValueError(f"unknown color set '{value}'")
        return value

    @field_validator("title", "author")
    @classmethod
    def _strip_required(cls, value: str) -> str:
        value = " ".join(value.split())
        if not value:
            raise ValueError("must not be blank")
        return value

    @field_validator("subtitle")
    @classmethod
    def _strip_optional(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = " ".join(value.split())
        return value or None

    @field_validator("back_text")
    @classmethod
    def _strip_back(cls, value: str) -> str:
        return value.strip()

    @field_validator("background_color", "text_color", "accent_color")
    @classmethod
    def _hex(cls, value: str) -> str:
        if not HEX.match(value):
            raise ValueError("colours must look like #1f3a5f")
        return value.lower()


# --------------------------------------------------------------------- colour

def _rgb(hex_colour: str) -> tuple[int, int, int]:
    return tuple(int(hex_colour[i:i + 2], 16) for i in (1, 3, 5))  # type: ignore[return-value]


def _luminance(hex_colour: str) -> float:
    def channel(c: int) -> float:
        c = c / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (channel(c) for c in _rgb(hex_colour))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_ratio(a: str, b: str) -> float:
    la, lb = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def design_warnings(design: CoverDesign, *, background_image: bool) -> list[str]:
    """Readability notes for the owner (contrast follows the WCAG 4.5:1 guideline for text)."""
    if design.art and not background_image:
        return []  # drawn covers pick readable letter colors themselves
    behind = design.background_color if design.template == CoverTemplate.CENTERED else design.accent_color
    ratio = contrast_ratio(design.text_color, behind)
    notes = []
    if ratio < 4.5:
        notes.append(f"Title colour against its background has a contrast of {ratio:.1f}:1; 4.5:1 or more reads "
                     f"well at thumbnail size.")
    if background_image and design.template == CoverTemplate.CENTERED:
        notes.append("The title sits directly on your image, so its readability depends on the picture. Check "
                     "the preview, or choose a template with a band.")
    return notes


# --------------------------------------------------------------------- text fitting

@dataclass
class _Fitted:
    font: ImageFont.FreeTypeFont
    lines: list[str]
    line_height: int

    @property
    def height(self) -> int:
        return self.line_height * len(self.lines)


def _wrap(text: str, font: ImageFont.FreeTypeFont, max_width: float) -> list[str] | None:
    words = text.split()
    lines: list[str] = []
    current = ""
    for word in words:
        trial = f"{current} {word}".strip()
        if font.getlength(trial) <= max_width:
            current = trial
            continue
        if not current or font.getlength(word) > max_width:
            return None  # a single word does not fit at this size
        lines.append(current)
        current = word
    if current:
        lines.append(current)
    return lines


def _fit(text: str, font_path: Path, max_width: float, max_height: float, start: int, minimum: int,
         spacing: float = 1.18) -> _Fitted:
    size = max(minimum, start)
    while True:
        font = ImageFont.truetype(str(font_path), size)
        line_height = int(math.ceil(size * spacing))
        lines = _wrap(text, font, max_width)
        if lines is not None and line_height * len(lines) <= max_height:
            return _Fitted(font, lines, line_height)
        if size <= minimum:
            # Last resort: break overlong words so nothing leaves the safe area.
            lines = _hard_wrap(text, font, max_width)
            fitting = max(1, int(max_height // line_height))
            return _Fitted(font, lines[:fitting], line_height)
        size = max(minimum, int(size * 0.92))


def _hard_wrap(text: str, font: ImageFont.FreeTypeFont, max_width: float) -> list[str]:
    lines: list[str] = []
    current = ""
    for ch in text:
        if font.getlength(current + ch) <= max_width:
            current += ch
        else:
            lines.append(current.strip())
            current = ch
    if current.strip():
        lines.append(current.strip())
    return lines or [""]


def _draw_lines(draw: ImageDraw.ImageDraw, fitted: _Fitted, box: tuple[int, int, int, int], top: int,
                colour: tuple[int, int, int], align: str = "center") -> int:
    x0, _, x1, _ = box
    y = top
    for line in fitted.lines:
        width = fitted.font.getlength(line)
        x = x0 + (x1 - x0 - width) / 2 if align == "center" else x0
        ascent = fitted.font.getbbox("Ay")[1]
        draw.text((x, y - ascent), line, font=fitted.font, fill=colour)
        y += fitted.line_height
    return y


# --------------------------------------------------------------------- panels

def _paste_cover(canvas: Image.Image, picture: Image.Image, region: tuple[int, int, int, int]) -> None:
    x0, y0, x1, y1 = region
    fitted = ImageOps.fit(picture, (max(1, x1 - x0), max(1, y1 - y0)), method=Image.Resampling.LANCZOS)
    canvas.paste(fitted, (x0, y0))


def _front_panel(canvas: Image.Image, design: CoverDesign, family: FontFamily, safe: tuple[int, int, int, int],
                 trim: tuple[int, int, int, int], has_picture: bool) -> None:
    draw = ImageDraw.Draw(canvas)
    sx0, sy0, sx1, sy1 = safe
    width, height = sx1 - sx0, sy1 - sy0
    text = _rgb(design.text_color)
    accent = _rgb(design.accent_color)
    unit = height / 100

    author = _fit(design.author, family.regular, width, unit * 7, int(unit * 4.2), max(8, int(unit * 1.5)))
    subtitle = (_fit(design.subtitle, family.italic, width, unit * 12, int(unit * 3.4), max(8, int(unit * 1.4)))
                if design.subtitle else None)
    title = _fit(design.title, family.bold, width, unit * 34, int(unit * 9), max(10, int(unit * 2.2)))
    gap = int(unit * 2.5)
    block = title.height + (gap + subtitle.height if subtitle else 0)

    if design.template == CoverTemplate.CENTERED:
        top = sy0 + (height - block) // 2 - int(unit * 4)
        rule_y = top - int(unit * 3)
        if not has_picture:
            draw.rectangle((sx0 + width * 0.3, rule_y, sx1 - width * 0.3, rule_y + max(2, int(unit * 0.4))),
                           fill=accent)
        y = _draw_lines(draw, title, safe, top, text)
        if subtitle:
            _draw_lines(draw, subtitle, safe, y + gap, text)
        _draw_lines(draw, author, safe, sy1 - author.height, text)
        return

    tx0 = trim[0]
    pad = int(unit * 3)
    band_height = block + 2 * pad
    if design.template == CoverTemplate.TOP_BAND:
        band_top = sy0 + int(unit * 4)
        author_top = sy1 - author.height
    else:  # BOTTOM_BAND
        band_top = sy1 - band_height - int(unit * 4)
        author_top = sy0
    # The band runs to the trim edges (and bleed beyond) so it never looks cut short.
    draw.rectangle((tx0, band_top, canvas.width, band_top + band_height), fill=accent)
    y = _draw_lines(draw, title, safe, band_top + pad, text)
    if subtitle:
        _draw_lines(draw, subtitle, safe, y + gap, text)
    if has_picture:
        # Author sits on a small accent strip so it stays readable over the picture.
        draw.rectangle((tx0, author_top - pad // 2, canvas.width, author_top + author.height + pad // 2),
                       fill=accent)
    _draw_lines(draw, author, safe, author_top, text)


def _spine_panel(canvas: Image.Image, design: CoverDesign, family: FontFamily, spine: tuple[int, int, int, int],
                 margin_px: int) -> None:
    x0, y0, x1, y1 = spine
    long_side = (y1 - y0) - 2 * margin_px
    short_side = (x1 - x0) - 2 * margin_px
    if long_side <= 0 or short_side <= 4:
        return
    strip = Image.new("RGBA", (long_side, short_side), (0, 0, 0, 0))
    draw = ImageDraw.Draw(strip)
    label = f"{design.title}   {design.author}"
    size = short_side
    while size > 4:
        font = ImageFont.truetype(str(family.bold), size)
        bbox = font.getbbox(label)
        if bbox[2] - bbox[0] <= long_side and bbox[3] - bbox[1] <= short_side:
            break
        size -= 1
    else:
        return
    bbox = font.getbbox(label)
    tx = (long_side - (bbox[2] - bbox[0])) / 2 - bbox[0]
    ty = (short_side - (bbox[3] - bbox[1])) / 2 - bbox[1]
    draw.text((tx, ty), label, font=font, fill=_rgb(design.text_color))
    rotated = strip.rotate(-90, expand=True)  # reads top to bottom
    canvas.paste(rotated, (x0 + margin_px, y0 + margin_px), rotated)


def _back_panel(canvas: Image.Image, design: CoverDesign, family: FontFamily, safe: tuple[int, int, int, int],
                barcode: tuple[int, int, int, int]) -> bool:
    """Draw the back text above the barcode area. Returns False if some text did not fit."""
    if not design.back_text:
        return True
    draw = ImageDraw.Draw(canvas)
    sx0, sy0, sx1, _ = safe
    bottom = barcode[1] - int((safe[3] - safe[1]) * 0.03)
    width, height = sx1 - sx0, bottom - sy0
    if height <= 0:
        return False
    unit = (safe[3] - safe[1]) / 100
    colour = _rgb(design.text_color)
    paragraphs = [p.strip() for p in design.back_text.split("\n") if p.strip()]
    size = int(unit * 3)
    minimum = max(8, int(unit * 1.6))
    while True:
        fitted = [_fit(p, family.regular, width, 10 ** 9, size, size) for p in paragraphs]
        total = sum(f.height for f in fitted) + int(size * 0.6) * (len(fitted) - 1)
        if total <= height or size <= minimum:
            break
        size = max(minimum, int(size * 0.92))
    y = sy0
    complete = True
    for f in fitted:
        for line in f.lines:
            if y + f.line_height > bottom:
                complete = False
                break
            ascent = f.font.getbbox("Ay")[1]
            draw.text((sx0, y - ascent), line, font=f.font, fill=colour)
            y += f.line_height
        y += int(size * 0.6)
    return complete


# --------------------------------------------------------------------- public API

def _picture(background: bytes | None) -> Image.Image | None:
    if not background:
        return None
    with Image.open(io.BytesIO(background)) as image:
        image.load()
        return image.convert("RGB")


def _drawn(design: CoverDesign, background: bytes | None):
    """What a drawn cover is made from, or None for a plain template (always used with an uploaded picture)."""
    if not design.art or background:
        return None
    from kdp_autopilot.makers.covers.colors import custom, get_set
    from kdp_autopilot.makers.covers.fronts import Job

    colors = (get_set(design.color_set) if design.color_set else
              custom(design.background_color, design.text_color, design.accent_color))
    return Job(design.title, design.subtitle, design.author, design.back_text, "written", design.art, colors,
               design.art_seed)


def render_front(design: CoverDesign, family: FontFamily, width_px: int, height_px: int,
                 trim_width_in: float, safe_margin_in: float, background: bytes | None = None) -> Image.Image:
    """Front cover as an image of the given size (no bleed)."""
    if (job := _drawn(design, background)) is not None:
        from kdp_autopilot.makers.covers.book import front_image

        return front_image(job, trim_width_in, trim_width_in * height_px / width_px, width_px).resize(
            (width_px, height_px), Image.Resampling.LANCZOS)
    canvas = Image.new("RGB", (width_px, height_px), _rgb(design.background_color))
    picture = _picture(background)
    if picture is not None:
        _paste_cover(canvas, picture, (0, 0, width_px, height_px))
    scale = width_px / trim_width_in
    inset = int(round(safe_margin_in * scale))
    safe = (inset, inset, width_px - inset, height_px - inset)
    _front_panel(canvas, design, family, safe, (0, 0, width_px, height_px), picture is not None)
    return canvas


@dataclass(frozen=True)
class FrontFiles:
    png: bytes
    png_size: tuple[int, int]
    kindle_jpg: bytes
    kindle_size: tuple[int, int]


def front_cover_files(design: CoverDesign, family: FontFamily, spec: KdpSpec, trim_width_in: float,
                      trim_height_in: float, background: bytes | None = None) -> FrontFiles:
    dpi = spec.min_image_dpi
    size = (int(math.ceil(trim_width_in * dpi)), int(math.ceil(trim_height_in * dpi)))
    front = render_front(design, family, size[0], size[1], trim_width_in, spec.cover_safe_margin_in, background)
    png = io.BytesIO()
    front.save(png, format="PNG", dpi=(dpi, dpi))
    kindle_size = (spec.kindle_cover_width_px, spec.kindle_cover_height_px)
    # The Kindle cover has its own shape, so it is laid out again rather than stretched.
    kindle = render_front(design, family, kindle_size[0], kindle_size[1], trim_width_in, spec.cover_safe_margin_in,
                          background)
    jpg = io.BytesIO()
    kindle.save(jpg, format="JPEG", quality=92, subsampling=0, dpi=(dpi, dpi))
    return FrontFiles(png.getvalue(), size, jpg.getvalue(), kindle_size)


@dataclass(frozen=True)
class CoverResult:
    path: Path
    geometry: CoverGeometry
    pixels: tuple[int, int]
    dpi: float
    back_text_complete: bool
    notes: tuple[str, ...]


def render_full_cover(path: Path, design: CoverDesign, family: FontFamily, spec: KdpSpec, geometry: CoverGeometry,
                      background: bytes | None = None) -> CoverResult:
    if (job := _drawn(design, background)) is not None:
        from kdp_autopilot.makers.covers.book import render_full_cover as render_drawn

        return render_drawn(path, job, (), spec, geometry)
    dpi = spec.min_image_dpi
    width_px = int(math.ceil(geometry.width * dpi))
    height_px = int(math.ceil(geometry.height * dpi))
    canvas = Image.new("RGB", (width_px, height_px), _rgb(design.background_color))

    def px(box: Box) -> tuple[int, int, int, int]:
        # Pillow measures from the top; the geometry measures from the bottom.
        return (int(round(box.x * dpi)), int(round((geometry.height - box.top) * dpi)),
                int(round(box.right * dpi)), int(round((geometry.height - box.y) * dpi)))

    picture = _picture(background)
    front_trim = px(geometry.front)
    if picture is not None:
        _paste_cover(canvas, picture, (front_trim[0], 0, width_px, height_px))  # front panel plus its bleed
    notes: list[str] = []
    _front_panel(canvas, design, family, px(geometry.front.inset(spec.cover_safe_margin_in)), front_trim,
                 picture is not None)
    if geometry.spine_text:
        _spine_panel(canvas, design, family, px(geometry.spine_box), int(round(spec.spine_text_margin_in * dpi)))
    else:
        notes.append(f"No spine text: KDP allows it from {spec.spine_text_min_pages} pages and this book has "
                     f"{geometry.pages}.")
    barcode = barcode_box(spec, geometry)
    back_inset = max(spec.cover_safe_margin_in, BACK_TEXT_INSET_IN)
    complete = _back_panel(canvas, design, family, px(geometry.back.inset(back_inset)), px(barcode))
    if not complete:
        notes.append("The back-cover text was too long to fit above the barcode area and was cut short.")
    notes.append("The barcode area on the back cover is left clear for KDP to print the barcode.")

    path.parent.mkdir(parents=True, exist_ok=True)
    jpeg = io.BytesIO()
    canvas.save(jpeg, format="JPEG", quality=94, subsampling=0, dpi=(dpi, dpi))
    jpeg.seek(0)
    register_reportlab(family)  # the canvas's starting font must be an embedded one, not a PDF standard font
    pdf = Canvas(str(path), pagesize=(geometry.width * POINTS_PER_INCH, geometry.height * POINTS_PER_INCH),
                 pageCompression=1, initialFontName=family.rl_name())
    pdf.setTitle(f"{design.title} - paperback cover")
    pdf.setAuthor(design.author)
    pdf.drawImage(ImageReader(jpeg), 0, 0, width=geometry.width * POINTS_PER_INCH,
                  height=geometry.height * POINTS_PER_INCH)
    pdf.showPage()
    pdf.save()
    effective = min(width_px / geometry.width, height_px / geometry.height)
    return CoverResult(path, geometry, (width_px, height_px), effective, complete, tuple(notes))


def preview_png(design: CoverDesign, family: FontFamily, spec: KdpSpec, trim_width_in: float, trim_height_in: float,
                background: bytes | None = None, width_px: int = 480) -> bytes:
    """Small front-cover preview for the screen (not a production file)."""
    height_px = int(round(width_px * trim_height_in / trim_width_in))
    image = render_front(design, family, width_px, height_px, trim_width_in, spec.cover_safe_margin_in, background)
    out = io.BytesIO()
    image.save(out, format="PNG")
    return out.getvalue()
