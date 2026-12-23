"""Quality Control > Fix and proofread (v0.20): one tool at a time, chosen at the top.

* Fix sentences that need a source (the writing check)
* Proofread spelling and grammar
* Make a chapter longer

The tab opens on the tool with something to do. After a change is saved as a new version, the tab shows only that
news (so it is in view on a phone, wherever the button was): read the changed chapter and approve the version here,
with the same confirmation as the Manuscript Editor, or keep fixing first. The page then shows the new version.
"""

from __future__ import annotations

import streamlit as st

from kdp_autopilot.db.models import ManuscriptVersion
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.services import lengthen as ln
from kdp_autopilot.services import manuscripts as ms
from kdp_autopilot.services import writing
from kdp_autopilot.services.bootstrap import AppContext
from kdp_autopilot.ui import fix_state, theme
from kdp_autopilot.ui.lengthen_panel import render_lengthen
from kdp_autopilot.ui.proofread_panel import render_proofread
from kdp_autopilot.ui.writing_panel import render_writing_check

TOOLS = ("sources", "proofread", "lengthen")
LABELS = {"sources": "Fix sentences that need a source", "proofread": "Proofread spelling and grammar",
          "lengthen": "Make a chapter longer"}
TOOL_KEY = fix_state.TOOL_KEY


def render_fix_tab(ctx: AppContext, project_id: str, version_id: int) -> None:
    if toast := st.session_state.pop(fix_state.TOAST_KEY, None):
        st.toast(toast, icon=":material/check_circle:")
    if _saved_box(ctx):
        return
    with session_scope(ctx.session_factory) as session:
        flagged = writing.total_flags(session, project_id, version_id=version_id)
        short = sum(1 for c in ln.chapters(session, version_id) if c.short)
    counts = {"sources": f" ({flagged})" if flagged else "", "lengthen": f" ({short} short)" if short else ""}
    if TOOL_KEY not in st.session_state:  # set once, so the choice never jumps by itself
        last = st.session_state.pop(fix_state.LAST_TOOL_KEY, None)
        st.session_state[TOOL_KEY] = last if last in TOOLS else (
            "sources" if flagged else ("lengthen" if short else "proofread"))
    tool = st.radio("What do you want to do?", TOOLS, horizontal=True, key=TOOL_KEY,
                    format_func=lambda t: LABELS[t] + counts.get(t, ""))
    if tool == "sources":
        st.caption("Sentences that state a fact needing a source, or still carry a [SOURCE NEEDED] marker. Each fix "
                   "becomes a proposed correction you accept in Corrections. The AI never verifies a claim: sourced "
                   "facts still need your verdict in Claims to verify.")
        render_writing_check(ctx, project_id, version_id=version_id, prefix=f"qc_wc_{version_id}")
    elif tool == "proofread":
        render_proofread(ctx, version_id, prefix=f"qc_pf_{version_id}")
    else:
        render_lengthen(ctx, version_id, prefix=f"qc_ln_{version_id}")


def _close() -> None:
    st.session_state.pop(fix_state.SAVED_KEY, None)
    st.rerun()


def _saved_box(ctx: AppContext) -> bool:
    """Show the version a tool just saved. True while it waits for approval: the tools stay hidden until then."""
    saved = st.session_state.get(fix_state.SAVED_KEY)
    if not saved:
        return False
    with session_scope(ctx.session_factory) as session:
        version = session.get(ManuscriptVersion, saved["version_id"])
        if version is None:
            st.session_state.pop(fix_state.SAVED_KEY, None)
            return False
        newest = ms.latest_version(session, version.manuscript_id)
        is_newest = newest is not None and newest.id == version.id
        locked = version.locked_at is not None
        chapter = next(((entry["title"], rev.content) for entry, rev in ms.version_chapters(session, version)
                        if entry["chapter_id"] == saved.get("chapter_id") and rev is not None), None)
    no = saved["version_no"]
    with st.container(border=True):
        if locked:
            st.success(f"Version {no} is approved.")
            st.caption("Next: run the quality checks on it in the Report tab (new text can bring new quotations to "
                       "decide), then approve publishing in the Publishing Manager.")
            if st.button("Done", key="qc_fix_saved_done"):
                _close()
            return False
        st.success(f"Saved as version {no}: {theme.md(saved['what'])} The approved version before it is unchanged.")
        if chapter:
            with st.expander(f"Read '{chapter[0]}' in version {no}", icon=":material/menu_book:"):
                st.markdown(theme.no_images(chapter[1]))
        if not is_newest:
            st.info("A newer version exists. Approve the newest one in the Manuscript Editor.")
            if st.button("Keep fixing", key=f"qc_fix_more_{version.id}"):
                _close()
            return True
        st.caption(f"The page now shows version {no}. Approve it when you are happy with it (here or in the "
                   "Manuscript Editor), or keep fixing: each change saves another version for you to approve.")
        sure = st.checkbox(f"I have read version {no} and approve its content", key=f"qc_fix_ok_{version.id}")
        first, second = st.columns(2)
        if first.button(f"Approve version {no}", type="primary", disabled=not sure, key=f"qc_fix_lock_{version.id}"):
            try:
                with session_scope(ctx.session_factory) as session:
                    ms.lock_version(session, version.id)
            except ms.ManuscriptError as exc:
                st.error(str(exc))
            else:
                st.rerun()
        if second.button("Keep fixing first", key=f"qc_fix_more_{version.id}"):
            _close()
    return True
