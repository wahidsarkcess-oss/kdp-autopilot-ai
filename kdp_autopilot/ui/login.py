"""App-wide owner sign-in (Phase 8).

With ``KDP_REQUIRE_LOGIN`` on (the default, and always on in production) no
page is shown until the owner signs in. The same owner password and session
token as the Publishing Manager are used (``services/owner_auth.py``), so
signing in once covers both, and every rule there applies: salted scrypt
hash, five wrong passwords lock sign-in for five minutes, sessions end after
30 idle minutes or 8 hours, and the token lives only in this browser
session's memory on the server (the database keeps its SHA-256).

"Keep me signed in on this device" (off by default) also keeps the token in a
cookie on the device (``ui/device_cookie.py``), so a reload signs straight
back in for 7 days after the last use. Approvals still ask for the password.
"""

from __future__ import annotations

from datetime import datetime, timezone

import streamlit as st

from kdp_autopilot import APP_NAME, cloud_sync
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.services import owner_auth as auth
from kdp_autopilot.services.bootstrap import AppContext
from kdp_autopilot.ui import device_cookie, kept_form, listing_draft, theme
from kdp_autopilot.ui.kdp_pages import TOKEN_KEY

NOTICE_KEY = "login_notice"
RESTORE_TRIED = "_remember_tried"  # the cookie is tried once per browser session, when the page opens
NEW_PASSWORD_ONLINE = ("On share.streamlit.io, open this app's Settings > Secrets, put a new password of 12 characters "
                       "or more after `KDP_OWNER_PASSWORD`, save, then reboot the app.")
REMEMBER_LABEL = "Keep me signed in on this device for 7 days"


def token() -> str | None:
    return st.session_state.get(TOKEN_KEY)


def signed_in(ctx: AppContext) -> bool:
    with session_scope(ctx.session_factory) as session:
        return auth.current_session(session, token()) is not None


def restore_from_cookie(ctx: AppContext) -> None:
    """Sign straight back in from this device's "keep me signed in" cookie, once per browser session.

    A cookie that no longer works is left alone: another tab may have just written a renewed one. Signing in
    again overwrites it, and signing out deletes it.
    """
    if st.session_state.get(RESTORE_TRIED):
        return
    st.session_state[RESTORE_TRIED] = True
    if signed_in(ctx):
        return
    cookie = device_cookie.read()
    if cookie is None:
        return
    with session_scope(ctx.session_factory) as session:
        result = auth.restore(session, cookie, device_cookie.device_label())
    if result is None:
        return
    st.session_state[TOKEN_KEY] = result.token
    device_cookie.remember(result.token)  # written again, so the cookie also lasts 7 more days


def _setup_form(ctx: AppContext) -> None:
    st.subheader("Set up the owner password", anchor=False)
    if ctx.settings.cloud_mode:
        st.caption(f"No owner password is set yet. {NEW_PASSWORD_ONLINE}")
    else:
        st.caption("Enter the one-time setup code shown in the window where the app was started (it is also in the "
                   "log file), or run `python -m kdp_autopilot.owner_cli` on the computer running the app.")
    st.caption("This is a password for this app only. Never enter your Amazon or KDP password here.")
    with st.form("gate_setup"):
        code = st.text_input("Setup code")
        first = st.text_input("New owner password (12 characters or more)", type="password")
        second = st.text_input("Type it again", type="password")
        go = st.form_submit_button("Create owner password", type="primary", width="stretch")
    if go:
        if first != second:
            st.error("The two passwords are different.")
            return
        try:
            with session_scope(ctx.session_factory) as session:
                auth.create_owner(session, first, code)
        except auth.AuthError as exc:
            st.error(str(exc))
            return
        st.session_state[NOTICE_KEY] = "Owner password created. Sign in now."
        st.rerun()


def _sign_in_form(ctx: AppContext) -> None:
    st.subheader("Sign in", anchor=False)
    st.caption("Enter the owner password for this app. It is not your Amazon or KDP password.")
    with st.form("gate_login"):
        password = st.text_input("Owner password", type="password")
        remember = st.checkbox(REMEMBER_LABEL, value=False,
                               help="A reload or reopening the app signs you straight back in on this device. "
                                    "Approving a book still asks for the password.")
        st.caption("Don't tick this on a shared computer.")
        go = st.form_submit_button("Sign in", type="primary", width="stretch", icon=":material/lock_open:")
    if go:
        with session_scope(ctx.session_factory) as session:
            result = auth.login(session, password, remember=remember,
                                device=device_cookie.device_label() if remember else None)
        if result.ok:
            st.session_state[TOKEN_KEY] = result.token
            st.session_state.pop(NOTICE_KEY, None)
            if remember:
                device_cookie.remember(result.token)
                cloud_sync.save_soon()  # online, the remembered sign-in survives a restart of the app
            elif device_cookie.read() is not None:
                device_cookie.forget()  # an old cookie on this device is not wanted any more
            st.rerun()
        st.error(result.message)
    if ctx.settings.cloud_mode:
        st.caption(f"Forgot it? {NEW_PASSWORD_ONLINE} Your books are not touched, and every signed-in session ends.")
    else:
        st.caption("Forgot it? On the computer running the app, run `python -m kdp_autopilot.owner_cli` to set a new "
                   "one. That ends every signed-in session.")


