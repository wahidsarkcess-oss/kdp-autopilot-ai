"""The "keep me signed in on this device" cookie.

Streamlit cannot send cookie headers, so a tiny script in the page writes the cookie; the server reads it back
when the page is opened again (``st.context.cookies``). The cookie holds only the random session token; the
database keeps its SHA-256. It is limited to this app (SameSite=Strict), sent only over HTTPS when the app is
served over HTTPS (online), and expires 7 days after it was last written.

Because a page script writes it, the page's own scripts can read it (it cannot be HttpOnly). That is why the
token is replaced regularly, the session can be ended from Settings on every device, and approvals still ask
for the password.
"""

from __future__ import annotations

import inspect
import json
import re

import streamlit as st

from kdp_autopilot.services.owner_auth import REMEMBER_FOR

COOKIE = "kdp_remember"
_PENDING = "_device_cookie_pending"  # ("write", token) or ("clear", None), done on the next page run
_TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{20,100}")  # what secrets.token_urlsafe makes


def read() -> str | None:
    """The token in this device's cookie, as sent when the page was opened (None when absent or malformed)."""
    try:
        value = st.context.cookies.get(COOKIE)
    except Exception:  # no browser connection (some tests)
        return None
    return value if isinstance(value, str) and _TOKEN_RE.fullmatch(value) else None


def device_label() -> str | None:
    """A short, plain name for this device from the browser's own description, e.g. "iPhone · Safari"."""
    try:
        agent = st.context.headers.get("User-Agent")
    except Exception:
        return None
    return describe(agent) if isinstance(agent, str) else None


def describe(agent: str) -> str | None:
    system = next((name for key, name in (("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"),
                                          ("Windows", "Windows"), ("Macintosh", "Mac"), ("CrOS", "Chromebook"),
                                          ("Linux", "Linux")) if key in agent), None)
    browser = next((name for key, name in (("Edg/", "Edge"), ("CriOS", "Chrome"), ("FxiOS", "Firefox"),
                                           ("Firefox/", "Firefox"), ("Chrome/", "Chrome"),
                                           ("Safari/", "Safari")) if key in agent), None)
    parts = [p for p in (system, browser) if p]
    return " · ".join(parts) or None


def remember(token: str) -> None:
    """Write the cookie on the next page run (the sign-in page reruns into the app straight away)."""
    if not _TOKEN_RE.fullmatch(token or ""):
        raise ValueError("not a session token")
    st.session_state[_PENDING] = ("write", token)


def forget() -> None:
    """Delete the cookie on this device on the next page run."""
    st.session_state[_PENDING] = ("clear", None)


def script(action: str, token: str | None) -> str:
    """The script that writes or deletes the cookie. The token is checked and JSON-quoted, never pasted raw."""
    if action == "write":
        if not _TOKEN_RE.fullmatch(token or ""):
            raise ValueError("not a session token")
        value, age = json.dumps(token), int(REMEMBER_FOR.total_seconds())
    else:
        value, age = '""', 0
    # In the fallback frame, location is about:srcdoc, so the page's own address decides on Secure.
    return ("<script>(function(){var p=location.protocol;try{p=window.parent.location.protocol;}catch(e){}"
            "var s=p==='https:'?'; Secure':'';"
            f"document.cookie='{COOKIE}='+{value}+'; Path=/; Max-Age={age}; SameSite=Strict'+s;}})();</script>")


def apply_pending() -> None:
    """Run a waiting write or delete. Call once near the top of every page run, signed in or not."""
    pending = st.session_state.pop(_PENDING, None)
    if not pending:
        return
    code = script(*pending)
    if "unsafe_allow_javascript" in inspect.signature(st.html).parameters:
        st.html(code, unsafe_allow_javascript=True)
    else:  # Streamlit before st.html could run scripts: a hidden frame on the same site does the same
        import streamlit.components.v1 as components

        components.html(code, height=0)
