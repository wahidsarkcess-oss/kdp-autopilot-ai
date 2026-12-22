"""v0.19.5: making a short chapter longer with OpenRouter or Claude. The result is a proposed correction; existing
paragraphs must be kept word for word. OpenRouter is faked."""

from __future__ import annotations

import pytest
import streamlit as st
from sqlalchemy import select
from streamlit.testing.v1 import AppTest

from kdp_autopilot.ai import openrouter as orc
from kdp_autopilot.config import Settings, reset_settings_cache
from kdp_autopilot.db.models import Chapter, ManuscriptCorrection
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import RevisionSource
from kdp_autopilot.services import book_factory as bf
from kdp_autopilot.services import corrections as corr
from kdp_autopilot.services import lengthen as ln
from kdp_autopilot.services import manuscripts as ms
from kdp_autopilot.services import openrouter as orr
from kdp_autopilot.services import originality as og
from kdp_autopilot.services.bootstrap import bootstrap
from tests.book_data import chapter_text, seed_scored_niche
from tests.test_book_factory import build_to_briefs, chapter_ids, write_all
from tests.test_openrouter import KEY, FakeOpenRouter


def short_book(factory) -> tuple[str, int, int, str]:
    """A saved version whose first chapter is much shorter than the others (too short to approve, so unlocked)."""
    niche_id = seed_scored_niche(factory)
    with session_scope(factory) as s:
        pid = bf.create_project(s, niche_id).id
    build_to_briefs(factory, pid)
    write_all(factory, pid)
    cid = chapter_ids(factory, pid)[0]
    with session_scope(factory) as s:
        title = s.get(Chapter, cid).title
        short = chapter_text(title, 30)
        ms.add_revision(s, cid, short, source=RevisionSource.OWNER_EDIT)
        version = ms.create_version(s, bf.get_project(s, pid).manuscript.id)
        return pid, version.id, cid, short


def longer(short: str, extra: int = 6) -> str:
    more = "\n\n".join(f"Practice page {i}: trace the word cat, then copy it on the line below." for i in range(extra))
    return short.rstrip() + "\n\n" + more + "\n"


def test_short_chapters_are_found_with_a_length_to_aim_for(session_factory):
    _, vid, cid, _ = short_book(session_factory)
    with session_scope(session_factory) as s:
        found = {c.chapter_id: c for c in ln.chapters(s, vid)}
        request = ln.request_for(s, vid, cid)
        others = [c for c in found.values() if c.chapter_id != cid]
        with pytest.raises(ln.LengthenError, match="as long as the others"):
            ln.request_for(s, vid, others[0].chapter_id)
    assert found[cid].short and not any(c.short for c in others)
    median = sorted(c.words for c in found.values())[1]
    assert found[cid].target == max(200, int(round(median * 0.9)))  # the chapter's own target is 200
    assert f"about {found[cid].target:,} words" in request.prompt and found[cid].text in request.prompt
    assert "Keep every paragraph that is already in the chapter exactly" in request.system
    assert "UK spellings stay UK" in request.system and "no quotations" in request.system


def test_a_longer_chapter_becomes_one_proposed_correction(session_factory):
    _, vid, cid, short = short_book(session_factory)
    with session_scope(session_factory) as s:
        before = og.get_version(s, vid).content_hash
        done = ln.apply(s, vid, cid, "```markdown\n" + longer(short) + "```", tool="OpenRouter (test/model)")
        row = s.get(ManuscriptCorrection, done.correction_id)
        assert row.original_text == short.strip() and row.proposed_text == longer(short).strip()
        assert row.status == corr.PROPOSED and done.words_after > done.words_before
        assert "made longer by OpenRouter (test/model)" in row.finding_summary
        assert og.get_version(s, vid).content_hash == before  # nothing changes until accepted
        corr.accept(s, row.id)
        new_version = corr.apply_accepted(s, og.get_version(s, vid).manuscript.project_id)
        texts = {e["chapter_id"]: r.content for e, r in ms.version_chapters(s, new_version)}
    assert texts[cid].strip() == longer(short).strip()


def test_answers_that_drop_or_change_existing_text_are_refused(session_factory):
    _, vid, cid, short = short_book(session_factory)
    paragraphs = short.split("\n\n")
    with session_scope(session_factory) as s:
        with pytest.raises(ln.LengthenError, match="changed or left out 1 paragraph"):
            ln.apply(s, vid, cid, longer("\n\n".join(paragraphs[:1] + paragraphs[2:])))
        with pytest.raises(ln.LengthenError, match="changed or left out"):
            ln.apply(s, vid, cid, longer(short.replace("Paragraph 1", "Page 1")))
        with pytest.raises(ln.LengthenError, match="should start with the chapter's heading"):
            ln.apply(s, vid, cid, "Sure! Here is the chapter:\n\n" + longer(short))
        with pytest.raises(ln.LengthenError, match="not longer"):
            ln.apply(s, vid, cid, short)
        assert s.scalar(select(ManuscriptCorrection)) is None


# --- the page ---------------------------------------------------------------------------------------------------

QC = """
from kdp_autopilot.services.bootstrap import bootstrap
from kdp_autopilot.ui import quality_pages
quality_pages.render_quality_control(bootstrap())
"""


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


def test_quality_control_makes_a_chapter_longer_with_openrouter_or_claude(env, monkeypatch):
    _, vid, cid, short = short_book(env.session_factory)
    at = AppTest.from_string(QC, default_timeout=120).run()
    assert not at.exception, at.exception
    assert "Make it longer with OpenRouter" not in [e.label for e in at.expander]  # OpenRouter is off
    chooser = at.selectbox(key=f"qc_ln_{vid}_chapter")
    assert chooser.value == cid and "much shorter than the others" in chooser.format_func(cid)
    next(t for t in at.text_area if t.label == "Paste Claude's longer chapter here").set_value(longer(short)).run()
    next(b for b in at.button if b.label == "Propose Claude's longer chapter").click().run()
    assert not at.exception, at.exception
    assert any("is proposed as correction #" in m.value for m in at.success)

    with session_scope(env.session_factory) as s:
        corr.reject(s, s.scalar(select(ManuscriptCorrection)).id)
        orr.save_prefs(s, orr.OpenRouterPrefs(enabled=True))
    fake = FakeOpenRouter(content=longer(short, extra=8))
    monkeypatch.setattr(orc, "urllib_transport", fake)
    at = AppTest.from_string(QC, default_timeout=120).run()
    assert "Make it longer with OpenRouter" in [e.label for e in at.expander] and fake.calls == []
    next(b for b in at.button if b.label == "Make this chapter longer with OpenRouter").click().run()
    assert not at.exception, at.exception
    assert len(fake.calls) == 1 and short.strip() in fake.calls[0][3]["messages"][1]["content"]
    with session_scope(env.session_factory) as s:
        rows = s.scalars(select(ManuscriptCorrection).order_by(ManuscriptCorrection.id)).all()
        (hist,) = orr.history(s)
    assert [r.status for r in rows] == [corr.REJECTED, corr.PROPOSED]
    assert rows[1].proposed_text == longer(short, extra=8).strip() and "OpenRouter" in rows[1].finding_summary
    assert hist.task == "Writing" and hist.free


def test_a_small_own_target_does_not_hold_the_chapter_back(session_factory):
    _, vid, cid, _ = short_book(session_factory)
    with session_scope(session_factory) as s:
        s.get(Chapter, cid).target_words = 45
    with session_scope(session_factory) as s:
        found = {c.chapter_id: c for c in ln.chapters(s, vid)}
    assert found[cid].target == int(round(found[cid].median * 0.9)) > 150
