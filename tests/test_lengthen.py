"""v0.20 (first in v0.19.5): making a chapter longer with OpenRouter or Claude. Only new parts are ever added; the
owner sees them first, keeps or edits each one, and saves them as a new version (the approved one never changes)
or sends them to Corrections. OpenRouter is faked; nothing is contacted."""

from __future__ import annotations

import pytest
import streamlit as st
from sqlalchemy import select
from streamlit.testing.v1 import AppTest

from kdp_autopilot.ai import openrouter as orc
from kdp_autopilot.config import Settings, reset_settings_cache
from kdp_autopilot.db.models import Chapter, ManuscriptCorrection, ManuscriptVersion
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import RevisionSource
from kdp_autopilot.factory import additions as ad
from kdp_autopilot.factory.chapter_checks import word_count
from kdp_autopilot.services import book_factory as bf
from kdp_autopilot.services import corrections as corr
from kdp_autopilot.services import lengthen as ln
from kdp_autopilot.services import manuscripts as ms
from kdp_autopilot.services import openrouter as orr
from kdp_autopilot.services import originality as og
from kdp_autopilot.services.bootstrap import bootstrap
from tests.book_data import seed_scored_niche
from tests.test_book_factory import build_to_briefs, chapter_ids, write_all
from tests.test_openrouter import KEY, FakeOpenRouter

SHORT_PARAGRAPHS = ("Now you can put letters together and write your very first words.",
                    "Trace each letter from left to right and leave a finger space.",
                    "Colour the star when you finish each page with your favourite pencil.",
                    "Well done, you wrote your first words today and tried very hard.")
DOG = "Practice page: trace the word dog, then copy it on your line."
HAT = "Practice page: trace the word hat, then copy it on your line."
MARKERS = (f"Here are the new pages:\n\n>>> AFTER P4\n{DOG}\n\n{HAT}\n\n>>> AT THE END\nColor the big star in your "
           "favorite color.\n\nI hope this helps!")


def short_book(factory, *, lock: bool = False) -> tuple[str, int, int, str]:
    """A saved version whose first chapter (UK spelling) is much shorter than the others, yet long enough to be
    approved (over 25% of its 200-word target)."""
    niche_id = seed_scored_niche(factory)
    with session_scope(factory) as s:
        pid = bf.create_project(s, niche_id).id
    build_to_briefs(factory, pid)
    write_all(factory, pid)
    cid = chapter_ids(factory, pid)[0]
    with session_scope(factory) as s:
        title = s.get(Chapter, cid).title
        short = f"# {title}\n\n" + "\n\n".join(SHORT_PARAGRAPHS)
        assert 50 <= word_count(short) < 63
        ms.add_revision(s, cid, short, source=RevisionSource.OWNER_EDIT)
        version = ms.create_version(s, bf.get_project(s, pid).manuscript.id)
        if lock:
            ms.lock_version(s, version.id)
        return pid, version.id, cid, short


def test_chapters_have_a_length_to_aim_for_and_the_prompt_asks_only_for_new_paragraphs(session_factory):
    _, vid, cid, _ = short_book(session_factory)
    with session_scope(session_factory) as s:
        found = {c.chapter_id: c for c in ln.chapters(s, vid)}
        chosen = found[cid]
        request = ln.request_for(s, vid, cid, target=chosen.default_target, guidance="more  three-letter words")
        with pytest.raises(ln.LengthenError, match="above the chapter's"):
            ln.request_for(s, vid, cid, target=chosen.words + 10)
    other = next(c for c in found.values() if c.chapter_id != cid)
    assert chosen.short and not other.short
    assert chosen.aim == max(200, round(chosen.median * 0.9)) and chosen.default_target == chosen.aim
    assert other.default_target == other.words + max(100, round(other.words * 0.25))  # already long enough
    assert "[P1] # Stage 1" in request.prompt and f"[P5] {SHORT_PARAGRAPHS[3]}" in request.prompt
    assert ">>> AFTER P3" in request.prompt and ">>> AT THE END" in request.prompt
    assert "What the author would like added: more three-letter words" in request.prompt
    assert other.title in request.prompt and f"Write about {chosen.aim - chosen.words:,} NEW words" in request.prompt
    assert "never repeat, rewrite or correct the existing text" in request.system
    assert "UK spellings stay UK" in request.system and "no quotations" in request.system


