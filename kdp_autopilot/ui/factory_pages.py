"""Phase 3 pages: Book Factory and Manuscript Editor.

UI only. Every control calls a service in ``kdp_autopilot.services``.
"""

from __future__ import annotations

import json

import streamlit as st
from pydantic import ValidationError

from kdp_autopilot.ai import cost
from kdp_autopilot.ai.base import PROVIDER_LABELS, ProviderKind
from kdp_autopilot.ai.ollama import OllamaOptions, validate_base_url
from kdp_autopilot.ai.registry import build_provider
from kdp_autopilot.ai.base import ProviderUnavailable
from kdp_autopilot.db.models import BookIdea, GenerationRecord
from kdp_autopilot.quality.checks import revision_tool
from sqlalchemy import select
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import (
    plain_status,
    BOOK_TYPE_LABELS,
    STAGE_LABELS,
    CheckStatus,
    GenerationStage,
    GenerationStatus,
    Recommendation,
    RevisionSource,
)
from kdp_autopilot.factory.parsing import describe_validation_error
from kdp_autopilot.factory.schemas import Outline, ReaderProfile
from kdp_autopilot.services import ai_settings, book_factory as bf, manuscripts as ms
from kdp_autopilot.services import openrouter as orr
from kdp_autopilot.ui import openrouter_panel as orp
from kdp_autopilot.services.bootstrap import AppContext
from kdp_autopilot.ui.pages import STATUS_BADGE
from kdp_autopilot.ui.research_pages import _flash, _show_flash
from kdp_autopilot.ui import open_items, theme
from kdp_autopilot.ui.drafts import draft_text_area, forget

def factory_note(online: bool) -> str:
    return ("Manual Claude mode: copy each prompt into Claude yourself and paste the answer back. No API key, no "
            "cost. " + ("" if online else "Ollama runs models on your own computer. ")
            + "Paid AI services are off and the spend cap is $0.")


ORIGINALITY_NOTE = (
    "Answers are checked for competitor titles, competitor author names, style imitation, placeholders and "
    "AI remarks before they are used. The full originality and quality review runs on saved versions in the Originality Guard and Quality Control."
)
STATUS_TEXT = {
    GenerationStatus.AWAITING_RESPONSE: ":blue-badge[WAITING FOR ANSWER]",
    GenerationStatus.COMPLETED: ":green-badge[DONE]",
    GenerationStatus.FAILED: ":red-badge[REFUSED / FAILED]",
    GenerationStatus.CANCELLED: ":gray-badge[CANCELLED]",
}


# --- shared helpers -------------------------------------------------------------------

def _project_picker(ctx: AppContext, key: str, *, needs_chapters: bool = False) -> str | None:
    with session_scope(ctx.session_factory) as session:
        projects = bf.list_projects(session)
        options = [(p.id, f"{p.working_title} · {plain_status(p.status)}") for p in projects
                   if not needs_chapters or (p.manuscript and p.manuscript.chapters)]
    if not options:
        return None
    names = dict(options)
    open_items.take_next(key, names)  # a button on another page chose this book
    return st.selectbox("Book project", [pid for pid, _ in options], key=key, format_func=lambda pid: names[pid])


def _provider(ctx: AppContext, kind: ProviderKind):
    with session_scope(ctx.session_factory) as session:
        options = ai_settings.load_ollama_options(session)
    return build_provider(kind, ctx.settings, options)


def _lines(text: str) -> list[str]:
    return [line.strip(" -•\t") for line in (text or "").splitlines() if line.strip(" -•\t")]


def _run_stage(ctx: AppContext, project_id: str, stage: GenerationStage, kind: ProviderKind, *,
               chapter_id: int | None = None, acknowledge_locked: bool = False) -> None:
    try:
        provider = _provider(ctx, kind)
    except ProviderUnavailable as exc:
        st.error(str(exc))
        return
    try:
        with st.spinner("Waiting for Ollama…" if kind == ProviderKind.OLLAMA else "Preparing the prompt…"):
            rid = bf.generate(ctx.session_factory, ctx.settings, project_id, stage, provider,
                              chapter_id=chapter_id, acknowledge_locked=acknowledge_locked)
    except (bf.FactoryError, ms.ManuscriptError) as exc:
        st.error(str(exc))
        return
    with session_scope(ctx.session_factory) as session:
        record = session.get(GenerationRecord, rid)
        status, error = record.status, record.error
    if status == GenerationStatus.AWAITING_RESPONSE:
        _flash(f"Prompt ready for {STAGE_LABELS[stage].lower()}. Copy it into Claude, then paste the answer below.")
    elif status == GenerationStatus.COMPLETED:
        _flash(f"{STAGE_LABELS[stage]}: answer accepted.")
    else:
        st.session_state["factory_error"] = f"{STAGE_LABELS[stage]}: {error}"
        st.rerun()


