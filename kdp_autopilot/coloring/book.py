"""Coloring book print files: the interior PDF, the colored cover art and the file checks.

Interior layout (paperback, no bleed):

1. title page (with a small mandala drawn by the pattern engine)
2. copyright page and coloring tips
3. "This book belongs to" page with circles to test colors
4. blank
5. design 1, 6. blank back, 7. design 2, 8. blank back, ...

Every design sits on a right-hand page with a blank back, so markers that
bleed through the paper never spoil the next design. Blank pages are added at
the end when the book is shorter than the paper's minimum page count. The
designs are drawn as vector lines, so they print sharp at any size and need
no image resolution check.

The checks open the written files again (with pypdf and Pillow) rather than
trusting the settings that made them.
"""

from __future__ import annotations

import io
import math
import random
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image
from pypdf import PdfReader
from pypdf.generic import ContentStream
from reportlab.lib.utils import simpleSplit
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen.canvas import Canvas
from scipy import ndimage

from kdp_autopilot.coloring.patterns import draw_design, get_level
from kdp_autopilot.coloring.scene import Scene, bounds, draw_pdf, render_image
from kdp_autopilot.domain.enums import CheckStatus, PaperType
from kdp_autopilot.makers.large_print import Measured
from kdp_autopilot.production import glyphs
from kdp_autopilot.production.fonts import FontFamily, register_reportlab
from kdp_autopilot.production.kdp_specs import (
    POINTS_PER_INCH,
    KdpSpec,
    Margins,
    TrimSize,
    cover_geometry,
    effective_margins,
    interior_page_size,
    required_gutter,
)
from kdp_autopilot.production.validate import analyse_pdf

PT = POINTS_PER_INCH
FRONT_PAGES = 4  # title, copyright, "belongs to", blank
FIRST_DESIGN_PAGE = FRONT_PAGES + 1
INSIDE_MIN_IN = 0.625  # wider than KDP's gutter up to 300 pages, so designs keep one size
OUTER_IN = 0.5
MAX_DESIGNS = 100


@dataclass(frozen=True)
class PageDesign:
    style: str
    seed: int
    theme: str | None = None  # puzzle books: the word list of a word search page


@dataclass(frozen=True)
class ColoringContent:
    title: str
    subtitle: str | None
    author: str
    level: str
    pages: tuple[PageDesign, ...]
    copyright_holder: str
    year: int


# ------------------------------------------------------------------------------------------ layout

def page_count_for(spec: KdpSpec, designs: int, paper: PaperType) -> tuple[int, int]:
    """(total pages, blank pages added at the end to reach the paper's minimum)."""
    pages = FRONT_PAGES + 2 * designs
    minimum = spec.paper[paper].min_pages
    padding = 0
    if pages < minimum:
        padding = minimum - pages
    total = pages + padding
    if total % 2:
        total += 1
        padding += 1
    return total, padding


def margins_for(spec: KdpSpec, pages: int) -> Margins:
    return effective_margins(spec, pages, False, inside_min=max(INSIDE_MIN_IN, required_gutter(spec, pages)),
                             outside=OUTER_IN, top=OUTER_IN, bottom=OUTER_IN)


def design_size(spec: KdpSpec, trim: TrimSize, pages: int = FRONT_PAGES + 2) -> tuple[float, float]:
    """Width and height of the design area in points (the page inside its margins)."""
    m = margins_for(spec, pages)
    return (trim.width_in - m.inside - m.outside) * PT, (trim.height_in - m.top - m.bottom) * PT


def design_for(content: ColoringContent, index: int, width: float, height: float) -> Scene:
    page = content.pages[index]
    return draw_design(page.style, page.seed, content.level, width, height)


# ------------------------------------------------------------------------------------------ interior

@dataclass
class InteriorResult:
    path: Path
    page_count: int
    design_pages: list[int]
    padded_pages: int
    margins: Margins
    design_box_in: tuple[float, float, float, float]  # x, y, width, height on a right-hand page
    out_of_bounds: list[int] = field(default_factory=list)  # design numbers drawn outside their area
    notes: list[str] = field(default_factory=list)
    bleed: bool = False  # designed journals: the pages are printed to the edge
    crowded: list[int] = field(default_factory=list)  # designed journals: pages where something did not fit
    text: Measured | None = None  # puzzle books and simple journals: the smallest text, and whether all is black


