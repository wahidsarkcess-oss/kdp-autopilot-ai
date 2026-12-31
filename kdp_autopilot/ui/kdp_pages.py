"""Phase 6 pages: KDP Listing Builder and Publishing Manager.

UI only. Every control calls a service in ``kdp_autopilot.services``. Nothing
on these pages contacts Amazon or KDP; the KDP address is shown for the owner
to open themselves.
"""

from __future__ import annotations

import json
from datetime import date

import streamlit as st
from pydantic import ValidationError

from kdp_autopilot import cloud_sync
from kdp_autopilot.db.models import ManuscriptVersion, Project
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import (
    AI_DISCLOSURE_SHORT,
    PUBLICATION_FORMAT_LABELS,
    PUBLICATION_STATUS_LABELS,
    CheckStatus,
    KindleRoyaltyPlan,
    PublicationFormat,
    PublicationStatus,
)
from kdp_autopilot.listing.model import RIGHTS_CHECKLIST, ListingData, ai_checklist
from kdp_autopilot.services import book_factory as bf
from kdp_autopilot.services import listing as lst
from kdp_autopilot.services import listing_ai
from kdp_autopilot.services import openrouter as orr
from kdp_autopilot.services import owner_auth as auth
from kdp_autopilot.services import publishing as pub
from kdp_autopilot.services import rules_age as ra
from kdp_autopilot.services.bootstrap import AppContext
from kdp_autopilot.ui import coloring_kdp_pages as ckp
from kdp_autopilot.ui import kdp_upload_panel, open_items, page_look_panel, readiness_panel
from kdp_autopilot.ui.drafts import draft_text_area, forget
from kdp_autopilot.ui.pages import STATUS_BADGE
from kdp_autopilot.ui.research_pages import (
    _flash,
    _show_flash,
    _validation_message,
    flash_listing_saved,
    keyword_boxes,
)
from kdp_autopilot.ui.rules_panel import rules_freshness
from kdp_autopilot.ui import openrouter_panel as orp
from kdp_autopilot.ui import listing_draft, theme

TOKEN_KEY = "owner_session_token"
NO_PUBLISH = ("This app never submits or publishes anything and never connects to Amazon or KDP. You upload the "
              "files and enter the details on KDP's website yourself.")


def _project_options(ctx: AppContext, *, approved_only: bool) -> list[tuple[str, str]]:
    with session_scope(ctx.session_factory) as session:
        options = []
        for p in bf.list_projects(session):
            if approved_only:
                if not (p.manuscript and p.manuscript.versions and any(v.locked_at for v in p.manuscript.versions)):
                    continue
            options.append((p.id, f"{p.working_title} · {PUBLICATION_STATUS_LABELS[p.status]}"))
    return options


def _has_projects(ctx: AppContext, *, approved_only: bool) -> bool:
    return bool(_project_options(ctx, approved_only=approved_only))


def _projects(ctx: AppContext, key: str, *, approved_only: bool) -> str | None:
    options = _project_options(ctx, approved_only=approved_only)
    if not options:
        return None
    names = dict(options)
    open_items.take_next(key, names)  # a button on another page chose this book
    return st.selectbox("Book project", [pid for pid, _ in options], key=key, format_func=names.get)


def _checks(checks) -> None:
    for c in checks:
        with st.container(border=True):
            st.markdown(f"**{c.name}** {STATUS_BADGE[c.status]}")
            st.caption(theme.no_images(c.detail))
            for item in c.evidence:
                st.markdown(f"- {theme.no_images(item)}")


# --- KDP Listing Builder -------------------------------------------------------------------

