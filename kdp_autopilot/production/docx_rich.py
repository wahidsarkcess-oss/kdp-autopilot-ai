"""The Word file for the page designs of v0.37: the same parts as the print PDF, still easy to edit.

The contents is a real Word contents field: Word fills in the page numbers when the file is opened (it asks first) or
with "Update field". Until then it shows the chapter titles.
"""

from __future__ import annotations

import io
from pathlib import Path

from docx import Document as new_document
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor

from kdp_autopilot.production import figures as fig
from kdp_autopilot.production import markdown as md
from kdp_autopilot.production import rich
from kdp_autopilot.production.book import BookContent
from kdp_autopilot.production.docx_writer import DocxResult, _add_spans, _mirror_margins, _page_number_footer, _set_page
from kdp_autopilot.production.fonts import FontFamily
from kdp_autopilot.production.kdp_specs import Margins, TrimSize
from kdp_autopilot.production.layouts import Layout
from kdp_autopilot.production.pages import _numbered, fit_picture, smart, smart_spans


def _field(paragraph, code: str, shown: str) -> None:
    for kind, text in (("begin", None), (None, code), ("separate", None), ("text", shown), ("end", None)):
        run = paragraph.add_run()
        if kind == "text":
            run.text = shown
        elif kind:
            element = OxmlElement("w:fldChar")
            element.set(qn("w:fldCharType"), kind)
            if kind == "begin":
                element.set(qn("w:dirty"), "true")
            run._r.append(element)
        else:
            element = OxmlElement("w:instrText")
            element.set(qn("xml:space"), "preserve")
            element.text = f" {text} "
            run._r.append(element)


def _shade(paragraph, fill: str, bar: str) -> None:
    props = paragraph._p.get_or_add_pPr()
    border = OxmlElement("w:pBdr")
    left = OxmlElement("w:left")
    for name, value in (("val", "single"), ("sz", "24"), ("space", "6"), ("color", bar)):
        left.set(qn(f"w:{name}"), value)
    border.append(left)
    shade = OxmlElement("w:shd")
    for name, value in (("val", "clear"), ("color", "auto"), ("fill", fill)):
        shade.set(qn(f"w:{name}"), value)
    for element in (border, shade):  # their place in w:pPr is fixed by the format
        props.insert_element_before(element, "w:tabs", "w:suppressAutoHyphens", "w:spacing", "w:ind", "w:jc", "w:outlineLvl", "w:rPr")


def _underline(paragraph) -> None:
    props = paragraph._p.get_or_add_pPr()
    border = OxmlElement("w:pBdr")
    for side in ("bottom", "between"):
        line = OxmlElement(f"w:{side}")
        for name, value in (("val", "single"), ("sz", "4"), ("space", "1"), ("color", "888888")):
            line.set(qn(f"w:{name}"), value)
        border.append(line)
    props.insert_element_before(border, "w:shd", "w:tabs", "w:spacing", "w:ind", "w:jc", "w:rPr")


