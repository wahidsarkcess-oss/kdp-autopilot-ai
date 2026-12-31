"""The finished Word file, opened from scratch: page, headings, pictures and the approved text."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

from docx import Document
from docx.oxml.ns import qn
from docx.shared import Emu
from PIL import Image

from kdp_autopilot.production.kdp_specs import TrimSize
from kdp_autopilot.verify.contents import Book, Expected, FileReport, content_problems, fold, warning
from kdp_autopilot.verify.model import BLOCKER, FILES, LAYOUT, METADATA, PARTS, PICTURES, Problem

_NAME = "The Word file"
LIMIT = "The app does not run Word, so it can't see where Word breaks the pages. Page numbers in the contents appear when you open the file and let Word update it."


def _style(p) -> str:
    return p.style.name if p.style is not None else ""


def _walk(document):
    """Paragraphs and table cells in the order they stand in."""
    from docx.table import Table
    from docx.text.paragraph import Paragraph
    for child in document.element.body.iterchildren():
        if child.tag == qn("w:p"):
            yield Paragraph(child, document)
        elif child.tag == qn("w:tbl"):
            for row in Table(child, document).rows:
                for cell in row.cells:
                    yield from cell.paragraphs


def check(path: Path, exp: Expected, *, trim: TrimSize, margins: dict) -> FileReport:
    book = Book("docx", _NAME)
    try:
        document = Document(str(path))
        with zipfile.ZipFile(path) as archive:
            if bad := archive.testzip():
                return book.broken(f"{bad} inside it is damaged.")
        return _inside(book, document, exp, trim, margins)
    except Exception as exc:  # noqa: BLE001 - a file that can't be opened is not a file to hand over
        return book.broken(f"{type(exc).__name__}: {str(exc)[:180]}")


def _inside(book: Book, document, exp: Expected, trim: TrimSize, margins: dict) -> FileReport:
    section = document.sections[0]
    size = section.page_width.inches, section.page_height.inches
    out = []
    if abs(size[0] - trim.width_in) > 0.02 or abs(size[1] - trim.height_in) > 0.02:
        out.append(Problem("docx_size", LAYOUT, BLOCKER, f"The page is {size[0]:.2f} x {size[1]:.2f} in, not {trim.label}", "The text would run differently in print.", "Make the files again."))
    got = {"inside": section.left_margin.inches, "outside": section.right_margin.inches, "top": section.top_margin.inches, "bottom": section.bottom_margin.inches}
    if wrong := [k for k, v in got.items() if abs(v - margins[k]) > 0.02]:
        out.append(Problem("docx_margins", LAYOUT, BLOCKER, f"The margins ({', '.join(wrong)}) are not those of the print PDF", "The text could stand too close to the edge.",
                           "Make the files again."))
    if document.settings.element.find(qn("w:mirrorMargins")) is None:
        out.append(warning("docx_mirror", LAYOUT, "Left and right pages have the same margins", "The inside margin should be the wide one on every page.", "Make the files again."))
    book.line("Page and margins", f"{size[0]:.2f} x {size[1]:.2f} in, with the same margins as the print PDF.", out)

    paragraphs = list(_walk(document))
    starts = [i for i, p in enumerate(paragraphs) if _style(p) == "Heading 1"]
    titles = [paragraphs[i].text for i in starts]
    out = []
    if [fold(t) for t in titles] != [fold(p.title) for p in exp.parts]:
        lacking = [p.title for p in exp.parts if fold(p.title) not in {fold(t) for t in titles}]
        out.append(Problem("docx_headings", FILES, BLOCKER, "The chapter headings of the Word file are not those of the book", "Its contents would be wrong.", "Make the files again.",
                           items=tuple(lacking[:8])))
    level, jumps = 1, []
    for p in paragraphs:
        name = _style(p)
        if name in ("Heading 1", "Heading 2", "Heading 3"):
            now = int(name[-1])
            if now > level + 1:
                jumps.append(p.text[:80])
            level = now
    if jumps:
        out.append(warning("docx_levels", LAYOUT, f"{len(jumps)} small heading(s) stand directly under a chapter title", "Screen readers and the contents expect the larger one first.",
                           "Nothing to do for print.", items=tuple(jumps[:8])))
    book.line("Headings and styles", f"{len(titles)} chapter headings use Word's own heading style, in the order of the book.", out)

    texts: list[str | None] = []
    for i in range(len(exp.parts)):
        if i >= len(starts):
            texts.append(None)
            continue
        end = starts[i + 1] if i + 1 < len(starts) else len(paragraphs)
        texts.append("\n".join(p.text for p in paragraphs[starts[i]:end]))
    label = exp.layout.chapter_word
    problems, found = content_problems("docx", _NAME, exp, texts, allowed=f"{label} Notes {exp.title}")
    total = sum(len(p.pieces) for p in exp.parts)
    book.line("It holds the approved text", f"{found:,} of {total:,} sentences of the approved text were found in the file.", problems)

    front = fold(" ".join(p.text for p in paragraphs[:starts[0] if starts else 40]))
    out = [Problem("docx_front", PARTS, BLOCKER, f"The {what} is missing at the front of the Word file", "Every book needs it.", "Make the files again.", mark=what)
           for what, w in (("title", exp.title), ("author's name", exp.author), ("copyright line", (exp.copyright_lines or ("",))[0])) if fold(w) not in front]
    book.line("Title and copyright page", "Both are at the front.", out)
    core = document.core_properties
    out = [warning("docx_details", METADATA, f"The {what} in the details of the Word file is not that of the book", "Only people who open the file see it.", "Make the files again.", mark=what)
           for what, have, want in (("title", core.title, exp.title), ("author", core.author, exp.author)) if fold(have or "") != fold(want)]
    book.line("Title and author in the file's details", "They match the book.", out)
    if exp.layout.contents or exp.layout.key == "classic":
        has = any(e.text and "TOC" in e.text for e in document.element.body.iter(qn("w:instrText"))) or "contents" in front
        book.line("Contents", "It has a contents page.", [] if has else [
            Problem("docx_no_contents", PARTS, BLOCKER, "The Word file has no contents page", "A reader can't find a chapter.", "Make the files again.")])
    book.line("Pictures", *_pictures(document, exp, starts, paragraphs, section))
    marks = [t for t in ("w:ins", "w:del", "w:commentReference") if next(document.element.body.iter(qn(t)), None) is not None]
    if marks:
        book.line("No open changes or comments", "The file has tracked changes or comments.", [
            Problem("docx_tracked", FILES, BLOCKER, "The Word file has open changes or comments in it", "They would show in the book.", "Accept or remove them in Word.")])
    return FileReport("docx", tuple(book.lines), tuple(book.problems), (LIMIT,), {"headings": len(titles), "sentences": [found, total]})


def _pictures(document, exp: Expected, starts, paragraphs, section) -> tuple[str, list[Problem]]:
    room = Emu(section.page_width - section.left_margin - section.right_margin)
    out, good = [], 0
    classic = exp.layout.key == "classic"
    for i, part in enumerate(exp.parts):
        if i >= len(starts):
            continue
        end = starts[i + 1] if i + 1 < len(starts) else len(paragraphs)
        shapes = [e for p in paragraphs[starts[i]:end] for e in p._p.iter(qn("wp:inline"))]
        want = 0 if classic else part.figures + int(part.picture)
        if len(shapes) < want:
            out.append(Problem("docx_picture_missing", PICTURES, BLOCKER, f"{want - len(shapes)} picture(s) of this part are not in the Word file", "They would be missing in a book made from it.",
                               "Make the files again.", part.title, mark="picture"))
        for shape in shapes:
            extent, blip = shape.find(qn("wp:extent")), next(shape.iter(qn("a:blip")), None)
            try:
                blob = document.part.related_parts[blip.get(qn("r:embed"))].blob
                with Image.open(io.BytesIO(blob)) as image:
                    image.load()
            except Exception:  # noqa: BLE001
                out.append(Problem("docx_picture_broken", PICTURES, BLOCKER, "A picture in the Word file can't be opened", "Word shows a red cross.", "Make the files again.", part.title,
                                   mark="broken"))
                continue
            good += 1
            if extent is not None and int(extent.get("cx")) > room + 9525:
                out.append(warning("docx_picture_wide", PICTURES, "A picture is wider than the text", "It runs into the margin.", "Make it smaller in Word.", chapter=part.title, mark="wide"))
    return f"{good} pictures and figures open and fit the page" + ("." if good else ": this book has none inside."), out