def test_a_draft_finds_the_new_parts_in_the_books_spelling_and_stores_nothing(session_factory):
    _, vid, cid, short = short_book(session_factory)
    with session_scope(session_factory) as s:
        draft = ln.draft(s, vid, cid, MARKERS, tool="OpenRouter (test/model)")
        assert s.query(ManuscriptCorrection).count() == 0
        with pytest.raises(ln.LengthenError, match="empty"):
            ln.draft(s, vid, cid, "  ")
        with pytest.raises(ln.LengthenError, match="no new pages"):
            ln.draft(s, vid, cid, "Sure! Here is the chapter:\n\n" + short.replace("“", '"'))
    assert [(p.after, p.text) for p in draft.parts] == [(3, f"{DOG}\n\n{HAT}"),
                                                       (4, "Colour the big star in your favourite colour.")]
    assert draft.parts[0].anchor == "Colour the star when you finish each page with your …"  # as written
    assert any("color → colour (2x)" in n for n in draft.notes) and any("2 remarks to you" in n for n in draft.notes)
    assert ln.Draft.from_dict(draft.to_dict()) == draft


def test_a_whole_chapter_answer_only_adds_the_new_pages(session_factory):
    _, vid, cid, short = short_book(session_factory)
    answer = ("Sure! Here's the longer chapter:\n\n" + short.replace("Trace each letter", "Trace every letter")
              .replace(SHORT_PARAGRAPHS[3], f"{DOG}\n\n{SHORT_PARAGRAPHS[3]}") + "\n\nI hope this helps!")
    with session_scope(session_factory) as s:
        draft = ln.draft(s, vid, cid, answer)
    assert draft.mode == "chapter" and [(p.after, p.text) for p in draft.parts] == [(3, DOG)]


def test_adding_saves_a_new_version_and_the_approved_one_never_changes(session_factory):
    pid, vid, cid, short = short_book(session_factory, lock=True)
    other_cid = chapter_ids(session_factory, pid)[1]
    with session_scope(session_factory) as s:
        approved_hash = og.get_version(s, vid).content_hash
        other = corr.propose(s, vid, other_cid, "Paragraph 0 explains another detail.", "Paragraph 0 explains more.")
        corr.accept(s, other.id)  # accepted earlier, not applied: it must stay for later
        other_id = other.id
        draft = ln.draft(s, vid, cid, MARKERS, tool="OpenRouter (test/model)")
        saved = ln.save(s, draft, [p.text for p in draft.parts], apply=True)
    with session_scope(session_factory) as s:
        approved = og.get_version(s, vid)
        assert approved.content_hash == approved_hash and approved.locked_at is not None
        new = og.get_version(s, saved.version_id)
        texts = {e["chapter_id"]: r.content for e, r in ms.version_chapters(s, new)}
        assert texts[cid] == ad.insert_parts(short, [ad.Part(p.after, p.text) for p in draft.parts])
        assert all(paragraph in texts[cid] for paragraph in SHORT_PARAGRAPHS)
        statuses = {r.id: r.status for r in corr.project_corrections(s, pid)}
        assert statuses.pop(other_id) == corr.ACCEPTED and set(statuses.values()) == {corr.APPLIED}
        assert sorted(statuses) == saved.corrections
        assert (saved.version_no, saved.words_before) == (2, word_count(short)) and saved.words_after > 70
        assert "made longer by OpenRouter (test/model)" in s.get(ManuscriptCorrection, saved.corrections[0]) \
            .finding_summary
        ms.lock_version(s, saved.version_id)  # the longer chapter can be approved


def test_only_ticked_parts_are_added_with_the_owners_edits(session_factory):
    _, vid, cid, _ = short_book(session_factory)
    with session_scope(session_factory) as s:
        draft = ln.draft(s, vid, cid, MARKERS)
        saved = ln.save(s, draft, ["My own page: trace the word mum.", None], apply=False)
        rows = [s.get(ManuscriptCorrection, i) for i in saved.corrections]
        assert [r.status for r in rows] == [corr.PROPOSED] and saved.version_id is None
        assert "My own page: trace the word mum." in rows[0].proposed_text and DOG not in rows[0].proposed_text
        assert "favourite colour" not in rows[0].proposed_text
        with pytest.raises(ln.LengthenError, match="Tick at least one"):
            ln.save(s, draft, [None, "  "], apply=False)


def test_a_stale_preview_or_an_edited_chapter_is_refused(session_factory):
    _, vid, cid, short = short_book(session_factory)
    with session_scope(session_factory) as s:
        draft = ln.draft(s, vid, cid, MARKERS)
        texts = [p.text for p in draft.parts]
        stale = ln.Draft.from_dict({**draft.to_dict(), "base_hash": "0" * 64})
        with pytest.raises(ln.LengthenError, match="different chapter text"):
            ln.save(s, stale, texts, apply=True)
        ms.add_revision(s, cid, short + "\n\nOne more line I typed.", source=RevisionSource.OWNER_EDIT)
        with pytest.raises(ln.LengthenError, match="has been edited since version 1"):
            ln.save(s, draft, texts, apply=True)
        assert s.query(ManuscriptCorrection).count() == 0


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


