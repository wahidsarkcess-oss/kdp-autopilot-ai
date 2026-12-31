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
from kdp_autopilot.db.models import ColoringBook
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import (
    AI_DISCLOSURE_LABELS,
    PUBLICATION_STATUS_LABELS,
    AIDisclosure,
    CheckStatus,
    PublicationStatus,
)
from kdp_autopilot.listing.coloring import ColoringListingData, ai_items, ai_note, maker_page, rights_items
from kdp_autopilot.makers.kinds import FACTS, LESSONS, PAGE_KINDS, TRACING, WYR, get_kind
from kdp_autopilot.services import coloring as cs
from kdp_autopilot.services import coloring_publishing as cp
from kdp_autopilot.services import owner_auth as auth
from kdp_autopilot.services import puzzle_check
from kdp_autopilot.services.bootstrap import AppContext
from kdp_autopilot.ui.pages import STATUS_BADGE
from kdp_autopilot.ui.research_pages import _flash, _validation_message, flash_listing_saved, keyword_boxes
from kdp_autopilot.ui import kdp_upload_panel, listing_draft, open_items, page_look_panel, theme

WRITTEN, COLORING, PUZZLE, JOURNAL, WHY = "written", "coloring", "puzzle", "journal", "why"
MADE_KINDS = (COLORING, PUZZLE, JOURNAL, TRACING, *PAGE_KINDS)
KIND_LABELS = {WRITTEN: "Written book", COLORING: "Coloring book", PUZZLE: "Puzzle book",
               JOURNAL: "Journal or planner", TRACING: "Tracing book",
               **{k: get_kind(k).label for k in PAGE_KINDS}}
