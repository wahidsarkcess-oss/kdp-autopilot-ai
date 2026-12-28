"""Pictures of a book's inside pages for its Amazon page (A+ Content), made from the approved print PDF (v0.25).

Amazon shows no sample of a low-content book without an ISBN, and KDP's help suggests A+ Content with pictures of
the inside instead. The sizes are the ones KDP's help gives for two A+ modules (read December 2026): 1940 x 600
pixels for "Standard Image & Text Overlay" and 600 x 600 for the square pictures of "Standard Single Left Image" and
"Standard Three Images & Text". JPG, RGB, each under 2 MB. No words are added to a picture, as KDP's help advises.
"""

from __future__ import annotations

import io
import re
from pathlib import Path

from kdp_autopilot.production.page_images import page_pictures, page_texts

WIDE, SQUARE = (1940, 600), (600, 600)
MAX_BYTES = 2_000_000
WIDE_PAGES, SQUARES = 4, 3
SAMPLE = 48  # pages looked at when choosing, spread over the book
BLEED_IN = 0.125
BACKDROP, SHADOW = (243, 239, 232), (92, 82, 66)
# Pages that say nothing about the inside of the book: they are not offered first.
FRONT_WORDS = ("copyright", "all rights reserved", "isbn", "table of contents", "this book belongs to",
               "independently published")
ANSWER_WORDS = ("answers", "answer key", "solutions", "solution")
FILL_IN = "your turn"  # the page books' pages for the reader


def _words(text: str) -> str:
    """A page's words without its numbers, so two pages made from the same form have the same words."""
    return " ".join(re.sub(r"\d+", " ", (text or "").lower()).split())


def _says_little(words: str) -> bool:
    """Front matter, answers and plain notes pages: true of the book, but no picture to win a buyer with."""
    return (any(w in words for w in FRONT_WORDS) or words.startswith(("contents", *ANSWER_WORDS))
            or (words.startswith("notes") and len(words) < 60) or words.count("puzzle") > 1)  # answers show several puzzles on a page


def choose_pages(path: Path, count: int = WIDE_PAGES) -> list[int]:
    """The pages that show best what is inside: filled pages that look different from each other, in book order.
    A book with fewer kinds of page than ``count`` gets fewer pages, never the same form twice."""
    import numpy as np
    from PIL import Image

    words = dict(enumerate(map(_words, page_texts(path)), 1))
    opening = 4 if len(words) >= 24 else 1  # welcome and how-to pages come first in a longer book
    fit = [n for n in words if n > opening and not _says_little(words[n])] or list(words)
    if len(fit) > SAMPLE:
        step = len(fit) / SAMPLE
        fit = [fit[int(i * step)] for i in range(SAMPLE)]
    looks, ink = {}, {}
    for number, data in page_pictures(path, fit, 160).items():
        small = np.asarray(Image.open(io.BytesIO(data)).convert("L").resize((24, 36)), dtype=float) / 255
        looks[number], ink[number] = small, float((1 - small).mean())
    if not looks:
        return []
    typical = float(np.median(list(ink.values())))
    full = [n for n in looks if ink[n] >= typical * 0.5 and ink[n] > 0.004] or list(looks)

    def apart(a: int, b: int) -> float:
        return float(np.abs(looks[a] - looks[b]).mean())

    def new(n: int) -> bool:
        """Not the same form again, and at most one page with the same heading for the reader to fill in."""
        return not any((words[n] == words[c] and (words[n] or apart(n, c) < 0.02))
                       or (words[n].startswith(FILL_IN) and words[c].startswith(FILL_IN)) for c in chosen)

    chosen = [min(full, key=lambda n: (abs(ink[n] - typical), n))]
    while len(chosen) < count and (left := [n for n in full if n not in chosen and new(n)]):
        chosen.append(max(left, key=lambda n: (min(apart(n, c) for c in chosen), -n)))
    return sorted(chosen)


def _pages(path: Path, numbers: list[int], bleed: bool) -> list:
    """The printed pages as pictures, with the part that is cut off after printing removed."""
    from PIL import Image

    out = []
    drawn = page_pictures(path, numbers, 1100)
    for number in numbers:
        if number not in drawn:
            continue
        image = Image.open(io.BytesIO(drawn[number])).convert("RGB")
        if bleed:
            image = _cut(image, number, _page_width_in(path, number))
        out.append(image)
    return out


def _page_width_in(path: Path, number: int) -> float:
    from pypdf import PdfReader

    return float(PdfReader(str(path)).pages[number - 1].mediabox.width) / 72


def _cut(image, number: int, width_in: float):
    """A page with bleed is cut at the top, at the bottom and at its outer edge (the right of an odd page)."""
    cut = round(image.width / width_in * BLEED_IN)
    left, right = (0, image.width - cut) if number % 2 else (cut, image.width)
    return image.crop((left, cut, right, image.height - cut))


def _lay_out(pages: list, size: tuple[int, int], *, margin: int, gap: int):
    """The pages side by side on a plain backdrop, each with a soft shadow, as large as they fit."""
    from PIL import Image, ImageFilter

    width, height = size
    canvas = Image.new("RGB", size, BACKDROP)
    room = (width - 2 * margin - gap * (len(pages) - 1), height - 2 * margin)
    ratios = [p.width / p.height for p in pages]
    tall = min(room[1], int(room[0] / sum(ratios)))
    sizes = [(round(tall * r), tall) for r in ratios]
    x, y = (width - sum(w for w, _ in sizes) - gap * (len(pages) - 1)) // 2, (height - tall) // 2
    spots = []
    for w, h in sizes:
        spots.append((x, y, w, h))
        x += w + gap
    mask = Image.new("L", size, 0)
    for px, py, w, h in spots:
        mask.paste(110, (px + 3, py + 7, px + w + 3, py + h + 7))
    canvas.paste(Image.new("RGB", size, SHADOW), (0, 0), mask.filter(ImageFilter.GaussianBlur(9)))
    for page, (px, py, w, h) in zip(pages, spots, strict=True):
        canvas.paste(page.resize((w, h), Image.LANCZOS), (px, py))
    return canvas


def _jpeg(image) -> bytes:
    for quality in (92, 85, 75, 60):
        buffer = io.BytesIO()
        image.save(buffer, "JPEG", quality=quality, dpi=(300, 300), optimize=True)
        if buffer.tell() < MAX_BYTES:
            break
    return buffer.getvalue()


def make(path: Path, numbers: list[int], *, bleed: bool) -> dict[str, bytes]:
    """{"wide": ..., "square-1": ..., ...}: one wide picture of up to four pages, and up to three single pages."""
    pages = _pages(path, list(numbers)[:WIDE_PAGES], bleed)
    if not pages:
        return {}
    out = {"wide": _jpeg(_lay_out(pages, WIDE, margin=34, gap=44))}
    for i, page in enumerate(pages[:SQUARES], 1):
        out[f"square-{i}"] = _jpeg(_lay_out([page], SQUARE, margin=24, gap=0))
    return out
