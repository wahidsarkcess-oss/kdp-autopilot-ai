"""Phase 8: the owner sign-in in front of every page (headless AppTest, synthetic data, no network)."""

from __future__ import annotations

from datetime import timedelta

import pytest
import streamlit as st
from sqlalchemy import update
from streamlit.testing.v1 import AppTest

from kdp_autopilot.config import ConfigError, load_settings, reset_settings_cache
from kdp_autopilot.db.models import OwnerSession
from kdp_autopilot.db.session import create_db_engine, make_session_factory, session_scope
from kdp_autopilot.services import owner_auth as auth
from tests.conftest import PROJECT_ROOT

PASSWORD = "correct horse battery 1"


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("KDP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("KDP_ENVIRONMENT", "test")
    monkeypatch.chdir(tmp_path)
    reset_settings_cache()
    st.cache_resource.clear()
    return AppTest.from_file(str(PROJECT_ROOT / "app.py"), default_timeout=60)


@pytest.fixture
def db(tmp_path):
    """A second connection to the app's database, standing in for 'the computer running the app'."""
    holder = {}

    def factory():
        if "f" not in holder:
            holder["e"] = create_db_engine(tmp_path / "data" / "kdp_autopilot.db")
            holder["f"] = make_session_factory(holder["e"])
        return holder["f"]

    yield factory
    if "e" in holder:
        holder["e"].dispose()


def texts(at) -> str:
    return " ".join(e.value for kind in (at.info, at.success, at.error, at.warning, at.markdown, at.caption,
                                         at.subheader) for e in kind)


def button(at, label):
    return next(b for b in at.button if b.label == label)


def field(at, label):
    return next(t for t in at.text_input if t.label == label)


def sign_in(at, password=PASSWORD):
    field(at, "Owner password").set_value(password)
    button(at, "Sign in").click().run()
    assert not at.exception, at.exception
    return at


def test_nothing_but_setup_is_shown_before_an_owner_exists(app, db):
    at = app.run()
    assert not at.exception
    assert [t.value for t in at.title] == ["KDP AUTOPILOT AI"]
    assert "Set up the owner password" in texts(at)
    assert not at.metric and not at.dataframe  # no dashboard data leaks out
    field(at, "Setup code").set_value("WRONG-CODE-000")
    field(at, "New owner password (12 characters or more)").set_value(PASSWORD)
    field(at, "Type it again").set_value(PASSWORD)
    button(at, "Create owner password").click().run()
    assert any("setup code" in e.value for e in at.error)
    with session_scope(db()) as s:
        code = auth.issue_setup_code(s)  # stands in for the code printed in the terminal
    field(at, "Setup code").set_value(code)
    button(at, "Create owner password").click().run()
    assert "Owner password created" in texts(at)
    assert "Sign in" in [s.value for s in at.subheader]


def test_short_password_is_refused_at_setup(app, db):
    at = app.run()
    with session_scope(db()) as s:
        code = auth.issue_setup_code(s)
    field(at, "Setup code").set_value(code)
    field(at, "New owner password (12 characters or more)").set_value("short")
    field(at, "Type it again").set_value("short")
    button(at, "Create owner password").click().run()
    assert any("12 characters" in e.value for e in at.error)


def test_sign_in_shows_the_app_and_sign_out_hides_it(app, db):
    at = app.run()
    with session_scope(db()) as s:
        auth.set_password_locally(s, PASSWORD)
    at.run()
    assert "Sign in" in [s.value for s in at.subheader]
    sign_in(at, "wrong password here")
    assert any("Wrong password" in e.value for e in at.error)
    assert not at.metric
    sign_in(at)
    assert at.title[0].value == "Home"
    assert [m.label for m in at.metric][0].endswith("Books in progress")  # v0.18 Creator Studio cards
    assert "Signed in as the owner" in " ".join(c.value for c in at.sidebar.caption)
    at.sidebar.button[0].click().run()
    assert at.title[0].value == "KDP AUTOPILOT AI"
    assert "Signed out." in texts(at)
    assert not at.metric


def test_five_wrong_passwords_lock_sign_in(app, db):
    at = app.run()
    with session_scope(db()) as s:
        auth.set_password_locally(s, PASSWORD)
    at.run()
    for _ in range(5):
        sign_in(at, "wrong password here")
    sign_in(at)  # even the right password is refused while locked
    assert any("Too many wrong passwords" in e.value for e in at.error)
    assert at.title[0].value == "KDP AUTOPILOT AI"


def test_an_idle_session_returns_to_the_sign_in_page(app, db):
    at = app.run()
    with session_scope(db()) as s:
        auth.set_password_locally(s, PASSWORD)
    at.run()
    sign_in(at)
    assert at.title[0].value == "Home"
    with session_scope(db()) as s:
        s.execute(update(OwnerSession).values(last_seen_at=auth._now() - auth.IDLE_TIMEOUT - timedelta(minutes=1)))
    at.run()
    assert at.title[0].value == "KDP AUTOPILOT AI"
    assert "Sign in" in [s.value for s in at.subheader]


def test_a_password_change_elsewhere_ends_this_session(app, db):
    at = app.run()
    with session_scope(db()) as s:
        auth.set_password_locally(s, PASSWORD)
    at.run()
    sign_in(at)
    with session_scope(db()) as s:
        auth.set_password_locally(s, "another long password 2")
    at.run()
    assert at.title[0].value == "KDP AUTOPILOT AI"


def test_sign_in_can_be_switched_off_only_outside_production(app, monkeypatch):
    monkeypatch.setenv("KDP_REQUIRE_LOGIN", "false")
    at = app.run()
    assert at.title[0].value == "Home"
    assert "switched off" in " ".join(c.value for c in at.sidebar.caption)
    with pytest.raises(ConfigError, match="production"):
        load_settings({"KDP_ENVIRONMENT": "production", "KDP_REQUIRE_LOGIN": "false"})
    assert load_settings({"KDP_ENVIRONMENT": "production"}).require_login is True
    with pytest.raises(ConfigError):
        load_settings({"KDP_REQUIRE_LOGIN": "maybe"})


def test_signing_in_on_the_gate_also_signs_in_the_publishing_manager(app, db):
    from kdp_autopilot.ui.kdp_pages import TOKEN_KEY

    at = app.run()
    with session_scope(db()) as s:
        auth.set_password_locally(s, PASSWORD)
    at.run()
    sign_in(at)
    token = at.session_state[TOKEN_KEY]
    manager = AppTest.from_string(
        "from kdp_autopilot.ui import kdp_pages\n"
        "from kdp_autopilot.ui.shell import _get_context\n"
        "kdp_pages.render_publishing_manager(_get_context())\n", default_timeout=60)
    manager.session_state[TOKEN_KEY] = token
    manager.run()
    assert not manager.exception, manager.exception
    assert "Signed in as the" in texts(manager)
