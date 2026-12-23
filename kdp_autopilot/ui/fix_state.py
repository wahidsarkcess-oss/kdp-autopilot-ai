"""Shared state of the Fix and proofread tools (v0.20): what was just saved, and which version to show next."""

from __future__ import annotations

import streamlit as st

SAVED_KEY = "qc_fix_saved"
NEXT_VERSION_KEY = "qc_version_next"
TOOL_KEY = "qc_fix_tool"
LAST_TOOL_KEY = "qc_fix_tool_last"
TOAST_KEY = "qc_fix_toast"


def remember_saved(version_id: int, version_no: int, what: str, chapter_id: int | None = None) -> None:
    """A change was saved as a new version: show it next, offer to approve it, and come back to the same tool."""
    st.session_state[SAVED_KEY] = {"version_id": version_id, "version_no": version_no, "what": what,
                                   "chapter_id": chapter_id}
    st.session_state[NEXT_VERSION_KEY] = version_id
    st.session_state[TOAST_KEY] = f"Saved as version {version_no}"
    if st.session_state.get(TOOL_KEY):
        st.session_state[LAST_TOOL_KEY] = st.session_state[TOOL_KEY]


def messages(prefix: str) -> None:
    """Show (once) the messages a tool left for the next run."""
    for kind, text in st.session_state.pop(f"{prefix}_msgs", []):
        getattr(st, kind)(text)


def leave_messages(prefix: str, *items: tuple[str, str]) -> None:
    st.session_state[f"{prefix}_msgs"] = list(items)


def forget(prefix: str) -> None:
    """Drop every widget value and preview stored under ``prefix``."""
    for name in [k for k in st.session_state if isinstance(k, str) and (k == prefix or k.startswith(prefix + "_"))]:
        del st.session_state[name]
