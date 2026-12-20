"""Headless UI tests for the Phase 4 pages (synthetic data, no network, no Ollama)."""

from __future__ import annotations

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from kdp_autopilot.config import Settings, reset_settings_cache
from kdp_autopilot.db.models import ComparisonDocument, ComplianceDeclaration, OriginalityFinding, QualityReport
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import ComparisonRights, FindingResolution, RightsBasis
from kdp_autopilot.services import book_factory as bf
from kdp_autopilot.services import manuscripts as ms
from kdp_autopilot.services import originality as og
from kdp_autopilot.services.bootstrap import bootstrap
from tests.book_data import seed_scored_niche
from tests.test_book_factory import build_to_briefs, write_all

SCRIPT = """
from kdp_autopilot.services.bootstrap import bootstrap
from kdp_autopilot.ui import quality_pages
quality_pages.render_{page}(bootstrap())
"""
LIBRARY_TEXT = "My own older notes on keeping a pond clean through the summer months and beyond. " * 3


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
    return AppTest.from_string(SCRIPT.format(page=name), default_timeout=60)


def widget(elements, label):
    return next(e for e in elements if e.label == label)


def saved_version(ctx, *, lock=True) -> tuple[str, int]:
    niche_id = seed_scored_niche(ctx.session_factory)
    with session_scope(ctx.session_factory) as s:
        pid = bf.create_project(s, niche_id).id
    build_to_briefs(ctx.session_factory, pid)
    write_all(ctx.session_factory, pid)
    with session_scope(ctx.session_factory) as s:
        version = ms.create_version(s, bf.get_project(s, pid).manuscript.id)
        if lock:
            ms.lock_version(s, version.id)
        return pid, version.id


def test_pages_explain_what_to_do_without_versions(env):
    for name in ("originality_guard", "quality_control"):
        at = page(name).run()
        assert not at.exception, at.exception
        assert any("Save a version in the Manuscript Editor" in i.value for i in at.info)


def test_comparison_library_and_settings(env):
    at = page("originality_guard").run()
    widget(at.text_input, "Title").set_value("Old notes")
    widget(at.text_area, "Text").set_value(LIBRARY_TEXT)
    widget(at.selectbox, "Why you may keep this text").set_value(ComparisonRights.OWN_WORK)
    widget(at.button, "Add to library").click().run()
    assert not at.exception, at.exception
    assert any("Added to the comparison library" in s.value for s in at.success)
    with session_scope(env.session_factory) as s:
        assert s.query(ComparisonDocument).count() == 1
    widget(at.text_area, "Trademark watch list").set_value("Pondzilla")
    widget(at.button, "Save watch list").click().run()
    assert any("1 terms" in s.value for s in at.success)
    widget(at.checkbox, "Use local embeddings").check()
    widget(at.button, "Save embedding setting").click().run()
    assert any("Name the Ollama embedding model" in e.value for e in at.error)
    widget(at.button, "Delete").click().run()
    with session_scope(env.session_factory) as s:
        assert s.query(ComparisonDocument).count() == 0


def test_originality_review_dismiss_and_sign_off(env):
    pid, vid = saved_version(env)
    with session_scope(env.session_factory) as s:
        text = [rev.content for _, rev in ms.version_chapters(s, og.get_version(s, vid))][0]
        og.add_comparison_document(s, title="Magazine excerpt", text=text, rights=ComparisonRights.SHORT_EXCERPT)
    at = page("originality_guard").run()
    widget(at.button, "Run originality review").click().run()
    assert not at.exception, at.exception
    assert any("serious finding" in s.value for s in at.success)
    assert any("Serious findings block publishing approval" in e.value for e in at.error)
    with session_scope(env.session_factory) as s:
        first = s.query(OriginalityFinding).filter_by(blocking=True).order_by(OriginalityFinding.id).first().id
    at.text_area(key=f"dismiss_note_{first}").set_value("short")
    at.button(key=f"FormSubmitter:dismiss_{first}-Dismiss finding").click().run()
    assert any("at least" in e.value for e in at.error)
    at.text_area(key=f"dismiss_note_{first}").set_value("This excerpt is from my own magazine column.")
    at.button(key=f"FormSubmitter:dismiss_{first}-Dismiss finding").click().run()
    with session_scope(env.session_factory) as s:
        assert s.get(OriginalityFinding, first).resolution == FindingResolution.DISMISSED
    widget(at.button, "Mark report reviewed").click().run()
    assert any("marked as reviewed" in s.value for s in at.success)


def test_quality_control_declaration_run_and_review(env):
    pid, vid = saved_version(env)
    at = page("quality_control").run()
    assert not at.exception, at.exception
    assert any("Content complete" in m.value for m in at.markdown)
    widget(at.selectbox, "Rights").set_value(RightsBasis.OWN_ORIGINAL)
    widget(at.button, "Save declaration").click().run()
    assert not at.exception, at.exception
    with session_scope(env.session_factory) as s:
        assert s.query(ComplianceDeclaration).count() == 1
    widget(at.button, "Run quality checks").click().run()
    assert not at.exception, at.exception
    assert any("block approval" in s.value for s in at.success)
    assert any("NOT EVALUABLE" in m.value and "Page dimensions" in m.value for m in at.markdown)
    widget(at.button, "Mark report reviewed").click().run()
    assert any("Confirm that you read" in e.value for e in at.error)
    widget(at.checkbox, "I read this report and checked the facts, citations and items listed above.").check()
    widget(at.button, "Mark report reviewed").click().run()
    assert any("marked as reviewed" in s.value for s in at.success)
    with session_scope(env.session_factory) as s:
        assert s.query(QualityReport).one().reviewed_at is not None
    # The report tab's downloads: Markdown, JSON and (Phase 5) PDF. v0.16 adds the Exports tab's own reports.
    assert len([d for d in at.get("download_button") if d.key.startswith("qc_dl")]) == 3
    assert {d.key.split("_")[1] for d in at.get("download_button") if d.key.startswith("exp_")} == {
        "csv", "claims", "citations", "quotations", "repetition", "sources", "corrections"}
    assert any("Quality review" in m.value for m in at.markdown)


def test_spelling_list_saves(env):
    at = page("quality_control").run()
    widget(at.text_area, "Words the spelling check should accept, one per line").set_value("koi\nnymphaea")
    widget(at.button, "Save spelling list").click().run()
    assert any("2 words" in s.value for s in at.success)
