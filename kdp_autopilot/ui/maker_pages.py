"""Puzzle book and Journal and planner pages: the app makes the pages itself and the KDP print files.

UI only. Every change goes through ``kdp_autopilot.services.coloring`` (which handles all three book kinds).
Nothing is uploaded to KDP; the owner downloads the files and publishes them.
"""

from __future__ import annotations

import streamlit as st

from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import PAPER_TYPE_LABELS, CheckStatus, PaperType
from kdp_autopilot.makers import large_print as lp
from kdp_autopilot.makers import wordlists
from kdp_autopilot.makers.kinds import JOURNAL, PUZZLE, TRACING, get_kind
from kdp_autopilot.services import coloring as cs
from kdp_autopilot.services import designed_journals
from kdp_autopilot.services import kept_forms as kf
from kdp_autopilot.services import library as lib
from kdp_autopilot.services.bootstrap import AppContext
from kdp_autopilot.services.production import load_spec
from kdp_autopilot.ui import designed_journal_page, kept_form, theme
from kdp_autopilot.ui.book_header import render_book_header
from kdp_autopilot.ui.coloring_kdp_pages import open_book_button
from kdp_autopilot.ui.cover_panel import render_cover_panel
from kdp_autopilot.ui.series import render_make_another

NEW_BOOK = "__new__"
PER_SCREEN = 12
COLUMNS = 4
STATUS_ICONS = {CheckStatus.PASS.value: "✅", CheckStatus.WARNING.value: "⚠️", CheckStatus.FAIL.value: "❌",
                CheckStatus.NOT_EVALUABLE.value: "➖"}
INTRO = {
    PUZZLE: ("The app makes the puzzles itself: word searches, sudoku and mazes, each one new and checked to have "
             "exactly one answer. No AI and no internet are used. Pick the puzzle types, the difficulty and how "
             "many, look through them, make a new one for any you don't like, then make the print files. The "
             "answers go at the back of the book. Nothing is uploaded to Amazon: you publish on KDP yourself."),
    JOURNAL: ("The app draws the journal pages itself. A designed journal is made for the readers you type in, for "
              "any niche, with guided pages, painted drawings and a matching cover. Simple pages are plain lined, dot grid, graph, "
              "planner and gratitude pages. Pick one, look through it, then make the print files. Nothing is "
              "uploaded to Amazon: you publish on KDP yourself. KDP calls journals and planners low-content books: "
              "the Listing Builder tells you what that changes."),
}
PLACEHOLDERS = {
    PUZZLE: ("Big Book of Puzzles", "100 word searches, sudoku and mazes for adults"),
    JOURNAL: ("My Gratitude Journal", "A simple daily journal to write in"),
}
PRINT_SIZES = ["normal", "large"]
THEME_CHOICES = list(wordlists.THEME_KEYS) + [wordlists.CUSTOM]


def _p(kind: str) -> str:
    return {PUZZLE: "pz", TRACING: "tr"}.get(kind, "jr")


@st.cache_data(max_entries=400, show_spinner=False)
def _page_png(_ctx: AppContext, book_id: str, pages_json: str, level: str, trim: str, options: str | None,
              index: int, solved: bool, look: str) -> bytes:
    # The arguments after book_id are only here so the cache forgets a picture when the page changes.
    with session_scope(_ctx.session_factory) as session:
        book = cs.get_book(session, book_id)
        return cs.page_preview_png(load_spec(session), book, index, solved=solved, width_px=300)


def _say(kind: str, message: str) -> None:
    st.session_state[f"{_p(kind)}_flash"] = message
    st.rerun()


def _fail(kind: str, message: str) -> None:
    st.session_state[f"{_p(kind)}_error"] = message
    st.rerun()


def _warn(kind: str, message: str) -> None:
    st.session_state[f"{_p(kind)}_warning"] = message
    st.rerun()


def _messages(kind: str) -> None:
    if message := st.session_state.pop(f"{_p(kind)}_warning", None):
        st.warning(message)
    if message := st.session_state.pop(f"{_p(kind)}_error", None):
        st.error(message)
    if message := st.session_state.pop(f"{_p(kind)}_flash", None):
        st.success(message)