def render_listing_builder(ctx: AppContext) -> None:
    st.title("KDP Listing Builder")
    _show_flash()
    st.caption("Build the details you will enter on KDP: description, keywords, categories, reading age, prices "
               "and the rights and AI checklists. Every save is checked and kept as a version. " + NO_PUBLISH)
    kind = ckp.book_kind(ctx, "lb_kind", has_written=_has_projects(ctx, approved_only=True),
                         open_key=ckp.OPEN_BOOK_KEYS["kdp-listing-builder"])
    if kind != ckp.WRITTEN:
        ckp.render_coloring_listing(ctx, kind)
        _rules_editor(ctx)
        return
    project_id = _projects(ctx, "lb_project", approved_only=True)
    listing_draft.others_waiting(ctx, project_id)
    if project_id is None:
        st.info("No book has an approved manuscript version yet. Approve one in the Manuscript Editor first.")
        theme.link("create-book", "Easier: Create a book takes you there step by step", icon=":material/auto_stories:")
        _rules_editor(ctx)
        return
    root = ctx.settings.resolved_data_dir
    try:
        with session_scope(ctx.session_factory) as session:
            version = lst.approved_version(session, project_id)
            version_label = f"Version {version.version_no} · {version.word_count:,} words"
            version_id = version.id
            row = lst.listing_for_version(session, version.id)
            saved = None if row is None else {
                "data": lst.listing_data(row), "no": row.listing_no, "checks": lst.listing_checks(row),
                "status": CheckStatus(row.overall_status), "stale": lst.stale_reasons(session, row, root),
                "id": row.id}
            draft = lst.draft_for(session, project_id, root)
            context = lst.context_for(session, version, root)
            rules = lst.load_rules(session)
    except lst.ListingError as exc:
        st.warning(str(exc))
        listing_draft.waits_for_the_form(ctx, project_id)
        return
    st.markdown(f"**Manuscript:** {version_label} (approved)")
    if saved:
        st.markdown(f"**Saved listing {saved['no']}:** {STATUS_BADGE[saved['status']]}")
        if saved["stale"]:
            st.warning("This listing is out of date: " + theme.no_images(" ".join(saved["stale"])))
    reset_key = f"lb_fresh_{project_id}"
    ai_key = f"lb_ai_{project_id}"
    if st.button("Start again from a fresh draft", key="lb_fresh"):
        st.session_state[reset_key] = st.session_state.get(reset_key, 0) + 1
        _drop_suggestion(ai_key)
        listing_draft.throw_away(ctx, project_id)
        st.rerun()
    use_draft = saved is None or st.session_state.get(reset_key)
    start = draft.listing if use_draft else saved["data"]
    if use_draft:
        with st.expander("Where the draft came from", expanded=saved is None):
            for note in draft.notes:
                st.markdown(f"- {theme.no_images(note)}")
    if orp.is_ready(ctx):
        _ai_draft(ctx, project_id, version_id, rules, ai_key)
    _claude_draft(ctx, project_id, version_id, rules, ai_key)
    seed = (f"{project_id}_{st.session_state.get(reset_key, 0)}_{saved['no'] if saved else 0}"
            f"_{st.session_state.get(ai_key + '_n', 0)}_{listing_draft.discards(project_id)}")
    _listing_form(ctx, project_id, start, context, rules, seed, saved["no"] if saved else None,
                  [version_id, draft.listing.model_dump(mode="json")], ai_key)
    if saved:
        st.subheader(f"Checks for listing {saved['no']}")
        _checks(saved["checks"])
        with session_scope(ctx.session_factory) as session:
            row = lst.get_listing(session, saved["id"])
            try:
                desc, meta = lst.read_file(root, row, "description"), lst.read_file(root, row, "metadata")
            except (lst.ListingError, OSError) as exc:
                st.error(f"The listing files cannot be read: {exc}")
                desc = meta = None
        if desc is not None:
            c1, c2 = st.columns(2)
            c1.download_button("Download description TXT", desc, file_name=f"listing-{saved['no']}-description.txt",
                               mime="text/plain", key="lb_dl_desc")
            c2.download_button("Download listing metadata JSON", meta,
                               file_name=f"listing-{saved['no']}-metadata.json", mime="application/json",
                               key="lb_dl_meta")
    _rules_editor(ctx)


