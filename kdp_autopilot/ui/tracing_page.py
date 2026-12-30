"""The Tracing book page: pick a ready-made tracing book, type an author name, look through every page and make the
print files.

UI only. Changes go through ``kdp_autopilot.services.tracing_books`` and ``services.coloring``. Nothing is uploaded to
KDP; the owner downloads the files and publishes them.
"""

from __future__ import annotations

import io

import streamlit as st

from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import PaperType
from kdp_autopilot.makers.kinds import TRACING, get_kind
from kdp_autopilot.makers.layout import BookText
from kdp_autopilot.makers.tracing import book as tb
from kdp_autopilot.makers.tracing import cover as tc
from kdp_autopilot.makers.tracing import plans
from kdp_autopilot.production.cover import CoverDesign
from kdp_autopilot.production.kdp_specs import DEFAULT_SPEC
from kdp_autopilot.services import coloring as cs
from kdp_autopilot.services import coloring_publishing as cp
from kdp_autopilot.services import kept_forms as kf
from kdp_autopilot.services import tracing_books as trb
from kdp_autopilot.services.bootstrap import AppContext
from kdp_autopilot.services.production import load_spec
from kdp_autopilot.ui import kept_form, maker_pages, theme
from kdp_autopilot.ui.book_header import render_book_header
from kdp_autopilot.ui.coloring_kdp_pages import price_line

COLUMNS = 4
PER_SCREEN = 12
FRONT_NAMES = ("Title page", "Copyright", "Welcome", "How to use it", "Warm up", "Star path")


@st.cache_data(max_entries=60, show_spinner=False)
def _sample(preset_key: str, what: str) -> bytes:
    """A small picture of a ready-made book's cover, or of one of its practice pages."""
    preset = plans.get_preset(preset_key)
    trim = DEFAULT_SPEC.trim("8.5x11")
    if what == "cover":
        design = CoverDesign(title=preset.title, subtitle=preset.subtitle, author="Your name")
        return tc.png(tc.front_image(design, preset, tc.get_look(preset.look), trim.width_in, trim.height_in, 300))
    content = tb.TracingContent(BookText(preset.title, preset.subtitle, "Your name", "Your name", 2026), preset, preset.parts)
    keys = [page for _, page in plans.content_pages(preset.parts)]
    out = io.BytesIO()
    tb.page_image(content, DEFAULT_SPEC, trim=trim, page=tb.FRONT_PAGES + keys.index(what), width_px=300).save(out, format="PNG")
    return out.getvalue()


@st.cache_data(max_entries=400, show_spinner=False)
def _page_png(_ctx: AppContext, book_id: str, state: str, page: int, width_px: int) -> bytes:
    # ``state`` is only here so the cache forgets a picture when the book changes.
    with session_scope(_ctx.session_factory) as session:
        return trb.page_png(load_spec(session), cs.get_book(session, book_id, TRACING), page, width_px)


def _act(ctx: AppContext, book_id: str, action, done: str | None = None) -> None:
    maker_pages._act(ctx, TRACING, book_id, action, done)


def render_tracing_book(ctx: AppContext) -> None:
    st.title("Tracing book")
    maker_pages._messages(TRACING)
    st.caption("Tracing workbooks for young children, with real lines, shapes and letters to trace. The app draws the "
               "dotted lines, letters, numbers and pictures itself: no AI, no internet and no cost. Nothing is uploaded to "
               "Amazon: you publish on KDP yourself.")
    with session_scope(ctx.session_factory) as session:
        books = [(b.id, b.title) for b in cs.list_books(session, TRACING)]
        trims = {t.key: t.label for t in cs.offered_trims(load_spec(session), TRACING)}
    options = [maker_pages.NEW_BOOK] + [bid for bid, _ in books]
    names = dict(books)
    if pending := st.session_state.pop("tr_select_next", None):
        st.session_state["tr_book"] = pending
    if st.session_state.get("tr_book") not in options:
        st.session_state["tr_book"] = options[1] if len(options) > 1 else maker_pages.NEW_BOOK
    choice = maker_pages.NEW_BOOK
    if books:
        choice = st.selectbox("Your tracing books", options, key="tr_book", format_func=lambda o: (
            "Start a new tracing book" if o == maker_pages.NEW_BOOK else names[o]))
    kept_form.others_waiting(ctx, books, choice, "tr_select_next")
    if choice == maker_pages.NEW_BOOK:
        _new(ctx, trims)
    else:
        _book(ctx, choice, trims)