def _act(ctx: AppContext, kind: str, book_id: str, action, done: str | None = None) -> None:
    try:
        with session_scope(ctx.session_factory) as session:
            action(session, cs.get_book(session, book_id, kind))
    except cs.ColoringError as exc:
        _fail(kind, str(exc))
    if done:
        _say(kind, done)
    st.rerun()


def render_puzzle_book(ctx: AppContext) -> None:
    _render(ctx, PUZZLE)


def render_journal_maker(ctx: AppContext) -> None:
    _render(ctx, JOURNAL)


def _render(ctx: AppContext, kind: str) -> None:
    info = get_kind(kind)
    p = _p(kind)
    st.title(info.label if kind == PUZZLE else "Journal and planner")
    _messages(kind)
    st.caption(INTRO[kind])
    with session_scope(ctx.session_factory) as session:
        books = [(b.id, b.title) for b in cs.list_books(session, kind)]
        spec = load_spec(session)
    trims = {t.key: t.label for t in cs.offered_trims(spec, kind)}
    options = [NEW_BOOK] + [bid for bid, _ in books]
    names = dict(books)
    if pending := st.session_state.pop(f"{p}_select_next", None):
        st.session_state[f"{p}_book"] = pending
    if st.session_state.get(f"{p}_book") not in options:
        st.session_state[f"{p}_book"] = options[1] if len(options) > 1 else NEW_BOOK
    choice = st.selectbox(info.label, options, key=f"{p}_book",
                          format_func=lambda o: f"Start a new {info.label.lower()}" if o == NEW_BOOK else names[o])
    kept_form.others_waiting(ctx, books, choice, f"{p}_select_next")
    if kind == JOURNAL and choice == NEW_BOOK:
        designed, simple = st.tabs(["Designed journal", "Simple pages"])
        with designed:
            designed_journal_page.render_new(ctx, trims)
        with simple:
            _new_book_form(ctx, kind, trims)
    elif choice == NEW_BOOK:
        _new_book_form(ctx, kind, trims)
    elif kind == JOURNAL and _designed(ctx, choice):
        designed_journal_page.render_book(ctx, choice, trims)
    else:
        _book_view(ctx, kind, choice, trims)


def _designed(ctx: AppContext, book_id: str) -> bool:
    with session_scope(ctx.session_factory) as session:
        return designed_journals.is_designed(cs.get_book(session, book_id, JOURNAL))


def _print_size(trims: dict[str, str], **box) -> tuple[bool, dict[str, str]]:
    """(large print chosen, the book sizes it can have). Outside the form, so the sizes follow the choice at once."""
    picked = st.radio("Print size", PRINT_SIZES, **box,
                      format_func={"normal": "Normal print", "large": "Large print - easier to read"}.get)
    if picked == "normal":
        return False, trims
    st.caption(f"Every letter and number in the book, the answers too, is {lp.POINTS:g} point or bigger. The puzzles have "
               "bigger squares and wider paths, and the cover says LARGE PRINT. The answers take more pages.")
    return True, {k: v for k, v in trims.items() if k in lp.TRIMS}


def _word_list_inputs(themes: list[str], words: str, themes_box: dict, words_box: dict):
    st.markdown("**Word lists for the word searches**")
    picked = st.multiselect("Word lists (each word search uses one list)", THEME_CHOICES,
                            default=themes, format_func=wordlists.theme_label, **themes_box)
    own = st.text_area("Your own words (optional, separated by commas or new lines; letters only, 3 to 14 "
                       "letters)", value=words, **words_box,
                       help="Use your own words for a theme of your choice, for example a holiday or a subject. "
                            "Don't use brand or character names you don't own.")
    st.caption("For a different theme on each puzzle, give each list its own line with a name: “Famous rivers: Nile, Volta, Amazon”. "
               "The puzzles then use only your lists, in this order.")
    return picked, own


