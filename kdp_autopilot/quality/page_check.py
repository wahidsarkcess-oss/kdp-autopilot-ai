"""Page check (v0.24): reads the finished print PDF, the pages a buyer will get, not the text they were made from.

The other checks read the manuscript. A tracing workbook that only *describes* its drawings passes every one of
them: its spelling is right, its chapters are complete, and nothing in it is copied. This check opens the
interior PDF that will be uploaded and stops a book whose pages print:

* **empty boxes**, where the font has no such character (a star, a tick, a small 2 in SpO2);
* **leftover notes**: "[KDP-assigned ISBN]", "[SOURCE NEEDED: ...]", "TODO";
* **descriptions of pictures** instead of pictures ("Illustration: five kites at the top right"), on pages
  that print no picture;
* **nothing to trace, color or solve** in a book whose title promises it.

Everything is found in the PDF itself. It can't judge whether a page is good, only that it is not obviously
unfinished, so the owner still looks at every page before approving (``services.page_look``).
"""

from __future__ import annotations

import math
import re
import struct
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from functools import lru_cache
from pathlib import Path

from pypdf import PdfReader
from pypdf.generic import ContentStream

from kdp_autopilot.factory.guards import find_placeholders, is_stand_in
from kdp_autopilot.production.page_images import page_texts
from kdp_autopilot.quality import picture_books

VERSION = 1  # raise it when a rule changes: every approved book is then checked again
MIN_DRAWN_SHARE = 1 / 3  # of the pages after the front matter, in a book that promises drawings
FRONT_PAGES = 2  # title page and copyright page
DRAWN_STROKES = 8  # lines or curves on a page before it counts as drawn on
PICTURE_IN = 1.0  # a picture smaller than this on both sides is an ornament

BOXES, NOTES, DESCRIBED, NO_DRAWINGS, UNREADABLE = "boxes", "notes", "described", "no_drawings", "unreadable"
NO_AUTHOR, NO_TITLE = "no_author", "no_title"
TITLES = {BOXES: "Empty boxes", NOTES: "Leftover notes", DESCRIBED: "Pictures described in words",
          NO_DRAWINGS: "Nothing to draw on", UNREADABLE: "The file can't be read",
          NO_AUTHOR: "No real author name", NO_TITLE: "No real title"}


@dataclass(frozen=True)
class PageFinding:
    key: str
    detail: str  # what is wrong and what to do, in one or two sentences
    pages: tuple[int, ...] = ()  # PDF page numbers, 1 first
    evidence: tuple[str, ...] = ()

    @property
    def title(self) -> str:
        return TITLES.get(self.key, self.key)

    @property
    def problem(self) -> str:
        """The line shown in a list of what stops approval."""
        where = f" ({pages_text(self.pages)})" if self.pages else ""
        return f"Page check, {self.title.lower()}{where}: {self.detail}"


@dataclass(frozen=True)
class PageReport:
    page_count: int
    findings: tuple[PageFinding, ...] = ()
    version: int = VERSION

    @property
    def ok(self) -> bool:
        return not self.findings

    @property
    def problems(self) -> list[str]:
        return [f.problem for f in self.findings]

    def flagged_pages(self) -> list[int]:
        return sorted({p for f in self.findings for p in f.pages})

    def to_dict(self) -> dict:
        return {"page_count": self.page_count, "version": self.version, "findings": [asdict(f) for f in self.findings]}

    @classmethod
    def from_dict(cls, data: dict) -> PageReport:
        return cls(int(data["page_count"]), tuple(
            PageFinding(f["key"], f["detail"], tuple(f["pages"]), tuple(f["evidence"])) for f in data["findings"]),
            int(data["version"]))


def pages_text(pages: Iterable[int], limit: int = 6) -> str:
    pages = sorted(set(pages))
    if len(pages) == 1:
        return f"page {pages[0]}"
    more = f" and {len(pages) - limit} more" if len(pages) > limit else ""
    return "pages " + ", ".join(str(p) for p in pages[:limit]) + more


# ------------------------------------------------------------------------------ characters the font lacks

