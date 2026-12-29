"""My books (v0.17.3): every book in one place, with Open, Download and Delete."""

from __future__ import annotations

import streamlit as st

from kdp_autopilot.db.session import session_scope
from kdp_autopilot.makers.kinds import PAGE_KINDS, TRACING, get_kind
from kdp_autopilot.services import book_factory as bf
from kdp_autopilot.services import coloring as cs
from kdp_autopilot.services import home
from kdp_autopilot.services import library as lib
from kdp_autopilot.services.bootstrap import AppContext
from kdp_autopilot.ui import theme
from kdp_autopilot.ui.pages import _ago, _open_page
from kdp_autopilot.ui.research_pages import _flash, _show_flash

KIND_LABELS = {home.TEXT: "Written book", home.COLORING: "Coloring book", home.PUZZLE: "Puzzle book",
               home.JOURNAL: "Journal or planner", TRACING: "Tracing book",
               **{k: get_kind(k).label for k in PAGE_KINDS}}
# The page that opens each kind of book from the start (the card's own page is its next step).
OPEN_PAGES = {home.TEXT: "create-book", home.COLORING: "coloring-book", home.PUZZLE: "puzzle-book",
              home.JOURNAL: "journal-maker", TRACING: "tracing-book",
              **{k: get_kind(k).page_key for k in PAGE_KINDS}}
ALL = "all"


def render_my_books(ctx: AppContext) -> None:
    st.title("My books")
    _show_flash()
    if message := st.session_state.pop("lib_error", None):
        st.error(message)
    st.caption("Every book you have worked on. Open one to carry on, download its text and files as one ZIP, or "
               "delete it.")
    root = ctx.settings.resolved_data_dir
    with session_scope(ctx.session_factory) as session:
        cards = home.overview(session, root).books
        downloadable = {c.book_id: lib.has_files(session, root, c.kind, c.book_id) for c in cards}
    if not cards:
        st.info("No books yet. Start one with Create a book, Coloring book, Puzzle book, Journal and planner, "
                "Tracing book or Why book.")
    else:
        left, right = st.columns([3, 2])
        query = left.text_input("Find a book", key="lib_q", placeholder="A word from the title")
        kinds = [ALL, *[k for k in KIND_LABELS if any(c.kind == k for c in cards)]]
        kind = right.selectbox("Kind", kinds, key="lib_kind",
                               format_func=lambda k: "All books" if k == ALL else KIND_LABELS[k])
        shown = [c for c in cards if (kind == ALL or c.kind == kind)
                 and all(w in c.title.lower() for w in query.lower().split())]
        st.caption(f"{len(shown)} of {len(cards)} book(s).")
        for card in shown:
            _book_row(ctx, card, downloadable[card.book_id])
    _deleted(ctx)


def _book_row(ctx: AppContext, card: home.BookCard, has_files: bool) -> None:
    key = card.book_id
    with st.container(border=True, key=f"lib_card_{key}"):
        info, actions = st.columns([3, 2], vertical_alignment="center")
        with info:
            st.html(f'<div class="kdp-book-title">{theme.esc(card.title)}</div>'
                    f'<div style="margin:0.35rem 0 0.2rem">{theme.pill(card.stage)} '
                    f'{theme.pill(KIND_LABELS.get(card.kind, card.kind), "color")}</div>'
                    f'<div class="kdp-muted">{theme.esc(card.detail)}'
                    + (f' · updated {theme.esc(_ago(card.updated_at))}' if card.updated_at else "") + "</div>")
        with actions:
            _open_page(OPEN_PAGES.get(card.kind, card.page_key), "Open", key=f"lib_open_{key}",
                       icon=":material/open_in_new:", primary=True, select=(card.kind, card.book_id))
            if has_files:
                st.download_button("Download (ZIP)", data=_zip(ctx, card.kind, card.book_id),
                                   file_name=f"{lib.slug(card.title)}.zip", mime="application/zip",
                                   key=f"lib_dl_{key}", icon=":material/download:", width="stretch")
            else:
                st.caption("Nothing to download yet.")
            with st.popover("Delete", icon=":material/delete:", width="stretch"):
                if card.kind == home.TEXT:
                    st.caption("The book leaves every list and page. Its records are kept (the app never erases "
                               "approved text), so you can restore it under 'Deleted books' below.")
                else:
                    st.caption("The book and its files are deleted for good. Download them first if you want "
                               "to keep a copy. A book approved for KDP is taken off your lists instead, with "
                               "its files and approval history kept, so you can restore it below.")
                sure = st.checkbox(f"Yes, delete '{card.title}'", key=f"lib_sure_{key}")
                if st.button("Delete this book", type="primary", key=f"lib_del_{key}", disabled=not sure):
                    try:
                        with session_scope(ctx.session_factory) as session:
                            message = lib.delete(session, ctx.settings.resolved_data_dir, card.kind, card.book_id,
                                                 confirmed=sure)
                    except lib.LibraryError as exc:
                        st.session_state["lib_error"] = str(exc)
                        st.rerun()
                    _flash(message)


def _zip(ctx: AppContext, kind: str, book_id: str):
    """Made only when Download is pressed (reading every book's files on each visit would be slow)."""
    def make() -> bytes:
        with session_scope(ctx.session_factory) as session:
            return lib.package(session, ctx.settings.resolved_data_dir, kind, book_id)[1]
    return make


def _deleted(ctx: AppContext) -> None:
    with session_scope(ctx.session_factory) as session:
        rows = [(home.TEXT, p.id, bf.book_title(p), when[:10]) for p, when in bf.list_deleted(session)]
        rows += [(b.kind or "coloring", b.id, b.title, when[:10]) for b, when in cs.list_hidden(session)]
    if not rows:
        return
    rows.sort(key=lambda r: r[3], reverse=True)
    st.divider()
    with st.expander(f"Deleted books ({len(rows)})", icon=":material/restore_from_trash:"):
        st.caption("Books you deleted whose records are kept. Restore one to see it in every list again.")
        for kind, book_id, title, when in rows:
            cols = st.columns([4, 1])
            cols[0].markdown(f"**{theme.md(title)}** · {KIND_LABELS.get(kind, 'Book').lower()} · deleted {when}")
            if cols[1].button("Restore", key=f"lib_restore_{kind}_{book_id}"):
                try:
                    with session_scope(ctx.session_factory) as session:
                        if kind == home.TEXT:
                            bf.restore_project(session, book_id)
                        else:
                            cs.restore_book(session, book_id)
                except (bf.FactoryError, cs.ColoringError) as exc:
                    st.session_state["lib_error"] = str(exc)
                    st.rerun()
                _flash(f"'{title}' was restored.")
