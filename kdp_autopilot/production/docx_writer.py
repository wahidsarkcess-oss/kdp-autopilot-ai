"""Editable Word manuscript (DOCX) with python-docx.

The DOCX is the owner's editable copy. It uses the chosen trim size as the
page size, mirrored inside/outside margins, one 'Heading 1' per chapter
(Word's navigation pane and KDP's Kindle converter both use these), real
lists, block quotes, tables, and a page-number field in the footer.

Fonts are named, not embedded: Word substitutes a font the computer lacks.
The print-ready file is the interior PDF, which embeds its fonts.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from docx import Document as new_document
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor

from kdp_autopilot.production.book import BookContent, chapter_doc
from kdp_autopilot.production.fonts import FontFamily
from kdp_autopilot.production.kdp_specs import Margins, TrimSize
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


@dataclass(frozen=True)
class DocxResult:
    path: Path
    chapter_headings: int
    notes: tuple[str, ...]


# Order of child elements in w:settings (OOXML schema); mirrorMargins must sit in its place.
_SETTINGS_ORDER = ("writeProtection", "view", "zoom", "removePersonalInformation", "removeDateAndTime",
                   "doNotDisplayPageBoundaries", "displayBackgroundShape", "printPostScriptOverText",
                   "printFractionalCharacterWidth", "printFormsData", "embedTrueTypeFonts", "embedSystemFonts",
                   "saveSubsetFonts", "saveFormsData", "mirrorMargins")


def _mirror_margins(document) -> None:
    settings = document.settings.element
    if settings.find(qn("w:mirrorMargins")) is not None:
        return
    element = OxmlElement("w:mirrorMargins")
    before = {qn(f"w:{name}") for name in _SETTINGS_ORDER[:-1]}
    anchor = None
    for child in settings:
        if child.tag in before:
            anchor = child
    if anchor is None:
        settings.insert(0, element)
    else:
        anchor.addnext(element)


def _page_number_footer(section) -> None:
    paragraph = section.footer.paragraphs[0]
    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = paragraph.add_run()
    for kind, text in (("begin", None), (None, "PAGE"), ("separate", None), (None, "1"), ("end", None)):
        if kind:
            fld = OxmlElement("w:fldChar")
            fld.set(qn("w:fldCharType"), kind)
            run._r.append(fld)
        elif text == "PAGE":
            instr = OxmlElement("w:instrText")
            instr.set(qn("xml:space"), "preserve")
            instr.text = " PAGE "
            run._r.append(instr)
        else:
            t = OxmlElement("w:t")
            t.text = text
            run._r.append(t)


def _add_spans(paragraph, spans: Spans) -> None:
    for s in spans:
        if s.note is not None:
            run = paragraph.add_run(s.text)
            run.font.superscript = True
            continue
        text = s.text
        url = safe_link(s.link)
        if url and url.rstrip("/") not in text:
            text = f"{text} ({url})"
        run = paragraph.add_run(text)
        run.bold = s.bold or None
        run.italic = s.italic or None
        if s.code:
            run.font.name = "Courier New"


def _set_page(section, trim: TrimSize, margins: Margins) -> None:
    section.page_width = Inches(trim.width_in)
    section.page_height = Inches(trim.height_in)
    # With mirrored margins Word treats "left" as inside and "right" as outside.
    section.left_margin = Inches(margins.inside)
    section.right_margin = Inches(margins.outside)
    section.top_margin = Inches(margins.top)
    section.bottom_margin = Inches(margins.bottom)
    section.footer_distance = Inches(max(0.2, margins.bottom / 2))


def render_docx(path: Path, content: BookContent, *, trim: TrimSize, margins: Margins, family: FontFamily,
                font_size: float = 11, line_spacing: float = 1.35, layout=None, color: bool = True) -> DocxResult:
    """Write the Word file. With a ``layout`` (v0.37) it has that design's look, figures, pictures and a real contents."""
    if layout is not None and layout.key != "classic":
        from kdp_autopilot.production.docx_rich import render_rich_docx
        return render_rich_docx(path, content, layout, trim=trim, margins=margins, family=family, font_size=font_size,
                                line_spacing=line_spacing, color=color)
    document = new_document()
    notes: list[str] = []
    _mirror_margins(document)
    styles = document.styles
    normal = styles["Normal"]
    normal.font.name = family.docx_name
    normal.font.size = Pt(font_size)
    normal.paragraph_format.line_spacing = line_spacing
    normal.paragraph_format.space_after = Pt(font_size * 0.4)
    for name in ("Heading 1", "Heading 2", "Heading 3", "Title", "Subtitle"):
        styles[name].font.name = family.docx_name
        styles[name].font.color.rgb = RGBColor(0, 0, 0)
    document.core_properties.title = content.title
    document.core_properties.author = content.author
    document.core_properties.language = content.language

    section = document.sections[0]
    _set_page(section, trim, margins)
    _page_number_footer(section)

    title = document.add_paragraph(content.title, style="Title")
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    if content.subtitle:
        sub = document.add_paragraph(content.subtitle, style="Subtitle")
        sub.alignment = WD_ALIGN_PARAGRAPH.CENTER
    author = document.add_paragraph(content.author)
    author.alignment = WD_ALIGN_PARAGRAPH.CENTER
    author.add_run().add_break(WD_BREAK.PAGE)

    for line in content.copyright_lines:
        p = document.add_paragraph(line)
        p.runs[0].font.size = Pt(max(8, font_size - 2))
    document.paragraphs[-1].add_run().add_break(WD_BREAK.PAGE)

    document.add_paragraph("Contents", style="Heading 2")
    docs = [chapter_doc(ch) for ch in content.chapters]
    for doc in docs:
        document.add_paragraph(doc.title)
    notes.append("The DOCX contents page lists chapter titles without page numbers; page numbers depend on "
                 "how Word lays out the text.")

    headings = 0
    for doc in docs:
        heading = document.add_paragraph(doc.title, style="Heading 1")
        heading.paragraph_format.page_break_before = True
        headings += 1
        for block in doc.document.blocks:
            if isinstance(block, Heading):
                level = 2 if block.level <= 2 else 3
                p = document.add_paragraph(style=f"Heading {level}")
                _add_spans(p, block.spans)
            elif isinstance(block, Paragraph):
                _add_spans(document.add_paragraph(), block.spans)
            elif isinstance(block, ListBlock):
                style = "List Number" if block.ordered else "List Bullet"
                for item in block.items:
                    _add_spans(document.add_paragraph(style=style), item)
            elif isinstance(block, Quote):
                for para in block.paragraphs:
                    _add_spans(document.add_paragraph(style="Quote"), para)
            elif isinstance(block, CodeBlock):
                p = document.add_paragraph()
                run = p.add_run(block.text)
                run.font.name = "Courier New"
                run.font.size = Pt(max(8, font_size - 1.5))
            elif isinstance(block, Rule):
                p = document.add_paragraph("* * *")
                p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            elif isinstance(block, Table):
                columns = max(1, len(block.header))
                table = document.add_table(rows=1, cols=columns)
                table.style = "Table Grid"
                for i, cell in enumerate(block.header[:columns]):
                    p = table.rows[0].cells[i].paragraphs[0]
                    _add_spans(p, cell)
                    for run in p.runs:
                        run.bold = True
                for row in block.rows:
                    cells = table.add_row().cells
                    for i, cell in enumerate(row[:columns]):
                        _add_spans(cells[i].paragraphs[0], cell)
        for image in doc.document.images:
            document.add_paragraph(f"[Image not embedded: {image.alt or image.url}]")
        if doc.document.images:
            notes.append(f"'{doc.title}' refers to {len(doc.document.images)} image(s) that are not embedded.")
        if doc.document.notes:
            document.add_paragraph("Notes", style="Heading 3")
            for number, spans in doc.document.notes:
                p = document.add_paragraph()
                p.add_run(f"{number}. ")
                _add_spans(p, spans)

    path.parent.mkdir(parents=True, exist_ok=True)
    document.save(str(path))
    # Reopen to confirm the file is readable and the chapter structure survived.
    reopened = new_document(str(path))
    found = sum(1 for p in reopened.paragraphs if p.style is not None and p.style.name == "Heading 1")
    if found != headings:
        raise ValueError(f"DOCX check failed: expected {headings} chapter headings, found {found}.")
    return DocxResult(path, headings, tuple(notes))


__all__ = ["DocxResult", "render_docx"]