def render_rich_docx(path: Path, content: BookContent, layout: Layout, *, trim: TrimSize, margins: Margins, family: FontFamily,
                     font_size: float, line_spacing: float, color: bool) -> DocxResult:
    document = new_document()
    notes: list[str] = []
    accent = layout.accent if color else "#333333"
    ink = RGBColor.from_string(accent.lstrip("#").upper())
    center = layout.opener == "center"
    _mirror_margins(document)
    styles = document.styles
    normal = styles["Normal"]
    normal.font.name, normal.font.size = family.docx_name, Pt(font_size)
    normal.paragraph_format.line_spacing = line_spacing
    normal.paragraph_format.space_after = Pt(0 if layout.indent else font_size * 0.55)
    normal.paragraph_format.widow_control = True
    for name, size in (("Heading 1", 2.0), ("Heading 2", 1.3), ("Heading 3", 1.08), ("Title", 2.6), ("Subtitle", 1.25)):
        styles[name].font.name = family.docx_name
        styles[name].font.size = Pt(round(font_size * size * 2) / 2)
        styles[name].font.color.rgb = ink if name == "Heading 2" else RGBColor(0x11, 0x11, 0x11)
    document.core_properties.title, document.core_properties.author = content.title, content.author
    document.core_properties.language = content.language
    section = document.sections[0]
    _set_page(section, trim, margins)
    _page_number_footer(section)
    if layout.running_heads:
        section.header_distance = Inches(max(0.2, margins.top / 2))
        head = section.header.paragraphs[0]
        head.alignment = WD_ALIGN_PARAGRAPH.CENTER
        run = head.add_run(smart(content.title))
        run.italic, run.font.size = True, Pt(max(8, font_size - 2))

    for text, style in ((smart(content.title), "Title"), (smart(content.subtitle or ""), "Subtitle"), (content.author, None)):
        if text:
            p = document.add_paragraph(text, style=style) if style else document.add_paragraph(text)
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    document.paragraphs[-1].add_run().add_break(WD_BREAK.PAGE)
    for line in content.copyright_lines:
        document.add_paragraph(line).runs[0].font.size = Pt(max(8, font_size - 2))
    chapters = [rich.parse(c) for c in content.chapters]
    if layout.contents:
        document.paragraphs[-1].add_run().add_break(WD_BREAK.PAGE)
        document.add_paragraph("Contents", style="Title").alignment = WD_ALIGN_PARAGRAPH.CENTER if center else WD_ALIGN_PARAGRAPH.LEFT
        _field(document.add_paragraph(), f'TOC \\o "1-{2 if layout.sub_contents else 1}" \\h \\z \\u', "\n".join(smart(c.title) for c in chapters))
        notes.append("Word fills in the page numbers of the contents when you open the file and say yes to updating it.")

    look = fig.look_for(family, 9.5, color=color, accent=layout.accent)
    width = trim.width_in - margins.inside - margins.outside
    count = 0
    for source, made in zip(content.chapters, chapters, strict=True):
        notes += made.problems
        label = ""
        if _numbered(made.title) and layout.chapter_word:
            count += 1
            label = f"{layout.chapter_word} {count}"
            p = document.add_paragraph()
            p.paragraph_format.page_break_before = True
            p.paragraph_format.space_before = Pt(font_size * (6 if center else 1.5))
            p.paragraph_format.keep_with_next = True
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER if center else WD_ALIGN_PARAGRAPH.LEFT
            run = p.add_run(label.upper() if center else label)
            run.bold, run.font.color.rgb = True, ink
        heading = document.add_paragraph(smart(made.title), style="Heading 1")
        heading.paragraph_format.page_break_before = not label
        heading.paragraph_format.space_after = Pt(font_size * 1.6)
        heading.alignment = WD_ALIGN_PARAGRAPH.CENTER if center else WD_ALIGN_PARAGRAPH.LEFT
        if picture := content.pictures.get(source.position):
            p = document.add_paragraph()
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p.add_run().add_picture(io.BytesIO(fit_picture(picture, width, width, crop=False, color=color)), width=Inches(width))
        _blocks(document, made, layout, look, width, font_size, ink, accent)
        if made.notes:
            document.add_paragraph("Notes", style="Heading 3")
            for number, spans in made.notes:
                p = document.add_paragraph(f"{number}. ")
                _add_spans(p, spans)
    path.parent.mkdir(parents=True, exist_ok=True)
    document.save(str(path))
    reopened = new_document(str(path))
    found = sum(1 for p in reopened.paragraphs if p.style is not None and p.style.name == "Heading 1")
    if found != len(chapters):
        raise ValueError(f"DOCX check failed: expected {len(chapters)} chapter headings, found {found}.")
    return DocxResult(path, found, tuple(notes))