def _drop_suggestion(ai_key: str) -> None:
    """Forget a drafted description, keywords and categories, and what they replaced in the form."""
    for name in (ai_key, ai_key + "_in", ai_key + "_before"):
        st.session_state.pop(name, None)


def _fill_in(form: listing_draft.Form, ai_key: str, rules) -> bool:
    """Put a new suggestion into the form, once. True while the form holds one."""
    suggestion, number = st.session_state.get(ai_key), st.session_state.get(ai_key + "_n", 0)
    if suggestion is None:
        return False
    if st.session_state.get(ai_key + "_in") != number:
        # The model's draft fills these three fields only; the owner must confirm the description again.
        slots = rules.keyword_slots
        before = listing_draft.put_in(form, {
            "description": suggestion.description, "categories": "\n".join(suggestion.categories),
            "keywords": (list(suggestion.keywords) + [""] * slots)[:slots]})
        st.session_state.setdefault(ai_key + "_before", before)
        st.session_state[ai_key + "_in"] = number
    return True


def _listing_form(ctx: AppContext, project_id: str, start: ListingData, context, rules, seed: str,
                  saved_no: int | None, facts: list, ai_key: str) -> None:
    plans = [p.value for p in KindleRoyaltyPlan]
    low, high = rules.reading_age_min, rules.reading_age_max
    form = listing_draft.open_form(
        ctx, project_id, prefix="lb", seed=seed, saved_no=saved_no,
        facts=[*facts, context.ai_text, context.ai_images, context.ai_translation],
        baseline={**listing_draft.common_values(start, rules),
                  "sell_kindle": start.sell_kindle, "kindle_price": float(start.kindle_price or 0.0),
                  "plan": start.kindle_royalty_plan.value, "sell_paper": start.sell_paperback,
                  "paper_price": float(start.paperback_price or 0.0), "isbn": start.paperback_isbn or ""},
        choices={"plan": plans},
        limits={"age_min": (low, high), "age_max": (low, high), "kindle_price": (0.0, 1000.0),
                "paper_price": (0.0, 1000.0)})
    suggested = _fill_in(form, ai_key, rules)
    v, box = form.values, form.box
    form.notice()
    # Not a Streamlit form: a form sends nothing before its button is pressed, so typed text could not be kept.
    with st.container(border=True, key=f"lb_form_{seed}"):
        st.text_input("Title (from the approved manuscript)", start.title or context.version_title, disabled=True)
        st.text_input("Subtitle (from the approved manuscript)", start.subtitle or context.version_subtitle or "",
                      disabled=True)
        author = st.text_input("Author or pen name (as on the cover)", v["author"], max_chars=200, **box("author"))
        description = st.text_area("Book description", v["description"], height=240,
                                   help="Simple HTML is allowed: " + ", ".join(f"<{t}>" for t in
                                                                               rules.allowed_html_tags),
                                   **box("description"))
        st.markdown(f"**Keywords** (up to {rules.keyword_slots}, {rules.keyword_max_chars} characters each)")
        keywords = keyword_boxes(v["keywords"], rules.keyword_slots, box)
        categories = st.text_area(f"Categories (one per line, up to {rules.max_categories})", v["categories"],
                                  height=90, **box("categories"))
        set_age = st.checkbox("Set a reading age", v["set_age"], **box("set_age"))
        a1, a2 = st.columns(2)
        age_min = a1.number_input("Youngest reader", low, high, v["age_min"], **box("age_min"))
        age_max = a2.number_input("Oldest reader", low, high, v["age_max"], **box("age_max"))
        st.markdown(f"**Formats and prices** ({rules.marketplace}, {rules.currency}, {rules.language})")
        f1, f2 = st.columns(2)
        sell_kindle = f1.checkbox("Sell a Kindle eBook", v["sell_kindle"], **box("sell_kindle"))
        kindle_price = f1.number_input("Kindle price", 0.0, 1000.0, v["kindle_price"], step=0.5,
                                       **box("kindle_price"))
        plan = f1.radio("Kindle royalty plan", plans, index=plans.index(v["plan"]), format_func=lambda p: f"{p}%",
                        horizontal=True, **box("plan"))
        sell_paper = f2.checkbox("Sell a paperback", v["sell_paper"], **box("sell_paper"))
        paper_price = f2.number_input("Paperback price", 0.0, 1000.0, v["paper_price"], step=0.5,
                                      **box("paper_price"))
        isbn = f2.text_input("Your own ISBN-13 (leave empty for KDP's free ISBN)", v["isbn"], **box("isbn"))
        if context.build is not None:
            from kdp_autopilot.listing.rules import minimum_paperback_price, printing_cost
            b = context.build
            f2.caption(f"{b.page_count} pages on {b.paper.value.replace('_', ' ').lower()}: printing about "
                       f"${printing_cost(rules, b.paper, b.page_count, b.trim_key):.2f}, minimum price about "
                       f"${minimum_paperback_price(rules, b.paper, b.page_count, b.trim_key):.2f} (your rules; KDP shows the "
                       "real figures).")
        st.markdown("**Rights declaration checklist** (only you can tick these)")
        rights = {key: st.checkbox(label, v["rights"].get(key, False), **box("rights", key))
                  for key, label in RIGHTS_CHECKLIST}
        st.markdown("**AI disclosure checklist**")
        ai = {}
        if context.has_declaration:
            for key, label in ai_checklist(context.ai_text, context.ai_images, context.ai_translation):
                ai[key] = st.checkbox(label, v["ai"].get(key, False), **box("ai", key))
        else:
            st.caption("Record your rights and AI declaration in Quality Control first.")
        confirmed = st.checkbox("I read the description and it describes this book accurately, with no claims "
                                "the book cannot back up.",
                                start.description_confirmed and not form.put_back and not suggested,
                                key=form.key("confirmed"))
        submitted = st.button(listing_draft.SAVE_LABEL, type="primary", key=form.key("save"))
        form.status()
    if not submitted:
        return
    try:
        data = ListingData(
            title=context.version_title, subtitle=context.version_subtitle, author=author, description=description,
            keywords=keywords, categories=categories.splitlines(),
            reading_age_min=int(age_min) if set_age else None, reading_age_max=int(age_max) if set_age else None,
            marketplace=rules.marketplace, language=rules.language, sell_kindle=sell_kindle,
            kindle_price=kindle_price or None, kindle_royalty_plan=KindleRoyaltyPlan(plan),
            sell_paperback=sell_paper, paperback_price=paper_price or None, paperback_isbn=isbn or None,
            rights_checklist=rights, ai_checklist=ai, description_confirmed=confirmed)
    except ValidationError as exc:
        st.error(_validation_message(exc))
        return
    try:
        with session_scope(ctx.session_factory) as session:
            row = lst.save_listing(session, ctx.settings.resolved_data_dir, project_id, data)
            number, still_open = row.listing_no, sum(c.blocks_approval for c in lst.listing_checks(row))
            listing_draft.saved(session, project_id)
    except lst.ListingError as exc:
        st.error(str(exc))
        return
    listing_draft.closed(project_id)
    st.session_state.pop(f"lb_fresh_{project_id}", None)
    _drop_suggestion(ai_key)
    flash_listing_saved(number, still_open, " Run the quality checks again so they use it.")


