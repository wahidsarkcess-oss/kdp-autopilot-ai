"""Phase 2 pages: Market Scanner, Opportunities and Research Library.

UI only. Every control calls a service in ``kdp_autopilot.services``.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from datetime import date, datetime, time, timezone

import streamlit as st
from pydantic import ValidationError

from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import (
    BSR_STORE_LABELS,
    RELEVANCE_LABELS,
    Relevance,
    RelevanceSource,
    SCORE_FACTOR_LABELS,
    BookFormat,
    BsrStore,
    ScoreFactor,
    ScoreStatus,
    SourceType,
)
from kdp_autopilot.files import UploadError
from kdp_autopilot.research import bestseller_paste as paste
from kdp_autopilot.research.amazon_urls import bestseller_pages
from kdp_autopilot.research.csv_import import COLUMN_ALIASES, CsvImportError, parse_competitor_csv
from kdp_autopilot.research.marketplaces import DEFAULT_MARKETPLACE, MARKETPLACES, format_money, get_marketplace
from kdp_autopilot.production.report_pdf import render_report_pdf
from kdp_autopilot.research.reports import (
    render_competitors_csv,
    render_json,
    render_markdown,
    report_filename,
)
from kdp_autopilot.research.schemas import (
    DEFAULT_WEIGHTS,
    CompetitorInput,
    EvidenceInput,
    PublicSourceInput,
    ScoringWeights,
)
from kdp_autopilot.research import verdict as plain
from kdp_autopilot.research.scoring import DISCLAIMER, OpportunityResult
from kdp_autopilot.services import niche_verdict, opportunities, research, trends
from kdp_autopilot.services.bootstrap import AppContext
from kdp_autopilot.ui import theme

FORMAT_OPTIONS = [None] + list(BookFormat)
BSR_STORE_OPTIONS = [None] + list(BsrStore)
COMPLIANCE_NOTE = (
    "Research comes only from lists and links you paste, your own entries and CSV files you upload. "
    "The app never visits Amazon, and it stores book metadata only: no reviews, descriptions or book content."
)


def _flash(message: str, *, warning: bool = False) -> None:
    """Show a message after the page reloads: a success, or a warning when something is still open."""
    st.session_state["research_flash_warning" if warning else "research_flash"] = message
    st.rerun()


def _show_flash() -> None:
    message = st.session_state.pop("research_flash", None)
    if message:
        st.success(message)
    if message := st.session_state.pop("research_flash_warning", None):
        st.warning(message)


def keyword_boxes(saved: list[str], slots: int, box: Callable[[str, str], dict]) -> list[str]:
    """The listing's keyword boxes, two in a row. Each row has its own columns, so on a phone, where columns
    stack, the boxes still run 1, 2, 3… ``box`` gives the widget arguments for a box number."""
    out = []
    for i in range(slots):
        if i % 2 == 0:
            cols = st.columns(2)
        out.append(cols[i % 2].text_input(f"Keyword {i + 1}", saved[i] if i < len(saved) else "",
                                          **box("keywords", str(i))))
    return out


def flash_listing_saved(number: int, open_checks: int, more: str = "") -> None:
    """After a listing is saved: say in plain words whether anything in it still stops approval."""
    if open_checks:
        some = "1 check is" if open_checks == 1 else f"{open_checks} checks are"
        _flash(f"Listing {number} is saved, but {some} still open. See the checks under the form, correct them and "
               f"save again.{more}", warning=True)
    _flash(f"Listing {number} is saved and every check that can stop approval passed.{more}")


def _validation_message(exc: ValidationError) -> str:
    parts = []
    for err in exc.errors():
        loc = ".".join(str(x) for x in err["loc"])
        msg = err["msg"].removeprefix("Value error, ")
        parts.append(f"{loc}: {msg}" if loc else msg)
    return "; ".join(parts)


def _as_datetime(value: date | None) -> datetime | None:
    if value is None:
        return None
    if value == datetime.now(timezone.utc).date():
        return datetime.now(timezone.utc)
    return datetime.combine(value, time(12, 0), tzinfo=timezone.utc)


def _money(cents: int | None, currency: str | None = "USD") -> str | None:
    return format_money(cents, currency)


MARKETPLACE_OPTIONS = list(MARKETPLACES)


def _store_label(domain: str) -> str:
    market = get_marketplace(domain)
    return f"{market.label} ({market.currency})"


def _niche_store(ctx: AppContext, niche_id: int | None) -> str:
    if niche_id is None:
        return DEFAULT_MARKETPLACE
    with session_scope(ctx.session_factory) as session:
        return research.niche_marketplace(session, niche_id)


def _niche_picker(ctx: AppContext, key: str, *, allow_all: bool = False) -> int | None:
    """Select a niche. Returns its id, or None for 'All' / no niches."""
    with session_scope(ctx.session_factory) as session:
        niches = [(n.id, n.name) for n in research.list_niches(session)]
    if not niches:
        return None
    options: list[int | None] = ([None] if allow_all else []) + [nid for nid, _ in niches]
    names = dict(niches)
    return st.selectbox(
        "Niche", options, key=key, format_func=lambda nid: "All niches" if nid is None else names[nid]
    )


def _create_niche_form(ctx: AppContext, *, expanded: bool) -> None:
    with st.expander("Create a niche", expanded=expanded, icon=":material/add:"):
        with st.form("create_niche", clear_on_submit=True):
            name = st.text_input("Niche name", max_chars=200, placeholder="e.g. Bass fishing log books")
            c1, c2 = st.columns(2)
            store = c1.selectbox("Amazon store", MARKETPLACE_OPTIONS, format_func=_store_label,
                                 help="The Amazon site you research this niche on. Prices are kept in its currency.")
            category_name = c2.text_input("Amazon category (optional)", max_chars=300,
                                          placeholder="e.g. Books > Sports & Outdoors > Fishing")
            st.caption("Your planned book (optional, used to sort competitors into direct, related, indirect "
                       "and unrelated; you can add it later)")
            c3, c4, c5 = st.columns(3)
            product_type = c3.text_input("Kind of book", max_chars=100, placeholder="e.g. coloring book",
                                         key="new_niche_type")
            subject = c4.text_input("Subject", max_chars=200, placeholder="e.g. animals", key="new_niche_subject")
            audience = c5.text_input("Audience", max_chars=100, placeholder="e.g. kids", key="new_niche_audience")
            cost_enabled = st.checkbox("Add an estimated startup cost for budget recommendations",
                                        key="new_niche_cost_enabled")
            startup_cost = st.number_input("Estimated startup cost (USD)", min_value=0.0, max_value=1_000_000.0,
                                           value=0.0, step=50.0, disabled=not cost_enabled,
                                           key="new_niche_cost")
            description = st.text_area("Description (optional)", max_chars=2000)
            if st.form_submit_button("Create niche", type="primary"):
                try:
                    with session_scope(ctx.session_factory) as session:
                        niche = research.create_niche(session, name, description, marketplace=store,
                                                      category_name=category_name, product_type=product_type,
                                                      subject=subject, audience=audience,
                                                      estimated_startup_cost_cents=(int(round(startup_cost * 100))
                                                                                    if cost_enabled else None))
                        created = niche.name
                except research.ResearchError as exc:
                    st.error(str(exc))
                else:
                    _flash(f"Created niche '{created}'.")


# --- Market Scanner -------------------------------------------------------------------

def render_market_scanner(ctx: AppContext) -> None:
    st.title("Market Scanner")
    _show_flash()
    st.caption(COMPLIANCE_NOTE)
    with session_scope(ctx.session_factory) as session:
        has_niches = bool(research.list_niches(session))
    _create_niche_form(ctx, expanded=not has_niches)
    if not has_niches:
        st.info("Create a niche first. Competitors are always recorded against a niche.")
        st.subheader("Or paste a best-seller list")
        st.caption("The app reads the list and creates the niche for you.")
        _bestseller_paste(ctx, None)
        return
    niche_id = _niche_picker(ctx, "scanner_niche")
    _niche_market_settings(ctx, niche_id)
    _niche_profile_form(ctx, niche_id)
    paste_tab, add_tab, csv_tab, list_tab = st.tabs(
        ["Paste best-seller list", "Add a book", "Import CSV", "Competitors"]
    )
    with paste_tab:
        _bestseller_paste(ctx, niche_id)
    with add_tab:
        _add_competitor_form(ctx, niche_id)
    with csv_tab:
        _csv_import(ctx, niche_id)
    with list_tab:
        _competitor_list(ctx, niche_id)


def _niche_market_settings(ctx: AppContext, niche_id: int | None) -> None:
    if niche_id is None:
        return
    with session_scope(ctx.session_factory) as session:
        niche = research.get_niche(session, niche_id)
        store, category_name = niche.marketplace or DEFAULT_MARKETPLACE, niche.category_name
        has_books = bool(niche.competitors)
        startup_cost_cents = niche.estimated_startup_cost_cents
    st.caption(f"Researched on **{_store_label(store)}**"
               + (f", category **{category_name}**" if category_name else "") + ".")
    with st.expander("Store and category", icon=":material/storefront:"):
        with st.form(f"niche_market_{niche_id}"):
            new_store = st.selectbox("Amazon store", MARKETPLACE_OPTIONS, index=MARKETPLACE_OPTIONS.index(store),
                                     format_func=_store_label, disabled=has_books,
                                     help="Can only change while the niche has no books, because saved prices "
                                          "are never converted between currencies.")
            new_category = st.text_input("Amazon category", value=category_name or "", max_chars=300)
            cost_enabled = st.checkbox("Set estimated startup cost", value=startup_cost_cents is not None,
                                       key=f"niche_cost_enabled_{niche_id}")
            startup_cost = st.number_input("Estimated startup cost (USD)", min_value=0.0, max_value=1_000_000.0,
                                           value=(startup_cost_cents or 0) / 100, step=50.0,
                                           disabled=not cost_enabled, key=f"niche_cost_{niche_id}")
            if st.form_submit_button("Update store and category"):
                try:
                    with session_scope(ctx.session_factory) as session:
                        research.update_niche_market(session, niche_id, marketplace=new_store,
                                                     category_name=new_category)
                        research.update_niche_startup_cost(
                            session, niche_id, int(round(startup_cost * 100)) if cost_enabled else None)
                except research.ResearchError as exc:
                    st.error(str(exc))
                else:
                    _flash("Saved the store and category.")


PROFILE_HELP = (
    "Describe the book you plan to make. Each competitor's title and category are checked for these words "
    "and common synonyms (kids and children, colouring and coloring, cats and animals). "
    "**Direct**: same kind of book and subject. **Related**: same kind of book, other subject or audience. "
    "**Indirect**: same subject, other kind of book. **Unrelated**: neither; kept and shown, not counted as "
    "competition. Classes you change yourself are never changed by the app."
)


def _niche_profile_form(ctx: AppContext, niche_id: int | None, *, expanded: bool = False) -> None:
    if niche_id is None:
        return
    with session_scope(ctx.session_factory) as session:
        niche = research.get_niche(session, niche_id)
        values = (niche.product_type, niche.subject, niche.audience, niche.keywords)
    described = any(values[:2]) or bool(values[3])
    label = "Your planned book" + (f": {' · '.join(v for v in values[:3] if v)}" if described else " (not described yet)")
    with st.expander(label, icon=":material/menu_book:", expanded=expanded):
        st.caption(PROFILE_HELP)
        with st.form(f"niche_profile_{niche_id}"):
            c1, c2, c3 = st.columns(3)
            product_type = c1.text_input("Kind of book", value=values[0] or "", max_chars=100,
                                         placeholder="e.g. coloring book", help="For example coloring book, "
                                         "puzzle book, journal, planner, workbook, cookbook, picture book")
            subject = c2.text_input("Subject", value=values[1] or "", max_chars=200, placeholder="e.g. animals",
                                    help="What the book is about. Separate more than one with commas")
            audience = c3.text_input("Audience", value=values[2] or "", max_chars=100, placeholder="e.g. kids",
                                     help="kids, teens or adults move a book written for another group "
                                          "from Direct to Related")
            keywords = st.text_input("Extra words for the subject (optional)", value=values[3] or "",
                                     max_chars=500, placeholder="e.g. farm, safari, pets",
                                     help="Comma-separated words that also count as your subject")
            if st.form_submit_button("Save and sort competitors"):
                try:
                    with session_scope(ctx.session_factory) as session:
                        summary = research.update_niche_profile(
                            session, niche_id, product_type=product_type, subject=subject, audience=audience,
                            keywords=keywords)
                        line = summary.line()
                except research.ResearchError as exc:
                    st.error(str(exc))
                else:
                    _flash(f"Saved your planned book. Competitors: {line}.")


COPY_ON_IPHONE = """
1. Tap a button. Amazon opens in a new tab.
2. Scroll down past the books you want, so they all load, then go back up to **#1**.
3. Press and hold **#1** until it highlights. If it won't, start on the words just above it.
4. Drag the lower handle down to the last book you want and tap **Copy**. The first 10 to 20 books are enough to start.
5. Come back here, press and hold in the box below and tap **Paste**.

