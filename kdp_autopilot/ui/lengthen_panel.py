"""Make a short chapter longer (v0.19.5), with OpenRouter or Claude (copy and paste). The longer chapter becomes a
proposed correction the owner accepts or rejects in the Corrections tab."""

from __future__ import annotations

import streamlit as st

from kdp_autopilot.db.session import session_scope
from kdp_autopilot.services import lengthen as ln
from kdp_autopilot.services import openrouter as orr
from kdp_autopilot.services.bootstrap import AppContext
from kdp_autopilot.ui import openrouter_panel as orp


def render_lengthen(ctx: AppContext, version_id: int, *, prefix: str = "ln") -> None:
    st.markdown("**Make a short chapter longer**")
    st.caption("OpenRouter or Claude adds new pages to one chapter, keeping every paragraph already in it word for "
               "word. The longer chapter becomes a proposed correction: read it in the Corrections tab and accept "
               "or reject it. Accepting makes a new version, which you check and approve again. Do this before "
               "proofreading that chapter, or apply its other corrections first.")
    for kind, text in st.session_state.pop(f"{prefix}_msgs", []):
        getattr(st, kind)(text)
    with session_scope(ctx.session_factory) as session:
        found = ln.chapters(session, version_id)
    shorter = [c for c in found if c.words < c.target]
    if not shorter:
        st.success("No chapter is shorter than the others.")
        return
    by_id = {c.chapter_id: c for c in shorter}
    order = sorted(by_id, key=lambda cid: by_id[cid].words / by_id[cid].target)
    chapter_id = st.selectbox(
        "Chapter to make longer", order, key=f"{prefix}_chapter",
        format_func=lambda cid: f"{by_id[cid].title} ({by_id[cid].words:,} words, aim {by_id[cid].target:,})"
        + (" · much shorter than the others" if by_id[cid].short else ""))
    try:
        with session_scope(ctx.session_factory) as session:
            request = ln.request_for(session, version_id, chapter_id)
    except ln.LengthenError as exc:
        st.info(str(exc))
        return
    title = by_id[chapter_id].title
    if orp.is_ready(ctx):
        with st.expander("Make it longer with OpenRouter", icon=":material/smart_toy:", expanded=True):
            outcome = orp.render_run(ctx, orr.Task.WRITING, request, key=f"{prefix}_or_{chapter_id}",
                                     label="Make this chapter longer with OpenRouter")
            if outcome is not None:
                _apply(ctx, version_id, chapter_id, title, outcome.result.text, prefix,
                       tool=f"OpenRouter ({outcome.result.model})")
    else:
        st.caption("Turn OpenRouter on in Settings > AI models to do this with one button, or use Claude below.")
    with st.expander("Or make it longer with Claude (copy and paste)", icon=":material/content_copy:"):
        st.caption("Copy this prompt (the copy button is at its top right), paste it into Claude, then paste "
                   "Claude's whole answer below.")
        st.code(request.system + "\n\n" + request.prompt, language=None, wrap_lines=True, height=200)
        box = f"{prefix}_answer_{chapter_id}"
        answer = st.text_area("Paste Claude's longer chapter here", key=box, height=160)
        if st.button("Propose Claude's longer chapter", key=f"{prefix}_apply_{chapter_id}"):
            _apply(ctx, version_id, chapter_id, title, answer, prefix)


def _apply(ctx: AppContext, version_id: int, chapter_id: int, title: str, answer: str, prefix: str, *,
           tool: str = "Claude") -> None:
    try:
        with session_scope(ctx.session_factory) as session:
            done = ln.apply(session, version_id, chapter_id, answer, tool=tool)
    except ln.LengthenError as exc:
        st.error(f"Nothing was proposed. {exc}")
        return
    st.session_state[f"{prefix}_msgs"] = [
        ("success", f"'{title}': a longer chapter ({done.words_before:,} → {done.words_after:,} words) is proposed as "
                    "correction #{0}. Read it in the Corrections tab, then accept it and apply it as a new "
                    "version.".replace("{0}", str(done.correction_id)))]
    st.session_state.pop(f"{prefix}_answer_{chapter_id}", None)
    st.rerun()
