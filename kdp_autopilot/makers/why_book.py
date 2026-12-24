"""Why books: full-color question-and-answer pages for children, laid out by the app.

Each page answers one question ("Why are flamingos pink?"). The owner makes its picture with an AI picture tool
(ChatGPT, Gemini or another they may use) from a prompt the app writes, and uploads it. The app sets every word
itself, so the text prints sharp and spelled as written: the question in a colored band, the picture, "The
answer", a quick fact and a myth to bust. Text inside an AI picture often comes out misspelled and blurry in
print; here pictures carry no words at all.

The questions, answers, facts to check and picture ideas come from a plan: Claude's answer pasted in, or
OpenRouter. Nothing is published or uploaded anywhere by this module.

Coordinates are points (1/72 inch) from the top-left corner of a page's live area, y pointing down, so the same
page makes the print PDF (ReportLab) and the preview on screen (Pillow).
"""

from __future__ import annotations

import io
import math
import re
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from reportlab.lib.utils import ImageReader, simpleSplit
from reportlab.pdfgen.canvas import Canvas

from kdp_autopilot.ai.base import GenerationRequest
from kdp_autopilot.coloring.book import BAND_COLORS, PALETTES, InteriorResult, margins_for
from kdp_autopilot.domain.enums import PaperType
from kdp_autopilot.factory import prompts
from kdp_autopilot.factory.parsing import ParseError, describe_validation_error, extract_json
from kdp_autopilot.production.fonts import FontFamily, register_reportlab
from kdp_autopilot.production.kdp_specs import POINTS_PER_INCH, KdpSpec, TrimSize

PT = POINTS_PER_INCH
ENGINE_VERSION = 1
FRONT_PAGES = 2  # title page, copyright page (then the contents)
PICTURE_RATIO = 1.5  # pictures are landscape, 3:2 (ChatGPT's 1536 x 1024)
PICTURE_MAX_WIDTH_IN = 6.0  # a 1536-pixel picture is 256 dpi at this width
SHARP_DPI = 250  # at or above: prints sharp
SOFT_DPI = 150  # below: prints blurry
MAX_CROP = 0.2  # more of the picture than this cut off by the frame: say so
MAX_PAGES = 120
PLAN_BATCH = 35  # questions asked for at a time (long JSON answers get cut off)


# ------------------------------------------------------------------------------------------ ages

@dataclass(frozen=True)
class Ages:
    key: str
    label: str
    reading_age: tuple[int, int]
    answer_words: tuple[int, int]
    fact_words: int
    myth_words: int
    truth_words: int
    question_chars: int
    answer_size: float
    box_size: float
    question_size: float


AGES: dict[str, Ages] = {
    "young": Ages("young", "Ages 4-7", (4, 7), (30, 55), 18, 12, 18, 45, 17.0, 13.0, 30.0),
    "older": Ages("older", "Ages 8-12", (8, 12), (55, 95), 26, 16, 26, 55, 14.0, 11.5, 27.0),
}


def get_ages(key: str | None) -> Ages:
    return AGES.get(key or "older", AGES["older"])


# ------------------------------------------------------------------------------------------ pages

@dataclass(frozen=True)
class Picture:
    """An uploaded picture, kept as a JPEG named after its SHA-256 in the book's picture folder."""

    name: str
    sha256: str
    width: int
    height: int


@dataclass(frozen=True)
class WhyPage:
    topic: str
    question: str
    answer: str
    fact: str
    myth: str
    truth: str
    picture_idea: str
    facts: tuple[str, ...] = ()
    checked: bool = False  # the owner checked this page's facts
    picture: Picture | None = None
    seed: int = 0  # only so the shared page list has a number for every page

    def text(self) -> str:
        """Every word printed on the page, for the text checks."""
        return "\n".join(x for x in (self.topic, self.question, self.answer, self.fact, self.myth, self.truth) if x)


def page_to_dict(page: WhyPage) -> dict:
    out = {"style": "question", "seed": page.seed, "theme": page.topic or None, "topic": page.topic,
           "question": page.question, "answer": page.answer, "fact": page.fact, "myth": page.myth,
           "truth": page.truth, "picture_idea": page.picture_idea, "facts": list(page.facts),
           "checked": page.checked}
    if page.picture is not None:
        out["picture"] = {"name": page.picture.name, "sha256": page.picture.sha256, "width": page.picture.width,
                          "height": page.picture.height}
    return out


def page_from_dict(data: dict) -> WhyPage:
    picture = data.get("picture")
    return WhyPage(
        topic=str(data.get("topic") or ""), question=str(data.get("question") or ""),
        answer=str(data.get("answer") or ""), fact=str(data.get("fact") or ""), myth=str(data.get("myth") or ""),
        truth=str(data.get("truth") or ""), picture_idea=str(data.get("picture_idea") or ""),
        facts=tuple(str(f) for f in data.get("facts") or ()), checked=bool(data.get("checked")),
        picture=None if not picture else Picture(str(picture["name"]), str(picture["sha256"]),
                                                 int(picture["width"]), int(picture["height"])),
        seed=int(data.get("seed") or 0))


# ------------------------------------------------------------------------------------------ the plan

def _clean(value: str) -> str:
    return " ".join(str(value or "").split())


class PlanPage(BaseModel):
    model_config = ConfigDict(extra="ignore")

    topic: str = Field(default="", max_length=40)
    question: str = Field(min_length=5, max_length=120)
    answer: str = Field(min_length=10, max_length=1200)
    quick_fact: str = Field(default="", max_length=400)
    myth: str = Field(default="", max_length=300)
    truth: str = Field(default="", max_length=400)
    picture: str = Field(default="", max_length=600)
    facts_to_check: list[str] = Field(default_factory=list, max_length=6)

    @field_validator("topic", "question", "answer", "quick_fact", "myth", "truth", "picture", mode="before")
    @classmethod
    def _text(cls, value):
        return _clean(value)

    @field_validator("facts_to_check", mode="before")
    @classmethod
    def _facts(cls, value):
        if isinstance(value, str):
            value = [value]
        return [f for f in (_clean(v)[:300] for v in value or []) if f]


