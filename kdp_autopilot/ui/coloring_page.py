"""Coloring book: the app draws pattern coloring pages and makes the KDP print files.

UI only. Every change goes through ``kdp_autopilot.services.coloring``. Nothing
is uploaded to KDP; the owner downloads the files and publishes them.
"""

from __future__ import annotations

import streamlit as st

from kdp_autopilot.coloring.book import MAX_DESIGNS, PALETTES
from kdp_autopilot.coloring.patterns import LEVELS, STYLE_KEYS
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import PAPER_TYPE_LABELS, CheckStatus, PaperType
from kdp_autopilot.services import coloring as cs
from kdp_autopilot.services import library as lib
from kdp_autopilot.services.bootstrap import AppContext
from kdp_autopilot.services.production import load_spec
from kdp_autopilot.ui import theme
from kdp_autopilot.ui.book_header import render_book_header
from kdp_autopilot.ui.coloring_kdp_pages import open_book_button
from kdp_autopilot.ui.series import render_make_another

NEW_BOOK = "__new__"
INTRO = ("The app draws the coloring pages itself: mandalas, geometric tiles, doodle patterns and quilt blocks. "
         "Every design is new and made by the app, so no pictures are copied from anywhere. Pick a style, look "
         "at the pages, draw a new one for any page you don't like, then make the print files. Nothing is "
         "uploaded to Amazon: you publish on KDP yourself.")
STYLE_NAMES = {key: cs.STYLE_LABELS[key].split(" - ")[0] for key in STYLE_KEYS}
LEVEL_KEYS = [lv.key for lv in LEVELS]
COLUMNS = 4
STATUS_ICONS = {CheckStatus.PASS.value: "✅", CheckStatus.WARNING.value: "⚠️", CheckStatus.FAIL.value: "❌",
                CheckStatus.NOT_EVALUABLE.value: "➖"}


@st.cache_data(max_entries=600, show_spinner=False)
def _design_png(style: str, seed: int, level: str, width_pt: float, height_pt: float) -> bytes:
    return cs.design_preview_png(style, seed, level, width_pt, height_pt, width_px=300)


def _say(message: str) -> None:
    st.session_state["cl_flash"] = message
    st.rerun()


def _fail(message: str) -> None:
    st.session_state["cl_error"] = message
    st.rerun()


def _warn(message: str) -> None:
    st.session_state["cl_warning"] = message
    st.rerun()


def _messages() -> None:
    if message := st.session_state.pop("cl_warning", None):
        st.warning(message)
    if message := st.session_state.pop("cl_error", None):
        st.error(message)
    if message := st.session_state.pop("cl_flash", None):
        st.success(message)


def _act(ctx: AppContext, book_id: str, action, done: str | None = None) -> None:
    """Run one change on the book in its own transaction, then reload the page."""
    try:
        with session_scope(ctx.session_factory) as session:
            action(session, cs.get_book(session, book_id, "coloring"))
    except cs.ColoringError as exc:
        _fail(str(exc))
    if done:
        _say(done)
    st.rerun()


def render_coloring_book(ctx: AppContext) -> None:
    st.title("Coloring book")
    _messages()
    st.caption(INTRO)
    with session_scope(ctx.session_factory) as session:
        books = [(b.id, b.title) for b in cs.list_books(session, "coloring")]
        spec = load_spec(session)
    trims = {t.key: t.label for t in cs.offered_trims(spec)}
    options = [NEW_BOOK] + [bid for bid, _ in books]
    names = dict(books)
    if pending := st.session_state.pop("cl_select_next", None):
        st.session_state["cl_book"] = pending
    if st.session_state.get("cl_book") not in options:
        st.session_state["cl_book"] = options[1] if len(options) > 1 else NEW_BOOK
    choice = st.selectbox("Coloring book", options, key="cl_book",
                          format_func=lambda o: "Start a new coloring book" if o == NEW_BOOK else names[o])
    if choice == NEW_BOOK:
        _new_book_form(ctx, trims)
    else:
        _book_view(ctx, choice, trims)


