"""Quality Control logic (no database). Every check returns PASS, WARNING, FAIL or NOT_EVALUABLE."""

from __future__ import annotations

from dataclasses import replace

from kdp_autopilot.domain.enums import (
    AIDisclosure,
    BookType,
    CheckStatus,
    QualityCategory,
    RevisionSource,
    RightsBasis,
)
from kdp_autopilot.quality.checks import (
    Declaration,
    OriginalitySummary,
    QualityInput,
    readability_scores,
    run_quality,
)
from kdp_autopilot.quality.text import ChapterText
from tests.quality_data import clean_chapters

DECLARED = Declaration(RightsBasis.OWN_ORIGINAL, AIDisclosure.AI_GENERATED, AIDisclosure.NONE, AIDisclosure.NONE)
CLEAN_ORIGINALITY = OriginalitySummary(report_id=1, status=CheckStatus.PASS, open_blocking=0, open_warnings=0,
                                       reviewed=True)


def data(**kw) -> QualityInput:
    chapters = clean_chapters()
    base = dict(title="Pond in a Season", subtitle="A Practical Guide to Small Wildlife Ponds",
                book_type=BookType.NONFICTION_GUIDE, chapters=chapters, toc_titles=[c.title for c in chapters],
                chapter_validation={c.title: CheckStatus.PASS for c in chapters},
                target_reader="Adult gardeners building their first pond", reading_level="General adult",
                revision_sources=frozenset({RevisionSource.MANUAL_CLAUDE}), declaration=DECLARED,
                originality=CLEAN_ORIGINALITY, competitor_titles=["Garden Pond Basics for Beginners"],
                competitor_authors=["Imaginary Writer"])
    base.update(kw)
    return QualityInput(**base)


def by_key(result):
    return {c.key: c for c in result.checks}


def test_every_check_has_a_valid_status_and_category():
    result = run_quality(data())
    assert len(result.checks) == 32  # v0.15 added claims_verified and contradictions; v0.16 quotations_reviewed;
    # v0.21 picture_pages (a written book promising pages to color or trace)
    assert {c.category for c in result.checks} == set(QualityCategory)
    assert all(isinstance(c.status, CheckStatus) for c in result.checks)
    assert len({c.key for c in result.checks}) == len(result.checks)


def test_clean_text_passes_content_checks():
    checks = by_key(run_quality(data()))
    for key in ("grammar", "spelling", "readability", "completeness", "repetition", "unsupported_claims",
                "citations", "audience", "consistency", "rights", "ai_disclosure", "metadata_title",
                "ip_risk", "target_audience", "claims_verified", "contradictions"):
        assert checks[key].status == CheckStatus.PASS, (key, checks[key].detail, checks[key].evidence)
    assert checks["accuracy"].status == CheckStatus.NOT_EVALUABLE and checks["accuracy"].owner_confirmable
    assert not checks["accuracy"].blocks_approval


def test_later_phase_checks_never_pass_and_block():
    result = run_quality(data())
    formatting = result.category(QualityCategory.FORMATTING)
    assert len(formatting) == 10 and all(c.status == CheckStatus.NOT_EVALUABLE for c in formatting)
    assert all(c.blocks_approval for c in formatting)
    keys = {c.key for c in result.blockers}
    assert {"metadata_listing", "description", "page_dimensions", "epub_structure"} <= keys
    assert result.category_status(QualityCategory.FORMATTING) == CheckStatus.NOT_EVALUABLE
    assert result.overall_status == CheckStatus.NOT_EVALUABLE


def test_missing_inputs_are_not_evaluable():
    checks = by_key(run_quality(data(declaration=None, originality=None, target_reader=None, book_type=None)))
    for key in ("rights", "ai_disclosure", "ip_risk", "audience", "target_audience"):
        assert checks[key].status == CheckStatus.NOT_EVALUABLE, key
        assert checks[key].blocks_approval, key
    empty = by_key(run_quality(data(chapters=[], toc_titles=[])))
    assert empty["completeness"].status == CheckStatus.FAIL
    assert empty["grammar"].status == CheckStatus.NOT_EVALUABLE


def test_ai_disclosure_must_match_the_records():
    honest = Declaration(RightsBasis.OWN_ORIGINAL, AIDisclosure.NONE, AIDisclosure.NONE, AIDisclosure.NONE)
    assert by_key(run_quality(data(declaration=honest)))["ai_disclosure"].status == CheckStatus.FAIL
    own = data(declaration=honest, revision_sources=frozenset({RevisionSource.OWNER_EDIT}))
    assert by_key(run_quality(own))["ai_disclosure"].status == CheckStatus.PASS
    not_confirmed = replace(DECLARED, rights_basis=RightsBasis.NOT_CONFIRMED)
    assert by_key(run_quality(data(declaration=not_confirmed)))["rights"].status == CheckStatus.NOT_EVALUABLE


def test_originality_results_flow_into_compliance():
    blocked = replace(CLEAN_ORIGINALITY, open_blocking=2)
    checks = by_key(run_quality(data(originality=blocked)))
    assert checks["ip_risk"].status == CheckStatus.FAIL and checks["rights"].status == CheckStatus.FAIL
    warned = by_key(run_quality(data(originality=replace(CLEAN_ORIGINALITY, open_warnings=1))))
    assert warned["ip_risk"].status == CheckStatus.WARNING


