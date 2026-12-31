"""The finished EPUB, opened from scratch: package, reading order, contents, links, pictures, details and the approved text.

EPUBCheck, the shop's kind of official test, is a separate program that needs Java, and this app never starts other
programs. When its report is read (``services.epubcheck``) the result counts; until then the report says that it was not
run, and never that it passed.
"""

from __future__ import annotations

import io
import posixpath
import re
import zipfile
from html import unescape
from pathlib import Path
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree

from PIL import Image

from kdp_autopilot.domain.enums import CheckStatus
from kdp_autopilot.production.validate import check_epub
from kdp_autopilot.verify.contents import Book, Expected, FileReport, content_problems, fold, warning
from kdp_autopilot.verify.model import BLOCKER, FILES, METADATA, PARTS, PICTURES, Problem

_NAME = "The Kindle file (EPUB)"
_X, _OPF, _DC = "{http://www.w3.org/1999/xhtml}", "{http://www.idpf.org/2007/opf}", "{http://purl.org/dc/elements/1.1/}"
_OPS = "{http://www.idpf.org/2007/ops}"
MAX_FILE = 80 * 1024 * 1024
NOT_RUN = "EPUBCheck, the official test for EPUB files, was not run. This is the app's own check; KDP's preview shows the rest."


def _parse(data: bytes):
    if b"<!ENTITY" in data:
        raise ValueError("it declares its own entities")
    return ElementTree.fromstring(data)


def _words(element) -> str:
    """The words of a page with a space where a block ends."""
    parts: list[str] = []

    def walk(e) -> None:
        if e.tag in (f"{_X}script", f"{_X}style", f"{_X}head"):
            return
        parts.append(e.text or "")
        for child in e:
            walk(child)
            parts.append(child.tail or "")
        if e.tag not in (f"{_X}em", f"{_X}strong", f"{_X}a", f"{_X}sup", f"{_X}span", f"{_X}code"):
            parts.append("\n")
    walk(element)
    return unescape("".join(parts))


def check(path: Path, exp: Expected) -> FileReport:
    book = Book("epub", _NAME)
    basic = check_epub(path)
    if basic.status == CheckStatus.FAIL and not zipfile.is_zipfile(path):
        return book.broken(basic.detail)
    book.line("Package", basic.detail, [Problem("epub_structure", FILES, BLOCKER, "The EPUB is not built correctly", "The shop may refuse it, or a Kindle can't show it.", "Make the files again.",
                                                detail=basic.detail, items=basic.evidence)] if basic.status == CheckStatus.FAIL else [])
    try:
        with zipfile.ZipFile(path) as archive:
            return _inside(book, archive, exp)
    except Exception as exc:  # noqa: BLE001 - a file that can't be followed is not a file to sell
        return book.broken(f"{type(exc).__name__}: {str(exc)[:180]}")


