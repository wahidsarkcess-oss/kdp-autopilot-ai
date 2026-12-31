"""Create a book: one guided page from a topic to downloadable book files.

UI only. Every control calls ``kdp_autopilot.services.quick_book``. The page
never uploads to KDP or publishes anything; the last step points to the
existing checks and the owner-approved Publishing Manager.
"""

from __future__ import annotations

import streamlit as st

from kdp_autopilot.ai.base import ProviderError, ProviderKind
from kdp_autopilot.ai.manual import format_prompt_for_copy
from kdp_autopilot.bookcraft import kinds as bk
from kdp_autopilot.bookcraft import prompts as craft_prompts
from kdp_autopilot.bookcraft.checks.base import CRITICAL, Status
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import ASSET_KIND_LABELS, PAPER_TYPE_LABELS, PaperType
from kdp_autopilot.makers.covers.colors import SETS
from kdp_autopilot.production import layouts
from kdp_autopilot.production.cover import CoverDesign, preview_png
from kdp_autopilot.production.fonts import get_family
from kdp_autopilot.production.kdp_specs import DEFAULT_SPEC
from kdp_autopilot.quality import picture_books
from kdp_autopilot.quality.reference_lists import check_first_note
from kdp_autopilot.services import book_factory as bf
from kdp_autopilot.services import book_pictures
from kdp_autopilot.services import craft as cr
from kdp_autopilot.services import kept_forms as kf
from kdp_autopilot.services import manuscripts as ms
from kdp_autopilot.services import production as prod
from kdp_autopilot.services import quality as qc
from kdp_autopilot.services import quick_book as qb
from kdp_autopilot.services import templates as tpl
from kdp_autopilot.services import openrouter as orr
from kdp_autopilot.services.bootstrap import AppContext
from kdp_autopilot.ui import openrouter_panel as orp
from kdp_autopilot.ui import editorial_panel, kept_form, pictures_panel, theme
from kdp_autopilot.ui.drafts import draft_text_area, forget
from kdp_autopilot.ui.factory_pages import _provider
from kdp_autopilot.ui.research_pages import _flash, _show_flash
from kdp_autopilot.ui.workflow_panel import render_workflow
from kdp_autopilot.ui.writing_panel import render_writing_check

NEW_BOOK = "__new__"
MANUAL, OLLAMA, OPENROUTER = ProviderKind.MANUAL_CLAUDE, ProviderKind.OLLAMA, ProviderKind.OPENROUTER
HOW_LABELS = {
    MANUAL: "Claude, by copy and paste (free, no API)",
    OLLAMA: "Ollama on this computer (free, runs by itself)",
    OPENROUTER: "OpenRouter (free models first)",
}
INTRO = ("Make a whole book in six steps. Each step has one thing to do. With Claude you copy a prompt into "
         "claude.ai, then paste the answer back here. Nothing is uploaded to Amazon: you publish on KDP yourself "
         "after the final checks and your approval.")
COPY_HELP = ("Copy this prompt (the copy button is at its top right), paste it into a new chat at claude.ai, then "
             "copy Claude's whole answer and paste it in the box below.")


def _go(page_key: str, label: str) -> None:
    """A link to another page of the app (plain text when the page is not in the menu, e.g. in tests)."""
    pages = st.session_state.get("_nav_pages") or {}
    if page_key in pages:
        st.page_link(pages[page_key], label=label, icon=":material/arrow_forward:")
    else:
        st.markdown(f"- {label}")


def _error() -> None:
    if message := st.session_state.pop("cb_error", None):
        st.error(message)


def _fail(message: str) -> None:
    st.session_state["cb_error"] = message
    st.rerun()


def render_create_book(ctx: AppContext) -> None:
    st.title("Create a book")
    _show_flash()
    _error()
    if batch := st.session_state.pop("cb_batch", None):
        _show_batch(batch)
    st.caption(INTRO)
    with session_scope(ctx.session_factory) as session:
        books = [(p.id, p.manuscript.title or p.working_title) for p in bf.list_projects(session)]
    names = theme.told_apart(books)
    options = [NEW_BOOK] + [pid for pid, _ in books]
    if pending := st.session_state.pop("cb_select_next", None):
        st.session_state["cb_project"] = pending  # a book just started: show it
    if st.session_state.get("cb_project") not in options:
        st.session_state["cb_project"] = options[1] if len(options) > 1 else NEW_BOOK
    project_id = st.selectbox("Book", options, key="cb_project",
                              format_func=lambda k: "➕ Start a new book" if k == NEW_BOOK else names[k])
    kept_form.others_waiting(ctx, books, project_id, "cb_select_next", kf.FILES)
    if project_id == NEW_BOOK:
        _steps(qb.STEP_START)
        _step_topic(ctx)
        _deleted_books(ctx)
        return
    with session_scope(ctx.session_factory) as session:
        progress = qb.progress(session, project_id)
        project = bf.get_project(session, project_id)
        about = (project.working_title, project.manuscript.title if project.manuscript else None,
                 project.manuscript.subtitle if project.manuscript else None)
    _steps(progress.step)
    if found := picture_books.find(*about):
        _picture_warning(found)
    if note := check_first_note(*about[1:]):
        st.warning(theme.no_images(note + "."), icon=":material/gavel:")
    if progress.step not in (qb.STEP_FILES, qb.STEP_DONE) and kept_form.is_waiting(ctx, kf.FILES + project_id):
        st.info("The author name and back cover text you typed and didn't save are kept. They come back in step 5.")
    if progress.step == qb.STEP_PLAN:
        _step_plan(ctx, project_id)
    elif progress.step == qb.STEP_WRITE:
        _step_write(ctx, project_id, progress)
    elif progress.step == qb.STEP_APPROVE:
        _step_approve(ctx, project_id, progress)
    elif progress.step == qb.STEP_FILES:
        _step_files(ctx, project_id, _files_form(ctx, project_id))
    else:
        _step_done(ctx, project_id)
    st.divider()
    render_workflow(ctx, project_id)
    _delete_book(ctx, project_id, names[project_id])
    _deleted_books(ctx)