If the Amazon app opens instead, come back, press and hold the button and choose **Open in New Tab**.
"""

PASTE_HOW_TO = """
**On a PC or laptop**
1. Click a button above. The page opens in a new tab. Scroll to the bottom once, so all 50 books load.
2. Click just above **#1** and drag down to the last book you want (or press Ctrl+A to select the whole page).
3. Press **Ctrl+C** to copy, come back here, click the box below and press **Ctrl+V**.

**Another category:** on the Amazon page, pick it from the list of categories, then copy that page.

A search results page works too, but its order is not a sales rank. Paste one page at a time (up to 50 books).
Only titles, authors, star ratings, numbers of ratings, formats and prices are read. The pasted text is not saved,
and the app never visits Amazon: the buttons are plain links that open in your own browser.
"""


def _bestseller_buttons(store: str) -> None:
    """Plain links to the store's Best Sellers pages. The owner's browser opens them; the app never does."""
    pages = bestseller_pages(store)
    with st.container(horizontal=True, key="bestseller_buttons"):
        for page in pages:
            st.link_button(page.label, page.url, icon=":material/open_in_new:")
    name = get_marketplace(store).label
    if len(pages) > 1:
        st.caption(f"These open {name} in a new tab.")
    else:
        st.caption(f"This opens the whole Books list on {name} in a new tab. Pick your category there.")


def _bestseller_paste(ctx: AppContext, niche_id: int | None) -> None:
    niche_store = _niche_store(ctx, niche_id)
    store = st.selectbox("Amazon store the list is from", MARKETPLACE_OPTIONS,
                         index=MARKETPLACE_OPTIONS.index(niche_store), format_func=_store_label,
                         key=f"paste_store_{niche_id}")
    st.markdown("**Open a best-seller list**")
    _bestseller_buttons(store)
    st.markdown("**Copy it on your iPhone**")
    st.markdown(COPY_ON_IPHONE)
    with st.expander("On a computer, and what the app reads", icon=":material/help:"):
        st.markdown(PASTE_HOW_TO)
    text = st.text_area("Paste the list here", height=200, key="paste_text",
                        placeholder="#1\nBook title\nAuthor\n4.7 out of 5 stars\n1,234\nPaperback\n$14.99\n#2 ...")
    if not text or not text.strip():
        return
    market = get_marketplace(store)
    try:
        preview = paste.parse_bestseller_paste(text, store)
    except paste.PasteError as exc:
        st.error(str(exc))
        return
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]

    kind = "best-seller list" if preview.mode == paste.MODE_BESTSELLER else "search results page"
    st.markdown(
        f"Read **{len(preview.books)} books** from a {kind}"
        + (f": **{theme.md(preview.list_name)}**" if preview.list_name else "") + "."
    )
    for warning in preview.warnings:
        st.warning(theme.no_images(warning))
    if preview.unread:
        with st.expander(f"Parts of the text that could not be read ({len(preview.unread)})"):
            st.dataframe([{"Where": u.label, "Starts with": u.first_line, "Why": u.reason} for u in preview.unread],
                         hide_index=True, width="stretch")

    st.markdown("**Check the books.** Fix anything that is wrong, untick rows to leave them out.")
    edited = st.data_editor(
        paste.preview_rows(preview),
        key=f"paste_editor_{digest}",
        hide_index=True,
        width="stretch",
        num_rows="fixed",
        disabled=[paste.COL_ROW, paste.COL_RANK, paste.COL_NOTES],
        column_config={
            paste.COL_KEEP: st.column_config.CheckboxColumn(paste.COL_KEEP, width="small"),
            paste.COL_ROW: st.column_config.NumberColumn(paste.COL_ROW, width="small"),
            paste.COL_RANK: st.column_config.NumberColumn(paste.COL_RANK, width="small",
                                                          help="Place on the pasted list (not Amazon's Best Sellers Rank)"),
            paste.COL_TITLE: st.column_config.TextColumn(paste.COL_TITLE, max_chars=500, width="large"),
            paste.COL_AUTHOR: st.column_config.TextColumn(paste.COL_AUTHOR, max_chars=300),
            paste.COL_STARS: st.column_config.NumberColumn(paste.COL_STARS, min_value=0.0, max_value=5.0,
                                                           step=0.1, format="%.1f"),
            paste.COL_RATINGS: st.column_config.NumberColumn(paste.COL_RATINGS, min_value=0, step=1),
            paste.COL_PRICE: st.column_config.NumberColumn(f"{paste.COL_PRICE} ({market.currency})", min_value=0.0,
                                                           max_value=1000.0, step=0.01, format="%.2f"),
            paste.COL_FORMAT: st.column_config.SelectboxColumn(paste.COL_FORMAT, options=paste.FORMAT_CHOICES),
            paste.COL_BSR: st.column_config.NumberColumn(
                paste.COL_BSR, min_value=1, step=1,
                help="Optional. The 'Best Sellers Rank' number from the book's own page, for example 12345"),
            paste.COL_BSR_STORE: st.column_config.SelectboxColumn(
                paste.COL_BSR_STORE, options=paste.BSR_STORE_CHOICES,
                help="Where that rank is counted: Books (print), Kindle Store or Audible. Ranks from different "
                     "stores are never compared with each other."),
            paste.COL_NOTES: st.column_config.TextColumn(paste.COL_NOTES),
        },
    )
    rows = edited.to_dict(orient="records") if hasattr(edited, "to_dict") else list(edited)
    st.caption(
        "Empty cells are unknown, not zero. **List #** is the book's place on this list, not Amazon's "
        "Best Sellers Rank, and neither is a sales figure. You don't need to know the **Amazon BSR** now: save the "
        "list first, and the app asks for the few ranks it needs."
    )

    with session_scope(ctx.session_factory) as session:
        niches = {n.id: n.name for n in research.list_niches(session)}
    suggested = preview.category or ""
    c1, c2 = st.columns(2)
    if niche_id is not None and niche_id in niches:
        target = c1.radio("Save into", ["selected", "new"], horizontal=True, key=f"paste_target_{digest}",
                          format_func=lambda v: f"Niche '{niches[niche_id]}'" if v == "selected" else "A new niche")
    else:
        target = "new"
    if target == "selected" and store != niche_store:
        st.warning(f"This niche is researched on {get_marketplace(niche_store).label}, "
                   f"but the list is read as {market.label}. Pick the niche's store above, or save into a new niche.")
    new_name = ""
    if target == "new":
        new_name = c1.text_input("New niche name", value=suggested, max_chars=200, key=f"paste_niche_{digest}")
    captured = c2.date_input("Date you copied the list", value="today", max_value="today", key=f"paste_date_{digest}")
    source_url = st.text_input("Link to the Amazon page you copied (optional, never opened)", max_chars=2000,
                               key=f"paste_url_{digest}")

    done = st.session_state.setdefault("pasted_lists", {})
    saved_niches = st.session_state.setdefault("pasted_list_niches", {})
    kept = sum(1 for r in rows if r.get(paste.COL_KEEP))
    rows_key = hashlib.sha256(repr([sorted(r.items()) for r in rows]).encode("utf-8")).hexdigest()[:16]
    save_key = f"{digest}:{rows_key}:{target}:{niche_id if target == 'selected' else new_name.strip().lower()}"
    if save_key in done:
        st.success(f"This list is saved in '{theme.md(done[save_key]['niche'])}'. Change the table to save it again.")
        _show_paste_result(ctx, done[save_key])
        return
    if not st.button(f"Save {kept} books and score the niche", type="primary", disabled=kept == 0,
                     icon=":material/save:"):
        return

    captured_at = _as_datetime(captured)
    try:
        clean_url = paste.clean_source_url(source_url, store)
    except paste.PasteError as exc:
        st.error(f"Not saved. {exc}")
        return
    category = preview.category or (new_name.strip() if target == "new" else niches.get(niche_id))
    items, problems, left_out = paste.rows_to_inputs(rows, preview=preview, category=category or None,
                                                     captured_at=captured_at)
    if problems:
        st.error("Not saved. Fix or untick these rows:")
        st.dataframe([{"Row": p.row, "Problem": p.message} for p in problems], hide_index=True, width="stretch")
        return
    try:
        with session_scope(ctx.session_factory) as session:
            reuse = saved_niches.get(digest)
            if target == "new" and reuse and reuse[1].lower() == new_name.strip().lower():
                niche = research.get_niche(session, reuse[0])  # this list was saved before; add to the same niche
            elif target == "new":
                niche = research.create_niche(
                    session, new_name, f"Created from a pasted Amazon list ({preview.list_name or 'no list name'}).",
                    marketplace=store, category_name=preview.category,
                )
            else:
                niche = research.get_niche(session, niche_id)
            summary = research.import_pasted_list(
                session, niche.id, [item for _, item in items], list_name=preview.list_name, source_url=clean_url,
                captured_at=captured_at, skipped_rows=left_out,
            )
            _, result = opportunities.run_scoring(session, niche.id)
            niche_name, niche_id_saved = niche.name, niche.id
    except research.ResearchError as exc:
        st.error(f"Not saved. {exc}")
        return
    rank_of = {r.get(paste.COL_ROW): r.get(paste.COL_RANK) for r in rows}

    def order(pair):
        rank = rank_of.get(pair[0])
        known = rank is not None and rank == rank  # NaN check
        return (not known, rank if known else 0, pair[0])

    ranked = sorted(items, key=order)
    saved_niches[digest] = (niche_id_saved, niche_name)
    done[save_key] = {
        "niche": niche_name,
        "niche_id": niche_id_saved,
        "summary": summary,
        "result": result.to_dict(),
        "quick": paste.summarize_inputs([item for _, item in items]).lines(),
        "books": [
            {"List #": paste.as_whole(rank_of.get(row)), "Title": item.title,
             "Author": item.author, "Stars": item.rating, "Ratings": item.review_count,
             "Price": None if item.price_usd is None else market.format_price(int(item.price_usd * 100)),
             "Format": item.book_format.value.title() if item.book_format else None}
            for row, item in ranked
        ],
    }
    # After the first save the page opens on this niche, so the same list then stands under "the selected niche".
    done[f"{digest}:{rows_key}:selected:{niche_id_saved}"] = done[save_key]
    st.success(
        f"Saved to '{niche_name}': {summary.created} new books, {summary.updated} already recorded and updated, "
        f"{summary.history_only} added to history, {summary.skipped_rows} rows left out."
    )
    _show_paste_result(ctx, done[save_key])


def _show_paste_result(ctx: AppContext, saved: dict) -> None:
    """The verdict on the niche a list was saved in (its newest score), then the list itself."""
    with session_scope(ctx.session_factory) as session:
        latest = (opportunities.latest_score(session, saved["niche_id"])
                  if session.get(research.Niche, saved["niche_id"]) is not None else None)
        result = opportunities.load_result(latest) if latest else None
    if result is None:
        st.info("This niche was deleted. Paste the list again to save it.")
        return
    st.subheader("Is this niche worth it?")
    _show_result(ctx, saved["niche_id"], result)
    st.caption("You find this verdict again on the Opportunities page.")
    with st.expander("About the list you pasted"):
        st.markdown("\n".join(f"- {line}" for line in saved["quick"]))
        st.dataframe(saved["books"], hide_index=True, width="stretch")
        st.caption("Books in list order. Empty cells are unknown, not zero.")


def _add_competitor_form(ctx: AppContext, niche_id: int) -> None:
    niche_store = _niche_store(ctx, niche_id)
    market = get_marketplace(niche_store)
    st.markdown(
        f"Paste the book's {market.name} link (it is only read for the book ID, never opened), "
        "then type in what you see on the page. Leave anything you did not check empty."
    )
    with st.form("add_competitor", clear_on_submit=True):
        url = st.text_input(f"{market.name} book link (optional)", max_chars=2000)
        title = st.text_input("Title *", max_chars=500)
        c1, c2 = st.columns(2)
        author = c1.text_input("Author", max_chars=300)
        book_format = c2.selectbox("Format", FORMAT_OPTIONS, format_func=lambda f: "Unknown" if f is None else f.value.title())
        category = st.text_input("Category", max_chars=300)
        c3, c4, c5 = st.columns(3)
        price = c3.number_input(f"Price ({market.currency})", min_value=0.0, max_value=1000.0, value=None, step=0.01, format="%.2f")
        rating = c4.number_input("Rating (0-5)", min_value=0.0, max_value=5.0, value=None, step=0.1, format="%.1f")
        reviews = c5.number_input("Number of ratings/reviews", min_value=0, value=None, step=1)
        c6, c9, c7, c8 = st.columns(4)
        bsr = c6.number_input("Best Sellers Rank", min_value=1, value=None, step=1)
        store = c9.selectbox("Rank is in", BSR_STORE_OPTIONS,
                             format_func=lambda v: "Match the format" if v is None else BSR_STORE_LABELS[v],
                             help="The store named next to the rank, for example '#12,345 in Books'")
        pages = c7.number_input("Pages", min_value=1, max_value=5000, value=None, step=1)
        published = c8.date_input("Publication date", value=None, min_value=date(1900, 1, 1))
        captured = st.date_input("Date you checked the page", value="today", max_value="today")
        notes = st.text_area("Your notes (optional, no copied reviews or book text)", max_chars=2000)
        submitted = st.form_submit_button("Save book", type="primary")
    if not submitted:
        return
    try:
        item = CompetitorInput(
            marketplace=niche_store, title=title, author=author, book_format=book_format, category=category,
            price_usd=None if price is None else f"{price:.2f}", rating=rating, review_count=reviews,
            best_sellers_rank=bsr, bsr_store=store, page_count=pages, publication_date=published, amazon_url=url,
            captured_at=_as_datetime(captured), notes=notes,
        )
    except ValidationError as exc:
        st.error(f"Not saved. {_validation_message(exc)}")
        return
    try:
        with session_scope(ctx.session_factory) as session:
            result = research.save_competitor(session, niche_id, item)
            name = result.competitor.title
    except research.ResearchError as exc:
        st.error(f"Not saved. {exc}")
        return
    if result.created:
        st.success(f"Saved '{theme.md(name)}'.")
    elif result.became_latest:
        st.success(f"'{theme.md(name)}' was already recorded (same ASIN). Saved this as its newest observation.")
    else:
        st.success(f"'{theme.md(name)}' has newer data already. Saved this as an older observation in its history.")


def _csv_template() -> str:
    return (
        "title,author,format,category,price,rating,reviews,bsr,bsr_store,list_position,pages,publication_date,url,"
        "captured_at,notes\n"
        "Example Book Title,Example Author,paperback,Medical Education,14.99,4.4,215,48210,books,,180,2024-05-01,,"
        f"{datetime.now(timezone.utc).date().isoformat()},Replace this row with your own research\n"
    )


def _csv_import(ctx: AppContext, niche_id: int) -> None:
    with st.expander("Accepted columns"):
        st.markdown(
            "\n".join(f"- **{field}**: {', '.join(aliases)}" for field, aliases in COLUMN_ALIASES.items())
            + "\n\nOnly **title** is required. Columns with review text, descriptions or book content are refused. "
            "A row with the same ASIN as a recorded book is saved as a new observation of that book."
        )
        st.download_button("Download a CSV template", _csv_template(), file_name="competitor-template.csv",
                           mime="text/csv", icon=":material/download:")
    upload = st.file_uploader("CSV file (UTF-8, up to 2 MB)", type=["csv"], key=f"csv_{niche_id}", max_upload_size=25)
    if upload is None:
        return
    data = upload.getvalue()
    try:
        preview = parse_competitor_csv(upload.name, data, _niche_store(ctx, niche_id))
    except (UploadError, CsvImportError) as exc:
        st.error(f"File refused. {exc}")
        return
    st.markdown(
        f"**{theme.md(preview.filename)}**: {preview.total_rows} rows, **{len(preview.valid_rows)} valid**, "
        f"{len(preview.errors)} with errors."
    )
    for warning in preview.warnings:
        st.warning(theme.no_images(warning))
    if preview.errors:
        st.dataframe([{"Row": e.row, "Problem": e.message} for e in preview.errors], hide_index=True, width="stretch")
    if preview.valid_rows:
        st.dataframe(
            [{"Row": r, "Title": i.title, "ASIN": i.asin, "Price": None if i.price_usd is None else _money(int(i.price_usd * 100), i.currency),
              "Rating": i.rating, "Reviews": i.review_count, "BSR": i.best_sellers_rank}
             for r, i in preview.valid_rows],
            hide_index=True, width="stretch",
        )
    digest = hashlib.sha256(data + str(niche_id).encode()).hexdigest()
    done = st.session_state.setdefault("imported_csv", set())
    if digest in done:
        st.success("This file has been imported into this niche.")
        return
    if preview.valid_rows and st.button(f"Import {len(preview.valid_rows)} valid rows", type="primary"):
        try:
            with session_scope(ctx.session_factory) as session:
                summary = research.import_competitors(session, niche_id, preview)
        except research.ResearchError as exc:
            st.error(str(exc))
            return
        done.add(digest)
        st.success(
            f"Imported: {summary.created} new, {summary.updated} updated, {summary.history_only} added as history, "
            f"{summary.skipped_rows} rows skipped."
        )


CLASS_CHOICES = [RELEVANCE_LABELS[r] for r in Relevance]
CLASS_BY_LABEL = {RELEVANCE_LABELS[r]: r for r in Relevance}


def _competitor_list(ctx: AppContext, niche_id: int) -> None:
    c1, c2, c3 = st.columns([2, 1, 1])
    search = c1.text_input("Search title, author, category or ASIN", key="comp_search")
    fmt = c2.selectbox("Format", FORMAT_OPTIONS, key="comp_format",
                       format_func=lambda f: "All formats" if f is None else f.value.title())
    relevance = c3.selectbox("Class", [None] + list(Relevance), key="comp_class",
                             format_func=lambda r: "All classes" if r is None else RELEVANCE_LABELS[r])
    with session_scope(ctx.session_factory) as session:
        comps = research.list_competitors(session, niche_id, search=search, book_format=fmt, relevance=relevance)
        described = not research.niche_profile(research.get_niche(session, niche_id)).is_empty
        rows = [
            {"ID": c.id, "Class": RELEVANCE_LABELS[c.relevance] if c.relevance else None,
             "Set by": None if c.relevance_source is None else (
                 "You" if c.relevance_source == RelevanceSource.OWNER else "App"),
             "Why": c.relevance_reason,
             "Title": c.title, "Author": c.author, "ASIN": c.asin,
             "Format": c.book_format.value if c.book_format else None, "Price": _money(c.price_cents, c.currency),
             "Rating": c.rating, "Reviews": c.review_count, "BSR": c.best_sellers_rank,
             "BSR in": BSR_STORE_LABELS[c.bsr_store] if c.best_sellers_rank and c.bsr_store else None,
             "List #": c.list_position,
             "Captured": c.captured_at.strftime("%Y-%m-%d"), "Observations": len(c.snapshots),
             "Link": c.amazon_url}
            for c in comps
        ]
        choices = {c.id: f"{c.title} ({c.asin or 'no ASIN'})" for c in comps}
    if not rows:
        st.caption("No competitors match.")
        return
    if not described:
        st.info("Describe your planned book (above) to sort these books into direct, related, indirect and "
                "unrelated competitors.")
    editor_key = "comp_classes_" + hashlib.sha256(repr([(r["ID"], r["Class"]) for r in rows]).encode()).hexdigest()[:12]
    edited = st.data_editor(
        rows, hide_index=True, width="stretch", key=editor_key, num_rows="fixed",
        disabled=[k for k in rows[0] if k != "Class"],
        column_config={
            "Class": st.column_config.SelectboxColumn(
                "Class", options=CLASS_CHOICES,
                help="Change a class here and press Save class changes. Your choice is kept from then on."),
            "Link": st.column_config.LinkColumn("Link", display_text="open"),
        },
    )
    edited_rows = edited.to_dict(orient="records") if hasattr(edited, "to_dict") else list(edited)
    before = {r["ID"]: r["Class"] for r in rows}
    changes = {r["ID"]: r["Class"] for r in edited_rows if r.get("Class") and r["Class"] != before.get(r["ID"])}
    st.caption("Empty cells are unknown, not zero. Unrelated books are kept and shown, but not counted as "
               "competition.")
    if changes and st.button(f"Save class changes ({len(changes)})", type="primary", key="save_classes"):
        with session_scope(ctx.session_factory) as session:
            for comp_id, label in changes.items():
                research.set_competitor_relevance(session, comp_id, CLASS_BY_LABEL[label])
        _flash(f"Saved {len(changes)} class change(s). They are kept when the app sorts the books again.")
    selected = st.selectbox("Open a competitor", list(choices), format_func=choices.get, key="comp_open")
    if selected is not None:
        _competitor_detail(ctx, selected)


def _competitor_detail(ctx: AppContext, competitor_id: int) -> None:
    with session_scope(ctx.session_factory) as session:
        comp = session.get(research.Competitor, competitor_id)
        if comp is None:
            st.warning("That competitor no longer exists.")
            return
        details = {k: getattr(comp, k) for k in ("title", "author", "book_format", "category", "page_count", "notes",
                                                 "import_note", "list_name", "relevance", "relevance_source",
                                                 "relevance_reason")}
        history = [
            {"Captured": s.captured_at.strftime("%Y-%m-%d"), "Price": _money(s.price_cents, s.currency), "Rating": s.rating,
             "Reviews": s.review_count, "BSR": s.best_sellers_rank,
             "BSR in": BSR_STORE_LABELS[s.bsr_store] if s.best_sellers_rank and s.bsr_store else None,
             "List #": s.list_position,
             "Source": s.research_source.source_type.value if s.research_source else None}
            for s in research.competitor_history(session, competitor_id)
        ]
    if details["import_note"]:
        st.caption(f"From the last import: {theme.md(details['import_note'])}")
    if details["relevance"]:
        by_owner = details["relevance_source"] == RelevanceSource.OWNER
        st.markdown(f"**Class: {RELEVANCE_LABELS[details['relevance']]}** "
                    + ("(set by you)" if by_owner else f"({theme.no_images(details['relevance_reason'])})"))
        if by_owner and st.button("Let the app decide the class again", key=f"auto_class_{competitor_id}"):
            with session_scope(ctx.session_factory) as session:
                research.set_competitor_relevance(session, competitor_id, None)
            _flash("The app sorts this book again from your planned book.")
    st.subheader("Observation history")
    st.dataframe(history, hide_index=True, width="stretch")
    ranked = [h for h in history if h["BSR"] is not None]
    store = ranked[-1]["BSR in"] if ranked else None
    ranks = [(h["Captured"], h["BSR"]) for h in ranked if h["BSR in"] == store]  # one store per chart
    if len(ranks) >= 2:
        st.line_chart({"Best Sellers Rank": {d: r for d, r in ranks}}, x_label="Captured", y_label="BSR (lower is better)")
    st.caption("To record new prices, ratings or rank, add the book again (same link or ASIN) on the Add a book tab.")

    with st.form(f"edit_{competitor_id}"):
        st.markdown("**Correct details**")
        title = st.text_input("Title", value=details["title"], max_chars=500)
        author = st.text_input("Author", value=details["author"] or "", max_chars=300)
        fmt = st.selectbox("Format", FORMAT_OPTIONS, index=FORMAT_OPTIONS.index(details["book_format"]),
                           format_func=lambda f: "Unknown" if f is None else f.value.title())
        category = st.text_input("Category", value=details["category"] or "", max_chars=300)
        pages = st.number_input("Pages", min_value=1, max_value=5000, value=details["page_count"], step=1)
        notes = st.text_area("Notes", value=details["notes"] or "", max_chars=2000)
        if st.form_submit_button("Save changes"):
            try:
                with session_scope(ctx.session_factory) as session:
                    research.update_competitor_details(session, competitor_id, title=title, author=author,
                                                       book_format=fmt, category=category, page_count=pages,
                                                       notes=notes)
                st.success("Details saved.")
            except ValidationError as exc:
                st.error(f"Not saved. {_validation_message(exc)}")

    with st.form(f"delete_{competitor_id}"):
        st.markdown("**Delete this competitor**")
        sure = st.checkbox("I understand this also deletes its observation history")
        if st.form_submit_button("Delete competitor", type="secondary"):
            if not sure:
                st.error("Tick the box to confirm.")
            else:
                with session_scope(ctx.session_factory) as session:
                    research.delete_competitor(session, competitor_id)
                _flash("Competitor deleted.")


# --- Opportunities --------------------------------------------------------------------

def render_opportunities(ctx: AppContext) -> None:
    st.title("Opportunities")
    _show_flash()
    st.caption(DISCLAIMER)
    _overview(ctx)
    if ctx.settings.feature_niche_recommendations:
        _recommendations_panel(ctx)
    niche_id = _niche_picker(ctx, "opp_niche")
    if niche_id is None:
        st.info("Create a niche and record competitors in the Market Scanner first.")
        theme.link("market-scanner", "Open the Market Scanner", icon=":material/travel_explore:")
        return

    if st.button("Score this niche now", type="primary", icon=":material/calculate:"):
        with session_scope(ctx.session_factory) as session:
            opportunities.run_scoring(session, niche_id)
        st.toast("Scored.")
    with session_scope(ctx.session_factory) as session:
        latest = opportunities.latest_score(session, niche_id)
        result = opportunities.load_result(latest) if latest else None
    if result is None:
        st.info("This niche has not been scored yet.")
    else:
        _show_result(ctx, niche_id, result)

    st.divider()
    _evidence_section(ctx, niche_id)
    st.divider()
    _weights_editor(ctx)
    _history(ctx, niche_id)


def _overview(ctx: AppContext) -> None:
    with session_scope(ctx.session_factory) as session:
        rows = []
        for niche in research.list_niches(session):
            latest = opportunities.latest_score(session, niche.id)
            result = opportunities.load_result(latest) if latest else None
            rows.append((result, {
                "Niche": niche.name,
                "Verdict": plain.short_result(result),
                "Score": result.overall_score if result else None,
                "Scored": result.scored_at.strftime("%Y-%m-%d") if result else None,
            }))
    if rows:
        rows.sort(key=lambda r: (r[0] is None, r[0].rank_key if r[0] else ()))
        st.dataframe([row for _, row in rows], hide_index=True, width="stretch")


VERDICT_MARKS = {plain.YES: "✓", plain.MAYBE: "?", plain.NO: "✕", plain.WAIT: "…"}
SIGNAL_MARKS = {plain.GOOD: "✓", plain.MIDDLE: "~", plain.BAD: "!", plain.UNKNOWN: "?"}


def _show_result(ctx: AppContext, niche_id: int, result: OpportunityResult) -> None:
    """One plain verdict, why, and what to add next. The numbers behind it are folded away underneath."""
    with session_scope(ctx.session_factory) as session:
        view = niche_verdict.view(session, niche_id, result)
    verdict = view.verdict
    if message := st.session_state.pop(f"verdict_saved_{niche_id}", None):
        st.success(message)
        st.toast(message)  # seen from anywhere on a phone, where the verdict may be off the screen
    with st.container(border=True, key=f"verdict_{niche_id}"):
        st.html(f'<div class="kdp-verdict {verdict.kind}"><span class="m">{VERDICT_MARKS[verdict.kind]}</span><div>'
                f'<div class="h">{theme.esc(verdict.headline)}</div><div class="s">{theme.esc(verdict.summary)}</div>'
                "</div></div>")
        if view.outdated:
            st.warning("You added or changed something after this verdict was made.")
            if st.button("Update the verdict", type="primary", icon=":material/refresh:", key=f"verdict_again_{niche_id}"):
                with session_scope(ctx.session_factory) as session:
                    opportunities.run_scoring(session, niche_id)
                st.session_state[f"verdict_saved_{niche_id}"] = "The verdict is up to date."
                st.rerun()
        if verdict.signals:
            st.markdown("**What the app sees so far**" if verdict.kind == plain.WAIT else "**Why**")
            st.html("".join(
                f'<div class="kdp-check"><span class="dot {s.state}">{SIGNAL_MARKS[s.state]}</span><div>'
                f'<div class="name">{theme.esc(s.name)}</div><div class="why">{theme.esc(s.text)}</div></div></div>'
                for s in verdict.signals))
        st.caption("This rates the whole niche, not one book.")
        if not view.outdated:
            _next_steps(ctx, niche_id, view)
    _result_numbers(ctx, result)


def _next_steps(ctx: AppContext, niche_id: int, view: niche_verdict.NicheView) -> None:
    verdict = view.verdict
    if verdict.needed:
        smaller = next((i for i in verdict.ideas if i.kind == plain.SMALLER), None)
        if smaller is not None:
            st.info("This list already looks hard to break into"
                    + (", so the best it can get is a maybe" if verdict.hard else "")
                    + f". **{smaller.title}** before you spend time on the steps below. {smaller.how}")
        st.markdown("**Add this to get a verdict**")
        for i, step in enumerate(verdict.needed, 1):
            st.markdown(f"{i}. **{step.title}.** {step.how}" if not step.title.endswith("?")
                        else f"{i}. **{step.title}** {step.how}")
        here = [s for s in verdict.needed if s.kind in (plain.RANKS, plain.NOTE)]
        if here and not any(s.kind == plain.BOOKS for s in verdict.needed):
            _add_here_form(ctx, niche_id, view, here)
    ideas = [i for i in verdict.ideas if not (verdict.needed and i.kind == plain.SMALLER)]
    if ideas:
        st.markdown("**What to do next**" if verdict.kind != plain.WAIT else "**Also worth doing**")
        for idea in ideas:
            st.markdown(f"- **{idea.title}{'' if idea.title.endswith('?') else '.'}** {idea.how}")
        if any(i.kind == plain.NOTE for i in ideas):
            st.caption("Add your answers, with a rating from 1 (poor) to 5 (excellent), under Your research notes on the "
                       "Opportunities page.")
        if any(i.kind == plain.MAKE for i in ideas):
            theme.link("create-book", "Open Create a book", icon=":material/auto_stories:")


def _add_here_form(ctx: AppContext, niche_id: int, view: niche_verdict.NicheView, steps: list[plain.NextStep]) -> None:
    """The missing ranks and notes, typed right under the verdict. Any part can be left empty."""
    verdict = view.verdict
    with st.form(f"verdict_add_{niche_id}"):
        ranks: dict[int, int | None] = {}
        if any(s.kind == plain.RANKS for s in steps):
            where = BSR_STORE_LABELS[verdict.rank_store or BsrStore.BOOKS]
            if len(view.rank_books) < verdict.ranks_needed:
                st.caption("Not enough saved books of this kind are left to look up. Paste a longer list.")
            else:
                spare = len(view.rank_books) > verdict.ranks_needed
                n = verdict.ranks_needed
                st.markdown(f"**Best Sellers Rank in {where}**"
                            + (f"  \nAny {n} of these {len(view.rank_books)} will do." if spare else ""))
            for book in view.rank_books:
                name = book.title if len(book.title) <= 60 else book.title[:59].rstrip() + "…"
                place = f"#{book.list_position} " if book.list_position else ""
                c1, c2 = st.columns([3, 2], vertical_alignment="bottom")
                ranks[book.competitor_id] = c1.number_input(
                    theme.md(f"{place}{name}"), min_value=1, value=None, step=1, placeholder="e.g. 12345",
                    key=f"verdict_rank_{book.competitor_id}")
                c2.link_button("Open it on Amazon" if book.is_page else "Find it on Amazon", book.url,
                               icon=":material/open_in_new:")
        answers: dict[ScoreFactor, tuple[int | None, str]] = {}
        for step in steps:
            if step.kind == plain.NOTE and step.factor is not None:
                key = f"{niche_id}_{step.factor.value}"
                text = st.text_area(step.title, max_chars=2000, key=f"verdict_note_{key}",
                                    placeholder="One sentence is enough")
                rating = st.radio(f"Your rating: {step.scale}", [1, 2, 3, 4, 5], index=None,
                                  horizontal=True, key=f"verdict_rating_{key}")
                answers[step.factor] = (rating, text)
        if not st.form_submit_button("Save and check again", type="primary", icon=":material/check:"):
            return
    typed = {book_id: int(rank) for book_id, rank in ranks.items() if rank}
    notes, problems = [], []
    for factor, (rating, text) in answers.items():
        if rating is None and not text.strip():
            continue
        if rating is None:
            problems.append("Pick a rating from 1 to 5 for your answer.")
        elif len(text.strip()) < 10:
            problems.append("Write a few more words in your answer (at least 10 characters).")
        else:
            notes.append(EvidenceInput(factor=factor, rating=rating, note=text))
    if problems:
        st.error("Not saved. " + " ".join(dict.fromkeys(problems)))
        return
    if not typed and not notes:
        st.warning("Type at least one rank or an answer first.")
        return
    try:
        with session_scope(ctx.session_factory) as session:
            result = niche_verdict.add_missing(session, niche_id, ranks=typed, store=verdict.rank_store, notes=notes)
    except (ValidationError, research.ResearchError) as exc:
        st.error(f"Not saved. {_validation_message(exc) if isinstance(exc, ValidationError) else exc}")
        return
    st.session_state[f"verdict_saved_{niche_id}"] = (
        "Saved. Here is your verdict." if result.status == ScoreStatus.SCORED
        else "Saved. A little more is needed, see below.")
    st.rerun()


def _result_numbers(ctx: AppContext, result: OpportunityResult) -> None:
    """The scoring engine's own numbers, for when the owner wants to see them."""
    with st.expander("The numbers behind this", icon=":material/calculate:"):
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Opportunity score", "Not scored yet" if result.overall_score is None
                  else f"{result.overall_score:.1f} / 100",
                  help="Higher is better. 70 or more is a yes, unless competition is hard.")
        c2.metric("Confidence", result.confidence.value.title())
        c3.metric("Age of the numbers", result.freshness.value.title(),
                  help=None if result.newest_age_days is None else f"The newest are {result.newest_age_days} days old")
        c4.metric("Information you have", f"{result.weight_coverage:.0%}",
                  help="A verdict needs at least 70% of it, reader demand included")
        difficulty = (result.competition_difficulty_score if ctx.settings.feature_competitor_difficulty else None)
        if difficulty is not None:
            st.metric("Competition difficulty (100 is the hardest)", f"{difficulty:.1f} / 100")
            st.caption("A high number here is bad news, not a good score. Best-seller lists often reach 90, because "
                       "their books already have thousands of ratings.")
        else:
            st.metric("Competition difficulty (100 is the hardest)",
                      "Not scored" if ctx.settings.feature_competitor_difficulty else "Switched off",
                      help=result.competition_difficulty_reason if ctx.settings.feature_competitor_difficulty
                      else "Switched off by KDP_FEATURE_COMPETITOR_DIFFICULTY")
        if result.competition_level or result.market_relevance is not None or result.scored_books is not None:
            d1, d2, d3 = st.columns(3)
            d1.metric("Competition level", (result.competition_level or "Not scored").capitalize(),
                      help="Low is easier to enter, high is harder")
            d2.metric("Direct or related", "Not sorted" if result.market_relevance is None
                      else f"{result.market_relevance:.0%}",
                      help="Share of the sorted books that compete with your planned book")
            d3.metric("Books measured", "0" if not result.scored_books else f"{result.scored_books:g}",
                      help="Direct competitors count 1, related ones 0.5; indirect and unrelated are not scored")
        for reason in result.reasons:
            st.markdown(f"- {theme.no_images(reason)}")
        st.dataframe(
            [{"Factor": f.label, "Score": None if f.score is None else round(f.score, 1), "Weight": f"{f.weight}%",
              "How it is scored": f.method}
             for f in result.factors],
            hide_index=True, width="stretch",
        )
        st.caption(f"Every factor runs from 0 to 100 and higher is better. Empty means not scored yet. "
                   f"Scored {result.scored_at:%Y-%m-%d %H:%M} UTC.")
    with st.expander("Evidence behind each factor"):
        for f in result.factors:
            st.markdown(f"**{f.label}**")
            for line in f.evidence or ["No evidence recorded."]:
                st.markdown(f"- {theme.no_images(line)}")
        if result.demand_indicators:
            st.markdown("**Other signs that readers are active** (none of them is a sales figure)")
            for line in result.demand_indicators:
                st.markdown(f"- {theme.no_images(line)}")
        if result.missing_information:
            st.markdown("**Everything that could still be added**")
            for line in result.missing_information:
                st.markdown(f"- {theme.no_images(line)}")


