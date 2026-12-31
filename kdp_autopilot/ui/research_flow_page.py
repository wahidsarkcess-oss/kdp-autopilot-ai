"""The guided "Research a niche" page: eight steps from a research objective to the exported report.

UI only. Each step reuses the same controls and services as the Market Scanner, Opportunities and Research
Library pages, so a niche researched here looks the same everywhere else. Progress is saved per niche.
"""

from __future__ import annotations

import hashlib

import streamlit as st
from pydantic import ValidationError

from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import BSR_STORE_LABELS, RELEVANCE_LABELS
from kdp_autopilot.makers.designed import own
from kdp_autopilot.makers.designed.plans import preset_for
from kdp_autopilot.research.classify import product_group
from kdp_autopilot.research.marketplaces import DEFAULT_MARKETPLACE
from kdp_autopilot.services import opportunities, research
from kdp_autopilot.services import research_flow as flow
from kdp_autopilot.services.bootstrap import AppContext
from kdp_autopilot.ui import theme
from kdp_autopilot.ui.designed_journal_page import PRESET_NEXT, READERS_NEXT
from kdp_autopilot.ui.maker_pages import NEW_BOOK
from kdp_autopilot.ui.research_pages import (
    COMPLIANCE_NOTE,
    MARKETPLACE_OPTIONS,
    _add_competitor_form,
    _bestseller_paste,
    _competitor_list,
    _csv_import,
    _flash,
    _niche_profile_form,
    _show_flash,
    _show_result,
    _store_label,
    _validation_message,
    report_downloads,
)

NEW = 0  # the niche picker's "start a new niche" choice
STORE_BY_LABEL = {label: store for store, label in BSR_STORE_LABELS.items()}


def render_research_flow(ctx: AppContext) -> None:
    st.title("Research a niche")
    st.caption("A guided path through the research, one step at a time. Your place is saved, so you can stop and "
               "come back. " + COMPLIANCE_NOTE)
    _show_flash()
    niche_id = _pick_niche(ctx)
    if niche_id == NEW:
        theme.stepper(flow.STEPS, 0, set())
        _step_objective(ctx, None, None)
        return
    with session_scope(ctx.session_factory) as session:
        state = flow.load_flow(session, niche_id)
    theme.stepper(flow.STEPS, state.step, state.done)
    st.progress(state.progress, text=f"{len(state.done)} of {len(flow.STEPS)} steps done")
    st.subheader(f"Step {state.step + 1}: {flow.STEPS[state.step]}")
    st.caption(flow.STEP_HELP[state.step])
    [_step_objective, _step_store, _step_import, _step_review, _step_sort, _step_fill, _step_analysis,
     _step_export][state.step](ctx, niche_id, state)
    _back_and_restart(ctx, state)


def _pick_niche(ctx: AppContext) -> int:
    pending = st.session_state.pop("flow_pending_niche", None)
    if pending is not None:
        st.session_state["flow_niche"] = pending
    with session_scope(ctx.session_factory) as session:
        names = {n.id: n.name for n in research.list_niches(session)}
    if st.session_state.get("flow_niche") not in (None, NEW, *names):
        st.session_state["flow_niche"] = NEW  # the niche was deleted elsewhere
    return st.selectbox("Niche you are researching", [NEW, *names], key="flow_niche",
                        format_func=lambda nid: "Start a new niche" if nid == NEW else names[nid],
                        help="Pick a niche to carry on where you stopped, or start a new one.")


def _next(ctx: AppContext, state: flow.FlowState, message: str) -> None:
    with session_scope(ctx.session_factory) as session:
        flow.finish_step(session, state, state.step)
    _flash(message)