def _delete_book(ctx: AppContext, project_id: str, title: str) -> None:
    with st.expander("Delete this book", icon=":material/delete:"):
        st.caption("The book disappears from every list and page of the app. Its records (chapters, approved "
                   "versions, files and the history of what was done) are kept, as the app keeps every approved "
                   "text, so you can restore it under 'Deleted books'. A book approved, submitted or published "
                   "on KDP keeps its status and sales history too.")
        sure = st.checkbox(f"Yes, delete '{title}'", key=f"cb_del_sure_{project_id}")
        if st.button("Delete this book", type="primary", key=f"cb_del_{project_id}", disabled=not sure,
                     icon=":material/delete:"):
            try:
                with session_scope(ctx.session_factory) as session:
                    bf.delete_project(session, project_id, confirmed=sure)
            except bf.FactoryError as exc:
                st.error(str(exc))
                return
            st.session_state.pop("cb_project", None)
            _flash(f"'{title}' was deleted. You can restore it under 'Deleted books'.")


def _deleted_books(ctx: AppContext) -> None:
    with session_scope(ctx.session_factory) as session:
        rows = [(p.id, bf.book_title(p), when[:10]) for p, when in bf.list_deleted(session)]
    if not rows:
        return
    with st.expander(f"Deleted books ({len(rows)})", icon=":material/restore_from_trash:"):
        for pid, title, when in rows:
            cols = st.columns([4, 1])
            cols[0].markdown(f"**{theme.md(title)}** · deleted {when}")
            if cols[1].button("Restore", key=f"cb_restore_{pid}"):
                try:
                    with session_scope(ctx.session_factory) as session:
                        bf.restore_project(session, pid)
                except bf.FactoryError as exc:
                    st.error(str(exc))
                    return
                st.session_state["cb_select_next"] = pid
                _flash(f"'{title}' was restored.")


def _picture_warning(found: picture_books.PictureBook) -> None:
    """Copy and paste brings back words only: say so before a coloring, tracing or picture book is written."""
    text = f"This looks like {found.what}. {found.advice}"
    if found.blocks:
        st.warning(text, icon=":material/image_not_supported:")
    else:
        st.info(text, icon=":material/lightbulb:")
    if found.page_key:
        _go(found.page_key, f"Open the {found.page_title} page")


def _steps(current: int) -> None:
    st.progress(current / qb.STEP_DONE, text=f"Step {current + 1} of {len(qb.STEP_NAMES)}: "
                                              f"{qb.STEP_NAMES[current]}")
    theme.stepper(qb.STEP_NAMES, current)
    st.divider()


def _how(ctx: AppContext, key: str) -> ProviderKind:
    # Ollama runs on the owner's own computer, so the online app can never reach it.
    options = [MANUAL] + ([] if ctx.settings.cloud_mode else [OLLAMA]) + ([OPENROUTER] if orp.is_ready(ctx) else [])
    choice = st.radio("Who writes the text?", options, format_func=HOW_LABELS.get, horizontal=True, key=key)
    if choice == OPENROUTER:
        st.caption("OpenRouter writes the answer when you press the button; it goes through the same checks as a "
                   "pasted answer. Free models are used unless you allowed paid requests in Settings > AI models.")
    if choice == OLLAMA:
        st.caption("Ollama must be installed and running on this computer, with a model chosen in Book Factory > "
                   "AI provider settings. Small local models write weaker books than Claude.")
    return choice


# --- step 1 ----------------------------------------------------------------------------------

