"""The finished print PDF, read from scratch: does it hold the approved text, and are its pages in order?

``production.validate`` measures the page size, margins, gutter, fonts and picture sharpness of the same file when it is
made. This module looks at what a reader would see: text that is missing or belongs to another version, contents that
point at the wrong page, names at the top of the wrong pages, empty pages, headings left alone at the foot of a page,
words printed over other words, and pictures that are missing, doubled or on the wrong page.
"""

from __future__ import annotations

import ctypes
import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path

from pypdf import PdfReader

from kdp_autopilot.production.kdp_specs import KdpSpec, TrimSize
from kdp_autopilot.verify.contents import Book, Expected, FileReport, content_problems, fold, warning
from kdp_autopilot.verify.model import BLOCKER, FILES, LAYOUT, PARTS, PICTURES, Problem

PT = 72
BLANKS_INSIDE, BLANKS_AT_END = 4, 10  # KDP's limits for empty pages in a row
_NAME = "The print PDF"


@dataclass
class PdfPage:
    """One page as it is printed (inches, from the bottom left)."""

    number: int
    size: tuple[float, float] = (0.0, 0.0)
    lines: list[tuple[float, float, float, float, str]] = field(default_factory=list)  # left, bottom, right, top, words
    images: list[tuple[str, float, float, float, float]] = field(default_factory=list)  # fingerprint, left, bottom, right, top
    drawn: int = 0
    overprinted: list[str] = field(default_factory=list)
    outside: int = 0  # characters past the edge of the page

    @property
    def text(self) -> str:
        return "\n".join(x[4] for x in self.lines)

    @property
    def empty(self) -> bool:
        return not self.lines and not self.images and not self.drawn


