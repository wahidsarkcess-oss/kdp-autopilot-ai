"""Make a chapter longer (v0.19.5, rebuilt in v0.20).

Choose a chapter and a length, optionally say what to add, press one button (OpenRouter) or paste Claude's answer.
The new parts are shown first, each with a tick box and an edit box, and the whole chapter can be read with them.
"Add them and save a new version" applies them at once (the approved version never changes); "Send to Corrections"
leaves them to decide there. The chapter's own text is never taken from the answer, so nothing in it can change.
"""

from __future__ import annotations

import streamlit as st

from kdp_autopilot.db.session import session_scope
from kdp_autopilot.factory import additions as ad
from kdp_autopilot.services import lengthen as ln
from kdp_autopilot.services import openrouter as orr
from kdp_autopilot.services.bootstrap import AppContext
from kdp_autopilot.ui import fix_state
from kdp_autopilot.ui import openrouter_panel as orp
from kdp_autopilot.ui import theme
from kdp_autopilot.ui.drafts import draft_text_area, forget

COPY = ("Copy this prompt (the copy button is at its top right), paste it into Claude, then paste Claude's whole "
        "answer below.")


def _label(c: ln.ChapterLength) -> str:
    note = " · much shorter than the others" if c.short else (" · shorter than the others" if c.words < c.aim
                                                               else "")
    return f"{c.title} ({c.words:,} words{note})"


def render_lengthen(ctx: AppContext, version_id: int, *, prefix: str = "ln") -> None:
    st.markdown("**Make a chapter longer**")
    st.caption("New pages are written for the chapter and shown to you first. Your existing text is kept exactly "
               "as it is: only the new parts are added, where they fit.")
    fix_state.messages(prefix)
    with session_scope(ctx.session_factory) as session:
        found = ln.chapters(session, version_id)
    if not found:
        st.info("This version has no chapter text yet.")
        return
    by_id = {c.chapter_id: c for c in found}
    order = sorted(by_id, key=lambda cid: by_id[cid].words / max(by_id[cid].aim, 1))
    chapter_id = st.selectbox("Chapter", order, key=f"{prefix}_chapter", format_func=lambda cid: _label(by_id[cid]))
    chosen = by_id[chapter_id]
    draft_key = f"{prefix}_draft_{chapter_id}"
    if st.session_state.get(draft_key):
        _preview(ctx, ln.Draft.from_dict(st.session_state[draft_key]), chosen.text, draft_key, prefix)
        return
    if chosen.words + 50 > ln.MAX_TARGET:
        st.info(f"'{chosen.title}' already has {chosen.words:,} words, the most this tool works with.")
        return
    target = st.number_input("Aim for about this many words in the chapter", min_value=chosen.words + 50,
                             max_value=ln.MAX_TARGET, value=min(max(chosen.default_target, chosen.words + 50),
                                                                ln.MAX_TARGET),
                             step=50, key=f"{prefix}_target_{chapter_id}",
                             help=f"It has {chosen.words:,} words now; most chapters of this book have about "
                                  f"{round(chosen.median):,}.")
    wish = st.text_input("What should the new pages add? (optional)", max_chars=ln.MAX_GUIDANCE,
                         key=f"{prefix}_wish_{chapter_id}",
                         placeholder="For example: more three-letter words to copy, and a page to write your name")
    try:
        with session_scope(ctx.session_factory) as session:
            request = ln.request_for(session, version_id, chapter_id, target=int(target), guidance=wish)
    except ln.LengthenError as exc:
        st.info(str(exc))
        return
    if orp.is_ready(ctx):
        outcome = orp.render_run(ctx, orr.Task.WRITING, request, key=f"{prefix}_or_{chapter_id}",
                                 label="Write the new pages with OpenRouter")
        if outcome is not None:
            _make_draft(ctx, version_id, chapter_id, outcome.result.text, f"OpenRouter ({outcome.result.model})",
                        draft_key)
    else:
        st.info("Turn OpenRouter on in Settings > AI models to do this with one button, or use Claude below.",
                icon=":material/smart_toy:")
    with st.expander("Or use Claude (copy and paste)", icon=":material/content_copy:", expanded=not orp.is_ready(ctx)):
        st.caption(COPY)
        st.code(request.system + "\n\n" + request.prompt, language=None, wrap_lines=True, height=200)
        box, scope = f"{prefix}_answer_{chapter_id}", f"lengthen:{version_id}:{chapter_id}"
        answer = draft_text_area(ctx, "Paste Claude's answer here", key=box, scope=scope, height=160)
        if st.button("Use Claude's answer", key=f"{prefix}_use_{chapter_id}"):
            _make_draft(ctx, version_id, chapter_id, answer, "Claude", draft_key, pasted=(box, scope))


