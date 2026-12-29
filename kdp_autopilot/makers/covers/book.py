"""The finished covers: the front picture, the small preview, and the paperback cover with its back and spine.

The back shows the back cover text on a paper panel and, for coloring books, puzzle books and journals, three of the
book's own pages. KDP's barcode corner stays free of words and pictures.
"""

from __future__ import annotations

import io
import math
from collections.abc import Callable, Sequence
from pathlib import Path

from PIL import Image
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas

from kdp_autopilot.makers.covers import art
from kdp_autopilot.makers.covers.board import (
    Board,
    cap_height,
    face_for,
    fit,
    light,
    mix,
    name_of,
    paragraphs,
    readable,
    width_of,
)
from kdp_autopilot.makers.covers.fronts import SAFE, Job, get_layout, split_title
from kdp_autopilot.production.cover import CoverResult
from kdp_autopilot.production.kdp_specs import POINTS_PER_INCH, CoverGeometry, KdpSpec, barcode_box
from kdp_autopilot.production.page_images import picture_of

PT = POINTS_PER_INCH
Sample = Callable[[Board, float, float], None]  # draws one page of the book in a box of this size from (0, 0)


def _front(b: Board, job: Job, w: float, h: float, bleed: float, dpi: float) -> None:
    with b.inside([(0, -bleed), (w + bleed, -bleed), (w + bleed, h + bleed), (0, h + bleed)]):
        get_layout(job.kind, job.layout).draw(b, job, w, h, bleed, dpi / PT)


def front_image(job: Job, width_in: float, height_in: float, width_px: int) -> Image.Image:
    """The front cover at its trimmed shape, exactly this many pixels wide."""
    w, h = width_in * PT, height_in * PT
    board = Board(w, h)
    _front(board, job, w, h, 9.0, width_px / width_in)
    return picture_of(board.finish(), width_px)


def encoded(image: Image.Image, kind: str = "PNG", dpi: int = 72) -> bytes:
    out = io.BytesIO()
    if kind == "PNG":
        image.save(out, format="PNG", dpi=(dpi, dpi))
    else:
        image.save(out, format="JPEG", quality=94, subsampling=0, dpi=(dpi, dpi))
    return out.getvalue()


def _text_panel(job: Job, w: float, room: float) -> tuple[float, list[list[str]], str, bool]:
    """(size, wrapped paragraphs, lettering, all of it fits) of the back cover text."""
    size, smallest = min(max(w / 23, 14.0), 19.0), 7.5
    while True:
        face = face_for("sans", job.back_text)
        blocks = paragraphs(job.back_text, face, size, w)
        need = _text_height(blocks, size)
        if need <= room or size <= smallest:
            return size, blocks, face, need <= room + 0.5
        size -= 0.25


def _text_height(blocks: Sequence[Sequence[str]], size: float) -> float:
    lines = sum(len(b) for b in blocks)
    return lines * size * 1.42 + max(len(blocks) - 1, 0) * size * 0.55


def _back(b: Board, job: Job, samples: Sequence[Sample], w: float, h: float, bleed: float, barcode: tuple[float, float]
          ) -> bool:
    """The back panel; its (0, 0) is the top-left corner of the trimmed back. ``barcode`` is the left and top edge of
    the area KDP keeps for its barcode. Returns whether all the words fit."""
    c = job.colors
    dark = light(c.ground) < 0.35
    b.rect(-bleed, -bleed, w + bleed, h + 2 * bleed, c.ground)
    bar_x, bar_y = barcode
    foot = min(bar_y, h * 0.86) - h * 0.025
    left = SAFE * 1.45
    room_w = w - 2 * left
    title = readable(c.ground, c.title)
    main, _ = split_title(job.title)
    name = fit(main, job.face, room_w, h * 0.12, w * 0.075, 12, max_lines=2, leading=1.12)
    head = b.block(left, SAFE * 1.45, name, title, align="left")
    b.rect(left, head + name.tail + h * 0.018, w * 0.13, h * 0.0075, c.accent)
    top = head + name.tail + h * 0.018 + h * 0.04
    size, blocks, face, fits = _text_panel(job, room_w, (foot - top) * (0.5 if samples else 0.94))
    if samples and (size < 10.5 or not fits):  # a long text gets the whole panel
        samples = ()
        size, blocks, face, fits = _text_panel(job, room_w, foot - top)
    y = top + size * 0.8
    for block in blocks:
        for line in block:
            if y > foot:
                break
            b.words(left, y, line, face, size, title, align="left")
            y += size * 1.42
        y += size * 0.55
    if samples:
        _samples(b, job, samples, left, y + h * 0.012, room_w, foot - y - h * 0.012)
    else:
        _mark(b, job, w, h, y, foot, dark)
    return fits


