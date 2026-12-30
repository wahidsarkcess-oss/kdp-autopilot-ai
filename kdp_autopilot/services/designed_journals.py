"""Designed journals: illustrated, guided journals for one group of buyers.

A designed journal is a journal (``ColoringBook`` with kind "journal") whose ``options_json`` holds a design: the
look, the ready-made journal it started from, its page plan and the owner's own questions. Everything after the
pages (files, listing, approval, publishing, sales) is the same as for every other journal, through
``services.coloring`` and ``services.coloring_publishing``. A journal without a design is a plain journal and is
drawn exactly as before.
"""

from __future__ import annotations

import io
import json
import random
import re
from dataclasses import dataclass, replace

from sqlalchemy.orm import Session

from kdp_autopilot.ai.base import GenerationRequest
from kdp_autopilot.coloring.book import FileCheck
from kdp_autopilot.db.models import ColoringBook, Competitor
from kdp_autopilot.domain.enums import CheckStatus, PaperType
from kdp_autopilot.factory.guards import check_text, check_titles
from kdp_autopilot.factory.parsing import ParseError
from kdp_autopilot.makers.designed import book as db
from kdp_autopilot.makers.designed import cover as dc
from kdp_autopilot.makers.designed import own, plans
from kdp_autopilot.makers.designed.plans import Plan, PlanError, Preset, get_preset
from kdp_autopilot.makers.designed.themes import THEMES, Theme, get_theme
from kdp_autopilot.makers.journal_book import SPACING_IN
from kdp_autopilot.makers.kinds import JOURNAL, get_kind
from kdp_autopilot.production.cover import CoverDesign
from kdp_autopilot.production.kdp_specs import KdpSpec
from kdp_autopilot.quality.reference_lists import BUILTIN_CHARACTERS, BUILTIN_TRADEMARKS
from kdp_autopilot.services import coloring as cs
from kdp_autopilot.services.audit import record_audit

ENGINE_VERSION = 1  # of the designed pages; stored with each build
DEFAULT_LAYOUT, DEFAULT_GROUND = "corners", "deep"
MAX_QUESTIONS, MAX_QUESTION_CHARS = 60, 110


@dataclass(frozen=True)
class Design:
    theme: Theme
    preset: Preset
    plan: Plan
    questions: tuple[str, ...] = ()
    words: own.Words | None = None  # a journal for readers the owner typed in: every word it prints

    def to_dict(self) -> dict:
        return {"look": self.theme.key, "ready_made": self.preset.key, "plan": self.plan.to_dict(),
                "questions": list(self.questions), **({"words": self.words.to_dict()} if self.words else {})}


def raw_design(book: ColoringBook) -> dict | None:
    """What is saved for a designed journal, or None for every other book."""
    if book.kind != JOURNAL or not getattr(book, "options_json", None):
        return None
    return json.loads(book.options_json).get("design")


def is_designed(book: ColoringBook) -> bool:
    return raw_design(book) is not None


def design_of(book: ColoringBook) -> Design:
    data = raw_design(book)
    if data is None:
        raise cs.ColoringError("This journal has plain pages: it has no design.")
    words = own.from_dict(data["words"]) if data.get("words") else None
    return Design(get_theme(data["look"]), own.preset(words) if words else get_preset(data["ready_made"]),
                  plans.plan_from(data["plan"]), tuple(data.get("questions") or ()), words)


def _save(book: ColoringBook, design: Design) -> None:
    """Store the design and the pages its plan gives."""
    count = plans.page_count(design.plan)
    info = get_kind(JOURNAL)
    if not info.min_count <= count <= info.max_count:
        raise cs.ColoringError(f"This plan makes {count} pages. A journal can have {info.min_count} to "
                               f"{info.max_count}: change the months, the daily pages or the notes pages.")
    pages = [style for style, _ in plans.expand(design.plan, design.preset, design.questions)]
    book.options_json = json.dumps({"design": design.to_dict()})
    book.styles_json = json.dumps(list(dict.fromkeys(pages)))
    cs._set_pages(book, [cs.PageDesign(style, 0) for style in pages])


