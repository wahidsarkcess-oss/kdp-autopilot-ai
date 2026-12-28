"""Coloring books, puzzle books and journals in the KDP Listing Builder and the Publishing Manager.

Both pages show a "Which book?" choice when you have books made on the Coloring book, Puzzle book or Journal
and planner pages. Choosing one of those shows these sections, which work like the written-book ones: a drafted, checked listing; then the owner's approval with the
password re-entered, the approved package, the KDP steps, the checklist and the status.
"""

from __future__ import annotations

from datetime import date

import streamlit as st
from pydantic import ValidationError

from kdp_autopilot import cloud_sync
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import (
    AI_DISCLOSURE_LABELS,
    PUBLICATION_STATUS_LABELS,
    AIDisclosure,
    CheckStatus,
    PublicationStatus,
)
from kdp_autopilot.listing.coloring import ColoringListingData, ai_items, ai_note, maker_page, rights_items
from kdp_autopilot.makers.kinds import FACTS, LESSONS, PAGE_KINDS, WYR, get_kind
from kdp_autopilot.services import coloring as cs
from kdp_autopilot.services import coloring_publishing as cp
from kdp_autopilot.services import owner_auth as auth
from kdp_autopilot.services.bootstrap import AppContext
from kdp_autopilot.ui.pages import STATUS_BADGE
from kdp_autopilot.ui.research_pages import _flash, _validation_message
from kdp_autopilot.ui import open_items, page_look_panel, theme

WRITTEN, COLORING, PUZZLE, JOURNAL, WHY = "written", "coloring", "puzzle", "journal", "why"
MADE_KINDS = (COLORING, PUZZLE, JOURNAL, *PAGE_KINDS)
KIND_LABELS = {WRITTEN: "Written book", COLORING: "Coloring book", PUZZLE: "Puzzle book",
               JOURNAL: "Journal or planner", **{k: get_kind(k).label for k in PAGE_KINDS}}
KIND_ICONS = {COLORING: ":material/brush:", PUZZLE: ":material/extension:", JOURNAL: ":material/menu_book:",
              WHY: ":material/lightbulb:", LESSONS: ":material/psychology:", FACTS: ":material/auto_awesome:",
              WYR: ":material/alt_route:"}
TOKEN_KEY = "owner_session_token"
# A "Next" button on another page leaves (kind, book id) under these keys; the page opens on that book.
OPEN_BOOK_KEYS = {"kdp-listing-builder": "lb_open_book", "publishing-manager": "pm_open_book"}


def open_book_button(page_key: str, label: str, kind: str, book_id: str, *, key: str) -> None:
    """A button that opens the KDP Listing Builder or the Publishing Manager on this book, with no menu or
    "Which book?" choice to make (plain text where the menu isn't built, as in tests)."""
    nav = st.session_state.get("_nav_pages") or {}
    if page_key not in nav:
        st.caption(f"→ {label}")
        return
    if st.button(label, key=key, type="primary", icon=":material/arrow_forward:", width="stretch"):
        st.session_state[OPEN_BOOK_KEYS[page_key]] = (kind, book_id)
        st.switch_page(nav[page_key])


def book_kind(ctx: AppContext, key: str, *, has_written: bool, open_key: str | None = None) -> str:
    """'Which book?' choice, shown only when there are coloring books, puzzle books or journals. The first of
    those is preselected when there is no written book to work on, or the kind of the book a "Next" button
    asked for (``open_key``)."""
    with session_scope(ctx.session_factory) as session:
        present = {cs.kind_of(b).key for b in cs.list_books(session)}
    kinds = [WRITTEN] + [k for k in MADE_KINDS if k in present]
    index = 0 if has_written else 1
    wanted = st.session_state.get(open_key) if open_key else None
    if wanted and wanted[0] in kinds:
        index = kinds.index(wanted[0])
        st.session_state.pop(key, None)  # a choice left from an earlier visit must not win over the button
        if wanted[0] == WRITTEN:  # a written book is then chosen by the page's own book list
            st.session_state.pop(open_key, None)
    elif wanted:
        st.session_state.pop(open_key, None)  # that book is gone
    if len(kinds) == 1:
        return WRITTEN
    return st.radio("Which book?", kinds, index=index, horizontal=True, key=key, format_func=KIND_LABELS.get)