def _stage_button(ctx, project, stage: GenerationStage, kind: ProviderKind, label: str, *,
                  chapter_id: int | None = None, key: str, acknowledge_locked: bool = False) -> None:
    with session_scope(ctx.session_factory) as session:
        blocker = bf.stage_blocker(session, bf.get_project(session, project), stage, chapter_id)
    if blocker:
        st.caption(blocker)
    if kind == ProviderKind.OPENROUTER and not blocker:
        _openrouter_button(ctx, project, stage, label, chapter_id=chapter_id, key=key,
                           acknowledge_locked=acknowledge_locked)
        return
    if st.button(label, key=key, disabled=bool(blocker), icon=":material/auto_awesome:"):
        _run_stage(ctx, project, stage, kind, chapter_id=chapter_id, acknowledge_locked=acknowledge_locked)


def _openrouter_button(ctx, project_id: str, stage: GenerationStage, label: str, *, chapter_id: int | None,
                       key: str, acknowledge_locked: bool) -> None:
    """One stage with OpenRouter: the model and price are shown first; a paid request needs its own tick."""
    task = bf.openrouter_task(stage)
    try:
        with session_scope(ctx.session_factory) as session:
            planned = orr.plan(session, ctx.settings, task,
                               bf.stage_request(session, project_id, stage, chapter_id))
    except (bf.FactoryError, ms.ManuscriptError, ValueError) as exc:
        st.caption(str(exc))
        return
    price = "free" if planned.free else (f"paid, up to ${orr.money(planned.estimated_usd)}"
                                         if planned.estimated_usd is not None else "price unknown")
    st.caption(f"{orr.TASK_LABELS[task]} model: {theme.md(planned.model)} ({price})")
    if not planned.allowed:
        st.warning(theme.no_images(planned.blocked or "OpenRouter cannot be used."), icon=":material/block:")
        return
    confirmed = False
    if planned.needs_confirmation:
        confirmed = st.checkbox(f"I confirm this one paid request (up to ${orr.money(planned.estimated_usd)})",
                                key=f"{key}_confirm")
    if not st.button(f"{label} with OpenRouter", key=key, icon=":material/smart_toy:",
                     disabled=planned.needs_confirmation and not confirmed):
        return
    try:
        with st.spinner(f"Waiting for {planned.model}…"):
            rid, warnings = bf.generate_openrouter(ctx.session_factory, ctx.settings, project_id, stage,
                                                   chapter_id=chapter_id, acknowledge_locked=acknowledge_locked,
                                                   confirmed=confirmed)
    except (bf.FactoryError, ms.ManuscriptError) as exc:
        st.error(theme.no_images(str(exc)))
        return
    with session_scope(ctx.session_factory) as session:
        record = session.get(GenerationRecord, rid)
        status, error = record.status, record.error
    note = (" " + " ".join(warnings)) if warnings else ""
    if status == GenerationStatus.COMPLETED:
        _flash(f"{STAGE_LABELS[stage]}: answer accepted.{note}")
    else:
        st.session_state["factory_error"] = f"{STAGE_LABELS[stage]}: {error}{note}"
        st.rerun()


# --- Book Factory ---------------------------------------------------------------------

