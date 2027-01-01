"""Formatting validation of the generated production files.

Each of the ten Phase 4 formatting checks is worked out by opening the files
that were actually written (not by trusting the settings used to make them):

* the interior PDF is read with pypdf: page sizes, where every line of text
  starts and (from the font's glyph widths) roughly where it ends, page
  numbers, chapter openings, embedded fonts and image resolution;
* the cover PDF is measured against the full-cover size computed from the
  interior's real page count;
* the EPUB is opened as a zip and its container, package metadata, manifest,
  spine, navigation and XHTML files are checked.

A check returns PASS only when its evidence was found. Anything that cannot
be read or measured is a FAIL (or a WARNING where it only needs a look), never
a PASS. The EPUB check is a structural check written for this app; it is not
the official EPUBCheck tool.
"""

from __future__ import annotations

import math
import posixpath
import re
import unicodedata
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote
from xml.etree import ElementTree

from PIL import Image
from pypdf import PdfReader
from pypdf.generic import ContentStream

from kdp_autopilot.domain.enums import CheckStatus, PaperType, QualityCategory
from kdp_autopilot.logging_setup import get_logger
from kdp_autopilot.production.kdp_specs import (
    POINTS_PER_INCH,
    KdpSpec,
    Margins,
    TrimSize,
    cover_geometry,
    interior_geometry,
    min_outside_margin,
    required_gutter,
)
from kdp_autopilot.quality.checks import FORMATTING_CHECKS, QualityCheck

log = get_logger("production.validate")

PT = POINTS_PER_INCH
NAMES = dict(FORMATTING_CHECKS)
FOOTER_ZONE_IN = 0.45  # page numbers are looked for this far above the bottom margin edge


@dataclass(frozen=True)
class BuildFiles:
    """What one production build wrote, and what the build says it wrote."""

    spec: KdpSpec
    trim: TrimSize
    paper: PaperType
    bleed: bool
    margins: Margins
    interior_pdf: Path | None
    cover_pdf: Path | None
    epub: Path | None
    front_png: Path | None
    kindle_jpg: Path | None
    recorded_pages: int
    numbered_pages: tuple[int, ...]
    chapter_pages: tuple[tuple[str, int], ...]
    expected_chapters: int
    unprintable: tuple[str, ...] = ()  # characters of the text that no font of the app has (production.glyphs)


# ------------------------------------------------------------------------------------------ PDF facts

@dataclass
class TextRun:
    x: float  # inches from the left edge of the page
    y: float  # baseline, inches from the bottom
    right: float  # estimated end of the run, from glyph widths and word spacing
    size: float  # points
    text: str


@dataclass
class PlacedImage:
    page: int
    pixels: tuple[int, int]
    box: tuple[float, float, float, float]  # x, y, width, height in inches

    @property
    def dpi(self) -> float:
        w, h = self.box[2], self.box[3]
        if w <= 0 or h <= 0:
            return 0.0
        return min(self.pixels[0] / w, self.pixels[1] / h)


@dataclass
class PdfFacts:
    pages: list[tuple[float, float]] = field(default_factory=list)  # (width, height) inches
    runs: dict[int, list[TextRun]] = field(default_factory=dict)
    extents: dict[int, list[tuple[float, float, float]]] = field(default_factory=dict)  # (left, right, y) inches
    fonts: dict[str, bool] = field(default_factory=dict)  # base font name -> embedded
    images: list[PlacedImage] = field(default_factory=list)


_BFCHAR = re.compile(rb"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>")


def _width_table(font) -> tuple[dict[str, float], float]:
    """Unicode character -> glyph width (1/1000 em) for a simple font, plus an average fallback."""
    try:
        widths = [float(w) for w in font.get("/Widths", [])]
        first = int(font.get("/FirstChar", 0))
    except Exception:
        return {}, 500.0
    average = (sum(w for w in widths if w > 0) / max(1, sum(1 for w in widths if w > 0))) if widths else 500.0
    table: dict[str, float] = {}
    to_unicode = font.get("/ToUnicode")
    if to_unicode is not None:
        try:
            data = to_unicode.get_object().get_data()
            for match in _BFCHAR.finditer(data.split(b"beginbfchar", 1)[-1] if b"beginbfchar" in data else b""):
                code = int(match.group(1), 16)
                try:
                    char = bytes.fromhex(match.group(2).decode()).decode("utf-16-be")
                except ValueError:  # not hex, or not UTF-16: this glyph keeps the average width
                    continue
                if 0 <= code - first < len(widths) and char and char != "\x00":
                    table.setdefault(char, widths[code - first])
        except Exception as exc:  # a damaged map only makes the width estimate rougher
            log.debug("Could not read a font's ToUnicode map (%s); using average widths", exc)
    return table, average