def _inside(book: Book, archive: zipfile.ZipFile, exp: Expected) -> FileReport:
    names = {i.filename for i in archive.infolist() if i.file_size <= MAX_FILE}
    opf_path = _parse(archive.read("META-INF/container.xml")).find(".//{urn:oasis:names:tc:opendocument:xmlns:container}rootfile").get("full-path")
    opf, base = _parse(archive.read(opf_path)), posixpath.dirname(opf_path)

    def full(href: str, at: str = base) -> str:
        return posixpath.normpath(posixpath.join(at, unquote(href)))

    items = {i.get("id"): i for i in opf.iter(f"{_OPF}item")}
    spine = [full(items[r.get("idref")].get("href")) for r in opf.iter(f"{_OPF}itemref") if r.get("idref") in items]
    pages, ids = {}, {}
    for i in items.values():
        name = full(i.get("href", ""))
        if i.get("media-type") == "application/xhtml+xml" and name in names:
            pages[name] = _parse(archive.read(name))
            ids[name] = [e.get("id") for e in pages[name].iter() if e.get("id")]

    # details
    meta = {k: [(e.text or "").strip() for e in opf.iter(f"{_DC}{k}")] for k in ("title", "creator", "language", "identifier")}
    out = []
    for key, want, what in (("title", exp.title, "title"), ("creator", exp.author, "author")):
        if fold(want) not in [fold(x) for x in meta[key]]:
            out.append(Problem("epub_metadata", METADATA, BLOCKER, f"The {what} inside the EPUB is not the {what} of the book", "The Kindle library would show the wrong name.",
                               "Make the files again.", quote=(meta[key] or [""])[0], mark=what))
    if not re.fullmatch(r"[a-z]{2,3}(?:-[A-Za-z0-9]{2,8})*", (meta["language"] or [""])[0]):
        out.append(Problem("epub_language", METADATA, BLOCKER, "The EPUB does not say its language", "The Kindle needs it to cut words and read aloud.", "Make the files again."))
    book.line("Title, author and language", "They are in the package and match the book.", out)

    # reading order and content
    chapters = _chapter_pages(exp, spine, pages)
    order = [spine.index(c) for c in chapters if c in spine]
    out = [Problem("epub_order", FILES, BLOCKER, "The chapters are not in their order in the EPUB", "The reader gets the parts mixed up.", "Make the files again.")] if order != sorted(order) else []
    words = " ".join((exp.layout.chapter_word, "Notes", exp.title))
    missing, found = content_problems("epub", _NAME, exp, [_words(pages[c]) if c else None for c in chapters], allowed=words)
    total = sum(len(p.pieces) for p in exp.parts)
    book.line("It holds the approved text", f"{found:,} of {total:,} sentences of the approved text were found, in the right order of chapters.", out + missing)
    front = fold(" ".join(_words(pages[s]) for s in spine if s in pages and s not in chapters))
    out = [Problem("epub_front", PARTS, BLOCKER, f"The {what} is missing at the front of the EPUB", "Every book needs it.", "Make the files again.", mark=what)
           for what, w in (("title", exp.title), ("author's name", exp.author), ("copyright line", (exp.copyright_lines or ("",))[0])) if fold(w) not in front]
    book.line("Title and copyright page", "Both are at the front.", out)

    book.line("Contents", *_navigation(archive, items, full, pages, chapters, exp))
    book.line("Links", *_links(pages, ids, names, opf_path))
    book.line("Pictures", *_pictures(archive, pages, chapters, names, exp, items, full))
    twice = [n for n, seen in ids.items() if len(seen) != len(set(seen))]
    if twice:
        book.line("Marks inside the pages", "A mark is used twice on a page.", [warning("epub_ids", FILES, "A mark inside the EPUB is used twice", "A link could jump to the wrong place.",
                                                                                       "Make the files again.", items=tuple(twice))])
    return FileReport("epub", tuple(book.lines), tuple(book.problems), (NOT_RUN,), {"files": len(names), "chapters": len([c for c in chapters if c]), "sentences": [found, total]})


def _chapter_pages(exp: Expected, spine: list[str], pages: dict) -> list[str | None]:
    """The page of the EPUB for every chapter: by its heading, or by its place when the page shows no heading (a picture story)."""
    known = [s for s in spine if re.search(r"chapter-\d+\.xhtml$", s)]
    if len(known) == len(exp.parts):
        return list(known)
    out: list[str | None] = []
    used: set[str] = set()
    for part in exp.parts:
        hit = next((s for s in spine if s in pages and s not in used and any(fold("".join(h.itertext())) == fold(part.title) for h in pages[s].iter(f"{_X}h1"))), None)
        if hit:
            used.add(hit)
        out.append(hit)
    return out


def _navigation(archive, items, full, pages, chapters, exp) -> tuple[str, list[Problem]]:
    nav = next((full(i.get("href")) for i in items.values() if "nav" in (i.get("properties") or "").split()), None)
    if nav is None or nav not in pages:
        return "It has no contents.", [Problem("epub_no_nav", PARTS, BLOCKER, "The EPUB has no contents", "A Kindle reader can't jump to a chapter.", "Make the files again.")]
    toc = next((n for n in pages[nav].iter(f"{_X}nav") if n.get(f"{_OPS}type", "toc") == "toc"), None)
    entries = {}
    for a in (toc.iter(f"{_X}a") if toc is not None else ()):
        entries.setdefault(full(urlsplit(a.get("href", "")).path, posixpath.dirname(nav)), "".join(a.itertext()))
    out = []
    for part, page in zip(exp.parts, chapters, strict=False):
        if page and page not in entries:
            out.append(Problem("epub_nav_missing", PARTS, BLOCKER, "The contents of the EPUB do not name this part", "A Kindle reader can't jump to it.", "Make the files again.", part.title,
                               mark="nav"))
        elif page and fold(entries[page]) != fold(part.title):
            out.append(warning("epub_nav_name", PARTS, f"The contents of the EPUB call this part '{entries[page]}'", "The name differs from its heading.", "Make the files again.",
                               chapter=part.title, mark="nav name"))
    return f"The contents lead to {len([c for c in chapters if c in entries])} of {len(exp.parts)} parts.", out