def render_book_factory(ctx: AppContext) -> None:
    st.title("Book Factory")
    _show_flash()
    if message := st.session_state.pop("factory_error", None):
        st.error(message)
    st.caption(factory_note(ctx.settings.cloud_mode))
    books_tab, settings_tab = st.tabs(["Books", "AI provider settings"])
    with settings_tab:
        _provider_settings(ctx)
    with books_tab:
        _start_project(ctx)
        project_id = _project_picker(ctx, "factory_project")
        if project_id is None:
            st.info("Start a book project to begin, or use the Create a book page for a guided path.")
            return
        kinds = ([ProviderKind.MANUAL_CLAUDE] + ([] if ctx.settings.cloud_mode else [ProviderKind.OLLAMA])
                 + ([ProviderKind.OPENROUTER] if orp.is_ready(ctx) else []))
        kind = st.radio("AI provider", kinds, horizontal=True, format_func=lambda k: PROVIDER_LABELS[k],
                        key="factory_provider")
        if kind == ProviderKind.OPENROUTER:
            st.caption("Each button sends one request to OpenRouter when you press it. Free models are used unless "
                       "you allowed paid requests in Settings > AI models; a paid request needs its own tick.")
        st.caption(ORIGINALITY_NOTE)
        _project_header(ctx, project_id)
        _pending(ctx, project_id)
        _concepts(ctx, project_id, kind)
        _titles(ctx, project_id, kind)
        _reader(ctx, project_id, kind)
        _outline(ctx, project_id, kind)
        _briefs(ctx, project_id, kind)
        _chapters(ctx, project_id, kind)
        _history(ctx, project_id)


def _start_project(ctx: AppContext) -> None:
    with session_scope(ctx.session_factory) as session:
        choices = bf.niche_choices(session)
        has_projects = bool(bf.list_projects(session))
    with st.expander("Start a book project", expanded=not has_projects, icon=":material/add:"):
        st.caption("New here? The **Create a book** page, under Make a book in the menu, walks you through a whole book "
                   "in a few steps.")
        if not choices:
            st.info("Add a niche on the Market Scanner first, or use the Create a book page and type a topic.")
            return

        def label(c) -> str:
            if c.eligible:
                return f"{c.name} · {c.overall:.0f}/100 · {c.verdict}"
            return f"{c.name} · no market score yet"

        names = {c.niche_id: label(c) for c in choices}
        niche_id = st.selectbox("Niche", list(names), format_func=names.get, key="factory_niche")
        choice = next(c for c in choices if c.niche_id == niche_id)
        accept = accept_unscored = False
        if not choice.eligible:
            st.warning("This niche has no usable market score, so the app can't say how well it may sell. "
                       "You can still write the book.")
            accept_unscored = st.checkbox("Start without a market score", key="factory_accept_unscored")
        elif choice.recommendation == Recommendation.NOT_RECOMMENDED:
            st.warning("This niche is scored NOT RECOMMENDED.")
            accept = st.checkbox("I want to start a book in this niche anyway", key="factory_accept_nr")
        if st.button("Start book project", type="primary", key="factory_start"):
            try:
                with session_scope(ctx.session_factory) as session:
                    project = bf.create_project(session, niche_id, accept_not_recommended=accept,
                                                accept_unscored=accept_unscored)
                    st.session_state["factory_project"] = project.id
            except bf.FactoryError as exc:
                st.error(str(exc))
            else:
                _flash("Book project started.")


def _project_header(ctx: AppContext, project_id: str) -> None:
    with session_scope(ctx.session_factory) as session:
        p = bf.get_project(session, project_id)
        m = p.manuscript
        info = {
            "Project ID": p.id, "Status": p.status.value, "Niche": p.niche.name if p.niche else "-",
            "Book type": bf.book_type_label(p.book_type),
            "Title": (m.title or "Not chosen yet") + (f": {m.subtitle}" if m.subtitle else ""),
            "Chapters": str(len(m.chapters)),
        }
        written = sum(1 for c in m.chapters if ms.latest_revision(session, c.id))
        total = len(m.chapters)
    cols = st.columns(3)
    for i, (k, v) in enumerate(info.items()):
        cols[i % 3].markdown(f"**{k}**  \n{v}")
    steps = [info["Book type"] != "Not chosen yet", info["Title"] != "Not chosen yet", total > 0,
             total > 0 and written == total]
    st.progress(sum(steps) / len(steps), text=f"{written} of {total} chapters written" if total else "Planning")


