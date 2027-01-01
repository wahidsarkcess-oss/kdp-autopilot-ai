"""The print PDF for the page designs of v0.37 (``layouts``): novel, non-fiction, course book, workbook, reference and
picture book.

``pdf_interior`` still draws every book in the classic design, unchanged. Both keep the same promises: the page is the
trim size, the inside margin follows KDP's gutter for the final number of pages, all text stays inside the margins, and
every font is embedded.
"""

from __future__ import annotations

import io
import re
from dataclasses import dataclass, field
from pathlib import Path
from xml.sax.saxutils import escape

from PIL import Image
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY, TA_LEFT
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.platypus import BaseDocTemplate, Flowable, Frame, KeepTogether, PageBreak, PageTemplate, Spacer, Table, TableStyle
from reportlab.platypus.tableofcontents import TableOfContents

from kdp_autopilot.domain.enums import PaperType
from kdp_autopilot.production import figures as fig
from kdp_autopilot.production import glyphs
from kdp_autopilot.production import markdown as md
from kdp_autopilot.production import rich
from kdp_autopilot.production.book import BookContent
from kdp_autopilot.production.fonts import FIRA_ROUND, FontFamily, register_reportlab
from kdp_autopilot.production.glyphs import Para as Paragraph  # every character in a font that has it
from kdp_autopilot.production.kdp_specs import (
    POINTS_PER_INCH as PT, InteriorGeometry, KdpSpec, TrimSize, effective_margins, interior_geometry, required_gutter)
from kdp_autopilot.production.layouts import Layout
from kdp_autopilot.production.pdf_flow import _code_markup, markup
from kdp_autopilot.production.pdf_interior import InteriorResult, end_pages, padding_note

FOOTER_IN, HEADER_IN = 0.3, 0.32
COLOR_PAPER = (PaperType.STANDARD_COLOR_WHITE, PaperType.PREMIUM_COLOR_WHITE)
_ROUTINE_PARTS = re.compile(r"^(?:objectives?|practice|check yourself|key terms|worked example|review questions|answers?|summary|notes)\b", re.I)


# --- typography -------------------------------------------------------------------------------------------------------

def smart_spans(spans: md.Spans) -> md.Spans:
    """Straight quotes, double hyphens and three dots as a printer sets them."""
    out, before = [], " "
    for s in spans:
        if s.code or s.note is not None:
            out.append(s)
            before = "x"
            continue
        text = s.text.replace("---", "—").replace("--", "–" if re.search(r"\d--\d", s.text) else "—").replace("...", "…")
        made = []
        for i, ch in enumerate(text):
            last = made[-1] if made else before
            if ch == '"':
                ch = "“" if last in " \u00a0([{—–-/\n“‘" else "”"
            elif ch == "'":
                following = text[i + 1:i + 3]
                ch = "‘" if last in " \u00a0([{—–/\n“" and not re.match(r"\d\d|(?:em|ti|tw)", following) else "’"
            made.append(ch)
        text = "".join(made)
        out.append(md.Span(text, s.bold, s.italic, s.code, s.link, s.note))
        before = text[-1:] or before
    return out


def smart(text: str) -> str:
    return "".join(s.text for s in smart_spans([md.Span(text)]))


def mark(spans: md.Spans) -> str:
    return markup(smart_spans(spans))


@dataclass
class Sheet:
    """The styles of one book."""

    layout: Layout
    family: FontFamily
    size: float
    lead: float
    color: bool
    accent: str
    tint: str
    rule: str
    styles: dict[str, ParagraphStyle] = field(default_factory=dict)

    def __getitem__(self, name: str) -> ParagraphStyle:
        return self.styles[name]


