"""'Keep me signed in on this device': remembered sessions, the cookie, the sign-in page, Settings and online saves
(synthetic data, no network)."""

from __future__ import annotations

from datetime import timedelta

import pytest
import streamlit as st
from sqlalchemy import select
from streamlit.testing.v1 import AppTest

from kdp_autopilot.cloud_sync import watch_sessions
from kdp_autopilot.config import reset_settings_cache
from kdp_autopilot.db.migrations import upgrade_database
from kdp_autopilot.db.models import AuditLog, OwnerSession, UserSetting
from kdp_autopilot.db.session import create_db_engine, make_session_factory, session_scope
from kdp_autopilot.services import owner_auth as auth
from kdp_autopilot.ui import device_cookie
from tests.conftest import PROJECT_ROOT
from tests.kdp_flow import PASSWORD

IPHONE = ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) "
          "Version/18.0 Mobile/15E148 Safari/604.1")


def _row(factory, token) -> OwnerSession:
    with session_scope(factory) as s:
        row = s.scalar(select(OwnerSession).where(OwnerSession.token_sha256 == auth._token_hash(token)))
        s.expunge(row)
        return row


def _shift(factory, token, **delta):
    """Move a session back in time: as if it was signed in, last used and renewed ``delta`` ago."""
    with session_scope(factory) as s:
        row = s.scalar(select(OwnerSession).where(OwnerSession.token_sha256 == auth._token_hash(token)))
        for name in ("created_at", "last_seen_at", "expires_at", "token_set_at"):
            setattr(row, name, getattr(row, name) - timedelta(**delta))


def _signed_in(factory, *, remember=True, device=None) -> str:
    with session_scope(factory) as s:
        if auth.get_owner(s) is None:
            auth.set_password_locally(s, PASSWORD)
        return auth.login(s, PASSWORD, remember=remember, device=device).token


# --- the service ----------------------------------------------------------------------------------------------

def test_remembered_sign_in_lasts_seven_days_and_names_the_device(session_factory):
    token = _signed_in(session_factory, device="  iPhone ·\n Safari  ")
    row = _row(session_factory, token)
    assert row.remembered is True and row.device == "iPhone · Safari"
    assert timedelta(days=6, hours=23) < row.expires_at - row.created_at <= auth.REMEMBER_FOR
    with session_scope(session_factory) as s:
        entry = s.scalars(select(AuditLog).where(AuditLog.action == "owner_login")).all()[-1]
        assert '"remembered": true' in entry.details
        assert token not in (entry.details or "")


def test_ordinary_sign_in_is_unchanged(session_factory):
    token = _signed_in(session_factory, remember=False)
    row = _row(session_factory, token)
    assert row.remembered is False and row.device is None
    assert row.expires_at - row.created_at == auth.ABSOLUTE_TIMEOUT
    _shift(session_factory, token, minutes=31)
    with session_scope(session_factory) as s:
        assert auth.current_session(s, token) is None  # 30 idle minutes still end it


def test_remembered_sign_in_survives_idle_time_but_not_a_week_unused(session_factory):
    token = _signed_in(session_factory)
    _shift(session_factory, token, days=3)  # three days without using the app
    with session_scope(session_factory) as s:
        assert auth.current_session(s, token) is not None
    gone = _signed_in(session_factory)
    _shift(session_factory, gone, days=7, minutes=1)
    with session_scope(session_factory) as s:
        assert auth.current_session(s, gone) is None


def test_using_the_app_moves_the_end_seven_days_on_at_most_once_a_minute(session_factory):
    token = _signed_in(session_factory)
    _shift(session_factory, token, days=2)
    before = _row(session_factory, token)
    with session_scope(session_factory) as s:
        auth.current_session(s, token)
    after = _row(session_factory, token)
    assert after.last_seen_at > before.last_seen_at
    assert after.expires_at - after.last_seen_at == auth.REMEMBER_FOR
    with session_scope(session_factory) as s:
        auth.current_session(s, token)  # again within the minute: nothing is written
    assert _row(session_factory, token).last_seen_at == after.last_seen_at


