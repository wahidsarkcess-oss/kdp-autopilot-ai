"""Light and dark mode (v0.18).

Both palettes live in .streamlit/config.toml, so Streamlit draws every control in the chosen one. Streamlit keeps
the chosen palette in the browser (local storage) and reads it only when the page loads, and it has no command
to switch from the page. So the switch here:

1. saves the choice in the database (the same on the phone and the computer, like the menu choice);
2. writes it where Streamlit's own theme menu keeps it (one key per page address of the app);
3. reloads the page when that keeps the owner signed in (sign-in is off, or this device is "kept signed in").
   Otherwise the choice shows the next time the app is opened, and Streamlit's own menu (⋮ > Settings) switches
   at once.

A choice made in Streamlit's own menu is saved too, so the two never fight.
"""

from __future__ import annotations

import inspect
import json

import streamlit as st

from kdp_autopilot.db.session import session_scope
from kdp_autopilot.services import ui_prefs
from kdp_autopilot.services.bootstrap import AppContext
from kdp_autopilot.ui import device_cookie, theme
from kdp_autopilot.ui.navigation import all_sections

LABELS = {"light": "Light", "dark": "Dark"}
_PENDING = "_theme_pending"  # (mode, reload) to write on this page run
_SYNCED = "_theme_synced"  # the saved choice was checked against the browser in this session
_WAITING = "_theme_waiting"  # written without a reload: the browser shows it from the next visit


def saved(ctx: AppContext) -> str | None:
    with session_scope(ctx.session_factory) as session:
        return ui_prefs.theme(session)


def can_reload(ctx: AppContext) -> bool:
    """A reload keeps the owner signed in only without sign-in or on a device that is kept signed in."""
    return not ctx.settings.require_login or device_cookie.read() is not None


def script(mode: str, reload: bool) -> str:
    """Write the mode where Streamlit keeps its theme choice, for every page address, then maybe reload.

    The page keys are fixed names from the menu and the mode is one of two words, both JSON-quoted."""
    if mode not in LABELS:
        raise ValueError("unknown mode")
    keys = json.dumps([s.key for s in all_sections()])
    want = json.dumps(json.dumps(LABELS[mode]))  # Streamlit stores the JSON text "Dark", quotes included
    # No "<" or "&" in the code: the page's HTML cleaner would read them as markup and the script would not run.
    return ("<script>(function(){try{var want=" + want + ",keys=" + keys + ",p=location.pathname,base=p,i,j,n;"
            "for(i=0;keys.length>i;i++){var k='/'+keys[i];"
            "if(p.length>=k.length){if(p.slice(-k.length)===k){base=p.slice(0,-k.length);break;}}}"
            "if(base.slice(-1)!=='/'){base+='/';}"
            "var paths=[base,base.slice(0,-1)||'/',p],changed=false;"
            "for(j=0;keys.length>j;j++){paths.push(base+keys[j]);}"
            "for(n=0;paths.length>n;n++){var key='stActiveTheme-'+paths[n]+'-v2';"
            "if(window.localStorage.getItem(key)!==want){window.localStorage.setItem(key,want);changed=true;}}"
            # at most one reload in a row for the same choice in this tab: if the browser does not keep the
            # value, the page stays as it is instead of reloading again and again
            "var ss=window.sessionStorage,mark='kdp-theme-reloaded';"
            "if(changed){if(" + ("true" if reload else "false") + "){if(ss.getItem(mark)!==want){"
            "ss.setItem(mark,want);window.location.reload();}}}else{ss.removeItem(mark);}"
            "}catch(e){}})();</script>")


SLOT = "kdp_theme_sync"  # the script gets a container of its own, so it always mounts fresh


def _run(code: str) -> None:
    if "unsafe_allow_javascript" in inspect.signature(st.html).parameters:
        # A script runs only when its element first appears; one that takes over a spot another element held on
        # the run before can be patched in place and never run. Its own empty container rules that out.
        with st.container(key=SLOT):
            st.html(code, unsafe_allow_javascript=True)
    else:  # older Streamlit: a frame on the same site can still reach the page's storage
        import streamlit.components.v1 as components

        components.html(code.replace("window.localStorage", "window.parent.localStorage")
                        .replace("location.", "window.parent.location."), height=0)


def sync(ctx: AppContext) -> None:
    """Call once near the top of every page run, after sign-in. Applies a waiting switch; keeps the saved choice
    and the browser's in step."""
    pending = st.session_state.pop(_PENDING, None)
    if pending:
        _run(script(*pending))
        if not pending[1]:
            st.session_state[_WAITING] = True
        return
    wanted = saved(ctx)
    shown = theme.current_mode(None) if _reported() else None
    if shown is None or st.session_state.get(_WAITING):
        return
    if not st.session_state.get(_SYNCED):
        st.session_state[_SYNCED] = True
        if wanted and wanted != shown:  # a new device or browser: show the owner's choice
            reload = can_reload(ctx)
            _run(script(wanted, reload))
            st.session_state[_WAITING] = not reload
        return
    if wanted != shown:  # changed in Streamlit's own menu: remember it
        with session_scope(ctx.session_factory) as session:
            ui_prefs.set_theme(session, shown)


def _reported() -> bool:
    try:
        return st.context.theme.type in theme.MODES
    except Exception:
        return False


def switch(ctx: AppContext, *, key: str) -> None:
    """The Light / Dark switch."""
    current = saved(ctx) or theme.current_mode(None)
    if st.session_state.get(key) not in (None, current) and not st.session_state.get(f"{key}_changed"):
        st.session_state[key] = current  # changed elsewhere (the other switch, or Streamlit's own menu)
    st.session_state.pop(f"{key}_changed", None)
    choice = st.segmented_control("Appearance", list(LABELS), format_func=LABELS.get, default=current,
                                  key=key, label_visibility="collapsed", width="stretch",
                                  on_change=lambda: st.session_state.__setitem__(f"{key}_changed", True))
    if choice and choice != current:
        with session_scope(ctx.session_factory) as session:
            ui_prefs.set_theme(session, choice)
        reload = can_reload(ctx)
        st.session_state[_PENDING] = (choice, reload)
        if not reload:
            st.toast(f"{LABELS[choice]} mode saved. It shows the next time you open the app; to switch now, use "
                     "the ⋮ menu at the top right > Settings.", icon=":material/contrast:")
        st.rerun()