def _ai_draft(ctx: AppContext, project_id: str, version_id: int, rules, ai_key: str) -> None:
    """Draft the description, keywords and categories with OpenRouter (v0.19.1). The draft only fills the form."""
    with st.expander("Draft the description, keywords and categories with OpenRouter", icon=":material/smart_toy:"):
        st.caption("OpenRouter reads the approved text (title, reader, chapter titles and the start of each "
                   "chapter) and drafts these three fields below. Read and change them, tick that the description "
                   "is accurate, then save: the listing checks run as for a listing you typed. It never adds sales, "
                   "rankings, reviews or awards, and cannot check that a category exists on KDP.")
        with session_scope(ctx.session_factory) as session:
            request = listing_ai.request_for(session, session.get(ManuscriptVersion, version_id), rules)
        outcome = orp.render_run(ctx, orr.Task.MARKETING, request, key="lb_openrouter",
                                 label="Draft the listing with OpenRouter")
        if outcome is not None:
            _use_draft(outcome.result.text, rules, ai_key)


def _use_draft(answer: str, rules, ai_key: str, used=None) -> None:
    """Put a model's answer into the form (never saved by itself); ``used`` runs once the answer was read."""
    try:
        suggestion = listing_ai.parse(answer, rules)
    except listing_ai.ListingError as exc:
        st.error(str(exc))
        return
    if used is not None:
        used()
    st.session_state[ai_key] = suggestion
    st.session_state[ai_key + "_n"] = st.session_state.get(ai_key + "_n", 0) + 1
    st.rerun()


