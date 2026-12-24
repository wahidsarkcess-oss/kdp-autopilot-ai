"""Prompt builders for each Book Factory stage.

Every prompt is self-contained (it can be pasted into Claude with no other
context) and carries the same fixed rules: original work only, no imitation
of any author, no reuse of competitor titles or content, no invented facts,
and an exact reply format that the app validates.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

from kdp_autopilot.ai.base import GenerationRequest
from kdp_autopilot.domain.enums import BOOK_TYPE_LABELS, BookType, GenerationStage
from kdp_autopilot.factory.schemas import CONCEPT_COUNT

MAX_AVOID_TITLES = 40
MAX_NOTES = 12

SYSTEM_RULES = """You are helping an independent author plan and write an ORIGINAL book for Amazon KDP (Amazon.com, US readers).

Rules you must follow:
1. Write original material in your own words. Do not copy, paraphrase closely or summarise any existing book.
2. Do not imitate the distinctive style or voice of any author, and do not name an author as a model.
3. Do not reuse or lightly change the titles, subtitles, outlines, descriptions, characters or series of the existing books listed as "to avoid". They are listed only so you can stay clearly different from them.
4. Do not invent statistics, studies, quotations, testimonials, expert names or sources. Prefer wording that does not depend on a statistic or a precise figure. Cite only sources the author lists in this prompt. If a specific fact is essential and no listed source supports it, add [SOURCE NEEDED: what to verify] right after it, so the author can check it; use this rarely.
5. Do not use trademarks or brand names as part of a title.
6. For health, medical, legal or financial topics, give general education only, not personal advice, and say where a reader should consult a qualified professional.
7. Content for children must be age-appropriate, kind and free of frightening or unsafe material.
8. Reply in exactly the format requested, with no remarks about yourself, no placeholders and nothing before or after it.
9. Do not write a copyright notice, ISBN, publisher or edition line, and never leave a fill-in such as [Year], [Publisher] or [KDP-assigned ISBN]: the app adds the copyright page."""


@dataclass(frozen=True)
class BookContext:
    """Everything a prompt may use. Built from the database by the service layer."""

    niche_name: str
    niche_description: str | None = None
    research_notes: tuple[str, ...] = ()
    avoid_titles: tuple[str, ...] = ()
    concept: dict | None = None
    title: str | None = None
    subtitle: str | None = None
    reader: dict | None = None
    chapters: tuple[dict, ...] = field(default_factory=tuple)


def _json_block(example: object) -> str:
    return "```json\n" + json.dumps(example, indent=2, ensure_ascii=False) + "\n```"


def _niche_section(ctx: BookContext) -> str:
    lines = [f"Market niche: {ctx.niche_name}"]
    if ctx.niche_description:
        lines.append(f"Niche description: {ctx.niche_description}")
    if ctx.research_notes:
        lines.append("Owner's research notes on reader needs and gaps:")
        lines += [f"- {n}" for n in ctx.research_notes[:MAX_NOTES]]
    if ctx.avoid_titles:
        lines.append("Existing books to avoid (titles only; stay clearly different):")
        lines += [f"- {t}" for t in ctx.avoid_titles[:MAX_AVOID_TITLES]]
    return "\n".join(lines)


def _book_section(ctx: BookContext) -> str:
    lines = []
    if ctx.concept:
        c = ctx.concept
        lines += [
            f"Book type: {BOOK_TYPE_LABELS.get(BookType(c['book_type']), c['book_type'])}",
            f"Concept: {c['premise']}",
            f"What makes it different: {c['angle']}",
        ]
    if ctx.title:
        lines.append(f"Title: {ctx.title}" + (f": {ctx.subtitle}" if ctx.subtitle else ""))
    if ctx.reader:
        r = ctx.reader
        lines.append(f"Target reader: {r['target_reader']}")
        lines.append(f"Reading level: {r['reading_level']}" + (f"; ages {r['age_range']}" if r.get("age_range") else ""))
        lines.append(f"Tone: {r['tone']}")
        lines.append("Learning outcomes:")
        lines += [f"- {o}" for o in r["learning_outcomes"]]
    return "\n".join(lines)


def _toc(ctx: BookContext) -> str:
    return "\n".join(f"{i}. {c['title']}: {c['summary']}" for i, c in enumerate(ctx.chapters, 1))


def concepts_prompt(ctx: BookContext) -> GenerationRequest:
    types = ", ".join(b.value for b in BookType)
    example = {"concepts": [{
        "working_title": "string",
        "premise": "2-4 sentences: what the book is and what the reader gets",
        "target_reader": "who it is for, specifically",
        "angle": "what makes it clearly different from the existing books and genuinely useful",
        "book_type": "one of: " + types,
        "estimated_pages": 120,
    }]}
    prompt = f"""Task: propose {CONCEPT_COUNT} distinct, original book concepts for this niche.

{_niche_section(ctx)}

Make the {CONCEPT_COUNT} concepts genuinely different from each other (different reader, problem or format), realistic for one author to produce, and clearly different from the existing books listed.