def test_restore_keeps_a_fresh_token_and_extends_the_session(session_factory):
    token = _signed_in(session_factory)
    _shift(session_factory, token, hours=5)
    with session_scope(session_factory) as s:
        restored = auth.restore(s, token, "iPad · Safari")
    assert restored is not None and restored.token == token and restored.renewed is False
    row = _row(session_factory, token)
    assert row.device == "iPad · Safari"
    assert row.expires_at - row.last_seen_at == auth.REMEMBER_FOR


def test_restore_replaces_a_day_old_token_and_the_old_one_stops_working(session_factory):
    token = _signed_in(session_factory)
    _shift(session_factory, token, days=1, minutes=1)
    with session_scope(session_factory) as s:
        restored = auth.restore(s, token)
    assert restored.renewed is True and restored.token != token
    with session_scope(session_factory) as s:
        assert auth.current_session(s, token) is None
        assert auth.current_session(s, restored.token) is not None
        assert auth.restore(s, token) is None
        assert s.scalars(select(AuditLog).where(AuditLog.action == "owner_remembered_token_renewed")).first()


@pytest.mark.parametrize("case", ["ordinary", "signed out", "expired", "unknown", "empty"])
def test_restore_refuses_what_should_not_sign_in(session_factory, case):
    token = _signed_in(session_factory, remember=case != "ordinary")
    if case == "signed out":
        with session_scope(session_factory) as s:
            auth.logout(s, token)
    elif case == "expired":
        _shift(session_factory, token, days=8)
    elif case == "unknown":
        token = "x" * 43
    elif case == "empty":
        token = None
    with session_scope(session_factory) as s:
        assert auth.restore(s, token) is None


def test_approval_still_needs_the_password_after_a_restore(session_factory):
    token = _signed_in(session_factory)
    with session_scope(session_factory) as s:
        token = auth.restore(s, token).token
    with session_scope(session_factory) as s:
        auth.require_owner(s, token)
        with pytest.raises(auth.AuthError, match="Re-enter your owner password"):
            auth.require_owner(s, token, fresh_password=True)


def test_password_change_and_sign_out_everywhere_end_remembered_sign_ins(session_factory):
    phone = _signed_in(session_factory, device="iPhone · Safari")
    laptop = _signed_in(session_factory, device="Windows · Edge")
    with session_scope(session_factory) as s:
        assert [r.device for r in auth.remembered_sessions(s)] == ["Windows · Edge", "iPhone · Safari"]
        assert auth.change_password(s, laptop, PASSWORD, "a brand new password 7").ok
    with session_scope(session_factory) as s:
        assert auth.current_session(s, phone) is None and auth.remembered_sessions(s) == []
    with session_scope(session_factory) as s:
        a = auth.login(s, "a brand new password 7", remember=True).token
        b = auth.login(s, "a brand new password 7", remember=False).token
    with session_scope(session_factory) as s:
        with pytest.raises(auth.AuthError):
            auth.sign_out_everywhere(s, "not-a-token-at-all-xxxxxxxx")
        assert auth.sign_out_everywhere(s, b) == 2
    with session_scope(session_factory) as s:
        assert auth.current_session(s, a) is None and auth.current_session(s, b) is None
        assert s.scalars(select(AuditLog).where(AuditLog.action == "owner_signed_out_everywhere")).first()


# --- online saves ---------------------------------------------------------------------------------------------

class _Recorder:
    def __init__(self):
        self.calls: list[bool] = []

    def mark_changed(self, *, draft_only: bool = False) -> None:
        self.calls.append(draft_only)


def test_last_seen_alone_does_not_ask_for_an_online_save(engine):
    factory = make_session_factory(engine)
    recorder = _Recorder()
    watch_sessions(factory, recorder)
    token = _signed_in(factory)
    assert recorder.calls[-1] is False  # a new sign-in is saved online like any change
    recorder.calls.clear()
    _shift(factory, token, minutes=5)  # (this test helper's own write is a real change)
    recorder.calls.clear()
    with session_scope(factory) as s:
        assert auth.current_session(s, token) is not None  # writes "last seen" and the new end time
    assert recorder.calls == []
    with session_scope(factory) as s:
        auth.current_session(s, token)
        s.add(UserSetting(key="ui.full_menu", value="1"))  # a real change in the same commit
    assert recorder.calls == [False]
    recorder.calls.clear()
    _shift(factory, token, days=1, minutes=1)
    recorder.calls.clear()
    with session_scope(factory) as s:
        auth.restore(s, token)  # a renewed token is saved, so a restart keeps it
    assert recorder.calls == [False]