def _step_topic(ctx: AppContext) -> None:
    st.subheader("1. What is the book about?")
    with session_scope(ctx.session_factory) as session:
        choices = bf.niche_choices(session)
    labels = {c.niche_id: c.name + (f" · market score {c.overall:.0f}/100" if c.eligible else " · no market score")
              for c in choices}
    source = "type"
    if choices:
        source = st.radio("Topic", ["saved", "type"], horizontal=True, key="cb_source",
                          format_func={"saved": "Use a niche I researched", "type": "Type a new topic"}.get)
    niche_id = topic = None
    if source == "saved":
        niche_id = st.selectbox("Niche", list(labels), format_func=labels.get, key="cb_niche")
        with session_scope(ctx.session_factory) as session:
            status = qb.topic_status(session, niche_id)
    else:
        topic = st.text_input("Topic", key="cb_topic", max_chars=120,
                              placeholder="for example: Small garden ponds for beginners")
        st.caption("Write it the way a buyer would search for it on Amazon.")
        status = None
        if topic.strip():
            with session_scope(ctx.session_factory) as session:
                niche = qb.find_niche(session, topic)
                status = qb.topic_status(session, niche.id) if niche else None
    accept_unscored = accept_nr = False
    if found := picture_books.find(topic if source == "type" else labels.get(niche_id, "")):
        _picture_warning(found)
    if status is not None and status.scored:
        st.caption(status.describe())
    if (source == "type" and topic and topic.strip()) or source == "saved":
        if status is None or not status.scored:
            st.info("This topic has no market score, so the app can't tell you how well it may sell. You can still "
                    "write the book. To check the market first, paste a best-seller list on the Market Scanner page "
                    "and score it on the Opportunities page.")
            accept_unscored = st.checkbox("Write the book without a market score", key="cb_unscored")
        elif status.not_recommended:
            st.warning("The market score for this topic says NOT RECOMMENDED.")
            accept_nr = st.checkbox("I want to write this book anyway", key="cb_nr")
    if st.button("Start this book", type="primary", icon=":material/arrow_forward:", key="cb_start"):
        try:
            with session_scope(ctx.session_factory) as session:
                project = qb.start_book(session, niche_id=niche_id, topic=topic, accept_unscored=accept_unscored,
                                        accept_not_recommended=accept_nr)
                pid = project.id
        except (qb.QuickBookError, bf.FactoryError) as exc:
            st.error(str(exc))
        else:
            st.session_state["cb_select_next"] = pid
            _flash("Book started. Next, plan it.")


# --- step 2 ----------------------------------------------------------------------------------

def _kind_label(key: str | None) -> str:
    if key is None:
        return "Let Claude choose"
    if key in bk.MADE:
        return f"{bk.MADE[key].label} (made by the app)"
    return bk.KINDS[key].label


def _step_plan(ctx: AppContext, project_id: str) -> None:
    st.subheader("2. Plan the book")
    st.caption("One answer gives the book its title, its reader and every chapter. You can plan again until you "
               "start writing.")
    kinds = [None, *bk.KINDS, *bk.MADE]
    kind = st.selectbox("Kind of book", kinds, key="cb_kind", format_func=_kind_label,
                        help="Each kind has its own way of planning, writing, editing, checking and page design.")
    if kind in bk.MADE:
        made = bk.MADE[kind]
        st.info(f"{made.label}: {made.hint} The app makes the pages of this kind itself, on their own page.")
        _go(made.page_key, f"Open the page for: {made.label}")
        return
    spec = bk.KINDS.get(kind)
    presets = spec.lengths if spec else bk.KINDS["nonfiction"].lengths
    by_key = {p.key: p for p in presets}
    usual = spec.default_length if spec else "standard"
    length = st.selectbox("Length", list(by_key), index=list(by_key).index(usual), key=f"cb_length_{kind}", format_func=lambda k: by_key[k].label)
    audience = st.text_input("Who is it for? (optional)", key="cb_audience", max_chars=300,
                             placeholder="for example: parents of children aged 4 to 7, first-time landlords")
    with st.expander("More choices: style, depth, structure, your own length"):
        styles = list(spec.styles) if spec else ["Clear and friendly", "Warm and personal", "Precise and professional", "Lively, with some humor"]
        style = st.selectbox("Way of writing", [None, *styles], key=f"cb_style_{kind}", format_func=lambda x: "Let Claude choose" if x is None else x)
        depth = st.selectbox("How deep", list(craft_prompts.DEPTHS), key="cb_depth", format_func=lambda k: craft_prompts.DEPTHS[k][0])
        templates = [None] + [t.key for t in tpl.TEMPLATES]
        template = st.selectbox("Structure", templates, key="cb_template",
                                format_func=lambda k: "Free structure (Claude decides)" if k is None
                                else tpl.BY_KEY[k].label,
                                help="A template gives every chapter the same sections, such as objectives, exercises "
                                     "and a checklist, with an answer key at the end.")
        word = spec.chapters_word if spec else "chapters"
        cols = st.columns(2)
        fewest = 10 if kind == "childrens" else qb.MIN_WORDS
        chapters = cols[0].number_input(f"Number of {word}", qb.MIN_CHAPTERS, qb.MAX_CHAPTERS, by_key[length].chapters, key=f"cb_n_{kind}_{length}")
        words = cols[1].number_input("Words in each", fewest, qb.MAX_WORDS, by_key[length].words, step=5 if kind == "childrens" else 100,
                                     key=f"cb_w_{kind}_{length}")
    if template is not None:
        chosen = tpl.BY_KEY[template]
        st.caption(f"{chosen.summary} Every chapter: {', '.join(chosen.parts)}.")
        if chosen.clinical:
            st.warning("Clinical material: every clinical statement and figure must be checked against a current "
                       "authoritative source on the Quality Control page before you can approve the book. The "
                       "app never marks medical content as verified by itself.", icon=":material/medical_services:")
    notes = st.text_area("Anything Claude should know? (optional)", key="cb_notes", max_chars=1500,
                         placeholder="for example: for complete beginners, UK spelling, include checklists")
    options = qb.PlanOptions(chapters=int(chapters), words_per_chapter=int(words), notes=notes, template=template, kind=kind, style=style,
                             depth=depth, audience=audience)
    how = _how(ctx, "cb_how_plan")
    try:
        with session_scope(ctx.session_factory) as session:
            request = qb.plan_request(session, project_id, options)
    except qb.QuickBookError as exc:
        st.error(str(exc))
        return
    if how == OLLAMA:
        if st.button("Plan the book with Ollama", type="primary", key="cb_plan_ollama"):
            _plan_with_ollama(ctx, project_id, request, options)
        return
    if how == OPENROUTER:
        outcome = orp.render_run(ctx, orr.Task.BOOK_PLANNING, request, key="cb_plan_openrouter",
                                 label="Plan the book with OpenRouter")
        if outcome is not None:
            _save_plan(ctx, project_id, request, outcome.result.text, options, provider=OPENROUTER,
                       model=outcome.result.model)
        return
    st.markdown("**Copy this prompt into Claude**")
    st.caption(COPY_HELP)
    st.code(format_prompt_for_copy(request), language=None, wrap_lines=True, height=220)
    answer = draft_text_area(ctx, "Paste Claude's answer here", key="cb_plan_answer", scope=f"cb-plan:{project_id}",
                             height=200)
    if st.button("Save the plan", type="primary", key="cb_plan_save"):
        _save_plan(ctx, project_id, request, answer, options)


