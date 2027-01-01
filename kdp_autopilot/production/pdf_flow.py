"""Turn parsed Markdown blocks into ReportLab flowables (used by the interior PDF and the report PDFs).

Every style uses the embedded TrueType family, including list bullets and
table cells, so no unembedded standard font ever reaches the PDF.
"""

from __future__ import annotations

from dataclasses import dataclass
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY, TA_LEFT
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import HRFlowable, KeepTogether, ListFlowable, ListItem, Spacer, Table, TableStyle

from kdp_autopilot.production.fonts import FontFamily, register_reportlab
from kdp_autopilot.production.glyphs import Para as Paragraph  # every character in a font that has it
from kdp_autopilot.production.markdown import (
    CodeBlock,
    Document,
    Heading,
    ListBlock,
    Paragraph as MdParagraph,
    Quote,
    Rule,
    Spans,
    Table as MdTable,
    safe_link,
)


@dataclass(frozen=True)
class Styles:
    base: str
    body: ParagraphStyle
    first: ParagraphStyle
    h2: ParagraphStyle
    h3: ParagraphStyle
    chapter: ParagraphStyle
    quote: ParagraphStyle
    code: ParagraphStyle
    note: ParagraphStyle
    cell: ParagraphStyle
    title: ParagraphStyle
    subtitle: ParagraphStyle
    author: ParagraphStyle
    small: ParagraphStyle
    toc: ParagraphStyle
    contents_heading: ParagraphStyle


def make_styles(family: FontFamily, size: float = 11, line_spacing: float = 1.35, *,
                justify: bool = True) -> Styles:
    register_reportlab(family)
    base = family.rl_name()
    leading = size * line_spacing

    def ps(name, **kw) -> ParagraphStyle:
        kw.setdefault("fontName", base)
        kw.setdefault("fontSize", size)
        kw.setdefault("leading", leading)
        kw.setdefault("bulletFontName", base)
        return ParagraphStyle(name, **kw)

    body = ps("body", alignment=TA_JUSTIFY if justify else TA_LEFT, spaceAfter=leading * 0.5)
    return Styles(
        base=base, body=body, first=body,
        h2=ps("h2", fontName=family.rl_name("bold"), fontSize=size * 1.3, leading=size * 1.6, spaceBefore=leading,
              spaceAfter=leading * 0.4, keepWithNext=1),
        h3=ps("h3", fontName=family.rl_name("bold"), fontSize=size * 1.1, leading=size * 1.4,
              spaceBefore=leading * 0.8, spaceAfter=leading * 0.3, keepWithNext=1),
        chapter=ps("chapter", fontName=family.rl_name("display"), fontSize=size * 1.9, leading=size * 2.3,
                   spaceBefore=size * 3, spaceAfter=size * 2, alignment=TA_CENTER),
        quote=ps("quote", fontName=family.rl_name("italic"), leftIndent=size * 1.8, rightIndent=size * 1.8,
                 spaceAfter=leading * 0.5),
        code=ps("code", fontSize=size * 0.85, leading=size * 1.15, leftIndent=size, spaceAfter=leading * 0.5,
                backColor=colors.HexColor("#f2f2f2")),
        note=ps("note", fontSize=size * 0.85, leading=size * 1.15, spaceAfter=size * 0.3),
        cell=ps("cell", fontSize=size * 0.85, leading=size * 1.1),
        title=ps("title", fontName=family.rl_name("display"), fontSize=size * 2.4, leading=size * 2.9,
                 alignment=TA_CENTER, spaceAfter=size * 1.5),
        subtitle=ps("subtitle", fontName=family.rl_name("italic"), fontSize=size * 1.3, leading=size * 1.7,
                    alignment=TA_CENTER, spaceAfter=size * 3),
        author=ps("author", fontSize=size * 1.3, leading=size * 1.7, alignment=TA_CENTER),
        small=ps("small", fontSize=size * 0.85, leading=size * 1.2, spaceAfter=size * 0.6),
        toc=ps("toc", leading=leading * 1.1),
        contents_heading=ps("contents", fontName=family.rl_name("display"), fontSize=size * 1.6, leading=size * 2,
                            alignment=TA_CENTER, spaceAfter=size * 1.5),
    )