def clean_questions(text: str | list[str] | tuple[str, ...] | None) -> tuple[str, ...]:
    """The owner's own weekly questions, one on each line."""
    lines = (text or "").splitlines() if isinstance(text, str) or text is None else list(text)
    out = tuple(dict.fromkeys(q for q in (re.sub(r"^\s*(?:[-*•]|\d+[.)])\s+", "", " ".join(line.split()))
                                         for line in lines) if q))
    if len(out) > MAX_QUESTIONS:
        raise cs.ColoringError(f"You can add up to {MAX_QUESTIONS} questions of your own.")
    long = [q for q in out if len(q) > MAX_QUESTION_CHARS]
    if long:
        raise cs.ColoringError(f"Keep each question under {MAX_QUESTION_CHARS} characters. Too long: {long[0]}")
    return out


def _plan(data: dict | Plan) -> Plan:
    try:
        return plans.plan_from(data.to_dict() if isinstance(data, Plan) else data)
    except PlanError as exc:
        raise cs.ColoringError(str(exc)) from None


def _theme(key: str) -> Theme:
    if key not in THEMES:
        raise cs.ColoringError(f"Unknown look '{key}'.")
    return THEMES[key]


# --------------------------------------------------------------------------------- the owner's own readers

def _brands(session: Session) -> tuple[str, ...]:
    from kdp_autopilot.services import originality as og  # imported here: only this kind of journal needs it

    return (*BUILTIN_TRADEMARKS, *BUILTIN_CHARACTERS, *og.load_watchlist(session))


def _refuse_unsafe(session: Session, words: own.Words) -> None:
    """The guards every text from Claude goes through: placeholders, remarks, competitors' names and titles."""
    rows = list(session.query(Competitor.title, Competitor.author))
    text = "\n".join([words.title, words.subtitle, *words.printed(), words.hook, words.what])
    found = check_text(text, competitor_authors=sorted({a for _, a in rows if a}))
    found += check_titles([words.title, f"{words.title} {words.subtitle}"], [t for t, _ in rows if t])
    if blocking := [f.message for f in found if f.blocking]:
        raise cs.ColoringError("The answer was refused because it " + "; it ".join(blocking[:4]) + ".")


def words_request(session: Session, readers: str, topic: str, shape: str, title_idea: str = "") -> GenerationRequest:
    """The prompt the owner copies into Claude."""
    titles = tuple(t for (t,) in session.query(Competitor.title) if t)
    try:
        return own.prompt(readers, topic, shape, title_idea=title_idea, avoid_titles=titles)
    except ParseError as exc:
        raise cs.ColoringError(str(exc)) from None


def general_words(readers: str, topic: str, shape: str = own.LOG) -> own.Words:
    """The app's own words for any readers, without Claude."""
    try:
        return own.general(readers, topic, shape)
    except ParseError as exc:
        raise cs.ColoringError(str(exc)) from None


def read_words(session: Session, answer: str, readers: str, topic: str, shape: str = own.LOG) -> own.Result:
    """Claude's answer, checked. Nothing is stored; what was left out is listed for the owner."""
    try:
        result = own.parse(answer, readers, topic, shape, brands=_brands(session))
    except ParseError as exc:
        raise cs.ColoringError(str(exc)) from None
    _refuse_unsafe(session, result.words)
    return result


def set_words(session: Session, book: ColoringBook, words: own.Words, *, actor: str = cs.OWNER) -> None:
    """New words for the pages (from Claude's answer). The title, the look and a page plan the owner changed stay."""
    design = design_of(book)
    if design.words is None:
        raise cs.ColoringError("A ready-made journal keeps its own words. Add your own weekly questions instead.")
    ready = own.preset(words)
    plan = ready.plan if design.plan == design.preset.plan else design.plan
    _change(session, book, replace(design, words=words, preset=ready, plan=plan), "words_changed", actor,
            {"source": words.source, "questions": len(words.questions)})


def edit_words(session: Session, book: ColoringBook, values: dict, *, actor: str = cs.OWNER) -> None:
    """The owner's own changes to the printed words."""
    design = design_of(book)
    if design.words is None:
        raise cs.ColoringError("A ready-made journal keeps its own words.")
    try:
        words = own.edited(design.words, values, brands=_brands(session))
    except ParseError as exc:
        raise cs.ColoringError(str(exc)) from None
    set_words(session, book, words, actor=actor)