def make_sheet(layout: Layout, family: FontFamily, size: float, spacing: float, *, color: bool, title: str = "") -> Sheet:
    register_reportlab(family)
    base, bold, italic, display = (family.rl_name(x) for x in ("regular", "bold", "italic", "display"))
    if layout.picture_book and family.key == "fira":
        from kdp_autopilot.quality.page_check import missing_characters
        if not missing_characters(title, FIRA_ROUND.path("display")):
            register_reportlab(FIRA_ROUND)
            display = FIRA_ROUND.rl_name("display")
    lead = size * spacing
    accent = layout.accent if color else "#2b2b2b"
    tint, rule = ("#eaf1f6", "#9bb7c9") if color else ("#eeeeee", "#9a9a9a")
    if color and layout.key == "workbook":
        tint, rule = "#ebf3ee", "#9dbcab"

    def ps(name: str, **kw) -> ParagraphStyle:
        kw = {"fontName": base, "fontSize": size, "leading": lead, "bulletFontName": base, "bulletFontSize": size, "allowWidows": 0,
              "allowOrphans": 0, "textColor": colors.HexColor("#111111")} | kw
        return ParagraphStyle(name, **kw)

    ink = colors.HexColor(accent)
    align = TA_JUSTIFY if layout.justify else TA_LEFT
    body = ps("body", alignment=align, spaceAfter=0 if layout.indent else lead * 0.5, firstLineIndent=size * 1.6 if layout.indent else 0)
    s = {
        "body": body,
        "first": ps("first", alignment=align, spaceAfter=body.spaceAfter),
        "ask": ps("ask", alignment=TA_LEFT, spaceAfter=lead * 0.35, keepWithNext=1),
        "h2": ps("h2", fontName=bold, fontSize=size * 1.32, leading=size * 1.65, spaceBefore=lead * 1.15, spaceAfter=lead * 0.45,
                 keepWithNext=1, textColor=ink),
        "h3": ps("h3", fontName=bold, fontSize=size * 1.08, leading=size * 1.45, spaceBefore=lead * 0.8, spaceAfter=lead * 0.3, keepWithNext=1),
        "label": ps("label", fontName=bold, fontSize=size * 0.86, leading=size * 1.3, textColor=ink,
                    alignment=TA_CENTER if layout.opener == "center" else TA_LEFT, spaceAfter=size * 0.6, keepWithNext=1),
        "chapter": ps("chapter", fontName=display, fontSize=size * 2.0, leading=size * 2.45, spaceAfter=size * 1.0,
                      alignment=TA_CENTER if layout.opener == "center" else TA_LEFT, keepWithNext=1),
        "quote": ps("quote", fontName=italic, leftIndent=size * 1.8, rightIndent=size * 1.4, spaceBefore=lead * 0.3, spaceAfter=lead * 0.6),
        "code": ps("code", fontSize=size * 0.85, leading=size * 1.2, leftIndent=size, spaceAfter=lead * 0.5),
        "note": ps("note", fontSize=size * 0.84, leading=size * 1.2, spaceAfter=size * 0.3),
        "cell": ps("cell", fontSize=size * 0.9, leading=size * 1.22),
        "head": ps("head", fontName=bold, fontSize=size * 0.9, leading=size * 1.22),
        "box": ps("box", fontSize=size * 0.96, leading=lead * 0.96, alignment=TA_LEFT),
        "boxlabel": ps("boxlabel", fontName=bold, fontSize=size * 0.96, leading=lead * 0.96, textColor=ink),
        "break": ps("break", alignment=TA_CENTER, spaceBefore=lead * 0.7, spaceAfter=lead * 0.7, keepWithNext=1),
        "title": ps("title", fontName=display, fontSize=size * (2.7 if not layout.picture_book else 2.1), leading=size * (3.2 if not
                    layout.picture_book else 2.5), alignment=TA_CENTER, spaceAfter=size * 1.4),
        "subtitle": ps("subtitle", fontName=italic, fontSize=size * (1.25 if not layout.picture_book else 0.9),
                       leading=size * (1.7 if not layout.picture_book else 1.25), alignment=TA_CENTER, spaceAfter=size * 2),
        "author": ps("author", fontSize=size * (1.25 if not layout.picture_book else 0.95), leading=size * 1.7, alignment=TA_CENTER),
        "small": ps("small", fontSize=min(size * 0.84, 10.5), leading=min(size * 0.84, 10.5) * 1.42, spaceAfter=size * 0.55),
        "toc": ps("toc", leading=lead * 1.18, rightIndent=size * 2.2, leftIndent=0),
        "toc2": ps("toc2", fontSize=size * 0.92, leading=lead * 1.02, leftIndent=size * 1.6, rightIndent=size * 2.2,
                   textColor=colors.HexColor("#333333")),
        "contents": ps("contents", fontName=display, fontSize=size * 1.8, leading=size * 2.3, spaceAfter=size * 1.4,
                       alignment=TA_CENTER if layout.opener == "center" else TA_LEFT),
    }
    return Sheet(layout, family, size, lead, color, accent, tint, rule, s)


# --- flowables of our own ------------------------------------------------------------------------------------------------

class _Mark(Flowable):
    """Zero-size: tells the document what kind of page this is."""

    def __init__(self, **values):
        super().__init__()
        self.values = values

    def wrap(self, *_):
        return 0, 0

    def draw(self):
        pass