class Plan(BaseModel):
    model_config = ConfigDict(extra="ignore")

    title: str = Field(default="", max_length=200)
    subtitle: str = Field(default="", max_length=250)
    back_text: str = Field(default="", max_length=1500)
    picture_style: str = Field(default="", max_length=300)
    pages: list[PlanPage] = Field(min_length=1, max_length=MAX_PAGES)

    @field_validator("title", "subtitle", "back_text", "picture_style", mode="before")
    @classmethod
    def _text(cls, value):
        return _clean(value)


def parse_plan(text: str, *, need_title: bool = True) -> Plan:
    """Read Claude's (or OpenRouter's) answer. Raises ParseError with a plain reason."""
    bare = re.sub(r"^\s*```(?:json)?\s*|\s*```\s*$", "", text or "")
    if bare.lstrip().startswith("["):  # just the list of pages
        text = '{"pages": ' + bare.strip() + "}"
    data = extract_json(text)
    if isinstance(data, list):  # just the pages
        data = {"pages": data}
    if not isinstance(data, dict):
        raise ParseError("The answer's JSON must be an object with a list of pages.")
    try:
        plan = Plan.model_validate(data)
    except ValidationError as exc:
        raise ParseError(f"The answer does not match the format asked for: {describe_validation_error(exc)}") \
            from None
    if need_title and not plan.title:
        raise ParseError("The answer has no title. Ask again, or paste the whole answer.")
    return plan


def plan_pages(plan: Plan) -> list[WhyPage]:
    return [WhyPage(topic=p.topic, question=_question(p.question), answer=p.answer, fact=p.quick_fact,
                    myth=p.myth, truth=p.truth, picture_idea=p.picture, facts=tuple(p.facts_to_check))
            for p in plan.pages]


def _question(text: str) -> str:
    text = _clean(text)
    return text if text.endswith("?") else text.rstrip(".!") + "?"


def words(text: str) -> int:
    return len(re.findall(r"[A-Za-z0-9']+", text or ""))


def length_notes(page: WhyPage, ages: Ages) -> list[str]:
    """What is longer than the page is made for (the layout may still fit it, smaller)."""
    notes = []
    if len(page.question) > ages.question_chars:
        notes.append(f"the question has {len(page.question)} characters (aim for {ages.question_chars} or fewer)")
    if words(page.answer) > ages.answer_words[1]:
        notes.append(f"the answer has {words(page.answer)} words (aim for {ages.answer_words[1]} or fewer)")
    if words(page.fact) > ages.fact_words:
        notes.append(f"the quick fact has {words(page.fact)} words (aim for {ages.fact_words} or fewer)")
    if words(page.myth) > ages.myth_words or words(page.truth) > ages.truth_words:
        notes.append("the myth or the truth is long")
    return notes


_CHECK_WORDS = re.compile(r"\d|%|\b(?:biggest|largest|smallest|fastest|slowest|oldest|tallest|heaviest|hottest|"
                          r"coldest|deepest|longest|most|least|only|always|never|every|all)\b", re.I)


def sentences_to_check(page: WhyPage) -> list[str]:
    """Sentences with numbers or 'biggest', 'only', 'always'...: the ones most often wrong."""
    out = []
    for part in (page.answer, page.fact, page.truth):
        for sentence in re.split(r"(?<=[.!?])\s+", part or ""):
            if sentence and _CHECK_WORDS.search(sentence) and sentence not in out:
                out.append(sentence)
    return out[:6]


# ------------------------------------------------------------------------------------------ prompts

def _limits(ages: Ages) -> str:
    lo, hi = ages.answer_words
    return (f"- question: a real question children ask, at most {ages.question_chars} characters, ending with ?\n"
            f"- answer: {lo} to {hi} words, warm, simple and correct, for {ages.label.lower()}\n"
            f"- quick_fact: one surprising, true fact, at most {ages.fact_words} words\n"
            f"- myth: a common wrong idea about it, at most {ages.myth_words} words\n"
            f"- truth: what is really true instead, at most {ages.truth_words} words\n"
            "- picture: what the picture should show, in one or two sentences, with no words, letters or numbers "
            "in it\n"
            "- facts_to_check: the 1 to 3 facts on the page an adult should check in a reliable source\n"
            "- topic: one or two words (Animals, Space, Human body, Weather, Oceans, Plants...)")


def plan_request(subject: str, ages: Ages, count: int, *, title_idea: str = "",
                 avoid_titles: list[str] | None = None) -> GenerationRequest:
    avoid = ""
    if avoid_titles:
        avoid = ("\nBooks to stay clearly different from (do not reuse or lightly change their titles):\n"
                 + "\n".join(f"- {t}" for t in avoid_titles[:30]) + "\n")
    idea = f"\nThe author's title idea (improve it if you can): {_clean(title_idea)}\n" if title_idea else ""
    prompt = f"""Plan a full-color children's "Why" book: big questions curious children ask, one question per page,
each answered in plain words with a picture.

Subject: {_clean(subject) or "the world around us"}
Readers: {ages.label.lower()}
Number of questions: {count}
{idea}{avoid}
For every page give:
{_limits(ages)}

Questions must all be different, original and interesting. Every fact must be true and widely accepted; leave out
anything uncertain. No brand names, characters from films or games, or real people's names.

Also give the book a short, original "title", a "subtitle" that says what is inside and for which ages, a
"back_text" of 50 to 80 words for the back cover, and one "picture_style" line that every picture follows (for
example: bright, friendly cartoon illustration with bold outlines and soft shading).

Reply with one JSON object only, in this shape:
{{"title": "...", "subtitle": "...", "back_text": "...", "picture_style": "...",
 "pages": [{{"topic": "...", "question": "...", "answer": "...", "quick_fact": "...", "myth": "...",
            "truth": "...", "picture": "...", "facts_to_check": ["..."]}}]}}"""
    return GenerationRequest("WHY_PLAN", prompts.SYSTEM_RULES, prompt, max_output_tokens=16000)