def _code_widths(font, cache: dict) -> tuple[dict[int, float], int, float, bool]:
    """Character code -> glyph width (1/1000 em) from a font's /Widths, plus an average and whether codes are
    two bytes (Type0 fonts, measured with the average only)."""
    if font is None:
        return {}, 0, 500.0, False
    key = ("codes", id(font))
    if key not in cache:
        two_byte = font.get("/Subtype") == "/Type0"
        try:
            widths = [float(w) for w in font.get("/Widths", [])]
            first = int(font.get("/FirstChar", 0))
        except Exception:
            widths, first = [], 0
        average = (sum(w for w in widths if w > 0) / max(1, sum(1 for w in widths if w > 0))) if widths else 500.0
        cache[key] = ({first + i: w for i, w in enumerate(widths)}, first, average, two_byte)
    return cache[key]


def _embedded(font) -> bool:
    font = font.get_object()
    subtype = font.get("/Subtype")
    if subtype == "/Type3":
        return True  # glyphs are drawn inside the PDF
    if subtype == "/Type0":
        descendants = font.get("/DescendantFonts")
        if not descendants:
            return False
        font = descendants[0].get_object()
    descriptor = font.get("/FontDescriptor")
    if descriptor is None:
        return False
    descriptor = descriptor.get_object()
    return any(key in descriptor for key in ("/FontFile", "/FontFile2", "/FontFile3"))


def _multiply(a, b):
    return [a[0] * b[0] + a[1] * b[2], a[0] * b[1] + a[1] * b[3],
            a[2] * b[0] + a[3] * b[2], a[2] * b[1] + a[3] * b[3],
            a[4] * b[0] + a[5] * b[2] + b[4], a[4] * b[1] + a[5] * b[3] + b[5]]


def _walk_resources(resources, reader, facts: PdfFacts, page_no: int, contents, ctm, depth: int = 0) -> None:
    """Record fonts and placed images; follows form XObjects (bounded depth)."""
    if resources is None or depth > 6:
        return
    resources = resources.get_object()
    fonts = resources.get("/Font")
    if fonts is not None:
        for name, ref in fonts.get_object().items():
            font = ref.get_object()
            base = str(font.get("/BaseFont", name))
            facts.fonts[base] = facts.fonts.get(base, True) and _embedded(font)
    xobjects = resources.get("/XObject")
    xobjects = xobjects.get_object() if xobjects is not None else {}
    if contents is None or not xobjects:  # nothing it could place
        return
    stack = []
    current = list(ctm)
    for operands, operator in ContentStream(contents, reader).operations:
        if operator == b"q":
            stack.append(current)
        elif operator == b"Q":
            current = stack.pop() if stack else list(ctm)
        elif operator == b"cm":
            current = _multiply([float(v) for v in operands], current)
        elif operator == b"Do" and operands:
            ref = xobjects.get(operands[0])
            if ref is None:
                continue
            xobject = ref.get_object()
            subtype = xobject.get("/Subtype")
            if subtype == "/Image":
                a, b, c, d, e, f = current
                width = math.hypot(a, b) / PT
                height = math.hypot(c, d) / PT
                facts.images.append(PlacedImage(page_no, (int(xobject.get("/Width", 0)),
                                                          int(xobject.get("/Height", 0))),
                                                (e / PT, f / PT, width, height)))
            elif subtype == "/Form":
                matrix = [float(v) for v in xobject.get("/Matrix", [1, 0, 0, 1, 0, 0])]
                _walk_resources(xobject.get("/Resources"), reader, facts, page_no, xobject,
                                _multiply(matrix, current), depth + 1)