# --- the cookie -----------------------------------------------------------------------------------------------

def test_cookie_script_quotes_the_token_and_limits_the_cookie():
    token = "A" * 20 + "_-b" * 7
    code = device_cookie.script("write", token)
    assert f"'kdp_remember='+\"{token}\"+'" in code
    assert f"Max-Age={int(auth.REMEMBER_FOR.total_seconds())}" in code and "SameSite=Strict" in code
    assert "'; Secure'" in code and "Path=/" in code
    gone = device_cookie.script("clear", None)
    assert "Max-Age=0" in gone and token not in gone


@pytest.mark.parametrize("bad", ["", "short", "x" * 30 + "'</script><script>alert(1)//", "a b" * 10, None])
def test_cookie_refuses_anything_but_a_session_token(bad):
    with pytest.raises(ValueError):
        device_cookie.script("write", bad)


@pytest.mark.parametrize("agent, label", [
    (IPHONE, "iPhone · Safari"),
    ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) CriOS/131.0 Mobile Safari/604.1", "iPhone · Chrome"),
    ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0 Safari/537.36 Edg/131.0", "Windows · Edge"),
    ("Mozilla/5.0 (Linux; Android 15) Chrome/131.0 Mobile Safari/537.36", "Android · Chrome"),
    ("Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) Version/18.0 Safari/605.1.15", "Mac · Safari"),
    ("", None),
])
def test_device_names_are_short_and_plain(agent, label):
    assert device_cookie.describe(agent) == label


# --- the app --------------------------------------------------------------------------------------------------