def _new_book_form(ctx: AppContext, trims: dict[str, str]) -> None:
    with st.form("cl_new"):
        st.subheader("New coloring book")
        title = st.text_input("Title", placeholder="Calm Mandalas Coloring Book")
        subtitle = st.text_input("Subtitle (optional)", placeholder="50 relaxing designs for adults")
        author = st.text_input("Author name (as it should show on the cover)")
        styles = st.multiselect("Pattern styles (pick one or more)", STYLE_KEYS, default=["mandala"],
                                format_func=lambda k: cs.STYLE_LABELS[k])
        level = st.radio("Detail", LEVEL_KEYS, index=LEVEL_KEYS.index(cs.DEFAULT_LEVEL),
                         format_func=lambda k: cs.LEVEL_LABELS[k])
        designs = st.number_input("Number of designs", min_value=1, max_value=MAX_DESIGNS,
                                  value=cs.DEFAULT_DESIGNS, step=1)
        trim = st.selectbox("Book size", list(trims), format_func=lambda k: trims[k])
        paper = st.selectbox("Paper", list(cs.COLORING_PAPERS), format_func=lambda p: PAPER_TYPE_LABELS[p])
        if st.form_submit_button("Draw the pages", type="primary"):
            try:
                with session_scope(ctx.session_factory) as session:
                    book = cs.create_book(session, title=title, subtitle=subtitle, author=author, styles=styles,
                                          level=level, designs=int(designs), trim_key=trim, paper=paper)
                    book_id = book.id
            except cs.ColoringError as exc:
                st.error(str(exc))
                return
            st.session_state["cl_select_next"] = book_id
            _say(f"{int(designs)} designs drawn. Look through them below and redraw any you don't like.")


def _book_view(ctx: AppContext, book_id: str, trims: dict[str, str]) -> None:
    with session_scope(ctx.session_factory) as session:
        book = cs.get_book(session, book_id)
        spec = load_spec(session)
        pages = cs.pages_of(book)
        styles = cs.styles_of(book)
        width_pt, height_pt = cs.page_size_pt(spec, book)
        total, padded = cs.page_count_preview(session, book)
        info = dict(title=book.title, subtitle=book.subtitle or "", author=book.author, level=book.level,
                    trim=book.trim_key, paper=book.paper, back_text=book.back_text or "",
                    default_back=cs.default_back_text(book), cover_style=book.cover_style,
                    cover_palette=book.cover_palette, built=book.built_at is not None, build=cs.last_build(book))
        try:
            cover_png = cs.cover_preview_png(spec, book)
        except Exception:  # noqa: BLE001 - a preview problem must not hide the rest of the page
            cover_png = None

    render_book_header(ctx, "coloring", book_id,
                       f"**{len(pages)} designs** · {trims.get(info['trim'], info['trim'])} · "
                       f"{cs.LEVEL_LABELS[info['level']].split(' - ')[0]} · the book will have **{total} pages**"
                       + (f" ({padded} blank pages added at the end to reach KDP's minimum)" if padded else ""),
                       cover_png)

    _details(ctx, book_id, info, styles, len(pages), trims)
    _designs(ctx, book_id, pages, info["level"], width_pt, height_pt)
    _cover(ctx, book_id, info, cover_png)
    _files(ctx, book_id, info)
    render_make_another(ctx, "coloring", book_id, trims)

    with st.expander("Delete this coloring book"):
        st.caption("Deletes the book and its files. A book approved for KDP is taken off your lists instead, with "
                   "its files and approval history kept; restore it in My books under 'Deleted books'.")
        sure = st.checkbox("Yes, delete this book and its files", key=f"cl_del_ok_{book_id}")
        if st.button("Delete book", key=f"cl_del_{book_id}", disabled=not sure):
            try:
                with session_scope(ctx.session_factory) as session:
                    # an approved book is taken off the lists with its files and approval history kept
                    message = lib.delete(session, ctx.settings.resolved_data_dir, "coloring", book_id,
                                         confirmed=sure)
            except lib.LibraryError as exc:
                st.error(str(exc))
            else:
                st.session_state.pop("cl_book", None)
                _say(message)