def more_request(title: str, subject: str, ages: Ages, count: int, existing: list[str]) -> GenerationRequest:
    have = "\n".join(f"- {q}" for q in existing[-120:])
    prompt = f"""Add {count} more pages to the children's "Why" book "{_clean(title)}" ({ages.label.lower()}).
Subject: {_clean(subject) or "the world around us"}

These questions are already in the book; ask different ones:
{have}

For every new page give:
{_limits(ages)}

Every fact must be true and widely accepted; leave out anything uncertain. No brand names, characters from films or
games, or real people's names.

Reply with one JSON object only, in this shape:
{{"pages": [{{"topic": "...", "question": "...", "answer": "...", "quick_fact": "...", "myth": "...",
            "truth": "...", "picture": "...", "facts_to_check": ["..."]}}]}}"""
    return GenerationRequest("WHY_MORE", prompts.SYSTEM_RULES, prompt, max_output_tokens=16000)


DEFAULT_STYLE = "bright, friendly cartoon illustration with bold outlines, soft shading and a simple background"


def picture_prompt(page: WhyPage, style: str, ages: Ages) -> str:
    """What the owner pastes into ChatGPT, Gemini or another picture tool for one page."""
    style = _clean(style) or DEFAULT_STYLE
    idea = _clean(page.picture_idea) or f"a picture that helps children understand: {page.question}"
    return (f"Make a picture for a children's book page ({ages.label.lower()}). {idea} Style: {style}. "
            "Landscape, 3:2 shape (1536 x 1024 pixels or larger). Do not put any words, letters, numbers, labels "
            "or speech bubbles in the picture. No logos, brand characters or real people.")


# ------------------------------------------------------------------------------------------ colors

def _rgb(colour: str) -> tuple[int, int, int]:
    return tuple(int(colour[i:i + 2], 16) for i in (1, 3, 5))  # type: ignore[return-value]


def _hex(rgb: tuple[float, float, float]) -> str:
    return "#" + "".join(f"{max(0, min(255, int(round(c)))):02x}" for c in rgb)


def tint(colour: str, amount: float) -> str:
    """``colour`` mixed with white (``amount`` 0 keeps it, 1 is white)."""
    return _hex(tuple(c + (255 - c) * amount for c in _rgb(colour)))


def shade(colour: str, amount: float) -> str:
    return _hex(tuple(c * (1 - amount) for c in _rgb(colour)))


def _luminance(colour: str) -> float:
    def lin(c: int) -> float:
        s = c / 255
        return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4
    r, g, b = _rgb(colour)
    return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)


def text_on(colour: str) -> str:
    """White or near-black, whichever reads better on ``colour``."""
    white = 1.05 / (_luminance(colour) + 0.05)
    dark = (_luminance(colour) + 0.05) / (_luminance("#1d1d1f") + 0.05)
    return "#ffffff" if white >= dark else "#1d1d1f"


def header_color(palette: str, topic_index: int) -> str:
    colours = PALETTES.get(palette, PALETTES["bright"])[1]
    colour = colours[topic_index % len(colours)]
    # Light palette colors are darkened enough for a band with white or dark text to look strong.
    return shade(colour, 0.12) if _luminance(colour) > 0.6 else colour


INK = "#1d1d1f"


# ------------------------------------------------------------------------------------------ drawing

@dataclass(frozen=True)
class Box:
    x: float
    y: float
    w: float
    h: float
    fill: str | None
    stroke: str | None = None
    width: float = 0.0
    radius: float = 0.0


@dataclass(frozen=True)
class Words:
    x: float
    y: float  # baseline
    text: str
    size: float
    style: str = "regular"  # regular / bold / italic
    color: str = INK
    align: str = "left"


@dataclass(frozen=True)
class Frame:
    """Where a picture goes. ``crop`` is the part of the picture (left, top, right, bottom in its pixels) shown."""

    x: float
    y: float
    w: float
    h: float
    radius: float
    crop: tuple[int, int, int, int] | None = None


@dataclass(frozen=True)
class Badge:
    x: float  # centre
    y: float
    r: float
    fill: str
    mark: str
    color: str = "#ffffff"


Op = Box | Words | Frame | Badge


@dataclass
class PageLayout:
    ops: list[Op] = field(default_factory=list)
    overflow: list[str] = field(default_factory=list)  # what did not fit, in plain words
    picture_dpi: float | None = None
    picture_cut: float = 0.0  # share of the picture the frame cuts off


def _font(family: FontFamily, style: str) -> str:
    return family.rl_name(style if style in ("bold", "italic") else "regular")


def _fit(text: str, family: FontFamily, style: str, width: float, height: float, size: float, minimum: float,
         leading: float = 1.32) -> tuple[list[str], float, bool]:
    """The biggest size, from ``size`` down to ``minimum``, at which ``text`` wraps into ``width`` x ``height``.
    Returns (lines, size, fits)."""
    register_reportlab(family)
    font = _font(family, style)
    while True:
        lines = simpleSplit(text, font, size, width)
        if len(lines) * size * leading <= height + 0.01 or size <= minimum:
            return lines, size, len(lines) * size * leading <= height + 0.01
        size = max(minimum, size - 0.5)