def word_checks(session: Session, book: ColoringBook) -> list[FileCheck]:
    """For the file checks: the words of an own journal, read again. Nothing for a ready-made one."""
    words = design_of(book).words
    if words is None:
        return []
    found = own.problems(words, _brands(session))
    return [FileCheck("Words on the pages", CheckStatus.FAIL if found else CheckStatus.PASS,
                      "; ".join(found[:5]) if found else
                      f"{len(words.questions)} questions and every heading were checked for quotations, brand names, health "
                      "promises and letters the fonts don't have. The app can't judge whether they are good: read them.")]


# --------------------------------------------------------------------------------- making and changing

def create(session: Session, *, preset: str, title: str, author: str, subtitle: str | None = None,
           words: own.Words | None = None, look: str | None = None, plan: dict | Plan | None = None, questions=None, level: str | None = None,
           trim_key: str | None = None, paper: PaperType = PaperType.STANDARD_COLOR_WHITE, actor: str = cs.OWNER,
           rng: random.Random | None = None) -> ColoringBook:
    """A new designed journal from a ready-made one, or (``words``) for readers the owner typed in."""
    info = get_kind(JOURNAL)
    try:
        ready = own.preset(words) if words else get_preset(preset)
    except ValueError as exc:
        raise cs.ColoringError(str(exc)) from None
    design = Design(_theme(look or ready.theme), ready, _plan(plan or ready.plan), clean_questions(questions), words)
    level, trim_key = level or info.default_level, trim_key or info.trims[0]
    cs._check_choices(cs.load_spec(session), styles=tuple(plans.PAGES)[:1], level=level, trim_key=trim_key,
                      paper=paper, kind=JOURNAL, designed=True)
    rng = rng or random.SystemRandom()
    book = ColoringBook(
        title=cs._clean(title, 200, "title", True), subtitle=cs._clean(subtitle, 250, "subtitle", False),
        author=cs._clean(author, 120, "author name", True), level=level, trim_key=trim_key, paper=paper,
        styles_json="[]", pages_json="[]", engine_version=ENGINE_VERSION, cover_style=DEFAULT_LAYOUT,
        cover_seed=cs.new_seed(rng), cover_palette=DEFAULT_GROUND, kind=JOURNAL)
    _save(book, design)
    session.add(book)
    session.flush()
    record_audit(session, cs._act(book, "book_created"), actor=actor, entity_type="coloring_book", entity_id=book.id,
                 details={"pages": len(cs.pages_of(book)), "ready_made": ready.key, "look": design.theme.key,
                          "level": level, "trim": trim_key, "paper": paper.value})
    return book


def _change(session: Session, book: ColoringBook, design: Design, what: str, actor: str, details: dict) -> None:
    before = (book.options_json, book.pages_json)
    _save(book, design)
    if (book.options_json, book.pages_json) != before:
        cs._changed(book)
        record_audit(session, cs._act(book, what), actor=actor, entity_type="coloring_book", entity_id=book.id,
                     details=details)


def set_look(session: Session, book: ColoringBook, look: str, *, actor: str = cs.OWNER) -> None:
    design = replace(design_of(book), theme=_theme(look))
    _change(session, book, design, "look_changed", actor, {"look": look})


def set_plan(session: Session, book: ColoringBook, plan: dict | Plan, *, actor: str = cs.OWNER) -> None:
    design = replace(design_of(book), plan=_plan(plan))
    _change(session, book, design, "plan_changed", actor, {"pages": plans.page_count(design.plan)})


def set_questions(session: Session, book: ColoringBook, text, *, actor: str = cs.OWNER) -> None:
    design = replace(design_of(book), questions=clean_questions(text))
    _change(session, book, design, "questions_changed", actor, {"own_questions": len(design.questions)})