# ------------------------------------------------------------------------------------------ a new book

def _new(ctx: AppContext, trims: dict[str, str]) -> None:
    keys = list(plans.PRESETS)
    preset_key = st.selectbox("Which book do you want to make?", keys, key="tr_preset",
                              format_func=lambda k: plans.PRESETS[k].label)
    preset = plans.PRESETS[preset_key]
    st.markdown(preset.about)
    with st.container(key="kdp_grid_tr_samples"):  # two per row on a phone (theme.CSS)
        for column, what in zip(st.columns(COLUMNS), ("cover", *trb.sample_keys(preset.parts))):
            with column:
                st.image(_sample(preset_key, what), width="stretch", caption="Cover" if what == "cover" else "A page inside")
    total = tb.page_count_for(len(plans.content_pages(preset.parts)))[0]
    with session_scope(ctx.session_factory) as session:
        rules = cp.lst.load_rules(session)
        author_before = trb.last_author(session)
    st.caption(f"The finished book has {total} pages. " + price_line(rules, PaperType.BW_WHITE, total, None, next(iter(trims))))
    with st.form(f"tr_new_{preset_key}"):
        author = st.text_input("Author name on the cover", author_before)
        with st.expander("Change the title or size (optional)", icon=":material/edit:"):
            title = st.text_input("Book title", preset.title, max_chars=200,
                                  help="Search Amazon for the title before you publish, and change it if a book like yours "
                                       "already has it.")
            subtitle = st.text_input("Book subtitle", preset.subtitle, max_chars=250)
            trim = st.selectbox("Book size", list(trims), format_func=lambda k: trims[k])
        go = st.form_submit_button("Make this book", type="primary", icon=":material/gesture:")
    if not go:
        return
    try:
        with session_scope(ctx.session_factory) as session:
            book = trb.create(session, preset=preset_key, title=title, subtitle=subtitle, author=author, trim_key=trim)
            book_id = book.id
    except cs.ColoringError as exc:
        st.error(str(exc))
        return
    st.session_state["tr_select_next"] = book_id
    maker_pages._say(TRACING, f"Your {total}-page tracing book is made. Look through it below, then press “Make the book files”.")


# ------------------------------------------------------------------------------------------ one book

def _book(ctx: AppContext, book_id: str, trims: dict[str, str]) -> None:
    with session_scope(ctx.session_factory) as session:
        book = cs.get_book(session, book_id, TRACING)
        preset, parts = trb.preset_of(book), trb.parts_of(book)
        total, _ = cs.page_count_preview(session, book)
        rules = cp.lst.load_rules(session)
        data = dict(title=book.title, subtitle=book.subtitle or "", author=book.author, trim=book.trim_key, paper=book.paper,
                    back_text=book.back_text or "", default_back=cs.default_back_text(book), look=book.cover_palette,
                    level=book.level, built=book.built_at is not None, build=cs.last_build(book), state=cp.book_state_hash(book))
        try:
            cover_png = cs.cover_preview_png(load_spec(session), book)
        except Exception:  # noqa: BLE001 - a preview problem must not hide the rest of the page
            cover_png = None
    low, high = preset.ages
    render_book_header(ctx, TRACING, book_id, f"**{preset.label}** · ages {low} to {high} · "
                       f"{trims.get(data['trim'], data['trim'])} · the book will have **{total} pages**", cover_png)
    st.caption(price_line(rules, data["paper"], total, None, data["trim"]))
    _details(ctx, book_id, data, trims)
    _pages(ctx, book_id, data, parts, total)
    _cover(ctx, book_id, data, cover_png)
    maker_pages._files(ctx, TRACING, book_id, data)
    maker_pages._delete(ctx, TRACING, book_id)