def _key(base: str, kind: str) -> str:
    return base if kind == COLORING else f"{base}_{kind}"


def _pick_book(ctx: AppContext, key: str, kind: str, open_key: str | None = None) -> str | None:
    with session_scope(ctx.session_factory) as session:
        options = [(b.id, f"{b.title} · {PUBLICATION_STATUS_LABELS[cp.status_of(session, b.id)]}")
                   for b in cs.list_books(session, kind)]
    wanted = st.session_state.pop(open_key, None) if open_key else None
    if not options:
        return None
    ids = [i for i, _ in options]
    index = 0
    if wanted and wanted[0] == kind and wanted[1] in ids:
        index = ids.index(wanted[1])
        st.session_state.pop(_key(key, kind), None)
    names = dict(options)
    return st.selectbox(KIND_LABELS[kind], ids, index=index, key=_key(key, kind), format_func=names.get)


def _none_yet(kind: str) -> None:
    info = get_kind(kind)
    st.info(f"Make a {info.label.lower()} on the {maker_page(kind)} page first.")
    theme.link(info.page_key, f"Make a {info.label.lower()}", icon=KIND_ICONS[kind])


def _checks(checks) -> None:
    for c in checks:
        with st.container(border=True):
            st.markdown(f"**{c.name}** {STATUS_BADGE[c.status]}")
            st.caption(c.detail)
            for item in c.evidence:
                st.markdown(f"- {item}")


def _token() -> str | None:
    return st.session_state.get(TOKEN_KEY)


# --- KDP Listing Builder ------------------------------------------------------------------------

def render_coloring_listing(ctx: AppContext, kind: str = COLORING) -> None:
    book_id = _pick_book(ctx, "lbc_book", kind, OPEN_BOOK_KEYS["kdp-listing-builder"])
    if book_id is None:
        _none_yet(kind)
        return
    root = ctx.settings.resolved_data_dir
    with session_scope(ctx.session_factory) as session:
        book = cs.get_book(session, book_id)
        built = book.built_at is not None
        row = cp.latest_listing(session, book_id)
        saved = None if row is None else {
            "data": cp.listing_data(row), "no": row.listing_no, "checks": cp.listing_checks(row),
            "status": CheckStatus(row.overall_status), "stale": cp.stale_reasons(session, row, root), "id": row.id}
        facts = cp.facts_for(session, book, root)
        draft = cp.draft_for(session, book_id, root) if built else None
        rules = cp.lst.load_rules(session)
    if not built:
        st.warning(f"Make the book files first: open the {maker_page(kind)} page and press 'Make the book files'. "
                   "The listing needs the real page count and paperback size.")
        return
    unit = {COLORING: "designs", PUZZLE: "puzzles", JOURNAL: "pages to write in"}.get(kind, get_kind(kind).items)
    st.markdown(f"**Paperback:** {facts.designs} {unit} on {facts.page_count} pages · {facts.trim_key.replace('x', ' x ')} "
                f"in · {facts.paper.value.replace('_', ' ').lower()} paper · {'bleed' if facts.bleed else 'no bleed'} · paperback "
                "only")
    if saved:
        st.markdown(f"**Saved listing {saved['no']}:** {STATUS_BADGE[saved['status']]}")
        if saved["stale"]:
            st.warning("This listing is out of date: " + " ".join(saved["stale"]))
    reset_key = f"lbc_fresh_{book_id}"
    if st.button("Start again from a fresh draft", key="lbc_fresh"):
        st.session_state[reset_key] = st.session_state.get(reset_key, 0) + 1
        st.rerun()
    use_draft = saved is None or st.session_state.get(reset_key)
    start = draft.listing if use_draft else saved["data"]
    if use_draft:
        with st.expander("Where the draft came from", expanded=saved is None):
            for note in draft.notes:
                st.markdown(f"- {note}")
    seed = f"{book_id}_{st.session_state.get(reset_key, 0)}_{saved['no'] if saved else 0}"
    _listing_form(ctx, book_id, start, facts, rules, seed)
    if saved:
        st.subheader(f"Checks for listing {saved['no']}")
        _checks(saved["checks"])
        with session_scope(ctx.session_factory) as session:
            row = cp.get_listing(session, saved["id"])
            try:
                desc = cp.read_listing_file(root, row, "description")
                meta = cp.read_listing_file(root, row, "metadata")
            except (cp.ColoringKdpError, OSError) as exc:
                st.error(f"The listing files cannot be read: {exc}")
                desc = meta = None
        if desc is not None:
            c1, c2 = st.columns(2)
            c1.download_button("Download description TXT", desc, file_name=f"listing-{saved['no']}-description.txt",
                               mime="text/plain", key="lbc_dl_desc")
            c2.download_button("Download listing metadata JSON", meta,
                               file_name=f"listing-{saved['no']}-metadata.json", mime="application/json",
                               key="lbc_dl_meta")
        if not any(c.blocks_approval for c in saved["checks"]) and not saved["stale"]:
            st.success("This listing is ready. Next, approve the book with your password.")
            open_book_button("publishing-manager", "Next: approve it in Publishing Manager", kind, book_id,
                             key=f"lbc_next_{book_id}")


