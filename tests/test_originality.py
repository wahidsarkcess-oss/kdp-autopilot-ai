"""Originality Guard logic (no database)."""

from __future__ import annotations

from dataclasses import replace

from kdp_autopilot.domain.enums import (
    BookType,
    CheckStatus,
    ComparisonRights,
    FindingSeverity,
    OriginalityCheck,
)
from kdp_autopilot.quality.originality import (
    ComparisonText,
    OriginalityInput,
    run_originality,
    title_score,
)
from kdp_autopilot.quality.text import ChapterText
from tests.quality_data import CHAPTER_A, OLD_TEXT, clean_chapters


def data(**kw) -> OriginalityInput:
    base = dict(title="Pond in a Season", subtitle="A Practical Guide to Small Wildlife Ponds",
                chapters=clean_chapters(), book_type=BookType.NONFICTION_GUIDE,
                comparisons=[ComparisonText("c1", "Farm diary", "comparison", OLD_TEXT * 2,
                                            ComparisonRights.PUBLIC_DOMAIN)],
                competitor_titles=["Garden Pond Basics for Beginners"], competitor_authors=["Imaginary Writer"])
    base.update(kw)
    return OriginalityInput(**base)


def statuses(result):
    return {c.check: c.status for c in result.checks}


def kinds(result, severity=None):
    return [f.check for f in result.findings if severity is None or f.severity == severity]


def test_clean_book_passes_but_never_claims_legal_clearance():
    result = run_originality(data())
    s = statuses(result)
    assert not result.findings, [f.message for f in result.findings]
    assert s[OriginalityCheck.PHRASE_MATCHING] == CheckStatus.PASS
    assert s[OriginalityCheck.EMBEDDING_SIMILARITY] == CheckStatus.NOT_EVALUABLE
    assert result.overall_status == CheckStatus.PASS  # the optional check does not count
    copyright_check = next(c for c in result.checks if c.check == OriginalityCheck.COPYRIGHT_RISK)
    assert "not legal clearance" in copyright_check.detail


def test_missing_material_is_not_evaluable_not_pass():
    result = run_originality(data(comparisons=[], competitor_titles=[], competitor_authors=[]))
    s = statuses(result)
    assert s[OriginalityCheck.PHRASE_MATCHING] == CheckStatus.NOT_EVALUABLE
    assert s[OriginalityCheck.TITLE_MATCHING] == CheckStatus.NOT_EVALUABLE
    assert result.overall_status == CheckStatus.NOT_EVALUABLE
    empty = run_originality(data(chapters=[]))
    assert all(c.status == CheckStatus.NOT_EVALUABLE for c in empty.checks)


def test_copied_passage_severity_depends_on_rights():
    chapters = clean_chapters()
    chapters[1] = replace(chapters[1], content=chapters[1].content + "\n\n" + OLD_TEXT)
    for rights, expected in ((ComparisonRights.SHORT_EXCERPT, FindingSeverity.SERIOUS),
                             (ComparisonRights.LICENSED, FindingSeverity.HIGH),
                             (ComparisonRights.PUBLIC_DOMAIN, FindingSeverity.MEDIUM)):
        comp = ComparisonText("c1", "Farm diary", "comparison", OLD_TEXT, rights)
        result = run_originality(data(chapters=chapters, comparisons=[comp]))
        phrase = [f for f in result.findings if f.check == OriginalityCheck.PHRASE_MATCHING]
        assert len(phrase) == 1 and phrase[0].severity == expected, rights
        assert phrase[0].evidence["longest_run"] >= 30 and phrase[0].evidence["excerpt"]
        assert phrase[0].location == "Chapter 2: Digging and Lining"
        assert phrase[0].blocking == (expected == FindingSeverity.SERIOUS)
    serious = run_originality(data(chapters=chapters, comparisons=[
        ComparisonText("c1", "Farm diary", "comparison", OLD_TEXT, ComparisonRights.SHORT_EXCERPT)]))
    assert serious.overall_status == CheckStatus.FAIL and serious.blocking_findings


def test_copy_of_another_own_book_is_high_not_serious():
    other = ComparisonText("book:x", "Other Book", "book", CHAPTER_A + "\n\n" + OLD_TEXT)
    result = run_originality(data(other_books=[other]))
    sims = [f for f in result.findings if f.check in (OriginalityCheck.INTERNAL_SIMILARITY,
                                                      OriginalityCheck.PHRASE_MATCHING)]
    assert sims and all(f.severity == FindingSeverity.HIGH for f in sims)


def test_chapter_repetition():
    chapters = clean_chapters()
    chapters[2] = replace(chapters[2], content=chapters[2].content + "\n\n" + CHAPTER_A.split("\n\n", 1)[1])
    result = run_originality(data(chapters=chapters))
    rep = [f for f in result.findings if f.check == OriginalityCheck.CHAPTER_REPETITION]
    assert rep and rep[0].evidence["other_chapter"] == "Chapter 1: Choosing a Spot"
    assert rep[0].evidence["repeated_words"] >= 12