def _fit_lines(text: str, font: str, size: float, minimum: float, width: float, max_lines: int):
    while True:
        lines = simpleSplit(text, font, size, width)
        if len(lines) <= max_lines or size <= minimum:
            return lines, size
        size -= 1


def balanced(text: str, font: str, size: float, lines: list[str], width: float) -> list[str]:
    """The same number of lines, but of even length, so a title never ends in one lonely word."""
    if len(lines) < 2:
        return lines
    low, high = 0.0, width
    for _ in range(12):
        middle = (low + high) / 2
        tried = simpleSplit(text, font, size, middle)
        if len(tried) == len(lines) and all(stringWidth(t, font, size) <= middle for t in tried):
            high, lines = middle, tried
        else:
            low = middle
    return lines


def _title_page(c: Canvas, content: ColoringContent, family: FontFamily, box: tuple[float, float, float, float]):
    x, y, w, h = box
    regular, italic = family.rl_name("regular"), family.rl_name("italic")
    title = family.rl_name("display")
    if family.display:
        _frame(c, box)
    cy = y + h * 0.78
    lines, size = _fit_lines(content.title, title, 40 if family.display else 34, 16, w * (0.86 if family.display else 1), 3)
    if family.display:
        lines = balanced(content.title, title, size, lines, w * 0.86)
    c.setFont(title, size)
    for i, text in enumerate(lines):
        glyphs.draw(c, x + w / 2, cy - i * size * 1.2, text, "center")
    cy -= len(lines) * size * 1.2 + 6
    if content.subtitle:
        sub, s2 = _fit_lines(content.subtitle, italic, 16, 10, w * (0.86 if family.display else 1), 3)
        c.setFont(italic, s2)
        for i, text in enumerate(sub):
            glyphs.draw(c, x + w / 2, cy - i * s2 * 1.3, text, "center")
        cy -= len(sub) * s2 * 1.3
    # A small decoration drawn by the pattern engine, the same for every printing of this title.
    size_pt = min(w, h * 0.32)
    seed = sum(ord(ch) for ch in content.title) or 1
    scene = draw_design("mandala", seed, "easy", size_pt, size_pt)
    draw_pdf(c, scene, x + (w - size_pt) / 2, y + h * 0.14, 1.4)
    c.setFont(regular, 14)
    glyphs.draw(c, x + w / 2, y + h * 0.06, content.author, "center")


def _frame(c: Canvas, box: tuple[float, float, float, float]) -> None:
    """A fine double line around a page."""
    x, y, w, h = box
    for inset, width in ((1.5, 1.4), (7, 0.5)):
        c.setLineWidth(width)
        c.rect(x + inset, y + inset, w - 2 * inset, h - 2 * inset, stroke=1, fill=0)


def _copyright_page(c: Canvas, content: ColoringContent, family: FontFamily, box):
    x, y, w, h = box
    regular, bold = family.rl_name("regular"), family.rl_name("bold")
    blocks = [
        (bold, 11, f"Copyright © {content.year} {content.copyright_holder}. All rights reserved."),
        (regular, 9.5, "No part of this book may be reproduced or shared in any form without written permission "
                       "from the copyright holder, except for personal use of the coloring pages."),
        (bold, 11, "Coloring tips"),
        (regular, 9.5, "Each design is printed on its own page with a blank back, so colors that show through "
                       "the paper never spoil another design."),
        (regular, 9.5, "Slip a sheet of card or paper behind the page you are coloring when you use markers."),
        (regular, 9.5, "Try your pens and pencils on the test circles on the next page first."),
    ]
    cursor = y + h * 0.42
    for font, size, text in blocks:
        c.setFont(font, size)
        for line in simpleSplit(text, font, size, w):
            glyphs.draw(c, x, cursor, line)
            cursor -= size * 1.4
        cursor -= size * 0.8