def render_gate(ctx: AppContext) -> None:
    """The only page shown until the owner signs in: one centred card (full width on a phone)."""
    with session_scope(ctx.session_factory) as session:
        exists = auth.owner_exists(session)
    _, middle, _ = st.columns([1, 1.5, 1])
    with middle:
        st.html('<div style="height:3vh"></div>')
        with st.container(border=True, key="gate_card"):
            st.html(f'<div class="kdp-gate-brand">{theme.brand_mark()}</div>')
            st.title(APP_NAME, anchor=False)
            st.caption("Your private publishing studio for Amazon KDP. "
                       + ("Your work is saved in your private GitHub repository." if ctx.settings.cloud_mode
                          else "Everything stays on this computer."))
            if notice := st.session_state.get(NOTICE_KEY):
                st.success(notice)
            if st.session_state.get(listing_draft.HELD_KEY):
                st.info("You were signed out. The listing text you typed is still here: sign in on this page and it "
                        "is put back.")
            elif st.session_state.get(kept_form.HELD_KEY):
                st.info("You were signed out. The text you typed is still here: sign in on this page and it is put "
                        "back.")
            if exists:
                _sign_in_form(ctx)
            else:
                _setup_form(ctx)


def sidebar_account(ctx: AppContext) -> None:
    """Who is signed in, and a sign-out button, in the sidebar."""
    with st.sidebar:
        if not ctx.settings.require_login:
            st.caption("Sign-in is switched off (development only). Only the Publishing Manager asks for the "
                       "owner password.")
            return
        with session_scope(ctx.session_factory) as session:
            row = auth.current_session(session, token())
            remembered = bool(row and row.remembered)
        if remembered:
            st.caption(":material/verified_user: Signed in as the owner, kept signed in on this device until you "
                       "sign out or don't use the app for 7 days.")
        else:
            st.caption(":material/verified_user: Signed in as the owner. You are signed out after 30 idle minutes.")
        if line := online_status_line():
            st.caption(line)
        if st.button("Sign out", key="gate_logout", icon=":material/logout:", width="stretch"):
            with session_scope(ctx.session_factory) as session:
                auth.logout(session, token())
            cloud_sync.save_soon()
            st.session_state.pop(TOKEN_KEY, None)
            device_cookie.forget()
            st.session_state[NOTICE_KEY] = "Signed out."
            st.rerun()


def _ago(when: datetime, now: datetime) -> str:
    seconds = max(0, int((now - when).total_seconds()))
    if seconds < 60:
        return "just now"
    if seconds < 3600:
        return f"{seconds // 60} min ago"
    return f"{seconds // 3600} h ago"


def online_status_line(now: datetime | None = None) -> str | None:
    """One line for the sidebar of every page: when the online copy was last saved (None on a PC)."""
    sync = cloud_sync.current_sync()
    if sync is None:
        return None
    status = sync.status()
    now = now or datetime.now(timezone.utc)
    if status.last_error:
        retry = f" Next try at {status.next_try_at:%H:%M} UTC." if status.next_try_at else " Trying again soon."
        if status.rate_limited:
            return (":material/hourglass_top: :orange[GitHub asked the app to slow down.] Your changes are kept and "
                    "saved online when it allows." + retry)
        tries = f" ({status.failures} tries)" if status.failures > 1 else ""
        return (f":material/cloud_off: :red[Online copy not saved{tries}.]" + retry
                + " Details in Settings > Backups.")
    if status.saving:
        return ":material/cloud_sync: Saving the online copy…"
    if status.pending:
        return ":material/cloud_upload: Changes are being saved online (within a minute)."
    if status.last_saved_at is not None:
        return f":material/cloud_done: Online copy saved {_ago(status.last_saved_at, now)}."
    return ":material/cloud_done: Online copy is up to date."