def _pending(ctx: AppContext, project_id: str) -> None:
    with session_scope(ctx.session_factory) as session:
        pending = [(r.id, r.stage, r.provider, bf.copyable_prompt(r), r.chapter.title if r.chapter else None)
                   for r in bf.pending_requests(session, project_id)]
        locked = ms.is_locked(session, bf.get_project(session, project_id).manuscript.id)
    if not pending:
        return
    st.subheader("Waiting for Claude's answer")
    for rid, stage, _provider, prompt, chapter_title in pending:
        with st.container(border=True):
            st.markdown(f"**{STAGE_LABELS[stage]}**" + (f" · {theme.md(chapter_title)}" if chapter_title else "")
                        + f" · request {rid}")
            st.caption("1. Copy this prompt (copy button at the top right) and paste it into a new Claude chat. "
                       "2. Paste Claude's whole answer below.")
            st.code(prompt, language=None, wrap_lines=True, height=220)
            # Not a form, so the pasted answer is kept as a draft as soon as the box loses focus.
            pasted = draft_text_area(ctx, "Claude's answer", key=f"paste_{rid}", scope=f"factory-answer:{rid}",
                                     height=200)
            ack = False
            if locked and stage == GenerationStage.CHAPTER:
                ack = st.checkbox("The manuscript is approved. Add this as a new revision; the approved "
                                  "version stays unchanged.", key=f"ack_{rid}")
            if st.button("Check and save answer", type="primary", key=f"submit_{rid}"):
                try:
                    with session_scope(ctx.session_factory) as session:
                        record = bf.submit_manual_answer(session, rid, pasted, acknowledge_locked=ack)
                        status, error = record.status, record.error
                except (bf.FactoryError, ms.ManuscriptError) as exc:
                    st.error(str(exc))
                else:
                    forget(ctx, f"paste_{rid}", f"factory-answer:{rid}")
                    if status == GenerationStatus.COMPLETED:
                        _flash(f"{STAGE_LABELS[stage]}: answer accepted.")
                    st.session_state["factory_error"] = f"{STAGE_LABELS[stage]}: {error} Ask again for a new prompt."
                    st.rerun()
            if st.button("Cancel this request", key=f"cancel_{rid}"):
                with session_scope(ctx.session_factory) as session:
                    bf.cancel_generation(session, rid)
                _flash("Request cancelled.")


def _concepts(ctx, project_id, kind) -> None:
    with session_scope(ctx.session_factory) as session:
        p = bf.get_project(session, project_id)
        latest = bf.latest_completed(session, project_id, GenerationStage.CONCEPTS)
        ideas = [] if latest is None else [
            (i.id, i.working_title, i.premise, i.target_reader, i.angle, i.book_type, i.estimated_pages, i.selected)
            for i in session.query(BookIdea).filter_by(generation_id=latest.id).order_by(BookIdea.position)
        ]
        chosen = bf.selected_concept(p)
        chosen = (chosen.id, chosen.working_title) if chosen else None
        has_chapters = bool(p.manuscript.chapters)
    done = chosen is not None
    with st.expander(f"2-3. Concepts {'✓ ' + chosen[1] if done else ''}", expanded=not done,
                     icon=":material/lightbulb:"):
        _stage_button(ctx, project_id, GenerationStage.CONCEPTS, kind, "Generate 5 concepts", key="gen_concepts")
        for iid, title, premise, reader, angle, btype, pages, selected in ideas:
            with st.container(border=True):
                st.markdown(f"**{theme.md(title)}** · {BOOK_TYPE_LABELS[btype]}"
                            + (f" · about {pages} pages" if pages else "")
                            + (" :green-badge[SELECTED]" if selected else ""))
                st.markdown(f"{theme.md(premise)}\n\n*Reader:* {theme.md(reader)}\n\n"
                            f"*Different because:* {theme.md(angle)}")
                if not selected and not has_chapters and st.button("Select this concept", key=f"pick_{iid}"):
                    with session_scope(ctx.session_factory) as session:
                        bf.select_concept(session, iid)
                    _flash(f"Selected '{title}'." + (" The title and reader profile were cleared." if done else ""))


def _titles(ctx, project_id, kind) -> None:
    with session_scope(ctx.session_factory) as session:
        m = bf.get_project(session, project_id).manuscript
        current = m.title
        candidates = bf.title_candidates(bf.latest_completed(session, project_id, GenerationStage.TITLES))
    with st.expander(f"4. Title {'✓ ' + current if current else ''}", expanded=bool(not current and candidates),
                     icon=":material/title:"):
        _stage_button(ctx, project_id, GenerationStage.TITLES, kind, "Generate title options", key="gen_titles")
        if candidates:
            labels = [c.title + (f": {c.subtitle}" if c.subtitle else "") for c in candidates]
            idx = st.radio("Generated options", range(len(labels)), format_func=lambda i: labels[i], key="title_pick")
            if candidates[idx].rationale:
                st.caption(theme.md(candidates[idx].rationale))
            if st.button("Use this title", key="use_title"):
                _save_title(ctx, project_id, candidates[idx].title, candidates[idx].subtitle)
        with st.form("own_title"):
            title = st.text_input("Or write your own title", max_chars=200)
            subtitle = st.text_input("Subtitle (optional)", max_chars=250)
            if st.form_submit_button("Use my title"):
                _save_title(ctx, project_id, title, subtitle)