def _belongs_page(c: Canvas, family: FontFamily, box):
    x, y, w, h = box
    regular = family.rl_name("regular")
    if family.display:
        _frame(c, box)
    c.setFont(family.rl_name("display"), 28 if family.display else 22)
    c.drawCentredString(x + w / 2, y + h * 0.78, "This book belongs to")
    c.setLineWidth(1.2)
    c.line(x + w * 0.12, y + h * 0.66, x + w * 0.88, y + h * 0.66)
    c.setFont(regular, 13)
    c.drawCentredString(x + w / 2, y + h * 0.46, "Test your colors here")
    cols, rows = 5, 2
    r = min(w / cols, h * 0.12) * 0.36
    if family.display:  # clear of the line around the page
        x, w = x + w * 0.06, w * 0.88
    for j in range(rows):
        for i in range(cols):
            c.circle(x + w * (i + 0.5) / cols, y + h * (0.34 - j * 0.14), r, stroke=1, fill=0)


def render_interior(path: Path, content: ColoringContent, spec: KdpSpec, *, trim: TrimSize, paper: PaperType,
                    family: FontFamily) -> InteriorResult:
    if not content.pages:
        raise ValueError("The book has no designs.")
    if len(content.pages) > MAX_DESIGNS:
        raise ValueError(f"A book can have up to {MAX_DESIGNS} designs.")
    total, padding = page_count_for(spec, len(content.pages), paper)
    limits = spec.paper[paper]
    margins = margins_for(spec, total)
    width, height = trim.width_in * PT, trim.height_in * PT
    level = get_level(content.level)

    def live(page_no: int) -> tuple[float, float, float, float]:
        left = margins.inside if page_no % 2 == 1 else margins.outside
        right = margins.outside if page_no % 2 == 1 else margins.inside
        return (left * PT, margins.bottom * PT, width - (left + right) * PT,
                height - (margins.top + margins.bottom) * PT)

    register_reportlab(family)
    path.parent.mkdir(parents=True, exist_ok=True)
    c = Canvas(str(path), pagesize=(width, height), pageCompression=1, initialFontName=family.rl_name(),
               invariant=1)
    c.setTitle(content.title)
    c.setAuthor(content.author)
    c.setSubject(content.subtitle or content.title)
    c.setCreator("KDP Autopilot AI coloring book maker")

    page_no = 1
    _title_page(c, content, family, live(page_no))
    c.showPage()
    page_no += 1
    _copyright_page(c, content, family, live(page_no))
    c.showPage()
    page_no += 1
    _belongs_page(c, family, live(page_no))
    c.showPage()
    page_no += 1
    c.showPage()  # blank back of the "belongs to" page
    page_no += 1

    design_pages: list[int] = []
    out_of_bounds: list[int] = []
    box = live(FIRST_DESIGN_PAGE)
    for index in range(len(content.pages)):
        assert page_no % 2 == 1
        bx, by, bw, bh = live(page_no)
        scene = design_for(content, index, bw, bh)
        drawn = bounds(scene.items)
        # Coordinates must stay inside the area; the styles keep a line width clear of its edge for the stroke.
        if drawn is None or drawn[0] < -0.01 or drawn[1] < -0.01 or drawn[2] > bw + 0.01 or drawn[3] > bh + 0.01:
            out_of_bounds.append(index + 1)
        draw_pdf(c, scene, bx, by, level.line_width)
        design_pages.append(page_no)
        c.showPage()
        page_no += 1
        c.showPage()  # blank back
        page_no += 1
    while page_no <= total:
        c.showPage()
        page_no += 1
    c.save()

    notes = []
    if padding:
        notes.append(f"{padding} blank page(s) were added at the end to reach the {limits.min_pages}-page "
                     f"minimum for {paper.value.replace('_', ' ').lower()} paper.")
    if total > limits.max_pages:
        notes.append(f"The book has {total} pages; the paper allows up to {limits.max_pages}.")
    return InteriorResult(path, total, design_pages, padding, margins,
                          (box[0] / PT, box[1] / PT, box[2] / PT, box[3] / PT), out_of_bounds, notes)


# ------------------------------------------------------------------------------------------ cover art