def analyse_pdf(path: Path, *, text: bool = True) -> PdfFacts:
    reader = PdfReader(str(path))
    facts = PdfFacts()
    widths_cache: dict[int, tuple[dict[str, float], float]] = {}
    for index, page in enumerate(reader.pages, start=1):
        box = page.mediabox
        facts.pages.append((float(box.width) / PT, float(box.height) / PT))
        runs: list[TextRun] = []

        def visit(text, cm, tm, font, size, runs=runs):
            if not text or not text.strip():
                return
            x = tm[4] * cm[0] + tm[5] * cm[2] + cm[4]
            y = tm[4] * cm[1] + tm[5] * cm[3] + cm[5]
            scale = math.hypot(tm[0], tm[1]) * math.hypot(cm[0], cm[1])
            effective = float(size) * scale
            table, average = ({}, 500.0)
            if font is not None:
                key = id(font)
                if key not in widths_cache:
                    widths_cache[key] = _width_table(font)
                table, average = widths_cache[key]
            stripped = text.rstrip()
            advance = sum(table.get(ch, average) for ch in stripped) * effective / 1000
            runs.append(TextRun(x / PT, y / PT, (x + advance) / PT, effective, text))

        extents: list[tuple[float, float, float]] = []
        state = {"font": None, "size": 0.0, "tw": 0.0, "tc": 0.0, "tz": 1.0, "tm": None, "cursor": 0.0}
        fonts = page.get("/Resources", {}).get("/Font") if page.get("/Resources") else None

        def operand(op, args, cm, tm, state=state, extents=extents, fonts=fonts):
            # Measures where each piece of text really ends, from the font's /Widths and the spacing
            # operators (justified lines stretch or squeeze spaces with Tw), not from extracted text.
            try:
                if op == b"BT":
                    state.update(tm=None, cursor=0.0)
                elif op == b"Tf" and len(args) >= 2:
                    font = fonts.get(args[0]) if fonts is not None else None
                    state["font"] = font.get_object() if font is not None else None
                    state["size"] = float(args[1])
                elif op == b"Tw" and args:
                    state["tw"] = float(args[0])
                elif op == b"Tc" and args:
                    state["tc"] = float(args[0])
                elif op == b"Tz" and args:
                    state["tz"] = float(args[0]) / 100
                elif op in (b"Tj", b"TJ", b"'", b'"') and args:
                    if op == b'"' and len(args) >= 3:
                        state["tw"], state["tc"] = float(args[0]), float(args[1])
                    items = args[-1] if op == b"TJ" else [args[-1]]
                    key = tuple(float(v) for v in tm) + tuple(float(v) for v in cm)
                    if key != state["tm"]:
                        state.update(tm=key, cursor=0.0)
                    width_of, first, average, two_byte = _code_widths(state["font"], widths_cache)
                    size, advance = state["size"], 0.0
                    for item in items:
                        if isinstance(item, (int, float)) or hasattr(item, "as_numeric"):
                            advance -= float(item) / 1000 * size
                            continue
                        data = item.original_bytes if hasattr(item, "original_bytes") else bytes(item)
                        codes = ([int.from_bytes(data[i:i + 2], "big") for i in range(0, len(data) - 1, 2)]
                                 if two_byte else list(data))
                        for code in codes:
                            w = width_of.get(code, average) if not two_byte else average
                            advance += w / 1000 * size + state["tc"] + (state["tw"] if code == 32 and not two_byte
                                                                         else 0.0)
                    advance *= state["tz"]
                    scale_x = math.hypot(tm[0], tm[1]) * math.hypot(cm[0], cm[1])
                    x0 = tm[4] * cm[0] + tm[5] * cm[2] + cm[4] + state["cursor"] * scale_x
                    y0 = tm[4] * cm[1] + tm[5] * cm[3] + cm[5]
                    # Leading and trailing spaces take room but put no ink on the page.
                    extents.append((x0 / PT, (x0 + advance * scale_x) / PT, y0 / PT))
                    state["cursor"] += advance
            except Exception as exc:  # an operator this reader does not follow: skip it, keep checking the page
                log.debug("Skipped a PDF text operator while measuring margins (%s)", exc)

        if text:
            page.extract_text(visitor_text=visit, visitor_operand_before=operand)
        facts.runs[index] = runs
        facts.extents[index] = extents
        _walk_resources(page.get("/Resources"), reader, facts, index, page.get_contents(), [1, 0, 0, 1, 0, 0])
    return facts


# ------------------------------------------------------------------------------------------ helpers

def _check(key: str, status: CheckStatus, detail: str, evidence: list[str] | tuple[str, ...] = ()) -> QualityCheck:
    return QualityCheck(QualityCategory.FORMATTING, key, NAMES[key], status, detail, tuple(evidence)[:12])


def _pages_text(pages: list[int], limit: int = 8) -> str:
    shown = ", ".join(str(p) for p in pages[:limit])
    return shown + (f" and {len(pages) - limit} more" if len(pages) > limit else "")


def _norm(text: str) -> str:
    """Letters and digits only, small, with ligatures, accents and small digits taken apart. A title set in two fonts
    (CO₂: the ₂ from the fallback font) comes out of the PDF in two runs with a space between them."""
    return "".join(ch for ch in unicodedata.normalize("NFKD", text).casefold() if ch.isalnum())


# ------------------------------------------------------------------------------------------ checks

def check_page_dimensions(files: BuildFiles, facts: PdfFacts) -> QualityCheck:
    geometry = interior_geometry(files.spec, files.trim, files.bleed, files.margins)
    tol = files.spec.dimension_tolerance_in
    if files.trim.key not in {t.key for t in files.spec.trim_sizes}:
        return _check("page_dimensions", CheckStatus.FAIL,
                      f"Trim size {files.trim.label} is not in the KDP spec profile's list of trim sizes.")
    wrong = [i for i, (w, h) in enumerate(facts.pages, start=1)
             if abs(w - geometry.page_width) > tol or abs(h - geometry.page_height) > tol]
    if not facts.pages:
        return _check("page_dimensions", CheckStatus.FAIL, "The interior PDF has no pages.")
    expected = f"{geometry.page_width:.3f} x {geometry.page_height:.3f} in"
    if wrong:
        w, h = facts.pages[wrong[0] - 1]
        return _check("page_dimensions", CheckStatus.FAIL,
                      f"{len(wrong)} page(s) are not {expected} (page {wrong[0]} is {w:.3f} x {h:.3f} in).",
                      [f"Pages: {_pages_text(wrong)}"])
    return _check("page_dimensions", CheckStatus.PASS,
                  f"All {len(facts.pages)} pages measure {expected} (trim {files.trim.label}"
                  f"{' plus bleed' if files.bleed else ''}).")


