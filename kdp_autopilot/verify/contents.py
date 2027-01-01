"""What the finished files must hold, worked out from the approved text, and the comparison with what a file really holds.

The three file checks (PDF, EPUB, Word) read their file from scratch and compare its words with the text of the approved
version. Only letters and digits are compared: quote marks, list signs and spacing are the design's business.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field

from kdp_autopilot.production import markdown as md
from kdp_autopilot.production import rich
from kdp_autopilot.production.book import BookContent, chapter_doc
from kdp_autopilot.production.layouts import Layout
from kdp_autopilot.verify.model import BLOCKER, FILES, WARNING, Problem

VERSION = 2  # raise it when a file check changes: kept results are then made again
PASS, WARN, FAIL, NOT_RUN = "PASS", "WARN", "FAIL", "NOT_RUN"


def fold(text: str) -> str:
    """Only the letters and digits, small, with ligatures and accents taken apart."""
    out = unicodedata.normalize("NFKD", text or "").casefold()
    return "".join(ch for ch in out if ch.isalnum())


@dataclass(frozen=True)
class Part:
    """One chapter as it must appear."""

    title: str
    source: str
    pieces: tuple[str, ...]  # its sentences, in order
    headings: tuple[str, ...]
    figures: int
    picture: bool


@dataclass(frozen=True)
class Expected:
    title: str
    subtitle: str
    author: str
    copyright_lines: tuple[str, ...]
    language: str
    parts: tuple[Part, ...]
    layout: Layout


def _sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?:;])\s+|\n+", text) if len(fold(s)) >= 3]


def _pieces(blocks: Sequence, notes: Sequence) -> tuple[list[str], list[str], int]:
    from kdp_autopilot.production.pages import smart_spans

    def plain(spans) -> str:
        # Marks of footnotes are set as small numbers behind a word; which one is the design's business.
        return "".join(s.text for s in smart_spans([s for s in spans if s.note is None]))

    pieces, headings, figures = [], [], 0
    for b in blocks:
        if isinstance(b, md.Heading):
            headings.append(plain(b.spans))
            pieces.append(plain(b.spans))
        elif isinstance(b, md.Paragraph):
            pieces += _sentences(plain(b.spans)) if not any(s.note is not None for s in b.spans) else []
        elif isinstance(b, md.ListBlock):
            pieces += [x for item in b.items for x in _sentences(plain(item))]
        elif isinstance(b, md.Quote):
            pieces += [x for p in b.paragraphs for x in _sentences(plain(p))]
        elif isinstance(b, md.CodeBlock):
            pieces += _sentences(b.text)
        elif isinstance(b, md.Table):
            pieces += [plain(c) for row in (b.header, *b.rows) for c in row if len(fold(plain(c))) >= 3]
        elif isinstance(b, rich.RichList):
            pieces += [x for item in b.items for x in _sentences(plain(item.spans))]
        elif isinstance(b, rich.Box):
            pieces += [x for p in b.paragraphs for x in _sentences(plain(p))]
        elif isinstance(b, rich.FigureBlock):
            figures += 1
    for _, spans in notes:
        pieces += _sentences(plain(spans))
    return pieces, headings, figures


def expected(content: BookContent, layout: Layout) -> Expected:
    parts = []
    for c in content.chapters:
        if layout.key == "classic":
            doc = chapter_doc(c)
            title, blocks, notes = doc.title, doc.document.blocks, doc.document.notes
        else:
            made = rich.parse(rich.verse(c) if layout.picture_book else c)
            title, blocks, notes = made.title, made.blocks, made.notes
        pieces, headings, figures = _pieces(blocks, notes)
        parts.append(Part(title, c.markdown, tuple(pieces), tuple(headings), figures, c.position in content.pictures and layout.key != "classic"))
    return Expected(content.title, content.subtitle or "", content.author, tuple(content.copyright_lines), content.language, tuple(parts), layout)


# --- the result of checking one file ------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Line:
    """One thing that was looked at in a file."""

    label: str
    status: str
    detail: str


@dataclass(frozen=True)
class FileReport:
    kind: str  # pdf / epub / docx / puzzles
    lines: tuple[Line, ...]
    problems: tuple[Problem, ...] = ()
    limits: tuple[str, ...] = ()  # what this check can't see
    facts: Mapping[str, object] = field(default_factory=dict)
    version: int = VERSION

    @property
    def ok(self) -> bool:
        return not any(p.holds for p in self.problems) and not any(x.status == FAIL for x in self.lines)

    def to_dict(self) -> dict:
        return {"kind": self.kind, "version": self.version, "limits": list(self.limits), "facts": dict(self.facts),
                "lines": [asdict(x) for x in self.lines], "problems": [asdict(p) for p in self.problems]}

    @classmethod
    def from_dict(cls, data: Mapping) -> FileReport:
        return cls(data["kind"], tuple(Line(**x) for x in data["lines"]),
                   tuple(Problem(**{**p, "items": tuple(p.get("items", ()))}) for p in data["problems"]), tuple(data["limits"]), data["facts"], data["version"])


class Book:
    """Collects the lines and problems of one file check."""

    def __init__(self, kind: str, name: str):
        self.kind, self.name = kind, name
        self.lines: list[Line] = []
        self.problems: list[Problem] = []

    def line(self, label: str, detail: str, problems: Sequence[Problem] = ()) -> None:
        status = FAIL if any(p.holds for p in problems) else WARN if problems else PASS
        self.lines.append(Line(label, status, detail))
        self.problems += problems

    def broken(self, detail: str) -> FileReport:
        """The file can't be read at all."""
        p = Problem(f"{self.kind}_unreadable", FILES, BLOCKER, f"{self.name} can't be read", "It could not be sold like this.", "Make the files again.", detail=detail)
        return FileReport(self.kind, (Line("The file opens", FAIL, detail),), (p,))