def _ask_for_lists(prefix: str) -> None:
    """A prompt for themed word lists on any topic. The answer goes in the 'Your own words' box of the form."""
    with st.expander("Word lists on any topic, from Claude", icon=":material/lists:"):
        topic = st.text_input("Topic of the book", key=f"{prefix}_ask_topic", max_chars=200, placeholder="for example: gardening, Ghana, the Bible, space")
        readers = st.text_input("Who solves it? (optional)", key=f"{prefix}_ask_readers", max_chars=200, placeholder="for example: older adults, children aged 8 to 10")
        lists = st.number_input("How many word searches?", 5, cs.MAX_OWN_LISTS, 30, key=f"{prefix}_ask_n")
        if not topic.strip():
            st.caption("Type a topic to get the prompt.")
            return
        st.caption("Copy the prompt into a new chat at claude.ai. Then paste Claude's whole answer in “Your own words” in the form below.")
        st.code(cs.word_lists_prompt(topic, int(lists), readers=readers), language=None, wrap_lines=True, height=160)


def _new_book_form(ctx: AppContext, kind: str, trims: dict[str, str]) -> None:
    info = get_kind(kind)
    p = _p(kind)
    styles_all = [k for k, _ in info.styles]
    levels = [k for k, _ in info.levels]
    large = False
    if kind == PUZZLE:
        large, trims = _print_size(trims, key=f"{p}_new_print")
        _ask_for_lists(p)
    with st.form(f"{p}_new"):
        st.subheader(f"New {info.label.lower()}")
        title = st.text_input("Title", placeholder=PLACEHOLDERS[kind][0])
        subtitle = st.text_input("Subtitle (optional)", placeholder=PLACEHOLDERS[kind][1])
        author = st.text_input("Author name (as it should show on the cover)")
        what = "Puzzle types" if kind == PUZZLE else "Page types"
        styles = st.multiselect(f"{what} (pick one or more)", styles_all, default=list(info.default_styles),
                                format_func=lambda k: info.style_labels[k])
        level = st.radio(info.level_word, levels, index=levels.index(info.default_level),
                         format_func=lambda k: info.level_labels[k])
        count = st.number_input(f"Number of {info.items}", min_value=info.min_count, max_value=info.max_count,
                                value=info.default_count, step=1,
                                help="Journals need at least 22 pages, so the book reaches KDP's 24-page minimum."
                                if kind == JOURNAL else None)
        themes, own = ([wordlists.THEME_KEYS[0]], "")
        if kind == PUZZLE:
            themes, own = _word_list_inputs(["animals", "fruit", "ocean"], "", {"key": f"{p}_new_themes"},
                                            {"key": f"{p}_new_words"})
        trim = st.selectbox("Book size", list(trims), format_func=lambda k: trims[k])
        paper = st.selectbox("Paper", list(info.papers), format_func=lambda q: PAPER_TYPE_LABELS[q])
        button = "Make the puzzles" if kind == PUZZLE else "Make the pages"
        if st.form_submit_button(button, type="primary"):
            try:
                with session_scope(ctx.session_factory) as session:
                    book = cs.create_book(session, kind=kind, title=title, subtitle=subtitle, author=author,
                                          styles=styles, level=level, designs=int(count), trim_key=trim,
                                          paper=paper, themes=themes, custom_words=own, large_print=large)
                    book_id = book.id
            except cs.ColoringError as exc:
                st.error(str(exc))
                return
            st.session_state[f"{p}_select_next"] = book_id
            _say(kind, f"{int(count)} {info.items} made. Look through them below." if kind == PUZZLE else
                 f"Your {int(count)}-page journal is ready to look at below.")


