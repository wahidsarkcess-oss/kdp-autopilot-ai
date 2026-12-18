"""Autosaved drafts (v0.14.1): pasted answers and chapter edits survive a lost page or a new sign-in."""

from __future__ import annotations

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from kdp_autopilot.config import Settings, reset_settings_cache
from kdp_autopilot.db.models import UserSetting
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import RevisionSource
from kdp_autopilot.services import book_factory as bf
from kdp_autopilot.services import drafts
from kdp_autopilot.services import manuscripts as ms
from kdp_autopilot.services.bootstrap import bootstrap
from tests.book_data import seed_scored_niche
from tests.test_book_factory import build_to_briefs, write_all

EDITOR = """
from kdp_autopilot.services.bootstrap import bootstrap
from kdp_autopilot.ui import factory_pages
factory_pages.render_manuscript_editor(bootstrap())
"""
CREATE = """
from kdp_autopilot.services.bootstrap import bootstrap
from kdp_autopilot.ui import create_book_page
create_book_page.render_create_book(bootstrap())
"""
BOX = "Chapter text (Markdown)"


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("KDP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("KDP_ENVIRONMENT", "test")
    monkeypatch.chdir(tmp_path)
    reset_settings_cache()
    st.cache_resource.clear()
    ctx = bootstrap(Settings(environment="test", data_dir=tmp_path / "data"))
    yield ctx
    ctx.engine.dispose()


def widget(elements, label):
    return next(e for e in elements if e.label == label)


def ok(at: AppTest) -> AppTest:
    assert not at.exception, at.exception
    return at


def written_book(ctx) -> str:
    niche_id = seed_scored_niche(ctx.session_factory)
    with session_scope(ctx.session_factory) as s:
        pid = bf.create_project(s, niche_id).id
    build_to_briefs(ctx.session_factory, pid)
    write_all(ctx.session_factory, pid)
    return pid


# --- the service -------------------------------------------------------------------------------

def test_save_load_and_clear(env):
    with session_scope(env.session_factory) as s:
        assert drafts.load_draft(s, "x") is None
        kept = drafts.save_draft(s, "x", "Some pasted text", base="revision:3")
        assert kept.text == "Some pasted text"
    with session_scope(env.session_factory) as s:
        again = drafts.load_draft(s, "x")
        assert again.text == "Some pasted text" and again.base == "revision:3" and again.saved_at.tzinfo
        drafts.save_draft(s, "x", "Changed")
        assert drafts.load_draft(s, "x").text == "Changed" and drafts.draft_scopes(s) == ["x"]
        assert drafts.save_draft(s, "x", "   \n") is None  # emptying the box removes the draft
        assert drafts.load_draft(s, "x") is None and not drafts.clear_draft(s, "x")


def test_limits_and_damaged_drafts(env):
    with session_scope(env.session_factory) as s:
        with pytest.raises(drafts.DraftError):
            drafts.save_draft(s, "x", "a" * (drafts.MAX_DRAFT_CHARS + 1))
        with pytest.raises(drafts.DraftError):
            drafts.save_draft(s, "y" * 100, "text")
        with pytest.raises(drafts.DraftError):
            drafts.save_draft(s, "", "text")
        s.add(UserSetting(key=drafts.PREFIX + "broken", value="{not json"))
        s.flush()
        assert drafts.load_draft(s, "broken") is None


# --- the pages ---------------------------------------------------------------------------------

def test_chapter_edit_survives_a_lost_page_and_can_be_discarded(env):
    written_book(env)
    at = ok(AppTest.from_string(EDITOR, default_timeout=30).run())
    original = widget(at.text_area, BOX).value
    widget(at.text_area, BOX).input(original + "\n\nAn unsaved owner sentence.").run()
    ok(at)
    assert any("Draft kept automatically" in c.value for c in at.caption)

    # The page is lost (Safari reload, sign-in again): a new session puts the text back.
    at = ok(AppTest.from_string(EDITOR, default_timeout=30).run())
    assert widget(at.text_area, BOX).value.endswith("An unsaved owner sentence.")
    assert any("was put back" in c.value for c in at.caption)
    widget(at.button, "Discard the draft").click().run()
    ok(at)
    assert widget(at.text_area, BOX).value == original
    with session_scope(env.session_factory) as s:
        assert drafts.draft_scopes(s) == []


def test_saving_the_chapter_removes_its_draft(env):
    written_book(env)
    at = ok(AppTest.from_string(EDITOR, default_timeout=30).run())
    box = widget(at.text_area, BOX)
    box.input(box.value + "\n\nKept for real this time.").run()
    widget(at.button, "Save as new revision").click().run()
    ok(at)
    assert any("Saved revision 2" in s.value for s in at.success)
    with session_scope(env.session_factory) as s:
        assert drafts.draft_scopes(s) == []
    assert widget(at.text_area, BOX).value.endswith("Kept for real this time.")


def test_editor_shows_newer_saved_text_instead_of_stale_text(env):
    pid = written_book(env)
    at = ok(AppTest.from_string(EDITOR, default_timeout=30).run())
    with session_scope(env.session_factory) as s:
        chapter = bf.get_project(s, pid).manuscript.chapters[0]
        latest = ms.latest_revision(s, chapter.id).content
        ms.add_revision(s, chapter.id, latest + "\n\nWritten on another page.", source=RevisionSource.OWNER_EDIT)
    at.run()
    ok(at)
    assert widget(at.text_area, BOX).value.endswith("Written on another page.")


def test_pasted_plan_answer_survives_a_new_session(env):
    at = ok(AppTest.from_string(CREATE, default_timeout=60).run())
    widget(at.text_input, "Topic").input("Small garden ponds").run()
    widget(at.checkbox, "Write the book without a market score").check().run()
    widget(at.button, "Start this book").click().run()
    ok(at)
    widget(at.text_area, "Paste Claude's answer here").input("{ half of Claude's plan").run()
    at = ok(AppTest.from_string(CREATE, default_timeout=60).run())
    assert widget(at.text_area, "Paste Claude's answer here").value == "{ half of Claude's plan"
