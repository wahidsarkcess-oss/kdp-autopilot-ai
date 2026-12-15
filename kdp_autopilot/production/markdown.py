"""A small Markdown reader shared by the DOCX, PDF and EPUB writers.

Chapters are stored as Markdown. This module turns one chapter (or a report)
into a list of blocks with styled text runs, so every output format renders
the same structure. It covers what the Book Factory produces: headings,
paragraphs, bold, italic, inline code, links, footnotes, bullet and numbered
lists, block quotes, horizontal rules, code blocks and pipe tables. Images
are not embedded from Markdown (their alternative text is kept and the build
reports it).

Footnotes ``[^key]`` are numbered in order of first use and printed as notes
at the end of the chapter.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Span:
    text: str
    bold: bool = False
    italic: bool = False
    code: bool = False
    link: str | None = None
    note: int | None = None  # footnote number (text is the number as shown)


Spans = list[Span]


@dataclass
class Heading:
    level: int
    spans: Spans


@dataclass
class Paragraph:
    spans: Spans


@dataclass
class ListBlock:
    ordered: bool
    items: list[Spans]
    start: int = 1


@dataclass
class Quote:
    paragraphs: list[Spans]


@dataclass
class CodeBlock:
    text: str


@dataclass
class Rule:
    pass


@dataclass
class Table:
    header: list[Spans]
    rows: list[list[Spans]]


@dataclass
class ImageRef:
    alt: str
    url: str


@dataclass
class Document:
    blocks: list = field(default_factory=list)
    notes: list[tuple[int, Spans]] = field(default_factory=list)  # (number, text) in number order
    images: list[ImageRef] = field(default_factory=list)


def plain(spans: Spans) -> str:
    return "".join(s.text for s in spans)


_INLINE = re.compile(
    r"(?P<code>`[^`\n]+`)"
    r"|(?P<fn>\[\^[^\]\s]+\])"
    r"|(?P<img>!\[(?P<img_alt>[^\]]*)\]\((?P<img_url>[^)\s]*)(?:\s+\"[^\"]*\")?\))"
    r"|(?P<link>\[(?P<link_text>[^\]]+)\]\((?P<link_url>[^)\s]+)(?:\s+\"[^\"]*\")?\))"
    r"|(?P<bold>\*\*(?=\S)(?P<bold_a>.+?)(?<=\S)\*\*|__(?=\S)(?P<bold_b>.+?)(?<=\S)__)"
    r"|(?P<ital>\*(?=[^\s*])(?P<ital_a>[^*]+?)(?<=\S)\*|(?<![\w])_(?=\S)(?P<ital_b>[^_]+?)(?<=\S)_(?![\w]))"
)


class _Notes:
    def __init__(self) -> None:
        self.numbers: dict[str, int] = {}

    def number(self, key: str) -> int:
        if key not in self.numbers:
            self.numbers[key] = len(self.numbers) + 1
        return self.numbers[key]


def parse_inline(text: str, notes: _Notes | None = None, images: list[ImageRef] | None = None, *,
                 bold: bool = False, italic: bool = False, link: str | None = None) -> Spans:
    notes = notes or _Notes()
    out: Spans = []
    pos = 0
    for m in _INLINE.finditer(text):
        if m.start() > pos:
            out.append(Span(text[pos:m.start()], bold=bold, italic=italic, link=link))
        if m.group("code"):
            out.append(Span(m.group("code")[1:-1], bold=bold, italic=italic, code=True, link=link))
        elif m.group("fn"):
            n = notes.number(m.group("fn")[2:-1])
            out.append(Span(str(n), note=n))
        elif m.group("img"):
            alt = m.group("img_alt").strip() or "image"
            if images is not None:
                images.append(ImageRef(alt, m.group("img_url")))
            out.append(Span(f"[Image: {alt}]", bold=bold, italic=True, link=link))
        elif m.group("link"):
            out.extend(parse_inline(m.group("link_text"), notes, images, bold=bold, italic=italic,
                                    link=m.group("link_url")))
        elif m.group("bold"):
            inner = m.group("bold_a") or m.group("bold_b")
            out.extend(parse_inline(inner, notes, images, bold=True, italic=italic, link=link))
        elif m.group("ital"):
            inner = m.group("ital_a") or m.group("ital_b")
            out.extend(parse_inline(inner, notes, images, bold=bold, italic=True, link=link))
        pos = m.end()
    if pos < len(text):
        out.append(Span(text[pos:], bold=bold, italic=italic, link=link))
    return [s for s in out if s.text]


_HEADING = re.compile(r"^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$")
_RULE = re.compile(r"^\s{0,3}(?:(?:\*\s*){3,}|(?:-\s*){3,}|(?:_\s*){3,})$")
_BULLET = re.compile(r"^\s{0,3}[-*+]\s+(.*)$")
_NUMBER = re.compile(r"^\s{0,3}(\d{1,9})[.)]\s+(.*)$")
_QUOTE = re.compile(r"^\s{0,3}>\s?(.*)$")
_FENCE = re.compile(r"^\s{0,3}(```|~~~)")
_NOTE_DEF = re.compile(r"^\[\^([^\]\s]+)\]:\s*(.*)$")
_TABLE_SEP = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")


def _starts_block(line: str, nxt: str | None) -> bool:
    return bool(_HEADING.match(line) or _RULE.match(line) or _BULLET.match(line) or _NUMBER.match(line)
                or _QUOTE.match(line) or _FENCE.match(line) or _NOTE_DEF.match(line)
                or (line.strip().startswith("|") and nxt is not None and _TABLE_SEP.match(nxt)))


def _cells(line: str) -> list[str]:
    line = line.strip()
    if line.startswith("|"):
        line = line[1:]
    if line.endswith("|") and not line.endswith("\\|"):
        line = line[:-1]
    return [c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", line)]


def parse(markdown: str) -> Document:
    doc = Document()
    notes = _Notes()
    note_defs: dict[str, str] = {}
    lines = (markdown or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    i = 0

    def inline(text: str) -> Spans:
        return parse_inline(text, notes, doc.images)

    while i < len(lines):
        line = lines[i]
        nxt = lines[i + 1] if i + 1 < len(lines) else None
        if not line.strip():
            i += 1
            continue
        if m := _FENCE.match(line):
            fence = m.group(1)
            body = []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith(fence):
                body.append(lines[i])
                i += 1
            doc.blocks.append(CodeBlock("\n".join(body)))
            i += 1
            continue
        if m := _HEADING.match(line):
            doc.blocks.append(Heading(len(m.group(1)), inline(m.group(2))))
            i += 1
            continue
        if _RULE.match(line):
            doc.blocks.append(Rule())
            i += 1
            continue
        if m := _NOTE_DEF.match(line):
            body = [m.group(2)]
            i += 1
            while i < len(lines) and lines[i].startswith(("    ", "\t")) and lines[i].strip():
                body.append(lines[i].strip())
                i += 1
            note_defs[m.group(1)] = " ".join(body)
            continue
        if line.strip().startswith("|") and nxt is not None and _TABLE_SEP.match(nxt):
            header = [inline(c) for c in _cells(line)]
            rows = []
            i += 2
            while i < len(lines) and lines[i].strip().startswith("|"):
                cells = [inline(c) for c in _cells(lines[i])]
                cells += [[] for _ in range(len(header) - len(cells))]
                rows.append(cells[:len(header)])
                i += 1
            doc.blocks.append(Table(header, rows))
            continue
        if _QUOTE.match(line):
            paras, current = [], []
            while i < len(lines) and (m := _QUOTE.match(lines[i])):
                if m.group(1).strip():
                    current.append(m.group(1).strip())
                elif current:
                    paras.append(inline(" ".join(current)))
                    current = []
                i += 1
            if current:
                paras.append(inline(" ".join(current)))
            doc.blocks.append(Quote(paras))
            continue
        if _BULLET.match(line) or _NUMBER.match(line):
            ordered = bool(_NUMBER.match(line))
            start = int(_NUMBER.match(line).group(1)) if ordered else 1
            items: list[str] = []
            while i < len(lines):
                cur = lines[i]
                m = _NUMBER.match(cur) if ordered else _BULLET.match(cur)
                if m:
                    items.append(m.group(2) if ordered else m.group(1))
                elif cur.strip() and cur.startswith(("  ", "\t")) and items:
                    items[-1] += " " + cur.strip()
                else:
                    break
                i += 1
            doc.blocks.append(ListBlock(ordered, [inline(t) for t in items], start))
            continue
        para = [line.strip()]
        i += 1
        while i < len(lines) and lines[i].strip() and not _starts_block(lines[i], lines[i + 1] if i + 1 < len(
                lines) else None):
            para.append(lines[i].strip())
            i += 1
        doc.blocks.append(Paragraph(inline(" ".join(para))))

    # Notes in the order they are first referenced; definitions nobody references are listed after them.
    for key in list(note_defs):
        notes.number(key)
    by_number = {n: k for k, n in notes.numbers.items()}
    for n in sorted(by_number):
        text = note_defs.get(by_number[n])
        spans = parse_inline(text, _Notes(), doc.images) if text is not None else [
            Span("(This note has no text in the manuscript.)", italic=True)]
        doc.notes.append((n, spans))
    return doc


def first_heading(doc: Document) -> str | None:
    for block in doc.blocks:
        if isinstance(block, Heading):
            return plain(block.spans).strip()
        return None
    return None


SAFE_LINK = re.compile(r"^(https?://|mailto:)[^\s<>\"']+$", re.I)


def safe_link(url: str | None) -> str | None:
    """Only http(s) and mailto links become live links in the output files."""
    if url and SAFE_LINK.match(url.strip()):
        return url.strip()
    return None