def _text_block(ops: list[Op], lines: list[str], x: float, top: float, size: float, style: str, color: str,
                leading: float = 1.32, align: str = "left", width: float = 0.0) -> float:
    y = top + size * 0.95
    ax = {"left": x, "center": x + width / 2, "right": x + width}[align]
    for line in lines:
        ops.append(Words(ax, y, line, size, style, color, align))
        y += size * leading
    return y - size * 0.95


def crop_box(width: int, height: int, ratio: float) -> tuple[int, int, int, int]:
    """The centred part of a ``width`` x ``height`` picture with the frame's shape (width / height = ratio)."""
    if width / height > ratio:
        w = int(round(height * ratio))
        x = (width - w) // 2
        return x, 0, x + w, height
    h = int(round(width / ratio))
    y = (height - h) // 2
    return 0, y, width, y + h


def layout_page(page: WhyPage, w: float, h: float, *, ages: Ages, color: str, family: FontFamily,
                page_no: int | None = None) -> PageLayout:
    """One question page inside a live area ``w`` x ``h`` points."""
    out = PageLayout()
    ops = out.ops
    unit = h / 100
    gap = max(8.0, unit * 1.4)
    pad = max(9.0, w * 0.03)
    radius = 12.0
    ink = text_on(color)

    # --- the question, in a colored band with a "?" badge and the topic above it
    badge_r = 17.0
    q_width = w - 2 * pad - 2 * badge_r - 10
    lines, q_size, q_fits = _fit(page.question, family, "bold", q_width, ages.question_size * 2.5,
                                 ages.question_size, 16.0, leading=1.12)
    if len(lines) > 2:
        lines, q_size, q_fits = _fit(page.question, family, "bold", q_width, 16.0 * 2 * 1.12, 16.0, 16.0, 1.12)
    topic_size = 9.5
    band_h = pad * 2 + (topic_size * 1.6 if page.topic else 0) + len(lines) * q_size * 1.12
    ops.append(Box(0, 0, w, band_h, color, radius=radius))
    y = pad
    if page.topic:
        ops.append(Words(pad, y + topic_size, page.topic.upper(), topic_size, "bold", ink))
        y += topic_size * 1.6
    _text_block(ops, lines, pad, y, q_size, "bold", ink, leading=1.12)
    ops.append(Badge(w - pad - badge_r, band_h / 2, badge_r, tint(color, 0.85) if ink == "#ffffff" else INK,
                     "?", color if ink == "#ffffff" else "#ffffff"))
    if not q_fits:
        out.overflow.append("the question is too long for its band")

    # --- the bottom row: quick fact, and myth or truth
    number_h = 14.0 if page_no is not None else 0.0
    row_h = max(unit * 17.5, 104.0)
    row_top = h - number_h - row_h
    has_myth = bool(page.myth and page.truth)
    box_w = (w - gap) / 2 if has_myth else w
    fact_fill, fact_edge = tint(color, 0.88), tint(color, 0.45)
    ops.append(Box(0, row_top, box_w, row_h, fact_fill, fact_edge, 1.2, radius))
    ops.append(Badge(pad + 10, row_top + pad + 9, 10, color, "!", ink))
    ops.append(Words(pad + 26, row_top + pad + 13, "Quick fact", ages.box_size + 1, "bold", shade(color, 0.35)))
    inner_top = row_top + pad + 28
    lines, size, fits = _fit(page.fact or "-", family, "regular", box_w - 2 * pad, row_h - (inner_top - row_top)
                             - pad * 0.6, ages.box_size, 8.5)
    _text_block(ops, lines, pad, inner_top, size, "regular", INK)
    if not fits:
        out.overflow.append("the quick fact is too long for its box")
    if has_myth:
        x0 = box_w + gap
        myth_fill, myth_edge = tint("#5a6c7d", 0.9), tint("#5a6c7d", 0.5)
        ops.append(Box(x0, row_top, box_w, row_h, myth_fill, myth_edge, 1.2, radius))
        ops.append(Badge(x0 + pad + 10, row_top + pad + 9, 10, "#5a6c7d", "?"))
        ops.append(Words(x0 + pad + 26, row_top + pad + 13, "Myth or truth?", ages.box_size + 1, "bold",
                         "#3d4a56"))
        fits = _myth_truth(ops, page, family, x0 + pad, inner_top, box_w - 2 * pad,
                           row_h - (inner_top - row_top) - pad * 0.6, ages.box_size)
        if not fits:
            out.overflow.append("the myth and truth are too long for their box")

    # --- the picture, then the answer in the space left
    frame_top = band_h + gap
    frame_w = min(w, PICTURE_MAX_WIDTH_IN * PT)
    frame_h = frame_w / PICTURE_RATIO
    answer_min = max(unit * 16, 96.0)
    room = row_top - gap - frame_top - gap - answer_min
    if frame_h > room:
        frame_h = max(room, unit * 24)
        frame_w = min(w, frame_h * PICTURE_RATIO)
    frame_x = (w - frame_w) / 2
    crop = None
    if page.picture is not None:
        crop = crop_box(page.picture.width, page.picture.height, frame_w / frame_h)
        kept = (crop[2] - crop[0]) * (crop[3] - crop[1]) / (page.picture.width * page.picture.height)
        out.picture_cut = round(1 - kept, 3)
        out.picture_dpi = (crop[2] - crop[0]) / (frame_w / PT)
    ops.append(Frame(frame_x, frame_top, frame_w, frame_h, radius, crop))

    answer_top = frame_top + frame_h + gap
    answer_h = row_top - gap - answer_top
    ops.append(Box(0, answer_top, w, answer_h, "#ffffff", tint(color, 0.55), 1.4, radius))
    ops.append(Words(pad, answer_top + pad + ages.answer_size, "The answer", ages.answer_size + 2, "bold",
                     shade(color, 0.3)))
    text_top = answer_top + pad + ages.answer_size * 1.75
    lines, size, fits = _fit(page.answer, family, "regular", w - 2 * pad, answer_top + answer_h - pad * 0.7
                             - text_top, ages.answer_size, 10.0, leading=1.34)
    _text_block(ops, lines, pad, text_top, size, "regular", INK, leading=1.34)
    if not fits:
        out.overflow.append("the answer is too long for its box")
    if page_no is not None:
        ops.append(Words(w / 2, h - 2, str(page_no), 9, "regular", "#6b6b70", "center"))
    return out


