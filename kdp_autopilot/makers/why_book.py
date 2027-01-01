"""Page books: one idea on every page, for children and teens, laid out by the app.

Four formats, each its own book kind (``kdp_autopilot.makers.kinds.PAGE_KINDS``):

* **Why questions** ("Why are flamingos pink?"): the answer, a quick fact and a myth to bust (v0.21).
* **Life lessons**: a funny everyday "law" of things going wrong, a short story of it, why it happens, a fix (a
  "cheat code" for teens) and one small thing to try.
* **Fun facts**: one amazing fact, explained, with a "did you know".
* **Would you rather**: two funny choices and a follow-up question, with lines to answer on.

The owner makes each page's picture with an AI picture tool (ChatGPT, Gemini or another they may use) from a prompt
the app writes, and uploads it. Pictures are required where the format needs them (Why questions, fun facts) and
optional elsewhere: a page without one gets a bigger colored layout. The app sets every word itself, so the text
prints sharp and spelled as written; pictures carry no words at all. On black-and-white paper the same pages are
drawn in shades of grey.

The words come from a plan: Claude's answer pasted in, or OpenRouter. A page keeps its words in five slots, named
after the Why book that came first (question, answer, fact, myth, truth); each format says what its slots hold, how
they are asked for and where they print. Nothing is published or uploaded anywhere by this module.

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
from kdp_autopilot.coloring.book import BAND_COLORS, PALETTES, InteriorResult, balanced, margins_for
from kdp_autopilot.domain.enums import PaperType
from kdp_autopilot.factory import prompts
from kdp_autopilot.factory.parsing import ParseError, describe_validation_error, extract_json
from kdp_autopilot.makers.kinds import FACTS, LESSONS, WHY, WYR, get_kind
from kdp_autopilot.production import glyphs
from kdp_autopilot.production.fonts import STYLES, FontFamily, register_reportlab
from kdp_autopilot.production.kdp_specs import POINTS_PER_INCH, KdpSpec, TrimSize

PT = POINTS_PER_INCH
ENGINE_VERSION = 2  # v0.22: the four formats, grey pages for black-and-white paper
FRONT_PAGES = 2  # title page, copyright page (then the contents)
PICTURE_RATIO = 1.5  # pictures are landscape, 3:2 (ChatGPT's 1536 x 1024)
PICTURE_MAX_WIDTH_IN = 6.0  # a 1536-pixel picture is 256 dpi at this width
SHARP_DPI = 250  # at or above: prints sharp
SOFT_DPI = 150  # below: prints blurry
MAX_CROP = 0.2  # more of the picture than this cut off by the frame: say so
MAX_PAGES = 200
PLAN_BATCH = 35  # pages asked for at a time (long JSON answers get cut off)
GRAY_PAPERS = (PaperType.BW_WHITE, PaperType.BW_CREAM)


# ------------------------------------------------------------------------------------------ ages

@dataclass(frozen=True)
class Ages:
    key: str
    label: str
    reading_age: tuple[int, int]
    answer_size: float
    box_size: float
    question_size: float


AGES: dict[str, Ages] = {
    "young": Ages("young", "Ages 4-7", (4, 7), 17.0, 13.0, 30.0),
    "older": Ages("older", "Ages 8-12", (8, 12), 14.0, 11.5, 27.0),
    "teens": Ages("teens", "Ages 12-17", (12, 17), 13.0, 11.0, 25.0),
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
    """One page of a page book. The five text slots keep the Why book's names; ``Format.slots`` says what each
    holds in the other formats (a life lesson's rule is in ``question``, its story in ``answer``...)."""

    topic: str
    question: str
    answer: str
    fact: str
    myth: str
    truth: str
    picture_idea: str
    facts: tuple[str, ...] = ()
    checked: bool = False  # the owner checked this page (its facts, or the whole page)
    picture: Picture | None = None
    seed: int = 0  # only so the shared page list has a number for every page

    def text(self) -> str:
        """Every word printed on the page, for the text checks."""
        return "\n".join(x for x in (self.topic, self.question, self.answer, self.fact, self.myth, self.truth) if x)


def picture_to_dict(picture: Picture) -> dict:
    return {"name": picture.name, "sha256": picture.sha256, "width": picture.width, "height": picture.height}


def picture_from_dict(data: dict | None) -> Picture | None:
    if not data:
        return None
    return Picture(str(data["name"]), str(data["sha256"]), int(data["width"]), int(data["height"]))


def page_to_dict(page: WhyPage, style: str = "question") -> dict:
    out = {"style": style, "seed": page.seed, "theme": page.topic or None, "topic": page.topic,
           "question": page.question, "answer": page.answer, "fact": page.fact, "myth": page.myth,
           "truth": page.truth, "picture_idea": page.picture_idea, "facts": list(page.facts),
           "checked": page.checked}
    if page.picture is not None:
        out["picture"] = picture_to_dict(page.picture)
    return out


def page_from_dict(data: dict) -> WhyPage:
    return WhyPage(
        topic=str(data.get("topic") or ""), question=str(data.get("question") or ""),
        answer=str(data.get("answer") or ""), fact=str(data.get("fact") or ""), myth=str(data.get("myth") or ""),
        truth=str(data.get("truth") or ""), picture_idea=str(data.get("picture_idea") or ""),
        facts=tuple(str(f) for f in data.get("facts") or ()), checked=bool(data.get("checked")),
        picture=picture_from_dict(data.get("picture")), seed=int(data.get("seed") or 0))


# ------------------------------------------------------------------------------------------ the formats

@dataclass(frozen=True)
class Slot:
    """One piece of text on a page: where the page keeps it, how the plan asks for it, how long it may be."""

    field: str  # question / answer / fact / myth / truth
    plan_key: str  # the key in the plan's JSON
    label: str  # in the "Change this page's words" form
    ask: str  # how the plan prompt describes it ({lo}, {hi} and {readers} are filled in)
    limits: dict[str, tuple[int, int]]  # reading age -> (fewest, most) words, or characters for a "chars" slot
    unit: str = "words"
    required: bool = False
    min_chars: int = 0
    max_chars: int = 400
    aliases: tuple[str, ...] = ()  # other keys an answer may use for it
    teen_label: str = ""

    def label_for(self, ages_key: str | None) -> str:
        return self.teen_label if ages_key == "teens" and self.teen_label else self.label


@dataclass(frozen=True)
class Part:
    field: str
    label: str = ""  # printed in bold in front of the text ("Myth:"), or nothing


@dataclass(frozen=True)
class BoxSpec:
    """A box of text on the page: its heading, what it shows, and when it is shown."""

    heading: str
    parts: tuple[Part, ...]
    mark: str = "!"
    tone: str = "band"  # "band": a tint of the page's color; "grey": the neutral grey box
    overflow: str = ""  # what the file check says when its text doesn't fit
    optional: bool = False  # left out when its text is empty
    needs_all: bool = False  # shown only when every part has text (the myth and the truth)
    short: bool = False  # a lower strip instead of a full box
    teen_heading: str = ""

    def heading_for(self, ages_key: str | None) -> str:
        return self.teen_heading if ages_key == "teens" and self.teen_heading else self.heading

    def shown(self, page: WhyPage) -> bool:
        texts = [getattr(page, p.field) for p in self.parts]
        if self.needs_all:
            return all(texts)
        if self.optional:
            return any(texts)
        return True


@dataclass(frozen=True)
class Format:
    key: str  # the book kind
    label: str  # "Life lessons book"
    name: str  # "Life lessons": the choice on screen
    blurb: str
    one: str
    many: str
    mark: str  # the badge in the colored band
    title_noun: str  # what the band holds, for the overflow message
    slots: tuple[Slot, ...]  # the first one is the page's title, in the colored band
    main: BoxSpec
    rows: tuple[tuple[BoxSpec, ...], ...]  # boxes under the main box, in rows of one or two
    picture_required: bool
    facts: bool  # the plan lists facts for the owner to check
    check_label: str  # the owner's tick on each page
    check_name: str  # the file check for those ticks
    check_fields: tuple[str, ...]  # slots whose sentences with numbers or "biggest" are listed to check
    contents: bool  # a "What's inside" list
    turn: tuple[str, str, str]  # the "Your turn" page: two prompts with lines, then a box to draw in
    intro: str  # how the plan prompt starts ({readers})
    rules: str
    topic_ask: str
    picture_ask: str
    default_subject: str
    title_lines: int = 2
    max_pages: int = 120
    layout: str = "classic"  # "classic" (a band, a picture, boxes) or "choice" (two choices and lines)

    def slot(self, name: str) -> Slot | None:
        return next((s for s in self.slots if s.field == name), None)

    @property
    def title_field(self) -> str:
        return self.slots[0].field

    def title_of(self, page: WhyPage) -> str:
        """The page's line in the contents and the lists on screen."""
        if self.layout == "choice":
            return f"{_sentence(page.question)} or {_sentence(page.answer, lower=True)}?"
        return getattr(page, self.title_field)


_WHY_LIMITS = {"young": (0, 45), "older": (0, 55), "teens": (0, 60)}

FORMATS: dict[str, Format] = {
    WHY: Format(
        WHY, "Why book", "Why questions",
        "Big questions kids ask, each answered with a picture, a quick fact and a myth to bust.",
        "question", "questions", "?", "question",
        (Slot("question", "question", "Question", "a real question children ask, at most {hi} characters, ending "
              "with ?", _WHY_LIMITS, unit="chars", required=True, min_chars=5, max_chars=120),
         Slot("answer", "answer", "The answer", "{lo} to {hi} words, warm, simple and correct, for {readers}",
              {"young": (30, 55), "older": (55, 95), "teens": (70, 110)}, required=True, min_chars=10,
              max_chars=1200),
         Slot("fact", "quick_fact", "Quick fact", "one surprising, true fact, at most {hi} words",
              {"young": (0, 18), "older": (0, 26), "teens": (0, 30)}, max_chars=400),
         Slot("myth", "myth", "Myth (a common wrong idea)", "a common wrong idea about it, at most {hi} words",
              {"young": (0, 12), "older": (0, 16), "teens": (0, 18)}, max_chars=300),
         Slot("truth", "truth", "Truth (what is really true)", "what is really true instead, at most {hi} words",
              {"young": (0, 18), "older": (0, 26), "teens": (0, 30)}, max_chars=400)),
        BoxSpec("The answer", (Part("answer"),), overflow="the answer is too long for its box"),
        ((BoxSpec("Quick fact", (Part("fact"),), overflow="the quick fact is too long for its box"),
          BoxSpec("Myth or truth?", (Part("myth", "Myth:"), Part("truth", "Truth:")), mark="?", tone="grey",
                  needs_all=True, overflow="the myth and truth are too long for their box")),),
        picture_required=True, facts=True,
        check_label="I checked the facts on this page and they are right", check_name="Facts checked",
        check_fields=("answer", "fact", "truth"), contents=True,
        turn=("My big question is:", "I think the answer is:", "Draw your answer:"),
        intro='Plan a full-color children\'s "Why" book: big questions curious children ask, one question per '
              "page,\neach answered in plain words with a picture.",
        rules="Questions must all be different, original and interesting. Every fact must be true and widely "
              "accepted; leave out anything uncertain.",
        topic_ask="one or two words (Animals, Space, Human body, Weather, Oceans, Plants...)",
        picture_ask="what the picture should show, in one or two sentences, with no words, letters or numbers in it",
        default_subject="the world around us"),
    LESSONS: Format(
        LESSONS, "Life lessons book", "Life lessons",
        "Funny everyday rules of things going wrong, each with a short story, why it happens, a fix and something "
        "to try.",
        "lesson", "lessons", "!", "rule",
        (Slot("question", "rule", "The rule", "the rule in one short, funny sentence about something that goes "
              "wrong, at most {hi} characters", {"young": (0, 60), "older": (0, 75), "teens": (0, 90)},
              unit="chars", required=True, min_chars=5, max_chars=160, aliases=("law", "title")),
         Slot("answer", "story", "What happened (the story)", "{lo} to {hi} words: a short, funny story of the "
              "rule happening to someone the readers can picture (made up, no real people)",
              {"young": (25, 45), "older": (40, 70), "teens": (50, 85)}, required=True, min_chars=10,
              max_chars=1200, aliases=("what_happened",)),
         Slot("fact", "why_it_happens", "Why it happens", "why it happens, in plain words, at most {hi} words",
              {"young": (0, 16), "older": (0, 24), "teens": (0, 28)}, max_chars=500, aliases=("why",)),
         Slot("myth", "fix_it", "Fix it", "a practical, kind way to handle it, at most {hi} words",
              {"young": (0, 20), "older": (0, 28), "teens": (0, 34)}, required=True, min_chars=3, max_chars=500,
              aliases=("cheat_code", "fix"), teen_label="Cheat code"),
         Slot("truth", "try_this", "Try this", "one small thing to try today, at most {hi} words",
              {"young": (0, 12), "older": (0, 16), "teens": (0, 20)}, max_chars=300, aliases=("activity",))),
        BoxSpec("What happened", (Part("answer"),), overflow="the story is too long for its box"),
        ((BoxSpec("Why it happens", (Part("fact"),), mark="?", tone="grey", optional=True, short=True,
                  overflow="'why it happens' is too long for its box"),),
         (BoxSpec("Fix it", (Part("myth"),), overflow="the fix is too long for its box", teen_heading="Cheat code"),
          BoxSpec("Try this", (Part("truth"),), mark="+", tone="grey", optional=True,
                  overflow="'try this' is too long for its box"))),
        picture_required=False, facts=True,
        check_label="I read this page: the advice is kind and safe, and any facts are right",
        check_name="Pages checked", check_fields=("fact", "myth"), contents=True,
        turn=("Something that went wrong for me:", "Next time I will:", "Draw what happened:"),
        intro='Plan a book of funny life lessons for {readers}: everyday "laws" of things going wrong (like the '
              "toast always landing butter-side down), one per page. Each page tells a short, funny story of the "
              "law in action, says why it happens, and gives a practical fix and one small thing to try, so readers "
              "learn to stay calm and handle mistakes without a lecture.",
        rules="Every law and story must be different and your own: do not copy laws or stories from other books, "
              "and do not use the name \"Murphy's Law\" or any other name that may be a trademark. Advice must be "
              "kind, safe and right for the readers' age: nothing medical, legal or risky, and for big worries the "
              "fix is to talk to a trusted adult. The stories are made up.",
        topic_ask="one or two words (School, Friends, Family, Feelings, Home, Sports, Technology...)",
        picture_ask="what a picture of the story could show, in one sentence, with no words, letters or numbers in "
                    "it (pictures are optional)",
        default_subject="school, friends, family, feelings and growing up", title_lines=3, max_pages=200),
    FACTS: Format(
        FACTS, "Fun facts book", "Fun facts",
        "One amazing, true fact on every page, explained with a picture and a 'did you know'.",
        "fact", "facts", "!", "fact",
        (Slot("question", "headline", "The fact", "the amazing fact in one short sentence, at most {hi} characters",
              {"young": (0, 60), "older": (0, 80), "teens": (0, 90)}, unit="chars", required=True, min_chars=5,
              max_chars=160, aliases=("fact", "title")),
         Slot("answer", "more", "Tell me more", "{lo} to {hi} words explaining it, warm, simple and correct, for "
              "{readers}", {"young": (25, 45), "older": (45, 80), "teens": (55, 95)}, required=True, min_chars=10,
              max_chars=1200, aliases=("explanation", "details", "answer")),
         Slot("fact", "did_you_know", "Did you know?", "one more surprising, true fact about it, at most {hi} words",
              {"young": (0, 18), "older": (0, 26), "teens": (0, 30)}, max_chars=400,
              aliases=("bonus_fact", "quick_fact"))),
        BoxSpec("Tell me more", (Part("answer"),), overflow="'tell me more' is too long for its box"),
        ((BoxSpec("Did you know?", (Part("fact"),), optional=True,
                  overflow="'did you know' is too long for its box"),),),
        picture_required=True, facts=True,
        check_label="I checked the facts on this page and they are right", check_name="Facts checked",
        check_fields=("question", "answer", "fact"), contents=True,
        turn=("An amazing fact I know:", "Where I found it:", "Draw it:"),
        intro="Plan a full-color book of amazing, true facts for {readers}: one fact per page, each explained in "
              "plain words with a picture.",
        rules="Facts must all be different and interesting. Every fact must be true and widely accepted; leave out "
              "anything uncertain.",
        topic_ask="one or two words (Animals, Space, Human body, Weather, Oceans, Plants...)",
        picture_ask="what the picture should show, in one or two sentences, with no words, letters or numbers in it",
        default_subject="animals, space, the human body and the world around us", title_lines=3),
    WYR: Format(
        WYR, "Would you rather book", "Would you rather",
        "Two funny choices on every page, and a question that gets readers talking.",
        "question", "questions", "?", "heading",
        (Slot("question", "choice_a", "Would you rather...", "the first choice, at most {hi} characters, starting "
              "with a verb (it follows the words 'Would you rather')", {"young": (0, 50), "older": (0, 70),
                                                                       "teens": (0, 80)},
              unit="chars", required=True, min_chars=2, max_chars=140, aliases=("option_a", "a", "first")),
         Slot("answer", "choice_b", "...or", "the second choice, about as long (it follows the word 'or')",
              {"young": (0, 50), "older": (0, 70), "teens": (0, 80)}, unit="chars", required=True, min_chars=2,
              max_chars=140, aliases=("option_b", "b", "second")),
         Slot("fact", "why", "Follow-up question", "a short question that gets the reader explaining their choice, "
              "at most {hi} words", {"young": (0, 10), "older": (0, 14), "teens": (0, 16)}, max_chars=200,
              aliases=("follow_up", "think"))),
        BoxSpec("", ()), (), picture_required=False, facts=False,
        check_label="I read this page and it is right for the readers", check_name="Pages checked",
        check_fields=(), contents=False,
        turn=("Would you rather...", "...or...", "Draw your choice:"),
        intro='Plan a "Would you rather" book for {readers}: one funny question per page with two choices to pick '
              "from, and a follow-up question that gets readers talking.",
        rules="Every question must be different. Choices must be silly, kind and safe: nothing scary, dangerous, "
              "mean or about real people.",
        topic_ask="one or two words (Food, Animals, School, Superpowers, Travel, Silly...)",
        picture_ask="what a picture of both choices side by side could show, in one sentence, with no words, letters "
                    "or numbers in it (pictures are optional)",
        default_subject="food, animals, school, superpowers and silly situations", max_pages=200, layout="choice"),
}


def get_format(key: str | None) -> Format:
    return FORMATS.get(key or WHY, FORMATS[WHY])


# ------------------------------------------------------------------------------------------ the plan

def _clean(value) -> str:
    if isinstance(value, (list, tuple)):
        value = " ".join(str(v) for v in value)
    return " ".join(str(value or "").split())


def _sentence(text: str, *, end: str = "", lower: bool = False) -> str:
    """A choice as printed: first letter big (or small, after "or"), no question mark of its own."""
    text = _clean(text).rstrip(" ?.!,;")
    if text:
        text = (text[0].lower() if lower else text[0].upper()) + text[1:]
    return text + end if text else text


_WYR_LEAD = re.compile(r"^\s*(?:would you rather|you would rather|rather)\s*[:,.]*\s*", re.I)
_WYR_OR = re.compile(r"^\s*(?:or)\b\s*[:,.]*\s*", re.I)


class _PlanIn(BaseModel):
    model_config = ConfigDict(extra="ignore")

    title: str = Field(default="", max_length=200)
    subtitle: str = Field(default="", max_length=250)
    back_text: str = Field(default="", max_length=1500)
    picture_style: str = Field(default="", max_length=300)
    pages: list[dict] = Field(min_length=1, max_length=MAX_PAGES)

    @field_validator("title", "subtitle", "back_text", "picture_style", mode="before")
    @classmethod
    def _text(cls, value):
        return _clean(value)


@dataclass(frozen=True)
class Plan:
    title: str
    subtitle: str
    back_text: str
    picture_style: str
    pages: tuple[WhyPage, ...]


def _question(text: str) -> str:
    text = _clean(text)
    return text if text.endswith("?") else text.rstrip(".!") + "?"


def validate_page(fmt: Format, raw: dict, number: int | None = None) -> WhyPage:
    """One page of a plan in the format's own keys, checked. Raises ParseError with a plain reason."""
    where = f"page {number}: " if number is not None else ""
    values: dict[str, str] = {}
    problems = []
    for slot in fmt.slots:
        value = ""
        for key in (slot.plan_key, *slot.aliases):
            if raw.get(key) not in (None, "", []):
                value = raw[key]
                break
        if isinstance(value, dict):
            problems.append(f"{slot.plan_key} must be text")
            continue
        text = _clean(value)
        if fmt.key == WYR and slot.field == "question":
            text = _WYR_LEAD.sub("", text).rstrip(" ?")
        elif fmt.key == WYR and slot.field == "answer":
            text = _WYR_OR.sub("", text).rstrip(" ?")
        elif fmt.key == WHY and slot.field == "question" and text:
            text = _question(text)
        if slot.required and not text:
            problems.append(f"{slot.plan_key} is missing")
        elif text and len(text) < slot.min_chars:
            problems.append(f"{slot.plan_key} is too short")
        elif len(text) > slot.max_chars:
            problems.append(f"{slot.plan_key} is too long (at most {slot.max_chars} characters)")
        values[slot.field] = text
    if problems:
        raise ParseError(f"The answer does not match the format asked for: {where}" + "; ".join(problems))
    facts = raw.get("facts_to_check") if fmt.facts else None
    if isinstance(facts, str):
        facts = [line.strip(" -•") for line in facts.splitlines()]
    facts = [f for f in (_clean(v)[:300] for v in facts or []) if f][:6] if isinstance(facts, (list, tuple)) else []
    return WhyPage(topic=_clean(raw.get("topic"))[:40], question=values.get("question", ""),
                   answer=values.get("answer", ""), fact=values.get("fact", ""), myth=values.get("myth", ""),
                   truth=values.get("truth", ""), picture_idea=_clean(raw.get("picture"))[:600], facts=tuple(facts))


def page_from_fields(fmt: Format, *, topic: str, question: str, answer: str, fact: str, myth: str, truth: str,
                     picture_idea: str, facts) -> WhyPage:
    """A page from the owner's edit form (the form shows the format's own labels)."""
    by_field = {"question": question, "answer": answer, "fact": fact, "myth": myth, "truth": truth}
    raw = {s.plan_key: by_field[s.field] for s in fmt.slots}
    raw.update(topic=topic, picture=picture_idea, facts_to_check=facts)
    return validate_page(fmt, raw)


def parse_plan(text: str, *, need_title: bool = True, fmt: str = WHY) -> Plan:
    """Read Claude's (or OpenRouter's) answer. Raises ParseError with a plain reason."""
    spec = get_format(fmt)
    bare = re.sub(r"^\s*```(?:json)?\s*|\s*```\s*$", "", text or "")
    if bare.lstrip().startswith("["):  # just the list of pages
        text = '{"pages": ' + bare.strip() + "}"
    data = extract_json(text)
    if isinstance(data, list):  # just the pages
        data = {"pages": data}
    if not isinstance(data, dict):
        raise ParseError("The answer's JSON must be an object with a list of pages.")
    try:
        top = _PlanIn.model_validate(data)
    except ValidationError as exc:
        raise ParseError(f"The answer does not match the format asked for: {describe_validation_error(exc)}") \
            from None
    if need_title and not top.title:
        raise ParseError("The answer has no title. Ask again, or paste the whole answer.")
    pages = tuple(validate_page(spec, raw, i) for i, raw in enumerate(top.pages, 1))
    return Plan(top.title, top.subtitle, top.back_text, top.picture_style, pages)


def plan_pages(plan: Plan) -> list[WhyPage]:
    return list(plan.pages)


def words(text: str) -> int:
    return len(re.findall(r"[A-Za-z0-9']+", text or ""))


def length_notes(page: WhyPage, ages: Ages, fmt: str = WHY) -> list[str]:
    """What is longer than the format asks for (the layout may still fit it, smaller)."""
    notes = []
    for slot in get_format(fmt).slots:
        text = getattr(page, slot.field)
        most = slot.limits[ages.key][1]
        size = len(text) if slot.unit == "chars" else words(text)
        if most and size > most:
            notes.append(f"{slot.label_for(ages.key).lower()} has {size} {slot.unit} (aim for {most} or fewer)")
    return notes


_CHECK_WORDS = re.compile(r"\d|%|\b(?:biggest|largest|smallest|fastest|slowest|oldest|tallest|heaviest|hottest|"
                          r"coldest|deepest|longest|most|least|only|always|never|every|all)\b", re.I)


def sentences_to_check(page: WhyPage, fmt: str = WHY) -> list[str]:
    """Sentences with numbers or 'biggest', 'only', 'always'...: the ones most often wrong."""
    out = []
    for name in get_format(fmt).check_fields:
        for sentence in re.split(r"(?<=[.!?])\s+", getattr(page, name) or ""):
            if sentence and _CHECK_WORDS.search(sentence) and sentence not in out:
                out.append(sentence)
    return out[:6]


# ------------------------------------------------------------------------------------------ prompts

def _limits(spec: Format, ages: Ages) -> str:
    lines = []
    for slot in spec.slots:
        lo, hi = slot.limits[ages.key]
        lines.append(f"- {slot.plan_key}: " + slot.ask.format(lo=lo, hi=hi, readers=ages.label.lower()))
    lines.append(f"- picture: {spec.picture_ask}")
    if spec.facts:
        lines.append("- facts_to_check: the 1 to 3 facts on the page an adult should check in a reliable source"
                     + ("" if spec.key in (WHY, FACTS) else " (it may be an empty list)"))
    lines.append(f"- topic: {spec.topic_ask}")
    return "\n".join(lines)


def _shape(spec: Format) -> str:
    keys = ["topic"] + [s.plan_key for s in spec.slots] + ["picture"]
    page = ", ".join(f'"{k}": "..."' for k in keys)
    if spec.facts:
        page += ', "facts_to_check": ["..."]'
    return "{" + page + "}"


_NAMES = "No brand names, characters from films or games, or real people's names."


def plan_request(subject: str, ages: Ages, count: int, *, title_idea: str = "",
                 avoid_titles: list[str] | None = None, fmt: str = WHY) -> GenerationRequest:
    spec = get_format(fmt)
    avoid = ""
    if avoid_titles:
        avoid = ("\nBooks to stay clearly different from (do not reuse or lightly change their titles):\n"
                 + "\n".join(f"- {t}" for t in avoid_titles[:30]) + "\n")
    idea = f"\nThe author's title idea (improve it if you can): {_clean(title_idea)}\n" if title_idea else ""
    readers = ages.label.lower()
    prompt = f"""{spec.intro.format(readers=readers)}

Subject: {_clean(subject) or spec.default_subject}
Readers: {readers}
Number of {spec.many}: {count}
{idea}{avoid}
For every page give:
{_limits(spec, ages)}

{spec.rules} {_NAMES}

Also give the book a short, original "title", a "subtitle" that says what is inside and for which ages, a
"back_text" of 50 to 80 words for the back cover, and one "picture_style" line that every picture follows (for
example: bright, friendly cartoon illustration with bold outlines and soft shading).

Reply with one JSON object only, in this shape:
{{"title": "...", "subtitle": "...", "back_text": "...", "picture_style": "...",
 "pages": [{_shape(spec)}]}}"""
    return GenerationRequest(f"{spec.key.upper()}_PLAN", prompts.SYSTEM_RULES, prompt, max_output_tokens=16000)


def more_request(title: str, subject: str, ages: Ages, count: int, existing: list[str], *,
                 fmt: str = WHY) -> GenerationRequest:
    spec = get_format(fmt)
    have = "\n".join(f"- {q}" for q in existing[-120:])
    readers = ages.label.lower()
    prompt = f"""Add {count} more pages to the {get_kind(spec.key).name} "{_clean(title)}" ({readers}).
Subject: {_clean(subject) or spec.default_subject}

These {spec.many} are already in the book; write different ones:
{have}

For every new page give:
{_limits(spec, ages)}

{spec.rules} {_NAMES}

Reply with one JSON object only, in this shape:
{{"pages": [{_shape(spec)}]}}"""
    return GenerationRequest(f"{spec.key.upper()}_MORE", prompts.SYSTEM_RULES, prompt, max_output_tokens=16000)


DEFAULT_STYLE = "bright, friendly cartoon illustration with bold outlines, soft shading and a simple background"
_NO_WORDS = ("Landscape, 3:2 shape (1536 x 1024 pixels or larger). Do not put any words, letters, numbers, labels "
             "or speech bubbles in the picture. No logos, brand characters or real people.")


def _audience(ages: Ages) -> str:
    return "a book page for teens" if ages.key == "teens" else "a children's book page"


def picture_prompt(page: WhyPage, style: str, ages: Ages, fmt: str = WHY) -> str:
    """What the owner pastes into ChatGPT, Gemini or another picture tool for one page."""
    spec = get_format(fmt)
    style = _clean(style) or DEFAULT_STYLE
    default = {WHY: f"a picture that helps children understand: {page.question}",
               LESSONS: f"a funny picture of this moment: {page.question}",
               FACTS: f"a picture that shows: {page.question}",
               WYR: f"two scenes side by side: {_sentence(page.question)}, and {_sentence(page.answer, lower=True)}"}
    idea = _clean(page.picture_idea) or default[spec.key]
    return f"Make a picture for {_audience(ages)} ({ages.label.lower()}). {idea} Style: {style}. {_NO_WORDS}"


def cover_prompt(title: str, subject: str, style: str, ages: Ages, fmt: str = WHY) -> str:
    """What the owner pastes into a picture tool for the front cover picture."""
    spec = get_format(fmt)
    who = "teens" if ages.key == "teens" else "children"
    return (f"Make the front cover picture for a {spec.name.lower()} book for {who} ({ages.label.lower()}) called "
            f"\"{_clean(title)}\", about {_clean(subject) or spec.default_subject}. Show one bright, inviting scene "
            f"that fits the book. Style: {_clean(style) or DEFAULT_STYLE}. Landscape, 3:2 shape (1536 x 1024 "
            "pixels or larger). Do not put any words, letters, numbers or the title in the picture: the app adds "
            "the title. No logos, brand characters or real people.")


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


def gray(colour: str) -> str:
    """The grey a black-and-white printer would give ``colour`` (its brightness kept)."""
    r, g, b = _rgb(colour)
    v = 0.299 * r + 0.587 * g + 0.114 * b
    return _hex((v, v, v))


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


MONO = "mono"  # the palette for black-and-white paper: dark greys that keep white text readable
_MONO_COLORS = ("#333333", "#4d4d4d", "#3f3f3f", "#575757", "#454545")


def header_color(palette: str, topic_index: int) -> str:
    if palette == MONO:
        return _MONO_COLORS[topic_index % len(_MONO_COLORS)]
    colours = PALETTES.get(palette, PALETTES["bright"])[1]
    colour = colours[topic_index % len(colours)]
    # Light palette colors are darkened enough for a band with white or dark text to look strong.
    return shade(colour, 0.12) if _luminance(colour) > 0.6 else colour


INK = "#1d1d1f"
GREY_BOX = "#5a6c7d"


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
    return family.rl_name(style if style in STYLES else "regular")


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


def _frame(out: PageLayout, picture: Picture | None, x: float, y: float, w: float, h: float,
           radius: float) -> Frame:
    crop = None
    if picture is not None:
        crop = crop_box(picture.width, picture.height, w / h)
        kept = (crop[2] - crop[0]) * (crop[3] - crop[1]) / (picture.width * picture.height)
        out.picture_cut = round(1 - kept, 3)
        out.picture_dpi = (crop[2] - crop[0]) / (w / PT)
    return Frame(x, y, w, h, radius, crop)


def _band(ops: list[Op], out: PageLayout, title: str, topic: str, mark: str, w: float, ages: Ages, color: str,
          family: FontFamily, pad: float, radius: float, *, lines_max: int, scale: float, what: str) -> float:
    """The title in a colored band with a badge, the topic above it. Returns the band's height."""
    ink = text_on(color)
    badge_r = 17.0
    q_width = w - 2 * pad - 2 * badge_r - 10
    size0 = ages.question_size * scale
    lines, q_size, fits = _fit(title or "-", family, "display", q_width, size0 * (lines_max + 0.5), size0, 16.0,
                               leading=1.12)
    if len(lines) > lines_max:
        lines, q_size, fits = _fit(title or "-", family, "display", q_width, 16.0 * lines_max * 1.12, 16.0, 16.0, 1.12)
    topic_size = 9.5
    band_h = pad * 2 + (topic_size * 1.6 if topic else 0) + len(lines) * q_size * 1.12
    ops.append(Box(0, 0, w, band_h, color, radius=radius))
    y = pad
    if topic:
        ops.append(Words(pad, y + topic_size, topic.upper(), topic_size, "bold", ink))
        y += topic_size * 1.6
    _text_block(ops, lines, pad, y, q_size, "display", ink, leading=1.12)
    ops.append(Badge(w - pad - badge_r, band_h / 2, badge_r, tint(color, 0.85) if ink == "#ffffff" else INK,
                     mark, color if ink == "#ffffff" else "#ffffff"))
    if not fits:
        out.overflow.append(f"the {what} is too long for its band")
    return band_h


def layout_page(page: WhyPage, w: float, h: float, *, ages: Ages, color: str, family: FontFamily,
                page_no: int | None = None, fmt: str = WHY) -> PageLayout:
    """One page inside a live area ``w`` x ``h`` points."""
    spec = get_format(fmt)
    if spec.layout == "choice":
        return _choice_layout(page, w, h, ages, color, family, page_no)
    if spec.key != WHY:
        return _classic_layout(page, w, h, ages, color, family, page_no, spec, flexible=True)
    # Why pages keep v0.21's layout; only one whose text doesn't fit gets the layout that makes room for it.
    layout = _classic_layout(page, w, h, ages, color, family, page_no, spec, flexible=False)
    if layout.overflow:
        roomier = _classic_layout(page, w, h, ages, color, family, page_no, spec, flexible=True)
        if len(roomier.overflow) < len(layout.overflow):
            return roomier
    return layout


def _text_height(text: str, family: FontFamily, size: float, width: float, leading: float) -> float:
    register_reportlab(family)
    return len(simpleSplit(text, _font(family, "regular"), size, width)) * size * leading


def _box_need(box: BoxSpec, page: WhyPage, bw: float, ages: Ages, family: FontFamily, pad: float,
              share: float) -> float:
    """The height an info box needs to show its text at ``share`` of its full size (see ``_info_box``)."""
    text = " ".join(getattr(page, p.field) for p in box.parts if getattr(page, p.field))
    return pad * 1.6 + 28 + _text_height(text, family, ages.box_size * share, bw - 2 * pad, 1.32) + 1


def _classic_layout(page: WhyPage, w: float, h: float, ages: Ages, color: str, family: FontFamily,
                    page_no: int | None, spec: Format, *, flexible: bool) -> PageLayout:
    """A band, the picture, the main box and the info boxes. ``flexible``: boxes grow for long text, and the picture
    gives way to it."""
    out = PageLayout()
    ops = out.ops
    unit = h / 100
    gap = max(8.0, unit * 1.4)
    pad = max(9.0, w * 0.03)
    radius = 12.0
    framed = page.picture is not None or spec.picture_required
    big = not framed  # no picture: a bigger title and text, on a colored box

    tight = flexible and framed and w < 400  # a 6 x 9 page with a picture: a smaller title leaves room for the text
    band_h = _band(ops, out, getattr(page, spec.title_field), page.topic, spec.mark, w, ages, color, family, pad,
                   radius, lines_max=spec.title_lines + (1 if big or tight else 0),
                   scale=1.1 if big else 0.7 if tight else 1.0, what=spec.title_noun)

    # --- the boxes at the bottom, from the last row up
    number_h = 14.0 if page_no is not None else 0.0
    box_h = max(unit * 17.5, 104.0)
    strip_h = max(unit * 12.5, 80.0)
    y = h - number_h
    placed: list[tuple[float, float, list[BoxSpec]]] = []
    for row in reversed(spec.rows):
        boxes = [b for b in row if b.shown(page)]
        if not boxes:
            continue
        rh = strip_h if all(b.short for b in boxes) else box_h
        if tight:
            rh = 60.0  # just what the text needs
        if flexible:
            bw = (w - gap * (len(boxes) - 1)) / len(boxes)
            rh = max(rh, min(max(_box_need(b, page, bw, ages, family, pad, 0.82 if tight else 0.92)
                                 for b in boxes), unit * 30))
        y -= rh
        placed.append((y, rh, boxes))
        y -= gap
    main_bottom = (placed[-1][0] - gap) if placed else h - number_h

    # --- the picture, then the main box in the space left
    frame_top = band_h + gap
    main_min = max(unit * 16, 96.0)
    text = " ".join(getattr(page, p.field) for p in spec.main.parts if getattr(page, p.field)) or "-"
    if flexible:
        main_min = max(main_min, pad * 1.7 + ages.answer_size * 1.75 + 1
                       + _text_height(text, family, ages.answer_size * 0.85, w - 2 * pad, 1.34))
    if framed:
        frame_w = min(w, PICTURE_MAX_WIDTH_IN * PT)
        frame_h = frame_w / PICTURE_RATIO
        room = main_bottom - frame_top - gap - main_min
        if frame_h > room:
            frame_h = max(room, unit * (24 if spec.picture_required else 16))
            frame_w = min(w, frame_h * PICTURE_RATIO)
        ops.append(_frame(out, page.picture, (w - frame_w) / 2, frame_top, frame_w, frame_h, radius))
        main_top = frame_top + frame_h + gap
    else:
        main_top = frame_top
    main_h = main_bottom - main_top
    ops.append(Box(0, main_top, w, main_h, tint(color, 0.93) if big else "#ffffff", tint(color, 0.55), 1.4,
                   radius))
    ops.append(Words(pad, main_top + pad + ages.answer_size, spec.main.heading_for(ages.key), ages.answer_size + 2,
                     "bold", shade(color, 0.3)))
    text_top = main_top + pad + ages.answer_size * 1.75
    lines, size, fits = _fit(text, family, "regular", w - 2 * pad, main_top + main_h - pad * 0.7 - text_top,
                             ages.answer_size * (1.5 if big else 1.0), 10.0, leading=1.34)
    _text_block(ops, lines, pad, text_top, size, "regular", INK, leading=1.34)
    if not fits:
        out.overflow.append(spec.main.overflow)

    for top, rh, boxes in reversed(placed):
        bw = (w - gap * (len(boxes) - 1)) / len(boxes)
        for i, box in enumerate(boxes):
            _info_box(ops, out, box, page, i * (bw + gap), top, bw, rh, color, ages, family, pad, radius)
    if page_no is not None:
        ops.append(Words(w / 2, h - 2, str(page_no), 9, "regular", "#6b6b70", "center"))
    return out


def _info_box(ops: list[Op], out: PageLayout, box: BoxSpec, page: WhyPage, x: float, y: float, bw: float,
              bh: float, color: str, ages: Ages, family: FontFamily, pad: float, radius: float) -> None:
    ink = text_on(color)
    if box.tone == "grey":
        fill, edge, badge_fill, badge_ink, head = (tint(GREY_BOX, 0.9), tint(GREY_BOX, 0.5), GREY_BOX, "#ffffff",
                                                   "#3d4a56")
    else:
        fill, edge, badge_fill, badge_ink, head = (tint(color, 0.88), tint(color, 0.45), color, ink,
                                                   shade(color, 0.35))
    ops.append(Box(x, y, bw, bh, fill, edge, 1.2, radius))
    ops.append(Badge(x + pad + 10, y + pad + 9, 10, badge_fill, box.mark, badge_ink))
    ops.append(Words(x + pad + 26, y + pad + 13, box.heading_for(ages.key), ages.box_size + 1, "bold", head))
    inner_top = y + pad + 28
    room = bh - (inner_top - y) - pad * 0.6
    if any(p.label for p in box.parts):
        parts = [(p.label, getattr(page, p.field)) for p in box.parts if getattr(page, p.field)]
        fits = _labelled(ops, parts, family, x + pad, inner_top, bw - 2 * pad, room, ages.box_size, head)
    else:
        text = " ".join(getattr(page, p.field) for p in box.parts if getattr(page, p.field)) or "-"
        lines, size, fits = _fit(text, family, "regular", bw - 2 * pad, room, ages.box_size, 8.5)
        _text_block(ops, lines, x + pad, inner_top, size, "regular", INK)
    if not fits:
        out.overflow.append(box.overflow)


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


def _labelled(ops: list[Op], parts: list[tuple[str, str]], family: FontFamily, x: float, top: float, width: float,
              height: float, size: float, label_color: str, leading: float = 1.32) -> bool:
    """Short paragraphs with bold labels ("Myth:", "Truth:"), as big as fits. Returns whether they fit."""
    while True:
        wrapped = [(label, *_wrap_after(label, text, family, size, width)) for label, text in parts]
        needed = sum(len(lines) for _, _, lines in wrapped) * size * leading + size * 0.4 * (len(parts) - 1)
        if needed <= height + 0.01 or size <= 8.5:
            break
        size = max(8.5, size - 0.5)
    y = top + size * 0.95
    for n, (label, lead, lines) in enumerate(wrapped):
        if n:
            y += size * 0.4
        ops.append(Words(x, y, label, size, "bold", label_color))
        for i, line in enumerate(lines):
            ops.append(Words(x + (lead if i == 0 else 0), y, line, size, "regular", INK))
            y += size * leading
    return needed <= height + 0.01


def _choice_layout(page: WhyPage, w: float, h: float, ages: Ages, color: str, family: FontFamily,
                   page_no: int | None) -> PageLayout:
    """Would you rather: the two choices in big boxes with "OR" between, the follow-up and lines to write on."""
    out = PageLayout()
    ops = out.ops
    unit = h / 100
    gap = max(8.0, unit * 1.4)
    pad = max(10.0, w * 0.035)
    radius = 14.0
    band_h = _band(ops, out, "Would you rather...", page.topic, "?", w, ages, color, family, pad, 12.0,
                   lines_max=1, scale=1.0, what="heading")
    number_h = 14.0 if page_no is not None else 0.0
    bottom = h - number_h

    # --- the follow-up question and three lines to answer on, at the bottom
    line_gap = max(24.0, unit * 3.8)
    head_h = (ages.box_size + 2) * 1.25 * 2
    why_top = bottom - head_h - 3 * line_gap - 4
    follow = page.fact or "Which one would you pick, and why?"
    lines, size, fits = _fit(follow, family, "bold", w, head_h, ages.box_size + 2, 9.0, 1.25)
    _text_block(ops, lines, 0, why_top, size, "bold", shade(color, 0.3), 1.25)
    if not fits:
        out.overflow.append("the follow-up question is too long")
    for k in range(1, 4):
        ops.append(Box(0, why_top + head_h + k * line_gap, w, 1.2, "#9a9aa0"))

    # --- the picture (if any), then the two choices with "OR" between them
    area_top = band_h + gap
    area_bottom = why_top - gap
    if page.picture is not None:
        frame_h = min((area_bottom - area_top) * 0.4, PICTURE_MAX_WIDTH_IN * PT / PICTURE_RATIO)
        frame_w = min(w, frame_h * PICTURE_RATIO)
        frame_h = frame_w / PICTURE_RATIO
        ops.append(_frame(out, page.picture, (w - frame_w) / 2, area_top, frame_w, frame_h, 12.0))
        area_top += frame_h + gap
    pill_h = 30.0
    choice_h = (area_bottom - area_top - pill_h) / 2
    for n, (text, top, base) in enumerate(((_sentence(page.question), area_top, color),
                                           (_sentence(page.answer, end="?"), area_top + choice_h + pill_h,
                                            GREY_BOX))):
        ops.append(Box(0, top, w, choice_h, tint(base, 0.86 if n == 0 else 0.88), tint(base, 0.45), 1.4, radius))
        lines, size, fits = _fit(text or "-", family, "bold", w - 2 * pad, choice_h - 2 * pad, ages.question_size,
                                 13.0, 1.18)
        block = len(lines) * size * 1.18
        _text_block(ops, lines, pad, top + (choice_h - block) / 2, size, "bold", INK, 1.18, "center", w - 2 * pad)
        if not fits:
            out.overflow.append("the first choice is too long for its box" if n == 0 else
                                "the second choice is too long for its box")
    pill_w = 66.0
    pill_top = area_top + choice_h - 3
    ops.append(Box((w - pill_w) / 2, pill_top, pill_w, pill_h + 6, color, radius=(pill_h + 6) / 2))
    ops.append(Words(w / 2, pill_top + (pill_h + 6) / 2 + 6, "OR", 17, "display", text_on(color), "center"))
    if page_no is not None:
        ops.append(Words(w / 2, h - 2, str(page_no), 9, "regular", "#6b6b70", "center"))
    return out


def your_turn_layout(w: float, h: float, *, color: str, family: FontFamily, page_no: int | None = None,
                     fmt: str = WHY) -> PageLayout:
    """A page for the reader's own question, lesson or fact, used where pages are needed to reach KDP's minimum."""
    first, second, draw = get_format(fmt).turn
    out = PageLayout()
    ops = out.ops
    pad, radius = max(9.0, w * 0.03), 12.0
    ink = text_on(color)
    ops.append(Box(0, 0, w, 74, color, radius=radius))
    ops.append(Words(pad, 46, "Your turn!", 28, "display", ink))
    y = 104
    for label in (first, second):
        ops.append(Words(0, y, label, 15, "bold", shade(color, 0.3)))
        y += 30
        for _ in range(3):
            ops.append(Box(0, y, w, 1.2, "#9a9aa0"))
            y += 30
        y += 10
    ops.append(Words(0, y, draw, 15, "bold", shade(color, 0.3)))
    y += 12
    bottom = h - (16 if page_no is not None else 0)
    ops.append(Box(0, y, w, bottom - y, None, tint(color, 0.4), 1.6, radius))
    if page_no is not None:
        ops.append(Words(w / 2, h - 2, str(page_no), 9, "regular", "#6b6b70", "center"))
    return out


# ------------------------------------------------------------------------------------------ renderers

def _prepared_picture(data: bytes, crop: tuple[int, int, int, int], frame_w_pt: float, *, max_dpi: float = 300,
                      grey: bool = False) -> Image.Image:
    with Image.open(io.BytesIO(data)) as image:
        image.load()
        picture = image.convert("RGB").crop(crop)
    limit = int(math.ceil(frame_w_pt / PT * max_dpi))
    if picture.width > limit:  # no point in more pixels than print can use
        picture = picture.resize((limit, int(round(picture.height * limit / picture.width))), Image.LANCZOS)
    return picture.convert("L") if grey else picture


def draw_pdf(c: Canvas, ops: list[Op], left: float, top: float, page_height: float, family: FontFamily,
             picture: bytes | None, *, grey: bool = False) -> None:
    """Draw the ops. With ``grey`` every color becomes its grey and pictures are greyscale (black-and-white paper)."""
    register_reportlab(family)

    def py(y: float) -> float:
        return page_height - (top + y)

    def fill(colour: str) -> None:
        if grey:
            c.setFillGray(_rgb(gray(colour))[0] / 255)
        else:
            c.setFillColorRGB(*(v / 255 for v in _rgb(colour)))

    def stroke(colour: str) -> None:
        if grey:
            c.setStrokeGray(_rgb(gray(colour))[0] / 255)
        else:
            c.setStrokeColorRGB(*(v / 255 for v in _rgb(colour)))

    for op in ops:
        if isinstance(op, Box):
            c.saveState()
            if op.fill:
                fill(op.fill)
            if op.stroke:
                stroke(op.stroke)
                c.setLineWidth(op.width)
            x, y = left + op.x, py(op.y + op.h)
            if op.radius:
                c.roundRect(x, y, op.w, op.h, op.radius, stroke=1 if op.stroke else 0, fill=1 if op.fill else 0)
            else:
                c.rect(x, y, op.w, op.h, stroke=1 if op.stroke else 0, fill=1 if op.fill else 0)
            c.restoreState()
        elif isinstance(op, Words):
            fill(op.color)
            c.setFont(_font(family, op.style), op.size)
            x, y = left + op.x, py(op.y)
            glyphs.draw(c, x, y, op.text, op.align)  # a symbol the font lacks (CO₂, ✓) in the fallback font
        elif isinstance(op, Badge):
            c.saveState()
            fill(op.fill)
            c.circle(left + op.x, py(op.y), op.r, stroke=0, fill=1)
            fill(op.color)
            size = op.r * 1.3
            c.setFont(_font(family, "bold"), size)
            glyphs.draw(c, left + op.x, py(op.y) - size * 0.36, op.mark, "center")
            c.restoreState()
        elif isinstance(op, Frame):
            x, y = left + op.x, py(op.y + op.h)
            c.saveState()
            path = c.beginPath()
            path.roundRect(x, y, op.w, op.h, op.radius)
            c.clipPath(path, stroke=0, fill=0)
            if picture is not None and op.crop is not None:
                prepared = _prepared_picture(picture, op.crop, op.w, grey=grey)
                buf = io.BytesIO()
                prepared.save(buf, format="JPEG", quality=90, **({} if grey else {"subsampling": 0}))
                buf.seek(0)
                c.drawImage(ImageReader(buf), x, y, width=op.w, height=op.h)
            else:
                fill("#ededf2")
                c.rect(x, y, op.w, op.h, stroke=0, fill=1)
            c.restoreState()


def _pil_font(family: FontFamily, style: str, size_px: float) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(family.path(style)), max(int(round(size_px)), 4))