def _samples(b: Board, job: Job, samples: Sequence[Sample], x: float, y: float, w: float, h: float) -> None:
    """The pages lying side by side, a little over each other when there are three."""
    n = len(samples)
    each = min(w * {1: 0.5, 2: 0.46}.get(n, 0.385), h * 0.9 / 1.29)
    if each < 40:
        return
    tall = each * 1.29
    step = min((w - each) / max(n - 1, 1), each * 1.08)
    start = x + (w - each - step * (n - 1)) / 2
    top = y + (h - tall) / 2
    for k in sorted(range(n), key=lambda k: k == n // 2):  # the middle one last, on top
        with b.at(start + k * step + each / 2, top + tall / 2, (-4.0, 1.0, 4.5)[k % 3]), b.at(-each / 2, -tall / 2):
            b.shadow(0, 0, each, tall, 4, 10, 0.4)
            b.rect(0, 0, each, tall, "#ffffff", r=3)
            pad = each * 0.07
            with b.at(pad, pad):
                samples[k](b, each - 2 * pad, tall - 2 * pad)


def _mark(b: Board, job: Job, w: float, h: float, y: float, foot: float, dark: bool) -> None:
    """A small sign of the front's picture under a text without page pictures."""
    c = job.colors
    if foot - y < h * 0.09:
        return
    size = min((foot - y) * 0.5, w * 0.075)
    top = y + (foot - y - size) / 2
    x = SAFE * 1.45
    for k in range(4):
        fill = c.art[k % len(c.art)]
        with b.at(x + k * size * 1.12 + size / 2, top + size / 2, k * 90):
            half = size / 2
            b.shape([(-half, -half), (half, -half), (half, half)] if k % 2 else
                    [(-half, half), *_quarter(size, half)], fill)


def _quarter(size: float, half: float) -> list[tuple[float, float]]:
    return [(-half + size * math.sin(t * math.pi / 24), half - size * math.cos(t * math.pi / 24)) for t in range(13)]


def _spine(b: Board, job: Job, x: float, top: float, thick: float, long: float, margin: float) -> bool:
    """Title and author from top to bottom of the spine. Returns False when there is no room for readable words."""
    c = job.colors
    colour = readable(c.ground, c.title)
    face = face_for(job.face, job.title)
    author = face_for("sans-bold", job.author.upper())
    room = thick - 2 * margin
    inset = max(margin, 0.45 * PT)
    size = min(room / 1.02, thick * 0.62, 30.0)  # capitals and tails stay inside the margins

    def needed(s: float) -> float:
        return width_of(job.title, face, s) + s * 1.2 + width_of(job.author.upper(), author, s * 0.62, s * 0.05)

    size = min(size, size * (long - 2 * inset) / max(needed(size), 1))
    if size < 4:
        return False
    with b.at(x + thick / 2, top + inset, 90):
        b.words(0, size * cap_height(face) / 2, job.title, face, size, colour, align="left")
        small = size * 0.62
        b.words(long - 2 * inset, small * cap_height(author) / 2, job.author.upper(), author, small,
                mix(colour, c.accent, 0.35) if light(c.ground) < 0.35 else colour, align="right", spacing=small * 0.08)
    return True


def render_full_cover(path: Path, job: Job, samples: Sequence[Sample], spec: KdpSpec, geometry: CoverGeometry) -> CoverResult:
    dpi = spec.min_image_dpi
    width, height, bleed = geometry.width * PT, geometry.height * PT, geometry.bleed * PT
    trim_w, trim_h = geometry.front.width * PT, geometry.trim.height_in * PT
    barcode = barcode_box(spec, geometry)
    board = Board(width, height)
    board.rect(0, 0, width, height, job.colors.ground)
    with board.at(geometry.back.x * PT, bleed):
        fits = _back(board, job, samples, geometry.back.width * PT, trim_h, bleed,
                     ((barcode.x - geometry.back.x) * PT, (geometry.height - geometry.bleed - barcode.top) * PT))
    with board.at(geometry.front.x * PT, bleed):
        _front(board, job, trim_w, trim_h, bleed, dpi)
    spine = geometry.spine_box
    board.rect(spine.x * PT, 0, spine.width * PT, height, job.colors.ground)
    notes = []
    if not geometry.spine_text:
        notes.append(f"No spine text: KDP allows it from {spec.spine_text_min_pages} pages and this book has "
                     f"{geometry.pages}.")
    elif not _spine(board, job, spine.x * PT, bleed, spine.width * PT, trim_h, spec.spine_text_margin_in * PT):
        notes.append("No spine text: the title is too long for this book's narrow spine.")
    if not fits:
        notes.append("The back-cover text was too long to fit above the barcode area and was cut short.")
    notes.append("The barcode area on the back cover is left clear for KDP to print the barcode.")
    image = picture_of(board.finish(), math.ceil(geometry.width * dpi))
    path.parent.mkdir(parents=True, exist_ok=True)
    pdf = Canvas(str(path), pagesize=(width, height), pageCompression=1, initialFontName=name_of("sans"), invariant=1)
    pdf.setTitle(f"{job.title} - paperback cover")
    pdf.setAuthor(job.author)
    pdf.drawImage(ImageReader(io.BytesIO(encoded(image, "JPEG", dpi))), 0, 0, width=width, height=height)
    pdf.showPage()
    pdf.save()
    return CoverResult(path, geometry, image.size, min(image.width / geometry.width, image.height / geometry.height), fits,
                       tuple(notes))


__all__ = ["Sample", "art", "encoded", "front_image", "render_full_cover"]
