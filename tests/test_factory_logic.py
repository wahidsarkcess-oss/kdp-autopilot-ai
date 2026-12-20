"""Pure Book Factory logic: prompts, parsing, guards and chapter checks (no database)."""

from __future__ import annotations

import json

import pytest

from kdp_autopilot.domain.enums import BookType, CheckStatus, GenerationStage
from kdp_autopilot.factory import prompts
from kdp_autopilot.factory.chapter_checks import overall_status, validate_chapter, word_count
from kdp_autopilot.factory.guards import check_text, check_titles, find_placeholders, title_matches
from kdp_autopilot.factory.parsing import ParseError, extract_json, parse_model
from kdp_autopilot.factory.schemas import ChapterBriefSet, ConceptSet, Outline, ReaderProfile, TitleSet
from tests.book_data import (
    COMPETITOR_TITLES,
    briefs_json,
    chapter_text,
    concepts_json,
    outline_json,
    reader_json,
    titles_json,
)

CTX = prompts.BookContext(
    niche_name="Synthetic pond keeping", niche_description="Small ponds",
    research_notes=("Readers ask about winter care",), avoid_titles=tuple(COMPETITOR_TITLES),
    concept={"working_title": "Plan", "premise": "p" * 40, "target_reader": "owners", "angle": "a" * 30,
             "book_type": "WORKBOOK", "estimated_pages": 100},
    title="Pond in a Season", subtitle="A Guide",
    reader=json.loads(reader_json()),
    chapters=({"position": 1, "title": "Stage 1", "summary": "s", "purpose": "p", "points": ["x"],
               "activities": [], "target_words": 1000},),
)


# --- prompts --------------------------------------------------------------------------

@pytest.mark.parametrize("build", [prompts.concepts_prompt, prompts.titles_prompt, prompts.reader_prompt,
                                   prompts.outline_prompt, prompts.briefs_prompt])
def test_every_prompt_carries_the_originality_rules(build):
    req = build(CTX)
    assert "Do not imitate" in req.system and "Do not invent statistics" in req.system
    assert "Reply with one JSON object only" in req.prompt


def test_concept_prompt_lists_competitor_titles_only_to_avoid():
    req = prompts.concepts_prompt(CTX)
    assert "Existing books to avoid" in req.prompt and COMPETITOR_TITLES[0] in req.prompt
    assert "exactly 5" in req.prompt and "Readers ask about winter care" in req.prompt
    assert req.operation == GenerationStage.CONCEPTS.value


def test_chapter_prompt_has_brief_and_earlier_chapters():
    req = prompts.chapter_prompt(CTX, CTX.chapters[0] | {"points": ["liner choices"]}, previous_titles=["Intro"])
    assert "# Stage 1" in req.prompt and "liner choices" in req.prompt and "- Intro" in req.prompt
    # v0.17.0: sources follow rule 4 (cite only the author's sources; a marker only as a rare last resort), and
    # teaching material goes under its own headings, so the writing check and Quality Control can tell it apart.
    assert "Follow rule 4 about sources" in req.prompt and "under their own ## headings" in req.prompt
    assert "Cite only sources the author lists" in req.system and "use this rarely" in req.system
    assert req.max_output_tokens == 2000


def test_prompt_shows_book_type_label():
    assert "Book type: Workbook" in prompts.titles_prompt(CTX).prompt


# --- parsing --------------------------------------------------------------------------

def test_extract_json_handles_fences_and_surrounding_text():
    assert extract_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert extract_json('Here you go: {"a": 2} hope it helps') == {"a": 2}


@pytest.mark.parametrize("text", ["", "no json here", '{"a": ', "[1, 2]"])
def test_bad_json_is_refused(text):
    with pytest.raises(ParseError):
        parse_model(text, ConceptSet)


def test_concept_set_needs_exactly_five_distinct():
    assert len(parse_model(concepts_json(), ConceptSet).concepts) == 5
    with pytest.raises(ParseError, match="exactly 5"):
        parse_model(concepts_json(titles=["A one", "B two", "C three"]), ConceptSet)
    with pytest.raises(ParseError, match="same working title"):
        parse_model(concepts_json(titles=["Same Title"] * 5), ConceptSet)