def _details(ctx: AppContext, book_id: str, info: dict, styles: tuple[str, ...], count: int,
             trims: dict[str, str]) -> None:
    theme.section(1, "Book details")
    with st.expander("Change the title, author, styles, size or paper", icon=":material/edit:", expanded=False):
        with st.form(f"cl_details_{book_id}"):
            title = st.text_input("Title", value=info["title"])
            subtitle = st.text_input("Subtitle (optional)", value=info["subtitle"])
            author = st.text_input("Author name", value=info["author"])
            new_styles = st.multiselect("Pattern styles", STYLE_KEYS, default=list(styles),
                                        format_func=lambda k: cs.STYLE_LABELS[k],
                                        help="Changing the styles draws every page again.")
            level = st.radio("Detail", LEVEL_KEYS, index=LEVEL_KEYS.index(info["level"]),
                             format_func=lambda k: cs.LEVEL_LABELS[k])
            designs = st.number_input("Number of designs", min_value=1, max_value=MAX_DESIGNS, value=count, step=1,
                                      help="More designs are added at the end; fewer removes designs from the end.")
            trim_keys = list(trims)
            trim = st.selectbox("Book size", trim_keys, format_func=lambda k: trims[k],
                                index=trim_keys.index(info["trim"]) if info["trim"] in trim_keys else 0)
            papers = list(cs.COLORING_PAPERS)
            paper = st.selectbox("Paper", papers, format_func=lambda p: PAPER_TYPE_LABELS[p],
                                 index=papers.index(info["paper"]) if info["paper"] in papers else 0)
            back = st.text_area("Back cover text (leave empty to use the text below)", value=info["back_text"],
                                max_chars=1500)
            st.caption("Default: " + info["default_back"])
            if st.form_submit_button("Save changes"):
                def change(session, book):
                    cs.update_details(session, book, title=title, subtitle=subtitle, author=author, level=level,
                                      trim_key=trim, paper=PaperType(paper), back_text=back)
                    cs.set_styles(session, book, new_styles)
                    cs.set_design_count(session, book, int(designs))
                _act(ctx, book_id, change, "Saved.")


def _designs(ctx: AppContext, book_id: str, pages, level: str, width_pt: float, height_pt: float) -> None:
    theme.section(2, "Your designs")
    st.caption("Each design gets its own page with a blank back. Press “New design” under any page you don't like.")
    if st.button("Draw all pages again", key=f"cl_all_{book_id}"):
        _act(ctx, book_id, lambda s, b: cs.redraw_all(s, b), "Every page has a new design.")
    with st.container(key=f"kdp_grid_cl_{book_id}"):  # two designs per row on a phone (theme.CSS)
        for start in range(0, len(pages), COLUMNS):
            columns = st.columns(COLUMNS)
            for offset, column in enumerate(columns):
                index = start + offset
                if index >= len(pages):
                    break
                page = pages[index]
                with column:
                    st.image(_design_png(page.style, page.seed, level, width_pt, height_pt),
                             caption=f"Design {index + 1} · {STYLE_NAMES[page.style]}", width="stretch")
                    if st.button("New design", key=f"cl_new_{book_id}_{index}", width="stretch"):
                        _act(ctx, book_id, lambda s, b, i=index: cs.redraw_page(s, b, i))
                    other = st.selectbox("Style", STYLE_KEYS, index=STYLE_KEYS.index(page.style),
                                         format_func=lambda k: STYLE_NAMES[k],
                                         key=f"cl_style_{book_id}_{index}_{page.seed}",
                                         label_visibility="collapsed")
                    if other != page.style:
                        _act(ctx, book_id, lambda s, b, i=index, st_=other: cs.redraw_page(s, b, i, style=st_))


