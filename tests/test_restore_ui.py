"""Settings > Backups: restore by upload and the online copy panel (headless AppTest, fake GitHub, no network)."""

from __future__ import annotations

import pytest
import streamlit as st
from sqlalchemy import select
from streamlit.testing.v1 import AppTest

from kdp_autopilot import backup, cloud_sync
from kdp_autopilot.config import Settings, reset_settings_cache
from kdp_autopilot.db.models import Niche
from kdp_autopilot.db.session import create_db_engine, make_session_factory, session_scope
from kdp_autopilot.services import owner_auth
from kdp_autopilot.services.bootstrap import bootstrap
from kdp_autopilot.ui.kdp_pages import TOKEN_KEY
from tests.fake_github import REPO, FakeGitHub

PASSWORD = "harbour-lantern-42"

PAGE = """
import streamlit as st
from kdp_autopilot.services.bootstrap import bootstrap
from kdp_autopilot.ui import pages

UPLOAD = st.session_state.get("_test_upload")
if UPLOAD is not None and not getattr(st, "_kdp_patched", False):
    real = st.file_uploader

    class _File:
        def __init__(self, data):
            self._data = data

        def getvalue(self):
            return self._data

    def fake(label, *args, **kwargs):
        if kwargs.get("key") == "restore_upload":
            data = st.session_state.get("_test_upload")
            return _File(data) if data is not None else None
        return real(label, *args, **kwargs)

    st.file_uploader = fake
    st._kdp_patched = True
    st._kdp_real_uploader = real

@st.cache_resource
def context():
    return bootstrap()

pages.render_settings(context())
"""