def _wrap_after(label: str, text: str, family: FontFamily, size: float, width: float) -> tuple[float, list[str]]:
    """Lines of ``text`` with a bold ``label`` in front of the first one. Returns (label width, lines)."""
    from reportlab.pdfbase.pdfmetrics import stringWidth

    register_reportlab(family)
    regular = _font(family, "regular")
    lead = stringWidth(label + " ", _font(family, "bold"), size)
    lines: list[str] = []
    current, room = "", width - lead
    for word in text.split():
        trial = f"{current} {word}".strip()
        if not current or stringWidth(trial, regular, size) <= room:
            current = trial
        else:
            lines.append(current)
            current, room = word, width
    if current:
        lines.append(current)
    return lead, lines


def _myth_truth(ops: list[Op], page: WhyPage, family: FontFamily, x: float, top: float, width: float,
                height: float, size: float, leading: float = 1.32) -> bool:
    """"Myth:" and "Truth:" as two short paragraphs with bold labels, as big as fits. Returns whether it fit."""
    parts = (("Myth:", page.myth), ("Truth:", page.truth))
    while True:
        wrapped = [(label, *_wrap_after(label, text, family, size, width)) for label, text in parts]
        needed = sum(len(lines) for _, _, lines in wrapped) * size * leading + size * 0.4
        if needed <= height + 0.01 or size <= 8.5:
            break
        size = max(8.5, size - 0.5)
    y = top + size * 0.95
    for n, (label, lead, lines) in enumerate(wrapped):
        if n:
            y += size * 0.4
        ops.append(Words(x, y, label, size, "bold", "#3d4a56"))
        for i, line in enumerate(lines):
            ops.append(Words(x + (lead if i == 0 else 0), y, line, size, "regular", INK))
            y += size * leading
    return needed <= height + 0.01


def your_turn_layout(w: float, h: float, *, color: str, family: FontFamily, page_no: int | None = None) -> PageLayout:
    """A page for the reader's own question, used where pages are needed to reach KDP's minimum."""
    out = PageLayout()
    ops = out.ops
    pad, radius = max(9.0, w * 0.03), 12.0
    ink = text_on(color)
    ops.append(Box(0, 0, w, 74, color, radius=radius))
    ops.append(Words(pad, 46, "Your turn!", 28, "bold", ink))
    y = 104
    for label in ("My big question is:", "I think the answer is:"):
        ops.append(Words(0, y, label, 15, "bold", shade(color, 0.3)))
        y += 30
        for _ in range(3):
            ops.append(Box(0, y, w, 1.2, "#9a9aa0"))
            y += 30
        y += 10
    ops.append(Words(0, y, "Draw your answer:", 15, "bold", shade(color, 0.3)))
    y += 12
    bottom = h - (16 if page_no is not None else 0)
    ops.append(Box(0, y, w, bottom - y, None, tint(color, 0.4), 1.6, radius))
    if page_no is not None:
        ops.append(Words(w / 2, h - 2, str(page_no), 9, "regular", "#6b6b70", "center"))
    return out


# ------------------------------------------------------------------------------------------ renderers

def _prepared_picture(data: bytes, crop: tuple[int, int, int, int], frame_w_pt: float, *, max_dpi: float = 300,
                      ) -> Image.Image:
    with Image.open(io.BytesIO(data)) as image:
        image.load()
        picture = image.convert("RGB").crop(crop)
    limit = int(math.ceil(frame_w_pt / PT * max_dpi))
    if picture.width > limit:  # no point in more pixels than print can use
        picture = picture.resize((limit, int(round(picture.height * limit / picture.width))), Image.LANCZOS)
    return picture