def markup(spans: Spans, *, print_urls: bool = True, live_links: bool = False) -> str:
    """ReportLab paragraph markup for a list of spans (all text escaped)."""
    parts = []
    for s in spans:
        text = escape(s.text)
        if s.note is not None:
            parts.append(f"<super>{text}</super>")
            continue
        if s.code:
            text = f'<font backColor="#eeeeee">{text}</font>'
        if s.italic:
            text = f"<i>{text}</i>"
        if s.bold:
            text = f"<b>{text}</b>"
        url = safe_link(s.link)
        if url and live_links:
            text = f'<link href="{escape(url, {chr(34): "&quot;"})}">{text}</link>'
        elif url and print_urls and url.rstrip("/") not in s.text:
            text += f" ({escape(url)})"
        parts.append(text)
    return "".join(parts) or "&nbsp;"


def _code_markup(text: str) -> str:
    lines = []
    for line in text.split("\n"):
        stripped = line.lstrip(" ")
        lines.append("&nbsp;" * (len(line) - len(stripped)) + escape(stripped))
    return "<br/>".join(lines) or "&nbsp;"


def flowables(doc: Document, styles: Styles, width: float, *, live_links: bool = False,
              notes_heading: str = "Notes", plain_heads: bool = False) -> list:
    out: list = []
    for block in doc.blocks:
        if isinstance(block, Heading):
            style = styles.h2 if block.level <= 2 else styles.h3
            out.append(Paragraph(markup(block.spans, live_links=live_links), style))
        elif isinstance(block, MdParagraph):
            out.append(Paragraph(markup(block.spans, live_links=live_links), styles.body))
        elif isinstance(block, ListBlock):
            items = [ListItem(Paragraph(markup(spans, live_links=live_links), styles.body)) for spans in block.items]
            kwargs = dict(bulletFontName=styles.base, bulletFontSize=styles.body.fontSize,
                          leftIndent=styles.body.fontSize * 1.6)
            if block.ordered:
                out.append(ListFlowable(items, bulletType="1", start=str(block.start), **kwargs))
            else:
                out.append(ListFlowable(items, bulletType="bullet", start="•", **kwargs))
            out.append(Spacer(1, styles.body.leading * 0.3))
        elif isinstance(block, Quote):
            for spans in block.paragraphs:
                out.append(Paragraph(markup(spans, live_links=live_links), styles.quote))
        elif isinstance(block, CodeBlock):
            out.append(Paragraph(_code_markup(block.text), styles.code))
        elif isinstance(block, Rule):
            out.append(HRFlowable(width="40%", thickness=0.6, color=colors.grey, spaceBefore=6, spaceAfter=10))
        elif isinstance(block, MdTable):
            out.append(_table(block, styles, width, live_links, bare=plain_heads and not any("".join(s.text for s in c).strip() for c in block.header)))
    if doc.notes:
        out.append(Paragraph(escape(notes_heading), styles.h3))
        for number, spans in doc.notes:
            out.append(Paragraph(f"{number}. " + markup(spans, live_links=live_links), styles.note))
    return out


def _table(block: MdTable, styles: Styles, width: float, live_links: bool, *, bare: bool = False):
    """``bare``: a table whose heads are all empty is drawn without them (reports only; the pages of a book never change)."""
    columns = max(1, len(block.header))
    data = [] if bare else [[Paragraph(f"<b>{markup(c, live_links=live_links)}</b>", styles.cell) for c in block.header]]
    data += [[Paragraph(markup(c, live_links=live_links), styles.cell) for c in row] for row in block.rows]
    table = Table(data, colWidths=[width / columns] * columns, repeatRows=0 if bare else 1)
    table.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
        ("FONTNAME", (0, 0), (-1, -1), styles.base),
        ("BACKGROUND", (0, 0), (0, -1) if bare else (-1, 0), colors.HexColor("#eeeeee")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 3),
    ]))
    return KeepTogether([table]) if len(data) <= 4 else table