def price_line(rules, paper, pages: int, price: float | None, trim: str | None = None) -> str:
    """What a paperback earns at ``price``, with the printing cost and KDP's minimum price (estimates from the
    saved listing rules; KDP shows the real figures)."""
    from kdp_autopilot.listing.rules import minimum_paperback_price, paperback_royalty, printing_cost

    tail = (f"printing about ${printing_cost(rules, paper, pages, trim):.2f} · KDP minimum about "
            f"${minimum_paperback_price(rules, paper, pages, trim):.2f} for {pages} pages (estimates from your listing "
            "rules; KDP shows the real figures).")
    if not price:
        return tail[0].upper() + tail[1:]
    royalty = paperback_royalty(rules, price, paper, pages, trim)
    earn = (f"At ${price:.2f} you earn about ${royalty:.2f} per sale" if royalty > 0 else
            f"At ${price:.2f} you would earn nothing per sale: raise the price")
    return f"{earn} · {tail}"


def _listing_form(ctx: AppContext, book_id: str, start: ColoringListingData, facts, rules, seed: str) -> None:
    ai_values = [a.value for a in AIDisclosure]
    with st.form(f"lbc_form_{seed}"):
        st.text_input("Title (from the book)", facts.title, disabled=True)
        st.text_input("Subtitle (from the book)", facts.subtitle or "", disabled=True)
        st.caption(f"To change the title or subtitle, change them on the {maker_page(facts.kind)} page and make the "
                   "files again, so the cover matches.")
        author = st.text_input("Author or pen name (as on the cover)", start.author, max_chars=200)
        description = st.text_area("Book description", start.description, height=220,
                                   help="Simple HTML is allowed: " + ", ".join(f"<{t}>" for t in
                                                                               rules.allowed_html_tags))
        st.markdown(f"**Keywords** (up to {rules.keyword_slots}, {rules.keyword_max_chars} characters each)")
        cols = st.columns(2)
        keywords = [cols[i % 2].text_input(f"Keyword {i + 1}", start.keywords[i] if i < len(start.keywords) else "",
                                           key=f"lbc_kw_{i}_{seed}") for i in range(rules.keyword_slots)]
        categories = st.text_area(f"Categories (one per line, up to {rules.max_categories})",
                                  "\n".join(start.categories), height=90)
        set_age = st.checkbox("Set a reading age (optional; useful for a children's book)",
                              start.reading_age_min is not None)
        a1, a2 = st.columns(2)
        age_min = a1.number_input("Youngest reader", rules.reading_age_min, rules.reading_age_max,
                                  start.reading_age_min if start.reading_age_min is not None else rules.reading_age_min)
        age_max = a2.number_input("Oldest reader", rules.reading_age_min, rules.reading_age_max,
                                  start.reading_age_max if start.reading_age_max is not None else rules.reading_age_max)
        st.markdown(f"**Paperback price** ({rules.marketplace}, {rules.currency}). This book is sold as a "
                    "paperback only.")
        price = st.number_input("Paperback price", 0.0, 1000.0, float(start.paperback_price or 0.0), step=0.5)
        st.caption(price_line(rules, facts.paper, facts.page_count, start.paperback_price, facts.trim_key))
        isbn_help = ("Your own ISBN-13 (KDP gives no free ISBN to journals and planners; leave empty to publish "
                     "without one)" if facts.kind == JOURNAL else "Your own ISBN-13 (leave empty for KDP's free ISBN)")
        isbn = st.text_input(isbn_help, start.paperback_isbn or "")
        st.markdown("**KDP's AI content questions**")
        st.caption(ai_note(facts.kind, designed=bool(facts.preset)))
        q1, q2 = st.columns(2)
        ai_text = q1.selectbox("Text (description, title page)", ai_values, index=ai_values.index(start.ai_text.value),
                               format_func=lambda v: AI_DISCLOSURE_LABELS[AIDisclosure(v)], key=f"lbc_ait_{seed}")
        ai_images = q2.selectbox("Images (the pages and cover)", ai_values,
                                 index=ai_values.index(start.ai_images.value),
                                 format_func=lambda v: AI_DISCLOSURE_LABELS[AIDisclosure(v)], key=f"lbc_aii_{seed}")
        st.markdown("**Rights declaration checklist** (only you can tick these)")
        rights = {key: st.checkbox(label, start.rights_checklist.get(key, False), key=f"lbc_r_{key}_{seed}")
                  for key, label in rights_items(facts.kind)}
        st.markdown("**AI disclosure checklist** (it follows your answers above after you save)")
        ai = {key: st.checkbox(label, start.ai_checklist.get(key, False), key=f"lbc_ai_{key}_{seed}")
              for key, label in ai_items(start.ai_text, start.ai_images)}
        confirmed = st.checkbox("I read the description and it describes this book accurately, with no claims "
                                "the book cannot back up.", start.description_confirmed)
        submitted = st.form_submit_button("Check and save listing", type="primary")
    if not submitted:
        return
    try:
        new_text, new_images = AIDisclosure(ai_text), AIDisclosure(ai_images)
        if (new_text, new_images) != (start.ai_text, start.ai_images):
            ai = {}  # the answers changed, so the checklist must be ticked again for the new answers
        data = ColoringListingData(
            title=facts.title, subtitle=facts.subtitle, author=author, description=description, keywords=keywords,
            categories=categories.splitlines(), reading_age_min=int(age_min) if set_age else None,
            reading_age_max=int(age_max) if set_age else None, marketplace=rules.marketplace,
            language=rules.language, sell_kindle=False, sell_paperback=True, paperback_price=price or None,
            paperback_isbn=isbn or None, rights_checklist=rights, ai_checklist=ai, description_confirmed=confirmed,
            ai_text=new_text, ai_images=new_images)
    except ValidationError as exc:
        st.error(_validation_message(exc))
        return
    try:
        with session_scope(ctx.session_factory) as session:
            row = cp.save_listing(session, ctx.settings.resolved_data_dir, book_id, data)
            number, status = row.listing_no, row.overall_status
    except cp.ColoringKdpError as exc:
        st.error(str(exc))
        return
    st.session_state.pop(f"lbc_fresh_{book_id}", None)
    extra = " You changed the AI answers: tick the AI checklist for the new answers and save again." \
        if not ai and (new_text, new_images) != (start.ai_text, start.ai_images) else ""
    _flash(f"Listing {number} saved: {status}.{extra}")