def _text_bounds(files: BuildFiles, facts: PdfFacts):
    """Per page: (left, right, bottom, top) of all text, in inches, relative to the trimmed page."""
    geometry = interior_geometry(files.spec, files.trim, files.bleed, files.margins)
    bounds = {}
    for page_no, runs in facts.runs.items():
        if not runs:
            continue
        trim = geometry.trim_box(page_no)
        measured = facts.extents.get(page_no) or []
        lefts = [e[0] for e in measured] or [r.x for r in runs]
        rights = [e[1] for e in measured] or [r.right for r in runs]
        left = min(lefts) - trim.x
        right = trim.right - max(rights)
        bottom = min(r.y - 0.22 * r.size / PT for r in runs) - trim.y
        top = trim.top - max(r.y + 0.72 * r.size / PT for r in runs)
        bounds[page_no] = (left, right, bottom, top)
    return geometry, bounds


def check_margins(files: BuildFiles, facts: PdfFacts) -> QualityCheck:
    geometry, bounds = _text_bounds(files, facts)
    if not bounds:
        return _check("margins", CheckStatus.FAIL, "No text was found in the interior PDF, so margins could not "
                                                    "be measured.")
    tol = max(files.spec.dimension_tolerance_in, 0.02)
    floor = min_outside_margin(files.spec, files.bleed)
    gutter = required_gutter(files.spec, len(facts.pages))
    m = files.margins
    too_close, outside_owner = [], []
    for page_no, (left, right, bottom, top) in bounds.items():
        inside, outside = (left, right) if page_no % 2 == 1 else (right, left)
        if min(outside, top, bottom) < floor - tol or inside < gutter - tol:
            too_close.append(page_no)
        elif min(outside - m.outside, top - m.top, bottom - m.bottom, inside - m.inside) < -tol:
            outside_owner.append(page_no)
    smallest = min(min(b[0], b[1], b[2], b[3]) for b in bounds.values())
    if m.outside < floor - 1e-9 or min(m.top, m.bottom) < floor - 1e-9:
        return _check("margins", CheckStatus.FAIL,
                      f"The margins used ({m.top:.3f} top, {m.bottom:.3f} bottom, {m.outside:.3f} outside) are "
                      f"below KDP's minimum of {floor:.3f} in.")
    if too_close:
        return _check("margins", CheckStatus.FAIL,
                      f"Text comes closer to the page edge than KDP's minimum ({floor:.3f} in, gutter "
                      f"{gutter:.3f} in) on {len(too_close)} page(s).", [f"Pages: {_pages_text(too_close)}"])
    if outside_owner:
        return _check("margins", CheckStatus.WARNING,
                      f"Text stays inside KDP's minimums but goes past the margins you chose on "
                      f"{len(outside_owner)} page(s).", [f"Pages: {_pages_text(outside_owner)}"])
    return _check("margins", CheckStatus.PASS,
                  f"Text on all {len(bounds)} pages with text stays inside the margins (top {m.top:.3f}, bottom "
                  f"{m.bottom:.3f}, outside {m.outside:.3f} in; KDP minimum {floor:.3f} in). Line ends are "
                  f"measured from the fonts' glyph widths and spacing.",
                  [f"Closest text to any edge: {smallest:.3f} in"])


def check_gutter(files: BuildFiles, facts: PdfFacts) -> QualityCheck:
    pages = len(facts.pages)
    need = required_gutter(files.spec, pages)
    if files.margins.inside < need - 1e-9:
        return _check("gutter", CheckStatus.FAIL,
                      f"The inside margin is {files.margins.inside:.3f} in, but {pages} pages need at least "
                      f"{need:.3f} in.")
    _, bounds = _text_bounds(files, facts)
    if not bounds:
        return _check("gutter", CheckStatus.FAIL, "No text was found, so the gutter could not be measured.")
    tol = max(files.spec.dimension_tolerance_in, 0.02)
    inside = {p: (b[0] if p % 2 == 1 else b[1]) for p, b in bounds.items()}
    narrow = [p for p, value in inside.items() if value < need - tol]
    if narrow:
        return _check("gutter", CheckStatus.FAIL,
                      f"Text reaches into the gutter (needed {need:.3f} in for {pages} pages) on {len(narrow)} "
                      f"page(s).", [f"Pages: {_pages_text(narrow)}"])
    return _check("gutter", CheckStatus.PASS,
                  f"Inside margin {files.margins.inside:.3f} in meets the {need:.3f} in KDP needs for {pages} "
                  f"pages; the closest text to the spine is {min(inside.values()):.3f} in away.")