PALETTES: dict[str, tuple[str, tuple[str, ...]]] = {
    "bright": ("Bright", ("#e63946", "#f4a261", "#e9c46a", "#2a9d8f", "#457b9d", "#8e5bd8", "#ff7eb6")),
    "pastel": ("Pastel", ("#f7c5cc", "#fde2b3", "#fff3b0", "#c8e7c1", "#bde0fe", "#d7c6f2", "#ffd6e8")),
    "ocean": ("Ocean", ("#03045e", "#0077b6", "#00b4d8", "#90e0ef", "#caf0f8", "#2a9d8f", "#48cae4")),
    "sunset": ("Sunset", ("#6a040f", "#9d0208", "#d00000", "#e85d04", "#faa307", "#ffba08", "#f48c06")),
    "forest": ("Forest", ("#1b4332", "#2d6a4f", "#40916c", "#74c69d", "#b7e4c7", "#d8b863", "#a3b18a")),
}
BAND_COLORS = {"bright": "#1d3557", "pastel": "#6d597a", "ocean": "#03045e", "sunset": "#370617", "forest": "#1b4332"}


def _hex(colour: str) -> tuple[int, int, int]:
    return tuple(int(colour[i:i + 2], 16) for i in (1, 3, 5))  # type: ignore[return-value]


def colored_art(style: str, seed: int, level: str, width_in: float, height_in: float, dpi: int, palette: str,
                *, max_pixels: int | None = None) -> bytes:
    """The design filled with colors, as a PNG ``width_in`` x ``height_in`` at ``dpi``. Used as cover art."""
    if palette not in PALETTES:
        raise ValueError(f"Unknown palette '{palette}'")
    width_px = int(math.ceil(width_in * dpi))
    if max_pixels:
        width_px = min(width_px, max_pixels)
    scene = draw_design(style, seed, level, width_in * PT, height_in * PT)
    lw = get_level(level).line_width
    art = np.asarray(render_image(scene, width_px, max(lw, 1.4), supersample=1), dtype=np.float32)
    white = art > 150
    labels, count = ndimage.label(white)
    rng = random.Random(f"cover:{style}:{seed}:{palette}")
    colours = PALETTES[palette][1]
    table = np.zeros((count + 1, 3), dtype=np.float32)
    if style == "mandala" and count:
        # Areas at the same distance from the centre share a colour, so the coloring keeps the symmetry.
        h, w = labels.shape
        centres = ndimage.center_of_mass(white, labels, range(1, count + 1))
        ring_colour: dict[int, tuple[int, int, int]] = {}
        unit = min(h, w) / 2 * 0.018
        for k, (cy, cx) in enumerate(centres, start=1):
            key = int(round(math.hypot(cy - h / 2, cx - w / 2) / unit))
            if key not in ring_colour:
                ring_colour[key] = _hex(rng.choice(colours))
            table[k] = ring_colour[key]
    else:
        for k in range(1, count + 1):
            table[k] = _hex(rng.choice(colours))
    # The area touching the edge most (the page around a mandala) gets a soft background colour.
    edge = np.concatenate([labels[0], labels[-1], labels[:, 0], labels[:, -1]])
    edge = edge[edge > 0]
    if edge.size:
        background = np.bincount(edge).argmax()
        if (labels == background).mean() > 0.2:
            table[background] = (250, 246, 238)
    dark = np.array((28, 28, 32), dtype=np.float32)
    filled = table[labels]
    # Close the gaps the anti-aliasing leaves at line edges by spreading each region's colour onto its lines.
    if count:
        _, (iy, ix) = ndimage.distance_transform_edt(~white, return_indices=True)
        filled = table[labels[iy, ix]]
    alpha = (art / 255.0)[..., None]
    out = filled * alpha + dark * (1 - alpha)
    image = Image.fromarray(np.clip(out, 0, 255).astype(np.uint8), "RGB")
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", dpi=(dpi, dpi))
    return buffer.getvalue()


# ------------------------------------------------------------------------------------------ checks

@dataclass(frozen=True)
class FileCheck:
    name: str
    status: CheckStatus
    detail: str

    def to_dict(self) -> dict:
        return {"name": self.name, "status": self.status.value, "detail": self.detail}