# --- Publishing Manager ------------------------------------------------------------------------

def render_coloring_publishing(ctx: AppContext, signed_in: bool, kind: str = COLORING) -> None:
    book_id = _pick_book(ctx, "pmc_book", kind, OPEN_BOOK_KEYS["publishing-manager"])
    if book_id is None:
        _none_yet(kind)
        return
    root = ctx.settings.resolved_data_dir
    with session_scope(ctx.session_factory) as session:
        result = cp.sync(session, book_id, root)
    if result.warning:
        st.warning(result.warning)
    with session_scope(ctx.session_factory) as session:
        status = cp.status_of(session, book_id)
        approval = cp.current_approval(session, book_id)
        page_look_panel.cancelled_note(cp.cancelled_approval(session, book_id))
        info = None if approval is None else {"id": approval.id, "at": approval.approved_at,
                                              "fingerprint": approval.fingerprint}
        listing = cp.approved_listing_data(session, approval)
        snapshot = None if approval is None else json_snapshot(session, approval)
        snap = cp.current_items(session, book_id, root) if status in cp.PRE_APPROVAL else None
        actions = cp.available_actions(session, book_id)
        ticks = cp.load_checklist(session, book_id)
        row = session.get(cp.ColoringPublication, book_id)
        record = None if row is None or not row.asin else {
            "Format": "Paperback", "ASIN": row.asin, "Marketplace": row.marketplace, "Submitted": row.submitted_on,
            "Published": row.published_on, "Product page (not opened by the app)": cp.product_url(row.asin) or "",
            "Notes": row.notes or ""}
        events = [{"When (UTC)": e.occurred_at.strftime("%Y-%m-%d %H:%M"), "From": e.from_status.value,
                   "To": e.to_status.value, "By": e.actor, "Note": e.note or ""} for e in cp.history(session, book_id)]
    st.markdown(f"**Status:** {PUBLICATION_STATUS_LABELS[status]} (`{status.value}`)")
    if snap is not None and snap.problems:
        with st.expander(f"Not ready for approval ({theme.plural(len(set(snap.problems)), 'open item')})",
                         expanded=True):
            open_items.render(snap.problems, kind=kind, book_id=book_id, key="pm_fix", here="publishing-manager")
            page_look_panel.show_problem_pages(snap.print_files, snap.page_report)
    if status == PublicationStatus.READY_FOR_APPROVAL and snap is not None and not snap.problems:
        _approval_form(ctx, book_id, snap, signed_in, kind)
    if info:
        _approved(ctx, book_id, info, listing, snapshot, ticks, signed_in, status, kind)
    _actions(ctx, book_id, [a for a in actions if a != "approve"], signed_in)
    if status in cp.ASIN_STATUSES:
        _asin_form(ctx, book_id, signed_in)
    if record:
        st.subheader("On KDP")
        st.dataframe([record], hide_index=True, width="stretch")
    if events:
        st.subheader("Status history")
        st.dataframe(events, hide_index=True, width="stretch")