def _book_view(ctx: AppContext, kind: str, book_id: str, trims: dict[str, str]) -> None:
    info = get_kind(kind)
    p = _p(kind)
    with session_scope(ctx.session_factory) as session:
        book = cs.get_book(session, book_id, kind)
        pages = cs.pages_of(book)
        total, padded = cs.page_count_preview(session, book)
        data = dict(title=book.title, subtitle=book.subtitle or "", author=book.author, level=book.level,
                    trim=book.trim_key, paper=book.paper, back_text=book.back_text or "",
                    default_back=cs.default_back_text(book), look=book.cover_style,
                    built=book.built_at is not None, build=cs.last_build(book),
                    styles=cs.styles_of(book), options=cs.options_of(book), hints=cs.list_hints(book) if kind == PUZZLE else [], pages_json=book.pages_json,
                    options_json=book.options_json, large=cs.is_large_print(book),
                    old_answers=cs.old_maze_answers(book))
        try:
            cover_png = cs.cover_preview_png(load_spec(session), book)
        except Exception:  # noqa: BLE001 - a preview problem must not hide the rest of the page
            cover_png = None

    added = ""
    if padded:
        added = (f" ({padded} Notes page(s) added at the end)" if kind == PUZZLE else
                 " (one more page added to make an even count)")
    render_book_header(ctx, kind, book_id,
                       f"**{len(pages)} {info.items}** · {trims.get(data['trim'], data['trim'])} · "
                       f"{info.level_labels[data['level']].split(' - ')[0]} · "
                       f"{'Large print · ' if data['large'] else ''}the book will have **{total} pages**"
                       f"{added}", cover_png)

    _details(ctx, kind, book_id, data, len(pages), trims)
    if kind == PUZZLE:
        _puzzles(ctx, book_id, pages, data)
    else:
        _journal_pages(ctx, book_id, pages, data)
    _cover(ctx, kind, book_id, cover_png)
    _files(ctx, kind, book_id, data)
    render_make_another(ctx, kind, book_id, trims)
    _delete(ctx, kind, book_id)


def _delete(ctx: AppContext, kind: str, book_id: str) -> None:
    info = get_kind(kind)
    p = _p(kind)
    with st.expander(f"Delete this {info.label.lower()}"):
        st.caption("Deletes the book and its files. A book approved for KDP is taken off your lists instead, with "
                   "its files and approval history kept; restore it in My books under 'Deleted books'.")
        sure = st.checkbox("Yes, delete this book and its files", key=f"{p}_del_ok_{book_id}")
        if st.button("Delete book", key=f"{p}_del_{book_id}", disabled=not sure):
            try:
                with session_scope(ctx.session_factory) as session:
                    cs.get_book(session, book_id, kind)  # this page's kind only
                    # an approved book is taken off the lists with its files and approval history kept
                    message = lib.delete(session, ctx.settings.resolved_data_dir, kind, book_id, confirmed=sure)
            except (lib.LibraryError, cs.ColoringError) as exc:
                st.error(str(exc))
            else:
                st.session_state.pop(f"{p}_book", None)
                _say(kind, message)


