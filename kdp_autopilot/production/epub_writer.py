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


# Added for the page designs of v0.37 (production.layouts); the classic design keeps the style sheet above as it is.
RICH_CSS = """
.label { font-size: 0.85em; font-weight: bold; letter-spacing: 0.08em; text-align: %(align)s; margin: 2.5em 0 0; color: %(accent)s; }
h1 { text-align: %(align)s; margin: %(h1)s 0 1.2em; }
h2 { color: %(accent)s; }
.box { background: #efefef; border-left: 0.25em solid %(accent)s; padding: 0.6em 0.8em; margin: 1em 0; }
.box p { margin: 0 0 0.4em; }
.break { text-align: center; margin: 1.2em 0; text-indent: 0; }
.figure { text-align: center; margin: 1.2em 0; page-break-inside: avoid; }
.figure img { max-width: 100%%; }
.line { border-bottom: 1px solid #888; height: 1.8em; margin: 0; }
ul.plain { list-style: none; padding-left: 0; margin-left: 0; }
ul.plain li { margin: 0 0 0.35em; }
.l1 { margin-left: 1.6em !important; }
.l2 { margin-left: 3.2em !important; }
.l3 { margin-left: 4.8em !important; }
.story { font-size: 1.4em; text-align: center; line-height: 1.6; }
"""
STORY_CSS = """
p { margin: 0; text-indent: 1.4em; }
p.first { text-indent: 0; }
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


def _rich_blocks(blocks, *, story: bool, add_figure) -> str:
    """The blocks of ``production.rich`` as XHTML. Figures become pictures with their content as the description."""
    from kdp_autopilot.production import rich
    from kdp_autopilot.production.pages import smart_spans

    def text(spans: Spans) -> str:
        return _inline(smart_spans(spans))

    out: list[str] = []
    fresh = True
    for i, block in enumerate(blocks):
        if isinstance(block, Paragraph):
            out.append(f'<p class="first">{text(block.spans)}</p>' if story and fresh else f"<p>{text(block.spans)}</p>")
        elif isinstance(block, rich.SceneBreak):
            if i + 1 < len(blocks) and not isinstance(blocks[i + 1], Heading):
                out.append('<p class="break">*&#160;&#160;*&#160;&#160;*</p>')
        elif isinstance(block, rich.FigureBlock):
            name = add_figure(block.figure)
            alt = escape(block.figure.alt, {'"': "&quot;"})
            out.append(f'<div class="figure"><img src="{name}" alt="{alt}"/></div>')
        elif isinstance(block, rich.WritingLines):
            out.append("".join('<div class="line">&#160;</div>' for _ in range(min(block.count, 4))))
        elif isinstance(block, rich.Box):
            first = f"<strong>{escape(block.label)}:</strong> "
            out.append('<div class="box">' + "".join(f"<p>{first if n == 0 else ''}{text(p)}</p>" for n, p in enumerate(block.paragraphs))
                       + "</div>")
        elif isinstance(block, rich.RichList):
            rows = []
            for item in block.items:
                sign = "&#9744;" if item.marker == "☐" else escape(item.marker)
                rows.append(f'<li class="l{item.level}">{sign}&#160; {text(item.spans)}</li>')
            out.append('<ul class="plain">' + "".join(rows) + "</ul>")
        else:
            out.append(_blocks([_smart_block(block)]))
        fresh = not isinstance(block, Paragraph)
    return "\n".join(out)


def _smart_block(block):
    from kdp_autopilot.production.pages import smart_spans as smart
    if isinstance(block, Heading):
        return Heading(block.level, smart(block.spans))
    if isinstance(block, ListBlock):
        return ListBlock(block.ordered, [smart(x) for x in block.items], block.start)
    if isinstance(block, Quote):
        return Quote([smart(x) for x in block.paragraphs])
    if isinstance(block, Table):
        return Table([smart(c) for c in block.header], [[smart(c) for c in r] for r in block.rows])
    return block


def _page(title: str, language: str, body: str, file_name: str, uid: str) -> epub.EpubHtml:
    item = epub.EpubHtml(title=title, file_name=file_name, lang=language, uid=uid)
    item.content = body
    item.add_link(href="style/book.css", rel="stylesheet", type="text/css")
    return item


def render_epub(path: Path, content: BookContent, *, cover_jpg: bytes | None, layout=None, family=None, color: bool = True) -> EpubResult:
    """Write the EPUB. With a ``layout`` (v0.37) the chapters keep that design's look, figures and pictures."""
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

    rich_design = layout is not None and layout.key != "classic"
    sheet = CSS
    if rich_design:
        sheet += RICH_CSS % {"align": "center" if layout.opener == "center" else "left", "accent": layout.accent if color else "#333333",
                             "h1": "0.3em" if layout.chapter_word else "2em"}
        sheet += STORY_CSS if layout.indent else ""
    css = epub.EpubItem(uid="style", file_name="style/book.css", media_type="text/css", content=sheet)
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
    if rich_design:
        chapters = _rich_chapters(book, content, layout, family, color, notes)
    for index, chapter in enumerate(content.chapters if not rich_design else (), start=1):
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


def _rich_chapters(book: epub.EpubBook, content: BookContent, layout, family, color: bool, notes: list[str]) -> list:
    from kdp_autopilot.production import figures as fig
    from kdp_autopilot.production import rich
    from kdp_autopilot.production.fonts import LORA
    from kdp_autopilot.production.pages import _numbered, fit_picture, smart

    look = fig.look_for(family or LORA, 9.5, color=color, accent=layout.accent)
    chapters, count = [], 0

    def add_image(name: str, data: bytes, kind: str) -> str:
        book.add_item(epub.EpubItem(uid=name.replace("/", "-").replace(".", "-"), file_name=name, media_type=kind, content=data))
        return name

    for index, chapter in enumerate(content.chapters, start=1):
        made = rich.parse(rich.verse(chapter) if layout.picture_book else chapter)
        notes += made.problems
        drawn = [0]

        def add_figure(figure, index: int = index, drawn: list = drawn) -> str:
            drawn[0] += 1
            return add_image(f"images/figure-{index:03d}-{drawn[0]}.png", fig.png(figure, look), "image/png")

        body = ""
        if _numbered(made.title) and layout.chapter_word:
            count += 1
            body += f'<p class="label">{layout.chapter_word} {count}</p>\n'
        if picture := content.pictures.get(chapter.position):
            name = add_image(f"images/picture-{index:03d}.jpg", fit_picture(picture, 5, 5, crop=False, color=color), "image/jpeg")
            shown = f'<div class="figure"><img src="{name}" alt="{escape(made.title, {chr(34): "&quot;"})}"/></div>\n'
        else:
            shown = ""
        text = _rich_blocks(made.blocks, story=layout.indent, add_figure=add_figure)
        if layout.picture_book:
            body += shown + f'<div class="story">{text}</div>'
        else:
            body += f"<h1>{escape(smart(made.title))}</h1>\n{shown}{text}"
        if made.notes:
            body += '\n<div class="notes"><h3>Notes</h3><ol>' + "".join(
                f'<li value="{n}">{_inline(spans)}</li>' for n, spans in made.notes) + "</ol></div>"
        item = _page(made.title, content.language, body, f"chapter-{index:03d}.xhtml", f"chapter{index:03d}")
        book.add_item(item)
        chapters.append(item)
    return chapters