def test_fix_tab_makes_a_chapter_longer_and_approves_the_new_version(env, monkeypatch):
    pid, vid, cid, short = short_book(env.session_factory, lock=True)
    at = AppTest.from_string(QC, default_timeout=120).run()
    assert not at.exception, at.exception
    tool = at.radio(key="qc_fix_tool")
    assert tool.value == "lengthen" and "Make a chapter longer (1 short)" in tool.options  # opens where work is
    assert "Write the new pages with OpenRouter" not in [b.label for b in at.button]  # OpenRouter is off
    next(t for t in at.text_area if t.label == "Paste Claude's answer here").set_value(MARKERS).run()
    next(b for b in at.button if b.label == "Use Claude's answer").click().run()
    assert not at.exception, at.exception
    assert any("2 new parts for" in m.value for m in at.success)
    with session_scope(env.session_factory) as s:
        assert s.query(ManuscriptCorrection).count() == 0  # a preview stores nothing
    next(c for c in at.checkbox if c.label.startswith("Add part 2")).uncheck().run()
    next(b for b in at.button if b.label == "Add them and save a new version").click().run()
    assert not at.exception, at.exception
    assert any("Saved as version 2" in m.value for m in at.success)
    with session_scope(env.session_factory) as s:
        new = s.scalar(select(ManuscriptVersion).where(ManuscriptVersion.version_no == 2))
        new_id = new.id
        text = {e["chapter_id"]: r.content for e, r in ms.version_chapters(s, new)}[cid]
    assert at.selectbox(key="qc_version").value == new_id  # the page now shows the new version
    assert not [r for r in at.radio if r.key == "qc_fix_tool"]  # only the news until it is approved or put off
    assert DOG in text and "favourite colour" not in text and text.startswith(short.split("\n\n")[0])
    assert next(b for b in at.button if b.label == "Approve version 2").disabled  # not before the owner confirms
    next(c for c in at.checkbox if c.label == "I have read version 2 and approve its content").check().run()
    next(b for b in at.button if b.label == "Approve version 2").click().run()
    assert not at.exception, at.exception
    assert any("Version 2 is approved." in m.value for m in at.success)
    assert at.radio(key="qc_fix_tool").value == "lengthen"  # back where the owner was, not on another tool
    with session_scope(env.session_factory) as s:
        assert s.get(ManuscriptVersion, new_id).locked_at is not None

    with session_scope(env.session_factory) as s:
        orr.save_prefs(s, orr.OpenRouterPrefs(enabled=True))
    sun = "Practice page: trace the word sun, then copy it on your line."
    fake = FakeOpenRouter(content=f">>> AT THE END\n{HAT}\n\n{sun}")  # "hat" is already in version 2
    monkeypatch.setattr(orc, "urllib_transport", fake)
    at = AppTest.from_string(QC, default_timeout=120).run()
    at.radio(key="qc_fix_tool").set_value("lengthen").run()
    assert not at.exception, at.exception and fake.calls == []
    next(b for b in at.button if b.label == "Write the new pages with OpenRouter").click().run()
    assert not at.exception, at.exception
    assert len(fake.calls) == 1 and "[P1] # Stage 1" in fake.calls[0][3]["messages"][1]["content"]
    next(b for b in at.button if b.label == "Send to Corrections instead").click().run()
    assert not at.exception, at.exception
    assert any("wait in the Corrections tab" in m.value for m in at.success)
    with session_scope(env.session_factory) as s:
        proposed = [r for r in corr.project_corrections(s, pid) if r.status == corr.PROPOSED]
        (hist,) = orr.history(s)
    assert len(proposed) == 1 and "OpenRouter" in proposed[0].finding_summary
    assert sun in proposed[0].proposed_text and proposed[0].proposed_text.count(HAT) == 0
    assert hist.task == "Writing" and hist.free


def test_the_report_points_each_fixable_check_to_its_tool():
    from kdp_autopilot.ui.quality_pages import fix_hint

    def check(key, status="WARNING", evidence=()):
        return {"key": key, "status": status, "evidence": list(evidence)}

    assert "Proofread spelling and grammar" in fix_hint(check("spelling"))
    assert "Proofread spelling and grammar" in fix_hint(check("grammar", status="FAIL"))
    assert fix_hint(check("spelling", status="PASS")) is None
    assert fix_hint(check("spelling", status="NOT_EVALUABLE")) is None  # e.g. no dictionary: proofreading won't help
    short = "Stage 1 is much shorter than the others (54 words, median 213)"
    assert "Make a chapter longer" in fix_hint(check("consistency", evidence=["Mixed spellings: grey / gray", short]))
    assert fix_hint(check("consistency", evidence=["Mixed spellings: grey / gray"])) is None
    assert "Quotations tab" in fix_hint(check("quotations_reviewed", status="FAIL"))
    assert fix_hint(check("readability")) is None