def test_grammar_spelling_and_allowlist():
    chapters = clean_chapters()
    chapters[0] = replace(chapters[0], content=chapters[0].content +
                          "\n\nThe the liner is a apple of a thing , really!!\n\nThe nymphaea floats beside the "
                          "qwzxplant and the flarbnoggle.\n")
    checks = by_key(run_quality(data(chapters=chapters)))
    grammar = checks["grammar"]
    assert grammar.status == CheckStatus.WARNING
    assert any("The the" in e for e in grammar.evidence) and any("a apple" in e for e in grammar.evidence)
    assert any("punctuation" in e.lower() for e in grammar.evidence)
    assert checks["spelling"].status == CheckStatus.WARNING
    assert any("flarbnoggle" in e for e in checks["spelling"].evidence)
    allowed = by_key(run_quality(data(chapters=chapters,
                                      spelling_allowlist=frozenset({"nymphaea", "qwzxplant", "flarbnoggle"}))))
    assert allowed["spelling"].status == CheckStatus.PASS
    gibberish = [ChapterText(1, "One", "# One\n\n" + "Zorbly quaxing flimbers drondle the snaggle wump. " * 10)]
    assert by_key(run_quality(data(chapters=gibberish, toc_titles=["One"])))["spelling"].status == CheckStatus.FAIL


def test_readability_against_age_range():
    ease, grade = readability_scores("The cat sat on the mat. " * 10)
    assert ease > 90 and grade < 2
    hard = [ChapterText(1, "One", "# One\n\n" + (
        "Comprehensive understanding of hydrological considerations necessitates sophisticated evaluation "
        "of environmental interdependencies. ") * 6)]
    kids = data(chapters=hard, toc_titles=["One"], age_range="4-7", book_type=BookType.CHILDRENS_STORY)
    checks = by_key(run_quality(kids))
    assert checks["readability"].status == CheckStatus.WARNING
    assert checks["target_audience"].status == CheckStatus.WARNING
    no_age = data(book_type=BookType.CHILDRENS_STORY)
    assert by_key(run_quality(no_age))["target_audience"].status == CheckStatus.FAIL


def test_completeness_and_consistency():
    checks = by_key(run_quality(data(missing_chapters=["Plants and Wildlife"])))
    assert checks["completeness"].status == CheckStatus.FAIL
    failing = data(chapter_validation={"Choosing a Spot": CheckStatus.FAIL})
    assert by_key(run_quality(failing))["completeness"].status == CheckStatus.FAIL
    chapters = clean_chapters()
    chapters[1] = replace(chapters[1], content=chapters[1].content.replace("# Digging and Lining", "# Fish Care")
                          + "\n\nPick a colour you like.\n")
    chapters[2] = replace(chapters[2], content=chapters[2].content + "\n\nThe color of the water changes.\n")
    issues = by_key(run_quality(data(chapters=chapters))) ["consistency"]
    assert issues.status == CheckStatus.WARNING
    assert any("Fish Care" in e for e in issues.evidence) and any("colour" in e for e in issues.evidence)


def test_claims_citations_and_repetition():
    chapters = clean_chapters()
    chapters[0] = replace(chapters[0], content=chapters[0].content +
                          "\n\nThis method is guaranteed to work. About 80% of ponds leak in year one.\n\n"
                          "Experts agree on this point[^a]. Sources say [SOURCE NEEDED: liner lifespan].\n\n"
                          "Every pond keeper should test the water at least once a week in summer.\n\n"
                          "Every pond keeper should test the water at least once a week in summer.\n")
    checks = by_key(run_quality(data(chapters=chapters)))
    assert checks["unsupported_claims"].status == CheckStatus.WARNING
    assert any("guaranteed" in e for e in checks["unsupported_claims"].evidence)
    assert any("80%" in e for e in checks["unsupported_claims"].evidence)
    assert checks["citations"].status == CheckStatus.FAIL
    assert checks["repetition"].status == CheckStatus.WARNING


def test_title_metadata_and_content_policy():
    assert by_key(run_quality(data(title="Best Seller Pond Guide")))["metadata_title"].status == CheckStatus.FAIL
    assert by_key(run_quality(data(title="Garden Pond Basics for Beginners")))["metadata_title"].status == \
        CheckStatus.FAIL
    assert by_key(run_quality(data(subtitle="pond, garden, liner, fish, frogs")))["metadata_title"].status == \
        CheckStatus.WARNING
    assert by_key(run_quality(data(title="")))["metadata_title"].status == CheckStatus.FAIL
    chapters = clean_chapters()
    chapters[0] = replace(chapters[0], content=chapters[0].content + "\n\nAs an AI language model, I can help.\n")
    assert by_key(run_quality(data(chapters=chapters)))["content_policy"].status == CheckStatus.FAIL
    chapters = clean_chapters()
    chapters[0] = replace(chapters[0], content=chapters[0].content + "\n\nPlease leave a 5-star review!\n")
    policy = by_key(run_quality(data(chapters=chapters)))["content_policy"]
    assert policy.status == CheckStatus.WARNING and any("review" in e for e in policy.evidence)


def test_childrens_books_screen_adult_themes():
    story = [ChapterText(1, "One", "# One\n\nThe little frog found a beer can by the pond and hopped away "
                                   "to tell his mother about the strange shiny thing he saw.\n")]
    checks = by_key(run_quality(data(chapters=story, toc_titles=["One"], age_range="3-6",
                                     book_type=BookType.CHILDRENS_STORY)))
    assert checks["audience"].status == CheckStatus.WARNING and "beer" in checks["audience"].evidence
