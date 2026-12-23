"""v0.19.3: letter names are not grammar mistakes, and approved chapters can be proofread by Claude or OpenRouter.
Every fix becomes a proposed correction; OpenRouter is faked."""

from __future__ import annotations

import json

import pytest
import streamlit as st
from sqlalchemy import select
from streamlit.testing.v1 import AppTest

from kdp_autopilot.ai import openrouter as orc
from kdp_autopilot.config import Settings, reset_settings_cache
from kdp_autopilot.db.models import ManuscriptCorrection, ManuscriptVersion
from kdp_autopilot.domain.enums import RevisionSource
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.quality.checks import QualityInput, check_grammar
from kdp_autopilot.quality.text import ChapterText
from kdp_autopilot.services import book_factory as bf
from kdp_autopilot.services import corrections as corr
from kdp_autopilot.services import manuscripts as ms
from kdp_autopilot.services import openrouter as orr
from kdp_autopilot.services import originality as og
from kdp_autopilot.services import proofread as pr
from kdp_autopilot.services.bootstrap import bootstrap
from tests.test_openrouter import KEY, FakeOpenRouter
from tests.test_quality_ui import saved_version


def grammar(text: str) -> tuple[str, ...]:
    data = QualityInput(title="T", subtitle=None, book_type=None, chapters=[ChapterText(1, "One", text)],
                        toc_titles=["One"])
    return check_grammar(data).evidence


# --- letter names (the false alarms in a handwriting book) -------------------------------------------------------

def test_letter_names_and_letter_rows_are_not_grammar_mistakes():
    text = ("Trace the letter z: z z z. Now write b b on the line. A is for apple. Lowercase a is round. "
            "Draw an S with one smooth curve. Write a U, then an F, then a B. Find an X in the picture.")
    assert grammar(text) == ()


def test_real_mistakes_are_still_found():
    found = grammar("I saw a apple and an dog. It was was late. Draw a S here and an B there.")
    assert "Check the article: 'a apple'" in found and "Check the article: 'an dog'" in found
    assert "Repeated word: 'was was'" in found
    assert "Check the article: 'a S'" in found and "Check the article: 'an B'" in found


# --- the answer --------------------------------------------------------------------------------------------------