KIND_ICONS = {COLORING: ":material/brush:", PUZZLE: ":material/extension:", JOURNAL: ":material/menu_book:",
              TRACING: ":material/gesture:",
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
    listing_draft.others_waiting(ctx, book_id)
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
        listing_draft.waits_for_the_form(ctx, book_id)
        return
    unit = {COLORING: "designs", PUZZLE: "puzzles", JOURNAL: "pages to write in",
            TRACING: "practice pages"}.get(kind, get_kind(kind).items)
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
        listing_draft.throw_away(ctx, book_id)
        st.rerun()
    use_draft = saved is None or st.session_state.get(reset_key)
    start = draft.listing if use_draft else saved["data"]
    if use_draft:
        with st.expander("Where the draft came from", expanded=saved is None):
            for note in draft.notes:
                st.markdown(f"- {note}")
    seed = f"{book_id}_{st.session_state.get(reset_key, 0)}_{saved['no'] if saved else 0}"
    _listing_form(ctx, book_id, start, facts, rules, f"{seed}_{listing_draft.discards(book_id)}",
                  saved["no"] if saved else None, draft.listing)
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


def _listing_form(ctx: AppContext, book_id: str, start: ColoringListingData, facts, rules, seed: str,
                  saved_no: int | None, drafted: ColoringListingData) -> None:
    ai_values = [a.value for a in AIDisclosure]
    low, high = rules.reading_age_min, rules.reading_age_max
    form = listing_draft.open_form(
        ctx, book_id, prefix="lbc", seed=seed, saved_no=saved_no,
        facts=[facts.title, facts.subtitle, facts.page_count, facts.trim_key, facts.paper, facts.designs,
               drafted.model_dump(mode="json")],
        baseline={**listing_draft.common_values(start, rules),
                  "price": float(start.paperback_price or 0.0), "isbn": start.paperback_isbn or "",
                  "ai_text": start.ai_text.value, "ai_images": start.ai_images.value},
        choices={"ai_text": ai_values, "ai_images": ai_values},
        limits={"age_min": (low, high), "age_max": (low, high), "price": (0.0, 1000.0)})
    v, box = form.values, form.box
    form.notice()
    # Not a Streamlit form: a form sends nothing before its button is pressed, so typed text could not be kept.
    with st.container(border=True, key=f"lbc_form_{seed}"):
        st.text_input("Title (from the book)", facts.title, disabled=True)
        st.text_input("Subtitle (from the book)", facts.subtitle or "", disabled=True)
        st.caption(f"To change the title or subtitle, change them on the {maker_page(facts.kind)} page and make the "
                   "files again, so the cover matches.")
        author = st.text_input("Author or pen name (as on the cover)", v["author"], max_chars=200, **box("author"))
        description = st.text_area("Book description", v["description"], height=220,
                                   help="Simple HTML is allowed: " + ", ".join(f"<{t}>" for t in
                                                                               rules.allowed_html_tags),
                                   **box("description"))
        st.markdown(f"**Keywords** (up to {rules.keyword_slots}, {rules.keyword_max_chars} characters each)")
        keywords = keyword_boxes(v["keywords"], rules.keyword_slots, box)
        categories = st.text_area(f"Categories (one per line, up to {rules.max_categories})", v["categories"],
                                  height=90, **box("categories"))
        set_age = st.checkbox("Set a reading age (optional; useful for a children's book)", v["set_age"],
                              **box("set_age"))
        a1, a2 = st.columns(2)
        age_min = a1.number_input("Youngest reader", low, high, v["age_min"], **box("age_min"))
        age_max = a2.number_input("Oldest reader", low, high, v["age_max"], **box("age_max"))
        st.markdown(f"**Paperback price** ({rules.marketplace}, {rules.currency}). This book is sold as a "
                    "paperback only.")
        price = st.number_input("Paperback price", 0.0, 1000.0, v["price"], step=0.5, **box("price"))
        st.caption(price_line(rules, facts.paper, facts.page_count, v["price"] or None, facts.trim_key))
        isbn_help = ("Your own ISBN-13 (KDP gives no free ISBN to journals and planners; leave empty to publish "
                     "without one)" if facts.kind == JOURNAL else "Your own ISBN-13 (leave empty for KDP's free ISBN)")
        isbn = st.text_input(isbn_help, v["isbn"], **box("isbn"))
        st.markdown("**KDP's AI content questions**")
        st.caption(ai_note(facts.kind, designed=bool(facts.preset)))
        q1, q2 = st.columns(2)
        ai_text = q1.selectbox("Text (description, title page)", ai_values, index=ai_values.index(v["ai_text"]),
                               format_func=lambda a: AI_DISCLOSURE_LABELS[AIDisclosure(a)], **box("ai_text"))
        ai_images = q2.selectbox("Images (the pages and cover)", ai_values, index=ai_values.index(v["ai_images"]),
                                 format_func=lambda a: AI_DISCLOSURE_LABELS[AIDisclosure(a)], **box("ai_images"))
        st.markdown("**Rights declaration checklist** (only you can tick these)")
        rights = {key: st.checkbox(label, v["rights"].get(key, False), **box("rights", key))
                  for key, label in rights_items(facts.kind)}
        st.markdown("**AI disclosure checklist** (it follows your answers above after you save)")
        shown = AIDisclosure(v["ai_text"]), AIDisclosure(v["ai_images"])  # the answers these lines are worded for
        ai = {key: st.checkbox(label, v["ai"].get(key, False), **box("ai", key)) for key, label in ai_items(*shown)}
        confirmed = st.checkbox("I read the description and it describes this book accurately, with no claims "
                                "the book cannot back up.", start.description_confirmed and not form.put_back,
                                key=form.key("confirmed"))
        submitted = st.button(listing_draft.SAVE_LABEL, type="primary", key=form.key("save"))
        form.status()
    if not submitted:
        return
    try:
        new_text, new_images = AIDisclosure(ai_text), AIDisclosure(ai_images)
        if (new_text, new_images) != shown:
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
            number, still_open = row.listing_no, sum(c.blocks_approval for c in cp.listing_checks(row))
            listing_draft.saved(session, book_id)
    except cp.ColoringKdpError as exc:
        st.error(str(exc))
        return
    listing_draft.closed(book_id)
    st.session_state.pop(f"lbc_fresh_{book_id}", None)
    extra = " You changed the AI answers: tick the AI checklist for the new answers and save again." \
        if not ai and (new_text, new_images) != shown else ""
    flash_listing_saved(number, still_open, extra)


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
    if snap is not None and snap.puzzle_report is not None:
        _puzzles(ctx, book_id, snap.puzzle_report)
    if status == PublicationStatus.READY_FOR_APPROVAL and snap is not None and not snap.problems:
        _approval_form(ctx, book_id, snap, signed_in, kind)
    if info:
        _approved(ctx, book_id, info, snapshot, ticks, signed_in, status, kind)
    _actions(ctx, book_id, [a for a in actions if a not in ("approve", *kdp_upload_panel.IN_PANEL)], signed_in)
    if status in cp.ASIN_STATUSES:
        _asin_form(ctx, book_id, signed_in)
    if record:
        st.subheader("On KDP")
        st.dataframe([record], hide_index=True, width="stretch")
    if events:
        st.subheader("Status history")
        st.dataframe(events, hide_index=True, width="stretch")


def _puzzles(ctx: AppContext, book_id: str, report) -> None:
    """Every puzzle solved again from the printed pages, in one line, with the report behind it."""
    right, total = report.facts.get("right", 0), report.facts.get("puzzles", 0)
    (st.success if report.ok else st.error)(f"Puzzle check: {right} of {total} puzzles were solved again from the printed pages and match the answers at the back.")
    with session_scope(ctx.session_factory) as session:
        text = puzzle_check.report_markdown(session.get(ColoringBook, book_id), report)
    st.download_button("Download the puzzle check", text, file_name="puzzle-check.md", mime="text/markdown", key="pm_puzzles", icon=":material/download:")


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
    _flash(f"Approved (approval {number}). Next, put it on KDP with the steps below.")


def _approved(ctx, book_id, info, snapshot, ticks, signed_in, status, kind=COLORING) -> None:
    st.markdown(f"**Approved** on {info['at']:%Y-%m-%d %H:%M} UTC. If the pages, cover, details, files or listing "
                "change, this approval is cancelled automatically.")
    kdp_upload_panel.render(
        ctx, book_id, service=cp, approval_id=info["id"], status=status, signed_in=signed_in, ticks=ticks, key="pmc",
        checklist=cp.checklist_items(kind=kind, bleed=bool((snapshot or {}).get("paperback", {}).get("bleed"))))
    with st.expander("On a computer: everything in one ZIP"):
        key = f"pmc_pkg_{info['id']}"
        st.caption(f"The files, details, KDP steps and file hashes of approval {info['id']} "
                   f"(fingerprint `{info['fingerprint'][:16]}`).")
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
