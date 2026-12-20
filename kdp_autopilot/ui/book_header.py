"""The header at the top of a coloring, puzzle or journal book's page: its cover, title, stage and journey.

The stage, next step and journey come from ``services/home.py``, so this header and the book's card on the
Home page always agree.
"""

from __future__ import annotations

import streamlit as st

from kdp_autopilot.db.session import session_scope
from kdp_autopilot.services import coloring as cs
from kdp_autopilot.services import home
from kdp_autopilot.services.bootstrap import AppContext
from kdp_autopilot.ui import theme

_TONE = {home.DONE: "done", home.WAIT: "wait"}


def render_book_header(ctx: AppContext, kind: str, book_id: str, facts: str, cover_png: bytes | None) -> None:
    """``facts`` is one line of Markdown made by the page (counts, size, level, page count)."""
    with session_scope(ctx.session_factory) as session:
        book = cs.get_book(session, book_id, kind)
        card = home.made_book_card(session, book)
        journey = home.made_book_journey(session, book)
        subtitle = book.subtitle or ""
        author = book.author or ""
    with st.container(border=True, key=f"kdp_head_{kind}"):
        picture, words = st.columns([1, 4], vertical_alignment="center")
        with picture:
            if cover_png:
                st.image(cover_png, width=130)
        with words:
            byline = " · ".join(x for x in (subtitle, f"by {author}" if author else "") if x)
            st.html(f'<div class="kdp-head-title">{theme.esc(card.title)}</div>'
                    + (f'<div class="kdp-muted">{theme.esc(byline)}</div>' if byline else "")
                    + f'<div style="margin:0.45rem 0 0.1rem">{theme.pill(card.stage, _TONE.get(card.tone, ""))}'
                    "</div>")
            st.markdown(facts)
        theme.stepper(journey.steps, journey.current, set(journey.done))
        st.markdown(f"**Next:** {theme.no_images(card.next_step)}")
        if card.page_key != cs.kind_of(book).page_key:
            from kdp_autopilot.ui.pages import _open_page  # imported here: pages.py imports the book pages

            _open_page(card.page_key, "Go to the next step", key=f"kdp_head_go_{book_id}",
                       icon=":material/arrow_forward:", primary=True, select=(kind, book_id))