def _details(ctx: AppContext, book_id: str, data: dict, trims: dict[str, str]) -> None:
    theme.section(1, "Book details")
    keys = list(trims)
    form = kept_form.open_form(
        ctx, kf.DETAILS + book_id, prefix="tr_d", save_label="Save changes",
        saved={"title": data["title"], "subtitle": data["subtitle"], "author": data["author"], "trim": data["trim"],
               "back": data["back_text"]},
        choices={"trim": keys})
    with st.expander("Change the title, author or size", icon=":material/edit:", expanded=form.put_back):
        form.notice()
        with st.container(border=True):  # not a Streamlit form: a form sends nothing before its button is pressed
            title = st.text_input("Title", form["title"], **form.box("title"))
            subtitle = st.text_input("Subtitle (optional)", form["subtitle"], **form.box("subtitle"))
            author = st.text_input("Author name", form["author"], **form.box("author"))
            trim = st.selectbox("Book size", keys, format_func=lambda k: trims[k], **form.pick("trim", keys))
            back = st.text_area("Back cover text (leave empty to use the text below)", form["back"], max_chars=1500,
                                **form.box("back"))
            st.caption("Default: " + data["default_back"])
            if st.button("Save changes", key=form.key("save")):
                def change(session, book):
                    cs.update_details(session, book, title=title, subtitle=subtitle, author=author,
                                      level=data["level"], trim_key=trim, paper=PaperType(data["paper"]),
                                      back_text=back)
                    form.saved(session)
                _act(ctx, book_id, change, "Saved.")
            form.status()


def _pages(ctx: AppContext, book_id: str, data: dict, parts: tuple[str, ...], total: int) -> None:
    info = get_kind(TRACING)
    theme.section(2, "Your pages")
    st.caption("Tap a set of pages to look through the whole book. Every letter and number has a numbered start dot and "
               "arrows that show which way to go.")
    starts = list(range(0, total, PER_SCREEN))
    names = {s: f"Pages {s + 1} to {min(s + PER_SCREEN, total)}" for s in starts}
    chosen = st.selectbox("Pages to look at", starts, index=min(1, len(starts) - 1), format_func=lambda s: names[s],
                          key=f"tr_screen_{book_id}_{total}")
    shown = list(range(chosen, min(chosen + PER_SCREEN, total)))
    with st.container(key=f"kdp_grid_tr_{book_id}"):
        for start in range(0, len(shown), COLUMNS):
            for column, page in zip(st.columns(COLUMNS), shown[start:start + COLUMNS]):
                with column:
                    name = f" · {FRONT_NAMES[page]}" if page < len(FRONT_NAMES) else ""
                    st.image(_page_png(ctx, book_id, data["state"], page, 300), caption=f"Page {page + 1}{name}",
                             width="stretch")
    with st.expander("Look at one page, full size"):
        page = st.number_input("Page number", 1, total, min(tb.FRONT_PAGES + 1, total), key=f"tr_page_{book_id}")
        st.image(_page_png(ctx, book_id, data["state"], int(page) - 1, 700), width=520, caption=f"Page {int(page)} of {total}")
    with st.expander("Change what is in the book", icon=":material/view_list:"):
        with st.form(f"tr_parts_{book_id}"):
            picked = [key for key, label in info.styles
                      if st.checkbox(label, value=key in parts,
                                     key=f"tr_part_{key}_{book_id}")]
            st.caption("The parts always come in the order children learn them: lines first, words last.")
            if st.form_submit_button("Save the parts"):
                _act(ctx, book_id, lambda s, b: trb.set_parts(s, b, picked), "The pages are changed.")


def _cover(ctx: AppContext, book_id: str, data: dict, cover_png: bytes | None) -> None:
    theme.section(3, "Cover")
    left, right = st.columns([1, 1])
    with left:
        if cover_png:
            st.image(cover_png, caption="Front cover", width=320)
        else:
            st.info("The cover preview could not be drawn.")
    with right:
        st.caption("The cover shows the same pictures as the pages, in color. Three real pages from the book go on the back.")
        looks = list(tc.LOOKS)
        look = st.selectbox("Cover color", looks, index=looks.index(data["look"]), key=f"tr_look_{book_id}",
                            format_func=lambda k: tc.LOOKS[k].label)
        if look != data["look"]:
            _act(ctx, book_id, lambda s, b: trb.set_cover(s, b, look=look))
