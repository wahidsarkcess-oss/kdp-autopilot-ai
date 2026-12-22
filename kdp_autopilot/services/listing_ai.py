"""A listing draft from an AI model (v0.19.1): description, keywords and categories for the KDP Listing Builder.

The prompt is built from the approved manuscript only (title, reader, chapter titles and short excerpts). The
answer only fills the form: the owner reads it, changes what they want, confirms the description is accurate and
saves. Saving runs every listing check, as for a listing typed by hand. Nothing here contacts Amazon, invents
sales, rankings, reviews or awards, or checks that a category exists on KDP: the owner picks the real categories
on KDP.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.orm import Session

from kdp_autopilot.ai.base import GenerationRequest
from kdp_autopilot.db.models import ManuscriptVersion
from kdp_autopilot.listing.rules import ListingRules
from kdp_autopilot.services import manuscripts as ms

EXCERPT_WORDS = 120  # from the start of each chapter
MAX_EXCERPT_WORDS = 2500  # for the whole book

SYSTEM = (
    "You write Amazon KDP listings for the book described below, using only what the book contains. "
    "Never invent sales figures, rankings, bestseller status, awards, reviews, endorsements, prices or "
    "promotions. Never name other books or authors. Never promise results the book cannot guarantee, and never "
    "make medical, health or financial claims that the text does not support. Do not use the words best seller, "
    "#1, free, sale, discount, bonus or limited time. Answer with one JSON object and nothing else."
)


class ListingError(ValueError):
    """The answer could not be used. The message is safe to show."""


class _Answer(BaseModel):
    model_config = ConfigDict(extra="ignore")

    description: str = Field(min_length=1, max_length=30000)
    keywords: list[str] = Field(default_factory=list, max_length=50)
    categories: list[str] = Field(default_factory=list, max_length=20)


@dataclass(frozen=True)
class Suggestion:
    description: str
    keywords: list[str]
    categories: list[str]
    notes: list[str] = field(default_factory=list)


def request_for(session: Session, version: ManuscriptVersion, rules: ListingRules) -> GenerationRequest:
    """The prompt for one listing draft, from the approved version's own text."""
    manuscript = version.manuscript
    chapters = [(entry["title"], rev.content if rev else "") for entry, rev in ms.version_chapters(session, version)]
    per = max(30, min(EXCERPT_WORDS, MAX_EXCERPT_WORDS // max(1, len(chapters))))
    lines = [f"Title: {version.title}"]
    if version.subtitle:
        lines.append(f"Subtitle: {version.subtitle}")
    if manuscript.target_reader:
        lines.append(f"Reader: {manuscript.target_reader}")
    if manuscript.reading_level:
        lines.append(f"Reading level: {manuscript.reading_level}")
    lines.append(f"Length: {version.word_count:,} words, {len(chapters)} chapters")
    lines.append("")
    lines.append("Chapters, each with the start of its text:")
    for n, (title, text) in enumerate(chapters, 1):
        words = re.sub(r"\s+", " ", re.sub(r"[#*_>`]", " ", text)).split()
        lines.append(f"{n}. {title}: {' '.join(words[:per])}{' …' if len(words) > per else ''}")
    lines += [
        "",
        "Write the listing:",
        f"- description: {rules.description_min_chars}-{rules.description_max_chars} characters, plain text "
        f"paragraphs (simple HTML allowed: {', '.join(f'<{t}>' for t in rules.allowed_html_tags)}). Say what the "
        "reader gets from this book, accurately. No claims the chapters above do not back up.",
        f"- keywords: up to {rules.keyword_slots} search phrases a reader would type, each at most "
        f"{rules.keyword_max_chars} characters, without the title, author names or other books' names.",
        f"- categories: up to {rules.max_categories} Amazon book category paths that fit, like "
        "\"Books > Crafts, Hobbies & Home > Gardening\". The owner checks them on KDP.",
        "",
        'Answer with exactly: {"description": "...", "keywords": ["..."], "categories": ["..."]}',
    ]
    return GenerationRequest("listing_draft", SYSTEM, "\n".join(lines), max_output_tokens=2000)


def _json_object(text: str) -> object:
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
    candidates = [fenced.group(1)] if fenced else []
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        candidates.append(text[start:end + 1])
    for candidate in candidates:
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            continue
    raise ListingError("The answer has no listing in it (no JSON object was found). Ask again.")


def parse(text: str, rules: ListingRules) -> Suggestion:
    """Read the model's answer into form values. Too many or too long keywords and categories are dropped, with
    a note; nothing is shortened in a way that changes its meaning."""
    try:
        answer = _Answer.model_validate(_json_object(text or ""))
    except ValidationError:
        raise ListingError("The answer is missing the description, keywords or categories. Ask again.") from None
    notes: list[str] = []
    description = answer.description.strip()
    if len(description) > rules.description_max_chars:
        notes.append(f"The description is {len(description):,} characters, over your limit of "
                     f"{rules.description_max_chars:,}: shorten it before you save.")
    keywords: list[str] = []
    for raw in answer.keywords:
        word = re.sub(r"\s+", " ", str(raw)).strip()
        if not word or word.lower() in (k.lower() for k in keywords):
            continue
        if len(word) > rules.keyword_max_chars:
            notes.append(f"Keyword left out (over {rules.keyword_max_chars} characters): {word[:80]}")
            continue
        keywords.append(word)
    if len(keywords) > rules.keyword_slots:
        notes.append(f"Only the first {rules.keyword_slots} keywords were kept.")
        keywords = keywords[:rules.keyword_slots]
    categories = [re.sub(r"\s+", " ", str(c)).strip() for c in answer.categories if str(c).strip()]
    if len(categories) > rules.max_categories:
        notes.append(f"Only the first {rules.max_categories} categories were kept.")
        categories = categories[:rules.max_categories]
    if categories:
        notes.append("Check that each category exists on KDP; the app cannot check that.")
    return Suggestion(description, keywords, categories, notes)