def render_png(ops: list[Op], w: float, h: float, family: FontFamily, picture: bytes | None, width_px: int = 420,
               supersample: int = 2, *, grey: bool = False) -> Image.Image:
    """A picture of the page (its live area) for the screen."""
    scale = width_px / w * supersample
    size = (max(int(round(w * scale)), 1), max(int(round(h * scale)), 1))
    image = Image.new("RGB", size, "white")
    draw = ImageDraw.Draw(image)

    def s(v: float) -> float:
        return v * scale

    def paint(colour: str | None) -> str | None:
        return gray(colour) if grey and colour else colour

    for op in ops:
        if isinstance(op, Box):
            box = [s(op.x), s(op.y), s(op.x + op.w), s(op.y + op.h)]
            draw.rounded_rectangle(box, radius=s(op.radius), fill=paint(op.fill), outline=paint(op.stroke),
                                   width=max(int(round(s(op.width))), 1) if op.stroke else 0)
        elif isinstance(op, Words):
            anchor = {"left": "ls", "center": "ms", "right": "rs"}[op.align]
            draw.text((s(op.x), s(op.y)), op.text, fill=paint(op.color),
                      font=_pil_font(family, op.style, s(op.size)), anchor=anchor)
        elif isinstance(op, Badge):
            r = s(op.r)
            draw.ellipse([s(op.x) - r, s(op.y) - r, s(op.x) + r, s(op.y) + r], fill=paint(op.fill))
            draw.text((s(op.x), s(op.y)), op.mark, fill=paint(op.color), font=_pil_font(family, "bold", r * 1.3),
                      anchor="mm")
        elif isinstance(op, Frame):
            box = (int(s(op.x)), int(s(op.y)), int(s(op.x + op.w)), int(s(op.y + op.h)))
            fw, fh = max(box[2] - box[0], 1), max(box[3] - box[1], 1)
            if picture is not None and op.crop is not None:
                with Image.open(io.BytesIO(picture)) as source:
                    source.load()
                    tile = ImageOps.fit(source.convert("RGB").crop(op.crop), (fw, fh), Image.LANCZOS)
                if grey:
                    tile = tile.convert("L").convert("RGB")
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
    fmt: str = WHY
    grey: bool = False  # black-and-white paper: grey bands and greyscale pictures
    cover_picture: Picture | None = None  # shown on the title page when no page has a picture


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


