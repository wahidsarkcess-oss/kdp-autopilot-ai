"""The writing check on screen (v0.17.0): right after Claude's chapters are pasted, show what Quality Control would
block, give a ready-made fix prompt for Claude, and put Claude's fixes in.

Used by Create a book (draft text: fixes become a new revision) and by Quality Control (approved text: fixes become
proposed corrections the owner accepts or rejects).
"""

from __future__ import annotations

import streamlit as st

from kdp_autopilot.db.session import session_scope
from kdp_autopilot.services import manuscripts as ms
from kdp_autopilot.services import writing
from kdp_autopilot.services.bootstrap import AppContext
from kdp_autopilot.ui import theme

COPY_FIX = ("Copy this prompt (the copy button is at its top right), paste it into Claude, then paste Claude's whole "
            "answer below.")


def _messages(prefix: str) -> None:
    for kind, text in st.session_state.pop(f"{prefix}_msgs", []):
        getattr(st, kind)(text)


def render_writing_check(ctx: AppContext, project_id: str, *, version_id: int | None = None,
                         prefix: str = "wc") -> int:
    """Show the writing check for the book; return how many sentences are still flagged."""
    _messages(prefix)
    with session_scope(ctx.session_factory) as session:
        flagged = writing.chapter_flags(session, project_id, version_id=version_id)
    total = sum(len(c.flags) for c in flagged)
    if not flagged:
        st.success("Writing check: nothing flagged. No sentence needs a source you have not added.")
        return 0
    st.warning(f"**Writing check: {total} sentence(s) in {len(flagged)} chapter(s) need fixing.** Quality Control "
               "would block them: each states a fact that needs a source, or still has a [SOURCE NEEDED] marker. "
               "Ask Claude to fix them below, one chapter at a time.")
    by_id = {c.chapter_id: c for c in flagged}
    chapter_id = st.selectbox("Chapter to fix", list(by_id), key=f"{prefix}_chapter",
                              format_func=lambda cid: f"{by_id[cid].title} ({len(by_id[cid].flags)} flagged)")
    chosen = by_id[chapter_id]
    with st.expander(f"What is flagged in '{chosen.title}'", expanded=False):
        for n, flag in enumerate(chosen.flags, 1):
            st.markdown(f"**{n}.** {theme.md(flag.sentence)}  \n"
                        f":orange[{theme.md(flag.reason)}] {theme.md(flag.fix)}")
    sent_key = f"{prefix}_sent_{chapter_id}"
    shown = st.session_state.get(sent_key)  # the sentences of the prompt the owner copied (the run before)
    with session_scope(ctx.session_factory) as session:
        request = writing.fix_request(session, project_id, chapter_id, version_id=version_id)
    st.session_state[sent_key] = request.sentences
    st.caption(COPY_FIX)
    st.code(request.prompt, language=None, wrap_lines=True, height=200)
    box = f"{prefix}_answer_{chapter_id}"
    answer = st.text_area("Paste Claude's fixes here", key=box, height=160,
                          help="Claude answers with one line per sentence: 'FIX 1: …', 'FIX 2: …'.")
    label = "Put Claude's fixes in" if version_id is None else "Propose Claude's fixes as corrections"
    if st.button(label, type="primary", key=f"{prefix}_apply_{chapter_id}"):
        try:
            with session_scope(ctx.session_factory) as session:
                result = writing.apply_fix_answer(session, project_id, chapter_id, shown or request.sentences,
                                                  answer, version_id=version_id)
        except (writing.WritingCheckError, ms.ManuscriptError) as exc:
            st.error(f"Nothing was changed. {exc}")
            return total
        msgs = []
        if version_id is None:
            msgs.append(("success", f"'{chosen.title}': {result.changed} sentence(s) fixed, {result.kept} kept as "
                                    f"they are. {result.remaining} still flagged in this chapter."))
        else:
            msgs.append(("success", f"'{chosen.title}': {len(result.corrections)} correction(s) proposed. Accept or "
                                    "reject each in the Corrections tab; the approved text does not change until "
                                    "you accept them."))
        msgs += [("warning", p) for p in result.problems]
        st.session_state[f"{prefix}_msgs"] = msgs
        st.session_state.pop(box, None)
        st.session_state.pop(sent_key, None)
        st.rerun()
    return total