def _save_title(ctx, project_id, title, subtitle) -> None:
    try:
        with session_scope(ctx.session_factory) as session:
            bf.choose_title(session, project_id, title, subtitle)
    except bf.FactoryError as exc:
        st.error(str(exc))
    else:
        _flash(f"Title set to '{title}'.")


def _reader(ctx, project_id, kind) -> None:
    with session_scope(ctx.session_factory) as session:
        reader = bf.reader_dict(bf.get_project(session, project_id).manuscript)
    with st.expander(f"5. Target reader and outcomes {'✓' if reader else ''}", icon=":material/person:"):
        _stage_button(ctx, project_id, GenerationStage.READER_PROFILE, kind, "Generate reader profile",
                      key="gen_reader")
        r = reader or {}
        with st.form("reader_form"):
            target = st.text_area("Target reader", r.get("target_reader", ""), max_chars=2000)
            needs = st.text_area("Reader needs (one per line)", "\n".join(r.get("reader_needs", [])))
            outcomes = st.text_area("Learning outcomes (one per line)", "\n".join(r.get("learning_outcomes", [])))
            c1, c2, c3 = st.columns(3)
            level = c1.text_input("Reading level", r.get("reading_level", ""), max_chars=100)
            ages = c2.text_input("Age range (children's books)", r.get("age_range") or "", max_chars=50)
            tone = c3.text_input("Tone", r.get("tone", ""), max_chars=200)
            if st.form_submit_button("Save reader profile"):
                try:
                    profile = ReaderProfile(target_reader=target, reader_needs=_lines(needs),
                                            learning_outcomes=_lines(outcomes), reading_level=level,
                                            age_range=ages or None, tone=tone)
                    with session_scope(ctx.session_factory) as session:
                        bf.update_reader_profile(session, project_id, profile)
                except ValidationError as exc:
                    st.error(describe_validation_error(exc))
                except bf.FactoryError as exc:
                    st.error(str(exc))
                else:
                    _flash("Reader profile saved.")


def _outline(ctx, project_id, kind) -> None:
    with session_scope(ctx.session_factory) as session:
        p = bf.get_project(session, project_id)
        chapters = [(c.position, c.title, c.summary) for c in p.manuscript.chapters]
        latest = bf.latest_completed(session, project_id, GenerationStage.OUTLINE)
        proposal = (latest.id, Outline.model_validate_json(latest.parsed_json)) if latest else None
        started = bf.writing_started(session, p.manuscript)
    with st.expander(f"6. Table of contents {'✓ ' + str(len(chapters)) + ' chapters' if chapters else ''}",
                     icon=":material/toc:"):
        _stage_button(ctx, project_id, GenerationStage.OUTLINE, kind, "Generate table of contents", key="gen_outline")
        if proposal and not started:
            rid, outline = proposal
            st.markdown(f"**Latest proposal** (request {rid})")
            for i, ch in enumerate(outline.chapters, 1):
                st.markdown(f"{i}. **{theme.md(ch.title)}**: {theme.md(ch.summary)}")
            label = "Replace the current chapters with this" if chapters else "Use this table of contents"
            if st.button(label, key="use_outline"):
                try:
                    with session_scope(ctx.session_factory) as session:
                        bf.accept_outline(session, rid)
                except bf.FactoryError as exc:
                    st.error(str(exc))
                else:
                    _flash("Table of contents saved.")
        if chapters:
            st.markdown("**Chapters in use**")
            st.dataframe([{"#": n, "Chapter": t, "Summary": s} for n, t, s in chapters], hide_index=True,
                         width="stretch")


def _briefs(ctx, project_id, kind) -> None:
    with session_scope(ctx.session_factory) as session:
        chapters = [(c.position, c.title, c.brief_purpose, c.target_words) for c in
                    bf.get_project(session, project_id).manuscript.chapters]
    ready = chapters and all(t for *_, t in chapters)
    with st.expander(f"7. Chapter briefs {'✓' if ready else ''}", icon=":material/assignment:"):
        _stage_button(ctx, project_id, GenerationStage.CHAPTER_BRIEFS, kind, "Generate chapter briefs",
                      key="gen_briefs")
        if any(t for *_, t in chapters):
            st.dataframe([{"#": n, "Chapter": t, "Purpose": p or "-", "Target words": w}
                          for n, t, p, w in chapters], hide_index=True, width="stretch")