def _recommendations_panel(ctx: AppContext) -> None:
    st.subheader("Rank niches for your budget")
    st.caption("Recommendations use saved opportunity scores and your own startup-cost estimates. Missing costs are "
               "not guessed; niches without a score are not ranked.")
    with session_scope(ctx.session_factory) as session:
        niches = research.list_niches(session)
    categories = sorted({n.category_name for n in niches if n.category_name})
    c1, c2 = st.columns(2)
    category = c1.selectbox("Category filter", ["All categories", *categories], key="recommend_category")
    use_budget = c2.checkbox("Filter by budget", key="recommend_use_budget")
    budget = c2.number_input("Maximum startup budget (USD)", min_value=0.0, max_value=1_000_000.0,
                             value=500.0, step=50.0, disabled=not use_budget, key="recommend_budget")
    with session_scope(ctx.session_factory) as session:
        ranked = opportunities.recommend_niches(
            session, category_query=None if category == "All categories" else category,
            budget_cents=int(round(budget * 100)) if use_budget else None,
        )
    if not ranked:
        st.info("No scored niches match these filters. Add owner-entered startup estimates to use the budget filter.")
        return
    st.dataframe([{"Rank": i, "Niche": row.name, "Category": row.category,
                   "Score": round(row.score, 1), "Confidence": row.confidence, "Freshness": row.freshness,
                   "Startup estimate": None if row.startup_cost_cents is None else f"${row.startup_cost_cents / 100:,.2f}",
                   "Verdict": row.verdict} for i, row in enumerate(ranked, 1)],
                 hide_index=True, width="stretch")
    with st.expander("Recommendation rationale"):
        for row in ranked:
            st.markdown(f"**{row.name}**")
            for reason in row.rationale:
                st.markdown(f"- {theme.no_images(reason)}")


