"""Kindle eBook (EPUB 3) with EbookLib.

KDP accepts EPUB for Kindle eBooks. The file has a unique identifier, title,
language and author in its package metadata, a cover image, a navigation
document and an NCX table of contents, a stylesheet, and one XHTML file per
chapter. All text is XML-escaped; no scripts and no remote resources are
included. Links are kept only for http(s) and mailto addresses.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from xml.sax.saxutils import escape

from ebooklib import epub

from kdp_autopilot.production.book import BookContent, chapter_doc
from kdp_autopilot.production.markdown import (
    CodeBlock,
    Heading,
    ListBlock,
    Paragraph,
    Quote,
    Rule,
    Spans,
    Table,
    safe_link,
)

CSS = """
body { font-family: serif; line-height: 1.4; margin: 0 1em; }
h1 { font-size: 1.6em; text-align: center; margin: 2em 0 1em; page-break-before: always; }
h2 { font-size: 1.25em; margin-top: 1.4em; }
h3 { font-size: 1.1em; margin-top: 1.2em; }
p { margin: 0 0 0.6em; text-indent: 0; }
blockquote { margin: 0.8em 1.6em; font-style: italic; }
pre { font-family: monospace; font-size: 0.85em; white-space: pre-wrap; }
table { border-collapse: collapse; margin: 0.8em 0; }
td, th { border: 1px solid #888; padding: 0.2em 0.4em; vertical-align: top; }
.title { font-size: 2em; text-align: center; margin-top: 30%; }
.subtitle { font-size: 1.3em; text-align: center; font-style: italic; }
.author { text-align: center; margin-top: 2em; }
.copyright { font-size: 0.85em; margin-top: 40%; }
.notes { font-size: 0.9em; }
hr { border: none; text-align: center; }
"""


@dataclass(frozen=True)
class EpubResult:
    path: Path
    chapters: int
    notes: tuple[str, ...]


def _inline(spans: Spans) -> str:
    parts = []
    for s in spans:
        text = escape(s.text)
        if s.note is not None:
            parts.append(f"<sup>{text}</sup>")
            continue
        if s.code:
            text = f"<code>{text}</code>"
        if s.italic:
            text = f"<em>{text}</em>"
        if s.bold:
            text = f"<strong>{text}</strong>"
        url = safe_link(s.link)
        if url:
            text = f'<a href="{escape(url, {chr(34): "&quot;"})}">{text}</a>'
        parts.append(text)
    return "".join(parts)


def _blocks(blocks) -> str:
    out: list[str] = []
    for block in blocks:
        if isinstance(block, Heading):
            level = 2 if block.level <= 2 else 3
            out.append(f"<h{level}>{_inline(block.spans)}</h{level}>")
        elif isinstance(block, Paragraph):
            out.append(f"<p>{_inline(block.spans)}</p>")
        elif isinstance(block, ListBlock):
            tag = "ol" if block.ordered else "ul"
            start = f' start="{block.start}"' if block.ordered and block.start != 1 else ""
            items = "".join(f"<li>{_inline(item)}</li>" for item in block.items)
            out.append(f"<{tag}{start}>{items}</{tag}>")
        elif isinstance(block, Quote):
            out.append("<blockquote>" + "".join(f"<p>{_inline(p)}</p>" for p in block.paragraphs) + "</blockquote>")
        elif isinstance(block, CodeBlock):
            out.append(f"<pre>{escape(block.text)}</pre>")
        elif isinstance(block, Rule):
            out.append('<hr />')
        elif isinstance(block, Table):
            head = "".join(f"<th>{_inline(c)}</th>" for c in block.header)
            rows = "".join("<tr>" + "".join(f"<td>{_inline(c)}</td>" for c in row) + "</tr>" for row in block.rows)
            out.append(f"<table><thead><tr>{head}</tr></thead><tbody>{rows}</tbody></table>")
    return "\n".join(out)


def _page(title: str, language: str, body: str, file_name: str, uid: str) -> epub.EpubHtml:
    item = epub.EpubHtml(title=title, file_name=file_name, lang=language, uid=uid)
    item.content = body
    item.add_link(href="style/book.css", rel="stylesheet", type="text/css")
    return item


def render_epub(path: Path, content: BookContent, *, cover_jpg: bytes | None) -> EpubResult:
    book = epub.EpubBook()
    notes: list[str] = []
    book.set_identifier(content.identifier)
    book.set_title(content.title)
    book.set_language(content.language)
    book.add_author(content.author)
    if content.subtitle:
        book.add_metadata("DC", "description", content.subtitle)
    if cover_jpg:
        book.set_cover("images/cover.jpg", cover_jpg, create_page=True)
        # The cover page opens the book, so it is part of the reading order. EbookLib marks it non-linear, and
        # EPUBCheck then refuses it (non-linear content must be reachable by a link).
        book.get_item_with_id("cover").is_linear = True
    else:
        notes.append("No cover image was included in the EPUB.")

    css = epub.EpubItem(uid="style", file_name="style/book.css", media_type="text/css", content=CSS)
    book.add_item(css)

    title_body = f'<p class="title">{escape(content.title)}</p>'
    if content.subtitle:
        title_body += f'<p class="subtitle">{escape(content.subtitle)}</p>'
    title_body += f'<p class="author">{escape(content.author)}</p>'
    title_page = _page(content.title, content.language, title_body, "title.xhtml", "titlepage")
    copyright_body = '<div class="copyright">' + "".join(
        f"<p>{escape(line)}</p>" for line in content.copyright_lines) + "</div>"
    copyright_page = _page("Copyright", content.language, copyright_body, "copyright.xhtml", "copyright")
    for item in (title_page, copyright_page):
        book.add_item(item)

    chapters = []
    for index, chapter in enumerate(content.chapters, start=1):
        doc = chapter_doc(chapter)
        body = f"<h1>{escape(doc.title)}</h1>\n{_blocks(doc.document.blocks)}"
        for image in doc.document.images:
            body += f"\n<p>[Image not embedded: {escape(image.alt or image.url)}]</p>"
        if doc.document.images:
            notes.append(f"'{doc.title}' refers to {len(doc.document.images)} image(s) that are not embedded.")
        if doc.document.notes:
            body += '\n<div class="notes"><h3>Notes</h3><ol>' + "".join(
                f'<li value="{n}">{_inline(spans)}</li>' for n, spans in doc.document.notes) + "</ol></div>"
        item = _page(doc.title, content.language, body, f"chapter-{index:03d}.xhtml", f"chapter{index:03d}")
        book.add_item(item)
        chapters.append(item)

    book.toc = tuple(epub.Link(item.file_name, item.title, item.id) for item in chapters)
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    spine: list = ["cover"] if cover_jpg else []
    spine += [title_page, copyright_page, "nav", *chapters]
    book.spine = spine
    path.parent.mkdir(parents=True, exist_ok=True)
    epub.write_epub(str(path), book, {"epub3_pages": False})
    return EpubResult(path, len(chapters), tuple(notes))