def _save_plan(ctx, project_id, request, answer, options, provider=MANUAL, model=None) -> None:
    try:
        with session_scope(ctx.session_factory) as session:
            qb.apply_plan(session, project_id, request, answer, provider=provider, model=model, options=options)
            title = bf.get_project(session, project_id).manuscript.title
    except (qb.QuickBookError, bf.FactoryError) as exc:
        st.error(f"The plan was not saved. {exc}")
    else:
        forget(ctx, "cb_plan_answer", f"cb-plan:{project_id}")
        _flash(f"Plan saved: '{title}'. Next, write the chapters.")


def _plan_with_ollama(ctx, project_id, request, options) -> None:
    try:
        provider = _provider(ctx, OLLAMA)
        with st.spinner("Ollama is planning the book…"):
            result = provider.generate(request)
    except ProviderError as exc:
        st.error(str(exc))
        return
    _save_plan(ctx, project_id, request, result.text, options, provider=OLLAMA, model=result.model)


# --- step 3 ----------------------------------------------------------------------------------

def _plan_summary(ctx: AppContext, project_id: str, progress: qb.BookProgress) -> None:
    with session_scope(ctx.session_factory) as session:
        project = bf.get_project(session, project_id)
        rows = [(c.position, c.title, c.target_words, ms.latest_revision(session, c.id))
                for c in project.manuscript.chapters]
        rows = [(n, t, w, rev.word_count if rev else None) for n, t, w, rev in rows]
    subtitle = f"  \n{theme.md(progress.subtitle)}" if progress.subtitle else ""
    st.markdown(f"#### {theme.md(progress.title)}{subtitle}")
    with st.expander(f"Chapters ({progress.chapters_written} of {progress.chapters_total} written)"):
        for n, title, _target, words in rows:
            done = f":green[✓ {words:,} words]" if words else ":gray[not written yet]"
            st.markdown(f"{n}\\. {theme.md(title)} · {done}")


def _outline_ok(ctx: AppContext, project_id: str) -> bool:
    """Look the outline over once before writing. Books planned without a kind (before v0.37) skip this."""
    with session_scope(ctx.session_factory) as session:
        project = bf.get_project(session, project_id)
        craft = cr.stored(session, project_id)
        if craft is None or cr.outline_approved(session, project):
            return True
        found = cr.outline_checks(session, project)
        rows = cr.outline_rows(project)
    st.markdown("**Look at the outline before Claude writes**")
    if craft.promise:
        st.markdown(f"What the reader gets: {theme.md(craft.promise)}")
    if craft.positioning:
        st.caption(theme.no_images(craft.positioning))
    for _, title, summary, points in rows:
        st.markdown(f"**{theme.md(title)}**  \n{theme.md(summary)}")
        st.caption(theme.no_images("; ".join(points)))
    if craft.characters:
        st.markdown("**People:** " + "; ".join(f"{theme.md(p.name)} ({theme.md(p.role or p.looks)})" for p in craft.characters))
    for text in craft.assumptions:
        st.info(theme.no_images(f"Claude assumed: {text}"), icon=":material/help:")
    problems = [x for x in found if x.status != Status.PASS]
    for x in problems:
        (st.error if x.severity == CRITICAL else st.warning)(theme.no_images(
            f"{x.label}: " + " ".join(f"{f.message}{' ' + f.fix if f.fix else ''}" for f in x.findings[:4])))
    with st.expander("Change titles or points", icon=":material/edit:"):
        changes = {}
        for cid, title, _, points in rows:
            new_title = st.text_input("Title", title, key=f"cb_ot_{cid}", max_chars=200)
            new_points = st.text_area("Points to cover, one on each line", "\n".join(points), key=f"cb_op_{cid}", height=110)
            changes[cid] = (new_title, new_points)
        if st.button("Save the outline", key="cb_outline_save"):
            try:
                with session_scope(ctx.session_factory) as session:
                    n = cr.edit_outline(session, bf.get_project(session, project_id), changes)
            except cr.CraftError as exc:
                st.error(str(exc))
            else:
                _flash(f"Outline saved ({theme.plural(n, 'chapter')} changed).")
    st.caption("Not right? Use 'Change the plan' above to ask for a new one.")
    if st.button("The outline is good: start writing", type="primary", key="cb_outline_ok"):
        with session_scope(ctx.session_factory) as session:
            cr.approve_outline(session, bf.get_project(session, project_id))
        st.rerun()
    return False