class Lines(Flowable):
    """Writing lines; cut over two pages when they don't fit."""

    def __init__(self, count: int, gap: float, color: str):
        super().__init__()
        self.count, self.gap, self.color = count, gap, color
        self.spaceAfter = gap * 0.55

    def wrap(self, width, height):
        self.width = width
        return width, self.count * self.gap

    def split(self, width, height):
        fits = int(height // self.gap)
        if fits < 1 or fits >= self.count:
            return []
        return [Lines(fits, self.gap, self.color), Lines(self.count - fits, self.gap, self.color)]

    def draw(self):
        self.canv.setStrokeColor(colors.HexColor(self.color))
        self.canv.setLineWidth(0.6)
        for i in range(self.count):
            y = (self.count - 1 - i) * self.gap + 1
            self.canv.line(0, y, self.width, y)


class Tick(Flowable):
    """A tick box with its words."""

    def __init__(self, words: Paragraph, indent: float, size: float, color: str):
        super().__init__()
        self.words, self.indent, self.size, self.color = words, indent, size, color

    def wrap(self, width, height):
        self.width = width
        _, h = self.words.wrap(width - self.indent - self.size * 1.8, height)
        self.height = h + self.size * 0.45
        return width, self.height

    def draw(self):
        self.words.drawOn(self.canv, self.indent + self.size * 1.8, self.size * 0.45)
        self.canv.setStrokeColor(colors.HexColor(self.color))
        self.canv.setLineWidth(0.9)
        self.canv.roundRect(self.indent + 1, self.height - self.size * 1.22, self.size * 0.95, self.size * 0.95, 1.5)


class HeadBar(Flowable):
    """The short thick rule under a chapter's title."""

    def __init__(self, width: float, color: str, thick: float = 2.2, center: bool = False, after: float = 14):
        super().__init__()
        self.long, self.color, self.thick, self.center, self.spaceAfter = width, color, thick, center, after

    def wrap(self, width, height):
        self.avail = width
        return width, self.thick

    def draw(self):
        x = (self.avail - self.long) / 2 if self.center else 0
        self.canv.setFillColor(colors.HexColor(self.color))
        self.canv.rect(x, 0, self.long, self.thick, stroke=0, fill=1)


class PagePicture(Flowable):
    """A picture that fills the page (to the bleed) or the space inside the margins."""

    def __init__(self, data: bytes, page: tuple[float, float], full: bool):
        super().__init__()
        self.data, self.page, self.full = data, page, full

    def wrap(self, width, height):
        self.box = width, height
        return width, height - 1

    def draw(self):
        if self.full:
            x, y = self.canv.absolutePosition(0, 0)
            self.canv.drawImage(ImageReader(io.BytesIO(self.data)), -x, -y, self.page[0], self.page[1])
            return
        image = ImageReader(io.BytesIO(self.data))
        w, h = image.getSize()
        k = min(self.box[0] / w, self.box[1] / h)
        self.canv.drawImage(image, (self.box[0] - w * k) / 2, (self.box[1] - h * k) / 2, w * k, h * k)


class InlinePicture(Flowable):
    def __init__(self, data: bytes, share: float = 0.42):
        super().__init__()
        self.data, self.share = data, share
        self.spaceAfter = 10

    def wrap(self, width, height):
        w, h = ImageReader(io.BytesIO(self.data)).getSize()
        k = min(width / w, height * self.share / h)
        self.width, self.size = width, (w * k, h * k)
        return width, h * k

    def draw(self):
        self.canv.drawImage(ImageReader(io.BytesIO(self.data)), (self.width - self.size[0]) / 2, 0, *self.size)


def fit_picture(data: bytes, width_in: float, height_in: float, *, crop: bool, color: bool, dpi: int = 300) -> bytes:
    """The picture at its printed size: cut to the shape of the page when it fills it, grey for black ink."""
    image = Image.open(io.BytesIO(data)).convert("RGB")
    if crop:
        want = width_in / height_in
        w, h = image.size
        if w / h > want:
            cut = int(round(h * want))
            image = image.crop(((w - cut) // 2, 0, (w - cut) // 2 + cut, h))
        elif w / h < want:
            cut = int(round(w / want))
            image = image.crop((0, (h - cut) // 2, w, (h - cut) // 2 + cut))
        most = (int(round(width_in * dpi)) + 1, int(round(height_in * dpi)) + 1)
        if image.size[0] > most[0] * 1.25:
            image = image.resize(most, Image.LANCZOS)
    if not color:
        image = image.convert("L")
    out = io.BytesIO()
    image.save(out, "JPEG", quality=92, dpi=(dpi, dpi))
    return out.getvalue()


# --- the document -------------------------------------------------------------------------------------------------------

class _Doc(BaseDocTemplate):
    def __init__(self, path: Path, geometry: InteriorGeometry, sheet: Sheet, content: BookContent):
        base = sheet.family.rl_name()
        super().__init__(str(path), pagesize=(geometry.page_width * PT, geometry.page_height * PT), title=content.title, author=content.author,
                         subject=content.subtitle or content.title, creator="KDP Autopilot AI", producer="KDP Autopilot AI (ReportLab)",
                         invariant=1, initialFontName=base, initialFontSize=sheet.size)
        self.geometry, self.sheet, self.content = geometry, sheet, content
        head = HEADER_IN if sheet.layout.running_heads else 0
        templates = []
        for name, page_no in (("recto", 1), ("verso", 2)):
            live = geometry.live_area(page_no)
            frame = Frame(live.x * PT, (live.y + FOOTER_IN) * PT, live.width * PT, (live.height - FOOTER_IN - head) * PT, leftPadding=0,
                          rightPadding=0, topPadding=0, bottomPadding=0, id=name)
            templates.append(PageTemplate(id=name, frames=[frame], onPageEnd=self._page_end))
        self.addPageTemplates(templates)
        self._reset()

    def handle_pageBegin(self):
        self.pageTemplate = self.pageTemplates[0 if (self.page + 1) % 2 == 1 else 1]
        super().handle_pageBegin()

    def _reset(self):
        self.numbering = False
        self.plain = False  # a page with a picture: nothing else on it
        self.opening = 0  # the page where the newest chapter opens (no running head there)
        self.head = ""
        self.numbered_pages: list[int] = []
        self.chapter_pages: list[tuple[str, int]] = []

    def beforeDocument(self):
        self._reset()

    def afterFlowable(self, flowable):
        if isinstance(flowable, _Mark):
            for name, value in flowable.values.items():
                setattr(self, name, value)
        if found := getattr(flowable, "_chapter", None):
            shown, listed = found
            self.chapter_pages.append((shown, self.page))
            self.opening, self.head = self.page, listed
            self.notify("TOCEntry", (0, glyphs.markup(escape(listed), self.sheet["toc"].fontName), self.page))
        elif part := getattr(flowable, "_part", None):
            self.notify("TOCEntry", (1, glyphs.markup(escape(part), self.sheet["toc2"].fontName), self.page))

    def _page_end(self, canvas, doc):
        if not self.numbering or self.plain:
            return
        live, s = self.geometry.live_area(doc.page), self.sheet
        base, size = s.family.rl_name(), min(s.size * 0.86, 10.5)
        canvas.saveState()
        canvas.setFillColor(colors.HexColor("#333333"))
        canvas.setFont(base, size)
        canvas.drawCentredString((live.x + live.width / 2) * PT, live.y * PT + 2, str(doc.page))
        self.numbered_pages.append(doc.page)
        if s.layout.running_heads and doc.page != self.opening:
            text = smart(self.content.title) if doc.page % 2 == 0 else self.head
            font = s.family.rl_name("italic")
            small = size * 0.96
            while text and glyphs.width(text, font, small) > live.width * PT * 0.92:
                text = text[:-2].rstrip() + "…" if not text.endswith("…") else text[:-3].rstrip() + "…"
            canvas.setFont(font, small)
            y = (live.y + live.height) * PT - small
            if doc.page % 2 == 0:
                glyphs.draw(canvas, live.x * PT, y, text)
            else:
                glyphs.draw(canvas, (live.x + live.width) * PT, y, text, "right")
        canvas.restoreState()


def _opener(sheet: Sheet, label: str, title: str, width: float, height: float) -> list:
    layout = sheet.layout
    shown = smart(title)
    para = Paragraph(escape(shown), sheet["chapter"])
    listed = shown
    if layout.opener == "band":
        rows = ([[Paragraph(escape(label), sheet["label"])]] if label else []) + [[para]]
        band = Table(rows, colWidths=[width])
        pad = sheet.size
        band.setStyle(TableStyle([
            ("FONTNAME", (0, 0), (-1, -1), sheet.family.rl_name()), ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor(sheet.tint)),
            ("LEFTPADDING", (0, 0), (-1, -1), pad), ("RIGHTPADDING", (0, 0), (-1, -1), pad), ("TOPPADDING", (0, 0), (-1, -1), 0),
            ("TOPPADDING", (0, 0), (-1, 0), pad * 1.1), ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
            ("LINEBEFORE", (0, 0), (0, -1), 5, colors.HexColor(sheet.accent)), ("BOTTOMPADDING", (0, -1), (-1, -1), pad * 1.05)]))
        band._chapter = (shown, listed)  # type: ignore[attr-defined]
        return [band, Spacer(1, sheet.lead * 1.1)]
    para._chapter = (shown, listed)  # type: ignore[attr-defined]
    out: list = [Spacer(1, height * layout.drop)]
    if label:
        out.append(Paragraph(escape(label.upper() if layout.opener == "center" else label), sheet["label"]))
    out.append(para)
    if layout.opener == "left":
        out.append(HeadBar(sheet.size * 4.5, sheet.accent, after=sheet.lead * 1.2))
    else:
        out.append(HeadBar(sheet.size * 2.6, "#777777", thick=0.8, center=True, after=sheet.lead * 2.0))
    return out


def _table(block: md.Table, sheet: Sheet, width: float) -> Flowable:
    columns = max(1, len(block.header))
    share = []
    for i in range(columns):
        texts = [md.plain(r[i]) for r in [block.header, *block.rows] if i < len(r)]
        longest_word = max((stringWidth(x, sheet.family.rl_name("bold"), sheet.size * 0.9) for t in texts for x in t.split()), default=10)
        share.append((min(max(sum(len(t) for t in texts) / max(len(texts), 1), 6), 46), longest_word + 11))
    total = sum(a for a, _ in share)
    widths = [max(width * a / total, low) for a, low in share]
    if sum(widths) > width:
        widths = [w * width / sum(widths) for w in widths]
    else:
        widths = [w + (width - sum(widths)) / columns for w in widths]
    data = [[Paragraph(mark(c), sheet["head"]) for c in block.header]]
    data += [[Paragraph(mark(c), sheet["cell"]) if md.plain(c).strip() else "" for c in row] for row in block.rows]
    empty = [i for i, row in enumerate(block.rows, 1) if any(not md.plain(c).strip() for c in row)]
    heights = [None] + [None if i not in empty else max(27.0, _cell_height(row, widths, sheet)) for i, row in enumerate(block.rows, 1)]
    table = Table(data, colWidths=widths, rowHeights=heights, repeatRows=1)
    line = colors.HexColor(sheet.rule)
    style = [("FONTNAME", (0, 0), (-1, -1), sheet.family.rl_name()), ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(sheet.tint)),
             ("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEBELOW", (0, 0), (-1, 0), 1.0, colors.HexColor(sheet.accent)),
             ("LINEBELOW", (0, 1), (-1, -1), 0.5, line), ("LEFTPADDING", (0, 0), (-1, -1), 5), ("RIGHTPADDING", (0, 0), (-1, -1), 5),
             ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 5)]
    if empty:
        style += [("INNERGRID", (0, 0), (-1, -1), 0.5, line), ("BOX", (0, 0), (-1, -1), 0.7, line)]
    if len(data) <= 8:  # a short table stays whole; not a KeepTogether, which a heading above it can't hold on to
        style.append(("NOSPLIT", (0, 0), (-1, -1)))
    table.setStyle(TableStyle(style))
    table.spaceBefore, table.spaceAfter = sheet.lead * 0.4, sheet.lead * 0.8
    return table


def _cell_height(row: list, widths: list[float], sheet: Sheet) -> float:
    return max((Paragraph(mark(c), sheet["cell"]).wrap(w - 10, 9999)[1] + 9 for c, w in zip(row, widths) if md.plain(c).strip()), default=0)


def _box(block: rich.Box, sheet: Sheet, width: float) -> Flowable:
    first = f'<font name="{sheet.family.rl_name("bold")}" color="{sheet.accent}">{escape(block.label)}:</font> '
    rows = [[Paragraph((first if i == 0 else "") + mark(p), sheet["box"])] for i, p in enumerate(block.paragraphs)]
    table = Table(rows, colWidths=[width])
    pad = sheet.size * 0.9
    table.setStyle(TableStyle([
        ("FONTNAME", (0, 0), (-1, -1), sheet.family.rl_name()), ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor(sheet.tint)),
        ("LINEBEFORE", (0, 0), (0, -1), 3, colors.HexColor(sheet.accent)), ("LEFTPADDING", (0, 0), (-1, -1), pad),
        ("RIGHTPADDING", (0, 0), (-1, -1), pad), ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ("TOPPADDING", (0, 0), (-1, 0), pad * 0.75), ("BOTTOMPADDING", (0, -1), (-1, -1), pad * 0.85)]))
    table.spaceBefore, table.spaceAfter = sheet.lead * 0.45, sheet.lead * 0.85
    return table


def _item(text: str, marker: str, level: int, sheet: Sheet, *, keep: bool, last: bool) -> Paragraph:
    step = sheet.size * 1.7
    style = ParagraphStyle(f"item{level}", parent=sheet["body"], alignment=TA_LEFT, firstLineIndent=0, leftIndent=step * (level + 1),
                           bulletIndent=step * level + sheet.size * 0.15, spaceAfter=sheet.lead * (0.55 if last else 0.18),
                           keepWithNext=int(keep))
    return Paragraph(text, style, bulletText=marker)


def chapter_flowables(chapter: rich.RichChapter, sheet: Sheet, width: float, *, number: int, first_figure: int = 1) -> list:
    out: list = []
    look = fig.look_for(sheet.family, sheet.size * 0.88, color=sheet.color, accent=sheet.accent, tint=sheet.tint, line=sheet.rule)
    figures, fresh = first_figure, True  # fresh: the next paragraph follows a heading or a break
    blocks = chapter.blocks
    for i, block in enumerate(blocks):
        lines_next = i + 1 < len(blocks) and isinstance(blocks[i + 1], rich.WritingLines)
        if isinstance(block, md.Heading):
            para = Paragraph(mark(block.spans), sheet["h2" if block.level <= 2 else "h3"])
            if sheet.layout.sub_contents and block.level <= 2 and not _ROUTINE_PARTS.match(md.plain(block.spans)):
                para._part = smart(md.plain(block.spans))  # type: ignore[attr-defined]
            out.append(para)
            fresh = True
            continue
        if isinstance(block, md.Paragraph):
            lead_in = not lines_next and i + 1 < len(blocks) and md.plain(block.spans).rstrip().endswith(":") and isinstance(
                blocks[i + 1], (md.ListBlock, rich.RichList, md.Table))
            style = sheet["ask"] if lines_next or lead_in else sheet["first"] if fresh or not sheet.layout.indent else sheet["body"]
            if not lead_in and i + 1 < len(blocks) and isinstance(blocks[i + 1], (rich.FigureBlock, md.Table)) and len(md.plain(block.spans)) < 260:
                style = ParagraphStyle("lead", parent=style, keepWithNext=1)  # "The figure shows ..." stays with its figure
            out.append(Paragraph(mark(block.spans), style))
        elif isinstance(block, md.ListBlock):
            n = len(block.items)
            for j, spans in enumerate(block.items):
                out.append(_item(mark(spans), f"{block.start + j}." if block.ordered else "•", 0, sheet, last=j == n - 1 and not lines_next,
                                 keep=(lines_next and j == n - 1) or (j == 0 and n > 1)))
        elif isinstance(block, rich.RichList):
            n = len(block.items)
            for j, item in enumerate(block.items):
                following = block.items[j + 1] if j + 1 < n else None
                if item.marker == "☐":
                    out.append(Tick(Paragraph(mark(item.spans), ParagraphStyle("tick", parent=sheet["body"], alignment=TA_LEFT, firstLineIndent=0,
                                                                              spaceAfter=0)), item.level * sheet.size * 1.7, sheet.size, sheet.accent))
                    if following is None:
                        out.append(Spacer(1, sheet.lead * 0.4))
                else:
                    keep = (following is not None and following.level > 0) or (following is None and lines_next)
                    ends = following is None or (following.level == 0 and item.level > 0)
                    out.append(_item(mark(item.spans), item.marker, item.level, sheet, keep=keep, last=ends and not lines_next))
        elif isinstance(block, rich.WritingLines):
            out.append(Lines(block.count, sheet.layout.answer_line * PT, sheet.rule))
        elif isinstance(block, rich.FigureBlock):
            label = f"{sheet.layout.figure_word} {number}.{figures}" if sheet.layout.figure_word and not sheet.layout.indent and number else ""
            figures += 1
            out.append(fig.FigureBox(block.figure, look, label))
        elif isinstance(block, rich.Box):
            out.append(_box(block, sheet, width))
        elif isinstance(block, rich.SceneBreak):
            if i + 1 < len(blocks) and not isinstance(blocks[i + 1], md.Heading):
                out.append(Paragraph(sheet.layout.scene_break.replace("  ", "&nbsp;&nbsp;"), sheet["break"]))
            fresh = True
            continue
        elif isinstance(block, md.Quote):
            out += [Paragraph(mark(p), sheet["quote"]) for p in block.paragraphs]
        elif isinstance(block, md.CodeBlock):
            out.append(Paragraph(_code_markup(block.text), sheet["code"]))
        elif isinstance(block, md.Table):
            out.append(_table(block, sheet, width))
        fresh = not isinstance(block, md.Paragraph)
    if chapter.notes:
        out.append(Paragraph("Notes", sheet["h3"]))
        out += [Paragraph(f"{n}. " + mark(spans), sheet["note"]) for n, spans in chapter.notes]
    return out


def _numbered(title: str) -> bool:
    return not re.match(r"^(?:answers?|answer key|solutions|introduction|foreword|preface|prologue|epilogue|afterword|conclusion|"
                        r"glossary|how to use|before you (?:start|begin)|(?:chapter|unit|part)\s+\w+\b)", title.strip(), re.I)


def _front(content: BookContent, sheet: Sheet, height: float) -> list:
    out: list = [Spacer(1, height * 0.24), Paragraph(escape(smart(content.title)), sheet["title"])]
    if content.subtitle:
        out.append(Paragraph(escape(smart(content.subtitle)), sheet["subtitle"]))
    out += [Spacer(1, sheet.lead * 2.5), Paragraph(escape(content.author), sheet["author"]), PageBreak(), Spacer(1, height * 0.55)]
    out += [Paragraph(escape(line), sheet["small"]) for line in content.copyright_lines]
    return out


def _story(content: BookContent, sheet: Sheet, geometry: InteriorGeometry, pad: int) -> tuple[list, list[str]]:
    layout = sheet.layout
    width = geometry.live_area(1).width * PT
    height = (geometry.live_area(1).height - FOOTER_IN - (HEADER_IN if layout.running_heads else 0)) * PT
    notes: list[str] = []
    story = _front(content, sheet, height)
    if layout.contents:
        toc = TableOfContents(dotsMinLevel=0)
        toc.tableStyle = TableStyle([("FONTNAME", (0, 0), (-1, -1), sheet.family.rl_name()), ("VALIGN", (0, 0), (-1, -1), "TOP")]
                                    + [(f"{side}PADDING", (0, 0), (-1, -1), 0) for side in ("LEFT", "RIGHT", "TOP", "BOTTOM")])
        toc.levelStyles = [sheet["toc"], sheet["toc2"]]
        story += [PageBreak(), Paragraph("Contents", sheet["contents"]), toc]
    count = 0
    for index, chapter in enumerate(content.chapters):
        made = rich.parse(chapter)
        notes += made.problems
        if made.images:
            notes.append(f"{made.title}: {len(made.images)} picture link(s) in the text are shown as their description only.")
        story.append(PageBreak())
        if index == 0:
            story.append(_Mark(numbering=True))
        label = ""
        if _numbered(made.title):
            count += 1
            label = f"{layout.chapter_word} {count}" if layout.chapter_word else ""
        story += _opener(sheet, label, made.title, width, height)
        if picture := content.pictures.get(chapter.position):
            story.append(InlinePicture(fit_picture(picture, 1, 1, crop=False, color=sheet.color)))
        story += chapter_flowables(made, sheet, width, number=count if label or layout.chapter_word else index + 1)
    return story, notes


def _picture_story(content: BookContent, sheet: Sheet, geometry: InteriorGeometry, pad: int) -> tuple[list, list[str]]:
    """Title, copyright, a name page, then for every page of the story its picture (left) and its words (right)."""
    live = geometry.live_area(1)
    width, height = live.width * PT, (live.height - FOOTER_IN) * PT
    page = geometry.page_width * PT, geometry.page_height * PT
    notes: list[str] = []
    story = _front(content, sheet, height)
    story += [PageBreak(), Spacer(1, height * 0.3), Paragraph("This book belongs to", ParagraphStyle("own", parent=sheet["author"])),
              Spacer(1, sheet.size * 1.5), Lines(1, sheet.size * 2.4, "#777777")]
    chapters = [rich.parse(rich.verse(c)) for c in content.chapters]
    texts = [[b for b in c.blocks if isinstance(b, (md.Paragraph, md.Quote, md.ListBlock))] for c in chapters]
    size = sheet.size

    def words(blocks: list, at: float) -> list[Paragraph]:
        style = ParagraphStyle("story", parent=sheet["body"], fontSize=at, leading=at * 1.35, alignment=TA_CENTER, firstLineIndent=0,
                               spaceAfter=at * 0.45)
        out = []
        for b in blocks:
            groups = [b.spans] if isinstance(b, md.Paragraph) else b.paragraphs if isinstance(b, md.Quote) else b.items
            out += [even(mark(g), style) for g in groups]
        return out

    def even(text: str, style: ParagraphStyle) -> Paragraph:
        """A line too long for the page is cut into lines of about the same length, with no lonely word at the end."""
        best = Paragraph(text, style)
        lines = best.wrap(width, 9999)[1]
        if lines <= style.leading * 1.01:
            return best
        for step in range(1, 9):
            side = width * 0.04 * step
            tried = Paragraph(text, ParagraphStyle("even", parent=style, leftIndent=side, rightIndent=side))
            if tried.wrap(width, 9999)[1] > lines:
                break
            best = tried
        return best

    def tall(paras: list[Paragraph]) -> float:
        return sum(p.wrap(width, 9999)[1] + p.style.spaceAfter for p in paras)
    while size > 12 and any(tall(words(t, size)) > height * 0.9 for t in texts):
        size -= 1
    first = True
    for chapter, made, blocks in zip(content.chapters, chapters, texts):
        notes += made.problems
        paras = words(blocks, size)
        if not paras:
            paras = [Paragraph("&nbsp;", sheet["body"])]
        opening = " ".join(smart(md.plain(b.spans if isinstance(b, md.Paragraph) else (b.paragraphs if isinstance(b, md.Quote) else b.items)[0]))
                           for b in blocks[:1])
        paras[0]._chapter = (" ".join(opening.split()[:4]), smart(made.title))  # type: ignore[attr-defined]
        story.append(PageBreak())
        if first:
            story.append(_Mark(numbering=True))
            first = False
        if picture := content.pictures.get(chapter.position):
            box = (geometry.page_width, geometry.page_height) if geometry.bleed else (live.width, live.height - FOOTER_IN)
            story += [_Mark(plain=True), PagePicture(fit_picture(picture, *box, crop=True, color=sheet.color), page, geometry.bleed), PageBreak()]
        story.append(_Mark(plain=False))
        story += [Spacer(1, max(1.0, (height - tall(paras)) * 0.42)), *paras]
    return story, notes


def _build_once(path: Path, content: BookContent, geometry: InteriorGeometry, sheet: Sheet, pad: int) -> InteriorResult:
    doc = _Doc(path, geometry, sheet, content)
    make = _picture_story if sheet.layout.picture_book else _story
    story, notes = make(content, sheet, geometry, pad)
    if pad:
        height = (geometry.live_area(1).height - FOOTER_IN - (HEADER_IN if sheet.layout.running_heads else 0)) * PT
        story += end_pages(pad, _Mark(numbering=False), Paragraph("Notes", sheet["contents"]), height - sheet["contents"].leading * 2)
    doc.multiBuild(story, maxPasses=6)
    from pypdf import PdfReader

    return InteriorResult(path, geometry, len(PdfReader(str(path)).pages), list(doc.numbered_pages), list(doc.chapter_pages), pad, notes=notes)


def render_pages(path: Path, content: BookContent, spec: KdpSpec, layout: Layout, *, trim: TrimSize, paper: PaperType, bleed: bool,
                 family: FontFamily, font_size: float, line_spacing: float, inside_min: float, outside: float, top: float, bottom: float,
                 pad_to_minimum: bool = False) -> InteriorResult:
    """Lay the book out in one of the new designs, with the gutter KDP needs for its final number of pages."""
    if not content.chapters:
        raise ValueError("The book has no chapters.")
    sheet = make_sheet(layout, family, font_size, line_spacing, color=paper in COLOR_PAPER, title=content.title)
    limits = spec.paper[paper]
    guess, pad = limits.min_pages, 0
    for _ in range(6):
        margins = effective_margins(spec, guess, bleed, inside_min=inside_min, outside=outside, top=top, bottom=bottom)
        geometry = interior_geometry(spec, trim, bleed, margins)
        result = _build_once(path, content, geometry, sheet, pad)
        need = required_gutter(spec, result.page_count)
        if need > margins.inside + 1e-9:
            guess = result.page_count
            continue
        short = max(limits.min_pages - result.page_count, 0)
        if pad_to_minimum and pad == 0 and short:
            pad = short
            continue
        result.gutter_required = need
        if result.padded_pages:
            result.notes.append(padding_note(result.padded_pages, limits.min_pages))
        return result
    raise RuntimeError("The interior layout did not settle on a page count; try other margins or font size.")