def _back_and_restart(ctx: AppContext, state: flow.FlowState) -> None:
    st.divider()
    c1, c2 = st.columns(2)
    if state.step > 0 and c1.button("Back a step", icon=":material/arrow_back:", key="flow_back"):
        with session_scope(ctx.session_factory) as session:
            flow.go_to(session, state, state.step - 1)
        st.rerun()
    jump = c2.selectbox("Go to a step", range(len(flow.STEPS)), index=state.step, key=f"flow_jump_{state.step}",
                        format_func=lambda i: f"{i + 1}. {flow.STEPS[i]}" + (" (done)" if i in state.done else ""),
                        help="Steps can be done again at any time. Nothing you saved is lost.")
    if jump != state.step:
        with session_scope(ctx.session_factory) as session:
            flow.go_to(session, state, jump)
        st.rerun()
    with st.expander("Start this path again", icon=":material/restart_alt:"):
        st.caption("Clears the ticks on this page only. Your books, classes, scores and notes stay saved.")
        if st.button("Start again from step 1", key="flow_reset"):
            with session_scope(ctx.session_factory) as session:
                flow.reset_flow(session, state.niche_id)
            _flash("Started the path again. Everything you saved is still there.")


# --- Step 1 -----------------------------------------------------------------------------

def _step_objective(ctx: AppContext, niche_id: int | None, state: flow.FlowState | None) -> None:
    if niche_id is None:
        st.subheader("Step 1: Objective")
        st.caption(flow.STEP_HELP[0])
    current = state.objective if state else None
    keys = list(flow.OBJECTIVES)
    objective = st.radio("Why are you researching?", keys, index=keys.index(current) if current in keys else 0,
                         format_func=flow.OBJECTIVES.get, key=f"flow_objective_{niche_id}",
                         help="This is kept with the niche so you remember why you started. It does not change "
                              "the score.")
    if niche_id is None:
        name = st.text_input("Name the niche", max_chars=200, key="flow_new_name",
                             placeholder="e.g. Animal coloring books for kids",
                             help="A short name you will recognise later, 2 to 200 characters.")
        if st.button("Create the niche and continue", type="primary", icon=":material/arrow_forward:"):
            if len(name.strip()) < 2:
                st.warning("Type a name for the niche (at least 2 characters).")
                return
            try:
                with session_scope(ctx.session_factory) as session:
                    niche = research.create_niche(session, name)
                    new_state = flow.FlowState(niche.id, objective)
                    flow.finish_step(session, new_state, 0)
                    new_id = niche.id
            except research.ResearchError as exc:
                st.error(str(exc))
                return
            st.session_state["flow_pending_niche"] = new_id
            _flash(f"Created the niche '{name.strip()}'. Next, pick the Amazon store and category.")
        return
    if st.button("Save and continue", type="primary", icon=":material/arrow_forward:", key="flow_obj_next"):
        state.objective = objective
        _next(ctx, state, "Saved your objective.")


# --- Step 2 -----------------------------------------------------------------------------

def _step_store(ctx: AppContext, niche_id: int, state: flow.FlowState) -> None:
    with session_scope(ctx.session_factory) as session:
        niche = research.get_niche(session, niche_id)
        store = niche.marketplace or DEFAULT_MARKETPLACE
        values = (niche.category_name, niche.product_type, niche.subject, niche.audience, niche.keywords)
        has_books = bool(niche.competitors)
    with st.form(f"flow_store_{niche_id}"):
        c1, c2 = st.columns(2)
        new_store = c1.selectbox("Amazon store", MARKETPLACE_OPTIONS, index=MARKETPLACE_OPTIONS.index(store),
                                 format_func=_store_label, disabled=has_books,
                                 help="The Amazon site whose best-seller list you will copy. Prices stay in its "
                                      "currency and are never converted. Can only change before books are added.")
        category = c2.text_input("Amazon category", value=values[0] or "", max_chars=300,
                                 placeholder="e.g. Books > Children's Books > Activities",
                                 help="The category of the Best Sellers list, as Amazon shows it at the top")
        st.markdown("**The book you plan to make** (used to sort competitors)")
        c3, c4, c5 = st.columns(3)
        product_type = c3.text_input("Kind of book", value=values[1] or "", max_chars=100,
                                     placeholder="e.g. coloring book",
                                     help="For example coloring book, puzzle book, journal, planner, workbook")
        subject = c4.text_input("Subject", value=values[2] or "", max_chars=200, placeholder="e.g. animals",
                                help="What the book is about. Separate more than one with commas")
        audience = c5.text_input("Audience", value=values[3] or "", max_chars=100, placeholder="e.g. kids",
                                 help="kids, teens or adults")
        keywords = st.text_input("Extra words for the subject (optional)", value=values[4] or "", max_chars=500,
                                 placeholder="e.g. farm, safari, pets")
        submitted = st.form_submit_button("Save and continue", type="primary")
    if not submitted:
        return
    if not product_type.strip() and not subject.strip():
        st.warning("Type at least the kind of book or the subject, so the app can sort competitors in step 5.")
        return
    try:
        with session_scope(ctx.session_factory) as session:
            research.update_niche_market(session, niche_id, marketplace=new_store, category_name=category)
            research.update_niche_profile(session, niche_id, product_type=product_type, subject=subject,
                                          audience=audience, keywords=keywords)
    except research.ResearchError as exc:
        st.error(str(exc))
        return
    _next(ctx, state, "Saved the store, category and planned book. Next, bring in the books.")


