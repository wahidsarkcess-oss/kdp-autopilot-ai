"""Publishing Manager after an approval: take the book to KDP from a phone (v0.25).

One panel for every kind of book: save each file, copy each detail in KDP's order, tell the app when it is
submitted, and the pictures for the Amazon page. It is shown only while the approval holds; the page that calls it
has just checked that again.
"""

from __future__ import annotations

from pathlib import Path

import streamlit as st

from kdp_autopilot import cloud_sync
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import PUBLICATION_FORMAT_LABELS, PublicationStatus
from kdp_autopilot.listing import kdp_sheet as ks
from kdp_autopilot.production import listing_pictures as lp
from kdp_autopilot.production.page_images import PageImageError
from kdp_autopilot.research.amazon_urls import KDP_URL
from kdp_autopilot.services import kdp_upload as ku
from kdp_autopilot.services import owner_auth as auth
from kdp_autopilot.services.bootstrap import AppContext
from kdp_autopilot.ui import copy_sheet, theme
from kdp_autopilot.ui.research_pages import _flash

TOKEN_KEY = "owner_session_token"
BEFORE_KDP = (PublicationStatus.OWNER_APPROVED, PublicationStatus.SUBMISSION_IN_PROGRESS)
IN_PANEL = ("start_submission", "mark_submitted")  # actions this panel offers, so the page doesn't repeat them


@st.cache_data(max_entries=6, show_spinner="Choosing pages…")
def _chosen(path: str, sha: str) -> list[int]:
    return lp.choose_pages(Path(path))


@st.cache_data(max_entries=6, show_spinner="Making the pictures…")
def _pictures(path: str, sha: str, pages: tuple[int, ...], bleed: bool) -> dict[str, bytes]:
    return lp.make(Path(path), list(pages), bleed=bleed)


def render(ctx: AppContext, book_id: str, *, service, approval_id: int, status: PublicationStatus, signed_in: bool,
           checklist: list[tuple[str, str]], ticks: dict[str, bool], key: str) -> None:
    """``service`` owns the book (services.publishing or services.coloring_publishing); ``key`` starts its widgets."""
    root = ctx.settings.resolved_data_dir
    try:
        with session_scope(ctx.session_factory) as session:
            sheets = ku.sheets(session, book_id)
            files = ku.upload_files(session, book_id, root)
    except ku.KdpUploadError as exc:
        st.error(str(exc))
        return
    if not sheets:
        return
    before = status in BEFORE_KDP
    if before:
        st.subheader("Put it on KDP")
        st.caption(f"You enter everything on KDP yourself, at {KDP_URL}. This app never signs in there and never "
                   "publishes.")
        _files(files, key)
        _details(sheets, f"{service.__name__.rsplit('.', 1)[-1]}-{approval_id}", key)
        _submitted(ctx, book_id, service, signed_in, checklist, ticks, key)
        with st.expander("Later: pictures for the book's Amazon page"):
            if st.session_state.get(f"{key}_pics_{approval_id}") or st.button(
                    "Make the pictures", key=f"{key}_pics_go", width="stretch"):
                st.session_state[f"{key}_pics_{approval_id}"] = True
                _listing_pictures(ctx, book_id, root, key)
            else:
                st.caption("The app makes them from the book's own pages. You need them once the book is live.")
        return
    st.subheader("Pictures for the book's Amazon page")
    _listing_pictures(ctx, book_id, root, key)
    with st.expander("The files and details you approved"):
        _files(files, key)
        _details(sheets, f"{service.__name__.rsplit('.', 1)[-1]}-{approval_id}", key)


def _files(files: list[ku.UploadFile], key: str) -> None:
    theme.section(1, "Save the files")
    st.caption("On an iPhone, each file goes to the Downloads folder of the Files app. KDP asks for it later.")
    for file in files:
        st.download_button(f"Save: {file.label}", file.data, file_name=file.name, mime=file.mime,
                           key=f"{key}_save_{file.key}", icon=":material/download:", width="stretch",
                           on_click="ignore")
        st.caption(f"{file.name} · {size(len(file.data))}")


def size(count: int) -> str:
    return f"{count / 1_000_000:.1f} MB" if count >= 1_000_000 else f"{max(1, round(count / 1000))} KB"


