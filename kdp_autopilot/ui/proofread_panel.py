"""Proofread spelling and grammar (v0.19.3, rebuilt in v0.20), with OpenRouter or Claude (copy and paste).

The fixes are shown first, each with a tick box and the change it makes. "Apply the ticked fixes and save a new
version" applies them at once (the approved version never changes); "Send to Corrections" leaves them to decide
there. Fixes that cannot be placed safely are listed with the reason, never applied.
"""

from __future__ import annotations

import streamlit as st

from kdp_autopilot.db.session import session_scope
from kdp_autopilot.services import openrouter as orr
from kdp_autopilot.services import proofread as pr
from kdp_autopilot.services.bootstrap import AppContext
from kdp_autopilot.ui import fix_state
from kdp_autopilot.ui import openrouter_panel as orp
from kdp_autopilot.ui import theme
from kdp_autopilot.ui.drafts import draft_text_area, forget

COPY = ("Copy this prompt (the copy button is at its top right), paste it into Claude, then paste Claude's whole "
        "answer below.")


def chapter_label(chapter: pr.Chapter) -> str:
    """How a chapter is listed: "Welcome (4 findings)", "Shapes (1 finding)" or "Lines (nothing found…)"."""
    if chapter.hints:
        return f"{chapter.title} ({theme.plural(len(chapter.hints), 'finding')})"
    return f"{chapter.title} (nothing found by the rule checks)"


def render_proofread(ctx: AppContext, version_id: int, *, prefix: str = "pf") -> None:
    st.markdown("**Proofread spelling and grammar**")
    st.caption("One chapter at a time. You see every fix before anything changes. Facts, sources and claims are "
               "not changed, UK spelling stays UK, and letter names and letter rows in alphabet books are left as "
               "they are.")
    fix_state.messages(prefix)
    with session_scope(ctx.session_factory) as session:
        found = pr.chapters(session, version_id)
    if not found:
        st.info("This version has no chapter text to proofread.")
        return
    by_id = {c.chapter_id: c for c in found}
    order = sorted(by_id, key=lambda cid: (not by_id[cid].hints, list(by_id).index(cid)))
    chapter_id = st.selectbox(
        "Chapter to proofread", order, key=f"{prefix}_chapter",
        format_func=lambda cid: chapter_label(by_id[cid]))
    chosen = by_id[chapter_id]
    draft_key = f"{prefix}_draft_{chapter_id}"
    if st.session_state.get(draft_key):
        _preview(ctx, pr.ProofDraft.from_dict(st.session_state[draft_key]), draft_key, prefix)
        return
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
        outcome = orp.render_run(ctx, orr.Task.EDITING, request, key=f"{prefix}_or_{chapter_id}",
                                 label="Proofread this chapter with OpenRouter")
        if outcome is not None:
            _make_draft(ctx, version_id, chapter_id, outcome.result.text, f"OpenRouter ({outcome.result.model})",
                        draft_key)
    else:
        st.info("Turn OpenRouter on in Settings > AI models to do this with one button, or use Claude below.",
                icon=":material/smart_toy:")
    with st.expander("Or use Claude (copy and paste)", icon=":material/content_copy:", expanded=not orp.is_ready(ctx)):
        st.caption(COPY)
        st.code(request.system + "\n\n" + request.prompt, language=None, wrap_lines=True, height=200)
        box, scope = f"{prefix}_answer_{chapter_id}", f"proofread:{version_id}:{chapter_id}"
        answer = draft_text_area(ctx, "Paste Claude's proofreading answer here", key=box, scope=scope, height=140)
        if st.button("Use Claude's answer", key=f"{prefix}_use_{chapter_id}"):
            _make_draft(ctx, version_id, chapter_id, answer, "Claude", draft_key, pasted=(box, scope))


def _make_draft(ctx: AppContext, version_id: int, chapter_id: int, answer: str, tool: str, draft_key: str,
                *, pasted: tuple[str, str] | None = None) -> None:
    try:
        with session_scope(ctx.session_factory) as session:
            made = pr.draft(session, version_id, chapter_id, answer, tool=tool)
    except pr.ProofreadError as exc:
        st.error(f"Nothing was found to fix. {exc}")
        return
    st.session_state[draft_key] = made.to_dict()
    if pasted is not None:
        forget(ctx, *pasted)  # the answer was used, so its kept text is not needed any more
    st.rerun()


def _preview(ctx: AppContext, draft: pr.ProofDraft, draft_key: str, prefix: str) -> None:
    if draft.fixes:
        st.success(f"**{theme.plural(len(draft.fixes), 'fix', 'fixes')} for '{theme.md(draft.title)}'** from {theme.md(draft.tool)}. "
                   "Nothing is changed yet: untick any you do not want, then apply them.")
    else:
        st.info(f"No fixes to make in '{theme.md(draft.title)}'" + (": none of the answer's fixes could be used "
                                                                     "(see why below)." if draft.skipped else "."))
    for note in draft.skipped:
        st.caption(":material/info: " + theme.md(note))
    keep = []
    for i, fix in enumerate(draft.fixes):
        with st.container(border=True):
            ticked = st.checkbox(f"Fix {i + 1}" + (f": {fix.why}" if fix.why else ""), value=True,
                                 key=f"{draft_key}_keep_{i}")
            st.markdown(f"~~{theme.md(fix.original)}~~  \n→ **{theme.md(fix.replacement)}**")
        keep.append(ticked)
    if draft.fixes:
        first, second = st.columns(2)
        if first.button("Apply the ticked fixes and save a new version", type="primary", key=f"{draft_key}_apply",
                        disabled=not any(keep)):
            _save(ctx, draft, keep, draft_key, prefix, apply=True)
        if second.button("Send to Corrections instead", key=f"{draft_key}_propose", disabled=not any(keep)):
            _save(ctx, draft, keep, draft_key, prefix, apply=False)
    if st.button("Discard and start again", key=f"{draft_key}_discard"):
        fix_state.forget(draft_key)
        st.rerun()


def _save(ctx: AppContext, draft: pr.ProofDraft, keep: list[bool], draft_key: str, prefix: str, *,
          apply: bool) -> None:
    try:
        with session_scope(ctx.session_factory) as session:
            saved = pr.save(session, draft, keep, apply=apply)
    except pr.ProofreadError as exc:
        st.error(f"Nothing was saved. {exc}")
        return
    fix_state.forget(draft_key)
    st.session_state.pop(f"{prefix}_answer_{draft.chapter_id}", None)  # so the same answer is not used twice
    count = len(saved.corrections)
    if apply:
        fix_state.remember_saved(saved.version_id, saved.version_no,
                                 f"{theme.plural(count, 'proofreading fix', 'proofreading fixes')} in '{draft.title}'.", chapter_id=draft.chapter_id)
    else:
        fix_state.leave_messages(prefix, ("success", f"'{draft.title}': {theme.plural(count, 'correction')} proposed. Accept or "
                                                     "reject each in the Corrections tab."))
    st.rerun()