def test_title_matching():
    assert title_score("Garden Pond Basics for Beginners", "garden pond basics for beginners!") == 100
    assert title_score("Pond in a Season", "Garden Pond Basics for Beginners") < 85
    result = run_originality(data(title="Garden Pond Basics for Beginner", subtitle=None))
    t = [f for f in result.findings if f.check == OriginalityCheck.TITLE_MATCHING]
    assert t[0].severity == FindingSeverity.SERIOUS and t[0].evidence["compared_kind"] == "competitor"
    own = run_originality(data(other_project_titles=["Pond in a Season"]))
    assert [f.severity for f in own.findings if f.check == OriginalityCheck.TITLE_MATCHING] == [FindingSeverity.HIGH]


def test_citations_and_quotations():
    chapters = clean_chapters()
    long_quote = " ".join(["word"] * 45)
    chapters[0] = replace(chapters[0], content=chapters[0].content +
                          "\n\nStudies show this works[^1]. See (Smith, 2019) for more.\n\n"
                          f'"{long_quote}"\n\n"Ponds are the eyes of the garden and the heart of the home," '
                          "people often say when they visit.\n")
    result = run_originality(data(chapters=chapters))
    cite = [f for f in result.findings if f.check == OriginalityCheck.CITATIONS]
    assert any("[^1]" in f.message or "footnote" in f.message.lower() for f in cite)
    quotes = sorted(f.severity.value for f in result.findings if f.check == OriginalityCheck.QUOTATIONS)
    assert quotes == ["HIGH", "MEDIUM"]


def test_trademarks_characters_and_watchlist():
    chapters = clean_chapters()
    chapters[0] = replace(chapters[0], content=chapters[0].content + "\n\nI bought a liner from Pondzilla.\n")
    result = run_originality(data(chapters=chapters, watchlist=["Pondzilla"]))
    tm = [f for f in result.findings if f.check == OriginalityCheck.TRADEMARK_RISK]
    assert [f.severity for f in tm] == [FindingSeverity.MEDIUM] and tm[0].evidence["term"] == "Pondzilla"
    titled = run_originality(data(title="Pondzilla Pond Guide", watchlist=["Pondzilla"]))
    assert FindingSeverity.SERIOUS in [f.severity for f in titled.findings if f.check == OriginalityCheck.TRADEMARK_RISK]
    chapters[1] = replace(chapters[1], content=chapters[1].content + "\n\nMickey Mouse visits the pond.\n")
    guide = run_originality(data(chapters=chapters))
    story = run_originality(data(chapters=chapters, book_type=BookType.CHILDRENS_STORY))
    char = OriginalityCheck.CHARACTER_BRAND_SCREEN
    assert [f.severity for f in guide.findings if f.check == char] == [FindingSeverity.HIGH]
    assert [f.severity for f in story.findings if f.check == char] == [FindingSeverity.SERIOUS]
    chapters[2] = replace(chapters[2], content=chapters[2].content + "\n\nAs Imaginary Writer says, dig deep.\n")
    named = run_originality(data(chapters=chapters))
    assert any(f.evidence.get("author") == "Imaginary Writer" for f in named.findings)


def test_embedding_check_uses_injected_embedder():
    def same(texts):
        return [[1.0, 0.0, 0.0] for _ in texts]

    def different(texts):
        return [[1.0, 0.0] if i < 3 else [0.0, 1.0] for i, _ in enumerate(texts)]

    def failing(texts):
        raise RuntimeError("offline")

    s_same = run_originality(data(embedder=same))
    assert statuses(s_same)[OriginalityCheck.EMBEDDING_SIMILARITY] == CheckStatus.WARNING
    assert statuses(run_originality(data(embedder=different)))[OriginalityCheck.EMBEDDING_SIMILARITY] == CheckStatus.PASS
    failed = run_originality(data(embedder=failing))
    detail = next(c.detail for c in failed.checks if c.check == OriginalityCheck.EMBEDDING_SIMILARITY)
    assert "offline" in detail
    assert statuses(failed)[OriginalityCheck.EMBEDDING_SIMILARITY] == CheckStatus.NOT_EVALUABLE


def test_markdown_formatting_does_not_hide_matches():
    chapters = [ChapterText(1, "One", "# One\n\n" + OLD_TEXT.replace("small round pool", "**small round pool**"))]
    comp = ComparisonText("c1", "Farm diary", "comparison", OLD_TEXT, ComparisonRights.SHORT_EXCERPT)
    result = run_originality(data(chapters=chapters, comparisons=[comp]))
    assert OriginalityCheck.PHRASE_MATCHING in kinds(result, FindingSeverity.SERIOUS)