def _chapters(ctx, project_id, kind) -> None:
    with session_scope(ctx.session_factory) as session:
        p = bf.get_project(session, project_id)
        locked = ms.is_locked(session, p.manuscript.id)
        rows = []
        for c in p.manuscript.chapters:
            rev = ms.latest_revision(session, c.id)
            rows.append((c.id, c.position, c.title, c.target_words, rev.word_count if rev else None,
                         rev.validation_status if rev else None, rev.revision_no if rev else None))
    if not rows:
        return
    with st.expander("8-9. Write chapters", icon=":material/edit_document:", expanded=any(r[4] is None for r in rows)):
        st.caption("Each chapter is generated on its own and checked against its brief. Edit text in the "
                   "Manuscript Editor; every change is kept as a new revision.")
        ack = False
        if locked:
            st.warning("This manuscript has an approved version.")
            ack = st.checkbox("Allow new chapter revisions; the approved version stays unchanged", key="factory_ack")
        for cid, pos, title, target, words, status, rev_no in rows:
            c1, c2 = st.columns([3, 1])
            state = (f"{words:,} words, revision {rev_no} {STATUS_BADGE[status]}" if words is not None
                     else "not written yet")
            c1.markdown(f"**{pos}. {title}** · target {target or '-'} words · {state}")
            with c2:
                _stage_button(ctx, project_id, GenerationStage.CHAPTER, kind,
                              "Rewrite" if words is not None else "Write", chapter_id=cid, key=f"gen_ch_{cid}",
                              acknowledge_locked=ack)


def _history(ctx, project_id) -> None:
    with session_scope(ctx.session_factory) as session:
        records = [(r.id, r.stage, r.provider, r.model, r.status, r.error, r.response_text, r.created_at)
                   for r in bf.get_project(session, project_id).generations]
    if not records:
        return
    with st.expander("Request history", icon=":material/history:"):
        for rid, stage, provider, model, status, error, response, created in reversed(records):
            st.markdown(f"**{rid}** · {STAGE_LABELS[stage]} · {provider}{f' ({model})' if model else ''} · "
                        f"{created:%Y-%m-%d %H:%M} UTC {STATUS_TEXT[status]}")
            if error:
                st.caption(theme.no_images(error))
            if status == GenerationStatus.FAILED and response:
                st.code(response[:4000], language=None, wrap_lines=True, height=120)


def _provider_settings(ctx: AppContext) -> None:
    with session_scope(ctx.session_factory) as session:
        options = ai_settings.load_ollama_options(session)
        spend = cost.spend_status(session, ctx.settings)
    st.subheader("Cost control")
    c1, c2, c3 = st.columns(3)
    c1.metric("Paid AI providers", "Enabled" if spend.external_enabled else "Disabled")
    c2.metric("Spend cap", f"${spend.cap_usd:.2f}")
    c3.metric("Spent", f"${spend.spent_usd:.2f}")
    if ctx.settings.cloud_mode:
        st.caption("No paid provider is installed. Copying to Claude yourself costs nothing in this app. For free "
                   "models inside the app, see Settings > AI models.")
        return
    st.caption("No paid provider is installed. Manual Claude and Ollama cost nothing in this app.")

    st.subheader("Ollama (optional)")
    try:
        url = validate_base_url(ctx.settings.ollama_base_url)
        st.markdown(f"Server: `{url}` (set with `KDP_OLLAMA_BASE_URL`; local or private network only)")
    except ProviderUnavailable as exc:
        st.error(f"KDP_OLLAMA_BASE_URL is not usable: {exc}")
    with st.form("ollama_options"):
        model = st.text_input("Model", options.model, max_chars=200, placeholder="e.g. llama3.2 or qwen2.5:7b")
        c1, c2 = st.columns(2)
        ctx_len = c1.number_input("Context length (tokens)", 512, 262_144, options.context_length, step=512)
        max_out = c2.number_input("Maximum answer length (tokens)", 64, 32_768, options.max_output_tokens, step=256)
        temp = c1.slider("Temperature", 0.0, 2.0, float(options.temperature), 0.05)
        top_p = c2.slider("Top-p", 0.05, 1.0, float(options.top_p), 0.05)
        timeout = c1.number_input("Timeout (seconds)", 5, 3600, options.timeout_seconds)
        if st.form_submit_button("Save Ollama settings"):
            try:
                new = OllamaOptions(model=model, context_length=int(ctx_len), max_output_tokens=int(max_out),
                                    temperature=float(temp), top_p=float(top_p), timeout_seconds=int(timeout))
                with session_scope(ctx.session_factory) as session:
                    ai_settings.save_ollama_options(session, new)
            except ValidationError as exc:
                st.error(describe_validation_error(exc))
            else:
                _flash("Ollama settings saved.")
    if st.button("Test Ollama connection", key="ollama_test"):
        try:
            report = _provider(ctx, ProviderKind.OLLAMA).test_connection()
        except ProviderUnavailable as exc:
            st.error(str(exc))
        else:
            (st.success if report.reachable and report.configured_model_available else
             st.warning if report.reachable else st.error)(report.message)
            if report.models:
                st.markdown("Installed models: " + ", ".join(f"`{m}`" for m in report.models))