def _claude_draft(ctx: AppContext, project_id: str, version_id: int, rules, ai_key: str) -> None:
    """The same draft by copy and paste into Claude, and the note on a draft that is in the form now."""
    with st.expander("Draft the description, keywords and categories with Claude (copy and paste)",
                     icon=":material/content_copy:"):
        st.caption("Copy this prompt into a new chat at claude.ai, then paste Claude's whole answer below. It fills "
                   "the form and saves nothing: read it, change what you want, then save.")
        with session_scope(ctx.session_factory) as session:
            request = listing_ai.request_for(session, session.get(ManuscriptVersion, version_id), rules)
        st.code(request.system + "\n\n" + request.prompt, language=None, wrap_lines=True, height=200)
        box, scope = f"lb_claude_answer_{project_id}", f"listing-draft:{project_id}"
        answer = draft_text_area(ctx, "Paste Claude's answer here", key=box, scope=scope, height=160)
        if st.button("Put it in the form", key="lb_claude_use"):
            _use_draft(answer, rules, ai_key, used=lambda: forget(ctx, box, scope))
    suggestion = st.session_state.get(ai_key)
    if suggestion is None:
        return
    st.success("The draft is in the form below. It is not in your listing until you press 'Check and save listing'.")
    for note in suggestion.notes:
        st.warning(theme.no_images(note))
    if st.button("Remove the draft", key="lb_ai_clear"):
        before = st.session_state.get(ai_key + "_before")
        _drop_suggestion(ai_key)
        if before is not None:
            listing_draft.take_out(ctx, project_id, before)
        st.session_state[ai_key + "_n"] = st.session_state.get(ai_key + "_n", 0) + 1
        st.rerun()


def _rules_editor(ctx: AppContext) -> None:
    with session_scope(ctx.session_factory) as session:
        rules = lst.load_rules(session)
        custom = lst.rules_are_customised(session)
    with st.expander("KDP listing rules (limits, royalty rates, printing costs)", expanded=False):
        st.caption(rules.profile_note + (" You have changed these values." if custom else " These are the "
                                         "starting values."))
        rules_freshness(ctx, ra.LISTING, "lb_rules_checked")
        raw = st.text_area("Rules (JSON)", json.dumps(json.loads(rules.model_dump_json()), indent=2), height=300,
                           key="lb_rules")
        c1, c2 = st.columns(2)
        if c1.button("Save rules", key="lb_rules_save"):
            try:
                with session_scope(ctx.session_factory) as session:
                    lst.save_rules(session, raw)
            except lst.ListingError as exc:
                st.error(str(exc))
            else:
                _flash("Listing rules saved. Save each listing again so it is checked against them.")
        if c2.button("Reset to starting values", key="lb_rules_reset"):
            with session_scope(ctx.session_factory) as session:
                lst.reset_rules(session)
            _flash("Listing rules reset.")


# --- owner sign-in --------------------------------------------------------------------------

def _token() -> str | None:
    return st.session_state.get(TOKEN_KEY)