def _evidence_section(ctx: AppContext, niche_id: int) -> None:
    st.subheader("Your research notes")
    st.caption(
        "Reader problems and content gaps, production feasibility and long-term relevance can only come from "
        "your judgment. Rate each note 1 (poor) to 5 (excellent) and say what it is based on."
    )
    with st.form("add_evidence", clear_on_submit=True):
        factor = st.selectbox("Factor", list(ScoreFactor), format_func=SCORE_FACTOR_LABELS.get,
                              index=list(ScoreFactor).index(ScoreFactor.CONTENT_GAPS))
        rating = st.slider("Your rating", 1, 5, 3)
        note = st.text_area("What you found (at least 10 characters)", max_chars=2000)
        c1, c2 = st.columns(2)
        source = c1.text_input("Source link (optional)", max_chars=2000)
        observed = c2.date_input("Date observed", value="today", max_value="today")
        if st.form_submit_button("Add note"):
            try:
                data = EvidenceInput(factor=factor, rating=rating, note=note, source_url=source,
                                     observed_at=_as_datetime(observed))
                with session_scope(ctx.session_factory) as session:
                    research.add_evidence(session, niche_id, data)
                st.success("Note added. Score the niche again to include it.")
            except ValidationError as exc:
                st.error(f"Not saved. {_validation_message(exc)}")

    with session_scope(ctx.session_factory) as session:
        notes = [(n.id, SCORE_FACTOR_LABELS[n.factor], n.rating, n.note, n.observed_at.strftime("%Y-%m-%d"),
                  n.research_source.url if n.research_source else None)
                 for n in research.list_evidence(session, niche_id)]
    if not notes:
        st.caption("No notes yet.")
        return
    st.dataframe([{"Factor": f, "Rating": r, "Note": t, "Observed": d, "Source": s} for _, f, r, t, d, s in notes],
                 hide_index=True, width="stretch")
    with st.form("delete_evidence"):
        target = st.selectbox("Delete a note", [n[0] for n in notes],
                              format_func=lambda i: next(f"{n[1]}: {n[3][:60]}" for n in notes if n[0] == i))
        sure = st.checkbox("Confirm delete")
        if st.form_submit_button("Delete note"):
            if not sure:
                st.error("Tick the box to confirm.")
            else:
                with session_scope(ctx.session_factory) as session:
                    research.delete_evidence(session, target)
                _flash("Note deleted.")