def _cmap(font_file: bytes) -> dict[int, int] | None:
    """Character code -> glyph number from an embedded TrueType font (None when it has no table we can read)."""
    try:
        count = struct.unpack(">H", font_file[4:6])[0]
        tables = {font_file[12 + 16 * i:16 + 16 * i]: struct.unpack(">I", font_file[20 + 16 * i:24 + 16 * i])[0]
                  for i in range(count)}
        base = tables[b"cmap"]
        subtables = struct.unpack(">H", font_file[base + 2:base + 4])[0]
        for i in range(subtables):
            offset = base + struct.unpack(">I", font_file[base + 8 + 8 * i:base + 12 + 8 * i])[0]
            kind = struct.unpack(">H", font_file[offset:offset + 2])[0]
            if kind == 6:  # what ReportLab writes for a subset
                first, n = struct.unpack(">HH", font_file[offset + 6:offset + 10])
                glyphs = struct.unpack(f">{n}H", font_file[offset + 10:offset + 10 + 2 * n])
                return {first + k: glyph for k, glyph in enumerate(glyphs)}
            if kind == 0:
                return dict(enumerate(font_file[offset + 6:offset + 262]))
    except (KeyError, struct.error, IndexError):
        return None
    return None


UNKNOWN = "\ufffd"  # shown where the PDF no longer says which character was meant
_BFCHAR = re.compile(rb"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>")


def _characters(font) -> dict[int, str]:
    """Character code -> the text it stands for, from the font's ToUnicode table."""
    out: dict[int, str] = {}
    table = font.get("/ToUnicode")
    if table is None:
        return out
    data = table.get_object().get_data()
    for match in _BFCHAR.finditer(data.split(b"beginbfchar", 1)[-1] if b"beginbfchar" in data else b""):
        try:
            out[int(match.group(1), 16)] = bytes.fromhex(match.group(2).decode()).decode("utf-16-be")
        except ValueError:
            continue
    return out


def _boxes_in(font) -> dict[int, str]:
    """Codes of this font that print as an empty box, with the character each stands for. ReportLab writes every
    character the font lacks as code 0, so which one it was is lost: UNKNOWN."""
    font = font.get_object()
    descriptor = font.get("/FontDescriptor")
    file = descriptor.get_object().get("/FontFile2") if descriptor is not None else None
    if file is None:
        return {}
    glyphs = _cmap(file.get_object().get_data())
    if not glyphs:
        return {}
    meant = _characters(font)
    # Glyph 0 is the box a font draws for a character it does not have.
    return {code: meant.get(code, UNKNOWN).strip("\x00") or UNKNOWN for code, glyph in glyphs.items()
            if glyph == 0 and not meant.get(code, UNKNOWN).isspace()}


@lru_cache(maxsize=16)
def _covered(path: str) -> frozenset[int]:
    from reportlab.pdfbase.ttfonts import TTFontFile

    return frozenset(TTFontFile(path).charToGlyph)


def missing_characters(text: str, font_path: Path) -> list[str]:
    """The characters of ``text`` that this font file can't print (used for the words on the cover)."""
    covered = _covered(str(font_path))
    return list(dict.fromkeys(c for c in text if not c.isspace() and ord(c) not in covered))


def show_character(char: str) -> str:
    """The character with its code, readable even when the phone can't show it or it is invisible."""
    visible = char if char.isprintable() and not re.match(r"[\u200b-\u200f\ufe00-\ufe0f]", char) else "invisible"
    return f"{visible} (U+{ord(char[0]):04X})"


# ------------------------------------------------------------------------------ reading one page

@dataclass
class _Ink:
    """What a page, or a drawing placed on it (a form), puts on the paper besides plain text."""

    strokes: int = 0
    pictures: tuple[tuple[float, float], ...] = ()  # width and height of each placed picture, in points
    boxes: tuple[str, ...] = ()  # the characters printed as empty boxes (UNKNOWN where the PDF doesn't say)
    around: tuple[str, ...] = ()  # the piece of text each box is in