# --- Step 3 -----------------------------------------------------------------------------

def _step_import(ctx: AppContext, niche_id: int, state: flow.FlowState) -> None:
    count = _book_count(ctx, niche_id)
    st.markdown(f"This niche has **{count} book{'s' if count != 1 else ''}** so far.")
    paste_tab, csv_tab, add_tab = st.tabs(["Paste a best-seller list", "Import a CSV file", "Type a book in"])
    with paste_tab:
        _bestseller_paste(ctx, niche_id)
    with csv_tab:
        _csv_import(ctx, niche_id)
    with add_tab:
        _add_competitor_form(ctx, niche_id)
    if st.button("I've added the books, continue", type="primary", icon=":material/arrow_forward:",
                 key="flow_import_next"):
        if _book_count(ctx, niche_id) == 0:
            st.warning("Add at least one book first: paste a list, import a CSV file or type a book in.")
            return
        _next(ctx, state, "Next, check the books the app read.")


def _book_count(ctx: AppContext, niche_id: int) -> int:
    with session_scope(ctx.session_factory) as session:
        return len(research.list_competitors(session, niche_id))


# --- Step 4 -----------------------------------------------------------------------------

def _step_review(ctx: AppContext, niche_id: int, state: flow.FlowState) -> None:
    with session_scope(ctx.session_factory) as session:
        checks = flow.review_books(session, niche_id)
    if not checks:
        st.info("No books yet. Go back a step to add some.")
        return
    with_gaps = sum(1 for c in checks if c.problems)
    st.markdown(f"**{len(checks)} books**, {with_gaps} with something missing. Missing values are fine: they "
                "stay unknown and are never guessed. Ranks and prices can be added in step 6.")
    st.dataframe([{"Title": c.title, "Missing": ", ".join(c.problems) or "nothing"} for c in checks],
                 hide_index=True, width="stretch")
    with st.expander("Remove a book that was read wrongly", icon=":material/delete:"):
        titles = {c.competitor_id: c.title for c in checks}
        chosen = st.selectbox("Book", list(titles), format_func=titles.get, key="flow_remove_pick")
        confirm = st.checkbox("Yes, remove this book and its history", key="flow_remove_ok")
        if st.button("Remove the book", disabled=not confirm, key="flow_remove"):
            with session_scope(ctx.session_factory) as session:
                research.delete_competitor(session, chosen)
            _flash(f"Removed '{titles[chosen]}'.")
    if st.button("The books look right, continue", type="primary", icon=":material/arrow_forward:",
                 key="flow_review_next"):
        _next(ctx, state, "Next, sort the competitors.")


# --- Step 5 -----------------------------------------------------------------------------

def _step_sort(ctx: AppContext, niche_id: int, state: flow.FlowState) -> None:
    with session_scope(ctx.session_factory) as session:
        books = research.list_competitors(session, niche_id)
        counts = {label: sum(1 for b in books if b.relevance == rel) for rel, label in RELEVANCE_LABELS.items()}
        unsorted = sum(1 for b in books if b.relevance is None)
    shown = ", ".join(f"{label} {n}" for label, n in counts.items())
    st.markdown(f"Classes now: {shown}" + (f", not sorted {unsorted}" if unsorted else "") + ".")
    _niche_profile_form(ctx, niche_id, expanded=unsorted == len(books))
    _competitor_list(ctx, niche_id)
    if st.button("The classes look right, continue", type="primary", icon=":material/arrow_forward:",
                 key="flow_sort_next"):
        if books and unsorted == len(books):
            st.warning("None of the books is sorted yet. Describe your planned book above and press "
                       "Save and sort competitors, or go on without classes (every book then counts).")
            if not st.session_state.get("flow_sort_ok"):
                st.session_state["flow_sort_ok"] = True
                return
        _next(ctx, state, "Next, add any missing ranks and prices.")


