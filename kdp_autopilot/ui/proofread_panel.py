"""Proofread grammar and spelling in an approved version (v0.19.3), with Claude (copy and paste) or OpenRouter.
Every fix becomes a proposed correction the owner accepts or rejects in the Corrections tab."""

from __future__ import annotations

import streamlit as st

from kdp_autopilot.db.session import session_scope
from kdp_autopilot.services import openrouter as orr
from kdp_autopilot.services import proofread as pr
from kdp_autopilot.services.bootstrap import AppContext
from kdp_autopilot.ui import openrouter_panel as orp
from kdp_autopilot.ui import theme

COPY = ("Copy this prompt (the copy button is at its top right), paste it into Claude, then paste Claude's whole "
        "answer below.")


def render_proofread(ctx: AppContext, version_id: int, *, prefix: str = "pf") -> None:
    st.markdown("**Proofread grammar and spelling**")
    st.caption("Claude or OpenRouter proofreads one chapter at a time. Each fix becomes a proposed correction: "
               "accept or reject it in the Corrections tab; the approved text changes only when you accept. Facts, "
               "sources and claims are not changed. Letter names and letter rows in alphabet books are left as "
               "they are.")
    for kind, text in st.session_state.pop(f"{prefix}_msgs", []):
        getattr(st, kind)(text)
    with session_scope(ctx.session_factory) as session:
        found = pr.chapters(session, version_id)
    if not found:
        st.info("This version has no chapter text to proofread.")
        return
    by_id = {c.chapter_id: c for c in found}
    order = sorted(by_id, key=lambda cid: (not by_id[cid].hints, list(by_id).index(cid)))
    chapter_id = st.selectbox(
        "Chapter to proofread", order, key=f"{prefix}_chapter",
        format_func=lambda cid: f"{by_id[cid].title} ({len(by_id[cid].hints)} finding(s))" if by_id[cid].hints
        else f"{by_id[cid].title} (nothing found by the rule checks)")
    chosen = by_id[chapter_id]
    if chosen.hints:
        with st.expander(f"What the rule checks found in '{chosen.title}'"):
            for hint in chosen.hints:
                st.markdown(f"- {theme.md(hint)}")
    try:
        request = pr.request_for(chosen)
    except pr.ProofreadError as exc:
        st.warning(str(exc))
        return
    if orp.is_ready(ctx):
        with st.expander("Proofread it with OpenRouter", icon=":material/smart_toy:"):
            outcome = orp.render_run(ctx, orr.Task.EDITING, request, key=f"{prefix}_or_{chapter_id}",
                                     label="Proofread this chapter with OpenRouter")
            if outcome is not None:
                _apply(ctx, version_id, chapter_id, chosen.title, outcome.result.text, prefix,
                       tool=f"OpenRouter ({outcome.result.model})")
    st.caption(COPY)
    st.code(request.system + "\n\n" + request.prompt, language=None, wrap_lines=True, height=200)
    box = f"{prefix}_answer_{chapter_id}"
    answer = st.text_area("Paste Claude's proofreading answer here", key=box, height=140)
    if st.button("Propose Claude's fixes as corrections", type="primary", key=f"{prefix}_apply_{chapter_id}"):
        _apply(ctx, version_id, chapter_id, chosen.title, answer, prefix)


def _apply(ctx: AppContext, version_id: int, chapter_id: int, title: str, answer: str, prefix: str, *,
           tool: str = "Claude") -> None:
    try:
        with session_scope(ctx.session_factory) as session:
            result = pr.apply(session, version_id, chapter_id, answer, tool=tool)
    except pr.ProofreadError as exc:
        st.error(f"Nothing was proposed. {exc}")
        return
    if result.proposed:
        msgs = [("success", f"'{title}': {len(result.proposed)} correction(s) proposed. Accept or reject each in "
                            "the Corrections tab.")]
    else:
        msgs = [("info", f"'{title}': no corrections proposed; nothing needed fixing.")]
    msgs += [("warning", s) for s in result.skipped]
    st.session_state[f"{prefix}_msgs"] = msgs
    st.session_state.pop(f"{prefix}_answer_{chapter_id}", None)
    st.rerun()