def json_snapshot(session, approval) -> dict:
    import json

    return json.loads(cp.get_listing(session, approval.listing_id).snapshot_json)


def _approval_form(ctx: AppContext, book_id: str, snap, signed_in: bool, kind: str = COLORING) -> None:
    st.success("Everything is made and checked. Look at the printed pages, then approve.")
    if not page_look_panel.render(ctx, snap.print_files, snap.page_report, kind=kind, signed_in=signed_in):
        return
    st.subheader("Approve")
    st.caption("Approving does not publish anything.")
    book, listing = snap.items["book"], snap.items["listing"]
    st.markdown("**You are approving exactly:**")
    what = {COLORING: "designs", PUZZLE: "puzzles", JOURNAL: "pages"}.get(kind, f"{get_kind(kind).item} pages")
    st.markdown(f"- The {KIND_LABELS[kind].lower()} '{book['title']}': {len(book['pages'])} {what}, its cover and "
                "details\n"
                f"- The made files: interior PDF, cover PDF and front cover PNG (each checked by its hash)\n"
                f"- KDP listing {listing['number']} (description and metadata files)")
    with st.form("pmc_approve"):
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
            number = cp.approve(session, book_id, _token(), ctx.settings.resolved_data_dir, note=note).id
    except (cp.ColoringKdpError, auth.AuthError) as exc:
        st.error(str(exc))
        return
    cloud_sync.save_soon()  # online, the approval is saved within seconds
    _flash(f"Approved (approval {number}). Download the package and follow the checklist.")


