"""v0.19.4: UK English is not misspelt, long sentences are shown, and own-wording quotations can be decided at once."""

from __future__ import annotations

from sqlalchemy import select

from kdp_autopilot.db.models import ManuscriptVersion, QuotationReview
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import CheckStatus
from kdp_autopilot.quality.checks import QualityInput, check_consistency, check_grammar, check_spelling
from kdp_autopilot.quality.text import ChapterText
from kdp_autopilot.services import proofread as pr
from kdp_autopilot.services import quotations as quotes_svc
from tests.test_claims import _version_with
from tests.test_qc_workspace import _page, page_ctx  # noqa: F401 - fixture

UK = ("# One\n\nPick your favourite colour and get your colouring pencils. Start in the centre of the page. Can "
      "you recognise all the colours? We practise every day and travelled far. Boing, boing! Zoom!")
UK2 = "# Two\n\nMore practice makes it easy. Trace the colour line across the centre of the page today."


def data(*texts: str) -> QualityInput:
    chapters = [ChapterText(i, t.splitlines()[0].lstrip("# "), t) for i, t in enumerate(texts, 1)]
    return QualityInput(title="T", subtitle=None, book_type=None, chapters=chapters,
                        toc_titles=[c.title for c in chapters])


def test_uk_spellings_and_sound_words_are_not_unknown():
    check = check_spelling(data(UK))
    assert check.status == CheckStatus.PASS
    assert "UK spellings, accepted: centre, colour, colouring, colours, favourite, recognise" in \
        check.evidence[0]


def test_real_misspellings_are_still_found_beside_uk_ones():
    check = check_spelling(data(UK + " The cat sat on teh mat and recieved a gift."))
    assert check.status in (CheckStatus.WARNING, CheckStatus.FAIL)
    listed = " ".join(check.evidence)
    assert "teh" in listed and "recieved" in listed and "colour (" not in listed
    assert "UK spellings, accepted" in check.evidence[-1]


def test_practice_and_practise_are_both_right_in_a_uk_book_but_not_a_us_one():
    assert check_consistency(data(UK, UK2)).status == CheckStatus.PASS
    us = check_consistency(data(UK.replace("colour", "color").replace("centre", "center")
                                .replace("favourite", "favorite"), UK2.replace("colour", "color")
                                .replace("centre", "center")))
    assert "Mixed spellings: practice / practise" in us.evidence
    assert "Mixed spellings: color / colour" not in us.evidence  # "colours", "colouring" are other words


def test_long_sentences_are_listed():
    long = "Trace " + " ".join(["the line"] * 25) + " to the end."
    found = check_grammar(data("# One\n\n" + long))
    assert "1 sentence(s) longer than 45 words" in found.evidence
    assert any(e.startswith("Long sentence (54 words): 'Trace the line the line") for e in found.evidence)


def test_proofreading_keeps_uk_spelling():
    assert "UK spellings (colour, centre" in pr.SYSTEM and "stay UK" in pr.SYSTEM


PROMPTS = ['"Help each caterpillar crawl across to its leaf. Start at the star and go this way."',
           '"Round and round, into the middle. Give each snail a shell!"',
           '"You worked so hard! This certificate is just for you, little one."']


def test_mark_own_wording_decides_only_the_open_ones(session_factory):
    _, vid = _version_with(session_factory, *PROMPTS)
    with session_scope(session_factory) as s:
        keys = [q.quote.key for q in quotes_svc.quotations_for_version(s, s.get(ManuscriptVersion, vid))]
        assert len(keys) == 3
        quotes_svc.record_decision(s, vid, keys[0], quotes_svc.NEEDS_REWRITE)
        assert quotes_svc.mark_own_wording(s, vid, keys) == 2
        assert quotes_svc.mark_own_wording(s, vid, keys) == 0
        decided = quotes_svc.disposition_map(s, s.get(ManuscriptVersion, vid).manuscript.project_id)
    assert decided == {keys[0]: quotes_svc.NEEDS_REWRITE, keys[1]: quotes_svc.ORIGINAL, keys[2]: quotes_svc.ORIGINAL}


def test_page_marks_all_shown_after_confirmation(page_ctx):  # noqa: F811
    _version_with(page_ctx.session_factory, *PROMPTS)
    at = _page()
    assert not at.exception, at.exception
    assert "Mark all 3 shown as my own wording" in [e.label for e in at.expander]
    button = next(b for b in at.button if b.label == "Mark them as my own wording")
    button.click().run()
    assert any("Tick the confirmation first" in e.value for e in at.error)
    with session_scope(page_ctx.session_factory) as s:
        assert s.scalar(select(QuotationReview)) is None
    next(c for c in at.checkbox if c.key.startswith("quote_bulk_ok_")).check()
    next(b for b in at.button if b.label == "Mark them as my own wording").click().run()
    assert not at.exception, at.exception
    assert any("3 quotation(s) marked as your own wording" in m.value for m in at.success)
    with session_scope(page_ctx.session_factory) as s:
        assert {r.disposition for r in s.scalars(select(QuotationReview))} == {quotes_svc.ORIGINAL}
        assert s.query(QuotationReview).count() == 3