def draw_pdf(c: Canvas, ops: list[Op], left: float, top: float, page_height: float, family: FontFamily,
             picture: bytes | None) -> None:
    register_reportlab(family)

    def py(y: float) -> float:
        return page_height - (top + y)

    for op in ops:
        if isinstance(op, Box):
            c.saveState()
            if op.fill:
                c.setFillColorRGB(*(v / 255 for v in _rgb(op.fill)))
            if op.stroke:
                c.setStrokeColorRGB(*(v / 255 for v in _rgb(op.stroke)))
                c.setLineWidth(op.width)
            x, y = left + op.x, py(op.y + op.h)
            if op.radius:
                c.roundRect(x, y, op.w, op.h, op.radius, stroke=1 if op.stroke else 0, fill=1 if op.fill else 0)
            else:
                c.rect(x, y, op.w, op.h, stroke=1 if op.stroke else 0, fill=1 if op.fill else 0)
            c.restoreState()
        elif isinstance(op, Words):
            c.setFillColorRGB(*(v / 255 for v in _rgb(op.color)))
            c.setFont(_font(family, op.style), op.size)
            x, y = left + op.x, py(op.y)
            {"center": c.drawCentredString, "right": c.drawRightString}.get(op.align, c.drawString)(x, y, op.text)
        elif isinstance(op, Badge):
            c.saveState()
            c.setFillColorRGB(*(v / 255 for v in _rgb(op.fill)))
            c.circle(left + op.x, py(op.y), op.r, stroke=0, fill=1)
            c.setFillColorRGB(*(v / 255 for v in _rgb(op.color)))
            size = op.r * 1.3
            c.setFont(_font(family, "bold"), size)
            c.drawCentredString(left + op.x, py(op.y) - size * 0.36, op.mark)
            c.restoreState()
        elif isinstance(op, Frame):
            x, y = left + op.x, py(op.y + op.h)
            c.saveState()
            path = c.beginPath()
            path.roundRect(x, y, op.w, op.h, op.radius)
            c.clipPath(path, stroke=0, fill=0)
            if picture is not None and op.crop is not None:
                prepared = _prepared_picture(picture, op.crop, op.w)
                buf = io.BytesIO()
                prepared.save(buf, format="JPEG", quality=90, subsampling=0)
                buf.seek(0)
                c.drawImage(ImageReader(buf), x, y, width=op.w, height=op.h)
            else:
                c.setFillColorRGB(0.93, 0.93, 0.95)
                c.rect(x, y, op.w, op.h, stroke=0, fill=1)
            c.restoreState()


def _pil_font(family: FontFamily, style: str, size_px: float) -> ImageFont.FreeTypeFont:
    path = {"bold": family.bold, "italic": family.italic}.get(style, family.regular)
    return ImageFont.truetype(str(path), max(int(round(size_px)), 4))