_DRAWING_OPS = {b"S", b"s", b"f", b"F", b"f*", b"B", b"B*", b"b", b"b*", b"Tj", b"TJ", b"'", b'"', b"Do", b"sh"}


def _page_draws(page, reader: PdfReader) -> bool:
    contents = page.get_contents()
    if contents is None:
        return False
    stream = ContentStream(contents, reader)
    return any(op in _DRAWING_OPS for _, op in stream.operations)


def check_files(spec: KdpSpec, trim: TrimSize, paper: PaperType, interior: InteriorResult, cover_pdf: Path,
                front_png: Path, *, layout: str = "designs") -> list[FileCheck]:
    """Check the written files. ``layout`` is "designs" for coloring books (one design per right-hand page with
    a blank back) or "pages" for puzzle books and journals (something printed on every page)."""
    checks: list[FileCheck] = []
    tol = spec.dimension_tolerance_in
    try:
        # Designed pages measure their own text as they are drawn ("Everything fits on its page" below); reading
        # the text back through every shared drawing would take half a minute.
        facts = analyse_pdf(interior.path, text=not interior.bleed)
        reader = PdfReader(str(interior.path))
    except Exception as exc:  # noqa: BLE001 - any read failure is a failed check
        return [FileCheck("Interior PDF opens", CheckStatus.FAIL, f"The interior PDF could not be read: {exc}")]

    page_w, page_h = interior_page_size(spec, trim, interior.bleed)
    wrong = [i for i, (w, h) in enumerate(facts.pages, 1)
             if abs(w - page_w) > tol or abs(h - page_h) > tol]
    size = f"{trim.label} plus {spec.bleed_in:g} in bleed" if interior.bleed else trim.label
    checks.append(FileCheck("Page size", CheckStatus.FAIL if wrong or not facts.pages else CheckStatus.PASS,
                            f"{len(wrong)} page(s) are not {size}." if wrong else
                            f"All {len(facts.pages)} pages are {size}{'' if interior.bleed else ' (no bleed)'}."))

    limits = spec.paper[paper]
    pages = len(facts.pages)
    ok = pages == interior.page_count and limits.min_pages <= pages <= limits.max_pages
    checks.append(FileCheck("Page count", CheckStatus.PASS if ok else CheckStatus.FAIL,
                            f"{pages} pages; this paper takes {limits.min_pages} to {limits.max_pages}."))

    things = "Design(s)" if layout == "designs" else "Page(s)"
    margin_check = "Designs inside the margins" if layout == "designs" else "Everything inside the margins"
    if interior.out_of_bounds:
        checks.append(FileCheck(margin_check, CheckStatus.FAIL,
                                f"{things} " + ", ".join(map(str, interior.out_of_bounds)) + " reach past the margins."))
    else:
        m = interior.margins
        what = "Every design stays" if layout == "designs" else "Everything printed stays"
        checks.append(FileCheck(margin_check, CheckStatus.PASS,
                                f"{what} inside the margins (inside {m.inside:.3f} in, the gutter KDP "
                                f"needs for {pages} pages is {required_gutter(spec, pages):.3f} in; outside, top "
                                f"and bottom {m.outside:.3f} in)."))

    if interior.bleed:
        checks.append(FileCheck("Everything fits on its page",
                                CheckStatus.FAIL if interior.crowded else CheckStatus.PASS,
                                "Something did not fit on page(s) " + ", ".join(map(str, interior.crowded[:10]))
                                + ". Choose a bigger book size or closer lines." if interior.crowded else
                                "Every heading, question and box fits, with room to write."))
        # A color interior has painted pages; ink drawings are vector lines and have no resolution.
        low = [img for img in facts.images if img.dpi + 0.5 < spec.min_image_dpi]
        dpi = min((img.dpi for img in facts.images), default=0)
        checks.append(FileCheck("Picture resolution", CheckStatus.FAIL if low else CheckStatus.PASS,
                                f"The painted pages are {dpi:.0f} dpi; at least {spec.min_image_dpi} dpi is needed."
                                if facts.images else "The drawings are vector lines, sharp at any size."))

    if layout == "pages":
        empty = [p for p in range(1, len(reader.pages) + 1) if not _page_draws(reader.pages[p - 1], reader)]
        checks.append(FileCheck("Every page printed", CheckStatus.FAIL if empty else CheckStatus.PASS,
                                f"Page(s) {', '.join(map(str, empty[:10]))} have nothing printed." if empty else
                                f"All {len(reader.pages)} pages have something printed (no blank pages)."))
        return _cover_checks(checks, spec, trim, paper, facts, pages, cover_pdf, front_png)

    drawn = [p for p in interior.design_pages if p <= len(reader.pages) and _page_draws(reader.pages[p - 1], reader)]
    backs = [p + 1 for p in interior.design_pages
             if p < len(reader.pages) and _page_draws(reader.pages[p], reader)]
    on_left = [p for p in interior.design_pages if p % 2 == 0]
    ok = len(drawn) == len(interior.design_pages) and not backs and not on_left
    detail = (f"All {len(drawn)} designs are on right-hand pages with blank backs." if ok else
              f"Problems: {len(interior.design_pages) - len(drawn)} empty design page(s), "
              f"{len(backs)} back page(s) with something printed, {len(on_left)} design(s) on left-hand pages.")
    checks.append(FileCheck("One design per page, blank backs", CheckStatus.PASS if ok else CheckStatus.FAIL, detail))
    return _cover_checks(checks, spec, trim, paper, facts, pages, cover_pdf, front_png)