@pytest.fixture(autouse=True)
def _clean(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    cloud_sync.reset_sync()
    reset_settings_cache()
    st.cache_resource.clear()
    yield
    if getattr(st, "_kdp_patched", False):
        st.file_uploader = st._kdp_real_uploader
        st._kdp_patched = False
    cloud_sync.reset_sync()
    st.cache_resource.clear()


def names(settings: Settings) -> list[str]:
    engine = create_db_engine(settings.resolved_db_path)
    try:
        with session_scope(make_session_factory(engine)) as s:
            return sorted(s.scalars(select(Niche.name)))
    finally:
        engine.dispose()


def signed_in_token(settings: Settings) -> str:
    engine = create_db_engine(settings.resolved_db_path)
    try:
        with session_scope(make_session_factory(engine)) as s:
            return owner_auth.login(s, PASSWORD).token
    finally:
        engine.dispose()


def button(at, label):
    return next(b for b in at.button if b.label == label)


def field(at, label_start):
    return next(t for t in at.text_input if t.label.startswith(label_start))


def test_restore_by_upload_on_a_pc(tmp_path, monkeypatch):
    monkeypatch.setenv("KDP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("KDP_ENVIRONMENT", "test")
    monkeypatch.setenv("KDP_OWNER_PASSWORD", PASSWORD)
    settings = Settings(environment="test", data_dir=tmp_path / "data")
    ctx = bootstrap(Settings(environment="test", data_dir=tmp_path / "data", owner_password=PASSWORD))
    with session_scope(ctx.session_factory) as s:
        s.add(Niche(name="In the backup"))
    zip_bytes = backup.create_backup(settings, "manual").read_bytes()
    with session_scope(ctx.session_factory) as s:
        s.add(Niche(name="Added later"))
    ctx.engine.dispose()

    at = AppTest.from_string(PAGE, default_timeout=60)
    at.session_state[TOKEN_KEY] = signed_in_token(settings)
    at.session_state["_test_upload"] = zip_bytes
    at.run()
    assert not at.exception, at.exception
    assert any("passed every check" in s.value for s in at.success)
    field(at, "Owner password").set_value(PASSWORD)
    field(at, "Type RESTORE").set_value("restore")
    button(at, "Restore this backup").click().run()
    assert any("RESTORE in capital letters" in e.value for e in at.error)
    assert names(settings) == ["Added later", "In the backup"]

    field(at, "Owner password").set_value("wrong password here")
    field(at, "Type RESTORE").set_value("RESTORE")
    button(at, "Restore this backup").click().run()
    assert at.error and names(settings) == ["Added later", "In the backup"]

    field(at, "Owner password").set_value(PASSWORD)
    field(at, "Type RESTORE").set_value("RESTORE")
    button(at, "Restore this backup").click().run()
    assert not at.exception, at.exception
    assert names(settings) == ["In the backup"]
    assert TOKEN_KEY not in at.session_state  # signed out: the restored data has its own sessions
    assert "restored" in at.session_state["login_notice"]


def test_damaged_upload_is_refused(tmp_path, monkeypatch):
    monkeypatch.setenv("KDP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("KDP_ENVIRONMENT", "test")
    settings = Settings(environment="test", data_dir=tmp_path / "data", owner_password=PASSWORD)
    bootstrap(settings).engine.dispose()
    at = AppTest.from_string(PAGE, default_timeout=60)
    at.session_state["_test_upload"] = b"this is not a zip"
    at.run()
    assert not at.exception, at.exception
    assert any("failed its checks" in e.value for e in at.error)
    assert not any(b.label == "Restore this backup" for b in at.button)


def test_online_copy_panel_saves_and_loads_a_restore_point(tmp_path, monkeypatch):
    fake = FakeGitHub()
    env = {"KDP_DATA_DIR": str(tmp_path / "data"), "KDP_CLOUD_MODE": "true", "KDP_SYNC_REPO": REPO,
           "KDP_SYNC_TOKEN": "test-token", "KDP_OWNER_PASSWORD": PASSWORD}
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    from kdp_autopilot.config import load_settings
    settings = load_settings()
    sync = cloud_sync.get_sync(settings, transport=fake)

    at = AppTest.from_string(PAGE, default_timeout=60)
    at.run()
    assert not at.exception, at.exception
    sync.stop_background()
    assert any(s.value == "Online copy of your data" for s in at.subheader)
    engine = create_db_engine(settings.resolved_db_path)
    with session_scope(make_session_factory(engine)) as s:
        s.add(Niche(name="Day one"))
        token = owner_auth.login(s, PASSWORD).token
    engine.dispose()
    sync.mark_changed()
    at.session_state[TOKEN_KEY] = token
    button(at, "Save now").click().run()
    assert any(s.value == "Saved." for s in at.success)
    assert "manifest.json" in fake.files()

    engine = create_db_engine(settings.resolved_db_path)
    with session_scope(make_session_factory(engine)) as s:
        s.add(Niche(name="Mistake"))
    engine.dispose()
    button(at, "Save now").click().run()
    button(at, "Show restore points").click().run()
    assert at.selectbox and len(at.selectbox[-1].options) == 1
    field(at, "Owner password").set_value(PASSWORD)
    field(at, "Type RESTORE").set_value("RESTORE")
    button(at, "Load this restore point").click().run()
    assert not at.exception, at.exception
    assert TOKEN_KEY not in at.session_state
    assert names(settings) == ["Day one"]
    assert sync.pending  # the loaded copy becomes the saved copy at the next save
    sync.save()
    assert b"Mistake" not in fake.files()["database/kdp_autopilot.db"]


def test_app_start_rate_limited_shows_a_plain_message_and_a_reload_recovers(tmp_path, monkeypatch):
    """The whole app (app.py): GitHub rate-limits the start, the owner reloads, the saved copy comes back."""
    from tests.conftest import PROJECT_ROOT

    fake = FakeGitHub()
    env = {"KDP_DATA_DIR": str(tmp_path / "data"), "KDP_CLOUD_MODE": "true", "KDP_SYNC_REPO": REPO,
           "KDP_SYNC_TOKEN": "test-token", "KDP_OWNER_PASSWORD": PASSWORD}
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    from kdp_autopilot.config import load_settings
    settings = load_settings()
    sync = cloud_sync.get_sync(settings, transport=fake)
    sync.github._pause = 0
    fake.answer_next["GET"] = (429, {"retry-after": "60"}, "slow down")

    at = AppTest.from_file(str(PROJECT_ROOT / "app.py"), default_timeout=60)
    at.run()
    assert not at.exception, at.exception
    assert any("could not start" in e.value and "slow down" in e.value for e in at.error)
    assert any("Reload this page" in c.value for c in at.caption)
    assert "slow down" not in str(fake.files())  # nothing was written online
    assert not settings.resolved_db_path.exists()

    at.run()  # the reload
    assert not at.exception, at.exception
    assert not at.error, [e.value for e in at.error]
    assert sync.status().loaded
    assert any(b.label == "Sign in" for b in at.button)
    sync.stop_background()
