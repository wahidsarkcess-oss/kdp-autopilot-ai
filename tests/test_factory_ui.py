"""Headless UI tests for the Phase 3 pages (synthetic data, no network, no Ollama)."""

from __future__ import annotations

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from kdp_autopilot.config import Settings, reset_settings_cache
from kdp_autopilot.db.models import ChapterRevision, GenerationRecord, ManuscriptVersion, Project
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import GenerationStatus
from kdp_autopilot.services import book_factory as bf
from kdp_autopilot.services.bootstrap import bootstrap
from tests.book_data import concepts_json, seed_scored_niche
from tests.test_book_factory import build_to_briefs, write_all

SCRIPT = """
from kdp_autopilot.services.bootstrap import bootstrap
from kdp_autopilot.ui import factory_pages
factory_pages.render_{page}(bootstrap())
"""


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


def page(name: str) -> AppTest:
    return AppTest.from_string(SCRIPT.format(page=name), default_timeout=30)


def widget(elements, label):
    return next(e for e in elements if e.label == label)


def project(ctx) -> str:
    niche_id = seed_scored_niche(ctx.session_factory)
    with session_scope(ctx.session_factory) as s:
        return bf.create_project(s, niche_id).id


def test_factory_without_scored_niche_explains_what_to_do(env):
    at = page("book_factory").run()
    assert not at.exception, at.exception
    assert any("Add a niche on the Market Scanner first" in i.value for i in at.info)


def test_unscored_niche_can_start_a_book_after_ticking_the_box(env):
    from kdp_autopilot.services import research

    with session_scope(env.session_factory) as s:
        research.create_niche(s, "Pasted list without ranks")
    at = page("book_factory").run()
    assert any("no usable market score" in w.value for w in at.warning)
    widget(at.button, "Start book project").click().run()
    assert any("confirm that you want to start without one" in e.value for e in at.error)
    widget(at.checkbox, "Start without a market score").check().run()
    widget(at.button, "Start book project").click().run()
    assert not at.exception, at.exception
    with session_scope(env.session_factory) as s:
        assert s.query(Project).one().opportunity_score_id is None


def test_start_project_from_scored_niche(env):
    seed_scored_niche(env.session_factory)
    at = page("book_factory").run()
    widget(at.button, "Start book project").click().run()
    assert not at.exception, at.exception
    assert any("Book project started" in s.value for s in at.success)
    with session_scope(env.session_factory) as s:
        assert s.query(Project).count() == 1


def test_manual_concepts_round_trip(env):
    pid = project(env)
    at = page("book_factory").run()
    widget(at.button, "Generate 5 concepts").click().run()
    assert not at.exception, at.exception
    assert at.code, "the prompt is shown for copying"
    assert "Return ONLY" in at.code[0].value or "JSON" in at.code[0].value
    widget(at.text_area, "Claude's answer").input(concepts_json())
    widget(at.button, "Check and save answer").click().run()
    assert not at.exception, at.exception
    assert any("answer accepted" in s.value for s in at.success)
    widget(at.button, "Select this concept").click().run()
    assert not at.exception, at.exception
    with session_scope(env.session_factory) as s:
        assert bf.selected_concept(bf.get_project(s, pid)) is not None


def test_refused_answer_is_shown_and_kept(env):
    pid = project(env)
    at = page("book_factory").run()
    widget(at.button, "Generate 5 concepts").click().run()
    widget(at.text_area, "Claude's answer").input("Sure! Here are some ideas without JSON.")
    widget(at.button, "Check and save answer").click().run()
    assert not at.exception, at.exception
    assert at.error
    with session_scope(env.session_factory) as s:
        rec = s.query(GenerationRecord).filter_by(project_id=pid).one()
        assert rec.status == GenerationStatus.FAILED and rec.response_text


def test_ollama_down_shows_error_without_crashing(env, monkeypatch):
    project(env)
    monkeypatch.setenv("KDP_OLLAMA_BASE_URL", "http://127.0.0.1:9")  # nothing listens there
    at = page("book_factory").run()
    widget(at.radio, "AI provider").set_value(widget(at.radio, "AI provider").options[1]).run()
    at.button(key="gen_concepts").click().run()
    assert not at.exception, at.exception
    assert any("Ollama" in e.value for e in at.error)


def test_provider_settings_show_zero_cap_and_save_ollama_options(env):
    at = page("book_factory").run()
    assert any(m.value == "$0.00" for m in at.metric)
    widget(at.text_input, "Model").input("llama3.2")
    widget(at.button, "Save Ollama settings").click().run()
    assert not at.exception, at.exception
    assert any("Ollama settings saved" in s.value for s in at.success)


def test_editor_needs_a_table_of_contents(env):
    at = page("manuscript_editor").run()
    assert not at.exception, at.exception
    assert "table of contents" in at.info[0].value


def test_editor_saves_revision_version_and_approval(env):
    pid = project(env)
    build_to_briefs(env.session_factory, pid)
    write_all(env.session_factory, pid)
    at = page("manuscript_editor").run()
    assert not at.exception, at.exception
    box = widget(at.text_area, "Chapter text (Markdown)")
    box.input(box.value + "\n\nOne more owner sentence about pond planning.")
    widget(at.button, "Save as new revision").click().run()
    assert not at.exception, at.exception
    assert any("Saved revision 2" in s.value for s in at.success)

    widget(at.button, "Save manuscript version").click().run()
    assert any("Saved version 1" in s.value for s in at.success)
    approve = widget(at.button, "Approve version 1")
    assert approve.disabled
    widget(at.checkbox, "I have read version 1 and approve its content").check().run()
    widget(at.button, "Approve version 1").click().run()
    assert not at.exception, at.exception
    with session_scope(env.session_factory) as s:
        assert s.query(ManuscriptVersion).one().locked_at is not None
        assert s.query(ChapterRevision).count() == 4

    # After approval an edit needs the explicit acknowledgement.
    at = page("manuscript_editor").run()
    box = widget(at.text_area, "Chapter text (Markdown)")
    box.input(box.value + "\n\nA later change.")
    widget(at.button, "Save as new revision").click().run()
    assert at.error
    with session_scope(env.session_factory) as s:
        assert s.query(ChapterRevision).count() == 4