def _batch_ids(ctx: AppContext, project_id: str, count: int) -> list[int]:
    """The chapters the shown prompt asks for (kept while the owner copies and pastes)."""
    key = f"cb_ids_{project_id}"
    with session_scope(ctx.session_factory) as session:
        unwritten = set(qb.next_chapter_ids(session, project_id, 10_000))
        kept = st.session_state.get(key)
        if not kept or len(kept) != count or not set(kept) <= unwritten:
            kept = qb.next_chapter_ids(session, project_id, count)
            st.session_state[key] = kept
    return kept


def _step_write(ctx: AppContext, project_id: str, progress: qb.BookProgress) -> None:
    st.subheader("3. Write the chapters")
    _plan_summary(ctx, project_id, progress)
    if progress.chapters_written == 0:
        with st.expander("Change the plan"):
            st.caption("You can plan again until the first chapter is written.")
            if st.button("Plan this book again", key="cb_replan"):
                st.session_state[f"cb_replan_{project_id}"] = True
                st.rerun()
        if st.session_state.get(f"cb_replan_{project_id}"):
            if st.button("Keep this plan", key="cb_keep"):
                st.session_state.pop(f"cb_replan_{project_id}", None)
                st.rerun()
            _step_plan(ctx, project_id)
            return
        if not _outline_ok(ctx, project_id):
            return
    if progress.chapters_written and not _checked_before_next(ctx, project_id):
        return
    how = _how(ctx, "cb_how_write")
    with session_scope(ctx.session_factory) as session:
        target = max((c.target_words or 0) for c in bf.get_project(session, project_id).manuscript.chapters)
    left = len(progress.unwritten)
    if how == OPENROUTER:
        _write_with_openrouter(ctx, project_id, left)
        return
    if how == OLLAMA:
        st.caption(f"{left} chapter(s) left. Ollama writes them one after another; keep this page open.")
        if st.button(f"Write the {left} remaining chapter(s) with Ollama", type="primary", key="cb_write_ollama"):
            _write_with_ollama(ctx, project_id, left)
        return
    default = min(qb.chapters_per_answer(target), left)
    counts = list(range(1, min(qb.most_per_answer(target), left) + 1))
    count = st.selectbox("Chapters per answer", counts, index=counts.index(default), key=f"cb_count_{project_id}",
                         help="Claude can write only so much in one answer. Fewer chapters per answer means more "
                              "rounds but less chance that Claude stops halfway.")
    ids = _batch_ids(ctx, project_id, count)
    with session_scope(ctx.session_factory) as session:
        request = qb.chapters_request(session, project_id, ids)
    st.markdown(f"**Copy this prompt into Claude** ({left} chapter(s) left)")
    st.caption(COPY_HELP + " If Claude stops partway, paste what you have: the app keeps it and asks for the rest.")
    st.code(format_prompt_for_copy(request), language=None, wrap_lines=True, height=220)
    answer = draft_text_area(ctx, "Paste Claude's answer here", key="cb_write_answer",
                             scope=f"cb-write:{project_id}", height=260)
    if st.button("Save these chapters", type="primary", key="cb_write_save"):
        try:
            with session_scope(ctx.session_factory) as session:
                result = qb.apply_chapters(session, project_id, ids, request, answer)
        except (qb.QuickBookError, bf.FactoryError, ms.ManuscriptError) as exc:
            st.error(f"Nothing was saved. {exc}")
            return
        forget(ctx, "cb_write_answer", f"cb-write:{project_id}")
        st.session_state.pop(f"cb_ids_{project_id}", None)
        st.session_state["cb_batch"] = result
        st.rerun()


def _checked_before_next(ctx: AppContext, project_id: str) -> bool:
    """The writing check on the chapters written so far. Fix them now, or say you'll fix them later."""
    st.markdown("**Check before you continue**")
    flagged = render_writing_check(ctx, project_id, prefix=f"cb_wc_{project_id}")
    if not flagged:
        return True
    return st.checkbox("Write the next chapters first; I'll fix these before I approve the text",
                       key=f"cb_wc_later_{project_id}")


def _show_batch(result: qb.ChapterBatchResult) -> None:
    if result.saved:
        st.success("Saved: " + ", ".join(f"'{theme.md(t)}'" for t in result.saved) + ".")
    for title in result.cut_off:
        st.warning(f"'{theme.md(title)}' stopped partway. What Claude wrote is kept, and the next prompt asks for the rest of it.")
    for title in result.missing:
        st.warning(f"'{theme.md(title)}' was not in the answer. It is in the next prompt again.")
    for title, reason in result.refused:
        st.error(f"'{theme.md(title)}' was not saved: {theme.no_images(reason)}")
    for warning in result.warnings:
        st.warning(theme.no_images(warning))


