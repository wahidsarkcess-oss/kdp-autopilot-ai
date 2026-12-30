"""v0.32: the short menu. Seven entries; five of them open a list of pages. No page is lost: each one is on exactly
one list, opens from it, leads back to it, and can still be put in the menu itself from Settings."""

from __future__ import annotations

import pytest
import streamlit as st
from sqlalchemy import select
from streamlit.testing.v1 import AppTest
from streamlit.util import calc_hash

from kdp_autopilot.config import reset_settings_cache
from kdp_autopilot.db.models import UserSetting
from kdp_autopilot.db.session import create_db_engine, make_session_factory, session_scope
from kdp_autopilot.services import ui_prefs
from kdp_autopilot.ui.navigation import HUBS, all_sections, hub_of, menu, page_keys, short_menu

# The real app, with a note of what it hands to Streamlit's menu.
SHELL = """
import streamlit as st
_real = st.navigation
def _spy(pages, **kwargs):
    groups = pages if isinstance(pages, dict) else {"": pages}
    st.session_state["seen_menu"] = {g: [p.title for p in ps if p.visibility == "visible"] for g, ps in groups.items()}
    st.session_state["seen_all"] = sorted(p.url_path or "dashboard" for ps in groups.values() for p in ps)
    return _real(pages, **kwargs)
st.navigation = _spy
try:
    from kdp_autopilot.ui import shell
    shell.run()
finally:
    st.navigation = _real
"""
SHORT = ["Home", "My books", "Make a book", "Publish and sell", "Research", "Edit and check", "Settings, backups, help"]


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("KDP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("KDP_ENVIRONMENT", "test")
    monkeypatch.setenv("KDP_REQUIRE_LOGIN", "false")
    monkeypatch.chdir(tmp_path)
    reset_settings_cache()
    st.cache_resource.clear()
    at = AppTest.from_string(SHELL, default_timeout=60).run()
    assert not at.exception, at.exception
    yield at
    st.cache_resource.clear()


@pytest.fixture
def factory(app, tmp_path):
    engine = create_db_engine(tmp_path / "data" / "kdp_autopilot.db")
    yield make_session_factory(engine)
    engine.dispose()


def go(at, key):
    at._page_hash = calc_hash("" if key == "dashboard" else key)
    at.run()
    assert not at.exception, (key, at.exception)
    return at


def press(at, label):
    next(b for b in at.main.button if b.label == label).click().run()
    assert not at.exception, (label, at.exception)
    return at


def back_links(at):
    return [e.proto.label for e in at.get("page_link") if e.proto.icon.endswith("arrow_back:")]


def test_every_page_is_on_exactly_one_list_or_straight_in_the_menu():
    assert [item.title for item in short_menu()] == SHORT
    flat = [s.key for items in menu().values() for s in items]
    assert sorted(flat) == sorted(s.key for s in all_sections())
    assert [s.title for s in all_sections() if hub_of(s.key) is None] == ["Home", "My books"]
    assert len(page_keys()) == len(set(page_keys())) == len(all_sections()) + len(HUBS)
    assert max(len(menu()[h.title]) for h in HUBS) <= 6  # a list stays short too


def test_every_listed_page_says_in_one_short_line_what_it_is_for():
    for hub in HUBS:
        for section in menu()[hub.title]:
            assert 0 < len(section.hint) <= 60, section.key


def test_the_menu_is_short_and_keeps_every_page_open_by_its_address(app):
    assert app.session_state["seen_menu"] == {"": SHORT}
    assert app.session_state["seen_all"] == sorted(page_keys())
    for key in page_keys():
        go(app, key)
        assert app.session_state["seen_menu"] == {"": SHORT}  # the same menu wherever you are


def test_each_page_opens_from_its_list_and_leads_back_to_it(app):
    opened = []
    for hub in HUBS:
        for section in menu()[hub.title]:
            go(app, hub.key)
            assert app.title[0].value == hub.title and back_links(app) == []
            press(app, section.title)
            assert back_links(app) == [hub.title], section.key
            opened.append(section.key)
    assert len(opened) == len(all_sections()) - 2


def test_home_and_my_books_have_no_way_back_line(app):
    assert back_links(go(app, "dashboard")) == [] and back_links(go(app, "my-books")) == []


def test_backups_opens_settings_on_its_own_tab_for_that_visit_only(app):
    press(go(app, "settings-and-help"), "Backups")
    assert app.title[0].value == "Settings" and app.session_state["_settings_tab"] == "Backups"
    assert "Create a full backup now" in [b.label for b in app.button]
    app.run()
    assert app.session_state["_settings_tab"] == "Backups"  # still there after a press on the page
    go(app, "dashboard")
    assert "_settings_tab" not in app.session_state
    press(go(app, "settings-and-help"), "Settings")
    assert "_settings_tab" not in app.session_state


def test_settings_can_put_every_page_in_the_menu_and_back(app, factory):
    go(app, "settings")
    toggle = next(t for t in app.toggle if t.label == "Always show every page in the menu")
    assert toggle.value is False
    toggle.set_value(True).run()
    assert not app.exception, app.exception
    seen = app.session_state["seen_menu"]
    assert seen == {g: [s.title for s in items] for g, items in menu().items()}
    assert app.session_state["seen_all"] == sorted(page_keys())
    assert back_links(app) == []  # every page is in the menu, so no list to go back to
    with session_scope(factory) as s:
        assert ui_prefs.every_page(s) is True
    next(t for t in app.toggle if t.label == "Always show every page in the menu").set_value(False).run()
    assert app.session_state["seen_menu"] == {"": SHORT}


@pytest.mark.parametrize("older", ["0", "1"])
def test_the_older_view_more_choice_is_neither_read_nor_changed(app, factory, older):
    with session_scope(factory) as s:
        s.add(UserSetting(key="ui.full_menu", value=older))
    go(app, "dashboard")
    assert app.session_state["seen_menu"] == {"": SHORT}
    with session_scope(factory) as s:
        ui_prefs.set_every_page(s, True)
    with session_scope(factory) as s:
        assert s.scalar(select(UserSetting.value).where(UserSetting.key == "ui.full_menu")) == older
