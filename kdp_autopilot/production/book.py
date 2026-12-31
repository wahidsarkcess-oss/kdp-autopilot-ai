"""The book content handed to every writer (DOCX, PDF, EPUB): one immutable snapshot."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from kdp_autopilot.production.markdown import Document, Heading, parse, plain


@dataclass(frozen=True)
class BookChapter:
    position: int
    title: str  # the table-of-contents title
    markdown: str


@dataclass(frozen=True)
class BookContent:
    title: str
    subtitle: str | None
    author: str
    chapters: tuple[BookChapter, ...]
    copyright_lines: tuple[str, ...]
    identifier: str  # unique id for this build (EPUB identifier)
    language: str = "en"
    pictures: Mapping[int, bytes] = field(default_factory=dict)  # chapter position -> its picture (PNG or JPEG)


@dataclass(frozen=True)
class ChapterDoc:
    title: str  # shown as the chapter heading and in the contents
    document: Document  # body without the leading chapter heading


def chapter_doc(chapter: BookChapter) -> ChapterDoc:
    """Parse a chapter. Its leading '# Heading' becomes the chapter title; otherwise the TOC title is used."""
    doc = parse(chapter.markdown)
    title = chapter.title
    if doc.blocks and isinstance(doc.blocks[0], Heading) and doc.blocks[0].level == 1:
        heading = plain(doc.blocks[0].spans).strip()
        if heading:
            title = heading
        doc.blocks = doc.blocks[1:]
    return ChapterDoc(title, doc)


def copyright_lines(holder: str, year: int, extra: str | None = None) -> tuple[str, ...]:
    lines = [f"Copyright © {year} {holder}. All rights reserved.",
             "No part of this book may be reproduced, stored or transmitted in any form without written "
             "permission from the copyright holder, except for brief quotations in reviews."]
    if extra:
        lines += [line.strip() for line in extra.splitlines() if line.strip()]
    return tuple(lines)