def test_concept_book_type_is_normalised_and_checked():
    parsed = parse_model(concepts_json(book_type="activity book"), ConceptSet)
    assert parsed.concepts[0].book_type == BookType.ACTIVITY_BOOK
    with pytest.raises(ParseError, match="book_type"):
        parse_model(concepts_json(book_type="novel"), ConceptSet)


def test_other_stage_schemas():
    assert len(parse_model(titles_json(), TitleSet).candidates) == 3
    assert parse_model(reader_json(), ReaderProfile).tone == "warm and practical"
    assert len(parse_model(outline_json(4), Outline).chapters) == 4
    briefs = parse_model(briefs_json(3), ChapterBriefSet)
    briefs.check_against(3)
    with pytest.raises(ValueError, match="chapters 1-4"):
        briefs.check_against(4)
    with pytest.raises(ParseError):
        parse_model(json.dumps({"candidates": [{"title": "Only one"}]}), TitleSet)


# --- guards ---------------------------------------------------------------------------

def test_competitor_title_matches():
    assert title_matches("Garden Pond Basics for Beginners!", COMPETITOR_TITLES)
    assert title_matches("Garden Pond Basic for Beginner", COMPETITOR_TITLES)
    assert title_matches("The Complete Backyard Pond Handbook, 2nd Edition", COMPETITOR_TITLES)
    assert not title_matches("Pond in a Season", COMPETITOR_TITLES)
    assert check_titles(["Garden Pond Basics for Beginners"], COMPETITOR_TITLES)[0].blocking


def test_text_guards():
    assert find_placeholders("Write [insert example here]") and find_placeholders("TODO later")
    assert not find_placeholders("Today we do the work.")
    msgs = [f.message for f in check_text("As an AI language model I cannot write this.")]
    assert any("AI assistant" in m for m in msgs)
    assert check_text("Write it in the style of a famous novelist")[0].blocking
    assert check_text("Inspired by Imaginary Writer's approach", competitor_authors=["Imaginary Writer"])
    assert check_text("A clean original paragraph.", competitor_authors=["Imaginary Writer"]) == []


# --- chapter checks -------------------------------------------------------------------

def test_good_chapter_passes():
    checks = validate_chapter(chapter_text("Stage 1", 200), title="Stage 1", target_words=200,
                              points=["planning choices", "safety checks"])
    assert overall_status(checks) == CheckStatus.PASS, checks


def test_chapter_problems_are_reported():
    def status(text, **kw):
        args = {"title": "T", "target_words": 200, "points": ["planning choices"]} | kw
        return {c.name: c.status for c in validate_chapter(text, **args)}

    assert status("")["Content present"] == CheckStatus.FAIL
    assert status("# T\n\nToo short.")["Length"] == CheckStatus.FAIL
    assert status(chapter_text("T", 200), target_words=None)["Length"] == CheckStatus.NOT_EVALUABLE
    assert status("No heading " + chapter_text("T", 200))["Chapter heading"] == CheckStatus.WARNING
    assert status(chapter_text("T", 200) + "\n[insert story]")["No placeholders or AI remarks"] == CheckStatus.FAIL
    assert status(chapter_text("T", 200) + "\nand then the")["Complete ending"] == CheckStatus.WARNING
    assert status(chapter_text("T", 200), points=["volcanoes erupting"])["Covers the brief"] == CheckStatus.WARNING
    assert status(chapter_text("T", 200), points=[])["Covers the brief"] == CheckStatus.NOT_EVALUABLE
    marked = chapter_text("T", 200) + "\nPonds help frogs. [SOURCE NEEDED: frog study]."
    assert status(marked)["Sources flagged"] == CheckStatus.WARNING
    para = "This exact paragraph has more than twelve words in it so it counts as a repeat here."
    assert status(chapter_text("T", 200) + f"\n\n{para}\n\n{para}")["No repeated paragraphs"] == CheckStatus.WARNING


def test_overall_status_never_passes_a_missing_check():
    assert overall_status([]) == CheckStatus.NOT_EVALUABLE
    assert word_count("Two words") == 2
