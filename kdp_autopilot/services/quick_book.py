"""The simple "Create a book" path: few steps, few copy-paste rounds.

The Book Factory asks for each planning stage on its own (concepts, titles,
reader, table of contents, briefs) and then one chapter at a time. That gives
the owner full control but needs many rounds of copying prompts into Claude.
This module offers the same result in fewer, larger steps, and stores it with
the same models and checks, so every advanced page keeps working on it:

1. ``start_book``: start from a topic or an existing niche. A niche with no
   usable market score may be used when the owner says so (audited).
2. ``plan_request`` / ``apply_plan``: ONE prompt returns the whole plan
   (concept, title, reader, table of contents and chapter briefs).
3. ``chapters_request`` / ``apply_chapters``: several chapters per prompt.
   Each chapter found in the answer is checked and saved on its own; a
   chapter cut off at the end of an answer is kept apart, and the next round
   asks only for the rest of it.
4. ``approve_text``: save a manuscript version and record the owner's
   content approval.
   Between 3 and 4 the text is edited and checked (``services.editorial``).
5. ``make_files``: a cover from a simple style and the book files (interior
   PDF, paperback cover PDF, DOCX, EPUB, Kindle cover).

Nothing here publishes or uploads anything. Publication approval stays in the
Publishing Manager, behind the owner password.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from kdp_autopilot.ai.base import GenerationRequest, GenerationResult, ProviderKind
from kdp_autopilot.bookcraft import kinds as bk
from kdp_autopilot.bookcraft import notes as nt
from kdp_autopilot.bookcraft import plan as bp
from kdp_autopilot.bookcraft import prompts as cp
from kdp_autopilot.db.models import BookIdea, Chapter, GenerationRecord, Niche, Project
from kdp_autopilot.domain.enums import (
    BOOK_TYPE_LABELS,
    BookType,
    CheckStatus,
    CoverTemplate,
    GenerationStage,
    GenerationStatus,
    PaperType,
    Recommendation,
    ScoreStatus,
)
from kdp_autopilot.factory import prompts
from kdp_autopilot.factory.guards import check_text, check_titles, is_stand_in
from kdp_autopilot.factory.parsing import ParseError, describe_validation_error, extract_json
from kdp_autopilot.factory.schemas import Concept, Outline, ReaderProfile, TitleCandidate
from kdp_autopilot.makers.covers.fronts import layouts_for
from kdp_autopilot.production import layouts
from kdp_autopilot.production.cover import CoverDesign
from kdp_autopilot.production.fonts import FIRA, LORA, FontFamily
from kdp_autopilot.quality.page_check import missing_characters
from kdp_autopilot.research.verdict import short_result
from kdp_autopilot.services import book_factory as bf
from kdp_autopilot.services import craft as cr
from kdp_autopilot.services import manuscripts as ms
from kdp_autopilot.services import production as prod
from kdp_autopilot.services import research
from kdp_autopilot.services import templates as tpl
from kdp_autopilot.services.audit import record_audit
from kdp_autopilot.services.opportunities import load_result

OWNER = "owner"
PLAN_NOTE = "Whole book plan from the Create a book page"
MIN_CHAPTERS, MAX_CHAPTERS = 3, 30
MIN_WORDS, MAX_WORDS = 300, 6000
WORDS_PER_ANSWER = 5000  # a comfortable amount of text for one Claude chat answer


class QuickBookError(ValueError):
    """A step was refused. The message is written for the owner."""


# --- book length presets ----------------------------------------------------------------------

@dataclass(frozen=True)
class LengthPreset:
    key: str
    label: str
    chapters: int
    words: int


LENGTHS: tuple[LengthPreset, ...] = (
    LengthPreset("short", "Short: 8 chapters of about 1,200 words (about 60 pages)", 8, 1200),
    LengthPreset("standard", "Standard: 10 chapters of about 1,800 words (about 100 pages)", 10, 1800),
    LengthPreset("long", "Long: 14 chapters of about 2,500 words (about 190 pages)", 14, 2500),
)


def length_preset(key: str) -> LengthPreset:
    for preset in LENGTHS:
        if preset.key == key:
            return preset
    raise QuickBookError(f"Unknown book length '{key}'.")


def most_per_answer(words_per_chapter: int | None) -> int:
    """The most chapters one prompt may ask for: 5, or a whole picture story when its pages hold only a few words."""
    return 30 if 0 < (words_per_chapter or 1800) <= 150 else 5


def chapters_per_answer(words_per_chapter: int | None) -> int:
    """How many chapters to ask for in one prompt, so one answer stays a comfortable length."""
    words = words_per_chapter or 1800
    return max(1, min(most_per_answer(words), WORDS_PER_ANSWER // max(words, 1)))


# --- step 1: start ----------------------------------------------------------------------------

@dataclass(frozen=True)
class TopicStatus:
    """What the market research says about a niche, in plain words."""

    niche_id: int | None
    name: str
    scored: bool
    overall: float | None = None
    recommendation: Recommendation | None = None
    verdict: str = "Not scored yet"  # in a few words

    @property
    def not_recommended(self) -> bool:
        return self.scored and self.recommendation == Recommendation.NOT_RECOMMENDED

    def describe(self) -> str:
        if not self.scored:
            return ("This topic has no market score yet, so the app can't say how well it may sell. "
                    "You can still write the book.")
        return f"Market score {self.overall:.0f} out of 100. Verdict: {self.verdict[0].lower()}{self.verdict[1:]}."


def topic_status(session: Session, niche_id: int) -> TopicStatus:
    niche = research.get_niche(session, niche_id)
    score = bf.latest_score(session, niche_id)
    if score is None or score.status != ScoreStatus.SCORED:
        return TopicStatus(niche.id, niche.name, False)
    result = load_result(score)
    return TopicStatus(niche.id, niche.name, True, score.overall_score, result.recommendation, short_result(result))


def find_niche(session: Session, name: str) -> Niche | None:
    name = " ".join((name or "").split())
    if not name:
        return None
    return session.scalar(select(Niche).where(func.lower(Niche.name) == name.lower()))


def start_book(session: Session, *, niche_id: int | None = None, topic: str | None = None,
               description: str | None = None, accept_unscored: bool = False,
               accept_not_recommended: bool = False, actor: str = OWNER) -> Project:
    """Start a book project from an existing niche or a new topic (which becomes a niche)."""
    if niche_id is None:
        topic = " ".join((topic or "").split())
        if not 2 <= len(topic) <= 200:
            raise QuickBookError("Type what the book is about (2 to 200 characters), or pick a saved topic.")
        niche = find_niche(session, topic)
        if niche is None:
            try:
                niche = research.create_niche(session, topic, description, actor=actor)
            except research.ResearchError as exc:
                raise QuickBookError(str(exc)) from None
        niche_id = niche.id
    status = topic_status(session, niche_id)
    if not status.scored and not accept_unscored:
        raise QuickBookError("This topic has no market score. Tick the box to start without one.")
    if status.not_recommended and not accept_not_recommended:
        raise QuickBookError("The market research scores this topic NOT RECOMMENDED. Tick the box to go ahead anyway.")
    try:
        return bf.create_project(session, niche_id, accept_not_recommended=accept_not_recommended,
                                 accept_unscored=accept_unscored, actor=actor)
    except bf.FactoryError as exc:
        raise QuickBookError(str(exc)) from None


# --- where a book stands ----------------------------------------------------------------------

STEP_START, STEP_PLAN, STEP_WRITE, STEP_APPROVE, STEP_FILES, STEP_DONE = range(6)
STEP_NAMES = ("Choose a topic", "Plan the book", "Write the chapters", "Read and approve", "Make the book files",
              "Get it ready for KDP")


@dataclass
class BookProgress:
    project_id: str
    title: str | None
    subtitle: str | None
    chapters_total: int
    chapters_written: int
    failing_chapters: list[str]
    approved_version_id: int | None
    approved_version_no: int | None
    text_changed_since_approval: bool
    build_id: int | None
    step: int
    words: int = 0
    unwritten: list[tuple[int, int, str]] = field(default_factory=list)  # (chapter id, position, title)

    @property
    def percent(self) -> float:
        return self.step / STEP_DONE


def progress(session: Session, project_id: str) -> BookProgress:
    project = bf.get_project(session, project_id)
    m = project.manuscript
    state = ms.current_state(session, m)
    unwritten = [(e["chapter_id"], e["position"], e["title"]) for e in state.chapters if not e["revision_id"]]
    newest = ms.latest_version(session, m.id)
    approved = newest if newest is not None and newest.locked_at is not None else None
    changed = approved is not None and approved.content_hash != state.content_hash
    build = prod.latest_build(session, approved.id) if approved is not None else None
    planned = bool(m.title and m.chapters and all(c.target_words for c in m.chapters))
    if not planned:
        step = STEP_PLAN
    elif unwritten:
        step = STEP_WRITE
    elif approved is None or changed:
        step = STEP_APPROVE
    elif build is None:
        step = STEP_FILES
    else:
        step = STEP_DONE
    return BookProgress(project.id, m.title, m.subtitle, len(state.chapters), len(state.chapters) - len(unwritten),
                        state.failing_chapters, approved.id if approved else None,
                        approved.version_no if approved else None, changed, build.id if build else None, step,
                        state.word_count, unwritten)


# --- step 2: the whole plan in one answer -----------------------------------------------------

def _clean(value: str) -> str:
    return " ".join(str(value).split())


class _Loose(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)


class PlanChapter(_Loose):
    title: str = Field(min_length=2, max_length=200)
    summary: str = Field(min_length=10, max_length=2000)
    key_points: list[str] = Field(default_factory=list, max_length=15)
    purpose: str | None = Field(default=None, max_length=2000)
    points_to_cover: list[str] = Field(default_factory=list, max_length=20)
    activities: list[str] = Field(default_factory=list, max_length=15)
    target_words: int | None = Field(default=None, ge=5, le=20_000)

    @field_validator("key_points", "points_to_cover", "activities", mode="before")
    @classmethod
    def _items(cls, value: object) -> list[str]:
        if value is None:
            return []
        if isinstance(value, str):
            value = [value]
        return [_clean(v) for v in value if isinstance(v, str) and v.strip()]


class PlanReader(_Loose):
    target_reader: str = Field(min_length=10, max_length=2000)
    reader_needs: list[str] = Field(default_factory=list)
    learning_outcomes: list[str] = Field(default_factory=list)
    reading_level: str = "general adult"
    age_range: str | None = None
    tone: str = "clear and friendly"


class BookPlan(_Loose):
    book_type: BookType
    title: str = Field(min_length=2, max_length=200)
    subtitle: str | None = Field(default=None, max_length=250)
    premise: str = Field(min_length=20, max_length=2000)
    angle: str = Field(min_length=10, max_length=1500)
    reader: PlanReader
    chapters: list[PlanChapter] = Field(min_length=2, max_length=60)

    @field_validator("book_type", mode="before")
    @classmethod
    def _book_type(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip().upper().replace(" ", "_").replace("-", "_")
        return value

    @model_validator(mode="after")
    def _distinct(self) -> "BookPlan":
        titles = [c.title.lower() for c in self.chapters]
        if len(set(titles)) != len(titles):
            raise ValueError("two chapters have the same title")
        return self


@dataclass(frozen=True)
class PlanOptions:
    chapters: int = 10
    words_per_chapter: int = 1800
    book_type: BookType | None = None
    notes: str | None = None
    template: str | None = None  # a key of services/templates.TEMPLATES, or None for a free structure
    # v0.37
    kind: str | None = None  # a key of bookcraft.kinds.KINDS; None lets Claude choose, or follows the book type
    style: str | None = None  # the way of writing, in words
    depth: str = "usual"  # a key of bookcraft.prompts.DEPTHS
    audience: str | None = None  # who it is for, in the owner's words

    @property
    def spec(self) -> bk.WrittenKind | None:
        if self.kind:
            return bk.get(self.kind)
        return bk.for_type(self.book_type) if self.book_type else None

    def checked(self) -> "PlanOptions":
        try:
            spec = self.spec
        except ValueError as exc:
            raise QuickBookError(str(exc)) from None
        fewest = 10 if spec is not None and spec.key == "childrens" else MIN_WORDS
        if not MIN_CHAPTERS <= self.chapters <= MAX_CHAPTERS:
            raise QuickBookError(f"Choose between {MIN_CHAPTERS} and {MAX_CHAPTERS} chapters.")
        if not fewest <= self.words_per_chapter <= MAX_WORDS:
            raise QuickBookError(f"Choose between {fewest:,} and {MAX_WORDS:,} words per chapter.")
        if self.depth not in cp.DEPTHS:
            raise QuickBookError("Choose how deep the book goes from the list.")
        notes = " ".join((self.notes or "").split())[:1000] or None
        try:
            chosen = tpl.template(self.template)
        except ValueError as exc:
            raise QuickBookError(str(exc)) from None
        book_type = (bk.get(self.kind).base if self.kind else self.book_type) or (chosen.book_type if chosen else None)
        return PlanOptions(self.chapters, self.words_per_chapter, book_type, notes, self.template, self.kind,
                           " ".join((self.style or "").split())[:200] or None, self.depth,
                           " ".join((self.audience or "").split())[:300] or None)

    @property
    def way_of_writing(self) -> str:
        """Style and depth in one line, kept with the book and sent with every chapter."""
        return " ".join(x for x in (self.style or "", cp.DEPTHS[self.depth][1]) if x)


def plan_request(session: Session, project_id: str, options: PlanOptions) -> GenerationRequest:
    """One self-contained prompt that returns the whole plan of the book."""
    options = options.checked()
    project = bf.get_project(session, project_id)
    ctx = bf.build_context(session, project)
    spec = options.spec
    word = spec.chapter_word if spec else "chapter"
    types = ", ".join(f"{b.value} ({BOOK_TYPE_LABELS[b]})" for b in BookType)
    if options.book_type is not None:
        type_line = f"Book type: {options.book_type.value} ({BOOK_TYPE_LABELS[options.book_type]})."
    else:
        type_line = f"Book type: choose the one that suits the topic best, from: {types}."
    example = {
        "kind": spec.key if spec else "the key of the kind of book you chose",
        "book_type": options.book_type.value if options.book_type else "one of the book types above",
        "title": "the book's title",
        "subtitle": "who it is for and what they get",
        "premise": "2-4 sentences: what the book is and what the reader gets",
        "angle": "what makes it clearly different from the existing books and genuinely useful",
        "reader": {
            "target_reader": "a specific description of the reader and their situation",
            "reader_needs": ["need 1", "need 2", "need 3"],
            "learning_outcomes": (["what the reader should feel, wonder about or remember"] if spec is not None and spec.fiction
                                  else ["By the end, the reader can ...", "...", "..."]),
            "reading_level": "for example: general adult",
            "age_range": "for children's books, for example 4-7; otherwise null",
            "tone": "for example: warm, practical, encouraging",
        },
        "chapters": [{
            "title": "chapter title",
            "summary": "2-3 sentences",
            "key_points": ["point", "point"],
            "purpose": "what this chapter does for the reader",
            "points_to_cover": ["specific point", "specific point", "specific point"],
            "activities": ["exercise, checklist or example to include (may be empty)"],
            "target_words": options.words_per_chapter,
        } | bp.chapter_example(spec)],
    } | bp.extras_example(spec)
    extra = f"\nThe author's own wishes for this book: {options.notes}\n" if options.notes else ""
    if options.audience:
        extra += f"\nReaders the author has in mind: {options.audience}\n"
    if options.way_of_writing:
        extra += f"\nWay of writing the author chose: {options.way_of_writing}\n"
    chosen = tpl.template(options.template)
    if chosen is not None:
        extra += "\n" + chosen.plan_guidance() + "\nWhere the template and the advice for this kind of book differ, follow the template.\n"
    prompt = f"""Task: plan a complete, original book in one go.