# --- Manuscript Editor ----------------------------------------------------------------

def render_manuscript_editor(ctx: AppContext) -> None:
    st.title("Manuscript Editor")
    _show_flash()
    project_id = _project_picker(ctx, "editor_project", needs_chapters=True)
    if project_id is None:
        st.info("No book has a table of contents yet. Build one in the Book Factory first.")
        theme.link("create-book", "Easier: Create a book takes you there step by step", icon=":material/auto_stories:")
        return
    with session_scope(ctx.session_factory) as session:
        m = bf.get_project(session, project_id).manuscript
        manuscript_id, title, subtitle = m.id, m.title, m.subtitle
        locked = ms.is_locked(session, m.id)
        approved = ms.locked_version(session, m.id)
        approved_no = approved.version_no if approved else None
        chapters = [(c.id, f"{c.position}. {c.title}") for c in m.chapters]
    st.markdown(f"### {theme.md(title) if title else 'Untitled'}" + (f"\n\n{theme.md(subtitle)}" if subtitle else ""))
    if locked:
        st.success(f"Version {approved_no} is approved. Edits need your confirmation and become a new version.")
    elif approved_no:
        st.info(f"Version {approved_no} was approved; the manuscript has changed since, in a newer version or edits.")
    edit_tab, versions_tab = st.tabs(["Chapters", "Versions"])
    with edit_tab:
        names = dict(chapters)
        if (wanted := st.session_state.pop("editor_chapter_next", None)) in names:  # a button on another page chose it
            st.session_state["editor_chapter"] = wanted
        chapter_id = st.selectbox("Chapter", list(names), format_func=names.get, key="editor_chapter")
        _chapter_editor(ctx, chapter_id, locked)
    with versions_tab:
        _versions(ctx, manuscript_id)


def _checks_view(validation_json: str) -> None:
    for check in json.loads(validation_json):
        badge = STATUS_BADGE[CheckStatus(check['status'])]
        st.markdown(f"{badge} **{check['name']}**: {theme.no_images(check['detail'])}")