@dataclass
class _Page:
    text: str
    ink: _Ink

    @property
    def boxes(self) -> tuple[str, ...]:
        return self.ink.boxes

    @property
    def pictures(self) -> int:
        return sum(1 for w, h in self.ink.pictures if min(w, h) >= PICTURE_IN * 72)

    @property
    def drawn(self) -> bool:
        return bool(self.pictures) or self.ink.strokes >= DRAWN_STROKES


_STROKES = frozenset({b"l", b"c", b"v", b"y", b"re"})
_SHOW = frozenset({b"Tj", b"TJ", b"'", b'"'})


class _Reader:
    """Walks the drawing instructions of each page once. Fonts and drawings used on many pages (the plants of a
    designed journal) are read once and remembered."""

    def __init__(self, reader: PdfReader) -> None:
        self.reader = reader
        self.fonts: dict = {}
        self.forms: dict = {}

    @staticmethod
    def _key(ref):
        return getattr(ref, "idnum", None) or id(ref)

    def _font(self, ref) -> tuple[dict[int, str], dict[int, str]]:
        key = self._key(ref)
        if key not in self.fonts:
            boxes = _boxes_in(ref)
            self.fonts[key] = (boxes, _characters(ref.get_object()) if boxes else {})
        return self.fonts[key]

    def _form(self, ref, depth: int) -> _Ink:
        key = self._key(ref)
        if key not in self.forms:
            self.forms[key] = _Ink()  # a form that places itself is read once
            form = ref.get_object()
            ink = self.ink(form, form.get("/Resources"), depth + 1)
            a, b, c, d = (float(v) for v in form.get("/Matrix", [1, 0, 0, 1, 0, 0])[:4])
            across, up = math.hypot(a, b), math.hypot(c, d)
            ink.pictures = tuple((w * across, h * up) for w, h in ink.pictures)
            self.forms[key] = ink
        return self.forms[key]

    def ink(self, contents, resources, depth: int = 0) -> _Ink:
        out = _Ink()
        if contents is None or depth > 6:
            return out
        resources = resources.get_object() if resources is not None else {}
        fonts = resources.get("/Font")
        fonts = fonts.get_object() if fonts is not None else {}
        placed = resources.get("/XObject")
        placed = placed.get_object() if placed is not None else {}
        boxes: dict[str, None] = {}
        around: dict[str, None] = {}
        pictures: list[tuple[float, float]] = []
        scale, stack = (1.0, 1.0), []
        lacks: dict[int, str] = {}
        meant: dict[int, str] = {}
        for args, op in ContentStream(contents, self.reader).operations:
            if op in _STROKES:
                out.strokes += 1
            elif op == b"q":
                stack.append(scale)
            elif op == b"Q":
                scale = stack.pop() if stack else (1.0, 1.0)
            elif op == b"cm":
                a, b, c, d = (float(v) for v in args[:4])
                scale = (scale[0] * math.hypot(a, b), scale[1] * math.hypot(c, d))
            elif op == b"Tf" and args:
                ref = fonts.raw_get(args[0]) if args[0] in fonts else None
                lacks, meant = self._font(ref) if ref is not None else ({}, {})
            elif op in _SHOW and args and lacks:
                for item in (args[-1] if op == b"TJ" else [args[-1]]):
                    data = getattr(item, "original_bytes", item)
                    if not isinstance(data, (bytes, bytearray)):
                        continue
                    codes = list(data)
                    if at := [i for i, code in enumerate(codes) if code in lacks]:
                        boxes.update(dict.fromkeys(lacks[codes[i]] for i in at))
                        piece = "".join("□" if code in lacks else meant.get(code, "") for code in codes)
                        start = max(0, at[0] - 30)
                        around[("…" if start else "") + piece[start:at[0] + 26].strip()] = None
            elif op == b"Do" and args and args[0] in placed:
                ref = placed.raw_get(args[0])
                item = ref.get_object()
                if item.get("/Subtype") == "/Image":
                    pictures.append(scale)
                elif item.get("/Subtype") == "/Form":
                    ink = self._form(ref, depth)
                    out.strokes += ink.strokes
                    pictures += [(w * scale[0], h * scale[1]) for w, h in ink.pictures]
                    boxes.update(dict.fromkeys(ink.boxes))
                    around.update(dict.fromkeys(ink.around))
        out.boxes, out.around, out.pictures = tuple(boxes), tuple(around), tuple(pictures)
        return out


