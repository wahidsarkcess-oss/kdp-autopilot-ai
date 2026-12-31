"""Chapters with more than plain Markdown: figures, boxes, writing lines, tick boxes, nested lists and answer options.

``markdown.parse`` stays exactly as it was, because books made before v0.37 must come out the same. This module takes
the special blocks out first, lets ``markdown.parse`` read the rest, and puts them back in their places.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace

from kdp_autopilot.production import figures as fig
from kdp_autopilot.production import markdown as md
from kdp_autopilot.production.book import BookChapter

BOX_LABELS = ("tip", "warning", "example", "key point", "key idea", "try this", "remember", "note", "caution", "safety", "key fact")


@dataclass
class FigureBlock:
    figure: fig.Figure


@dataclass
class WritingLines:
    count: int


@dataclass
class Box:
    label: str
    paragraphs: list[md.Spans]


@dataclass
class Item:
    marker: str  # "•", "3.", "a)", or "☐" for a tick box
    spans: md.Spans
    level: int = 0
    checked: bool = False


@dataclass
class RichList:
    items: list[Item] = field(default_factory=list)


@dataclass
class SceneBreak:
    pass


@dataclass
class RichChapter:
    title: str
    blocks: list
    notes: list[tuple[int, md.Spans]]
    images: list[md.ImageRef]
    problems: list[str] = field(default_factory=list)


_FIGURE = re.compile(r"^[ \t]*```[ \t]*figure[ \t]*$", re.I)
_LINES = re.compile(r"\[lines?:\s*(\d{1,2})\]", re.I)
_ITEM = re.compile(r"^(\s*)([-*+•]|\d{1,3}[.)]|\(?[a-hA-H][.)])\s+(.*)$")
_TICK = re.compile(r"^\[([ xX]?)\]\s*(.*)$")
_TOKEN = re.compile(r"^\ue000(\d+)\ue001$")


def _is_item(line: str) -> bool:
    m = _ITEM.match(line)
    # "A. Smith wrote" at the start of a line is a sentence; letters only count as options when indented
    return bool(m) and (not re.match(r"^\(?[A-Za-z][.)]$", m.group(2)) or bool(m.group(1)) or m.group(2).endswith(")"))


def _rich_list(lines: list[str]) -> RichList | None:
    """The list, when it has tick boxes, options or more than one level; None for a plain list."""
    rows: list[tuple[int, str, str]] = []
    for line in lines:
        m = _ITEM.match(line)
        if m and _is_item(line):
            rows.append((len(m.group(1).expandtabs(4)), m.group(2), m.group(3).strip()))
        elif rows:
            rows[-1] = (rows[-1][0], rows[-1][1], rows[-1][2] + " " + line.strip())
    if not rows:
        return None
    letters = any(re.match(r"^\(?[A-Za-z][.)]$", m) for _, m, _ in rows)
    ticks = any(_TICK.match(t) for _, _, t in rows)
    indents = sorted({i for i, _, _ in rows})
    if not letters and not ticks and (len(indents) == 1 or indents[-1] < 2):
        return None
    out = RichList()
    numbered = any(re.match(r"^\d", m) for _, m, _ in rows)
    for indent, marker, text in rows:
        level = min(3, sum(1 for i in indents if i < indent))
        if re.match(r"^\(?[A-Za-z][.)]$", marker):
            marker = marker.strip("(").rstrip(".)").lower() + ")"
            level = max(level, 1 if numbered else 0)
        elif marker[0].isdigit():
            marker = marker.rstrip(".)") + "."
        else:
            marker = "•" if level == 0 else "–"
        checked = False
        if t := _TICK.match(text):
            marker, checked, text = "☐", t.group(1).lower() == "x", t.group(2)
        out.items.append(Item(marker, md.parse_inline(text), level, checked))
    return out


def verse(chapter: BookChapter) -> BookChapter:
    """A page of a picture story: every line stays a line of its own, as it was written to be read aloud."""
    text = re.sub(r"[ \t]*\n[ \t]*\n?[ \t]*", "\n\n", (chapter.markdown or "").replace("\r\n", "\n").strip())
    return replace(chapter, markdown=text)


def parse(chapter: BookChapter) -> RichChapter:
    lines = (chapter.markdown or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    kept: list[str] = []
    special: list[object] = []
    problems: list[str] = []

    def token(block: object) -> None:
        special.append(block)
        kept.extend(["", f"\ue000{len(special) - 1}\ue001", ""])

    i = 0
    while i < len(lines):
        line = lines[i]
        if _FIGURE.match(line):
            body = []
            i += 1
            while i < len(lines) and lines[i].strip() != "```":
                body.append(lines[i])
                i += 1
            i += 1
            try:
                token(FigureBlock(fig.read("\n".join(body))))
            except fig.FigureError as exc:
                problems.append(f"{chapter.title}: a figure was left out because {exc}")
            continue
        if re.match(r"^\s{0,3}(```|~~~)", line):  # other code stays as it is
            mark = line.strip()[:3]
            kept.append(line)
            i += 1
            while i < len(lines):
                kept.append(lines[i])
                i += 1
                if lines[i - 1].strip().startswith(mark):
                    break
            continue
        if _is_item(line) and not re.match(r"^\s{0,3}(?:(?:\*\s*){3,}|(?:-\s*){3,})$", line):
            start, group = i, []
            while i < len(lines) and lines[i].strip() and (_is_item(lines[i]) or lines[i].startswith(("  ", "\t"))) \
                    and not _FIGURE.match(lines[i]):
                group.append(lines[i])
                i += 1
            if not group:
                group, i = [line], start + 1
            # Writing lines inside a list split it, so each question keeps its own room.
            part: list[str] = []

            def close() -> None:
                if part:
                    made = _rich_list(part)
                    if made is None:
                        kept.extend(part + [""])
                    else:
                        token(made)
                    part.clear()
            for g in group:
                if m := _LINES.search(g):
                    before = (g[:m.start()] + g[m.end():]).rstrip()
                    if before.strip() and not re.match(r"^\s*(?:[-*+•]|\d{1,3}[.)])\s*$", before):
                        part.append(before)
                    close()
                    token(WritingLines(max(1, min(30, int(m.group(1))))))
                else:
                    part.append(g)
            close()
            continue
        if m := _LINES.search(line):
            before = (line[:m.start()] + line[m.end():]).strip()
            if before:
                kept.append(before)
            token(WritingLines(max(1, min(30, int(m.group(1))))))
            i += 1
            continue
        kept.append(line)
        i += 1

    doc = md.parse("\n".join(kept))
    title, blocks = chapter.title, []
    source = doc.blocks
    if source and isinstance(source[0], md.Heading) and source[0].level == 1:
        title = md.plain(source[0].spans).strip() or title
        source = source[1:]
    for block in source:
        if isinstance(block, md.Paragraph) and (m := _TOKEN.match(md.plain(block.spans).strip())):
            blocks.append(special[int(m.group(1))])
        elif isinstance(block, md.Quote):
            blocks.append(_box(block) or block)
        elif isinstance(block, md.Rule):
            blocks.append(SceneBreak())
        else:
            blocks.append(block)
    return RichChapter(title, blocks, doc.notes, doc.images, problems)


def _box(quote: md.Quote) -> Box | None:
    """A quote block that starts with '**Tip:**' is a box."""
    if not quote.paragraphs or not quote.paragraphs[0]:
        return None
    first = quote.paragraphs[0][0]
    label = first.text.strip().rstrip(":").strip()
    if not first.bold or label.lower() not in BOX_LABELS:
        return None
    rest = [md.Span(quote.paragraphs[0][1].text.lstrip(" :"), *_style(quote.paragraphs[0][1]))] + quote.paragraphs[0][2:] \
        if len(quote.paragraphs[0]) > 1 else []
    paragraphs = ([rest] if md.plain(rest).strip() else []) + quote.paragraphs[1:]
    return Box(label[0].upper() + label[1:], paragraphs) if paragraphs else None


def _style(span: md.Span) -> tuple:
    return span.bold, span.italic, span.code, span.link, span.note
