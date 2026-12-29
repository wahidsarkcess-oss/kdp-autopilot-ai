""""Make another like this": the next book of a series from a coloring book, puzzle book or journal.

Shared by the Coloring book, Puzzle book and Journal and planner pages. The new book keeps the settings, styles,
author, paper, cover colors and back text, gets new pages, and opens on its page. Its KDP listing starts from
this book's keywords, categories and price (``services/coloring_publishing.py``).
"""

from __future__ import annotations

import streamlit as st

from kdp_autopilot.db.session import session_scope
from kdp_autopilot.makers.kinds import get_kind
from kdp_autopilot.makers.large_print import TRIMS as LARGE_TRIMS
from kdp_autopilot.services import coloring as cs
from kdp_autopilot.services.bootstrap import AppContext

PREFIX = {"coloring": "cl", "puzzle": "pz", "journal": "jr"}


def render_make_another(ctx: AppContext, kind: str, book_id: str, trims: dict[str, str]) -> None:
    info = get_kind(kind)
    p = PREFIX[kind]
    with session_scope(ctx.session_factory) as session:
        book = cs.get_book(session, book_id, kind)
        designed = cs.is_designed(book)
        start = {"title": cs.next_volume_title(book.title), "subtitle": book.subtitle or "", "trim": book.trim_key,
                 "level": book.level, "count": len(cs.pages_of(book))}
        if cs.is_large_print(book):
            trims = {k: v for k, v in trims.items() if k in LARGE_TRIMS}
    with st.expander("Make another like this", icon=":material/library_add:"):
        st.caption(f"Starts the next book of a series: the same {info.level_word.lower()} and styles, author, "
                   f"paper, cover colors and back text, with every one of the {info.items} new. Its KDP listing "
                   "starts from this book's keywords, categories and price. You still check the new book, make its "
                   "files and approve it.")
        with st.form(f"{p}_another_{book_id}"):
            title = st.text_input("Title of the new book", start["title"], max_chars=200)
            subtitle = st.text_input("Subtitle (optional)", start["subtitle"], max_chars=250)
            trim_keys = list(trims)
            trim = st.selectbox("Book size", trim_keys, format_func=lambda k: trims[k],
                                index=trim_keys.index(start["trim"]) if start["trim"] in trim_keys else 0)
            levels = [k for k, _ in info.levels]
            labels = dict(info.levels)
            level = st.selectbox(info.level_word, levels, format_func=lambda k: labels[k],
                                 index=levels.index(start["level"]) if start["level"] in levels else 0)
            count = None if designed else st.number_input(
                f"Number of {info.items}", min_value=info.min_count, max_value=info.max_count,
                value=min(max(start["count"], info.min_count), info.max_count), step=1)
            go = st.form_submit_button("Make the new book", type="primary", icon=":material/library_add:")
    if not go:
        return
    try:
        with session_scope(ctx.session_factory) as session:
            new = cs.make_another(session, cs.get_book(session, book_id, kind), title=title, subtitle=subtitle,
                                  trim_key=trim, level=level, designs=None if count is None else int(count))
            new_id, new_title, count = new.id, new.title, len(cs.pages_of(new))
    except cs.ColoringError as exc:
        st.error(str(exc))
        return
    st.session_state[f"{p}_select_next"] = new_id  # the page opens on the new book
    st.session_state[f"{p}_flash"] = (f"'{new_title}' made with {count} new {info.items}. Look through them, "
                                      "then make its files.")
    st.rerun()