def _read_pages(path: Path) -> list[_Page]:
    texts = page_texts(path)
    reader = PdfReader(str(path))
    walker = _Reader(reader)
    return [_Page(text, walker.ink(page.get_contents(), page.get("/Resources")))
            for text, page in zip(texts, reader.pages, strict=True)]


# ------------------------------------------------------------------------------ words that are not meant for readers

_SOURCE_NEEDED = re.compile(r"\[\s*(?:source|citation|reference|fact[- ]check|check|verify)\s+(?:needed|required|this)\b"
                            r"[^\]]{0,200}\]?", re.I)
# A label followed by words that describe a picture or a layout: a note to an illustrator, not text for a reader.
# "Illustration: suppose a shop sells ..." is a worked example in a textbook, so those openings are left alone.
_EXAMPLE = r"(?!\s*(?:suppose|consider|imagine|assume|if\b|say\b|let\b|take\b|when\b|in\s+\d{4}))"
_NOTE_LABEL = re.compile(
    r"^\W{0,3}(?:illustrations?|illustration notes?|illustrator notes?|art(?:work)? notes?|artwork|image description|"
    r"image prompts?|picture prompts?|counting picture|on (?:the|this) page|(?:page )?layout notes?|page layout)\s*:"
    + _EXAMPLE, re.I | re.M)
_PICTURE_LABEL = re.compile(r"^\W{0,3}(?:picture|image|drawing|photo|diagram|visual)s?\s*:" + _EXAMPLE, re.I | re.M)
_BRACKET_PICTURE = re.compile(r"\[\s*(?:illustration|image|picture|photo|drawing|diagram|figure|artwork)\b"
                              r"\s*(?::|of\b|here\b|showing\b|to come\b|placeholder\b)[^\]]{0,200}\]?", re.I)
FEW_NOTE_LABELS, FEW_PICTURE_LABELS = 2, 3  # fewer than this may be a turn of phrase


def _line_at(text: str, position: int) -> str:
    end = text.find("\n", position)
    line = " ".join(text[position:end if end >= 0 else None].split())
    return line[:90] + ("…" if len(line) > 90 else "")


def _leftover_notes(pages: list[_Page]) -> PageFinding | None:
    where, evidence = [], []
    for number, page in enumerate(pages, start=1):
        text = " ".join(page.text.split())  # a note can break over two lines
        found = find_placeholders(text) + [m.group(0) for m in _SOURCE_NEEDED.finditer(text)]
        if found:
            where.append(number)
            evidence += [f"Page {number}: {f[:90]}" for f in found]
    if not where:
        return None
    return PageFinding(NOTES, "These are notes to yourself, and they would be printed in the book. Replace or delete "
                       "each one, then make the files again.", tuple(where), tuple(dict.fromkeys(evidence))[:12])


def _described(pages: list[_Page]) -> PageFinding | None:
    note_at, picture_at, certain = [], [], []
    for number, page in enumerate(pages, start=1):
        certain += [(number, m.group(0)[:90]) for m in _BRACKET_PICTURE.finditer(" ".join(page.text.split()))]
        if page.pictures:
            continue  # the label may be the caption of the picture beside it
        note_at += [(number, _line_at(page.text, m.start())) for m in _NOTE_LABEL.finditer(page.text)]
        picture_at += [(number, _line_at(page.text, m.start())) for m in _PICTURE_LABEL.finditer(page.text)]
    hits = list(certain)
    if len(note_at) >= FEW_NOTE_LABELS:
        hits += note_at
    if len(picture_at) + len(note_at) >= FEW_PICTURE_LABELS:
        hits += picture_at
    if not hits:
        return None
    hits.sort(key=lambda h: h[0])
    return PageFinding(DESCRIBED, "The page tells an artist what to draw, but no picture is printed there. A buyer "
                       "would get the description. Take these lines out, or make the book on a page of this app "
                       "that draws.", tuple(dict.fromkeys(n for n, _ in hits)),
                       tuple(f"Page {n}: {line}" for n, line in hits)[:12])