def check_bleed(files: BuildFiles, facts: PdfFacts, cover: PdfFacts | None) -> QualityCheck:
    spec = files.spec
    tol = spec.dimension_tolerance_in
    evidence = []
    if files.bleed:
        expect = (files.trim.width_in + spec.bleed_in, files.trim.height_in + 2 * spec.bleed_in)
        bad = [i for i, (w, h) in enumerate(facts.pages, 1) if abs(w - expect[0]) > tol or abs(h - expect[1]) > tol]
        if bad:
            return _check("bleed", CheckStatus.FAIL, f"Bleed was chosen but {len(bad)} page(s) do not include it.",
                          [f"Pages: {_pages_text(bad)}"])
        evidence.append(f"Interior pages include {spec.bleed_in} in bleed on the top, bottom and outside edge.")
    else:
        geometry = interior_geometry(spec, files.trim, False, files.margins)
        edge = [img.page for img in facts.images
                if img.box[0] < spec.bleed_in or img.box[1] < spec.bleed_in
                or img.box[0] + img.box[2] > geometry.page_width - spec.bleed_in
                or img.box[1] + img.box[3] > geometry.page_height - spec.bleed_in]
        if edge:
            return _check("bleed", CheckStatus.FAIL,
                          "Images reach the page edge but the interior was built without bleed.",
                          [f"Pages: {_pages_text(sorted(set(edge)))}"])
        evidence.append("No bleed chosen: nothing in the interior reaches the page edge.")
    if cover is None or not cover.pages:
        return _check("bleed", CheckStatus.FAIL, "The cover PDF is missing, so its bleed could not be checked.",
                      evidence)
    width, height = cover.pages[0]
    covering = [img for img in cover.images
                if img.box[0] <= tol and img.box[1] <= tol and img.box[2] >= width - tol
                and img.box[3] >= height - tol]
    if not covering:
        return _check("bleed", CheckStatus.WARNING,
                      "The cover artwork does not visibly fill the whole page, so it may not reach the bleed edge.",
                      evidence)
    evidence.append(f"Cover artwork fills the full page including {spec.bleed_in} in bleed on every side.")
    return _check("bleed", CheckStatus.PASS, " ".join(evidence), evidence)


def check_pagination(files: BuildFiles, facts: PdfFacts) -> QualityCheck:
    pages = len(facts.pages)
    limits = files.spec.paper[files.paper]
    if not limits.min_pages <= pages <= limits.max_pages:
        return _check("pagination", CheckStatus.FAIL,
                      f"{pages} pages is outside the {limits.min_pages} to {limits.max_pages} pages allowed for "
                      f"this paper type.")
    if not files.numbered_pages:
        return _check("pagination", CheckStatus.FAIL, "The build recorded no numbered pages.")
    geometry = interior_geometry(files.spec, files.trim, files.bleed, files.margins)
    missing = []
    for page_no in files.numbered_pages:
        trim = geometry.trim_box(page_no)
        limit = trim.y + files.margins.bottom + FOOTER_ZONE_IN
        found = any(r.text.strip() == str(page_no) and r.y <= limit for r in facts.runs.get(page_no, []))
        if not found:
            missing.append(page_no)
    if missing:
        return _check("pagination", CheckStatus.FAIL,
                      f"The page number is missing or wrong on {len(missing)} page(s).",
                      [f"Pages: {_pages_text(missing)}"])
    first, last = files.numbered_pages[0], files.numbered_pages[-1]
    detail = (f"{pages} pages (allowed {limits.min_pages} to {limits.max_pages}); page numbers {first} to {last} "
              f"were read back from the PDF.")
    if pages % 2:
        detail += " The page count is odd; KDP adds a blank last page."
    return _check("pagination", CheckStatus.PASS, detail)


def check_font_embedding(files: BuildFiles, interior: PdfFacts | None, cover: PdfFacts | None) -> QualityCheck:
    if interior is None:
        return _check("font_embedding", CheckStatus.FAIL, "The interior PDF could not be read.")
    fonts = dict(interior.fonts)
    if cover is not None:
        fonts.update({f"cover: {k}": v for k, v in cover.fonts.items()})
    missing = sorted(name for name, embedded in fonts.items() if not embedded)
    if missing:
        return _check("font_embedding", CheckStatus.FAIL,
                      f"{len(missing)} font(s) are not embedded; KDP needs every font embedded.", missing)
    if not interior.fonts:
        return _check("font_embedding", CheckStatus.FAIL, "No fonts were found in the interior PDF.")
    boxed = _box_pages(files.interior_pdf) if files.interior_pdf is not None else []
    if files.unprintable or boxed:
        from kdp_autopilot.quality.page_check import show_character

        lacking = list(files.unprintable)
        which = (", ".join(show_character(c) for c in lacking[:8]) + (" and more" if len(lacking) > 8 else "")) if lacking else "a character"
        where = f" (page {', '.join(map(str, boxed[:8]))})" if boxed else ""
        return _check("font_embedding", CheckStatus.FAIL,
                      f"All {len(fonts)} fonts are embedded, but no font of the app has {which}, so the print file shows an empty box "
                      f"in its place{where}. This is most often an emoji. Replace it in the text with words or another character, then "
                      "make the files again.", [show_character(c) for c in lacking[:20]] or [f"Empty box on page {n}" for n in boxed[:12]])
    names = sorted({re.sub(r"^/?[A-Z]{6}\+", "", n).lstrip("/") for n in interior.fonts})
    return _check("font_embedding", CheckStatus.PASS,
                  f"All {len(fonts)} fonts in the PDFs are embedded.", names)