def owner_panel(ctx: AppContext) -> bool:
    """Sign-in box. True when the owner is signed in on this browser session."""
    with session_scope(ctx.session_factory) as session:
        exists = auth.owner_exists(session)
        live = auth.current_session(session, _token()) is not None
    with st.container(border=True):
        if not exists:
            st.markdown("**Set up the owner password**")
            st.caption("Only the owner can approve publication. Enter the one-time setup code shown in the terminal "
                       "(and the log file) when the app started, or run `python -m kdp_autopilot.owner_cli` on this "
                       "computer. This is not your Amazon password; never enter that here.")
            with st.form("owner_setup"):
                code = st.text_input("Setup code")
                first = st.text_input("New owner password", type="password")
                second = st.text_input("Type it again", type="password")
                go = st.form_submit_button("Create owner password")
            if go:
                if first != second:
                    st.error("The two passwords are different.")
                    return False
                try:
                    with session_scope(ctx.session_factory) as session:
                        auth.create_owner(session, first, code)
                except auth.AuthError as exc:
                    st.error(str(exc))
                    return False
                _flash("Owner password created. Sign in below.")
            return False
        if live:
            c1, c2 = st.columns([3, 1])
            c1.markdown("Signed in as the **owner**. Sessions end after 30 idle minutes.")
            if c2.button("Sign out", key="owner_logout"):
                with session_scope(ctx.session_factory) as session:
                    auth.logout(session, _token())
                st.session_state.pop(TOKEN_KEY, None)
                _flash("Signed out.")
            with st.expander("Change the owner password"):
                with st.form("owner_change"):
                    current = st.text_input("Current password", type="password")
                    new = st.text_input("New password", type="password")
                    again = st.text_input("New password again", type="password")
                    change = st.form_submit_button("Change password")
                if change:
                    if new != again:
                        st.error("The two new passwords are different.")
                    else:
                        with session_scope(ctx.session_factory) as session:
                            result = auth.change_password(session, _token(), current, new)
                        if result.ok:
                            st.session_state.pop(TOKEN_KEY, None)
                            _flash(result.message)
                        st.error(result.message)
            return True
        st.markdown("**Owner sign-in** (needed to approve or change a publishing status)")
        with st.form("owner_login"):
            password = st.text_input("Owner password", type="password")
            go = st.form_submit_button("Sign in")
        if go:
            with session_scope(ctx.session_factory) as session:
                result = auth.login(session, password)
            if result.ok:
                st.session_state[TOKEN_KEY] = result.token
                _flash("Signed in as the owner.")
            st.error(result.message)
        return False


# --- Publishing Manager ------------------------------------------------------------------------