def _write_with_ollama(ctx: AppContext, project_id: str, left: int) -> None:
    try:
        provider = _provider(ctx, OLLAMA)
    except ProviderError as exc:
        st.error(str(exc))
        return
    total = ChapterTotals()
    bar = st.progress(0.0, text="Starting…")
    for n in range(left):
        with session_scope(ctx.session_factory) as session:
            ids = qb.next_chapter_ids(session, project_id, 1)
            if not ids or ids[0] in total.tried:
                break
            request = qb.chapters_request(session, project_id, ids)
        total.tried.add(ids[0])
        bar.progress(n / left, text=f"Writing chapter {n + 1} of {left}…")
        try:
            result = provider.generate(request)
            with session_scope(ctx.session_factory) as session:
                batch = qb.apply_chapters(session, project_id, ids, request, result.text, provider=OLLAMA,
                                          model=result.model)
        except (ProviderError, qb.QuickBookError, bf.FactoryError, ms.ManuscriptError) as exc:
            _fail(f"Ollama stopped: {exc}")
            return
        total.add(batch)
        if not batch.saved:
            break
    st.session_state["cb_batch"] = total.result
    st.rerun()


def _write_with_openrouter(ctx: AppContext, project_id: str, left: int) -> None:
    """One chapter per press, so every request (and every paid one) is the owner's own decision."""
    with session_scope(ctx.session_factory) as session:
        ids = qb.next_chapter_ids(session, project_id, 1)
        if not ids:
            return
        request = qb.chapters_request(session, project_id, ids)
    st.caption(f"{left} chapter(s) left. OpenRouter writes one chapter each time you press the button.")
    outcome = orp.render_run(ctx, orr.Task.WRITING, request, key="cb_write_openrouter",
                             label="Write the next chapter with OpenRouter")
    if outcome is None:
        return
    try:
        with session_scope(ctx.session_factory) as session:
            batch = qb.apply_chapters(session, project_id, ids, request, outcome.result.text, provider=OPENROUTER,
                                      model=outcome.result.model)
    except (qb.QuickBookError, bf.FactoryError, ms.ManuscriptError) as exc:
        st.error(f"Nothing was saved. {exc}")
        return
    st.session_state["cb_batch"] = batch
    st.rerun()


class ChapterTotals:
    def __init__(self) -> None:
        self.result = qb.ChapterBatchResult()
        self.tried: set[int] = set()

    def add(self, batch: qb.ChapterBatchResult) -> None:
        for name in ("saved", "refused", "missing", "cut_off", "warnings"):
            getattr(self.result, name).extend(getattr(batch, name))


# --- step 4 ----------------------------------------------------------------------------------

def _step_approve(ctx: AppContext, project_id: str, progress: qb.BookProgress) -> None:
    st.subheader("4. Read and approve the text")
    if progress.text_changed_since_approval:
        st.info("A chapter changed after you approved the text. Read it again and approve the new text.")
    with session_scope(ctx.session_factory) as session:
        problems = qb.chapter_problems(session, project_id)
        project = bf.get_project(session, project_id)
        chapters = [(c.position, c.title, (ms.latest_revision(session, c.id).content
                                           if ms.latest_revision(session, c.id) else ""))
                    for c in project.manuscript.chapters]
    st.caption(f"{theme.md(progress.title)} · {progress.words:,} words · {progress.chapters_total} chapters. "
               "Read it before you approve: you are the author. Fix any chapter in the Manuscript Editor.")
    full = f"# {progress.title}\n\n" + "\n\n".join(text for _, _, text in chapters)
    st.download_button("Download the text to read (Markdown)", full, file_name="book-text.md",
                       mime="text/markdown", key="cb_text_dl", icon=":material/download:")
    for n, title, text in chapters:
        with st.expander(f"{n}. {title}"):
            st.markdown(theme.no_images(text))
    if problems:
        st.error("These chapters need fixing before you can approve the text:")
        for _, title, details in problems:
            st.markdown(f"- **{theme.md(title)}**: " + theme.no_images("; ".join(details)))
        _redo_chapters(ctx, project_id, problems)
        _go("manuscript-editor", "Or fix them by hand in the Manuscript Editor")
        return
    with session_scope(ctx.session_factory) as session:
        crafted = cr.stored(session, project_id)
    if crafted is not None:
        if crafted.kind == "childrens":
            pictures_panel.render_pictures(ctx, project_id, prefix="cb_pic")
            st.divider()
        st.markdown("**Edit and score**")
        made = editorial_panel.report_of(ctx, project_id)
        editorial_panel.render_summary(made)
        editorial_panel.render_details(ctx, project_id, made, prefix="cb_er")
        editorial_panel.render_editing(ctx, project_id, made, prefix="cb_er")
        st.divider()
        if made.score.critical:
            st.warning("Serious problems are still open. You can approve the text now, but the app won't call the book ready for KDP until they are fixed.")
    st.markdown("**Writing check**")
    flagged = render_writing_check(ctx, project_id, prefix=f"cb_wc4_{project_id}")
    kept = True
    if flagged:
        kept = st.checkbox(f"I keep the remaining {flagged} flagged sentence(s) on purpose; I'll verify each with a "
                           "source in Quality Control", key="cb_keep_flags")
    confirmed = st.checkbox("I have read the book and I'm happy with the text", key="cb_confirm")
    if st.button("Approve the text", type="primary", key="cb_approve", disabled=not (confirmed and kept)):
        try:
            with session_scope(ctx.session_factory) as session:
                version = qb.approve_text(session, project_id, confirmed=confirmed, flags_acknowledged=kept)
                no = version.version_no
        except (qb.QuickBookError, ms.ManuscriptError) as exc:
            st.error(str(exc))
        else:
            _flash(f"Text approved as version {no}. Next, make the book files.")