{prompts._niche_section(ctx)}
{extra}
{cp.planning(spec)}

{type_line}
Length: exactly {options.chapters} chapters of about {options.words_per_chapter:,} words each{f' (a "chapter" here is one {word} of the book)' if word != "chapter" else ''}.

Give: one clear concept, an original title and subtitle (honest, no guarantees, no trademarks, clearly different from the existing titles listed), the target reader with 3-6 needs and 3-8 concrete outcomes, and a table of contents in which each chapter builds on the last, with a writing brief for every chapter. Give a title a buyer would remember. Use a structure that suits the kind of book. Do not include front matter (title page, copyright, contents) or back matter as chapters, except an answer section where this kind of book asks for one. Points to cover must be specific enough that two writers would write about the same things.

Reply with one JSON object only, in this shape, with exactly {options.chapters} items in "chapters":
{prompts._json_block(example)}"""
    return GenerationRequest("BOOK_PLAN", prompts.SYSTEM_RULES, prompt, max_output_tokens=12_000)


def _plan_problems(plan: BookPlan, competitor_titles: list[str], authors: list[str], text: str) -> list[str]:
    names = [plan.title, f"{plan.title} {plan.subtitle or ''}"] + [c.title for c in plan.chapters
                                                                    if len(c.title.split()) >= 3]
    findings = check_titles(names, competitor_titles) + check_text(text, competitor_authors=authors)
    return [f.message for f in findings if f.blocking]


def apply_plan(session: Session, project_id: str, request: GenerationRequest, answer: str, *,
               provider: ProviderKind = ProviderKind.MANUAL_CLAUDE, model: str | None = None,
               options: PlanOptions | None = None, actor: str = OWNER) -> GenerationRecord:
    """Check the whole plan and store it as the book's concept, title, reader, chapters and briefs.

    Raises QuickBookError with a plain reason when the answer can't be used;
    nothing is stored then.
    """
    answer = (answer or "").strip()
    if not answer:
        raise QuickBookError("Paste Claude's answer first; the box is empty.")
    project = bf.get_project(session, project_id)
    m = project.manuscript
    if bf.writing_started(session, m):
        raise QuickBookError("Chapters of this book are already written, so its plan can't be replaced. "
                             "Start a new book, or change chapters in the Manuscript Editor.")
    try:
        data = extract_json(answer)
    except ParseError as exc:
        raise QuickBookError(f"{exc} Copy Claude's whole answer, including the opening {{ and closing }}.") from None
    if not isinstance(data, dict):
        raise QuickBookError("The answer's JSON must be an object. Ask Claude again with the same prompt.")
    try:
        named = options.kind if options and options.kind else bk.parse(data.get("kind"))
        if named and not isinstance(data.get("book_type"), str) or (options and options.kind):
            data["book_type"] = bk.get(named).base.value
        plan = BookPlan.model_validate(data)
        concept = Concept(working_title=plan.title, premise=_pad(plan.premise, 30), target_reader=plan.reader.target_reader,
                          angle=_pad(plan.angle, 20), book_type=plan.book_type)
        title = TitleCandidate(title=plan.title, subtitle=plan.subtitle)
        default_words = options.words_per_chapter if options else 1800
        reader = ReaderProfile(
            target_reader=_pad(plan.reader.target_reader, 20),
            reader_needs=_at_least(plan.reader.reader_needs, 2, [c.summary[:300] for c in plan.chapters]),
            learning_outcomes=_at_least(plan.reader.learning_outcomes, 3, [
                *(plan.reader.reader_needs if named and bk.get(named).fiction else []), *(c.title for c in plan.chapters)]),
            reading_level=plan.reader.reading_level or "general adult", age_range=plan.reader.age_range or None,
            tone=plan.reader.tone or "clear and friendly")
        outline = Outline(chapters=[{"title": c.title, "summary": _pad(c.summary, 20),
                                     "key_points": c.key_points or c.points_to_cover or [c.title]}
                                    for c in plan.chapters])
    except ValidationError as exc:
        raise QuickBookError("The answer does not match the plan format: " + describe_validation_error(exc)
                             + ". Ask Claude again with the same prompt.") from None
    competitors = bf._competitors(session, project.niche_id)
    problems = _plan_problems(plan, [c.title for c in competitors], sorted({c.author for c in competitors if c.author}),
                              answer)
    if problems:
        raise QuickBookError("The plan was refused because it " + "; it ".join(problems[:4])
                             + ". Ask Claude again, or add a note asking for a clearly different title.")

    # Replace an unused earlier table of contents (no chapter has text yet).
    old_ids = [c.id for c in m.chapters]
    if old_ids:
        used = session.scalar(select(GenerationRecord.id).where(GenerationRecord.chapter_id.in_(old_ids)).limit(1))
        if used is not None:
            raise QuickBookError("Chapters of the current plan were already requested from the AI, so the plan "
                                 "can't be replaced. Start a new book instead.")
        session.execute(delete(Chapter).where(Chapter.id.in_(old_ids)))
        session.expire(m, ["chapters"])

    record = GenerationRecord(
        project_id=project.id, stage=GenerationStage.OUTLINE, provider=provider.value,
        model=(model or ("claude (manual)" if provider == ProviderKind.MANUAL_CLAUDE else None)),
        status=GenerationStatus.COMPLETED, system_text=request.system, prompt_text=request.prompt,
        response_text=answer, parsed_json=outline.model_dump_json(), warnings_json=json.dumps([PLAN_NOTE]),
        completed_at=bf._now(),
    )
    session.add(record)
    session.flush()

    for idea in project.ideas:
        idea.selected = False
    session.flush()
    idea = BookIdea(project_id=project.id, generation_id=record.id, position=1,
                    working_title=concept.working_title, premise=concept.premise,
                    target_reader=concept.target_reader, angle=concept.angle, book_type=concept.book_type,
                    estimated_pages=None, selected=True)
    session.add(idea)
    session.flush()
    m.concept_id = idea.id
    project.book_type = concept.book_type
    m.title, m.subtitle = title.title, title.subtitle
    project.working_title = title.title
    bf._store_reader(m, reader)
    for pos, (item, source) in enumerate(zip(outline.chapters, plan.chapters, strict=True), 1):
        session.add(Chapter(
            manuscript_id=m.id, position=pos, title=item.title, summary=item.summary,
            key_points_json=json.dumps(item.key_points),
            brief_purpose=_pad(source.purpose or source.summary, 20),
            brief_points_json=json.dumps(source.points_to_cover or item.key_points),
            brief_activities_json=json.dumps(source.activities),
            target_words=source.target_words or default_words,
        ))
    session.flush()
    session.expire(m, ["chapters"])
    session.expire(project, ["ideas"])
    if options is not None:
        tpl.set_template(session, project.id, options.template, actor=actor)
    if named:
        # The app's own prompt always asks for the kind. A plan without one is stored as plans were before v0.37.
        spec = bk.get(named)
        ids = [c.id for c in m.chapters]
        craft = bp.read_extras(spec, data, list(zip(ids, [c if isinstance(c, dict) else {} for c in data["chapters"]])),
                               style=options.checked().way_of_writing if options else "")
        cr.save(session, project.id, craft, actor=actor, what="planned")
    record_audit(session, "book_plan_accepted", actor=actor, entity_type="project", entity_id=project.id,
                 details={"generation_id": record.id, "title": title.title, "chapters": len(outline.chapters),
                          "book_type": concept.book_type.value, "kind": named, "provider": provider.value,
                          "replaced_chapters": len(old_ids)})
    return record


def _at_least(items: list[str], fewest: int, more: list[str]) -> list[str]:
    """The items, filled up from ``more`` when Claude gave fewer than the book record needs."""
    return items if len(items) >= fewest else (items + [x for x in more if x and x not in items])[:fewest]


def _pad(text: str, minimum: int) -> str:
    """Short but real text is kept; a field shorter than the stored minimum gets a neutral ending."""
    text = _clean(text or "")
    if len(text) >= minimum:
        return text
    return (text + " " + "(see the chapter plan)").strip()[: max(minimum, len(text) + 24)]


# --- step 3: chapters, several per answer ------------------------------------------------------

_FENCE_OPEN = re.compile(r"^\s*```[a-zA-Z0-9_-]*\s*$")
_HEADING = re.compile(r"^#\s+(.+?)\s*#*\s*$")
_CHATTER_START = re.compile(
    r"^(here(?:'s| is| are)\b|sure\b|certainly\b|of course\b|absolutely\b|below (?:is|are)\b|i(?:'ve| have) "
    r"written\b|great\b|okay\b|ok\b)", re.I)
_CHATTER_END = re.compile(
    r"^(would you like|let me know|shall i|should i|i hope\b|i can (?:also|continue|write)|want me to|if you(?:'d| "
    r"would)? like|feel free|next,? i|i'?ll (?:continue|write)|ready for (?:the )?next|end of (?:chapter|part))",
    re.I)
_TERMINAL = ".!?\"')*_:”’]"


def clean_answer(text: str) -> str:
    """Remove what a chat assistant adds around book text: code fences, a lead-in line and a sign-off."""
    lines = (text or "").replace("\r\n", "\n").strip().split("\n")
    # A whole answer wrapped in one ``` fence.
    if lines and _FENCE_OPEN.match(lines[0]):
        lines = lines[1:]
        while lines and not lines[-1].strip():
            lines.pop()
        if lines and lines[-1].strip() == "```":
            lines.pop()
    # Lead-in before the first heading ("Here are chapters 1 to 3:").
    first_heading = next((i for i, line in enumerate(lines) if _HEADING.match(line.strip())), None)
    if first_heading:
        lead = [line for line in lines[:first_heading] if line.strip()]
        if len(lead) <= 3 and all(len(line) < 300 for line in lead) and (
                not lead or any(_CHATTER_START.match(line.strip()) for line in lead) or len(lead) == 1):
            lines = lines[first_heading:]
    # Sign-off after the text ("Would you like me to continue?"), possibly after a --- rule.
    while lines:
        last = lines[-1].strip()
        if not last or last in ("---", "***", "___", "```"):
            lines.pop()
            continue
        if _CHATTER_END.match(last.lstrip("*_ ")):
            lines.pop()
            continue
        break
    return "\n".join(lines).strip()


def _norm_title(text: str) -> str:
    text = text.lower()
    text = re.sub(r"^(?:chapter|part|unit|section)\s+[0-9ivxlc]+\s*[:.\-–—]?\s*", "", text)
    text = re.sub(r"^[0-9]+\s*[:.\-–—)]\s*", "", text)
    return " ".join(re.sub(r"[^a-z0-9 ]+", " ", text).split())


def _title_match(heading: str, title: str) -> float:
    a, b = _norm_title(heading), _norm_title(title)
    if not a or not b:
        return 0.0
    if a == b or (len(b) >= 8 and b in a) or (len(a) >= 8 and a in b):
        return 1.0
    return SequenceMatcher(None, a, b).ratio()


def split_chapters(text: str, expected: list[tuple[int, str]], others: list[str] | None = None) -> dict[int, str]:
    """Find each expected chapter (id, title) in an answer. Returns {chapter id: chapter text}.

    A chapter starts at a top-level ``# heading`` that matches its title
    ("# Chapter 2: Title" and "# 2. Title" match too). When only one chapter
    was asked for, the whole answer is that chapter. A heading that matches one
    of ``others`` (the book's chapters that were not asked for) ends the chapter
    before it, so an extra chapter in the answer is left out instead of being
    glued onto the previous one.
    """
    text = clean_answer(text)
    if not text:
        return {}
    lines = text.split("\n")
    starts: list[tuple[int, int]] = []  # (line index, chapter id)
    stops: list[int] = []  # headings of chapters that were not asked for
    used: set[int] = set()
    for i, line in enumerate(lines):
        match = _HEADING.match(line.strip())
        if not match:
            continue
        best, score = None, 0.0
        for cid, title in expected:
            if cid in used:
                continue
            ratio = _title_match(match.group(1), title)
            if ratio > score:
                best, score = cid, ratio
        if best is not None and score >= 0.72:
            starts.append((i, best))
            used.add(best)
        elif others and max(_title_match(match.group(1), t) for t in others) >= 0.72:
            stops.append(i)
    if not starts:
        if len(expected) == 1:
            cid, title = expected[0]
            body = text if _HEADING.match(lines[0].strip()) else f"# {title}\n\n{text}"
            return {cid: body}
        return {}
    titles = dict(expected)
    out: dict[int, str] = {}
    bounds = sorted([i for i, _ in starts] + stops)
    for i, cid in starts:
        end = next((b for b in bounds if b > i), len(lines))
        chunk = "\n".join(lines[i:end]).strip()
        chunk_lines = chunk.split("\n")
        chunk_lines[0] = f"# {titles[cid]}"  # use the planned title as the chapter heading
        out[cid] = clean_answer("\n".join(chunk_lines))
    return out


def next_chapter_ids(session: Session, project_id: str, count: int) -> list[int]:
    project = bf.get_project(session, project_id)
    ids = [c.id for c in project.manuscript.chapters if ms.latest_revision(session, c.id) is None]
    return ids[:max(1, count)]


def chapters_request(session: Session, project_id: str, chapter_ids: list[int],
                     redo: dict[int, list[str]] | None = None) -> GenerationRequest:
    """One prompt asking for one or more chapters in a row, each under its own # heading.

    ``redo`` maps chapter ids to the failing checks of an earlier draft, so Claude is told what to fix when a
    chapter is asked for again (for example because the first answer was far too short).
    """
    if not chapter_ids:
        raise QuickBookError("Every chapter already has text.")
    project = bf.get_project(session, project_id)
    m = project.manuscript
    if not m.chapters or not m.title:
        raise QuickBookError("Plan the book first.")
    ctx = bf.build_context(session, project)
    chosen = [c for c in m.chapters if c.id in set(chapter_ids)]
    if len(chosen) != len(set(chapter_ids)):
        raise QuickBookError("Choose chapters of this book.")
    craft = cr.craft_for(session, project)
    spec = craft.spec
    redo = redo or {}
    parts = {cid: text for cid, text in cr.parts(session, project_id).items() if cid not in redo}
    first = min(c.position for c in chosen)
    earlier = "\n".join(f"- {c.title}" for c in m.chapters if c.position < first) or "- this is the first chapter"
    before = cr.story_so_far(session, project, first)
    briefs = []
    for c in chosen:
        if c.id in parts:
            briefs.append(cp.continue_request(spec, c.title, parts[c.id], c.target_words))
            continue
        info = bf.chapter_dict(c)
        points = "\n".join(f"  - {p}" for p in info.get("points") or []) or "  - follow the summary"
        activities = "\n".join(f"  - {a}" for a in info.get("activities") or []) or "  - none required"
        extras = cp.chapter_extras(spec, craft.chapter(c.id))
        briefs.append(f"Chapter {c.position}: {c.title}\nPurpose: {info.get('purpose') or c.summary}\n"
                      f"Points to cover:\n{points}\nActivities, exercises or examples:\n{activities}\n"
                      + (f"{extras}\n" if extras else "")
                      + f"Target length: about {c.target_words or 1500:,} words."
                      + (f"\nAn earlier draft of this chapter was not usable ({'; '.join(redo[c.id])}). Write it again "
                         f"from the start, in full, at the target length." if redo.get(c.id) else ""))
    after = next((c for c in m.chapters if c.position == max(x.position for x in chosen) + 1), None)
    headings = "\n".join(f"# {c.title}" for c in chosen)
    book_template = tpl.template_for(session, project_id)
    structure = f"\n{cp.writing(spec)}\n"
    if book_template is not None:
        structure += (f"\n{book_template.chapter_guidance()}\nWhere this template and the advice for the kind of book differ, "
                      "follow the template.\n")
    from kdp_autopilot.services import claims as claims_svc
    from kdp_autopilot.services import writing
    if claims_svc.is_clinical(session, project_id) and not (book_template and book_template.clinical):
        structure += f"\n{tpl.CLINICAL_RULES}\n"
    if not spec.fiction:
        structure += f"\n{writing.sources_block(session)}\n"
    many = len(chosen) > 1
    what = (f"chapters {chosen[0].position} to {chosen[-1].position}" if many else f"chapter {chosen[0].position}")
    bible = cp.bible(craft)
    ending = previous_ending(session, project, first)
    whole = len(chosen) == len(m.chapters)
    form = ("Use ## for subheadings (never a single # inside a chapter) and end every chapter on a complete sentence. Put case "
            "studies, exercises, questions and answers under their own ## headings. Cite only the author's sources listed above, "
            "following rule 4.") if not spec.fiction else (
        "Write no subheadings, notes or comments inside a chapter, and end every chapter on a complete sentence.")
    last = ("Reply with the chapter text only, with nothing before or after it." if whole else
            f"Reply with the chapter text, then the notes for the app, and nothing else.\n{cp.notes_request(spec, [c.title for c in chosen])}")
    prompt = f"""Task: write {what} of this book in full.

{_about(ctx, spec)}
{bible}

Table of contents:
{prompts._toc(ctx)}

Chapters written before (do not repeat their material):
{earlier}
{before}
{ending}
{chr(10).join(briefs)}
{f'The next chapter is "{after.title}": leave its material for it.' if after else 'This is the end of the book.'}
{structure}
Write the finished text, ready for a reader, in Markdown. Start {'each chapter' if many else 'the chapter'} with its heading line exactly as shown here{' and write them in this order' if many else ''}:
{headings}
{form} {last}"""
    words = sum(c.target_words or 1500 for c in chosen)
    return GenerationRequest(GenerationStage.CHAPTER.value, prompts.SYSTEM_RULES, prompt,
                             max_output_tokens=min(32_000, words * 2 + 800))


def _about(ctx: prompts.BookContext, spec: bk.WrittenKind) -> str:
    """The book's own facts, with the exact kind instead of the broad type it is stored as."""
    text = re.sub(r"^Book type: .*$", f"Kind of book: {spec.label}", prompts._book_section(ctx), flags=re.M)
    return text.replace("Learning outcomes:", "What the reader should get from it:") if spec.fiction else text


def previous_ending(session: Session, project: Project, position: int) -> str:
    """The last words before a chapter, so the next one joins on (stories need it; other books only avoid repeating it)."""
    previous = next((c for c in project.manuscript.chapters if c.position == position - 1), None)
    revision = ms.latest_revision(session, previous.id) if previous is not None else None
    if revision is None:
        return ""
    ending = nt.edges(revision.content)[1]
    return f"The chapter before this one ends with these words (do not repeat them):\n\"{ending}\"\n" if ending else ""


@dataclass
class ChapterBatchResult:
    saved: list[str] = field(default_factory=list)
    refused: list[tuple[str, str]] = field(default_factory=list)  # (chapter title, reason)
    missing: list[str] = field(default_factory=list)
    cut_off: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def any_saved(self) -> bool:
        return bool(self.saved)


def _looks_cut_off(text: str) -> bool:
    body = text.rstrip()
    return not body or body[-1] not in _TERMINAL


PART_WORDS = 60  # fewer words than this are not worth keeping: the chapter is asked for from the start


def _continue(part: str, text: str) -> str:
    """The kept beginning with the new text; or the new text alone, when Claude started the chapter again."""
    def start(chapter: str) -> str:
        body = chapter.split("\n", 1)[1] if chapter.startswith("# ") and "\n" in chapter else chapter
        return " ".join(body.split())[:70].lower()
    return text if start(text) and start(text) == start(part) else cr.join_part(part, text)


def apply_chapters(session: Session, project_id: str, chapter_ids: list[int], request: GenerationRequest,
                   answer: str, *, provider: ProviderKind = ProviderKind.MANUAL_CLAUDE, model: str | None = None,
                   actor: str = OWNER, replace: bool = False) -> ChapterBatchResult:
    """Save every complete chapter found in one answer, each as its own checked revision.

    With ``replace`` a chapter that already has text gets the new text as a new revision (used to ask Claude
    again for a chapter that failed a check); otherwise chapters that already have text are left alone.
    """
    if not (answer or "").strip():
        raise QuickBookError("Paste Claude's answer first; the box is empty.")
    project = bf.get_project(session, project_id)
    chapters = {c.id: c for c in project.manuscript.chapters}
    wanted = [cid for cid in chapter_ids if cid in chapters]
    if not wanted:
        raise QuickBookError("Those chapters are not part of this book.")
    if ms.is_locked(session, project.manuscript.id):
        raise QuickBookError("This book's text is already approved. Change chapters in the Manuscript Editor.")
    expected = [(cid, chapters[cid].title) for cid in wanted]
    answer, chapter_notes = nt.split(answer)
    parts = cr.parts(session, project_id) if not replace else {}
    found = split_chapters(answer, expected, others=[c.title for cid, c in chapters.items() if cid not in wanted])
    result = ChapterBatchResult()
    if not found:
        raise QuickBookError("No chapter could be found in the answer. Each chapter must start with its heading "
                             "line, for example '# " + expected[0][1] + "'. Copy Claude's whole answer.")
    order = [cid for cid in wanted if cid in found]
    for cid in wanted:
        title = chapters[cid].title
        if cid not in found:
            result.missing.append(title)
            continue
        text = found[cid]
        if cid in parts:
            text = _continue(parts[cid], text)
        if cid == order[-1] and not chapter_notes and _looks_cut_off(text) and \
                len(text.split()) < (chapters[cid].target_words or 0) * 0.9:
            # The answer stopped partway. What was written is kept, and the next prompt asks only for the rest.
            result.cut_off.append(title)
            if len(text.split()) >= PART_WORDS and not check_text(text) and not replace:
                cr.save_part(session, project.id, cid, text)
            continue
        if ms.latest_revision(session, cid) is not None and not replace:
            continue
        record = GenerationRecord(
            project_id=project.id, stage=GenerationStage.CHAPTER, chapter_id=cid, provider=provider.value,
            model=model, status=GenerationStatus.AWAITING_RESPONSE, system_text=request.system,
            prompt_text=request.prompt,
        )
        session.add(record)
        session.flush()
        done = bf.complete_generation(session, record.id, GenerationResult(
            text=text, provider=provider, model=model or ("claude (manual)" if provider == ProviderKind.MANUAL_CLAUDE
                                                          else None)), actor=actor)
        if done.status == GenerationStatus.COMPLETED:
            result.saved.append(title)
            rev = ms.latest_revision(session, cid)
            cr.save_part(session, project.id, cid, None)
            if rev is not None:
                cr.save_note(session, project.id, cid, nt.complete(
                    nt.for_chapter(chapter_notes, chapters[cid].position, title), rev.content))
            if rev is not None and rev.validation_status == CheckStatus.FAIL:
                why = "; ".join(_failing(rev)) or "it fails a check"
                result.warnings.append(f"'{title}' was saved but needs fixing ({why}). You can ask Claude for it "
                                       f"again in step 4.")
        else:
            result.refused.append((title, done.error or "refused"))
    session.flush()
    return result


# --- step 4: approve the text -----------------------------------------------------------------

def _failing(rev) -> list[str]:
    """The failing checks of one chapter revision, in plain words."""
    return [f"{x['name']}: {x['detail']}" for x in json.loads(rev.validation_json or "[]")
            if x["status"] == CheckStatus.FAIL.value]


def chapter_problems(session: Session, project_id: str) -> list[tuple[int, str, list[str]]]:
    """Chapters whose latest text fails a structure check: (chapter id, title, failing check details)."""
    project = bf.get_project(session, project_id)
    out = []
    for c in project.manuscript.chapters:
        rev = ms.latest_revision(session, c.id)
        if rev is None or rev.validation_status != CheckStatus.FAIL:
            continue
        out.append((c.id, c.title, _failing(rev)))
    return out


def approve_text(session: Session, project_id: str, *, confirmed: bool, flags_acknowledged: bool = False,
                 actor: str = OWNER):
    """Save the current text as a manuscript version (if needed) and record the owner's content approval.

    Sentences the writing check still flags must be fixed first, or kept on purpose (``flags_acknowledged``):
    each one kept will need a checked source in Quality Control."""
    if not confirmed:
        raise QuickBookError("Tick the box to confirm that you have read the book and approve its content.")
    from kdp_autopilot.services import writing
    flagged = writing.total_flags(session, project_id)
    if flagged and not flags_acknowledged:
        raise QuickBookError(f"The writing check still flags {flagged} sentence(s). Fix them with Claude, or tick "
                             "that you keep them on purpose: each will need a checked source in Quality Control.")
    project = bf.get_project(session, project_id)
    m = project.manuscript
    state = ms.current_state(session, m)
    if not state.complete:
        raise QuickBookError("Every chapter needs text first.")
    if state.failing_chapters:
        raise QuickBookError("Fix these chapters first: " + ", ".join(state.failing_chapters))
    newest = ms.latest_version(session, m.id)
    try:
        if newest is None or newest.content_hash != state.content_hash:
            newest = ms.create_version(session, m.id, note="Saved on the Create a book page", actor=actor)
        if newest.locked_at is None:
            ms.lock_version(session, newest.id, actor=actor)
    except ms.ManuscriptError as exc:
        raise QuickBookError(str(exc)) from None
    return newest


# --- step 5: cover and files ------------------------------------------------------------------

@dataclass(frozen=True)
class CoverStyle:
    key: str
    label: str
    template: CoverTemplate
    background: str
    text: str
    accent: str
    art: str = ""  # a drawn cover (makers.covers)


COVER_STYLES: tuple[CoverStyle, ...] = (
    *(CoverStyle(key, label, CoverTemplate.CENTERED, "#1f3a5f", "#ffffff", "#c9a227", key)
      for key, label in layouts_for("written").items()),
    CoverStyle("navy", "Plain: navy and white, title in the middle", CoverTemplate.CENTERED, "#1f3a5f", "#ffffff", "#8c2f39"),
    CoverStyle("forest", "Plain: forest green, title on a top band", CoverTemplate.TOP_BAND, "#24452f", "#ffffff", "#c9a227"),
    CoverStyle("sunrise", "Plain: warm cream, title on a bottom band", CoverTemplate.BOTTOM_BAND, "#f4ead5", "#2b2b2b",
               "#c4572a"),
    CoverStyle("charcoal", "Plain: charcoal and gold, title in the middle", CoverTemplate.CENTERED, "#2b2b2b", "#f5d76e",
               "#f5d76e"),
    CoverStyle("picture", "A picture from the book, title on a band", CoverTemplate.TOP_BAND, "#22344f", "#fff6dc", "#22344f"),
)
FROM_THE_BOOK = "picture"  # only for a book that has pictures


def cover_styles(session: Session, project_id: str) -> tuple[CoverStyle, ...]:
    """The cover designs this book can have."""
    from kdp_autopilot.services import book_pictures
    has = bool(book_pictures.pictures(session, project_id))
    return tuple(s for s in COVER_STYLES if has or s.key != FROM_THE_BOOK)


def cover_style(key: str) -> CoverStyle:
    for style in COVER_STYLES:
        if style.key == key:
            return style
    raise QuickBookError(f"Unknown cover style '{key}'.")


def cover_seed(title: str) -> int:
    """One drawing for each title, so that two books with the same design don't look the same."""
    return sum((i + 1) * ord(ch) for i, ch in enumerate(title)) % 9973 + 1


def default_back_text(session: Session, project_id: str) -> str:
    project = bf.get_project(session, project_id)
    idea = bf.selected_concept(project)
    m = project.manuscript
    parts = []
    if idea is not None:
        parts.append(idea.premise)
    outcomes = json.loads(m.learning_outcomes_json or "[]")[:4]
    if outcomes and not cr.kind_of(session, project).fiction:
        parts.append("Inside, you will learn to:\n" + "\n".join(f"- {_as_skill(o)}" for o in outcomes))
    return "\n\n".join(parts)[:1800]


_OUTCOME_LEAD = re.compile(
    r"^\s*(by the end( of (this|the) (book|guide))?,?\s*)?((the |a )?(reader|readers|you)\s+)?"
    r"(will be able to|should be able to|are able to|is able to|can|will)\s+",
    re.IGNORECASE,
)


def _as_skill(outcome: str) -> str:
    """'By the end, the reader can pot herbs.' -> 'pot herbs', so it reads after 'you will learn to:'."""
    lead = _OUTCOME_LEAD.match(outcome.strip())
    text = _OUTCOME_LEAD.sub("", outcome.strip()).rstrip(" .")
    if lead and re.search(r"reader", lead.group(0), re.IGNORECASE):
        text = re.sub(r"\btheir\b", "your", re.sub(r"\bthemselves\b", "yourself", text))
    if text.lower().startswith("learn to "):
        text = text[len("learn to "):]
    return text[:1].lower() + text[1:] if text[:2] != text[:2].upper() else text


def book_font(text: str, first: FontFamily = LORA) -> str:
    """The font a new written book is set in: the one of its design (a book serif), or one that has every letter of the text."""
    def lacks(family: FontFamily) -> int:
        return len({*missing_characters(text, family.regular), *missing_characters(text, family.path("display"))})

    return min((first, LORA, FIRA), key=lacks).key


def book_layout(session: Session, project_id: str) -> layouts.Layout:
    """The page design for a book: the one of its kind, or the classic one for books made before v0.37."""
    craft = cr.stored(session, project_id)
    return layouts.get(craft.spec.layout if craft else "classic")


# The cover design step 5 starts from; the owner can pick any other.
FIRST_COVER = {"nonfiction": "bold", "business": "bold", "reference": "bold", "textbook": "shapes", "workbook": "shapes", "activity": "shapes",
               "self_help": "waves", "novel": "waves", "stories": "waves", "journal": "leaves"}


def last_choices(session: Session, project_id: str) -> dict:
    """What step 5 starts from: this book's newest cover design and files, so that making the files again keeps the
    owner's own back cover text. Before the first files: the app's suggestions."""
    out = {"author": "", "back": default_back_text(session, project_id), "colors": "ocean",
           "style": COVER_STYLES[0].key, "trim": "6x9", "paper": PaperType.BW_WHITE, "layout": "classic"}
    design_of_pages = book_layout(session, project_id)
    if design_of_pages.key != "classic":
        out |= {"trim": design_of_pages.trim, "layout": design_of_pages.key,
                "paper": PaperType.PREMIUM_COLOR_WHITE if design_of_pages.picture_book else PaperType.BW_WHITE}
    if stored := cr.stored(session, project_id):
        out["style"] = FIRST_COVER.get(stored.kind, out["style"])
    if any(s.key == FROM_THE_BOOK for s in cover_styles(session, project_id)):
        out["style"] = FROM_THE_BOOK
    row = prod.latest_cover_design(session, project_id)
    if row is None:
        return out
    design = prod.design_model(row)
    out |= {"author": design.author, "back": design.back_text, "colors": design.color_set or out["colors"]}
    look = (design.art,) if design.art else (design.template, design.background_color, design.text_color)
    for style in COVER_STYLES:
        if look == ((style.art,) if style.art else (style.template, style.background, style.text)):
            out["style"] = style.key
    if build := next(iter(prod.project_builds(session, project_id)), None):
        options = prod.PrintOptions.model_validate_json(build.settings_json)
        out |= {"trim": options.trim_key, "paper": options.paper, "layout": options.layout}
    return out


def _all_pictures(session: Session, project: Project) -> bool:
    from kdp_autopilot.services import book_pictures
    return bool(project.manuscript.chapters) and not book_pictures.waiting(session, project)


def _cover_picture(session: Session, files_root: Path, project: Project, chapter_id: int | None, actor: str) -> int:
    """One of the book's own pictures, stored as the picture of the cover. Its rights were settled when it was added."""
    from kdp_autopilot.services import book_pictures as bp
    rows = bp.pictures(session, project.id)
    order = [c.id for c in project.manuscript.chapters if c.id in rows]
    if not order:
        raise QuickBookError("This book has no pictures yet, so none can go on the cover. Pick another cover design.")
    chosen = chapter_id if chapter_id in rows else order[0]
    try:
        data = bp.read(files_root, project.id, rows[chosen])
        return prod.save_background_image(session, files_root, project.id, "cover-picture.jpg", data, actor=actor).id
    except (bp.PictureError, prod.ProductionError) as exc:
        raise QuickBookError(str(exc)) from None


def make_files(session: Session, files_root: Path, project_id: str, *, author: str, style_key: str = "horizon",
               colors: str = "ocean", back_text: str = "", trim_key: str = "6x9", paper: PaperType = PaperType.BW_WHITE,
               layout_key: str | None = None, cover_page: int | None = None, actor: str = OWNER):
    """Make the cover and every book file for the approved text. Returns the production build.

    ``cover_page`` is the chapter whose picture goes on the cover (cover style "picture"); None takes the first."""
    project = bf.get_project(session, project_id)
    version = ms.latest_version(session, project.manuscript.id)
    if version is None or version.locked_at is None:
        raise QuickBookError("Approve the book's text first (step 4).")
    if ms.current_state(session, project.manuscript).content_hash != version.content_hash:
        raise QuickBookError("The text changed after it was approved. Approve it again first (step 4).")
    author = " ".join((author or "").split())
    if not author:
        raise QuickBookError("Type the author name to show on the cover (your name or a pen name).")
    if is_stand_in(author):
        raise QuickBookError(f'"{author}" would be printed on the cover. Type your own name or a pen name.')
    style = cover_style(style_key)
    try:
        design = CoverDesign(title=version.title, subtitle=version.subtitle, author=author,
                             back_text=(back_text or "").strip()[:2000], template=style.template,
                             background_color=style.background, text_color=style.text, accent_color=style.accent,
                             font_key="playful" if style.key == FROM_THE_BOOK else "vera",
                             art=style.art, color_set=colors if style.art else "", art_seed=cover_seed(version.title))
        last = next(iter(prod.project_builds(session, project.id)), None)  # made again: the pages keep their font
        kept = prod.PrintOptions.model_validate_json(last.settings_json) if last else None
        layout = layouts.get(layout_key or (kept.layout if kept else book_layout(session, project.id).key))
        if kept is not None and kept.layout == layout.key:
            font = kept.font_key
        else:
            font = book_font("\n".join([ms.assemble_markdown(session, version.id), version.title, version.subtitle or "", author]),
                             FIRA if layout.font == "fira" else LORA)
        looks = {} if layout.key == "classic" else {
            "layout": layout.key, "font_size": layout.size, "line_spacing": layout.spacing, "inside_min": 0.65, "outside": 0.6, "top": 0.65,
            "bottom": 0.65, "bleed": layout.picture_book and _all_pictures(session, project)}
        options = prod.PrintOptions(trim_key=trim_key, paper=paper, copyright_holder=author, font_key=font, **looks)
    except ValidationError as exc:
        raise QuickBookError(describe_validation_error(exc)) from None
    try:
        art = _cover_picture(session, files_root, project, cover_page, actor) if style.key == FROM_THE_BOOK else None
        row = prod.save_cover_design(session, project.id, design, background_asset_id=art, image_rights_confirmed=art is not None, actor=actor)
        return prod.build_production_files(session, files_root, version.id, row.id, options, actor=actor)
    except prod.ProductionError as exc:
        raise QuickBookError(str(exc)) from None