def _weights_editor(ctx: AppContext) -> None:
    with session_scope(ctx.session_factory) as session:
        current = opportunities.load_weights(session)
    with st.expander("Scoring weights"):
        st.caption("Whole percentages that must add up to 100. Changes apply to the next scoring run.")
        with st.form("weights"):
            values = {
                f: st.number_input(SCORE_FACTOR_LABELS[f], min_value=0, max_value=100, value=current.weights[f],
                                   step=1, key=f"w_{f.value}")
                for f in ScoreFactor
            }
            c1, c2 = st.columns(2)
            save = c1.form_submit_button("Save weights", type="primary")
            reset = c2.form_submit_button("Reset to defaults")
        if save or reset:
            try:
                weights = ScoringWeights(weights=dict(DEFAULT_WEIGHTS) if reset else {f: int(v) for f, v in values.items()})
                with session_scope(ctx.session_factory) as session:
                    opportunities.save_weights(session, weights)
            except ValidationError as exc:
                st.error(f"Not saved. {_validation_message(exc)}")
            else:
                for f in ScoreFactor:  # reload the inputs from the saved values
                    st.session_state.pop(f"w_{f.value}", None)
                _flash("Weights reset to the defaults." if reset else "Weights saved.")


def _history(ctx: AppContext, niche_id: int) -> None:
    with session_scope(ctx.session_factory) as session:
        rows = [
            {"Scored": h.scored_at.strftime("%Y-%m-%d %H:%M"),
             "Verdict": plain.short_result(opportunities.load_result(h)), "Score": h.overall_score,
             "Confidence": h.confidence.value.title(),
             "Competitors": h.competitor_count, "Weight scored": f"{h.weight_coverage:.0%}"}
            for h in opportunities.score_history(session, niche_id)
        ]
        trend = trends.opportunity_trend(session, niche_id)
    if rows:
        with st.expander(f"Score history ({len(rows)}) · trend: {trends.LABELS[trend.status].lower()}"):
            st.markdown(f"**Trend.** {theme.md(trend.summary)}")
            for item in trend.factor_changes:
                st.markdown(f"- {theme.md(item)}")
            for note in trend.notes:
                st.caption(theme.md(note))
            st.dataframe(rows, hide_index=True, width="stretch")