Reply with one JSON object only, in this shape, with exactly {CONCEPT_COUNT} items in "concepts":
{_json_block(example)}"""
    return GenerationRequest(GenerationStage.CONCEPTS.value, SYSTEM_RULES, prompt, max_output_tokens=3000)


def titles_prompt(ctx: BookContext) -> GenerationRequest:
    example = {"candidates": [{"title": "string", "subtitle": "string or null", "rationale": "one sentence"}]}
    prompt = f"""Task: suggest 6 title and subtitle options for this book.

{_niche_section(ctx)}

{_book_section(ctx)}

Titles must be original, clear about the benefit to the reader, honest (no guarantees or exaggerated claims), free of trademarks and brand names, and clearly different from the existing titles listed. Subtitles should say who the book is for and what they get.

Reply with one JSON object only, in this shape, with 3 to 10 candidates:
{_json_block(example)}"""
    return GenerationRequest(GenerationStage.TITLES.value, SYSTEM_RULES, prompt, max_output_tokens=1500)


def reader_prompt(ctx: BookContext) -> GenerationRequest:
    example = {
        "target_reader": "a specific description of the reader and their situation",
        "reader_needs": ["problem or need 1", "problem or need 2"],
        "learning_outcomes": ["By the end, the reader can ...", "..."],
        "reading_level": "for example: general adult, early reader, grade 3",
        "age_range": "for children's books, for example 4-7; otherwise null",
        "tone": "for example: warm, practical, encouraging",
    }
    prompt = f"""Task: define the target reader and the learning outcomes (or, for stories, journals and activity books, the experience and benefits) for this book.

{_niche_section(ctx)}

{_book_section(ctx)}

Give 2-10 reader needs and 3-12 concrete, checkable outcomes.

Reply with one JSON object only, in this shape:
{_json_block(example)}"""
    return GenerationRequest(GenerationStage.READER_PROFILE.value, SYSTEM_RULES, prompt, max_output_tokens=1500)


def outline_prompt(ctx: BookContext) -> GenerationRequest:
    example = {"chapters": [{"title": "string", "summary": "2-3 sentences", "key_points": ["point", "point"]}]}
    prompt = f"""Task: create a detailed table of contents for this book.

{_niche_section(ctx)}

{_book_section(ctx)}

Use a structure that suits the book type (chapters for guides and educational books, units with exercises for workbooks, story parts or spreads for children's stories, sections for activity books, journals and planners). Order the chapters so each builds on the last, cover every learning outcome, and make the structure your own, clearly different from the existing books listed. Do not include front matter (title page, copyright, contents) or back matter.

Reply with one JSON object only, in this shape, with 2 to 60 chapters:
{_json_block(example)}"""
    return GenerationRequest(GenerationStage.OUTLINE.value, SYSTEM_RULES, prompt, max_output_tokens=4000)


def briefs_prompt(ctx: BookContext) -> GenerationRequest:
    n = len(ctx.chapters)
    example = {"briefs": [{
        "chapter_number": 1,
        "purpose": "what this chapter does for the reader",
        "points_to_cover": ["specific point", "specific point"],
        "activities": ["exercise, prompt or example to include (may be empty)"],
        "target_words": 2500,
    }]}
    prompt = f"""Task: write a chapter-by-chapter writing brief for this book.

{_book_section(ctx)}

Table of contents:
{_toc(ctx)}

Give exactly one brief for each of the {n} chapters, numbered 1 to {n}, with a realistic target length in words for the book type.

Reply with one JSON object only, in this shape, with {n} items in "briefs":
{_json_block(example)}"""
    return GenerationRequest(GenerationStage.CHAPTER_BRIEFS.value, SYSTEM_RULES, prompt, max_output_tokens=4000)


def chapter_prompt(ctx: BookContext, chapter: dict, *, previous_titles: list[str]) -> GenerationRequest:
    points = "\n".join(f"- {p}" for p in chapter.get("points") or [])
    activities = "\n".join(f"- {a}" for a in chapter.get("activities") or []) or "- none required"
    target = chapter.get("target_words")
    earlier = "\n".join(f"- {t}" for t in previous_titles) or "- this is the first chapter"
    prompt = f"""Task: write chapter {chapter['position']} of this book in full.

{_book_section(ctx)}

Table of contents:
{_toc(ctx)}

Chapters already covered (do not repeat their material):
{earlier}

Chapter {chapter['position']}: {chapter['title']}
Purpose: {chapter.get('purpose') or chapter['summary']}
Points to cover:
{points}
Activities, exercises or examples to include:
{activities}
Target length: about {target or 'a suitable number of'} words.

Write the finished chapter text, ready for a reader, in Markdown. Start with the line "# {chapter['title']}", use ## subheadings where they help, and end on a complete sentence. Put case studies, exercises, questions and answers under their own ## headings. Follow rule 4 about sources. Reply with the chapter text only."""
    max_tokens = min(32_000, int((target or 2500) * 2)) if target else None
    return GenerationRequest(GenerationStage.CHAPTER.value, SYSTEM_RULES, prompt, max_output_tokens=max_tokens)