def _box_pages(path: Path) -> list[int]:
    """The pages of a PDF that print an empty box (a character that its font lacks), from what each page really draws."""
    from kdp_autopilot.quality.page_check import _read_pages

    return [n for n, page in enumerate(_read_pages(path), start=1) if page.boxes]


def check_image_resolution(files: BuildFiles, interior: PdfFacts | None, cover: PdfFacts | None) -> QualityCheck:
    spec = files.spec
    minimum = spec.min_image_dpi
    if cover is None or not cover.images:
        return _check("image_resolution", CheckStatus.FAIL, "No cover artwork was found to measure.")
    placed = list(cover.images) + list(interior.images if interior else [])
    evidence = [f"Cover artwork: {cover.images[0].pixels[0]} x {cover.images[0].pixels[1]} px at "
                f"{cover.images[0].dpi:.0f} dpi"]
    low = [img for img in placed if img.dpi < minimum - 0.5]
    status = CheckStatus.PASS
    problems = []
    for img in low:
        where = "cover" if img in cover.images else f"interior page {img.page}"
        problems.append(f"{where}: {img.dpi:.0f} dpi")
        status = _worst(status, CheckStatus.FAIL if img.dpi < minimum / 2 else CheckStatus.WARNING)
    for label, path, want in (("Front cover PNG", files.front_png,
                               (math.ceil(files.trim.width_in * minimum), math.ceil(files.trim.height_in * minimum))),
                              ("Kindle cover JPG", files.kindle_jpg,
                               (spec.kindle_cover_width_px, spec.kindle_cover_height_px))):
        if path is None or not path.exists():
            return _check("image_resolution", CheckStatus.FAIL, f"The {label} is missing.")
        with Image.open(path) as image:
            size = image.size
        evidence.append(f"{label}: {size[0]} x {size[1]} px")
        if label.startswith("Kindle"):
            if size[0] < spec.kindle_cover_min_width_px or size[1] < spec.kindle_cover_min_height_px:
                problems.append(f"{label} is below KDP's minimum of {spec.kindle_cover_min_width_px} x "
                                f"{spec.kindle_cover_min_height_px} px")
                status = _worst(status, CheckStatus.FAIL)
            elif size[0] < want[0] or size[1] < want[1]:
                problems.append(f"{label} is smaller than the recommended {want[0]} x {want[1]} px")
                status = _worst(status, CheckStatus.WARNING)
        elif size[0] < want[0] - 1 or size[1] < want[1] - 1:
            dpi = min(size[0] / files.trim.width_in, size[1] / files.trim.height_in)
            problems.append(f"{label} is {dpi:.0f} dpi at the trim size")
            status = _worst(status, CheckStatus.FAIL if dpi < minimum / 2 else CheckStatus.WARNING)
    if status == CheckStatus.PASS:
        return _check("image_resolution", status,
                      f"Every image meets {minimum} dpi at its printed size ({len(placed)} placed in the PDFs).",
                      evidence)
    return _check("image_resolution", status, "Some images are below the required resolution: "
                  + "; ".join(problems) + ".", evidence)


def _rank(status: CheckStatus) -> int:
    return {CheckStatus.PASS: 0, CheckStatus.WARNING: 1, CheckStatus.FAIL: 2, CheckStatus.NOT_EVALUABLE: 3}[status]


def _worst(*statuses: CheckStatus) -> CheckStatus:
    return max(statuses, key=_rank)


def check_missing_pages(files: BuildFiles, facts: PdfFacts) -> QualityCheck:
    pages = len(facts.pages)
    if pages != files.recorded_pages:
        return _check("missing_pages", CheckStatus.FAIL,
                      f"The interior PDF has {pages} pages but the build recorded {files.recorded_pages}.")
    if len(files.chapter_pages) != files.expected_chapters:
        return _check("missing_pages", CheckStatus.FAIL,
                      f"The manuscript has {files.expected_chapters} chapters but the PDF has "
                      f"{len(files.chapter_pages)} chapter openings.")
    lost = []
    for title, page_no in files.chapter_pages:
        text = _norm(" ".join(r.text for r in facts.runs.get(page_no, [])))
        if not page_no or page_no > pages or _norm(title) not in text:
            lost.append(f"'{title}' (page {page_no})")
    if lost:
        return _check("missing_pages", CheckStatus.FAIL,
                      f"{len(lost)} chapter opening(s) were not found where the build placed them.", lost)
    empty = [p for p in range(1, pages + 1) if not facts.runs.get(p)]
    detail = (f"All {pages} pages are present and each of the {files.expected_chapters} chapters opens on its "
              f"recorded page.")
    if empty:
        detail += f" {len(empty)} page(s) hold no text (pictures, or empty pages before chapters and at the end)."
    return _check("missing_pages", CheckStatus.PASS, detail)