def _boxes(pages: list[_Page], lacking: list[str]) -> PageFinding | None:
    where = [n for n, page in enumerate(pages, start=1) if page.boxes]
    if not where:
        return None
    known = list(dict.fromkeys([c for page in pages for c in page.boxes if c != UNKNOWN] + lacking))
    which = (", ".join(show_character(c) for c in known[:6]) + (" and more" if len(known) > 6 else "")
             if known else "a character in the text")
    evidence = [f"Page {n}: {piece}" for n in where for piece in pages[n - 1].ink.around[:2]]
    return PageFinding(BOXES, f"The font can't print {which}, so an empty box is printed instead. Use words or "
                       "another character, then make the files again.", tuple(where), tuple(evidence)[:12])


def _no_drawings(pages: list[_Page], *titles: str | None) -> PageFinding | None:
    promised = picture_books.blocking(*titles)
    if promised is None:
        return None
    body = pages[FRONT_PAGES:]
    drawn = sum(1 for p in body if p.drawn)
    if body and drawn >= len(body) * MIN_DRAWN_SHARE:
        return None
    return PageFinding(NO_DRAWINGS, f"The title promises {promised.what}, but {len(body) - drawn} of its {len(body)} "
                       f"pages print only words. {promised.advice}")


def check_interior(path: Path, *titles: str | None, source: str = "", font_path: Path | None = None) -> PageReport:
    """Check the finished interior PDF of a book with these titles (title, subtitle). ``source`` (the text it was
    made from) and its font only help to name the characters printed as boxes; the boxes are found in the PDF."""
    try:
        pages = _read_pages(Path(path))
    except Exception as exc:  # any damaged file: it can't be checked, so it can't be approved
        return PageReport(0, (PageFinding(UNREADABLE, "The interior PDF could not be read "
                                          f"({type(exc).__name__}). Make the files again."),))
    if not pages:
        return PageReport(0, (PageFinding(UNREADABLE, "The interior PDF has no pages. Make the files again."),))
    found = (_no_drawings(pages, *titles), _described(pages), _leftover_notes(pages),
             _boxes(pages, _unprinted(source, font_path) if source and font_path else []))
    return PageReport(len(pages), tuple(f for f in found if f is not None))


def _unprinted(source: str, font_path: Path) -> list[str]:
    """The characters of the text that the book's font lacks and no fallback font (production.glyphs) can set either. The
    others are printed in a fallback font; invisible marks are left out."""
    from kdp_autopilot.production.glyphs import fallback_for, invisible

    return [c for c in missing_characters(source, font_path) if fallback_for(c) is None and not invisible(c)]


def check_names(title: str, subtitle: str | None, authors: Iterable[str | None]) -> list[PageFinding]:
    """The author name and the titles go on the cover, the title page and the copyright line, so an example or a
    try-out such as "Your name" there would be printed on every copy."""
    found = []
    if names := list(dict.fromkeys(a for a in authors if is_stand_in(a))):
        found.append(PageFinding(NO_AUTHOR, f'The book still says "{names[0]}" where the author\'s name goes, and it '
                                 "would be printed on the cover and the title page. Type your name or a pen name, "
                                 "then make the files again.", evidence=tuple(names)))
    for what, text in (("title", title), ("subtitle", subtitle)):
        if is_stand_in(text, title=True):
            found.append(PageFinding(NO_TITLE, f'The {what} is still "{text}", and it would be printed on the cover. '
                                     f"Type the real {what}, then make the files again.", evidence=(str(text),)))
    return found


def check_cover_words(words: str, font_path: Path) -> PageFinding | None:
    """The cover is one picture, so its words are checked against the font they were drawn with."""
    missing = missing_characters(words, font_path)
    if not missing:
        return None
    return PageFinding(BOXES, "The cover's font can't print " + ", ".join(show_character(c) for c in missing[:6]) +
                       ", so an empty box is printed on the cover instead. Change the words, then make the files "
                       "again.")