def render_publishing_manager(ctx: AppContext) -> None:
    st.title("Publishing Manager")
    _show_flash()
    st.caption("Approve a book for publication, follow the checklist, and record what happened on KDP. " + NO_PUBLISH)
    signed_in = owner_panel(ctx)
    kind = ckp.book_kind(ctx, "pm_kind", has_written=_has_projects(ctx, approved_only=False),
                         open_key=ckp.OPEN_BOOK_KEYS["publishing-manager"])
    if kind != ckp.WRITTEN:
        ckp.render_coloring_publishing(ctx, signed_in, kind)
        return
    project_id = _projects(ctx, "pm_project", approved_only=False)
    if project_id is None:
        st.info("No book projects yet.")
        theme.link("create-book", "Start a book on Create a book", icon=":material/auto_stories:")
        return
    root = ctx.settings.resolved_data_dir
    with session_scope(ctx.session_factory) as session:
        result = pub.sync(session, project_id, root)
    if result.warning:
        st.warning(result.warning)
    with session_scope(ctx.session_factory) as session:
        project = session.get(Project, project_id)
        status = project.status
        approval = pub.current_approval(session, project_id)
        page_look_panel.cancelled_note(pub.cancelled_approval(session, project_id))
        approval_info = None if approval is None else {
            "id": approval.id, "at": approval.approved_at, "fingerprint": approval.fingerprint,
            "items": pub.approved_items(approval)}
        listing = pub.approved_listing_data(session, approval)
        # Also while a book with a saved version is being changed again: the list then says to approve it.
        changing = status == PublicationStatus.CONTENT_IN_PROGRESS and bool(
            project.manuscript and project.manuscript.versions)
        snap = pub.current_items(session, project_id, root) if status in pub.qc.QUALITY_STATUSES or changing \
            else None
        actions = pub.available_actions(session, project)
        ticks = pub.load_checklist(session, project_id)
        pubs = [{"Format": PUBLICATION_FORMAT_LABELS[p.book_format], "ASIN": p.asin or "", "Marketplace":
                 p.marketplace, "Submitted": p.submitted_on, "Published": p.published_on,
                 "Product page (not opened by the app)": pub.product_url(p.asin) or "", "Notes": p.notes or ""}
                for p in pub.publications(session, project_id)]
        events = [{"When (UTC)": e.occurred_at.strftime("%Y-%m-%d %H:%M"), "From": e.from_status.value,
                   "To": e.to_status.value, "By": e.actor, "Note": e.note or ""} for e in pub.history(session,
                                                                                                    project_id)]
    st.markdown(f"**Status:** {PUBLICATION_STATUS_LABELS[status]} (`{status.value}`)")
    if snap is not None:
        readiness_panel.render_card(ctx, project_id, readiness_panel.report_of(ctx, project_id), prefix="pm_gate", here="publishing-manager", next_step=False)
    if snap is not None and snap.problems and status != PublicationStatus.READY_FOR_APPROVAL:
        with st.expander(f"Not ready for approval ({theme.plural(len(set(snap.problems)), 'open item')})",
                         expanded=True):
            open_items.render(snap.problems, kind=ckp.WRITTEN, book_id=project_id, key="pm_fix",
                              version_id=snap.items.get("manuscript", {}).get("version_id"),
                              here="publishing-manager")
            page_look_panel.show_problem_pages(snap.print_files, snap.page_report)
    if status == PublicationStatus.READY_FOR_APPROVAL:
        _approval_form(ctx, project_id, snap, signed_in)
    if approval_info:
        _approved(ctx, project_id, approval_info, listing, ticks, signed_in, status)
    _actions(ctx, project_id, [a for a in actions if a not in ("approve", *kdp_upload_panel.IN_PANEL)], signed_in)
    if status in pub.ASIN_STATUSES:
        _asin_form(ctx, project_id, signed_in)
    if pubs:
        st.subheader("Formats on KDP")
        st.dataframe(pubs, hide_index=True, width="stretch")
    if events:
        st.subheader("Status history")
        st.dataframe(events, hide_index=True, width="stretch")


def _ai(value: str) -> str:
    return AI_DISCLOSURE_SHORT.get(str(value), str(value))


def _approval_form(ctx: AppContext, project_id: str, snap, signed_in: bool) -> None:
    st.success("Everything is made and checked. Look at the printed pages, then approve.")
    if not page_look_panel.render(ctx, snap.print_files, snap.page_report, kind=ckp.WRITTEN, signed_in=signed_in):
        return
    st.subheader("Approve")
    st.caption("Approving does not publish anything.")
    items = snap.items
    st.markdown("**You are approving exactly:**")
    st.markdown(
        f"- Manuscript version {items['manuscript']['number']} (hash `{items['manuscript']['hash'][:12]}`)\n"
        f"- Production build {items['build']['id']} with {len(items['build']['files'])} files\n"
        f"- Cover design {items['cover_design']['id']}\n"
        f"- KDP listing {items['listing']['number']} (description and metadata files)\n"
        f"- Rights and AI declaration {items['declaration']['id']}: text {_ai(items['declaration']['ai_text'])}, "
        f"images {_ai(items['declaration']['ai_images'])}, translation {_ai(items['declaration']['ai_translation'])}\n"
        f"- Quality report {items['quality_report']['id']} and originality report "
        f"{items['originality_report']['id']}")
    with st.form("pm_approve"):
        password = st.text_input("Re-enter your owner password to approve", type="password")
        note = st.text_input("Note (optional)")
        go = st.form_submit_button("Approve for publication", type="primary")
    if not go:
        return
    with session_scope(ctx.session_factory) as session:
        check = auth.confirm_password(session, _token(), password)
    if not check.ok:
        st.error(check.message)
        return
    try:
        with session_scope(ctx.session_factory) as session:
            approval = pub.approve(session, project_id, _token(), ctx.settings.resolved_data_dir, note=note)
            number = approval.id
    except (pub.PublishingError, auth.AuthError) as exc:
        st.error(str(exc))
        return
    cloud_sync.save_soon()  # online, the approval is saved within seconds
    _flash(f"Approved (approval {number}). Next, put it on KDP with the steps below.")


