"""A text box that keeps its text as a draft (v0.14.1, see ``services/drafts.py``).

The text is saved each time the box loses focus (Streamlit sends a text box's
value when you tap or click outside it), and put back the next time the page is
built in a new browser session: after a reload, after signing in again, or on
another device. Used for Claude's answers and the chapter editor; not for the
best-seller paste box, whose text the app promises not to keep.
"""

from __future__ import annotations

from datetime import datetime, timezone

import streamlit as st
from sqlalchemy.exc import SQLAlchemyError

from kdp_autopilot.db.session import session_scope
from kdp_autopilot.logging_setup import get_logger
from kdp_autopilot.services import drafts
from kdp_autopilot.services import owner_auth as auth
from kdp_autopilot.services.bootstrap import AppContext

log = get_logger("ui.drafts")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _keys(key: str) -> tuple[str, str, str]:
    return f"{key}__draft_restored", f"{key}__draft_saved", f"{key}__draft_error"


def _start_key(key: str) -> str:
    """Where the box keeps the default and base it was started from (to notice newer saved text)."""
    return f"{key}__draft_start"


SIGNED_OUT_KEEP = ("You were signed out, so this text was not kept as a draft. Sign in again, then tap outside "
                   "the box to keep it.")
SIGNED_OUT_DISCARD = "You were signed out, so the draft was not discarded. Sign in again first."


def _signed_in(ctx: AppContext) -> bool:
    """A live owner session for this browser tab (always true when sign-in is switched off, in development).

    Streamlit runs a widget's callback before the page script, so before the sign-in gate in ``ui/shell.py``.
    The callbacks therefore check the session themselves: an expired or signed-out tab never writes or deletes.
    """
    if not ctx.settings.require_login:
        return True
    from kdp_autopilot.ui.kdp_pages import TOKEN_KEY  # here, not at the top: kdp_pages imports pages using drafts

    try:
        with session_scope(ctx.session_factory) as session:
            return auth.current_session(session, st.session_state.get(TOKEN_KEY)) is not None
    except SQLAlchemyError as exc:
        log.error("Could not check the sign-in for a draft: %s", exc)
        return False


def _autosave(ctx: AppContext, key: str, scope: str, default: str, base: str | None) -> None:
    restored, saved, error = _keys(key)
    if not _signed_in(ctx):
        st.session_state[error] = SIGNED_OUT_KEEP
        return
    text = st.session_state.get(key) or ""
    try:
        with session_scope(ctx.session_factory) as session:
            if text == default or not text.strip():
                drafts.clear_draft(session, scope)
                kept = None
            else:
                kept = drafts.save_draft(session, scope, text, base=base)
    except drafts.DraftError as exc:
        st.session_state[error] = str(exc)
        return
    except SQLAlchemyError as exc:
        log.error("Could not keep the draft %s: %s", scope, exc)
        st.session_state[error] = "The draft could not be kept. Copy your text somewhere safe before leaving."
        return
    st.session_state.pop(error, None)
    st.session_state[saved] = kept.saved_at if kept else None
    if kept is None:
        st.session_state.pop(restored, None)


def _discard(ctx: AppContext, key: str, scope: str, default: str) -> None:
    if not _signed_in(ctx):
        st.session_state[_keys(key)[2]] = SIGNED_OUT_DISCARD
        return
    with session_scope(ctx.session_factory) as session:
        drafts.clear_draft(session, scope)
    st.session_state[key] = default
    for extra in _keys(key):
        st.session_state.pop(extra, None)
    st.session_state[_start_key(key)] = (default, None)


def forget(ctx: AppContext, key: str, scope: str) -> None:
    """The text was saved for real: drop the draft and empty the box on the next run."""
    with session_scope(ctx.session_factory) as session:
        drafts.clear_draft(session, scope)
    st.session_state.pop(key, None)
    for extra in (*_keys(key), _start_key(key)):
        st.session_state.pop(extra, None)


def draft_text_area(ctx: AppContext, label: str, *, key: str, scope: str, default: str = "", base: str | None = None,
                    **kwargs) -> str:
    """``st.text_area`` whose text is kept as a draft. ``default`` is what the box shows without a draft.

    ``base`` names what the text was started from (for example a revision); a draft made from another base is
    still put back, with a warning that the saved text changed since.
    """
    restored, saved, error = _keys(key)
    started = st.session_state.get(_start_key(key))
    if key in st.session_state and started is not None and started[0] != default:
        # The saved text changed elsewhere since this box was filled (another page, a restore). Untouched text is
        # replaced by the new text; edits are kept, with the warning below.
        if st.session_state[key] == started[0]:
            del st.session_state[key]
        else:
            st.session_state[restored] = (st.session_state.get(saved) or _now(), started[1])
    if key not in st.session_state:
        with session_scope(ctx.session_factory) as session:
            draft = drafts.load_draft(session, scope)
        if draft is not None and draft.text != default:
            st.session_state[key] = draft.text
            st.session_state[restored] = (draft.saved_at, draft.base)
        else:
            st.session_state[key] = default
    st.session_state[_start_key(key)] = (default, base)
    value = st.text_area(label, key=key, on_change=_autosave, args=(ctx, key, scope, default, base), **kwargs)
    if problem := st.session_state.get(error):
        st.warning(problem)
    info, when = st.session_state.get(restored), st.session_state.get(saved)
    if info:
        restored_at, draft_base = info
        st.caption(f":material/restore: Your unsaved text from {restored_at:%Y-%m-%d %H:%M} UTC was put back. "
                   "Save it with the button below, or discard it.")
        if base is not None and draft_base is not None and draft_base != base:
            st.warning("This was saved since the draft was made. Check the text before you save it.")
    elif when:
        st.caption(f":material/save: Draft kept automatically at {when:%H:%M} UTC.")
    if info or when:
        st.button("Discard the draft", key=f"{key}__discard", icon=":material/delete:",
                  on_click=_discard, args=(ctx, key, scope, default))
    return value
