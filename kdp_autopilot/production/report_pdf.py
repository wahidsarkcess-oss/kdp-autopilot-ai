"""PDF versions of the research report and the quality-control report.

Both reports already exist as Markdown (Phases 2 and 4). This module lays
that Markdown out on US Letter pages with an embedded font, live links and a
page-number footer, so the owner can keep or share a fixed copy.
"""

from __future__ import annotations

import io
from xml.sax.saxutils import escape

from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import Paragraph, SimpleDocTemplate

from kdp_autopilot.production.fonts import FontFamily, available_families
from kdp_autopilot.production.markdown import Document, Heading, parse
from kdp_autopilot.production.pdf_flow import flowables, make_styles, markup

MARGIN = 0.8 * 72


def render_report_pdf(markdown_text: str, *, title: str, author: str = "KDP Autopilot AI",
                      family: FontFamily | None = None) -> bytes:
    family = family or available_families()[0]
    styles = make_styles(family, 10, 1.3, justify=False)
    h1 = ParagraphStyle("report-h1", parent=styles.h2, fontName=family.rl_name("bold"), fontSize=17, leading=21,
                        spaceBefore=6, spaceAfter=10, alignment=TA_LEFT)
    out = io.BytesIO()
    width = letter[0] - 2 * MARGIN
    doc = SimpleDocTemplate(out, pagesize=letter, leftMargin=MARGIN, rightMargin=MARGIN, topMargin=MARGIN,
                            bottomMargin=MARGIN, title=title, author=author, creator="KDP Autopilot AI",
                            initialFontName=styles.base, initialFontSize=10, invariant=1)
    parsed = parse(markdown_text or "")
    story: list = []
    buffer: list = []

    def flush(notes):
        if buffer or notes:
            story.extend(flowables(Document(list(buffer), notes), styles, width, live_links=True))
            buffer.clear()

    for block in parsed.blocks:
        if isinstance(block, Heading) and block.level == 1:
            flush([])
            story.append(Paragraph(markup(block.spans, live_links=True), h1))
        else:
            buffer.append(block)
    flush(parsed.notes)
    if not story:
        story.append(Paragraph(escape(title), h1))

    def footer(canvas, document):
        canvas.saveState()
        canvas.setFont(styles.base, 8)
        canvas.drawString(MARGIN, MARGIN / 2, title[:90])
        canvas.drawRightString(letter[0] - MARGIN, MARGIN / 2, f"Page {document.page}")
        canvas.restoreState()

    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return out.getvalue()