def set_cover(session: Session, book: ColoringBook, *, layout: str | None = None, ground: str | None = None,
              new_drawing: bool = False, actor: str = cs.OWNER, rng: random.Random | None = None) -> None:
    """Change the cover's layout or ground, or draw all the plants (pages and cover) again."""
    design_of(book)
    layout, ground = layout or book.cover_style, ground or book.cover_palette
    if layout not in dc.LAYOUTS or ground not in dc.GROUNDS:
        raise cs.ColoringError("Unknown cover choice.")
    seed = cs.new_seed(rng or random.SystemRandom()) if new_drawing else book.cover_seed
    if (layout, ground, seed) != (book.cover_style, book.cover_palette, book.cover_seed):
        book.cover_style, book.cover_palette, book.cover_seed = layout, ground, seed
        cs._changed(book)
        record_audit(session, cs._act(book, "cover_changed"), actor=actor, entity_type="coloring_book",
                     entity_id=book.id, details={"layout": layout, "ground": ground, "new_drawing": new_drawing})


# ------------------------------------------------------------------------------------------ drawing

def content(book: ColoringBook) -> db.DesignedContent:
    design = design_of(book)
    return db.DesignedContent(cs._book_text(book), design.theme, design.preset, design.plan,
                              SPACING_IN[book.level] * db.PT, book.cover_seed, design.questions)


def cover_look(book: ColoringBook) -> dc.CoverLook:
    return dc.CoverLook(design_of(book).theme, book.cover_style, book.cover_palette, book.cover_seed)


def cover_words(book: ColoringBook) -> CoverDesign:
    return CoverDesign(title=book.title, subtitle=book.subtitle, author=book.author,
                       back_text=book.back_text or default_back_text(book))


def default_back_text(book: ColoringBook) -> str:
    """Two short paragraphs for the back cover, from what is inside."""
    design = design_of(book)
    parts = contents_words(cs.styles_of(book), design.preset)
    months = design.plan.months
    span = f"{months} undated month{'s' if months > 1 else ''}"
    hook = (design.words.back or design.words.hook) if design.words else BACK_HOOKS[design.preset.key]
    return (f"{hook}\n"
            f"Inside: {span}, with {cs._join(parts[:6])}.\n"
            "Start on any day. Skip as many as you like.")


BACK_HOOKS = {
    "new_nurse": "You learn something on every shift. This journal helps you keep it.",
    "new_mother": "A baby has been born, and so has a mother. This journal is for her.",
    "caregiver": "Caring for someone fills the day. Here is one place for everything you have to remember, and a page "
                 "for you too.",
    "health_log": "One calm page a day for how you slept, how you felt and what you noticed, in your own words.",
    "self_care": "For ordinary weeks: the full ones, the slow ones, and the ones you just want to get through.",
}


def contents_words(styles, preset: Preset | None = None) -> list[str]:
    """What is inside in plain words, the pages that come most often first."""
    order = ("own_day", "shift_log", "baby_day", "care_day", "health_day", "daily_page", "weekly_reflection", "weekly_checkin",
             "week_plan", "month_overview", "habit_tracker", "mood_tracker", "skills_log", "placement", "visit_notes",
             "month_review", "photo_page", "own_table", "milestones", "self_care", "letter", "contacts",
             "measurements", "notes_dots", "notes_lined")
    return [plans.page_words(s, preset) for s in order if s in styles]


def page_png(spec: KdpSpec, book: ColoringBook, page: int, width_px: int = 420) -> bytes:
    """A picture of one page of the book. Page 0 is the title page and 1 "This journal belongs to"."""
    try:
        image = db.page_image(content(book), spec, trim=spec.trim(book.trim_key), paper=book.paper, page=page,
                              width_px=width_px)
    except ValueError as exc:
        raise cs.ColoringError(str(exc)) from None
    out = io.BytesIO()
    image.save(out, format="PNG")
    return out.getvalue()


def cover_png(spec: KdpSpec, book: ColoringBook, width_px: int = 360) -> bytes:
    trim = spec.trim(book.trim_key)
    return dc.preview_png(cover_look(book), cover_words(book), spec, trim.width_in, trim.height_in, width_px)


def page_total(spec: KdpSpec, book: ColoringBook) -> tuple[int, int]:
    return db.page_count_for(len(cs.pages_of(book)), spec.paper[book.paper].min_pages)