# --- comparing words ------------------------------------------------------------------------------------------------------

_WORD = re.compile(r"[^\W\d_]{4,}")


def compare(part: Part, text: str, *, allowed: str = "") -> tuple[list[str], list[str]]:
    """(sentences of the approved chapter that the file lacks, words of the file that the chapter does not have)."""
    have = fold(text)
    lost, at = [], 0
    for piece in part.pieces:
        want = fold(piece)
        found = have.find(want, at)  # in order first, so that a sentence said twice is found twice
        if found < 0:
            found = have.find(want)
            if found < 0:
                lost.append(piece)
                continue
        else:
            at = found + len(want)
    known = {fold(w) for w in _WORD.findall(unicodedata.normalize("NFKD", part.source + " " + part.title + " " + allowed))}
    # A word cut over two lines or pages leaves its halves behind, so only words that no known word begins or ends with count.
    strange = []
    for w in dict.fromkeys(fold(x) for x in _WORD.findall(unicodedata.normalize("NFKD", text))):
        if w not in known and not any(k.startswith(w) or k.endswith(w) or w in k for k in known):
            strange.append(w)
    return lost, strange


def content_problems(kind: str, name: str, exp: Expected, texts: Sequence[str | None], *, allowed: str = "", pages: Sequence[int | None] = ()
                     ) -> tuple[list[Problem], int]:
    """(what differs between the approved text and the file, how many sentences were found)."""
    out, found = [], 0
    for i, part in enumerate(exp.parts):
        text = texts[i] if i < len(texts) else None
        page = pages[i] if i < len(pages) else None
        if text is None:
            out.append(Problem(f"{kind}_chapter_missing", FILES, BLOCKER, f"{name} has no '{part.title}'", "The buyer would not get this part.", "Make the files again.",
                               part.title, mark="missing"))
            continue
        lost, strange = compare(part, text, allowed=allowed)
        found += len(part.pieces) - len(lost)
        if lost:
            # A character that is nowhere in the file was not printed at all (a font without it): making the files again
            # does not help, changing the character does.
            absent = [c for c in dict.fromkeys("".join(lost)) if not c.isspace() and not c.isascii() and c not in text]
            fix = ("These characters are not in the file: " + ", ".join(f"{c} (U+{ord(c):04X})" for c in absent[:6])
                   + ". Replace them in the text with words or other characters, then make the files again.") if absent else \
                "Make the files again. If it happens again, look at the marks around these words."
            out.append(Problem(f"{kind}_text_missing", FILES, BLOCKER, f"{len(lost)} sentence(s) of the approved text are not in {name}",
                               "The file is not the text you approved.", fix, part.title, page,
                               quote=lost[0][:300], items=tuple(x[:200] for x in lost[:8]), mark="lost"))
        if len(strange) > max(4, 0.01 * len(part.source.split())):
            out.append(Problem(f"{kind}_text_strange", FILES, BLOCKER, f"{name} has words here that the approved text does not have", "The file is not the text you approved.",
                               "Make the files again.", part.title, page, items=tuple(strange[:12]), mark="strange"))
    return out, found


def warning(check: str, requirement: str, title: str, why: str, fix: str, **more) -> Problem:
    return Problem(check, requirement, WARNING, title, why, fix, **more)