APP = """
from kdp_autopilot.ui import device_cookie
_real = device_cookie.read
device_cookie.read = lambda: COOKIE
try:
    from kdp_autopilot.ui import shell
    shell.run()
finally:
    device_cookie.read = _real
"""


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("KDP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("KDP_ENVIRONMENT", "test")
    monkeypatch.chdir(tmp_path)
    reset_settings_cache()
    st.cache_resource.clear()
    holder = {}

    def make(cookie: str | None = None) -> AppTest:
        return AppTest.from_string(f"COOKIE = {cookie!r}\n" + APP, default_timeout=60)

    def db():
        if "f" not in holder:
            path = tmp_path / "data" / "kdp_autopilot.db"
            holder["e"] = create_db_engine(path)
            upgrade_database(holder["e"], path, tmp_path / "data" / "backups")  # as the app does at start
            holder["f"] = make_session_factory(holder["e"])
        return holder["f"]

    yield make, db
    if "e" in holder:
        holder["e"].dispose()
    st.cache_resource.clear()


def _cookie_scripts(at) -> list[str]:
    return [h.proto.body for h in at.get("html") if "kdp_remember=" in h.proto.body]


def _sign_in(at, *, remember: bool):
    next(t for t in at.text_input if t.label == "Owner password").set_value(PASSWORD)
    box = next(c for c in at.checkbox if c.label == "Keep me signed in on this device for 7 days")
    assert box.value is False  # off unless ticked
    box.set_value(remember)
    next(b for b in at.button if b.label == "Sign in").click().run()
    assert not at.exception, at.exception


def _owner(db):
    with session_scope(db()) as s:
        auth.set_password_locally(s, PASSWORD)


def test_ticking_the_box_writes_the_cookie_and_says_so(app):
    make, db = app
    at = make().run()
    _owner(db)
    at.run()
    assert "Don't tick this on a shared computer." in [c.value for c in at.caption]
    _sign_in(at, remember=True)
    assert at.title[0].value == "Home"
    from kdp_autopilot.ui.kdp_pages import TOKEN_KEY
    token = at.session_state[TOKEN_KEY]
    scripts = _cookie_scripts(at)
    assert len(scripts) == 1 and f'"{token}"' in scripts[0] and "Max-Age=604800" in scripts[0]
    assert "kept signed in on this device" in " ".join(c.value for c in at.sidebar.caption)
    with session_scope(db()) as s:
        assert [r.remembered for r in auth.remembered_sessions(s)] == [True]
    at.run()
    assert _cookie_scripts(at) == []  # written once, not on every click


def test_without_the_box_no_cookie_is_written(app):
    make, db = app
    at = make().run()
    _owner(db)
    at.run()
    _sign_in(at, remember=False)
    assert at.title[0].value == "Home" and _cookie_scripts(at) == []
    assert "30 idle minutes" in " ".join(c.value for c in at.sidebar.caption)


def test_an_old_cookie_is_deleted_when_signing_in_without_the_box(app):
    make, db = app
    _owner(db)
    at = make("y" * 43).run()  # an old cookie that no longer works
    assert at.title[0].value == "KDP AUTOPILOT AI"  # the sign-in page
    _sign_in(at, remember=False)
    assert any("Max-Age=0" in code for code in _cookie_scripts(at))


def test_a_reload_with_the_cookie_signs_straight_back_in(app):
    make, db = app
    _owner(db)
    with session_scope(db()) as s:
        token = auth.login(s, PASSWORD, remember=True).token
    at = make(token).run()
    assert not at.exception, at.exception
    assert at.title[0].value == "Home"
    scripts = _cookie_scripts(at)
    assert len(scripts) == 1 and f'"{token}"' in scripts[0]  # written again: 7 more days


def test_a_reload_with_a_stale_cookie_shows_the_sign_in_page_and_keeps_the_cookie(app):
    make, db = app
    _owner(db)
    with session_scope(db()) as s:
        token = auth.login(s, PASSWORD, remember=True).token
        auth.logout(s, token)
    at = make(token).run()
    assert at.title[0].value == "KDP AUTOPILOT AI"
    assert _cookie_scripts(at) == []  # another tab may have written a newer one


def test_sign_out_deletes_the_cookie_and_does_not_sign_back_in(app):
    make, db = app
    _owner(db)
    with session_scope(db()) as s:
        token = auth.login(s, PASSWORD, remember=True).token
    at = make(token).run()
    assert at.title[0].value == "Home"
    next(b for b in at.sidebar.button if b.label == "Sign out").click().run()
    assert at.title[0].value == "KDP AUTOPILOT AI"
    assert any("Max-Age=0" in code for code in _cookie_scripts(at))
    at.run()
    assert at.title[0].value == "KDP AUTOPILOT AI"  # the old cookie is not used again in this tab
    with session_scope(db()) as s:
        assert auth.current_session(s, token) is None


SETTINGS = """
from kdp_autopilot.ui import device_cookie
_real = device_cookie.read
device_cookie.read = lambda: COOKIE
try:
    import streamlit as st
    from kdp_autopilot.ui import shell
    ctx = shell._get_context()
    from kdp_autopilot.ui import login, pages
    login.restore_from_cookie(ctx)
    device_cookie.apply_pending()
    if login.signed_in(ctx):
        pages._render_devices(ctx)
    else:
        st.title("signed out")
finally:
    device_cookie.read = _real
"""


def test_settings_lists_devices_and_signs_out_everywhere(app, tmp_path):
    make, db = app
    _owner(db)
    with session_scope(db()) as s:
        token = auth.login(s, PASSWORD, remember=True, device="iPhone · Safari").token
        other = auth.login(s, PASSWORD, remember=True, device="Windows · Edge").token
    at = AppTest.from_string(f"COOKIE = {token!r}\n" + SETTINGS, default_timeout=60).run()
    assert not at.exception, at.exception
    devices = list(at.dataframe[0].value["Device"])
    assert devices == ["iPhone · Safari (this device)", "Windows · Edge"]
    go = next(b for b in at.button if b.label == "Sign out everywhere")
    assert go.disabled
    next(c for c in at.checkbox if c.label == "Yes, sign out on every device").check().run()
    next(b for b in at.button if b.label == "Sign out everywhere").click().run()
    assert not at.exception, at.exception
    assert at.title[0].value == "signed out"
    assert any("Max-Age=0" in code for code in _cookie_scripts(at))
    with session_scope(db()) as s:
        assert auth.current_session(s, token) is None and auth.current_session(s, other) is None