def _overprinted(boxes: list[tuple[float, float, float, float, str]]) -> list[str]:
    """Letters that stand on top of other letters, as short bits of text."""
    grid: dict[tuple[int, int], list[int]] = {}
    hits: dict[int, str] = {}
    for i, (left, bottom, right, top, ch) in enumerate(boxes):
        w, h = right - left, top - bottom
        if w <= 0.6 or h <= 1.5:
            continue
        cells = {(int(x // 24), int(y // 24)) for x in (left, right) for y in (bottom, top)}
        for cell in cells:
            for j in grid.get(cell, ()):
                a = boxes[j]
                if i - j <= 1:
                    continue
                cross_w, cross_h = min(right, a[2]) - max(left, a[0]), min(top, a[3]) - max(bottom, a[1])
                if cross_w > 0 and cross_h > 0 and cross_w * cross_h > 0.45 * min(w * h, (a[2] - a[0]) * (a[3] - a[1])):
                    hits[i] = ch
            grid.setdefault(cell, []).append(i)
    return list(hits.values()) if len(hits) >= 4 else []


def read_pages(path: Path) -> list[PdfPage]:
    """Every page's words with their places, its pictures, and whether anything is drawn on it."""
    import pypdfium2.raw as raw

    from kdp_autopilot.production.page_images import _LOCK, _open

    out = []
    with _LOCK:
        doc = _open(path)
        try:
            for index in range(len(doc)):
                page = doc[index]
                made = PdfPage(index + 1, (page.get_width() / PT, page.get_height() / PT))
                text = page.get_textpage()
                boxes, line, box = [], [], None
                left, right, bottom, top = (ctypes.c_double() for _ in range(4))

                def close(made=made) -> None:
                    nonlocal line, box
                    words = "".join(line).strip()
                    if words and box:
                        made.lines.append((box[0] / PT, box[1] / PT, box[2] / PT, box[3] / PT, words))
                    line, box = [], None
                for i in range(text.count_chars()):
                    ch = chr(raw.FPDFText_GetUnicode(text, i))
                    if ch in "\r\n":
                        close()
                        continue
                    if ch == "\x02":  # PDFium's sign for a hyphen at the end of a line
                        ch = "-"
                    line.append(ch)
                    if ch.isspace() or not raw.FPDFText_GetCharBox(text, i, left, right, bottom, top):
                        continue
                    b = (left.value, bottom.value, right.value, top.value)
                    box = b if box is None else (min(box[0], b[0]), min(box[1], b[1]), max(box[2], b[2]), max(box[3], b[3]))
                    boxes.append((*b, ch))
                close()
                made.overprinted = _overprinted(boxes)
                w, h = page.get_width(), page.get_height()
                made.outside = sum(1 for b in boxes if b[0] < -0.5 or b[1] < -0.5 or b[2] > w + 0.5 or b[3] > h + 0.5)
                for thing in page.get_objects(max_depth=4):
                    if thing.type == raw.FPDF_PAGEOBJ_IMAGE:
                        made.images.append(("", *(v / PT for v in thing.get_bounds())))
                    elif thing.type in (raw.FPDF_PAGEOBJ_PATH, raw.FPDF_PAGEOBJ_SHADING):
                        made.drawn += 1
                text.close()
                page.close()
                out.append(made)
        finally:
            doc.close()
    _fingerprints(path, out)
    return out


def _fingerprints(path: Path, pages: list[PdfPage]) -> None:
    """Which stored picture each page prints, so that one picture on two pages is seen."""
    reader = PdfReader(str(path))
    for made, page in zip(pages, reader.pages, strict=False):
        if not made.images:
            continue
        found = []
        resources = page.get("/Resources")
        things = resources.get_object().get("/XObject") if resources is not None else None
        for ref in (things.get_object().values() if things is not None else ()):
            thing = ref.get_object()
            if thing.get("/Subtype") == "/Image":
                found.append(hashlib.sha256(thing._data).hexdigest()[:16])
        if len(found) == len(made.images):
            made.images = [(sha, *x[1:]) for sha, x in zip(found, made.images, strict=True)]


def _band(pages: list[PdfPage], number: int, top: float, bottom: float) -> tuple[list[str], list, list[str]]:
    """(names at the top, the lines of the text itself, what stands at the foot) of one page."""
    page = pages[number - 1]
    head, body, foot = [], [], []
    for x in page.lines:
        (head if x[1] >= top else foot if x[3] <= bottom else body).append(x if top > x[1] and x[3] > bottom else x[4])
    return head, body, foot


def check(path: Path, exp: Expected, *, chapter_pages: list, numbered: list[int], padded: int, spec: KdpSpec, trim: TrimSize, margins: dict,
          bleed: bool = False) -> FileReport:
    """``chapter_pages`` etc. are what the build wrote down about itself; the file has to agree with them."""
    from kdp_autopilot.production.pages import FOOTER_IN, HEADER_IN

    book = Book("pdf", _NAME)
    try:
        pages = read_pages(path)
    except Exception as exc:  # noqa: BLE001 - whatever is wrong with the file, it is not a file to sell
        return book.broken(str(exc)[:200])
    if not pages:
        return book.broken("It has no pages.")
    layout, count = exp.layout, len(pages)
    edge = spec.bleed_in if bleed else 0.0
    top = pages[0].size[1] - edge - margins["top"] - (HEADER_IN if layout.running_heads and layout.key != "classic" else -1)
    foot = edge + margins["bottom"] + FOOTER_IN * 0.75
    bands = {n: _band(pages, n, top, foot) for n in range(1, count + 1)}
    starts = [int(p) for _, p in chapter_pages]
    if len(starts) != len(exp.parts):
        starts = _find_starts(exp, pages)

    # the approved text
    texts: list[str | None] = []
    for i, start in enumerate(starts):
        end = min([p for p in starts[i + 1:] if p > start] + [count + 1])
        texts.append("\n".join("\n".join(x[4] for x in bands[n][1]) for n in range(start, end)) if 1 <= start <= count else None)
    problems, found = content_problems("pdf", _NAME, exp, texts, allowed=" ".join((layout.chapter_word, layout.figure_word, exp.title)), pages=starts)
    total = sum(len(p.pieces) for p in exp.parts)
    book.line("It holds the approved text", f"{found:,} of {total:,} sentences of the approved text were found in the file.", problems)

    book.line("Title and copyright page", "The first page has the title and the author, the second has the copyright lines.", _front(exp, pages))
    if layout.contents:
        book.line("Contents and page numbers", *_contents(exp, pages, starts, bands, numbered))
    if layout.running_heads and layout.key != "classic":
        book.line("Names at the top of the pages", *_heads(exp, pages, starts, bands))
    book.line("Empty pages", *_blank(pages, padded, starts))
    book.line("Page ends", *_page_ends(exp, starts, bands, pages))
    over = [p for p in pages if p.overprinted or p.outside]
    book.line("Nothing printed over something else", "No words stand on top of other words or past the edge of a page." if not over else
              f"{len(over)} page(s) have words on top of each other or past the edge.",
              [Problem("pdf_overprint", LAYOUT, BLOCKER, "Words are printed over each other" if p.overprinted else "Words run past the edge of the page",
                       "The reader can't read them.", "Shorten the table or figure on this page, or choose a larger page.", page=p.number,
                       quote="".join(p.overprinted)[:80], mark=f"over {p.number}") for p in over[:8]])
    if any(p.picture for p in exp.parts) or any(p.images for p in pages):
        book.line("Pictures", *_pictures(exp, pages, starts))
    wanted = sum(p.figures for p in exp.parts)
    if wanted:
        book.line("Figures", *_figures(exp, texts, starts))
    book.line("The pages as they are drawn", *_drawn(path, pages))
    return FileReport("pdf", tuple(book.lines), tuple(book.problems), (
        "The app reads the words, places and pictures of every page. It can't judge whether a page looks good, so look through the pages yourself.",),
        {"pages": count, "starts": starts, "blank": [p.number for p in pages if p.empty], "sentences": [found, total]})


def _spread(picture) -> int:
    """How far the lightest and the darkest spot lie apart, in the color where that is most."""
    found = picture.getextrema()
    return max(high - low for low, high in (found if isinstance(found[0], tuple) else (found,)))


def _drawn(path: Path, pages: list[PdfPage]) -> tuple[str, list[Problem]]:
    """Draw every page small, as a printer would, and look whether its words and pictures can be seen on it. A white picture, or white words on
    white paper, is there for every other check."""
    import pypdfium2 as pdfium

    out, pictures = [], 0
    doc = pdfium.PdfDocument(str(path))
    try:
        for page in pages:
            if page.empty:
                continue
            scale = 240 / (page.size[0] * PT)
            image = doc[page.number - 1].render(scale=scale).to_pil().convert("RGB")
            if _spread(image) < 24:
                out.append(Problem("pdf_page_unseen", LAYOUT, BLOCKER, "This page holds something, but prints empty", "The buyer would see an empty page.", "Make the files again. If it stays, look at the colors on this page.", page=page.number,
                                   mark=f"unseen {page.number}"))
                continue
            dots = scale * PT
            for _, left, bottom, right, top in page.images:
                box = [max(0, int(left * dots) + 2), max(0, int((page.size[1] - top) * dots) + 2), min(image.width, int(right * dots) - 2), min(image.height, int((page.size[1] - bottom) * dots) - 2)]
                if box[2] - box[0] < 8 or box[3] - box[1] < 8:
                    continue
                pictures += 1
                if _spread(image.crop(box)) < 8:
                    out.append(Problem("pdf_picture_blank", PICTURES, BLOCKER, "A picture prints as one plain patch", "The reader sees nothing on it.", "Draw or upload this picture again, then make the files again.", page=page.number, mark=f"blank picture {page.number}"))
    finally:
        doc.close()
    said = f"All {sum(not p.empty for p in pages)} pages with content were drawn" + (f", and {pictures} pictures show something" if pictures else "")
    return (f"{said}." if not out else f"{len(out)} thing(s) can't be seen on the drawn pages."), out


def _find_starts(exp: Expected, pages: list[PdfPage]) -> list[int]:
    out, at = [], 3
    for part in exp.parts:
        hit = next((p.number for p in pages[at - 1:] if fold(part.title) in fold(p.text)), 0)
        out.append(hit)
        at = max(at, hit)
    return out


def _front(exp: Expected, pages: list[PdfPage]) -> list[Problem]:
    first, second = fold(pages[0].text), fold(pages[1].text) if len(pages) > 1 else ""
    out = []
    for what, words, where in (("title", exp.title, first), ("author's name", exp.author, first), ("copyright line", exp.copyright_lines[0] if exp.copyright_lines else "", second)):
        if not fold(words) or fold(words) not in where:
            out.append(Problem("pdf_front", PARTS, BLOCKER, f"The {what} is not on the {'copyright' if where is second else 'title'} page",
                               "A printed book needs it, and the shop compares it with your listing.", "Make the files again.", page=2 if where is second else 1, mark=what))
    return out


def _contents(exp: Expected, pages: list[PdfPage], starts: list[int], bands: dict, numbered: list[int]) -> tuple[str, list[Problem]]:
    first = min([s for s in starts if s] or [len(pages)])
    listed = fold("\n".join(p.text for p in pages[2:first - 1]))
    out = []
    if "contents" not in listed:
        out.append(Problem("pdf_no_contents", PARTS, BLOCKER, "The contents page is missing", "A reader can't find a chapter without it.", "Make the files again.", page=3))
    for part, start in zip(exp.parts, starts, strict=False):
        if listed and f"{fold(part.title)}{start}" not in listed:
            out.append(Problem("pdf_contents_wrong", LAYOUT, BLOCKER, f"The contents do not send the reader to page {start} for this part",
                               "The reader would turn to the wrong page.", "Make the files again.", part.title, page=3, mark="toc"))
    wrong = [n for n in numbered if n <= len(pages) and str(n) not in [fold(x) for x in bands[n][2]]]
    own_end = next((p.number for p in reversed(pages) if p.lines and fold(p.text) != "notes"), len(pages))
    without = [p.number for p in pages if first <= p.number <= own_end and p.number not in numbered and p.lines]
    if wrong:
        out.append(Problem("pdf_numbers", LAYOUT, BLOCKER, f"{len(wrong)} page(s) have a wrong page number", "The contents and the pages would not match.",
                           "Make the files again.", page=wrong[0]))
    if without:
        out.append(warning("pdf_no_number", LAYOUT, f"{len(without)} page(s) of the text have no page number", "It looks like a slip.", "Make the files again.", page=without[0],
                           items=tuple(f"page {n}" for n in without[:12])))
    return f"The contents name {len(exp.parts)} parts, each with the page where it really starts; {len(numbered)} page numbers were read back.", out


def _heads(exp: Expected, pages: list[PdfPage], starts: list[int], bands: dict) -> tuple[str, list[Problem]]:
    def same(shown: str, name: str) -> bool:
        a, b = fold(shown), fold(name)
        return a == b or (shown.rstrip().endswith("…") and b.startswith(a))
    wrong, seen = [], 0
    for page in pages:
        head = " ".join(bands[page.number][0])
        opening = [i for i, s in enumerate(starts) if s and s <= page.number]
        if not head or not opening:
            continue
        seen += 1
        if not same(head, exp.title if page.number % 2 == 0 else exp.parts[opening[-1]].title):
            wrong.append((page.number, head))
    out = [Problem("pdf_head", LAYOUT, BLOCKER, f"The name at the top is wrong on {len(wrong)} page(s)", "The reader sees another chapter's name.", "Make the files again.",
                   page=wrong[0][0], quote=wrong[0][1])] if wrong else []
    return f"The names at the top of {seen} pages were compared with the chapter they stand over.", out


def _blank(pages: list[PdfPage], padded: int, starts: list[int]) -> tuple[str, list[Problem]]:
    blank = [p.number for p in pages if p.empty]
    tail = 0
    while tail < len(pages) and pages[-1 - tail].empty:
        tail += 1
    inside = [n for n in blank if n <= len(pages) - tail]
    out = []
    run = longest = 0
    for p in pages[:len(pages) - tail]:
        run = run + 1 if p.empty else 0
        longest = max(longest, run)
    if longest > BLANKS_INSIDE:
        out.append(Problem("pdf_blank_many", LAYOUT, BLOCKER, f"{longest} empty pages follow each other inside the book", f"KDP sends back a file with more than {BLANKS_INSIDE} in a row.",
                           "Take out the page breaks or empty parts there.", page=inside[0]))
    elif inside:
        out.append(warning("pdf_blank", LAYOUT, f"{len(inside)} empty page(s) inside the book", "A buyer may think that something is missing.", "Look at these pages.", page=inside[0],
                           items=tuple(f"page {n}" for n in inside[:12])))
    if tail > BLANKS_AT_END:
        out.append(Problem("pdf_blank_end", LAYOUT, BLOCKER, f"The last {tail} pages are empty", f"KDP sends back a file with more than {BLANKS_AT_END} empty pages at the end.",
                           "Make the files again: the app now fills so many pages with lined Notes pages. A longer text is better still.", page=len(pages) - tail + 1))
    said = f"{len(pages)} pages; {len(blank)} are empty" if blank else f"None of the {len(pages)} pages is empty"
    return said + (f", {tail} of them at the end to reach KDP's smallest number of pages." if tail and padded else "."), out


def _page_ends(exp: Expected, starts: list[int], bands: dict, pages: list[PdfPage]) -> tuple[str, list[Problem]]:
    out = []
    names = {fold(h): h for p in exp.parts for h in p.headings if fold(h)}
    alone, short = [], []
    own_end = next((p.number for p in reversed(pages) if p.lines and fold(p.text) != "notes"), len(pages))
    last_pages = {s - 1 for s in starts if s} | {own_end}
    for page in pages:
        body = bands[page.number][1]
        if not body or page.number < min([s for s in starts if s] or [1]):
            continue
        low = min(body, key=lambda x: x[1])
        if fold(low[4]) in names and page.number not in last_pages and not any(i[2] < low[1] for i in page.images) and not page.drawn:
            alone.append((page.number, names[fold(low[4])]))
        if page.number in last_pages and page.number not in starts and len(body) <= 2 and not page.images and not page.drawn and not exp.layout.picture_book:
            short.append(page.number)
    if alone:
        out.append(warning("pdf_heading_alone", LAYOUT, f"{len(alone)} heading(s) stand alone at the foot of a page", "Their text starts on the next page.",
                           "Add or take out a line before it.", page=alone[0][0], quote=alone[0][1], items=tuple(f"page {n}: {h}" for n, h in alone[:8])))
    if short:
        out.append(warning("pdf_short_page", LAYOUT, f"{len(short)} page(s) hold only a line or two", "They look like a mistake.", "Shorten the chapter a little, or write a few more words.",
                           page=short[0], items=tuple(f"page {n}" for n in short[:12])))
    return "No heading stands alone at the foot of a page, and no chapter ends with a page of one or two lines." if not out else "Some pages end badly.", out


def _pictures(exp: Expected, pages: list[PdfPage], starts: list[int]) -> tuple[str, list[Problem]]:
    out, placed = [], 0
    owner: dict[str, str] = {}
    for part, start in zip(exp.parts, starts, strict=False):
        if not part.picture or not 1 <= start <= len(pages):
            continue
        # In a picture book the picture faces its words from the left page; in any other book it opens the chapter.
        spots = [start - 1] if exp.layout.picture_book else [start, start + 1]
        images = [i for n in spots if 1 <= n <= len(pages) for i in pages[n - 1].images]
        if not images:
            out.append(Problem("pdf_picture_missing", PICTURES, BLOCKER, "The picture of this part is not in the print PDF, or not beside its words",
                               "The reader would see another picture, or none.", "Make the files again.", part.title, start, mark="picture"))
            continue
        placed += 1
        sha = images[0][0]
        if sha and sha in owner:
            out.append(Problem("pdf_picture_twice", PICTURES, BLOCKER, f"The same picture stands at '{owner[sha]}' and here", "One of the two shows the wrong scene.",
                               "Put the right picture on this page, then make the files again.", part.title, spots[0], mark="twice", keeps="why the picture is meant to come twice"))
        owner.setdefault(sha, part.title)
        if exp.layout.picture_book and start % 2 == 0:
            out.append(Problem("pdf_picture_side", PICTURES, BLOCKER, "The picture and its words are not on facing pages", "The reader has to turn the page between them.",
                               "Make the files again.", part.title, start, mark="side"))
    want = sum(1 for p in exp.parts if p.picture)
    return f"{placed} of {want} pictures stand where they belong.", out


def _figures(exp: Expected, texts: list[str | None], starts: list[int]) -> tuple[str, list[Problem]]:
    from kdp_autopilot.production import figures as fig

    out, seen, want, labels = [], 0, 0, set()
    for part, text, start in zip(exp.parts, texts, starts, strict=False):
        have = fold(text or "")
        for body in fig.blocks(part.source):
            want += 1
            try:
                f = fig.read(body)
            except fig.FigureError as exc:
                out.append(Problem("pdf_figure_missing", PICTURES, BLOCKER, "A figure of this part is not in the print PDF", "The text talks about a figure that the reader can't see.",
                                   "Correct the figure's lines in the chapter, then make the files again.", part.title, start, quote=" ".join(body.split())[:200], detail=str(exc)))
                continue
            if fold(f.title) and fold(f.title) not in have:
                out.append(Problem("pdf_figure_missing", PICTURES, BLOCKER, f"The figure '{f.title}' is not in the print PDF", "The reader can't see it.", "Make the files again.",
                                   part.title, start, quote=f.title))
                continue
            seen += 1
            if exp.layout.figure_word and (label := re.search(rf"{fold(exp.layout.figure_word)}(\d{{2,4}}){fold(f.title)}", have)):
                labels.add(label.group(1))  # "Figure 2.1" printed over it
    word = exp.layout.figure_word
    if word and not exp.layout.indent and exp.layout.key != "classic":  # designs that print "Figure 2.1" over a figure
        for part, start in zip(exp.parts, starts, strict=False):
            for number in sorted(set(re.findall(rf"\b{word}\s+(\d+\.\d+)", part.source))):
                if number.replace(".", "") not in labels:
                    out.append(Problem("pdf_figure_reference", PICTURES, BLOCKER, f"The text sends the reader to {word} {number}, which is not in the book", "The reader looks for it in vain.",
                                       f"Write the right number, or 'the {word.lower()} below'.", part.title, start, quote=f"{word} {number}", mark=number))
    return f"{seen} of {want} figures were found in the file by their title.", out


__all__ = ["check", "read_pages", "FILES"]