def _redo_chapters(ctx: AppContext, project_id: str, problems: list[tuple[int, str, list[str]]]) -> None:
    """Ask Claude again for chapters that failed a check (most often: the answer was far too short)."""
    st.markdown("**Ask Claude for these chapters again**")
    with session_scope(ctx.session_factory) as session:
        chapters = {c.id: c for c in bf.get_project(session, project_id).manuscript.chapters}
        target = max((chapters[cid].target_words or 0) for cid, _, _ in problems)
    redo = {cid: details for cid, _, details in problems}
    left = len(redo)
    default = min(qb.chapters_per_answer(target), left)
    counts = list(range(1, min(qb.most_per_answer(target), left) + 1))
    count = st.selectbox("Chapters per answer", counts, index=counts.index(default), key=f"cb_redo_count_{project_id}",
                         help="If Claude's chapters keep coming back too short, ask for fewer chapters per answer.")
    ids = [cid for cid, _, _ in problems][:count]
    with session_scope(ctx.session_factory) as session:
        request = qb.chapters_request(session, project_id, ids, redo=redo)
    if orp.is_ready(ctx):
        with st.expander("Or let OpenRouter write the first of these chapters again", icon=":material/smart_toy:"):
            with session_scope(ctx.session_factory) as session:
                one = qb.chapters_request(session, project_id, ids[:1], redo=redo)
            outcome = orp.render_run(ctx, orr.Task.WRITING, one, key="cb_redo_openrouter",
                                     label="Write it again with OpenRouter")
            if outcome is not None:
                try:
                    with session_scope(ctx.session_factory) as session:
                        result = qb.apply_chapters(session, project_id, ids[:1], one, outcome.result.text,
                                                   provider=OPENROUTER, model=outcome.result.model, replace=True)
                except (qb.QuickBookError, bf.FactoryError, ms.ManuscriptError) as exc:
                    st.error(f"Nothing was saved. {exc}")
                else:
                    st.session_state["cb_batch"] = result
                    st.rerun()
    st.caption(COPY_HELP + " The new text replaces the old text of these chapters.")
    st.code(format_prompt_for_copy(request), language=None, wrap_lines=True, height=220)
    answer = draft_text_area(ctx, "Paste Claude's new answer here", key="cb_redo_answer",
                             scope=f"cb-redo:{project_id}", height=220)
    if st.button("Save the new text", type="primary", key="cb_redo_save"):
        try:
            with session_scope(ctx.session_factory) as session:
                result = qb.apply_chapters(session, project_id, ids, request, answer, replace=True)
        except (qb.QuickBookError, bf.FactoryError, ms.ManuscriptError) as exc:
            st.error(f"Nothing was saved. {exc}")
            return
        forget(ctx, "cb_redo_answer", f"cb-redo:{project_id}")
        st.session_state["cb_batch"] = result
        st.rerun()


# --- step 5 ----------------------------------------------------------------------------------

def _files_form(ctx: AppContext, project_id: str) -> kept_form.Form:
    """The boxes of step 5: as this book's files were last made, or the app's own suggestions."""
    with session_scope(ctx.session_factory) as session:
        saved = qb.last_choices(session, project_id)
        spec = prod.load_spec(session)
        styles = [s.key for s in qb.cover_styles(session, project_id)]
    return kept_form.open_form(
        ctx, kf.FILES + project_id, prefix="cb_f", save_label="Make the book files", saved=saved,
        choices={"colors": list(SETS), "style": styles,
                 "trim": [t.key for t in spec.trim_sizes], "paper": [p for p in PaperType if p in spec.paper], "layout": list(layouts.LAYOUTS)})


def _step_files(ctx: AppContext, project_id: str, form: kept_form.Form) -> None:
    st.subheader("5. Make the cover and book files")
    st.caption("This makes the paperback interior PDF, the full cover PDF, the Kindle eBook (EPUB), the Kindle "
               "cover picture and a Word file. You can fine-tune any of them later in Cover Studio.")
    with session_scope(ctx.session_factory) as session:
        spec = prod.load_spec(session)
        styles = {s.key: s.label for s in qb.cover_styles(session, project_id)}
        with_picture = book_pictures.pictures(session, project_id)
        pages = {c.id: f"{c.position}. {c.title}" for c in bf.get_project(session, project_id).manuscript.chapters if c.id in with_picture}
    trims = [t.key for t in spec.trim_sizes]
    trim_labels = {t.key: t.label for t in spec.trim_sizes}
    papers = [p for p in PaperType if p in spec.paper]
    form.notice()
    author = st.text_input("Author name on the cover", form["author"], max_chars=120,
                           help="Your name or a pen name.", **form.box("author"))
    colors = st.selectbox("Cover colors", list(SETS), format_func=lambda k: SETS[k].label,
                          **form.pick("colors", list(SETS)))
    _cover_pictures(ctx, project_id, colors, author)
    style = st.radio("Cover design", list(styles), format_func=styles.get,
                     help="The plain designs have colors of their own.", **form.pick("style", list(styles)))
    cover_page = None
    if style == qb.FROM_THE_BOOK:
        cover_page = st.selectbox("Which picture goes on the cover?", list(pages), format_func=pages.get, key="cb_cover_page")
    cols = st.columns(2)
    trim = cols[0].selectbox("Paperback size", trims, format_func=trim_labels.get,
                             **form.pick("trim", trims))
    paper = cols[1].selectbox("Paper", papers, format_func=PAPER_TYPE_LABELS.get,
                              **form.pick("paper", papers))
    design = st.selectbox("Page design", list(layouts.LAYOUTS), format_func=lambda k: layouts.LAYOUTS[k].label, **form.pick("layout", list(layouts.LAYOUTS)))
    st.caption(layouts.LAYOUTS[design].hint)
    back_text = st.text_area("Back cover text", form["back"], max_chars=2000, height=150, **form.box("back"))
    if st.button("Make the book files", type="primary", key="cb_make", icon=":material/menu_book:"):
        try:
            with st.spinner("Laying out the book, cover and eBook…"):
                with session_scope(ctx.session_factory) as session:
                    build = qb.make_files(session, ctx.settings.resolved_data_dir, project_id, author=author,
                                          style_key=style, colors=colors, back_text=back_text, trim_key=trim, paper=paper,
                                          layout_key=design, cover_page=cover_page)
                    pages = build.page_count
                    form.saved(session)
        except qb.QuickBookError as exc:
            st.error(str(exc))
        else:
            _flash(f"Book files ready: {pages} pages.")
    form.status()