# --- Research Library -----------------------------------------------------------------

def render_research_library(ctx: AppContext) -> None:
    st.title("Research Library")
    _show_flash()
    st.caption(COMPLIANCE_NOTE)
    with session_scope(ctx.session_factory) as session:
        has_niches = bool(research.list_niches(session))
    if not has_niches:
        st.info("No research yet. Create a niche in the Market Scanner to start.")
        theme.link("market-scanner", "Open the Market Scanner", icon=":material/travel_explore:")
        return
    sources_tab, add_tab, report_tab = st.tabs(["Sources", "Add a public source", "Reports"])
    with sources_tab:
        c1, c2 = st.columns(2)
        with c1:
            niche_id = _niche_picker(ctx, "lib_niche", allow_all=True)
        stype = c2.selectbox("Source type", [None] + list(SourceType), key="lib_type",
                             format_func=lambda t: "All types" if t is None else t.value.replace("_", " ").title())
        with session_scope(ctx.session_factory) as session:
            rows = [
                {"Captured": s.captured_at.strftime("%Y-%m-%d"), "Niche": s.niche.name if s.niche else None,
                 "Type": s.source_type.value, "Link": s.url, "Notes": s.notes}
                for s in research.list_sources(session, niche_id, stype)
            ]
        if rows:
            st.dataframe(rows, hide_index=True, width="stretch",
                         column_config={"Link": st.column_config.LinkColumn("Link")})
        else:
            st.caption("No sources match.")
    with add_tab:
        st.caption("Record a permitted public page you used, for example a forum thread, a search-trends page "
                   "or a publisher's guide. Write what it showed in your own words.")
        target = _niche_picker(ctx, "lib_add_niche")
        with st.form("add_source", clear_on_submit=True):
            url = st.text_input("Link *", max_chars=2000)
            notes = st.text_area("What it shows *", max_chars=2000)
            captured = st.date_input("Date viewed", value="today", max_value="today")
            if st.form_submit_button("Save source", type="primary"):
                try:
                    data = PublicSourceInput(url=url, notes=notes, captured_at=_as_datetime(captured))
                    with session_scope(ctx.session_factory) as session:
                        research.add_public_source(session, target, data)
                    st.success("Source saved.")
                except ValidationError as exc:
                    st.error(f"Not saved. {_validation_message(exc)}")
    with report_tab:
        target = _niche_picker(ctx, "lib_report_niche")
        st.markdown("Download the research report for this niche. It uses the latest saved score.")
        report_downloads(ctx, target)