def _approved(ctx, book_id, info, listing, snapshot, ticks, signed_in, status, kind=COLORING) -> None:
    st.subheader("Approved package")
    st.markdown(f"Approval {info['id']} at {info['at']:%Y-%m-%d %H:%M} UTC · fingerprint `{info['fingerprint'][:16]}`. "
                "If the pages, cover, details, files or listing change, this approval is cancelled automatically.")
    key = f"pmc_pkg_{info['id']}"
    if st.button("Prepare the approved package (zip)", key="pmc_prepare"):
        try:
            with session_scope(ctx.session_factory) as session:
                st.session_state[key] = cp.export_package(session, book_id, ctx.settings.resolved_data_dir)
        except (cp.ColoringKdpError, cs.ColoringError) as exc:
            st.error(str(exc))
    if key in st.session_state:
        name, data = st.session_state[key]
        st.download_button("Download the approved package", data, file_name=name, mime="application/zip",
                           key="pmc_download")
    _kdp_form(listing, snapshot)
    with st.expander("Guided KDP steps", expanded=False):
        st.markdown("\n".join(f"{i}. {s}" for i, s in enumerate(cp.guided_steps(listing, snapshot), 1)))
    st.markdown(f"Official KDP website (open it yourself): [{cp.KDP_URL}]({cp.KDP_URL})")
    if status not in (PublicationStatus.OWNER_APPROVED, PublicationStatus.SUBMISSION_IN_PROGRESS):
        return
    st.markdown("**Publishing checklist** (tick each item yourself)")
    with st.form("pmc_checklist"):
        new = {k: st.checkbox(label, ticks.get(k, False), key=f"pmc_ck_{k}") for k, label in
               cp.checklist_items(kind=kind, bleed=bool((snapshot or {}).get("paperback", {}).get("bleed")))}
        save = st.form_submit_button("Save checklist", disabled=not signed_in)
    if save:
        try:
            with session_scope(ctx.session_factory) as session:
                cp.save_checklist(session, book_id, new, _token())
        except (cp.ColoringKdpError, auth.AuthError) as exc:
            st.error(str(exc))
        else:
            _flash("Checklist saved.")


def _kdp_form(listing, snapshot) -> None:
    """The approved details in the order of KDP's paperback form, each in a box with a copy button."""
    fields = cp.kdp_form_fields(listing, snapshot)
    if not fields:
        return
    st.markdown("**Enter on KDP**")
    st.caption("Open KDP in another tab (create a new paperback). Then copy each value below and paste it in the "
               "box of the same name. On a phone, tap a box first: its copy button shows at the top right.")
    section = None
    for field in fields:
        if field.section != section:
            section = field.section
            st.markdown(f"*{section}*")
        st.caption(field.label)
        st.code(field.value, language=None, wrap_lines=True)
        if field.hint:
            st.caption(field.hint)


def _actions(ctx: AppContext, book_id: str, actions: list[str], signed_in: bool) -> None:
    if not actions:
        return
    st.subheader("Update the status")
    if not signed_in:
        st.caption("Sign in as the owner to change the status.")
        return
    note = st.text_input("Note (needed for 'rejected' and 'on hold')", key="pmc_note")
    cols = st.columns(min(len(actions), 4))
    for i, action in enumerate(actions):
        if cols[i % len(cols)].button(cp.ACTION_LABELS[action], key=f"pmc_act_{action}"):
            try:
                with session_scope(ctx.session_factory) as session:
                    new = cp.transition(session, book_id, action, _token(), ctx.settings.resolved_data_dir, note=note)
            except (cp.ColoringKdpError, auth.AuthError) as exc:
                st.error(str(exc))
            else:
                _flash(f"Status is now: {PUBLICATION_STATUS_LABELS[new]}.")


def _asin_form(ctx: AppContext, book_id: str, signed_in: bool) -> None:
    st.subheader("Record the paperback ASIN from KDP")
    if not signed_in:
        st.caption("Sign in as the owner to record an ASIN.")
        return
    with st.form("pmc_asin"):
        asin = st.text_input("ASIN (10 letters or digits, from KDP's bookshelf)")
        live = st.checkbox("The book is live on Amazon")
        when = st.date_input("Live since", date.today())
        notes = st.text_input("Notes (optional)")
        go = st.form_submit_button("Save ASIN")
    if go:
        try:
            with session_scope(ctx.session_factory) as session:
                cp.record_asin(session, book_id, asin, _token(), published_on=when if live else None, notes=notes)
        except (cp.ColoringKdpError, auth.AuthError) as exc:
            st.error(str(exc))
        else:
            _flash("ASIN saved.")