def _details(ctx: AppContext, kind: str, book_id: str, data: dict, count: int, trims: dict[str, str]) -> None:
    info = get_kind(kind)
    p = _p(kind)
    styles_all = [k for k, _ in info.styles]
    levels = [k for k, _ in info.levels]
    theme.section(1, "Book details")
    types = "puzzle types" if kind == PUZZLE else "page types"
    saved = {"title": data["title"], "subtitle": data["subtitle"], "author": data["author"],
             "styles": list(data["styles"]), "level": data["level"], "count": count, "trim": data["trim"],
             "paper": data["paper"], "back": data["back_text"]}
    if kind == PUZZLE:
        saved |= {"print": PRINT_SIZES[int(data["large"])], "words": cs.lists_text(data["options"]["custom_words"]),
                  "themes": [t for t in data["options"]["themes"] if t in THEME_CHOICES]}
    papers = list(info.papers)
    form = kept_form.open_form(
        ctx, kf.DETAILS + book_id, prefix=f"{p}_d", save_label="Save changes", saved=saved,
        choices={"styles": styles_all, "level": levels, "trim": list(trims), "paper": papers, "print": PRINT_SIZES,
                 "themes": THEME_CHOICES},
        limits={"count": (info.min_count, info.max_count)})
    with st.expander(f"Change the title, author, {types}, size or paper", icon=":material/edit:",
                     expanded=form.put_back):
        form.notice()
        large = False
        if kind == PUZZLE:
            large, trims = _print_size(trims, **form.pick("print", PRINT_SIZES))
            if large != data["large"]:
                st.info("Press “Save changes” below to change the print size. The sudoku stay the same; the word "
                        "searches and mazes are made again to fit it.")
        with st.container(border=True):  # not a Streamlit form: a form sends nothing before its button is pressed
            title = st.text_input("Title", form["title"], **form.box("title"))
            subtitle = st.text_input("Subtitle (optional)", form["subtitle"], **form.box("subtitle"))
            author = st.text_input("Author name", form["author"], **form.box("author"))
            what = "Puzzle types" if kind == PUZZLE else "Page types"
            new_styles = st.multiselect(what, styles_all, default=form["styles"],
                                        format_func=lambda k: info.style_labels[k],
                                        help="Changing the types makes every page again.", **form.box("styles"))
            level = st.radio(info.level_word, levels, format_func=lambda k: info.level_labels[k],
                             **form.pick("level", levels))
            new_count = st.number_input(f"Number of {info.items}", min_value=info.min_count,
                                        max_value=info.max_count, value=form["count"], step=1, **form.box("count"))
            themes, own = None, None
            if kind == PUZZLE:
                themes, own = _word_list_inputs(form["themes"], form["words"], form.box("themes"), form.box("words"))
            trim_keys = list(trims)
            trim = st.selectbox("Book size", trim_keys, format_func=lambda k: trims[k], **form.pick("trim", trim_keys))
            paper = st.selectbox("Paper", papers, format_func=lambda q: PAPER_TYPE_LABELS[q],
                                 **form.pick("paper", papers))
            back = st.text_area("Back cover text (leave empty to use the text below)", form["back"], max_chars=1500,
                                **form.box("back"))
            st.caption("Default: " + data["default_back"])
            if st.button("Save changes", key=form.key("save")):
                def change(session, book):
                    cs.update_details(session, book, title=title, subtitle=subtitle, author=author, level=level,
                                      trim_key=trim, paper=PaperType(paper), back_text=back,
                                      large_print=large if kind == PUZZLE else None)
                    cs.set_styles(session, book, new_styles)
                    cs.set_design_count(session, book, int(new_count))
                    if kind == PUZZLE:
                        cs.set_word_lists(session, book, themes, own)
                    form.saved(session)
                _act(ctx, kind, book_id, change, "Saved.")
            form.status()