def report_downloads(ctx: AppContext, niche_id: int) -> None:
    """Download buttons for one niche's research report (Markdown, CSV, JSON and PDF) and a preview."""
    with session_scope(ctx.session_factory) as session:
        data = opportunities.build_report_data(session, niche_id)
    markdown = render_markdown(data)
    c1, c2, c3, c4 = st.columns(4)
    c1.download_button("Report (Markdown)", markdown, file_name=report_filename(data.niche_name, "md", data.generated_at),
                       mime="text/markdown", icon=":material/description:")
    c2.download_button("Competitors (CSV)", render_competitors_csv(data.competitors),
                       file_name=report_filename(data.niche_name, "csv", data.generated_at), mime="text/csv",
                       icon=":material/table:")
    c3.download_button("Full data (JSON)", render_json(data),
                       file_name=report_filename(data.niche_name, "json", data.generated_at),
                       mime="application/json", icon=":material/data_object:")
    c4.download_button("Report (PDF)", render_report_pdf(markdown, title=f"Research report: {data.niche_name}"),
                       file_name=report_filename(data.niche_name, "pdf", data.generated_at),
                       mime="application/pdf", icon=":material/picture_as_pdf:")
    with st.expander("Preview the report"):
        st.markdown(theme.no_images(markdown))
