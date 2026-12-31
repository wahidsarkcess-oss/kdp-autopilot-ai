"""Print-ready paperback interior PDF.

* Page size is the trim size (or trim plus bleed when bleed is chosen).
* Odd (right-hand) and even (left-hand) pages mirror their margins so the
  inside margin is always on the spine side, and the inside margin is at least
  KDP's gutter for the final page count (the layout is redone when the page
  count moves into a larger gutter band).
* All text, page numbers included, stays inside the margins.
* Fonts are embedded TrueType subsets.
* Front matter: title page, copyright page, contents with page numbers. Each
  chapter starts on a new page; notes follow their chapter.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.platypus import BaseDocTemplate, Flowable, Frame, PageBreak, PageTemplate, Paragraph, Spacer
from reportlab.platypus import TableStyle
from reportlab.platypus.tableofcontents import TableOfContents

from kdp_autopilot.production.book import BookContent, chapter_doc
from kdp_autopilot.production.fonts import FontFamily
from kdp_autopilot.production.kdp_specs import (
    POINTS_PER_INCH,
    InteriorGeometry,
    KdpSpec,
    TrimSize,
    effective_margins,
    interior_geometry,
    required_gutter,
)
from kdp_autopilot.domain.enums import PaperType
from kdp_autopilot.production.pdf_flow import Styles, flowables, make_styles

PT = POINTS_PER_INCH
FOOTER_IN = 0.3  # space kept inside the bottom margin of the text frame for the page number


class _Marker(Flowable):
    """Zero-size flowable that switches page numbering on or off when it is placed."""

    def __init__(self, numbering: bool):
        super().__init__()
        self.numbering = numbering

    def wrap(self, *_):
        return 0, 0

    def draw(self):
        pass


class _InteriorDoc(BaseDocTemplate):
    def __init__(self, path: Path, geometry: InteriorGeometry, styles: Styles, content: BookContent):
        super().__init__(str(path), pagesize=(geometry.page_width * PT, geometry.page_height * PT),
                         title=content.title, author=content.author, subject=content.subtitle or content.title,
                         creator="KDP Autopilot AI", producer="KDP Autopilot AI (ReportLab)", invariant=1,
                         initialFontName=styles.base, initialFontSize=styles.body.fontSize)
        self.geometry = geometry
        self.styles = styles
        templates = []
        for template_id, page_no in (("recto", 1), ("verso", 2)):
            live = geometry.live_area(page_no)
            frame = Frame(live.x * PT, (live.y + FOOTER_IN) * PT, live.width * PT, (live.height - FOOTER_IN) * PT,
                          leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0, id=template_id)
            templates.append(PageTemplate(id=template_id, frames=[frame], onPageEnd=self._page_end))
        self.addPageTemplates(templates)
        self._reset()

    def handle_pageBegin(self):
        # Pick the page template from the page number itself. Letting ReportLab alternate templates on its
        # own drifts after forced page breaks, which would put the gutter on the wrong side of some pages.
        self.pageTemplate = self.pageTemplates[0 if (self.page + 1) % 2 == 1 else 1]
        super().handle_pageBegin()

    def _reset(self):
        self.numbering = False
        self.numbered_pages: list[int] = []
        self.chapter_pages: list[tuple[str, int]] = []

    def beforeDocument(self):
        self._reset()

    def afterFlowable(self, flowable):
        if isinstance(flowable, _Marker):
            self.numbering = flowable.numbering
        title = getattr(flowable, "_toc_title", None)
        if title:
            self.chapter_pages.append((title, self.page))
            self.notify("TOCEntry", (0, escape(title), self.page))

    def _page_end(self, canvas, doc):
        if not self.numbering:
            return
        live = self.geometry.live_area(doc.page)
        canvas.saveState()
        canvas.setFont(self.styles.base, self.styles.body.fontSize * 0.9)
        canvas.drawCentredString((live.x + live.width / 2) * PT, live.y * PT + 2, str(doc.page))
        canvas.restoreState()
        self.numbered_pages.append(doc.page)


@dataclass
class InteriorResult:
    path: Path
    geometry: InteriorGeometry
    page_count: int
    numbered_pages: list[int]
    chapter_pages: list[tuple[str, int]]
    padded_pages: int = 0
    gutter_required: float = 0.0
    notes: list[str] = field(default_factory=list)


MOST_BLANK = 10  # KDP sends back a file with more empty pages than this at its end


def padding_note(count: int, least: int) -> str:
    what = "lined Notes" if count > MOST_BLANK else "blank"
    return f"{count} {what} page(s) were added at the end to reach KDP's minimum of {least} pages."


def end_pages(count: int, mark, heading, height: float) -> list:
    """The pages added to reach KDP's smallest number of pages: empty ones, or lined "Notes" pages when there would be too
    many empty ones in a row. ``mark`` ends the page numbers, on the first of them, so the last page of text keeps its own."""
    from kdp_autopilot.production.pages import Lines  # imported here: that module builds on this one

    out: list = []
    for i in range(count):
        out.append(PageBreak())
        if i == 0:
            out.append(mark)
        if count > MOST_BLANK:
            out += [heading, Lines(max(1, int(height // 24)), 24, "#9a9a9a")]
        else:
            out.append(Spacer(1, 1))
    return out


def _story(content: BookContent, styles: Styles, geometry: InteriorGeometry, pad_pages: int) -> tuple[list, list]:
    width = geometry.live_area(1).width * PT
    height = (geometry.live_area(1).height - FOOTER_IN) * PT
    notes: list[str] = []
    story: list = [Spacer(1, height * 0.22), Paragraph(escape(content.title), styles.title)]
    if content.subtitle:
        story.append(Paragraph(escape(content.subtitle), styles.subtitle))
    story += [Spacer(1, styles.body.leading * 3), Paragraph(escape(content.author), styles.author), PageBreak()]
    story.append(Spacer(1, height * 0.55))
    story += [Paragraph(escape(line), styles.small) for line in content.copyright_lines]
    story.append(PageBreak())
    toc = TableOfContents(dotsMinLevel=0)
    # The default table style uses an unembedded base font; KDP needs every font embedded.
    toc.tableStyle = TableStyle([
        ("FONTNAME", (0, 0), (-1, -1), styles.base),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
    ])
    toc.levelStyles = [styles.toc]
    story += [Paragraph("Contents", styles.contents_heading), toc]
    for index, chapter in enumerate(content.chapters):
        doc = chapter_doc(chapter)
        story.append(PageBreak())
        if index == 0:
            story.append(_Marker(True))
        heading = Paragraph(escape(doc.title), styles.chapter)
        heading._toc_title = doc.title  # type: ignore[attr-defined]
        story.append(heading)
        story += flowables(doc.document, styles, width)
        if doc.document.images:
            notes.append(f"{doc.title}: {len(doc.document.images)} Markdown image(s) are shown as their "
                         "description only; images are not embedded from Markdown.")
    if pad_pages:
        story += end_pages(pad_pages, _Marker(False), Paragraph("Notes", styles.contents_heading), height - styles.contents_heading.leading * 2)
    return story, notes


def _build_once(path: Path, content: BookContent, geometry: InteriorGeometry, styles: Styles,
                pad_pages: int) -> InteriorResult:
    doc = _InteriorDoc(path, geometry, styles, content)
    story, notes = _story(content, styles, geometry, pad_pages)
    doc.multiBuild(story, maxPasses=6)
    from pypdf import PdfReader

    pages = len(PdfReader(str(path)).pages)
    return InteriorResult(path, geometry, pages, list(doc.numbered_pages), list(doc.chapter_pages), pad_pages,
                          notes=notes)


def render_interior(path: Path, content: BookContent, spec: KdpSpec, *, trim: TrimSize, paper: PaperType,
                    bleed: bool, family: FontFamily, font_size: float, line_spacing: float, inside_min: float,
                    outside: float, top: float, bottom: float, pad_to_minimum: bool = False) -> InteriorResult:
    """Lay out the interior, widening the gutter if the page count needs it, and pad to KDP's minimum if asked."""
    if not content.chapters:
        raise ValueError("The book has no chapters.")
    styles = make_styles(family, font_size, line_spacing)
    limits = spec.paper[paper]
    pages_guess = limits.min_pages
    pad = 0
    result = None
    for _ in range(6):
        margins = effective_margins(spec, pages_guess, bleed, inside_min=inside_min, outside=outside, top=top,
                                    bottom=bottom)
        geometry = interior_geometry(spec, trim, bleed, margins)
        result = _build_once(path, content, geometry, styles, pad)
        need = required_gutter(spec, result.page_count)
        if need > margins.inside + 1e-9:
            pages_guess = result.page_count
            continue
        if pad_to_minimum and result.page_count < limits.min_pages and pad == 0:
            pad = limits.min_pages - result.page_count
            continue
        result.gutter_required = need
        if result.padded_pages:
            result.notes.append(padding_note(result.padded_pages, limits.min_pages))
        return result
    raise RuntimeError("The interior layout did not settle on a page count; try other margins or font size.")