def _cover_checks(checks: list[FileCheck], spec: KdpSpec, trim: TrimSize, paper: PaperType, facts, pages: int,
                  cover_pdf: Path, front_png: Path) -> list[FileCheck]:
    tol = spec.dimension_tolerance_in
    try:
        cover = analyse_pdf(cover_pdf)
    except Exception as exc:  # noqa: BLE001
        cover = None
        checks.append(FileCheck("Cover PDF opens", CheckStatus.FAIL, f"The cover PDF could not be read: {exc}"))
    fonts = dict(facts.fonts)
    if cover is not None:
        fonts.update({f"cover: {k}": v for k, v in cover.fonts.items()})
    missing = sorted(k for k, v in fonts.items() if not v)
    checks.append(FileCheck("Fonts embedded", CheckStatus.FAIL if missing or not facts.fonts else CheckStatus.PASS,
                            ("Not embedded: " + ", ".join(missing)) if missing else
                            f"All {len(fonts)} fonts are embedded."))

    if cover is not None:
        geometry = cover_geometry(spec, trim, pages, paper)
        if len(cover.pages) != 1:
            checks.append(FileCheck("Cover size", CheckStatus.FAIL, "The cover PDF should have exactly 1 page."))
        else:
            w, h = cover.pages[0]
            ok = abs(w - geometry.width) <= tol and abs(h - geometry.height) <= tol
            checks.append(FileCheck("Cover size", CheckStatus.PASS if ok else CheckStatus.FAIL,
                                    f"Cover is {w:.3f} x {h:.3f} in; needed {geometry.width:.3f} x "
                                    f"{geometry.height:.3f} in (spine {geometry.spine:.3f} in for {pages} pages, "
                                    f"{spec.bleed_in} in bleed)."))
        low = [img for img in cover.images if img.dpi + 0.5 < spec.min_image_dpi]
        dpi = min((img.dpi for img in cover.images), default=0)
        checks.append(FileCheck("Cover picture resolution",
                                CheckStatus.FAIL if low or not cover.images else CheckStatus.PASS,
                                f"Cover picture is {dpi:.0f} dpi; at least {spec.min_image_dpi} dpi is needed."))
    try:
        with Image.open(front_png) as image:
            fw, fh = image.size
        ok = abs(fw / fh - trim.width_in / trim.height_in) <= 0.01
        checks.append(FileCheck("Front cover picture", CheckStatus.PASS if ok else CheckStatus.FAIL,
                                f"{fw} x {fh} px, the shape of the {trim.label} trim." if ok else
                                f"{fw} x {fh} px does not have the shape of the {trim.label} trim."))
    except Exception as exc:  # noqa: BLE001
        checks.append(FileCheck("Front cover picture", CheckStatus.FAIL, f"Could not be read: {exc}"))
    return checks