def contents_lines(pages: tuple[WhyPage, ...], first_page: int, fmt: str = WHY) -> list[tuple[str, str, int | None]]:
    """(kind, text, page) rows of the contents: "topic" rows and "question" rows with their page number."""
    spec = get_format(fmt)
    rows: list[tuple[str, str, int | None]] = []
    topic = None
    for i, page in enumerate(pages):
        if (page.topic or "") != topic:
            topic = page.topic or ""
            if topic:
                rows.append(("topic", topic, None))
        rows.append(("question", spec.title_of(page), first_page + i))
    return rows


CONTENTS_SIZE = 11.0
CONTENTS_LEADING = 1.5


def _per_contents_page(live_h: float) -> int:
    return max(int((live_h - 60) // (CONTENTS_SIZE * CONTENTS_LEADING)), 10)


def contents_page_count(pages: tuple[WhyPage, ...], live_h: float, fmt: str = WHY) -> int:
    if not get_format(fmt).contents:
        return 0
    rows = len(contents_lines(pages, 1, fmt))
    return max(1, math.ceil(rows / _per_contents_page(live_h)))


def page_count_for(spec: KdpSpec, trim: TrimSize, pages_or_count: tuple[WhyPage, ...] | int,
                   paper: PaperType, fmt: str = WHY) -> tuple[int, int, int]:
    """(total pages, contents pages, "Your turn" pages added to reach the paper's minimum and an even count)."""
    live_h = (trim.height_in - 1.0) * PT
    if isinstance(pages_or_count, int):
        count = pages_or_count
        contents_pages = max(1, math.ceil(count * 1.15 / _per_contents_page(live_h))) if get_format(fmt).contents \
            else 0
    else:
        count = len(pages_or_count)
        contents_pages = contents_page_count(pages_or_count, live_h, fmt)
    pages = FRONT_PAGES + contents_pages + count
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
    layouts: list[PageLayout]  # one per page of the book's own content, in order
    contents_pages: int


def _title_ops(content: WhyContent, w: float, h: float, family: FontFamily,
               picture: Picture | None = None) -> list[Op]:
    color = header_color(content.palette, 0)
    ops: list[Op] = [Box(0, h * 0.12, w, h * 0.3, color, radius=16)]
    ink = text_on(color)
    lines, size, _ = _fit(content.title, family, "display", w * 0.86, h * 0.2, 36, 18, 1.12)
    if family.display:
        lines = balanced(content.title, _font(family, "display"), size, lines, w * 0.86)
    block = len(lines) * size * 1.12
    _text_block(ops, lines, w * 0.07, h * 0.12 + (h * 0.3 - block) / 2, size, "display", ink, 1.12, "center", w * 0.86)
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
        ops.append(Badge(w / 2, h * 0.7, 36, color, get_format(content.fmt).mark, ink))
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
        ops.append(Words(0, 26, "What's inside", 24, "display", shade(color, 0.2)))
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
    """Write the print interior: title page, copyright page, contents (if the format has them), one page for each
    question, lesson or fact, and "Your turn" pages up to the paper's minimum. ``pictures`` maps a picture's file
    name to its bytes (the cover picture's too)."""
    book = get_format(content.fmt)
    if not content.pages:
        raise ValueError("The book has no pages yet.")
    if len(content.pages) > book.max_pages:
        raise ValueError(f"A {get_kind(book.key).name} can have up to {book.max_pages} {book.many}.")
    ages = get_ages(content.ages)
    live_h = (trim.height_in - 1.0) * PT
    total, contents_n, padding = page_count_for(spec, trim, content.pages, paper, content.fmt)
    width, height = trim.width_in * PT, trim.height_in * PT
    register_reportlab(family)
    path.parent.mkdir(parents=True, exist_ok=True)
    c = Canvas(str(path), pagesize=(width, height), pageCompression=1, initialFontName=family.rl_name(),
               invariant=1)
    c.setTitle(content.title)
    c.setAuthor(content.author)
    c.setSubject(content.subtitle or content.title)
    c.setCreator("KDP Autopilot AI page book maker")
    colors = topic_colors(content.pages, content.palette)
    first_page = FRONT_PAGES + contents_n + 1
    rows = contents_lines(content.pages, first_page, content.fmt)
    per_page = _per_contents_page(live_h)
    out_of_bounds: list[int] = []
    layouts: list[PageLayout] = []

    def emit(page_no: int, ops: list[Op], picture: bytes | None = None) -> None:
        left, top, w, h = _live(spec, trim, total, page_no)
        x0, y0, x1, y1 = _ops_bounds(ops)
        if x0 < -0.5 or y0 < -0.5 or x1 > w + 0.5 or y1 > h + 0.5:
            out_of_bounds.append(page_no)
        draw_pdf(c, ops, left, top, height, family, picture, grey=content.grey)
        c.showPage()

    page_no = 1
    _, _, w, h = _live(spec, trim, total, page_no)
    title_picture = next((p.picture for p in content.pages if p.picture and p.picture.name in pictures), None)
    if title_picture is None and content.cover_picture is not None and content.cover_picture.name in pictures:
        title_picture = content.cover_picture
    emit(page_no, _title_ops(content, w, h, family, title_picture),
         pictures.get(title_picture.name) if title_picture else None)
    page_no += 1
    emit(page_no, _copyright_ops(content, w, h, family))
    page_no += 1
    for i in range(contents_n):
        chunk = rows[i * per_page:(i + 1) * per_page] or [("topic", "", None)]
        emit(page_no, _contents_ops(chunk, w, family, colors[0], first=i == 0))
        page_no += 1
    for index, page in enumerate(content.pages):
        _, _, w, h = _live(spec, trim, total, page_no)
        layout = layout_page(page, w, h, ages=ages, color=colors[index], family=family, page_no=page_no,
                             fmt=content.fmt)
        layouts.append(layout)
        picture = pictures.get(page.picture.name) if page.picture else None
        emit(page_no, layout.ops, picture)
        page_no += 1
    while page_no <= total:
        _, _, w, h = _live(spec, trim, total, page_no)
        emit(page_no, your_turn_layout(w, h, color=colors[page_no % len(colors)], family=family, page_no=page_no,
                                       fmt=content.fmt).ops)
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

COLLAGE_MARGIN = 0.07  # of the front cover's width, on each side
COLLAGE_GAP = 0.025
SINGLE_TILE = 0.70  # one picture fills this share of the front cover's width


def collage_tile_width(width: float, count: int) -> float:
    """Width of one picture's tile on the front cover (in the unit of ``width``) for ``count`` pictures."""
    if count <= 1:
        return width * SINGLE_TILE
    return (width - 2 * width * COLLAGE_MARGIN - width * COLLAGE_GAP) / 2


def collage_png(pictures: list[bytes], width_px: int, height_px: int, background: str) -> bytes:
    """The front cover's art: one picture, or up to six of the book's pictures in tiles, below the title band."""
    canvas = Image.new("RGB", (width_px, height_px), background)
    if pictures:
        chosen = pictures[:6]
        cols = 2 if len(chosen) > 1 else 1
        rows = math.ceil(len(chosen) / cols)
        top, bottom = int(height_px * 0.38), int(height_px * 0.9)
        gap = int(width_px * COLLAGE_GAP)
        tile_w = int(collage_tile_width(width_px, len(chosen)))
        tile_h = min((bottom - top - (rows - 1) * gap) // rows, int(tile_w / PICTURE_RATIO * 1.05))
        used_h = rows * tile_h + (rows - 1) * gap
        y = top + (bottom - top - used_h) // 2
        margin = int(width_px * COLLAGE_MARGIN)
        for r in range(rows):
            row = chosen[r * cols:(r + 1) * cols]
            x = margin if len(row) == cols and cols > 1 else (width_px - tile_w) // 2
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