def _make_draft(ctx: AppContext, version_id: int, chapter_id: int, answer: str, tool: str, draft_key: str,
                *, pasted: tuple[str, str] | None = None) -> None:
    try:
        with session_scope(ctx.session_factory) as session:
            made = ln.draft(session, version_id, chapter_id, answer, tool=tool)
    except ln.LengthenError as exc:
        st.error(f"Nothing to add. {exc}")
        return
    st.session_state[draft_key] = made.to_dict()
    if pasted is not None:
        forget(ctx, *pasted)  # the answer was used, so its kept text is not needed any more
    st.rerun()


def _preview(ctx: AppContext, draft: ln.Draft, original: str, draft_key: str, prefix: str) -> None:
    st.success(f"**{theme.plural(len(draft.parts), 'new part')} for '{theme.md(draft.title)}'** from {theme.md(draft.tool)}: about "
               f"{draft.words_added:,} new words ({draft.words_before:,} → about "
               f"{draft.words_before + draft.words_added:,}). Nothing is saved yet: untick or edit any part, then "
               "add them.")
    for note in draft.notes:
        st.caption(":material/info: " + theme.md(note))
    texts: list[str | None] = []
    for i, part in enumerate(draft.parts):
        edit_key = f"{draft_key}_edit_{i}"
        with st.container(border=True):
            keep = st.checkbox(f"Add part {i + 1} ({part.words:,} words), after “{part.anchor}”", value=True,
                               key=f"{draft_key}_keep_{i}")
            text = st.session_state.get(edit_key, part.text)
            st.markdown(theme.no_images(text))
            with st.expander("Edit this part", icon=":material/edit:"):
                st.text_area("Text of this part", value=part.text, key=edit_key, height=180)
        texts.append(text if keep else None)
    kept = [ad.Part(p.after, t) for p, t in zip(draft.parts, texts, strict=True) if t and t.strip()]
    with st.expander("Read the whole chapter with the new parts", icon=":material/menu_book:"):
        st.markdown(theme.no_images(ad.insert_parts(original, kept) if kept else original))
    first, second = st.columns(2)
    if first.button("Add them and save a new version", type="primary", key=f"{draft_key}_apply",
                    disabled=not kept):
        _save(ctx, draft, texts, draft_key, prefix, apply=True)
    if second.button("Send to Corrections instead", key=f"{draft_key}_propose", disabled=not kept):
        _save(ctx, draft, texts, draft_key, prefix, apply=False)
    if st.button("Discard and start again", key=f"{draft_key}_discard"):
        fix_state.forget(draft_key)
        st.rerun()


def _save(ctx: AppContext, draft: ln.Draft, texts: list[str | None], draft_key: str, prefix: str, *,
          apply: bool) -> None:
    try:
        with session_scope(ctx.session_factory) as session:
            saved = ln.save(session, draft, texts, apply=apply)
    except ln.LengthenError as exc:
        st.error(f"Nothing was saved. {exc}")
        return
    fix_state.forget(draft_key)
    st.session_state.pop(f"{prefix}_answer_{draft.chapter_id}", None)  # so the same answer is not used twice
    if apply:
        fix_state.remember_saved(saved.version_id, saved.version_no,
                                 f"'{draft.title}' now has {saved.words_after:,} words (it had "
                                 f"{saved.words_before:,}).", chapter_id=draft.chapter_id)
    else:
        fix_state.leave_messages(prefix, ("success", f"'{draft.title}': the new parts wait in the Corrections tab as "
                                                     f"{theme.plural(len(saved.corrections), 'proposed correction')}. Accept them "
                                                     "there, then apply them as a new version."))
    st.rerun()