def check_cover_dimensions(files: BuildFiles, interior: PdfFacts, cover: PdfFacts | None) -> QualityCheck:
    spec = files.spec
    tol = spec.dimension_tolerance_in
    if cover is None:
        return _check("cover_dimensions", CheckStatus.FAIL, "The paperback cover PDF is missing or unreadable.")
    if len(cover.pages) != 1:
        return _check("cover_dimensions", CheckStatus.FAIL,
                      f"The cover PDF should have 1 page; it has {len(cover.pages)}.")
    geometry = cover_geometry(spec, files.trim, len(interior.pages), files.paper)
    width, height = cover.pages[0]
    evidence = [f"Interior pages: {len(interior.pages)}", f"Spine: {geometry.spine:.4f} in",
                f"Expected: {geometry.width:.4f} x {geometry.height:.4f} in",
                f"Cover PDF: {width:.4f} x {height:.4f} in"]
    if abs(width - geometry.width) > tol or abs(height - geometry.height) > tol:
        return _check("cover_dimensions", CheckStatus.FAIL,
                      "The cover size does not match the size calculated from the interior's page count. Build "
                      "the cover again after the interior.", evidence)
    if files.front_png is None or not files.front_png.exists():
        return _check("cover_dimensions", CheckStatus.FAIL, "The front cover PNG is missing.", evidence)
    with Image.open(files.front_png) as image:
        fw, fh = image.size
    if abs(fw / fh - files.trim.width_in / files.trim.height_in) > 0.01:
        return _check("cover_dimensions", CheckStatus.FAIL,
                      f"The front cover PNG ({fw} x {fh}) does not have the shape of the {files.trim.label} trim.",
                      evidence)
    if files.kindle_jpg is None or not files.kindle_jpg.exists():
        return _check("cover_dimensions", CheckStatus.FAIL, "The Kindle cover JPG is missing.", evidence)
    with Image.open(files.kindle_jpg) as image:
        kw, kh = image.size
    target = spec.kindle_cover_height_px / spec.kindle_cover_width_px
    evidence.append(f"Kindle cover: {kw} x {kh} px")
    if abs(kh / kw - target) > 0.02:
        return _check("cover_dimensions", CheckStatus.WARNING,
                      f"The Kindle cover is {kw} x {kh} px; the profile's recommended shape is "
                      f"{spec.kindle_cover_width_px} x {spec.kindle_cover_height_px}.", evidence)
    return _check("cover_dimensions", CheckStatus.PASS,
                  f"Full cover is {width:.3f} x {height:.3f} in: two {files.trim.label} panels, a "
                  f"{geometry.spine:.3f} in spine for {len(interior.pages)} pages, and {spec.bleed_in} in bleed.",
                  evidence)


# ------------------------------------------------------------------------------------------ EPUB

_OPF = "{http://www.idpf.org/2007/opf}"
_DC = "{http://purl.org/dc/elements/1.1/}"


def _parse_xml(data: bytes):
    if b"<!ENTITY" in data:
        raise ValueError("XML entity declarations are not allowed")
    return ElementTree.fromstring(data)