def _details(sheets: list[ks.Sheet], sheet_id: str, key: str) -> None:
    theme.section(2, "Copy the details")
    st.markdown("Open KDP, tap **Create** and choose the book type. The lines below follow KDP's pages in order.")
    st.link_button("Open KDP in a new tab", KDP_URL, icon=":material/open_in_new:", width="stretch")
    sheet = sheets[0]
    if len(sheets) > 1:
        labels = {s.book_format: PUBLICATION_FORMAT_LABELS[s.book_format] for s in sheets}
        chosen = st.radio("Which one are you entering?", list(labels), format_func=labels.get, horizontal=True,
                          key=f"{key}_format")
        sheet = next(s for s in sheets if s.book_format == chosen)
        if sheet.book_format == ks.PAPERBACK:
            st.caption("If you start the paperback from the eBook on your KDP Bookshelf, KDP fills in most of the "
                       "details. Compare them with these.")
    tabs = st.tabs([f"{i}. {page.title}" for i, page in enumerate(sheet.pages, 1)])
    for tab, page in zip(tabs, sheet.pages, strict=True):
        with tab:
            copy_sheet.render(page, f"{sheet_id}-{sheet.book_format.value.lower()}")
    st.caption("Lines marked 'Your answer' are questions only you can answer. The app shows what it knows and leaves "
               "the answer to you.")


def _submitted(ctx: AppContext, book_id: str, service, signed_in: bool, checklist, ticks: dict[str, bool],
               key: str) -> None:
    theme.section(3, "Tell the app when it's submitted")
    if not signed_in:
        st.info("Sign in as the owner above to record this.")
        return
    with st.form(f"{key}_checklist"):
        st.caption("Tick each line once it's true.")
        new = {k: st.checkbox(label, ticks.get(k, False), key=f"{key}_ck_{k}") for k, label in checklist}
        done = st.form_submit_button("I submitted it on KDP", type="primary", width="stretch")
        save = st.form_submit_button("Save my ticks for later", width="stretch")
    if not (done or save):
        return
    token, root = st.session_state.get(TOKEN_KEY), ctx.settings.resolved_data_dir
    try:
        with session_scope(ctx.session_factory) as session:
            service.save_checklist(session, book_id, new, token)
        if save:
            _flash("Your ticks are saved.")
        with session_scope(ctx.session_factory) as session:
            ku.record_submitted(session, book_id, token, root)
    except (ku.KdpUploadError, service.ERROR, auth.AuthError) as exc:
        st.error(str(exc))
        return
    cloud_sync.save_soon()
    _flash("Recorded as submitted. When KDP emails that the book is live, add its ASIN here.")


def _listing_pictures(ctx: AppContext, book_id: str, root: Path, key: str) -> None:
    st.markdown("They show buyers the inside of the book. Amazon shows no sample pages for a journal without an ISBN, "
                "so there they matter most.")
    try:
        with session_scope(ctx.session_factory) as session:
            files, bleed = ku.print_files(session, book_id, root)
        first = _chosen(str(files.interior), files.interior_sha)
        total = _page_count(str(files.interior), files.interior_sha)
        pages = st.multiselect("Pages to show (up to 4)", range(1, total + 1), first, max_selections=lp.WIDE_PAGES,
                               key=f"{key}_pic_pages_{files.interior_sha[:8]}", format_func=lambda n: f"Page {n}",
                               help="The app picks four pages that look different. Change them if others sell the "
                                    "book better.")
        if not pages:
            st.caption("Pick at least one page.")
            return
        pictures = _pictures(str(files.interior), files.interior_sha, tuple(pages), bleed)
    except (ku.KdpUploadError, PageImageError) as exc:
        st.error(str(exc))
        return
    with session_scope(ctx.session_factory) as session:
        name = ku.sheets(session, book_id)[0].pages[0]
    slug = ks.slug(next(n.value for n in name.lines if n.key == "title"))
    if "wide" in pictures:
        st.image(pictures["wide"], width="stretch")
        st.download_button("Save the wide picture", pictures["wide"], file_name=f"{slug}-wide.jpg", mime="image/jpeg",
                           key=f"{key}_pic_wide", icon=":material/download:", width="stretch", on_click="ignore")
    squares = [k for k in pictures if k != "wide"]
    with st.container(key=f"kdp_grid_{key}_squares"):
        for column, k in zip(st.columns(max(1, len(squares))), squares, strict=False):
            column.image(pictures[k], width="stretch")
            column.download_button(f"Save square {k[-1]}", pictures[k], file_name=f"{slug}-{k}.jpg", mime="image/jpeg",
                                   key=f"{key}_pic_{k}", width="stretch", on_click="ignore")
    st.markdown("**Where they go,** once the book is live on Amazon:\n\n"
                "1. On KDP, open **Marketing**, then **A+ Content**.\n"
                "2. Start new content and add the module **Standard Image & Text Overlay** for the wide picture. Leave "
                "its text empty.\n"
                "3. Add **Standard Three Images & Text** for the squares.\n"
                "4. Apply the book's ASIN, look at the preview and submit it. Amazon says it takes up to eight "
                "business days.")


@st.cache_data(max_entries=12, show_spinner=False)
def _page_count(path: str, sha: str) -> int:
    from pypdf import PdfReader

    return len(PdfReader(path).pages)