def _puzzles(ctx: AppContext, book_id: str, pages, data: dict) -> None:
    info = get_kind(PUZZLE)
    theme.section(2, "Your puzzles")
    st.caption("One puzzle on each page, numbered, with the answers at the back. Press “New puzzle” under any "
               "puzzle you don't like.")
    for hint in data["hints"]:
        st.info(theme.no_images(hint), icon=":material/lightbulb:")
    left, right = st.columns([1, 1])
    with left:
        solved = st.toggle("Show the answers", key=f"pz_solved_{book_id}")
    with right:
        if st.button("Make all puzzles again", key=f"pz_all_{book_id}"):
            _act(ctx, PUZZLE, book_id, lambda s, b: cs.redraw_all(s, b), "Every puzzle is new.")
    screens = max((len(pages) - 1) // PER_SCREEN + 1, 1)
    screen = 1
    if screens > 1:
        labels = [f"{k * PER_SCREEN + 1} to {min((k + 1) * PER_SCREEN, len(pages))}" for k in range(screens)]
        picked = st.radio("Puzzles", labels, horizontal=True, key=f"pz_screen_{book_id}")
        screen = labels.index(picked) + 1
    first = (screen - 1) * PER_SCREEN
    shown = list(range(first, min(first + PER_SCREEN, len(pages))))
    with st.container(key=f"kdp_grid_pz_{book_id}"):  # two puzzles per row on a phone (theme.CSS)
        for start in range(0, len(shown), COLUMNS):
            columns = st.columns(COLUMNS)
            for offset, column in enumerate(columns):
                if start + offset >= len(shown):
                    break
                index = shown[start + offset]
                page = pages[index]
                with column:
                    picture = _page_png(ctx, book_id, data["pages_json"], data["level"], data["trim"], data["options_json"],
                                        index, solved, data["look"])
                    st.image(picture, caption=f"Puzzle {index + 1} · {info.style_labels[page.style]}"
                                              + (f" · {wordlists.theme_label(page.theme)}" if page.theme else ""),
                             width="stretch")
                    if st.button("New puzzle", key=f"pz_new_{book_id}_{index}", width="stretch"):
                        _act(ctx, PUZZLE, book_id, lambda s, b, i=index: cs.redraw_page(s, b, i))


def _journal_pages(ctx: AppContext, book_id: str, pages, data: dict) -> None:
    info = get_kind(JOURNAL)
    theme.section(2, "Your pages")
    counts: dict[str, int] = {}
    firsts: dict[str, int] = {}
    for index, page in enumerate(pages):
        counts[page.style] = counts.get(page.style, 0) + 1
        firsts.setdefault(page.style, index)
    st.caption("The pages come in sections, in the order you picked the types. One page of each type is shown.")
    with st.container(key=f"kdp_grid_jr_{book_id}"):  # two pages per row on a phone (theme.CSS)
        columns = st.columns(min(len(counts), COLUMNS) or 1)
        for k, (style, number) in enumerate(counts.items()):
            with columns[k % len(columns)]:
                picture = _page_png(ctx, book_id, data["pages_json"], data["level"], data["trim"], None, firsts[style],
                                    False, data["look"])
                st.image(picture, caption=f"{info.style_labels[style]} · {number} pages", width="stretch")


def _cover(ctx: AppContext, kind: str, book_id: str, cover_png: bytes | None) -> None:
    theme.section(3, "Cover")
    render_cover_panel(ctx, _p(kind), book_id, cover_png,
                       lambda change, done: _act(ctx, kind, book_id, change, done))


def _files(ctx: AppContext, kind: str, book_id: str, data: dict) -> None:
    info = get_kind(kind)
    p = _p(kind)
    theme.section(4, "Make the book files")
    st.caption("Makes the print interior PDF, the full paperback cover PDF (back, spine and front) and a front "
               "cover picture, then checks them against the KDP sizes saved in this app.")
    if st.button("Make the book files", type="primary", key=f"{p}_build_{book_id}"):
        with st.spinner("Making the files… this can take a little while for a big book."):
            try:
                with session_scope(ctx.session_factory) as session:
                    summary = cs.build_files(session, cs.get_book(session, book_id, kind),
                                             ctx.settings.resolved_data_dir)
            except cs.ColoringError as exc:
                _fail(kind, str(exc))
        if not summary.passed:
            _warn(kind, "The files were made, but some checks failed. See the list below.")
        _say(kind, "The files are ready.")

    build = data["build"]
    if not build:
        return
    if data.get("old_answers"):  # tracing books and designed journals show their files here too
        st.error(cs.OLD_MAZE_ANSWERS)
    if not data["built"]:
        st.warning("You changed the book after these files were made. Press “Make the book files” again.")
    fails = [c for c in build["checks"] if c["status"] == CheckStatus.FAIL.value]
    st.markdown(f"**{build['page_count']} pages**, {build['designs']} {info.items}. "
                + ("All checks passed." if not fails else f"{len(fails)} check(s) failed."))
    with st.expander("File checks", expanded=bool(fails)):
        for check in build["checks"]:
            icon = STATUS_ICONS.get(check['status'], '')
            st.markdown(f"{icon} **{check['name']}**: {theme.no_images(check['detail'])}")
        for note in build.get("notes", []):
            st.caption(theme.no_images(note))
    with session_scope(ctx.session_factory) as session:
        book = cs.get_book(session, book_id, kind)
        downloads = []
        for file_kind, (_, _, label) in cs.FILE_KINDS.items():
            try:
                downloads.append((file_kind, label, *cs.read_file(ctx.settings.resolved_data_dir, book, file_kind)))
            except cs.ColoringError as exc:
                st.error(str(exc))
    for file_kind, label, name, payload, media in downloads:
        st.download_button(f"Download {label}", data=payload, file_name=name, mime=media,
                           key=f"{p}_dl_{book_id}_{file_kind}")
    if data["built"] and not fails:
        open_book_button("kdp-listing-builder", "Next: write the KDP listing", kind, book_id,
                         key=f"{p}_next_{book_id}")
        st.caption("The listing is the description, keywords and price. After it, you approve the book and "
                   "download the package with the KDP steps. The app never uploads anything for you.")
    else:
        st.info("Make the book files again once the book is as you want it and every check passes. Then the "
                "button to write the KDP listing shows here.")