def test_parse_reads_fenced_or_plain_json_and_refuses_the_rest():
    assert pr.parse('```json\n{"fixes": [{"find": "teh", "replace": "the"}]}\n```')[0].replace == "the"
    assert pr.parse('{"fixes": []}') == []
    for bad in ("No mistakes found!", '{"fixes": "none"}', ""):
        with pytest.raises(pr.ProofreadError):
            pr.parse(bad)


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("KDP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("KDP_ENVIRONMENT", "test")
    monkeypatch.setenv("OPENROUTER_API_KEY", KEY)
    monkeypatch.chdir(tmp_path)
    reset_settings_cache()
    st.cache_resource.clear()
    ctx = bootstrap(Settings(environment="test", data_dir=tmp_path / "data"))
    yield ctx
    ctx.engine.dispose()
    reset_settings_cache()
    st.cache_resource.clear()


def first_chapter(ctx, version_id) -> pr.Chapter:
    with session_scope(ctx.session_factory) as s:
        return pr.chapters(s, version_id)[0]


def fixes(*pairs) -> str:
    return json.dumps({"fixes": [{"find": f, "replace": r, "why": "spelling"} for f, r in pairs]})


def test_fixes_become_proposed_corrections_and_the_approved_text_does_not_change(env):
    _, version_id = saved_version(env)
    chapter = first_chapter(env, version_id)
    with session_scope(env.session_factory) as s:
        before = og.get_version(s, version_id).content_hash
        result = pr.apply(s, version_id, chapter.chapter_id, fixes(
            ("Paragraph 0 explains another detail.", "Paragraph 0 explains one more detail."),  # found once: kept
            ("explains another detail.", "explains a detail."),  # in every paragraph: not unique, skipped
            ("not in the text at all", "x"),  # not found: skipped
            ("Paragraph 1 explains", "Paragraph 1 explains"),  # no change: ignored
        ), tool="OpenRouter (test/model)")
        rows = s.scalars(select(ManuscriptCorrection)).all()
        after = og.get_version(s, version_id).content_hash
        locked = ms.is_locked(s, og.get_version(s, version_id).manuscript_id)
    assert len(result.proposed) == 1 and len(result.skipped) == 2
    assert any("appears" in m for m in result.skipped) and any("not in this chapter" in m for m in result.skipped)
    (row,) = rows
    assert row.original_text == "Paragraph 0 explains another detail." and row.decided_at is None
    assert row.finding_summary.startswith("Proofreading fix from OpenRouter (test/model)")
    assert before == after and locked  # nothing changes until the owner accepts


def test_prompt_has_the_chapter_text_the_findings_and_the_rules(env):
    _, version_id = saved_version(env)
    chapter = pr.Chapter(1, "Letters", "Trace a apple and the the line.", ("Check the article: 'a apple'",))
    request = pr.request_for(chapter)
    assert "CHAPTER TEXT:\nTrace a apple and the the line." in request.prompt
    assert "- Check the article: 'a apple'" in request.prompt
    assert "are intentional: leave them" in request.system and "Do not add or remove content" in request.system
    with pytest.raises(pr.ProofreadError, match="longer than"):
        pr.request_for(pr.Chapter(1, "Huge", "word " * 20_000, ()))
    assert first_chapter(env, version_id).text.startswith("# ")


# --- Quality Control --------------------------------------------------------------------------------------------

QC = """
from kdp_autopilot.services.bootstrap import bootstrap
from kdp_autopilot.ui import quality_pages
quality_pages.render_quality_control(bootstrap())
"""


def test_quality_control_proofreads_with_a_preview_then_saves_or_proposes(env, monkeypatch):
    _, version_id = saved_version(env)
    at = AppTest.from_string(QC, default_timeout=120).run()
    assert not at.exception, at.exception
    assert [t.label for t in at.tabs][8] == "Fix and proofread"
    assert at.radio(key="qc_fix_tool").value == "proofread"  # nothing flagged, no short chapter
    labels = at.selectbox(key=f"qc_pf_{version_id}_chapter").options
    assert labels and not [o for o in labels if "(s)" in o]  # "1 finding", "4 findings", never "finding(s)"
    assert "Proofread this chapter with OpenRouter" not in [b.label for b in at.button]  # OpenRouter is off
    box = next(t for t in at.text_area if t.label == "Paste Claude's proofreading answer here")
    box.set_value(fixes(("Paragraph 0 explains another detail.", "Paragraph 0 explains one more detail."),
                        ("not in the text at all", "x"))).run()
    next(b for b in at.button if b.label == "Use Claude's answer").click().run()
    assert not at.exception, at.exception
    assert any("1 fix for" in m.value for m in at.success)
    assert any("not in this chapter" in c.value for c in at.caption)
    with session_scope(env.session_factory) as s:
        assert s.scalar(select(ManuscriptCorrection)) is None  # a preview stores nothing
    next(b for b in at.button if b.label == "Apply the ticked fixes and save a new version").click().run()
    assert not at.exception, at.exception
    assert any("Saved as version 2" in m.value for m in at.success)
    with session_scope(env.session_factory) as s:
        new = s.scalar(select(ManuscriptVersion).where(ManuscriptVersion.version_no == 2))
        texts = [r.content for _, r in ms.version_chapters(s, new)]
        assert og.get_version(s, version_id).locked_at is not None  # the approved version is unchanged
    assert "Paragraph 0 explains one more detail." in texts[0]
    next(b for b in at.button if b.label == "Keep fixing first").click().run()
    assert not at.exception, at.exception
    assert at.radio(key="qc_fix_tool").value == "proofread" and not any("Saved as" in m.value for m in at.success)
    with session_scope(env.session_factory) as s:
        assert s.get(ManuscriptVersion, new.id).locked_at is None  # putting it off approves nothing

    with session_scope(env.session_factory) as s:
        orr.save_prefs(s, orr.OpenRouterPrefs(enabled=True))
    fake = FakeOpenRouter(content=fixes(("Paragraph 1 explains another detail.", "Paragraph 1 explains more.")))
    monkeypatch.setattr(orc, "urllib_transport", fake)
    at = AppTest.from_string(QC, default_timeout=120).run()
    assert fake.calls == []
    next(b for b in at.button if b.label == "Proofread this chapter with OpenRouter").click().run()
    assert not at.exception, at.exception
    assert len(fake.calls) == 1
    next(b for b in at.button if b.label == "Discard and start again").click().run()
    assert not at.exception, at.exception
    assert not any("Nothing is changed yet" in m.value for m in at.success)  # the preview is gone, nothing was stored
    with session_scope(env.session_factory) as s:
        assert s.scalar(select(ManuscriptCorrection).where(ManuscriptCorrection.status == corr.PROPOSED)) is None
    next(b for b in at.button if b.label == "Proofread this chapter with OpenRouter").click().run()
    assert not at.exception, at.exception
    assert len(fake.calls) == 2
    next(b for b in at.button if b.label == "Send to Corrections instead").click().run()
    assert not at.exception, at.exception
    assert any("1 correction proposed" in m.value for m in at.success)
    with session_scope(env.session_factory) as s:
        rows = s.scalars(select(ManuscriptCorrection).order_by(ManuscriptCorrection.id)).all()
        hist = orr.history(s)
    assert [r.status for r in rows] == [corr.APPLIED, corr.PROPOSED]
    assert rows[1].original_text == "Paragraph 1 explains another detail." and "OpenRouter" in rows[1].finding_summary
    assert len(hist) == 2 and all(h.task == "Editing" and h.free for h in hist)


# --- answers as free models write them ---------------------------------------------------------------------------

def test_parse_understands_other_shapes_and_key_names():
    expected = [pr.Fix("teh cat", "the cat", "typo")]
    for answer in ('[{"find": "teh cat", "replace": "the cat", "why": "typo"}]',
                   '{"corrections": [{"original": "teh cat", "corrected": "the cat", "reason": "typo"},]}',
                   'Here you go:\n```json\n{"fixes": [{"Find": "teh cat", "Replace": "the cat", "Why": "typo"}]}\n```',
                   '{"find": "teh cat", "replace": "the cat", "explanation": "typo"}'):
        assert pr.parse(answer) == expected, answer
    with pytest.raises(pr.ProofreadError):
        pr.parse('{"fixes": [{"wrong_key": "x"}]}')


CURLY = ("# Letters\n\n“Trace each leter from left to right,” says Ted. Colour the star.\n\nWrite the the word "
         "cat.\n\nWrite the the word sun.\n\nGreat job today!")


def test_draft_places_fixes_despite_straight_quotes_and_refuses_unsafe_ones(env):
    pid, vid = saved_version(env, lock=False)
    with session_scope(env.session_factory) as s:
        cid = pr.chapters(s, vid)[0].chapter_id
        ms.add_revision(s, cid, CURLY, source=RevisionSource.OWNER_EDIT)
        vid = ms.create_version(s, bf.get_project(s, pid).manuscript.id).id
        answer = json.dumps({"fixes": [
            {"find": '"Trace each leter from left to right," says', "replace": '"Trace each letter from left to '
                                                                              'right," says', "why": "spelling"},
            {"find": "Colour the star.", "replace": "Color the star.", "why": "US spelling"},
            {"find": "Write the the word", "replace": "Write the word", "why": "repeated word"},
            {"find": "Write the the word cat.", "replace": "Write the word cat.", "why": "repeated word"},
            {"find": "leter from left", "replace": "letter from left", "why": "overlap"},
            {"find": "Great job today!", "replace": "", "why": "delete"},
        ]})
        draft = pr.draft(s, vid, cid, answer, tool="OpenRouter (m)")
        assert s.query(ManuscriptCorrection).count() == 0
    assert [(f.original, f.replacement) for f in draft.fixes] == [
        ("“Trace each leter from left to right,” says", "“Trace each letter from left to right,” says"),
        ("Write the the word cat.", "Write the word cat.")]
    notes = " ".join(draft.skipped)
    assert "Fix 2" in notes and "UK spelling to US" in notes  # colour stays colour
    assert "Fix 3" in notes and "appears 2 times" in notes
    assert "Fix 5" in notes and "overlaps fix 1" in notes
    assert "Fix 6" in notes and "delete text" in notes
    with session_scope(env.session_factory) as s:
        saved = pr.save(s, draft, [True, False], apply=True)
        new = og.get_version(s, saved.version_id)
        text = next(r.content for e, r in ms.version_chapters(s, new) if e["chapter_id"] == cid)
    assert "“Trace each letter from left to right,” says Ted." in text and "Write the the word cat." in text
