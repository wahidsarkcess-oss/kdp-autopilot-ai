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
from kdp_autopilot.db.models import ManuscriptCorrection
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.quality.checks import QualityInput, check_grammar
from kdp_autopilot.quality.text import ChapterText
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


def test_quality_control_proofreads_with_claude_or_openrouter(env, monkeypatch):
    _, version_id = saved_version(env)
    at = AppTest.from_string(QC, default_timeout=120).run()
    assert not at.exception, at.exception
    assert [t.label for t in at.tabs][8] == "Fix and proofread"
    assert "Proofread it with OpenRouter" not in [e.label for e in at.expander]  # OpenRouter is off
    box = next(t for t in at.text_area if t.label == "Paste Claude's proofreading answer here")
    box.set_value(fixes(("Paragraph 0 explains another detail.", "Paragraph 0 explains one more detail."))).run()
    next(b for b in at.button if b.label == "Propose Claude's fixes as corrections").click().run()
    assert not at.exception, at.exception
    assert any("1 correction(s) proposed" in m.value for m in at.success)

    with session_scope(env.session_factory) as s:
        orr.save_prefs(s, orr.OpenRouterPrefs(enabled=True))
    fake = FakeOpenRouter(content=fixes(("Paragraph 1 explains another detail.", "Paragraph 1 explains more.")))
    monkeypatch.setattr(orc, "urllib_transport", fake)
    at = AppTest.from_string(QC, default_timeout=120).run()
    assert "Proofread it with OpenRouter" in [e.label for e in at.expander] and fake.calls == []
    next(b for b in at.button if b.label == "Proofread this chapter with OpenRouter").click().run()
    assert not at.exception, at.exception
    assert len(fake.calls) == 1
    with session_scope(env.session_factory) as s:
        rows = s.scalars(select(ManuscriptCorrection).order_by(ManuscriptCorrection.id)).all()
        (hist,) = orr.history(s)
    assert [r.original_text for r in rows] == ["Paragraph 0 explains another detail.",
                                               "Paragraph 1 explains another detail."]
    assert "OpenRouter" in rows[1].finding_summary and all(r.decided_at is None for r in rows)
    assert hist.task == "Editing" and hist.free