def _links(pages, ids, names, opf_path) -> tuple[str, list[Problem]]:
    out, inside, web = [], 0, 0
    for name, page in pages.items():
        for e in page.iter():
            for attribute in ("href", "src"):
                target = e.get(attribute)
                if not target:
                    continue
                url = urlsplit(target)
                if url.scheme in ("http", "https", "mailto"):
                    web += 1
                    continue
                inside += 1
                goal = posixpath.normpath(posixpath.join(posixpath.dirname(name), unquote(url.path))) if url.path else name
                if goal not in names:
                    out.append(Problem("epub_link_broken", FILES, BLOCKER, f"A link inside the EPUB leads nowhere ({target[:80]})", "The reader taps it and nothing happens.",
                                       "Make the files again.", quote=target[:120]))
                elif url.fragment and url.fragment not in ids.get(goal, [url.fragment]):
                    out.append(Problem("epub_link_mark", FILES, BLOCKER, f"A link inside the EPUB leads to a place that is not there ({target[:80]})",
                                       "The reader lands on the wrong spot.", "Make the files again.", quote=target[:120]))
    return f"{inside} links and references inside the file all lead somewhere" + (f"; {web} links to web pages were not opened." if web else "."), out[:10]


def _pictures(archive, pages, chapters, names, exp, items, full) -> tuple[str, list[Problem]]:
    out, good, seen = [], 0, {}
    cover = next((full(i.get("href")) for i in items.values() if "cover-image" in (i.get("properties") or "").split()), None)
    if cover is None or cover not in names:
        out.append(warning("epub_no_cover", PICTURES, "The EPUB has no cover inside", "KDP uses the cover that you upload, so this is only a loss for readers who open the file itself.",
                           "Make the files again."))
    for part, page in zip(exp.parts, chapters, strict=False):
        if page is None:
            continue
        images = list(pages[page].iter(f"{_X}img"))
        want = part.figures + int(part.picture)
        if len(images) < want:
            out.append(Problem("epub_picture_missing", PICTURES, BLOCKER, f"{want - len(images)} picture(s) of this part are not in the EPUB", "The Kindle reader would not see them.",
                               "Make the files again.", part.title, mark="picture"))
        for image in images:
            source = posixpath.normpath(posixpath.join(posixpath.dirname(page), unquote(image.get("src", ""))))
            if source not in names:
                continue  # reported with the links
            data = archive.read(source)
            try:
                with Image.open(io.BytesIO(data)) as made:
                    made.load()
                    size = made.size
            except Exception:  # noqa: BLE001
                out.append(Problem("epub_picture_broken", PICTURES, BLOCKER, "A picture in the EPUB can't be opened", "The Kindle shows an empty box.", "Make the files again.", part.title,
                                   quote=posixpath.basename(source)))
                continue
            good += 1
            if min(size) < 300:
                out.append(warning("epub_picture_small", PICTURES, f"A picture in the EPUB is only {size[0]} x {size[1]} dots", "It looks blurred on a tablet.", "Use a larger picture.",
                                   chapter=part.title, mark=posixpath.basename(source)))
            if not (image.get("alt") or "").strip():
                out.append(warning("epub_picture_alt", PICTURES, "A picture has no description for blind readers", "Amazon asks for one.", "Give the figure a title.", chapter=part.title,
                                   mark="alt " + posixpath.basename(source)))
            if data in seen and seen[data] != part.title:
                out.append(warning("epub_picture_twice", PICTURES, f"The same picture stands at '{seen[data]}' and here", "One of the two may show the wrong scene.",
                                   "Look at both places.", chapter=part.title, mark="twice " + posixpath.basename(source)))
            seen.setdefault(data, part.title)
    return f"{good} pictures and figures open and stand in their chapter" + ("." if good else ": this book has none inside."), out