@st.cache_data(max_entries=60, show_spinner=False)
def _cover_png(title: str, subtitle: str | None, author: str, art: str, colors: str) -> bytes:
    design = CoverDesign(title=title, subtitle=subtitle, author=author, art=art, color_set=colors,
                         art_seed=qb.cover_seed(title))
    return preview_png(design, get_family("vera"), DEFAULT_SPEC, 6, 9, width_px=320)


def _cover_pictures(ctx: AppContext, project_id: str, colors: str, author: str) -> None:
    """The drawn cover designs with this book's own title on them."""
    with session_scope(ctx.session_factory) as session:
        version = ms.latest_version(session, bf.get_project(session, project_id).manuscript.id)
        title, subtitle = version.title, version.subtitle
    drawn = [s for s in qb.COVER_STYLES if s.art]
    with st.container(key="kdp_grid_cb_covers"):  # two per row on a phone (theme.CSS)
        for start in range(0, len(drawn), 3):
            for column, style in zip(st.columns(3), drawn[start:start + 3]):
                column.image(_cover_png(title, subtitle, " ".join(author.split()) or "Author name", style.art, colors),
                             caption=style.label, width="stretch")


def _downloads(ctx: AppContext, project_id: str) -> None:
    root = ctx.settings.resolved_data_dir
    with session_scope(ctx.session_factory) as session:
        progress = qb.progress(session, project_id)
        version = ms.latest_version(session, bf.get_project(session, project_id).manuscript.id)
        build = prod.latest_build(session, version.id)
        files = []
        for role in prod.BUILD_ROLES:
            asset = prod.build_files(build).get(role)
            if asset is None:
                continue
            try:
                files.append((role, asset.filename, asset.media_type, prod.read_asset(root, asset)))
            except prod.ProductionError:
                files.append((role, asset.filename, asset.media_type, None))
        pages = build.page_count
    st.markdown(f"#### {theme.md(progress.title)} · {pages} pages")
    for role, filename, mime, data in files:
        cols = st.columns([3, 1])
        cols[0].markdown(f"**{ASSET_KIND_LABELS[role]}**  \n`{filename}`")
        if data is None:
            cols[1].error("Missing")
        else:
            cols[1].download_button("Download", data, file_name=filename, mime=mime, key=f"cb_dl_{role.value}")


# --- step 6 ----------------------------------------------------------------------------------

def _step_done(ctx: AppContext, project_id: str) -> None:
    st.subheader("6. Your book files are ready")
    _downloads(ctx, project_id)
    form = _files_form(ctx, project_id)
    with st.expander("Make the files again (new cover style, author name or size)", expanded=form.put_back):
        _step_files(ctx, project_id, form)
    st.divider()
    with session_scope(ctx.session_factory) as session:
        crafted = cr.stored(session, project_id) is not None
    if crafted:
        made = editorial_panel.report_of(ctx, project_id)
        editorial_panel.render_summary(made)
        editorial_panel.render_details(ctx, project_id, made, prefix="cb_done")
        _go("edit-and-score", "Edit the text further")
    st.markdown("#### Before you publish on KDP")
    with session_scope(ctx.session_factory) as session:
        gate = qc.readiness(session, project_id)
    if gate.ready:
        st.success("All checks are done. Approve the book with your password in the Publishing Manager, then follow "
                   "its KDP steps.")
    else:
        st.caption("These checks protect your KDP account. Do them in this order:")
        for reason in gate.reasons:
            st.markdown(f"- {theme.no_images(reason)}")
    _go("originality-guard", "1. Originality Guard: run and review the originality check")
    _go("quality-control", "2. Quality Control: run and review the quality checks")
    _go("kdp-listing-builder", "3. KDP Listing Builder: description, keywords and categories")
    _go("publishing-manager", "4. Publishing Manager: approve with your password and follow the KDP steps")
    st.caption("The app never uploads to KDP. You upload the files yourself after your approval.")