# --- Step 6 -----------------------------------------------------------------------------

def _step_fill(ctx: AppContext, niche_id: int, state: flow.FlowState) -> None:
    with session_scope(ctx.session_factory) as session:
        rows = [{"ID": c.id, "List #": c.list_position, "Title": c.title,
                 "Class": RELEVANCE_LABELS[c.relevance] if c.relevance else None,
                 "Format": c.book_format.value.title() if c.book_format else None,
                 "Best Sellers Rank": c.best_sellers_rank,
                 "Rank in": BSR_STORE_LABELS[c.bsr_store] if c.bsr_store else None,
                 "Price": None if c.price_cents is None else c.price_cents / 100,
                 "_has_rank": c.best_sellers_rank is not None, "_has_price": c.price_cents is not None}
                for c in flow.missing_market(session, niche_id)]
        currency = research.get_niche(session, niche_id).marketplace or DEFAULT_MARKETPLACE
    if not rows:
        st.success("Every competing book has a rank and a price.")
    else:
        st.markdown(f"**{len(rows)} competing books** are missing a rank or a price. Open each one on Amazon and copy "
                    "the **Best Sellers Rank** from its Product details. Leave a cell empty if you don't know it.")
        visible = [{k: v for k, v in r.items() if not k.startswith("_")} for r in rows]
        key = "flow_fill_" + hashlib.sha256(repr(visible).encode()).hexdigest()[:12]
        edited = st.data_editor(
            visible, hide_index=True, width="stretch", key=key, num_rows="fixed",
            disabled=["ID", "List #", "Title", "Class", "Format"],
            column_config={
                "Best Sellers Rank": st.column_config.NumberColumn(
                    "Best Sellers Rank", min_value=1, step=1, format="%d",
                    help="The number after 'Best Sellers Rank: #' on the book's page. Not the list position."),
                "Rank in": st.column_config.SelectboxColumn(
                    "Rank in", options=list(STORE_BY_LABEL),
                    help="Books for print books, Kindle Store for ebooks, Audible for audiobooks. Left empty, "
                         "it follows the book's format."),
                "Price": st.column_config.NumberColumn(
                    "Price", min_value=0.0, step=0.01, format="%.2f",
                    help=f"In the store's own currency ({_store_label(currency)}). Never converted."),
            },
        )
        edited_rows = edited.to_dict(orient="records") if hasattr(edited, "to_dict") else list(edited)
        before = {r["ID"]: r for r in rows}
        todo = []
        for r in edited_rows:
            old = before[r["ID"]]
            rank = _number(r.get("Best Sellers Rank")) if not old["_has_rank"] else None
            price = _number(r.get("Price"), whole=False) if not old["_has_price"] else None
            if rank is not None or price is not None:
                todo.append((r["ID"], rank, STORE_BY_LABEL.get(r.get("Rank in")), price))
        if todo and st.button(f"Save {len(todo)} book{'s' if len(todo) != 1 else ''}", key="flow_fill_save",
                              icon=":material/save:"):
            saved, errors = 0, []
            with session_scope(ctx.session_factory) as session:
                for comp_id, rank, store, price in todo:
                    try:
                        if research.fill_missing_market(session, comp_id, best_sellers_rank=rank, bsr_store=store,
                                                        price=price):
                            saved += 1
                    except ValidationError as exc:
                        errors.append(f"{before[comp_id]['Title']}: {_validation_message(exc)}")
            if errors:
                st.error("Some values were not saved:\n\n" + "\n".join(f"- {e}" for e in errors))
            else:
                _flash(f"Saved ranks or prices for {saved} book(s).")
        st.caption("Only empty values are filled here. To change a value that was already recorded, add a new "
                   "observation of the book on the Market Scanner, so the history keeps both.")
    if st.button("Continue to the analysis", type="primary", icon=":material/arrow_forward:", key="flow_fill_next"):
        _next(ctx, state, "Next, score the niche.")