def render_png(ops: list[Op], w: float, h: float, family: FontFamily, picture: bytes | None, width_px: int = 420,
               supersample: int = 2) -> Image.Image:
    """A picture of the page (its live area) for the screen."""
    scale = width_px / w * supersample
    size = (max(int(round(w * scale)), 1), max(int(round(h * scale)), 1))
    image = Image.new("RGB", size, "white")
    draw = ImageDraw.Draw(image)

    def s(v: float) -> float:
        return v * scale

    for op in ops:
        if isinstance(op, Box):
            box = [s(op.x), s(op.y), s(op.x + op.w), s(op.y + op.h)]
            draw.rounded_rectangle(box, radius=s(op.radius), fill=op.fill,
                                   outline=op.stroke, width=max(int(round(s(op.width))), 1) if op.stroke else 0)
        elif isinstance(op, Words):
            anchor = {"left": "ls", "center": "ms", "right": "rs"}[op.align]
            draw.text((s(op.x), s(op.y)), op.text, fill=op.color, font=_pil_font(family, op.style, s(op.size)),
                      anchor=anchor)
        elif isinstance(op, Badge):
            r = s(op.r)
            draw.ellipse([s(op.x) - r, s(op.y) - r, s(op.x) + r, s(op.y) + r], fill=op.fill)
            draw.text((s(op.x), s(op.y)), op.mark, fill=op.color, font=_pil_font(family, "bold", r * 1.3),
                      anchor="mm")
        elif isinstance(op, Frame):
            box = (int(s(op.x)), int(s(op.y)), int(s(op.x + op.w)), int(s(op.y + op.h)))
            fw, fh = max(box[2] - box[0], 1), max(box[3] - box[1], 1)
            if picture is not None and op.crop is not None:
                with Image.open(io.BytesIO(picture)) as source:
                    source.load()
                    tile = ImageOps.fit(source.convert("RGB").crop(op.crop), (fw, fh), Image.LANCZOS)
            else:
                tile = Image.new("RGB", (fw, fh), "#ededf2")
                tdraw = ImageDraw.Draw(tile)
                tdraw.text((fw / 2, fh / 2), "Picture goes here", fill="#8a8a90",
                           font=_pil_font(family, "bold", s(14)), anchor="mm")
            mask = Image.new("L", (fw, fh), 0)
            ImageDraw.Draw(mask).rounded_rectangle([0, 0, fw - 1, fh - 1], radius=s(op.radius), fill=255)
            image.paste(tile, box[:2], mask)
    if supersample > 1:
        image = image.resize((max(size[0] // supersample, 1), max(size[1] // supersample, 1)), Image.LANCZOS)
    return image


# ------------------------------------------------------------------------------------------ the book

@dataclass(frozen=True)
class WhyContent:
    title: str
    subtitle: str | None
    author: str
    ages: str
    palette: str
    pages: tuple[WhyPage, ...]
    copyright_lines: tuple[str, ...]


def topic_colors(pages: tuple[WhyPage, ...] | list[WhyPage], palette: str) -> list[str]:
    """One band color per page: the same color for the same topic, in the order topics first appear."""
    order: list[str] = []
    out = []
    for page in pages:
        key = (page.topic or "").strip().lower()
        if key not in order:
            order.append(key)
        out.append(header_color(palette, order.index(key)))
    return out


def contents_lines(pages: tuple[WhyPage, ...], first_page: int) -> list[tuple[str, str, int | None]]:
    """(kind, text, page) rows of the contents: "topic" rows and "question" rows with their page number."""
    rows: list[tuple[str, str, int | None]] = []
    topic = None
    for i, page in enumerate(pages):
        if (page.topic or "") != topic:
            topic = page.topic or ""
            if topic:
                rows.append(("topic", topic, None))
        rows.append(("question", page.question, first_page + i))
    return rows


CONTENTS_SIZE = 11.0
CONTENTS_LEADING = 1.5


def contents_page_count(pages: tuple[WhyPage, ...], live_h: float) -> int:
    per_page = max(int((live_h - 60) // (CONTENTS_SIZE * CONTENTS_LEADING)), 10)
    rows = len(contents_lines(pages, 1))
    return max(1, math.ceil(rows / per_page))


def page_count_for(spec: KdpSpec, trim: TrimSize, pages_or_count: tuple[WhyPage, ...] | int,
                   paper: PaperType) -> tuple[int, int, int]:
    """(total pages, contents pages, "Your turn" pages added to reach the paper's minimum and an even count)."""
    live_h = (trim.height_in - 1.0) * PT
    if isinstance(pages_or_count, int):
        questions = pages_or_count
        per_page = max(int((live_h - 60) // (CONTENTS_SIZE * CONTENTS_LEADING)), 10)
        contents_pages = max(1, math.ceil(questions * 1.15 / per_page))
    else:
        questions = len(pages_or_count)
        contents_pages = contents_page_count(pages_or_count, live_h)
    pages = FRONT_PAGES + contents_pages + questions
    padding = max(0, spec.paper[paper].min_pages - pages)
    if (pages + padding) % 2:
        padding += 1
    return pages + padding, contents_pages, padding


def _live(spec: KdpSpec, trim: TrimSize, total: int, page_no: int) -> tuple[float, float, float, float]:
    m = margins_for(spec, total)
    left = m.inside if page_no % 2 == 1 else m.outside
    return (left * PT, m.top * PT, (trim.width_in - m.inside - m.outside) * PT,
            (trim.height_in - m.top - m.bottom) * PT)


@dataclass
class WhyInterior:
    result: InteriorResult
    layouts: list[PageLayout]  # one per question page, in order
    contents_pages: int


def _title_ops(content: WhyContent, w: float, h: float, family: FontFamily,
               picture: Picture | None = None) -> list[Op]:
    color = header_color(content.palette, 0)
    ops: list[Op] = [Box(0, h * 0.12, w, h * 0.3, color, radius=16)]
    ink = text_on(color)
    lines, size, _ = _fit(content.title, family, "bold", w * 0.86, h * 0.2, 36, 18, 1.12)
    block = len(lines) * size * 1.12
    _text_block(ops, lines, w * 0.07, h * 0.12 + (h * 0.3 - block) / 2, size, "bold", ink, 1.12, "center", w * 0.86)
    y = h * 0.47
    if content.subtitle:
        lines, size, _ = _fit(content.subtitle, family, "italic", w * 0.86, h * 0.14, 17, 10)
        y = _text_block(ops, lines, w * 0.07, y, size, "italic", INK, 1.32, "center", w * 0.86) + 14
    if picture is not None:
        frame_w = min(w * 0.82, (h * 0.86 - y) * PICTURE_RATIO)
        frame_h = frame_w / PICTURE_RATIO
        ops.append(Frame((w - frame_w) / 2, max(y, h * 0.55), frame_w, frame_h, 14,
                         crop_box(picture.width, picture.height, PICTURE_RATIO)))
    else:
        ops.append(Badge(w / 2, h * 0.7, 36, color, "?", ink))
    ops.append(Words(w / 2, h * 0.97, content.author, 15, "regular", INK, "center"))
    return ops


def _copyright_ops(content: WhyContent, w: float, h: float, family: FontFamily) -> list[Op]:
    ops: list[Op] = []
    y = h * 0.62
    for line in content.copyright_lines:
        lines, size, _ = _fit(line, family, "regular", w, 200, 9.5, 9.5)
        y = _text_block(ops, lines, 0, y, size, "regular", INK) + 8
    return ops


def _contents_ops(rows: list[tuple[str, str, int | None]], w: float, family: FontFamily, color: str,
                  first: bool) -> list[Op]:
    ops: list[Op] = []
    y = 0.0
    if first:
        ops.append(Words(0, 26, "What's inside", 24, "bold", shade(color, 0.2)))
        y = 44
    register_reportlab(family)
    from reportlab.pdfbase.pdfmetrics import stringWidth

    for kind, text, number in rows:
        y += CONTENTS_SIZE * CONTENTS_LEADING
        if kind == "topic":
            ops.append(Words(0, y, text.upper(), CONTENTS_SIZE, "bold", shade(color, 0.25)))
            continue
        label = text
        limit = w - 40
        while stringWidth(label, _font(family, "regular"), CONTENTS_SIZE) > limit and len(label) > 4:
            label = label[:-4].rstrip() + "..."
        ops.append(Words(12, y, label, CONTENTS_SIZE, "regular", INK))
        ops.append(Words(w, y, str(number), CONTENTS_SIZE, "regular", INK, "right"))
    return ops


def _ops_bounds(ops: list[Op]) -> tuple[float, float, float, float]:
    xs, ys = [], []
    for op in ops:
        if isinstance(op, (Box, Frame)):
            xs += [op.x, op.x + op.w]
            ys += [op.y, op.y + op.h]
        elif isinstance(op, Badge):
            xs += [op.x - op.r, op.x + op.r]
            ys += [op.y - op.r, op.y + op.r]
        else:
            ys += [op.y - op.size, op.y + op.size * 0.25]
            xs += [op.x]
    return min(xs, default=0), min(ys, default=0), max(xs, default=0), max(ys, default=0)


def render_interior(path: Path, content: WhyContent, spec: KdpSpec, *, trim: TrimSize, paper: PaperType,
                    family: FontFamily, pictures: dict[str, bytes]) -> WhyInterior:
    """Write the print interior: title page, copyright page, contents, one page per question, "Your turn" pages
    up to the paper's minimum. ``pictures`` maps a picture's file name to its bytes."""
    if not content.pages:
        raise ValueError("The book has no pages yet.")
    if len(content.pages) > MAX_PAGES:
        raise ValueError(f"A Why book can have up to {MAX_PAGES} questions.")
    ages = get_ages(content.ages)
    live_h = (trim.height_in - 1.0) * PT
    total, contents_n, padding = page_count_for(spec, trim, content.pages, paper)
    width, height = trim.width_in * PT, trim.height_in * PT
    register_reportlab(family)
    path.parent.mkdir(parents=True, exist_ok=True)
    c = Canvas(str(path), pagesize=(width, height), pageCompression=1, initialFontName=family.rl_name(),
               invariant=1)
    c.setTitle(content.title)
    c.setAuthor(content.author)
    c.setSubject(content.subtitle or content.title)
    c.setCreator("KDP Autopilot AI Why book maker")
    colors = topic_colors(content.pages, content.palette)
    first_question = FRONT_PAGES + contents_n + 1
    rows = contents_lines(content.pages, first_question)
    per_page = max(int((live_h - 60) // (CONTENTS_SIZE * CONTENTS_LEADING)), 10)
    out_of_bounds: list[int] = []
    layouts: list[PageLayout] = []

    def emit(page_no: int, ops: list[Op], picture: bytes | None = None) -> None:
        left, top, w, h = _live(spec, trim, total, page_no)
        x0, y0, x1, y1 = _ops_bounds(ops)
        if x0 < -0.5 or y0 < -0.5 or x1 > w + 0.5 or y1 > h + 0.5:
            out_of_bounds.append(page_no)
        draw_pdf(c, ops, left, top, height, family, picture)
        c.showPage()

    page_no = 1
    _, _, w, h = _live(spec, trim, total, page_no)
    cover_picture = next((p.picture for p in content.pages if p.picture and p.picture.name in pictures), None)
    emit(page_no, _title_ops(content, w, h, family, cover_picture),
         pictures.get(cover_picture.name) if cover_picture else None)
    page_no += 1
    emit(page_no, _copyright_ops(content, w, h, family))
    page_no += 1
    for i in range(contents_n):
        chunk = rows[i * per_page:(i + 1) * per_page] or [("topic", "", None)]
        emit(page_no, _contents_ops(chunk, w, family, colors[0], first=i == 0))
        page_no += 1
    for index, page in enumerate(content.pages):
        _, _, w, h = _live(spec, trim, total, page_no)
        layout = layout_page(page, w, h, ages=ages, color=colors[index], family=family, page_no=page_no)
        layouts.append(layout)
        picture = pictures.get(page.picture.name) if page.picture else None
        emit(page_no, layout.ops, picture)
        page_no += 1
    while page_no <= total:
        _, _, w, h = _live(spec, trim, total, page_no)
        emit(page_no, your_turn_layout(w, h, color=colors[page_no % len(colors)], family=family,
                                       page_no=page_no).ops)
        page_no += 1
    c.save()

    limits = spec.paper[paper]
    notes = []
    if padding:
        notes.append(f"{padding} 'Your turn' page(s) were added at the end to reach the {limits.min_pages}-page "
                     f"minimum for {paper.value.replace('_', ' ').lower()} paper and an even page count.")
    if total > limits.max_pages:
        notes.append(f"The book has {total} pages; the paper allows up to {limits.max_pages}.")
    m = margins_for(spec, total)
    box = (m.inside, m.bottom, trim.width_in - m.inside - m.outside, trim.height_in - m.top - m.bottom)
    result = InteriorResult(path, total, list(range(1, total + 1)), padding, m, box, out_of_bounds, notes)
    return WhyInterior(result, layouts, contents_n)


# ------------------------------------------------------------------------------------------ cover

def collage_png(pictures: list[bytes], width_px: int, height_px: int, background: str) -> bytes:
    """The front cover's art: up to six of the book's pictures in rounded tiles below the title band."""
    canvas = Image.new("RGB", (width_px, height_px), background)
    if pictures:
        chosen = pictures[:6]
        cols = 2 if len(chosen) > 1 else 1
        rows = math.ceil(len(chosen) / cols)
        top, bottom = int(height_px * 0.38), int(height_px * 0.9)
        margin = int(width_px * 0.07)
        gap = int(width_px * 0.025)
        tile_w = (width_px - 2 * margin - (cols - 1) * gap) // cols
        tile_h = min((bottom - top - (rows - 1) * gap) // rows, int(tile_w / PICTURE_RATIO * 1.05))
        used_h = rows * tile_h + (rows - 1) * gap
        y = top + (bottom - top - used_h) // 2
        for r in range(rows):
            row = chosen[r * cols:(r + 1) * cols]
            x = margin if len(row) == cols else (width_px - tile_w) // 2
            for data in row:
                with Image.open(io.BytesIO(data)) as source:
                    source.load()
                    tile = ImageOps.fit(source.convert("RGB"), (tile_w, tile_h), Image.LANCZOS)
                border = max(int(width_px * 0.008), 2)
                framed = Image.new("RGB", (tile_w + 2 * border, tile_h + 2 * border), "white")
                framed.paste(tile, (border, border))
                mask = Image.new("L", framed.size, 0)
                ImageDraw.Draw(mask).rounded_rectangle([0, 0, framed.width - 1, framed.height - 1],
                                                       radius=int(tile_w * 0.06), fill=255)
                canvas.paste(framed, (x - border, y - border), mask)
                x += tile_w + gap
            y += tile_h + gap
    out = io.BytesIO()
    canvas.save(out, format="PNG")
    return out.getvalue()


def cover_background(palette: str) -> str:
    """The cover's color behind the pictures: the same as its title band, so the front reads as one."""
    return BAND_COLORS.get(palette, BAND_COLORS["bright"])