def _approved(ctx, project_id, info, listing, ticks, signed_in, status) -> None:
    st.markdown(f"**Approved** on {info['at']:%Y-%m-%d %H:%M} UTC. If any approved file or detail changes, this "
                "approval is cancelled automatically.")
    kdp_upload_panel.render(ctx, project_id, service=pub, approval_id=info["id"], status=status, signed_in=signed_in,
                            ticks=ticks, key="pm", checklist=pub.checklist_items(listing))
    with st.expander("On a computer: everything in one ZIP"):
        key = f"pm_pkg_{info['id']}"
        st.caption(f"The files, details, reports, KDP steps and file hashes of approval {info['id']} "
                   f"(fingerprint `{info['fingerprint'][:16]}`).")
        if st.button("Prepare the approved package (zip)", key="pm_prepare"):
            try:
                with session_scope(ctx.session_factory) as session:
                    st.session_state[key] = pub.export_package(session, project_id, ctx.settings.resolved_data_dir)
            except (pub.PublishingError, pub.prod.ProductionError, lst.ListingError) as exc:
                st.error(str(exc))
        if key in st.session_state:
            name, data = st.session_state[key]
            st.download_button("Download the approved package", data, file_name=name, mime="application/zip",
                               key="pm_download")


def _actions(ctx: AppContext, project_id: str, actions: list[str], signed_in: bool) -> None:
    if not actions:
        return
    st.subheader("Update the status")
    if not signed_in:
        st.caption("Sign in as the owner to change the status.")
        return
    note = st.text_input("Note (needed for 'rejected' and 'on hold')", key="pm_note")
    cols = st.columns(min(len(actions), 4))
    for i, action in enumerate(actions):
        if cols[i % len(cols)].button(pub.ACTION_LABELS[action], key=f"pm_act_{action}"):
            try:
                with session_scope(ctx.session_factory) as session:
                    new = pub.transition(session, project_id, action, _token(), ctx.settings.resolved_data_dir,
                                         note=note)
            except (pub.PublishingError, auth.AuthError) as exc:
                st.error(str(exc))
            else:
                _flash(f"Status is now: {PUBLICATION_STATUS_LABELS[new]}.")


def _asin_form(ctx: AppContext, project_id: str, signed_in: bool) -> None:
    st.subheader("Record an ASIN from KDP")
    if not signed_in:
        st.caption("Sign in as the owner to record an ASIN.")
        return
    with st.form("pm_asin"):
        fmt = st.selectbox("Format", [f.value for f in PublicationFormat],
                           format_func=lambda v: PUBLICATION_FORMAT_LABELS[PublicationFormat(v)])
        asin = st.text_input("ASIN (10 letters or digits, from KDP's bookshelf)")
        live = st.checkbox("The book is live on Amazon")
        when = st.date_input("Live since", date.today())
        notes = st.text_input("Notes (optional)")
        go = st.form_submit_button("Save ASIN")
    if go:
        try:
            with session_scope(ctx.session_factory) as session:
                pub.record_asin(session, project_id, PublicationFormat(fmt), asin, _token(),
                                published_on=when if live else None, notes=notes)
        except (pub.PublishingError, auth.AuthError) as exc:
            st.error(str(exc))
        else:
            _flash(f"ASIN saved for the {PUBLICATION_FORMAT_LABELS[PublicationFormat(fmt)]}.")
