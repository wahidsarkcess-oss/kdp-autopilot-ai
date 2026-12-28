"""The writing check on screen (v0.17.0): right after Claude's chapters are pasted, show what Quality Control would
block, give a ready-made fix prompt for Claude, and put Claude's fixes in.

Used by Create a book (draft text: fixes become a new revision) and by Quality Control (approved text: fixes become
proposed corrections the owner accepts or rejects).
"""

from __future__ import annotations

import streamlit as st

from kdp_autopilot.ai.base import GenerationRequest
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.services import manuscripts as ms
from kdp_autopilot.services import openrouter as orr
from kdp_autopilot.services import writing
from kdp_autopilot.services.bootstrap import AppContext
from kdp_autopilot.ui import openrouter_panel as orp
from kdp_autopilot.ui import theme
from kdp_autopilot.ui.drafts import draft_text_area, forget

FIX_SYSTEM = ("You fix flagged sentences in a book chapter. Follow the instructions exactly and answer only in the "
              "format they ask for. Never invent a source, citation, study, author, date or figure.")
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
    st.warning(f"**Writing check: {theme.plural(total, 'sentence')} in {theme.plural(len(flagged), 'chapter')} "
               f"{'needs' if total == 1 else 'need'} fixing.** Quality Control "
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
    if orp.is_ready(ctx):
        with st.expander("Or let OpenRouter write the fixes", icon=":material/smart_toy:"):
            outcome = orp.render_run(ctx, orr.Task.EDITING,
                                     GenerationRequest("writing_check_fix", FIX_SYSTEM, request.prompt),
                                     key=f"{prefix}_or_{chapter_id}", label="Ask OpenRouter for the fixes")
            if outcome is not None:
                _apply(ctx, project_id, chapter_id, chosen.title, request.sentences, outcome.result.text,
                       version_id, prefix, tool=f"OpenRouter ({outcome.result.model})")
    st.caption(COPY_FIX)
    st.code(request.prompt, language=None, wrap_lines=True, height=200)
    box = f"{prefix}_answer_{chapter_id}"
    answer = draft_text_area(ctx, "Paste Claude's fixes here", key=box, scope=f"writing-fix:{chapter_id}:{version_id}",
                             height=160, help="Claude answers with one line per sentence: 'FIX 1: …', 'FIX 2: …'.")
    label = "Put Claude's fixes in" if version_id is None else "Propose Claude's fixes as corrections"
    if st.button(label, type="primary", key=f"{prefix}_apply_{chapter_id}"):
        _apply(ctx, project_id, chapter_id, chosen.title, shown or request.sentences, answer, version_id, prefix)
    return total


def _apply(ctx: AppContext, project_id: str, chapter_id: int, title: str, sentences: tuple[str, ...], answer: str,
           version_id: int | None, prefix: str, *, tool: str = "Claude") -> None:
    try:
        with session_scope(ctx.session_factory) as session:
            result = writing.apply_fix_answer(session, project_id, chapter_id, sentences, answer,
                                              version_id=version_id, tool=tool)
    except (writing.WritingCheckError, ms.ManuscriptError) as exc:
        st.error(f"Nothing was changed. {exc}")
        return
    msgs = []
    if version_id is None:
        msgs.append(("success", f"'{title}': {theme.plural(result.changed, 'sentence')} fixed, {result.kept} kept as "
                                f"they are. {result.remaining} still flagged in this chapter."))
    else:
        msgs.append(("success", f"'{title}': {theme.plural(len(result.corrections), 'correction')} proposed. Accept or "
                                "reject each in the Corrections tab; the approved text does not change until "
                                "you accept them."))
    msgs += [("warning", p) for p in result.problems]
    st.session_state[f"{prefix}_msgs"] = msgs
    forget(ctx, f"{prefix}_answer_{chapter_id}", f"writing-fix:{chapter_id}:{version_id}")
    st.session_state.pop(f"{prefix}_sent_{chapter_id}", None)
    st.rerun()