def check_epub(path: Path | None) -> QualityCheck:
    if path is None or not path.exists():
        return _check("epub_structure", CheckStatus.FAIL, "The EPUB file is missing.")
    problems: list[str] = []
    warnings: list[str] = []
    try:
        with zipfile.ZipFile(path) as archive:
            infos = archive.infolist()
            names = {i.filename for i in infos}
            if any(n.startswith("/") or ".." in n.split("/") for n in names):
                return _check("epub_structure", CheckStatus.FAIL, "The EPUB contains unsafe file paths.")
            first = infos[0] if infos else None
            if first is None or first.filename != "mimetype":
                problems.append("'mimetype' must be the first file")
            elif first.compress_type != zipfile.ZIP_STORED:
                problems.append("'mimetype' must be stored without compression")
            elif archive.read("mimetype") != b"application/epub+zip":
                problems.append("'mimetype' must contain application/epub+zip")
            if "META-INF/container.xml" not in names:
                return _check("epub_structure", CheckStatus.FAIL, "META-INF/container.xml is missing.", problems)
            container = _parse_xml(archive.read("META-INF/container.xml"))
            rootfile = container.find(".//{urn:oasis:names:tc:opendocument:xmlns:container}rootfile")
            opf_path = rootfile.get("full-path") if rootfile is not None else None
            if not opf_path or opf_path not in names:
                return _check("epub_structure", CheckStatus.FAIL, "The package (OPF) file named in container.xml "
                                                                   "is missing.", problems)
            opf = _parse_xml(archive.read(opf_path))
            base = posixpath.dirname(opf_path)
            metadata = opf.find(f"{_OPF}metadata")
            if metadata is None:
                return _check("epub_structure", CheckStatus.FAIL, "The package has no metadata.", problems)
            for tag, label in (("title", "title"), ("language", "language"), ("identifier", "identifier")):
                element = metadata.find(f"{_DC}{tag}")
                if element is None or not (element.text or "").strip():
                    problems.append(f"metadata has no {label}")
            unique = opf.get("unique-identifier")
            if unique and metadata.find(f"{_DC}identifier[@id='{unique}']") is None:
                problems.append("unique-identifier does not point at an identifier")
            manifest = {item.get("id"): item for item in opf.iter(f"{_OPF}item")}
            for item in manifest.values():
                href = posixpath.normpath(posixpath.join(base, unquote(item.get("href", ""))))
                if href not in names:
                    problems.append(f"manifest file missing: {item.get('href')}")
            spine = [ref.get("idref") for ref in opf.iter(f"{_OPF}itemref")]
            if not spine:
                problems.append("the spine is empty")
            for idref in spine:
                if idref not in manifest:
                    problems.append(f"spine refers to unknown item '{idref}'")
            version = opf.get("version", "")
            if version.startswith("3") and not any("nav" in (i.get("properties") or "").split()
                                                   for i in manifest.values()):
                problems.append("EPUB 3 needs a navigation document")
            if not any("cover-image" in (i.get("properties") or "").split() for i in manifest.values()):
                warnings.append("no cover image is marked in the package")
            xhtml = [i for i in manifest.values() if i.get("media-type") == "application/xhtml+xml"]
            for item in xhtml:
                href = posixpath.normpath(posixpath.join(base, unquote(item.get("href", ""))))
                if href not in names:
                    continue
                data = archive.read(href)
                try:
                    _parse_xml(data)
                except Exception:
                    problems.append(f"{item.get('href')} is not well-formed XHTML")
                    continue
                lowered = data.lower()
                if b"<script" in lowered:
                    problems.append(f"{item.get('href')} contains a script")
                if re.search(rb"<(img|link|audio|video|source)[^>]+(src|href)=\"https?:", lowered):
                    problems.append(f"{item.get('href')} loads a remote resource")
    except zipfile.BadZipFile:
        return _check("epub_structure", CheckStatus.FAIL, "The EPUB is not a valid zip file.")
    except Exception as exc:  # anything unreadable is a failure, never a pass
        return _check("epub_structure", CheckStatus.FAIL, f"The EPUB could not be read: {exc}.")
    if problems:
        return _check("epub_structure", CheckStatus.FAIL,
                      f"{len(problems)} structural problem(s) found in the EPUB.", problems + warnings)
    note = ("Structure checked: mimetype, container, package metadata (title, language, identifier), manifest, "
            "spine, navigation and well-formed XHTML. This is the app's own check, not the official EPUBCheck.")
    if warnings:
        return _check("epub_structure", CheckStatus.WARNING, note + " " + "; ".join(warnings).capitalize() + ".",
                      warnings)
    return _check("epub_structure", CheckStatus.PASS, note, [f"{len(xhtml)} XHTML files, {len(spine)} in the spine"])


# ------------------------------------------------------------------------------------------ entry point

def validate_build(files: BuildFiles) -> list[QualityCheck]:
    """Run all ten formatting checks against the files on disk. Never raises."""
    results: dict[str, QualityCheck] = {}

    def guarded(key, fn, *args):
        try:
            results[key] = fn(*args)
        except Exception as exc:
            results[key] = _check(key, CheckStatus.FAIL, f"This check could not run on the files: {exc}.")

    interior = cover = None
    interior_error = cover_error = None
    if files.interior_pdf is None or not files.interior_pdf.exists():
        interior_error = "The interior PDF is missing."
    else:
        try:
            interior = analyse_pdf(files.interior_pdf)
        except Exception as exc:
            interior_error = f"The interior PDF could not be read: {exc}."
    if files.cover_pdf is not None and files.cover_pdf.exists():
        try:
            cover = analyse_pdf(files.cover_pdf)
        except Exception as exc:
            cover_error = f"The cover PDF could not be read: {exc}."

    interior_checks = (("page_dimensions", check_page_dimensions), ("margins", check_margins),
                       ("gutter", check_gutter), ("pagination", check_pagination),
                       ("missing_pages", check_missing_pages))
    for key, fn in interior_checks:
        if interior is None:
            results[key] = _check(key, CheckStatus.FAIL, interior_error or "The interior PDF is missing.")
        else:
            guarded(key, fn, files, interior)
    if interior is None:
        for key in ("bleed", "cover_dimensions"):
            results[key] = _check(key, CheckStatus.FAIL, interior_error or "The interior PDF is missing.")
    else:
        guarded("bleed", check_bleed, files, interior, cover)
        if cover_error:
            results["cover_dimensions"] = _check("cover_dimensions", CheckStatus.FAIL, cover_error)
        else:
            guarded("cover_dimensions", check_cover_dimensions, files, interior, cover)
    guarded("font_embedding", check_font_embedding, files, interior, cover)
    guarded("image_resolution", check_image_resolution, files, interior, cover)
    guarded("epub_structure", check_epub, files.epub)
    return [results[key] for key, _ in FORMATTING_CHECKS]
