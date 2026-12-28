"""The printed pages on screen, before approval: the owner looks at the cover and at every page of the PDF.

Made for a phone. Pages come a set at a time, in a box that scrolls by itself, so the button under it stays in the
same place and each set starts at its first page. What was looked at is kept with the book, so a long book can be
looked through in several sittings.
"""

from __future__ import annotations

import re
from pathlib import Path

import streamlit as st

from kdp_autopilot.db.session import session_scope
from kdp_autopilot.production.page_images import PageImageError, page_pictures
from kdp_autopilot.services import owner_auth as auth
from kdp_autopilot.services import page_look as pl
from kdp_autopilot.services.bootstrap import AppContext
from kdp_autopilot.ui import open_items, theme

TOKEN_KEY = "owner_session_token"
SET_SIZE = 12  # pages at a time: six rows of two on a phone
SMALL_PX, LARGE_PX, COVER_PX = 560, 1000, 1200
BOX_HEIGHT = 560
MAX_FLAGGED = 6


@st.cache_data(max_entries=24, show_spinner="Opening the pages…")
def _pictures(path: str, sha: str, pages: tuple[int, ...], width: int) -> dict[int, bytes]:
    """Kept by the file's hash, so a changed file is never shown with old pictures."""
    return page_pictures(Path(path), pages, width)


def _show(files: pl.PrintFiles, pages: list[int], *, key: str, large: bool = False) -> None:
    pictures = _pictures(str(files.interior), files.interior_sha, tuple(pages), LARGE_PX if large else SMALL_PX)
    if large:
        for number in pages:
            if number in pictures:
                st.image(pictures[number], caption=f"Page {number}", width="stretch")
        return
    with st.container(key=f"kdp_grid_{key}"):  # two per row on a phone (theme.CSS)
        for start in range(0, len(pages), 4):
            for column, number in zip(st.columns(4), pages[start:start + 4], strict=False):
                if number in pictures:
                    column.image(pictures[number], caption=f"Page {number}", width="stretch")


def cancelled_note(approval) -> None:
    """Why the app cancelled the last approval, for as long as the book is not approved again."""
    if approval is not None:
        reason = approval.invalidation_reason
        if found := list(dict.fromkeys(re.findall(r"Page check, ([^(:]+?)(?: \(pages? [^)]*\))?:", reason))):
            listed = " and ".join([", ".join(found[:-1]), found[-1]] if found[1:] else found)
            reason = f"the page check found {listed}. The details are below."
        when = f"{approval.approved_at:%B} {approval.approved_at.day}, {approval.approved_at.year}"
        st.warning(f"The app cancelled your approval of {when}: {theme.no_images(reason)}")


def show_problem_pages(files: pl.PrintFiles | None, report: pl.PageReport | None) -> None:
    """Pictures of the pages the page check stopped on, under the list of what is wrong."""
    flagged = report.flagged_pages() if report is not None else []
    if files is None or not flagged:
        return
    st.markdown("**The pages with these problems, as they would print:**")
    try:
        _show(files, flagged[:MAX_FLAGGED], key=f"pages_flagged_{files.book_id}")
    except PageImageError as exc:
        st.error(str(exc))
    if len(flagged) > MAX_FLAGGED:
        st.caption(f"The first {MAX_FLAGGED} of {len(flagged)} pages are shown.")


def render(ctx: AppContext, files: pl.PrintFiles | None, report: pl.PageReport | None, *, kind: str,
           signed_in: bool) -> bool:
    """The step before approving. Returns True once the owner has looked at everything."""
    st.subheader("Look at every printed page")
    if files is None or report is None:
        st.error("The printed pages could not be opened. Make the files again.")
        return False
    if not signed_in:
        st.info("Sign in as the owner above to look at the pages and approve.")
        return False
    with session_scope(ctx.session_factory) as session:
        look = pl.look_at(session, files, report.page_count)
    key = f"look_{files.book_id}"
    if look.done:
        st.success(f"You looked at the cover and all {look.page_count} pages. You can approve the book below.")
        if st.button("Look through them again", key=f"{key}_again"):
            _save(ctx, files, look, again=True)
        return True
    seen = look.page_count - len(look.left)
    st.progress(seen / max(1, look.page_count), text=f"{seen} of {look.page_count} pages looked at")
    try:
        if look.cover:
            _page_set(ctx, files, look, key)
        else:
            _cover(ctx, files, look, key)
    except PageImageError as exc:
        st.error(str(exc))
        return False
    with st.expander("Something is wrong on a page"):
        st.markdown("Don't approve the book. Correct it first, then make the files again. The new files are looked "
                    "through from the start, because any page can change.")
        fix = open_items.page_problem_fix(kind)
        open_items.open_button(fix.page, fix.label, kind=kind, book_id=files.book_id, key=f"{key}_fix")
    return False


def _cover(ctx: AppContext, files: pl.PrintFiles, look: pl.Look, key: str) -> None:
    st.markdown("**First the cover.** This is the print file: the back is on the left, the spine in the middle and "
                "the front on the right.")
    picture = _pictures(str(files.cover), files.cover_sha, (1,), COVER_PX)
    if 1 not in picture:
        raise PageImageError("The cover PDF has no page. Make the files again.")
    st.image(picture[1], width="stretch")
    if st.button("I looked at the cover. Show the pages", key=f"{key}_cover", type="primary", width="stretch"):
        _save(ctx, files, look, cover=True)


def _page_set(ctx: AppContext, files: pl.PrintFiles, look: pl.Look, key: str) -> None:
    sets = [list(range(start, min(start + SET_SIZE, look.page_count + 1)))
            for start in range(1, look.page_count + 1, SET_SIZE)]
    first_open = next(i for i, pages in enumerate(sets) if any(n in look.left for n in pages))
    number_key = f"{key}_set"
    shown = min(max(0, st.session_state.get(number_key, first_open)), len(sets) - 1)
    pages = sets[shown]
    st.markdown(f"**Pages {pages[0]} to {pages[-1]}** of {look.page_count}")
    large = st.toggle("Show larger pages", key=f"{key}_large",
                      help="Shows the pages under each other at full width, so you can read them.")
    # A new key for each set makes a new box, which opens at its first page.
    with st.container(height=BOX_HEIGHT, key=f"{key}_box_{shown}_{int(large)}"):
        _show(files, pages, key=f"pages_{files.book_id}_{shown}", large=large)
    st.caption("Scroll in the box to see them all. Look for leftover notes, empty boxes, missing drawings and words "
               "that are cut off.")
    if st.button(f"I looked at pages {pages[0]} to {pages[-1]}", key=f"{key}_next", type="primary",
                 width="stretch"):
        st.session_state.pop(number_key, None)  # on to the first set with a page still to look at
        _save(ctx, files, look, pages=pages)
    if shown > 0 and st.button("Back to the pages before", key=f"{key}_back", width="stretch"):
        st.session_state[number_key] = shown - 1
        st.rerun()


def _save(ctx: AppContext, files: pl.PrintFiles, look: pl.Look, *, pages=(), cover: bool = False,
          again: bool = False) -> None:
    token = st.session_state.get(TOKEN_KEY)
    try:
        with session_scope(ctx.session_factory) as session:
            if again:
                pl.start_again(session, files.book_id, token)
            else:
                pl.mark_looked(session, files, look.page_count, token, pages=pages, cover=cover)
    except auth.AuthError as exc:
        st.error(str(exc))
        return
    st.rerun()