def _blocks(document, made: rich.RichChapter, layout: Layout, look: fig.Look, width: float, size: float, ink: RGBColor, accent: str) -> None:
    fresh = True
    for i, block in enumerate(made.blocks):
        if isinstance(block, md.Heading):
            _add_spans(document.add_paragraph(style=f"Heading {2 if block.level <= 2 else 3}"), smart_spans(block.spans))
        elif isinstance(block, md.Paragraph):
            p = document.add_paragraph()
            if layout.indent and not fresh:
                p.paragraph_format.first_line_indent = Pt(size * 1.6)
            if layout.justify:
                p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
            if layout.picture_book:
                p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            _add_spans(p, smart_spans(block.spans))
        elif isinstance(block, md.ListBlock):
            for n, item in enumerate(block.items):  # numbers are typed, so a list that continues keeps its number
                p = document.add_paragraph(style=None if block.ordered else "List Bullet")
                if block.ordered:
                    p.paragraph_format.left_indent, p.paragraph_format.first_line_indent = Pt(size * 1.8), Pt(-size * 1.8)
                    p.paragraph_format.tab_stops.add_tab_stop(Pt(size * 1.8))
                    p.add_run(f"{block.start + n}.\t")
                _add_spans(p, smart_spans(item))
        elif isinstance(block, rich.RichList):
            for item in block.items:
                p = document.add_paragraph()
                left = size * 1.8 * (item.level + 1)
                p.paragraph_format.left_indent, p.paragraph_format.first_line_indent = Pt(left), Pt(-size * 1.8)
                p.paragraph_format.tab_stops.add_tab_stop(Pt(left))
                p.add_run(f"{item.marker}\t")
                _add_spans(p, smart_spans(item.spans))
        elif isinstance(block, rich.WritingLines):
            for _ in range(block.count):
                p = document.add_paragraph(" ")
                p.paragraph_format.space_after = Pt(0)
                p.paragraph_format.line_spacing = Inches(layout.answer_line)
                _underline(p)
            document.add_paragraph()
        elif isinstance(block, rich.FigureBlock):
            p = document.add_paragraph()
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            shape = p.add_run().add_picture(io.BytesIO(fig.png(block.figure, look)), width=Inches(min(width, 4.75)))
            shape._inline.docPr.set("descr", block.figure.alt[:900])
        elif isinstance(block, rich.Box):
            for n, spans in enumerate(block.paragraphs):
                p = document.add_paragraph()
                if n == 0:
                    run = p.add_run(f"{block.label}: ")
                    run.bold, run.font.color.rgb = True, ink
                _add_spans(p, smart_spans(spans))
                _shade(p, "EFEFEF", accent.lstrip("#"))
        elif isinstance(block, rich.SceneBreak):
            if i + 1 < len(made.blocks) and not isinstance(made.blocks[i + 1], md.Heading):
                p = document.add_paragraph("*   *   *")
                p.alignment = WD_ALIGN_PARAGRAPH.CENTER
                p.paragraph_format.space_before = p.paragraph_format.space_after = Pt(size)
        elif isinstance(block, md.Quote):
            for para in block.paragraphs:
                _add_spans(document.add_paragraph(style="Quote"), smart_spans(para))
        elif isinstance(block, md.CodeBlock):
            run = document.add_paragraph().add_run(block.text)
            run.font.name, run.font.size = "Courier New", Pt(max(8, size - 1.5))
        elif isinstance(block, md.Table):
            columns = max(1, len(block.header))
            table = document.add_table(rows=1, cols=columns)
            table.style = "Table Grid"
            for n, cell in enumerate(block.header[:columns]):
                p = table.rows[0].cells[n].paragraphs[0]
                _add_spans(p, smart_spans(cell))
                for run in p.runs:
                    run.bold = True
            for row in block.rows:
                cells = table.add_row().cells
                for n, cell in enumerate(row[:columns]):
                    _add_spans(cells[n].paragraphs[0], smart_spans(cell))
            document.add_paragraph()
        fresh = not isinstance(block, md.Paragraph)
