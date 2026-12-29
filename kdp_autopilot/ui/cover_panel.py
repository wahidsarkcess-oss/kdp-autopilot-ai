"""The Cover step of a coloring book, puzzle book, simple journal or page book: pictures of every design to pick from.

UI only: the covers are drawn by ``services.book_covers`` and changes go through ``services.coloring.set_cover``.
"""

from __future__ import annotations

from collections.abc import Callable

import streamlit as st

from kdp_autopilot.coloring.book import PALETTES
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.makers.kinds import COVER_STYLES, PAGE_KINDS
from kdp_autopilot.services import book_covers as bc
from kdp_autopilot.services import coloring as cs
from kdp_autopilot.services.bootstrap import AppContext
from kdp_autopilot.services.production import load_spec

COLUMNS = 3
OLD_STYLES = dict(COVER_STYLES)


@st.cache_data(max_entries=120, show_spinner=False)
def _design_png(_ctx: AppContext, book_id: str, layout: str, colors: str, state: tuple) -> bytes:
    # ``state`` is only here so the cache forgets a picture when the book changes.
    with session_scope(_ctx.session_factory) as session:
        book = cs.get_book(session, book_id)
        return bc.preview_png(load_spec(session), book, files_root=_ctx.settings.resolved_data_dir, layout=layout,
                              colors=colors, width_px=320)


def render_cover_panel(ctx: AppContext, prefix: str, book_id: str, cover_png: bytes | None, act: Callable) -> None:
    """``act(change, message)`` runs one change on the book and reloads the page."""
    with session_scope(ctx.session_factory) as session:
        book = cs.get_book(session, book_id)
        kind, style, palette, newer = book.kind, book.cover_style, book.cover_palette, bc.is_new(book)
        state = (book.title, book.subtitle, book.author, book.level, book.trim_key, book.cover_seed, book.styles_json,
                 book.pages_json, book.options_json)
    if cover_png:
        st.image(cover_png, caption="Front cover", width=320)
    else:
        st.info("The cover preview could not be drawn.")
    if newer:
        if kind not in PAGE_KINDS:  # a page book has one design, and its colors are in Book details
            _colors(prefix, book_id, kind, palette, act)
            st.caption("Pick a design. Your title is on each one, so you can see how it reads.")
            _designs(ctx, prefix, book_id, kind, style, palette, state, act)
            if st.button("New picture", key=f"{prefix}_cnew_{book_id}", icon=":material/refresh:",
                         help="Draws the picture on the cover again, a little different."):
                act(lambda s, b: cs.set_cover(s, b, new_design=True), None)
        return
    _older(prefix, book_id, kind, style, palette, act)
    with st.expander("See the new covers for this book", icon=":material/auto_awesome:", expanded=True):
        st.caption("This book still has the older cover, and it stays as it is until you press “Use this design”. The "
                   "titles inside the book then change to match. After that, make the book files again. A book you "
                   "already approved needs your approval again.")
        _designs(ctx, prefix, book_id, kind, "", palette, state, act)


def _colors(prefix: str, book_id: str, kind: str, palette: str, act: Callable) -> None:
    sets = bc.color_sets(kind)
    chosen = st.selectbox("Colors", list(sets), index=list(sets).index(palette) if palette in sets else 0,
                          format_func=sets.get, key=f"{prefix}_pal_{book_id}")
    if chosen != palette:
        act(lambda s, b: cs.set_cover(s, b, palette=chosen), None)


def _designs(ctx: AppContext, prefix: str, book_id: str, kind: str, current: str, palette: str, state: tuple,
             act: Callable) -> None:
    designs = list(bc.layouts(kind).items())
    with st.container(key=f"kdp_grid_cov_{prefix}_{book_id}"):  # two designs per row on a phone (theme.CSS)
        for start in range(0, len(designs), COLUMNS):
            for column, (key, name) in zip(st.columns(COLUMNS), designs[start:start + COLUMNS]):
                with column:
                    try:
                        st.image(_design_png(ctx, book_id, key, palette, state), caption=name, width="stretch")
                    except Exception:  # noqa: BLE001 - one picture that fails must not hide the others
                        st.caption(f"{name} (no preview)")
                    if st.button("In use" if key == current else "Use this design", key=f"{prefix}_use_{key}_{book_id}",
                                 disabled=key == current, width="stretch"):
                        act(lambda s, b, k=key: cs.set_cover(s, b, style=k), f"Cover changed to “{name}”.")


def _older(prefix: str, book_id: str, kind: str, style: str, palette: str, act: Callable) -> None:
    if kind in PAGE_KINDS:
        return  # its colors are in Book details
    with st.expander("Change the older cover"):
        palettes = list(PALETTES)
        chosen = st.selectbox("Colors", palettes, index=palettes.index(palette) if palette in palettes else 0,
                              format_func=lambda k: PALETTES[k][0], key=f"{prefix}_pal_{book_id}")
        styles = list(OLD_STYLES)
        pattern = st.selectbox("Cover pattern", styles, index=styles.index(style) if style in styles else 0,
                               format_func=OLD_STYLES.get, key=f"{prefix}_cstyle_{book_id}")
        if (chosen, pattern) != (palette, style):
            act(lambda s, b: cs.set_cover(s, b, style=pattern, palette=chosen), None)
        if st.button("New cover pattern", key=f"{prefix}_cnew_{book_id}"):
            act(lambda s, b: cs.set_cover(s, b, new_design=True), None)
