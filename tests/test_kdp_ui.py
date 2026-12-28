"""Headless UI tests for the KDP Listing Builder and Publishing Manager (Phase 6): synthetic data, no network."""

from __future__ import annotations

import pytest
import streamlit as st
from sqlalchemy import select
from streamlit.testing.v1 import AppTest

from kdp_autopilot.config import Settings, reset_settings_cache
from kdp_autopilot.db.models import ListingVersion, Project
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import PublicationStatus as S
from kdp_autopilot.services import owner_auth as auth
from kdp_autopilot.services.bootstrap import bootstrap
from tests import kdp_flow as kf
from tests.page_flow import look_on_screen
from tests.test_quality_ui import saved_version, widget

LISTING = """
from kdp_autopilot.services.bootstrap import bootstrap
from kdp_autopilot.ui import kdp_pages
kdp_pages.render_listing_builder(bootstrap())
"""
MANAGER = """
from kdp_autopilot.ui import kdp_pages
from kdp_autopilot.ui.shell import _get_context
kdp_pages.render_publishing_manager(_get_context())  # cached, like the real app: one setup code per start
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


def run(script: str) -> AppTest:
    at = AppTest.from_string(script, default_timeout=120).run()
    assert not at.exception, at.exception
    return at


def texts(at) -> str:
    return " ".join(e.value for kind in (at.info, at.success, at.error, at.warning, at.markdown, at.caption)
                    for e in kind)


def press(at, label):
    widget(at.button, label).click().run()
    assert not at.exception, at.exception
    return at


def submit(at, label):
    widget(at.button, label).click().run()
    assert not at.exception, at.exception
    return at


def test_listing_builder_without_an_approved_version(env):
    at = run(LISTING)
    assert any("approved manuscript version" in i.value for i in at.info)
    assert widget(at.text_area, "Rules (JSON)")


def test_listing_builder_saves_a_checked_listing(env):
    pid, _ = saved_version(env)
    at = run(LISTING)
    assert "Where the draft came from" in [e.label for e in at.expander]
    widget(at.text_input, "Author or pen name (as on the cover)").set_value("Ama Mensah")
    widget(at.text_input, "Keyword 1").set_value("backyard pond")
    widget(at.text_area, "Categories (one per line, up to 3)").set_value("Nonfiction > Gardening > Ponds")
    submit(at, "Check and save listing")
    assert "Listing 1 is saved" in texts(at)
    with session_scope(env.session_factory) as s:
        row = s.scalar(select(ListingVersion))
        assert row.project_id == pid and "backyard pond" in row.data_json
    assert "Checks for listing 1" in [h.value for h in at.subheader]
    assert len(at.get("download_button")) == 2


def test_listing_rules_editor_refuses_bad_json(env):
    at = run(LISTING)
    widget(at.text_area, "Rules (JSON)").set_value('{"keyword_slots": 0}')
    press(at, "Save rules")
    assert at.error


def test_publishing_manager_owner_setup_with_code(env):
    at = run(MANAGER)
    assert "Set up the owner password" in texts(at)
    with session_scope(env.session_factory) as s:
        code = auth.issue_setup_code(s)  # stands in for the code printed in the terminal
    widget(at.text_input, "Setup code").set_value("WRONG-CODE")
    widget(at.text_input, "New owner password").set_value(kf.PASSWORD)
    widget(at.text_input, "Type it again").set_value(kf.PASSWORD)
    submit(at, "Create owner password")
    assert any("setup code" in e.value for e in at.error)
    widget(at.text_input, "Setup code").set_value(code)
    submit(at, "Create owner password")
    assert "Owner sign-in" in texts(at)
    widget(at.text_input, "Owner password").set_value("wrong password here")
    submit(at, "Sign in")
    assert any("Wrong password" in e.value for e in at.error)
    widget(at.text_input, "Owner password").set_value(kf.PASSWORD)
    submit(at, "Sign in")
    assert "Signed in as the" in texts(at)
    press(at, "Sign out")
    assert "Owner sign-in" in texts(at)


def test_publishing_manager_approve_then_record_kdp_steps(env):
    root = env.settings.resolved_data_dir
    book = kf.ready_book(env.session_factory, root)
    with session_scope(env.session_factory) as s:
        auth.set_password_locally(s, kf.PASSWORD)
    at = run(MANAGER)
    assert "Look at the printed pages, then approve." in texts(at)
    assert "Sign in as the owner above to look at the pages and approve." in texts(at)
    widget(at.text_input, "Owner password").set_value(kf.PASSWORD)
    submit(at, "Sign in")
    look_on_screen(at)
    widget(at.text_input, "Re-enter your owner password to approve").set_value("wrong password here")
    submit(at, "Approve for publication")
    assert any("Wrong password" in e.value for e in at.error)
    widget(at.text_input, "Re-enter your owner password to approve").set_value(kf.PASSWORD)
    submit(at, "Approve for publication")
    assert "Approved (approval" in texts(at)
    assert kf.status(env.session_factory, book["project"]) == S.OWNER_APPROVED
    assert "kdp.amazon.com" in texts(at)
    press(at, "Prepare the approved package (zip)")
    assert any(d.label == "Download the approved package" for d in at.get("download_button"))
    submit(at, "I submitted it on KDP")
    assert any("checklist" in e.value for e in at.error)  # nothing is ticked yet
    boxes = [box for box in at.checkbox if box.key and box.key.startswith("pm_ck_")]
    boxes[0].check()
    submit(at, "Save my ticks for later")
    assert "Your ticks are saved." in texts(at)
    for box in at.checkbox:
        if box.key and box.key.startswith("pm_ck_"):
            box.check()
    submit(at, "I submitted it on KDP")
    assert kf.status(env.session_factory, book["project"]) == S.SUBMITTED
    widget(at.text_input, "ASIN (10 letters or digits, from KDP's bookshelf)").set_value("B0SYNTH001")
    submit(at, "Save ASIN")
    press(at, "KDP published it")
    assert kf.status(env.session_factory, book["project"]) == S.PUBLISHED
    assert "Status history" in [h.value for h in at.subheader]
    with session_scope(env.session_factory) as s:
        assert s.get(Project, book["project"]).status == S.PUBLISHED