def _cover(ctx: AppContext, book_id: str, info: dict, cover_png: bytes | None) -> None:
    theme.section(3, "Cover")
    left, right = st.columns([1, 1])
    with left:
        if cover_png:
            st.image(cover_png, caption="Front cover", width=320)
        else:
            st.info("The cover preview could not be drawn.")
    with right:
        st.caption("The cover uses one of the app's designs, filled with colors.")
        palettes = list(PALETTES)
        palette = st.selectbox("Colors", palettes, index=palettes.index(info["cover_palette"]),
                               format_func=lambda k: PALETTES[k][0], key=f"cl_pal_{book_id}")
        style = st.selectbox("Cover design style", STYLE_KEYS, index=STYLE_KEYS.index(info["cover_style"]),
                             format_func=lambda k: STYLE_NAMES[k], key=f"cl_cstyle_{book_id}")
        if (palette, style) != (info["cover_palette"], info["cover_style"]):
            _act(ctx, book_id, lambda s, b: cs.set_cover(s, b, style=style, palette=palette))
        if st.button("New cover design", key=f"cl_cnew_{book_id}"):
            _act(ctx, book_id, lambda s, b: cs.set_cover(s, b, new_design=True))


def _files(ctx: AppContext, book_id: str, info: dict) -> None:
    theme.section(4, "Make the book files")
    st.caption("Makes the print interior PDF, the full paperback cover PDF (back, spine and front) and a front "
               "cover picture, then checks them against the KDP sizes saved in this app.")
    if st.button("Make the book files", type="primary", key=f"cl_build_{book_id}"):
        with st.spinner("Making the files… this takes a few seconds."):
            try:
                with session_scope(ctx.session_factory) as session:
                    summary = cs.build_files(session, cs.get_book(session, book_id), ctx.settings.resolved_data_dir)
            except cs.ColoringError as exc:
                _fail(str(exc))
        if not summary.passed:
            _warn("The files were made, but some checks failed. See the list below.")
        _say("The files are ready.")

    build = info["build"]
    if not build:
        return
    if not info["built"]:
        st.warning("You changed the book after these files were made. Press “Make the book files” again.")
    fails = [c for c in build["checks"] if c["status"] == CheckStatus.FAIL.value]
    st.markdown(f"**{build['page_count']} pages**, {build['designs']} designs. "
                + ("All checks passed." if not fails else f"{len(fails)} check(s) failed."))
    with st.expander("File checks", expanded=bool(fails)):
        for check in build["checks"]:
            st.markdown(f"{STATUS_ICONS.get(check['status'], '')} **{check['name']}**: {check['detail']}")
        for note in build.get("notes", []):
            st.caption(note)
    with session_scope(ctx.session_factory) as session:
        book = cs.get_book(session, book_id)
        downloads = []
        for kind, (_, _, label) in cs.FILE_KINDS.items():
            try:
                downloads.append((kind, label, *cs.read_file(ctx.settings.resolved_data_dir, book, kind)))
            except cs.ColoringError as exc:
                st.error(str(exc))
    for kind, label, name, data, media in downloads:
        st.download_button(f"Download {label}", data=data, file_name=name, mime=media, key=f"cl_dl_{book_id}_{kind}")
    if info["built"] and not fails:
        open_book_button("kdp-listing-builder", "Next: write the KDP listing", "coloring", book_id,
                         key=f"cl_next_{book_id}")
        st.caption("The listing is the description, keywords and price. After it, you approve the book and "
                   "download the package with the KDP steps. The app never uploads anything for you.")
    else:
        st.info("Make the book files again once the book is as you want it and every check passes. Then the "
                "button to write the KDP listing shows here.")