def _chapter_editor(ctx: AppContext, chapter_id: int, locked: bool) -> None:
    with session_scope(ctx.session_factory) as session:
        chapter = ms.get_chapter(session, chapter_id)
        target = chapter.target_words
        providers = {g.id: g.provider for g in session.scalars(select(GenerationRecord).where(
            GenerationRecord.id.in_([r.generation_id for r in chapter.revisions if r.generation_id])))}
        revisions = [(r.id, r.revision_no, revision_tool(r.source, providers.get(r.generation_id), r.note),
                      r.word_count,
                      r.validation_status, r.created_at, r.note) for r in chapter.revisions]
        latest = ms.latest_revision(session, chapter_id)
        latest_id = latest.id if latest else None
        content = latest.content if latest else f"# {chapter.title}\n\n"
        checks = latest.validation_json if latest else None
    st.caption(f"Target length: {target or 'not set'} words · {len(revisions)} revision(s)")
    if checks:
        with st.expander("Structure checks for the latest revision", expanded=False):
            _checks_view(checks)
    # Not a form, so edits are kept as a draft each time the box loses focus (see ui/drafts.py).
    text_key, scope = f"edit_text_{chapter_id}", f"chapter-edit:{chapter_id}"
    new_text = draft_text_area(ctx, "Chapter text (Markdown)", key=text_key, scope=scope, default=content,
                               base=f"revision:{latest_id}", height=420)
    note = st.text_input("What changed (optional)", max_chars=500, key=f"edit_note_{chapter_id}")
    ack = st.checkbox("The manuscript is approved. Save this as a new revision; the approved version stays "
                      "unchanged.", key=f"edit_ack_{chapter_id}") if locked else False
    if st.button("Save as new revision", type="primary", key=f"edit_save_{chapter_id}"):
        try:
            with session_scope(ctx.session_factory) as session:
                rev = ms.add_revision(session, chapter_id, new_text, source=RevisionSource.OWNER_EDIT,
                                      note=note, acknowledge_locked=ack)
                no = rev.revision_no
        except ms.ManuscriptError as exc:
            st.error(str(exc))
        else:
            forget(ctx, text_key, scope)
            st.session_state.pop(f"edit_note_{chapter_id}", None)
            _flash(f"Saved revision {no}.")
    if len(revisions) >= 2:
        with st.expander("Compare revisions", icon=":material/difference:"):
            nos = [r[1] for r in revisions]
            c1, c2 = st.columns(2)
            older = c1.selectbox("From", nos, index=len(nos) - 2, key=f"diff_a_{chapter_id}")
            newer = c2.selectbox("To", nos, index=len(nos) - 1, key=f"diff_b_{chapter_id}")
            with session_scope(ctx.session_factory) as session:
                by_no = {r.revision_no: r for r in ms.get_chapter(session, chapter_id).revisions}
                diff = ms.revision_diff(by_no[older], by_no[newer])
            st.code(diff or "No differences.", language="diff", height=300)
    if revisions:
        st.dataframe([{"Revision": no, "Source": src, "Words": w,
                       "Checks": status.value, "Saved (UTC)": f"{at:%Y-%m-%d %H:%M}", "Note": note or ""}
                      for _, no, src, w, status, at, note in reversed(revisions)], hide_index=True, width="stretch")


def _versions(ctx: AppContext, manuscript_id: int) -> None:
    with session_scope(ctx.session_factory) as session:
        m = ms.get_manuscript(session, manuscript_id)
        state = ms.current_state(session, m)
        versions = [(v.id, v.version_no, v.word_count, v.created_at, v.locked_at, v.note, v.content_hash)
                    for v in m.versions]
    written = sum(1 for c in state.chapters if c["revision_id"])
    st.markdown(f"**Current text:** {written} of {len(state.chapters)} chapters written, {state.word_count:,} words")
    if state.failing_chapters:
        st.warning("Chapters failing their structure checks: " + ", ".join(state.failing_chapters))
    with st.form("save_version"):
        note = st.text_input("Version note (optional)", max_chars=500)
        if st.form_submit_button("Save manuscript version"):
            try:
                with session_scope(ctx.session_factory) as session:
                    no = ms.create_version(session, manuscript_id, note=note).version_no
            except ms.ManuscriptError as exc:
                st.error(str(exc))
            else:
                _flash(f"Saved version {no}.")
    for vid, no, words, created, locked_at, note, content_hash in reversed(versions):
        with st.container(border=True):
            badge = ":green-badge[APPROVED]" if locked_at else ":gray-badge[DRAFT]"
            current = " · matches current text" if content_hash == state.content_hash else ""
            st.markdown(f"**Version {no}** {badge} · {words:,} words · {created:%Y-%m-%d %H:%M} UTC{current}")
            if note:
                st.caption(theme.md(note))
            with session_scope(ctx.session_factory) as session:
                markdown = ms.assemble_markdown(session, vid)
            st.download_button("Download Markdown", markdown, file_name=f"manuscript-v{no}.md",
                               mime="text/markdown", key=f"dl_{vid}")
            if not locked_at and no == versions[-1][1]:
                confirm = st.checkbox(f"I have read version {no} and approve its content", key=f"confirm_{vid}")
                if st.button(f"Approve version {no}", key=f"lock_{vid}", disabled=not confirm):
                    try:
                        with session_scope(ctx.session_factory) as session:
                            ms.lock_version(session, vid)
                    except ms.ManuscriptError as exc:
                        st.error(str(exc))
                    else:
                        _flash(f"Version {no} approved. It can no longer change.")
    st.caption("Approving content here is not publication approval. Make the DOCX, PDF and EPUB files in Cover "
               "Studio, the listing in the KDP Listing Builder, then approve publication (signed in as the owner) in "
               "the Publishing Manager.")