def _number(value, *, whole: bool = True):
    if value is None or value != value:  # empty or NaN
        return None
    return int(value) if whole else round(float(value), 2)


# --- Step 7 -----------------------------------------------------------------------------

def _step_analysis(ctx: AppContext, niche_id: int, state: flow.FlowState) -> None:
    if st.button("Score this niche now", icon=":material/calculate:", key="flow_score"):
        with session_scope(ctx.session_factory) as session:
            opportunities.run_scoring(session, niche_id)
        st.toast("Scored.")
    with session_scope(ctx.session_factory) as session:
        latest = opportunities.latest_score(session, niche_id)
        result = opportunities.load_result(latest) if latest else None
    if result is None:
        st.info("Press Score this niche now to see the verdict.")
    else:
        _show_result(ctx, niche_id, result)
        theme.link("opportunities", "See your research notes on Opportunities", icon=":material/insights:")
    if st.button("Continue to the report", type="primary", icon=":material/arrow_forward:",
                 key="flow_analysis_next", disabled=result is None,
                 help=None if result else "Score the niche first"):
        _next(ctx, state, "Last step: save or export the report.")


# --- Step 8 -----------------------------------------------------------------------------

def _step_export(ctx: AppContext, niche_id: int, state: flow.FlowState) -> None:
    st.markdown("Everything is already saved in the app. Download the report to keep a copy or share it.")
    report_downloads(ctx, niche_id)
    _designed_journal_link(ctx, niche_id)
    if 7 in state.done and state.complete:
        st.success("This research is complete. Come back after you paste the list again to see what changed.")
        theme.link("research-dashboard", "Open the Research Dashboard", icon=":material/dashboard:")
    elif st.button("Mark this research complete", type="primary", icon=":material/check:", key="flow_finish"):
        with session_scope(ctx.session_factory) as session:
            flow.finish_step(session, state, 7, advance=False)
            missing = [flow.STEPS[i] for i in range(len(flow.STEPS)) if i not in state.done]
        _flash("Research saved." + (f" Steps not done yet: {', '.join(missing)}." if missing else ""))


def _designed_journal_link(ctx: AppContext, niche_id: int) -> None:
    """When the niche is a journal or planner, one button opens the maker: on the ready-made journal for these readers,
    or with the niche's own readers and subject filled in."""
    with session_scope(ctx.session_factory) as session:
        niche = research.get_niche(session, niche_id)
        audience, subject = (niche.audience or "").strip(), (niche.subject or "").strip()
        texts = (niche.name, niche.description, niche.product_type, niche.subject, niche.audience, niche.keywords)
        group = product_group(" ".join(t for t in (niche.product_type, niche.name) if t))
    if group not in ("journal", "planner"):
        return
    ready = preset_for(*texts)
    if ready is not None:
        st.info(f"The app has a ready-made designed journal for these readers: **{ready.label}**. It is a start, not a "
                "sign that the niche will sell: go by your own research above.")
        label = f"Make a journal for {ready.label[0].lower()}{ready.label[1:]}"
    else:
        st.info("The app can make a designed journal, log book or planner for these readers. It is a start, not a sign that "
                "the niche will sell: go by your own research above.")
        label = "Make a journal for this niche"
    nav = st.session_state.get("_nav_pages") or {}
    if "journal-maker" not in nav:
        st.caption("Open it on the Journal and planner page.")
    elif st.button(label, key="flow_designed_journal", icon=":material/menu_book:"):
        if ready is None:
            st.session_state[READERS_NEXT] = (audience[:own.READERS], subject[:own.TOPIC])
        st.session_state[PRESET_NEXT] = ready.key if ready else own.KEY
        st.session_state["jr_select_next"] = NEW_BOOK
        st.switch_page(nav["journal-maker"])
