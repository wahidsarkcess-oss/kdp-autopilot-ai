"""Headless UI tests for Cover Studio (Phase 5): synthetic data, no network."""

from __future__ import annotations

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from kdp_autopilot.config import Settings, reset_settings_cache
from kdp_autopilot.db.models import AuditLog, CoverDesign as CoverDesignRow, ProductionBuild
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import CheckStatus
from kdp_autopilot.services import production as prod
from kdp_autopilot.services.bootstrap import bootstrap
from tests.test_quality_ui import saved_version, widget

SCRIPT = """
from kdp_autopilot.services.bootstrap import bootstrap
from kdp_autopilot.ui import production_pages
production_pages.render_cover_studio(bootstrap())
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


def page() -> AppTest:
    return AppTest.from_string(SCRIPT, default_timeout=120)


def texts(at) -> str:
    return " ".join(e.value for kind in (at.info, at.success, at.error, at.warning, at.markdown) for e in kind)


def test_cover_studio_without_versions_shows_the_spec_profile(env):
    at = page().run()
    assert not at.exception, at.exception
    assert any("Save a version in the Manuscript Editor" in i.value for i in at.info)
    assert widget(at.text_area, "Profile (JSON). Every number can be changed.")


def test_design_build_and_files(env):
    saved_version(env)
    at = page().run()
    assert not at.exception, at.exception
    assert any("Save a cover design first" in i.value for i in at.info)
    widget(at.text_input, "Author name as it appears on the cover").set_value("Test Author")
    widget(at.button, "Save cover design").click().run()
    assert not at.exception, at.exception
    with session_scope(env.session_factory) as s:
        assert s.query(CoverDesignRow).count() == 1
    widget(at.button, "Build production files").click().run()
    assert not at.exception, at.exception
    assert "Build 1 finished" in texts(at)
    with session_scope(env.session_factory) as s:
        build = s.query(ProductionBuild).one()
        assert build.formatting_status == CheckStatus.PASS, prod.build_checks(build)
    downloads = at.get("download_button")
    assert len(downloads) == len(prod.BUILD_ROLES)
    assert "Formatting checks" in texts(at) and "Page dimensions" in texts(at)


def test_design_needs_an_author_and_spec_rejects_bad_json(env):
    saved_version(env)
    at = page().run()
    widget(at.button, "Save cover design").click().run()
    assert any("Not saved" in e.value for e in at.error)
    box = widget(at.text_area, "Profile (JSON). Every number can be changed.")
    box.set_value('{"bleed_in": 5}')
    widget(at.button, "Save profile").click().run()
    assert any("Not saved" in e.value for e in at.error)
    with session_scope(env.session_factory) as s:
        assert not prod.spec_is_customised(s)
        assert s.query(AuditLog).filter_by(action="kdp_spec_saved").count() == 0
