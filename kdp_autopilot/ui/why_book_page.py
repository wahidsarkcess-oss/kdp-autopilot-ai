"""Why book page: books with one idea on every page, for children and teens.

Four formats: Why questions, life lessons, fun facts and Would you rather. The plan comes from Claude by copy and
paste (or OpenRouter); the owner makes the pictures with a picture tool and uploads them (optional for life lessons
and Would you rather); the app sets every word, checks the pictures and text, and makes the print files. UI only:
every change goes through ``kdp_autopilot.services.why_books``. Nothing is uploaded to Amazon.
"""

from __future__ import annotations

import hashlib

import streamlit as st

from kdp_autopilot.ai.manual import format_prompt_for_copy
from kdp_autopilot.coloring.book import PALETTES
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import PAPER_TYPE_LABELS, CheckStatus, PaperType
from kdp_autopilot.makers import why_book as wb
from kdp_autopilot.makers.kinds import FACTS, LESSONS, PAGE_KINDS, WHY, WYR, get_kind
from kdp_autopilot.quality.reference_lists import check_first_note
from kdp_autopilot.services import coloring as cs
from kdp_autopilot.services import kept_forms as kf
from kdp_autopilot.services import library as lib
from kdp_autopilot.services import openrouter as orr
from kdp_autopilot.services import why_books as wbs
from kdp_autopilot.services.bootstrap import AppContext
from kdp_autopilot.services.production import load_spec
from kdp_autopilot.ui import openrouter_panel as orp
from kdp_autopilot.ui import kept_form, theme
from kdp_autopilot.ui.book_header import render_book_header
from kdp_autopilot.ui.coloring_kdp_pages import open_book_button
from kdp_autopilot.ui.cover_panel import render_cover_panel
from kdp_autopilot.ui.drafts import draft_text_area, forget

NEW_BOOK = "__new__"
P = "wb"
STATUS_ICONS = {CheckStatus.PASS.value: "✅", CheckStatus.WARNING.value: "⚠️", CheckStatus.FAIL.value: "❌",
                CheckStatus.NOT_EVALUABLE.value: "➖"}
INTRO = ("Make a book with one idea on every page: big questions like \"Why are flamingos pink?\", funny life "
         "lessons, fun facts, or Would you rather. Claude plans the pages; you make the pictures with ChatGPT, "
         "Gemini or another picture tool you may use, and upload them. The app sets every word itself, so the text "
         "prints sharp and spelled right, checks the pictures, asks you to check every page, and makes the print "
         "PDF and cover. Nothing is uploaded to Amazon: you publish on KDP yourself.")
# What the owner looks for before ticking a page.
CHECK_HELP = {
    WHY: "Look each one up in a reliable source (an encyclopedia, a science museum, NASA, National Geographic...). "
         "If something is wrong, fix it under 'Change this page's words' below.",
    LESSONS: "Read the whole page as a reader would. The story should be made up, the advice kind and safe for the "
             "age, and any fact right: look those up. If something is off, fix it under 'Change this page's words' "
             "below.",
    WYR: "Read both choices as a reader would: silly is fine, scary, mean or dangerous is not. If something is off, "
         "fix it under 'Change this page's words' below.",
}
CHECK_HELP[FACTS] = CHECK_HELP[WHY]
SUBJECTS = {WHY: "animals, space, the human body, weather and oceans",
            LESSONS: "school, friends, family and being late",
            FACTS: "animals, space, the human body and records",
            WYR: "food, animals, school and superpowers"}
COPY_HELP = ("Copy this prompt (the copy button is at its top right), paste it into a new chat at claude.ai, then "
             "copy Claude's whole answer and paste it in the box below.")
PAPER_NOTES = {PaperType.STANDARD_COLOR_WHITE: "Standard color costs less to print but KDP needs at least 72 pages "
                                               "(about 70 {items}).",
               PaperType.PREMIUM_COLOR_WHITE: "Premium color is richer and allows books from 24 pages, but costs "
                                              "more to print.",
               PaperType.BW_WHITE: "Black and white costs the least to print and allows books from 24 pages. The "
                                   "same pages print in shades of grey, pictures too.",
               PaperType.BW_CREAM: "Black and white on cream paper, from 24 pages. The same pages print in shades "
                                   "of grey, pictures too."}


def _say(message: str) -> None:
    st.session_state[f"{P}_flash"] = message
    st.rerun()


def _fail(message: str) -> None:
    st.session_state[f"{P}_error"] = message
    st.rerun()


def _key(name: str, fmt: str) -> str:
    """A widget key of the new-book form: its own for each format, because the choices differ."""
    return f"{P}_{name}" if fmt == WHY else f"{P}_{name}_{fmt}"


def _trims(session, kind: str) -> dict[str, str]:
    return {t.key: t.label for t in cs.offered_trims(load_spec(session), kind)}


def _warn(message: str) -> None:
    st.session_state[f"{P}_warning"] = message
    st.rerun()


def _messages() -> None:
    if message := st.session_state.pop(f"{P}_warning", None):
        st.warning(theme.no_images(message))
    if message := st.session_state.pop(f"{P}_error", None):
        st.error(theme.no_images(message))
    if message := st.session_state.pop(f"{P}_flash", None):
        st.success(theme.no_images(message))


def _act(ctx: AppContext, book_id: str, action, done: str | None = None) -> None:
    try:
        with session_scope(ctx.session_factory) as session:
            action(session, wbs.get(session, book_id))
    except cs.ColoringError as exc:
        _fail(str(exc))
        return
    if done:
        _say(done)
    st.rerun()


@st.cache_data(max_entries=300, show_spinner=False)
def _page_png(_ctx: AppContext, book_id: str, page_json: str, palette: str, level: str, trim: str, paper: str,
              count: int, index: int, look: str) -> bytes:
    # The arguments after book_id are only here so the cache forgets a preview when the page changes.
    with session_scope(_ctx.session_factory) as session:
        book = wbs.get(session, book_id)
        return wbs.page_preview_png(_ctx.settings.resolved_data_dir, load_spec(session), book, index, width_px=420)


def render_why_book(ctx: AppContext) -> None:
    st.title("Why book")
    _messages()
    st.caption(INTRO)
    with session_scope(ctx.session_factory) as session:
        books = [(b.id, f"{b.title} · {wb.get_format(b.kind).name}") for b in wbs.list_books(session)]
    options = [NEW_BOOK] + [bid for bid, _ in books]
    names = dict(books)
    if pending := st.session_state.pop(f"{P}_select_next", None):
        st.session_state[f"{P}_book"] = pending
    if st.session_state.get(f"{P}_book") not in options:
        st.session_state[f"{P}_book"] = options[1] if len(options) > 1 else NEW_BOOK
    choice = st.selectbox("Your book", options, key=f"{P}_book",
                          format_func=lambda o: "Start a new book" if o == NEW_BOOK else names[o])
    kept_form.others_waiting(ctx, books, choice, f"{P}_select_next")
    if choice == NEW_BOOK:
        _new_book(ctx)
    else:
        _book_view(ctx, choice)


# --------------------------------------------------------------------------------- a new book

def _title_warning(*texts: str | None) -> None:
    """A title that uses a phrase like "Murphy's Law": say where to look it up before publishing."""
    if note := check_first_note(*texts):
        st.warning(theme.no_images(note + "."), icon=":material/gavel:")


def _new_book(ctx: AppContext) -> None:
    fmt = st.radio("What kind of book?", PAGE_KINDS, format_func=lambda k: wb.get_format(k).name, key=f"{P}_format",
                   captions=[wb.get_format(k).blurb for k in PAGE_KINDS])
    spec, info = wb.get_format(fmt), get_kind(fmt)
    st.caption(f"Every {spec.one} needs a picture in this kind of book." if spec.picture_required else
               "Pictures are optional in this kind of book: a page without one gets a bigger layout.")
    with session_scope(ctx.session_factory) as session:
        trims = _trims(session, fmt)
    theme.section(1, f"Plan the {spec.many} with Claude")
    subject = st.text_input("What is the book about?", key=f"{P}_subject",
                            placeholder=SUBJECTS[fmt])
    ages = st.radio("Reading age", [k for k, _ in info.levels], format_func=info.level_labels.get, horizontal=True,
                    key=f"{P}_ages", index=1)
    count = int(st.number_input(f"How many {spec.many} to ask for now", min_value=5, max_value=wb.PLAN_BATCH * 2,
                                value=wb.PLAN_BATCH, step=5, key=f"{P}_count",
                                help="Claude's answer can get cut off when it is very long. Ask for about 35 now; "
                                     f"you can add more {spec.many} to the book afterwards."))
    title_idea = st.text_input("Title idea (optional)", key=f"{P}_title_idea")
    _title_warning(title_idea)
    with session_scope(ctx.session_factory) as session:
        request = wbs.plan_request(session, subject, ages, count, title_idea, fmt=fmt)

    answer = None
    provider_note = None
    if orp.is_ready(ctx):
        st.caption("Or let OpenRouter write the plan with one button:")
        outcome = orp.render_run(ctx, orr.Task.WRITING, request, key=_key("plan_openrouter", fmt),
                                 label="Write the plan with OpenRouter")
        if outcome is not None:
            answer, provider_note = outcome.result.text, outcome.result.model
    else:
        st.caption(":material/smart_toy: Turn OpenRouter on in Settings > AI models to do this with one button, or "
                   "use Claude below.")
    st.markdown("**Copy this prompt into Claude**")
    st.caption(COPY_HELP)
    st.code(format_prompt_for_copy(request), language=None, wrap_lines=True, height=220)

    theme.section(2, "Make the book from Claude's answer")
    pasted = draft_text_area(ctx, "Paste Claude's whole answer here", key=f"{P}_answer", scope="page-book-plan",
                             height=200)
    author = st.text_input("Author name (as it should show on the cover)", key=f"{P}_author")
    trim = st.selectbox("Book size", list(trims), format_func=trims.get, key=_key("trim", fmt))
    paper = st.selectbox("Paper", list(info.papers), format_func=lambda q: PAPER_TYPE_LABELS[q],
                         key=_key("paper", fmt))
    st.caption(PAPER_NOTES[paper].format(items=spec.many))
    palette = st.selectbox("Colors", list(PALETTES), format_func=lambda k: PALETTES[k][0], key=f"{P}_palette")
    pressed = st.button("Make the book from this answer", type="primary", key=f"{P}_create")
    if answer is None and not pressed:
        return
    if not author.strip():
        st.error("Type the author name first (it goes on the cover and the title page).")
        return
    try:
        with session_scope(ctx.session_factory) as session:
            book = wbs.create_from_plan(session, answer if answer is not None else pasted, author=author,
                                        subject=subject, ages_key=ages, trim_key=trim, paper=paper, palette=palette,
                                        fmt=fmt)
            book_id, made = book.id, len(wbs.pages(book))
    except cs.ColoringError as exc:
        st.error(theme.no_images(f"The book was not made. {exc}"))
        return
    forget(ctx, f"{P}_answer", "page-book-plan")
    st.session_state[f"{P}_select_next"] = book_id
    via = f" (written by {provider_note})" if provider_note else ""
    todo = ("make a picture for each page and check its facts" if spec.picture_required else
            "read and tick each page, and add pictures where you want them")
    _say(f"Your {info.name} has {theme.plural(made, spec.one)}{via}. Next: {todo}.")


# --------------------------------------------------------------------------------- one book

def _book_view(ctx: AppContext, book_id: str) -> None:
    root = ctx.settings.resolved_data_dir
    with session_scope(ctx.session_factory) as session:
        book = wbs.get(session, book_id)
        spec = load_spec(session)
        kind = book.kind
        trims = _trims(session, kind)
        pages = wbs.pages(book)
        total, padded = cs.page_count_preview(session, book)
        data = dict(title=book.title, subtitle=book.subtitle or "", author=book.author, level=book.level,
                    trim=book.trim_key, paper=book.paper, back_text=book.back_text or "",
                    default_back=cs.default_back_text(book), palette=book.cover_palette, look=book.cover_style,
                    built=book.built_at is not None, build=cs.last_build(book), options=wbs.options(book),
                    kind=kind)
        checked, _ = wbs.fact_summary(book)
        pictured, _ = wbs.picture_summary(book)
        try:
            cover_png = wbs.cover_preview_png(root, spec, book)
        except Exception:  # noqa: BLE001 - a preview problem must not hide the rest of the page
            cover_png = None
    fmt, info = wb.get_format(kind), get_kind(kind)
    turn = theme.plural(padded, "'Your turn' page")
    added = f" ({turn} added at the end)" if padded else ""
    render_book_header(ctx, kind, book_id,
                       f"**{theme.plural(len(pages), fmt.one)}** · {trims.get(data['trim'], data['trim'])} · "
                       f"{info.level_labels[data['level']].split(' - ')[0]} · "
                       f"{PAPER_TYPE_LABELS[data['paper']].lower()} · the book will have **{total} pages**{added}",
                       cover_png)
    left, right = st.columns(2)
    left.progress(pictured / max(len(pages), 1), text=f"Pictures: {pictured} of {len(pages)}"
                  + ("" if fmt.picture_required else " (optional)"))
    right.progress(checked / max(len(pages), 1), text=f"{fmt.check_name}: {checked} of {len(pages)}")
    _title_warning(data["title"], data["subtitle"])

    _details(ctx, book_id, data, trims)
    _pages(ctx, book_id, pages, data)
    _more(ctx, book_id, data, len(pages))
    _cover(ctx, book_id, data, cover_png)
    _files(ctx, book_id, data)
    with st.expander(f"Delete this {info.name}"):
        st.caption("Deletes the book, its pictures and its files. A book approved for KDP is taken off your lists "
                   "instead, with its files and approval history kept; restore it in My books under 'Deleted "
                   "books'.")
        sure = st.checkbox("Yes, delete this book", key=f"{P}_del_ok_{book_id}")
        if st.button("Delete book", key=f"{P}_del_{book_id}", disabled=not sure):
            try:
                with session_scope(ctx.session_factory) as session:
                    wbs.get(session, book_id)
                    message = lib.delete(session, root, kind, book_id, confirmed=sure)
            except (lib.LibraryError, cs.ColoringError) as exc:
                st.error(str(exc))
            else:
                st.session_state.pop(f"{P}_book", None)
                _say(message)


def _details(ctx: AppContext, book_id: str, data: dict, trims: dict[str, str]) -> None:
    theme.section(1, "Book details")
    info = get_kind(data["kind"])
    papers = list(info.papers)
    levels, trim_keys, palettes = [k for k, _ in info.levels], list(trims), list(PALETTES)
    form = kept_form.open_form(
        ctx, kf.DETAILS + book_id, prefix=f"{P}_d", save_label="Save changes",
        saved={"title": data["title"], "subtitle": data["subtitle"], "author": data["author"], "level": data["level"],
               "trim": data["trim"], "paper": data["paper"], "palette": data["palette"],
               "style": data["options"]["picture_style"], "back": data["back_text"]},
        choices={"level": levels, "trim": trim_keys, "paper": papers, "palette": palettes})
    with st.expander("Change the title, author, reading age, size, paper, colors or picture style",
                     icon=":material/edit:", expanded=form.put_back):
        form.notice()
        with st.container(border=True):  # not a Streamlit form: a form sends nothing before its button is pressed
            title = st.text_input("Title", form["title"], **form.box("title"))
            subtitle = st.text_input("Subtitle (optional)", form["subtitle"], **form.box("subtitle"))
            author = st.text_input("Author name", form["author"], **form.box("author"))
            level = st.radio("Reading age", levels, horizontal=True, format_func=info.level_labels.get,
                             **form.pick("level", levels))
            trim = st.selectbox("Book size", trim_keys, format_func=trims.get, **form.pick("trim", trim_keys))
            paper = st.selectbox("Paper", papers, format_func=lambda q: PAPER_TYPE_LABELS[q],
                                 **form.pick("paper", papers))
            palette = st.selectbox("Colors", palettes, format_func=lambda k: PALETTES[k][0],
                                   **form.pick("palette", palettes))
            style = st.text_input("Picture style (added to every picture prompt)", form["style"], max_chars=300,
                                  **form.box("style"))
            back = st.text_area("Back cover text (leave empty to use the text below)", form["back"], max_chars=1500,
                                **form.box("back"))
            st.caption("Default: " + theme.md(data["default_back"]))
            if st.button("Save changes", key=form.key("save")):
                def change(session, book):
                    cs.update_details(session, book, title=title, subtitle=subtitle, author=author, level=level,
                                      trim_key=trim, paper=paper, back_text=back)
                    wbs.set_style(session, book, picture_style=style, palette=palette)
                    form.saved(session)
                _act(ctx, book_id, change, "Saved. Make the book files again when you are ready.")
            form.status()


def _label(i: int, page: wb.WhyPage, fmt: wb.Format) -> str:
    marks = ("🖼" if page.picture else "▫") + ("✔" if page.checked else "·")
    return f"{i + 1}. {fmt.title_of(page)} {marks}"


def _pages(ctx: AppContext, book_id: str, pages: list[wb.WhyPage], data: dict) -> None:
    fmt = wb.get_format(data["kind"])
    One = fmt.one.capitalize()
    theme.section(2, "Pages: a picture and a fact check for each" if fmt.picture_required else
                  "Pages: read and tick each one")
    st.caption(f"🖼 has its picture · ✔ {'facts checked' if fmt.picture_required else 'read and ticked'}. Go through "
               f"the {fmt.many} one by one.")
    key = f"{P}_page_{book_id}"  # the question shown, kept apart from the picker so a new label can't lose it
    try:
        index = max(0, min(int(st.session_state.get(key, 0)), len(pages) - 1))
    except (TypeError, ValueError):
        index = 0
    labels = [_label(i, p, fmt) for i, p in enumerate(pages)]
    picked = st.selectbox(One, labels, index=index, key=f"{P}_pick_{book_id}_{index}")
    if picked in labels and labels.index(picked) != index:
        st.session_state[key] = labels.index(picked)
        st.rerun()
    back, forward = st.columns(2)
    if back.button("Previous", key=f"{P}_prev_{book_id}", disabled=index == 0, icon=":material/arrow_back:",
                   width="stretch"):
        st.session_state[key] = index - 1
        st.rerun()
    if forward.button("Next", key=f"{P}_next_{book_id}", disabled=index >= len(pages) - 1,
                      icon=":material/arrow_forward:", width="stretch"):
        st.session_state[key] = index + 1
        st.rerun()
    page = pages[index]
    root = ctx.settings.resolved_data_dir
    with session_scope(ctx.session_factory) as session:
        book = wbs.get(session, book_id)
        problems = wbs.page_problems(load_spec(session), book, index, root)
        prompt = wb.picture_prompt(page, data["options"]["picture_style"], wbs.ages(book), data["kind"])
    preview, side = st.columns([3, 2])
    with preview:
        page_json = str(wb.page_to_dict(page))
        st.image(_page_png(ctx, book_id, page_json, data["palette"], data["level"], data["trim"],
                           data["paper"].value, len(pages), index, data["look"]), width="stretch")
    with side:
        if problems:
            for problem in problems:
                st.caption(f":material/radio_button_unchecked: {theme.md(problem)}")
        else:
            st.caption(":material/check_circle: This page is ready.")

    st.markdown("**1. Make its picture**" if fmt.picture_required else "**1. Add a picture (optional)**")
    st.caption("Copy this into ChatGPT, Gemini or another picture tool you may use, save the picture it makes, "
               "then upload it here. Ask again for a new picture if it shows any words or letters.")
    st.code(prompt, language=None, wrap_lines=True)
    nonce = st.session_state.get(f"{P}_up_n_{book_id}_{index}", 0)
    upload = st.file_uploader("Upload the picture (PNG or JPG)", type=["png", "jpg", "jpeg"],
                              key=f"{P}_up_{book_id}_{index}_{nonce}", max_upload_size=25)
    if upload is not None:
        def keep(session, book):
            return wbs.set_picture(session, book, index, upload.name, upload.getvalue(), root)
        st.session_state[f"{P}_up_n_{book_id}_{index}"] = nonce + 1
        _act(ctx, book_id, keep, f"Picture added to {fmt.one} {index + 1}.")
    if page.picture is not None:
        st.caption(f"Picture: {page.picture.width} x {page.picture.height} pixels.")
        if st.button("Remove the picture", key=f"{P}_rmpic_{book_id}_{index}"):
            _act(ctx, book_id, lambda s, b: wbs.remove_picture(s, b, index, root), "Picture removed.")

    st.markdown("**2. Check its facts**" if fmt.picture_required else "**2. Read and check it**")
    facts = list(page.facts)
    extra = [s for s in wb.sentences_to_check(page, data["kind"]) if s not in facts]
    if facts:
        st.markdown("\n".join(f"- {theme.md(f)}" for f in facts))
    if extra:
        st.caption("Also check these sentences, which have numbers or words like 'biggest' or 'only':")
        st.markdown("\n".join(f"- {theme.md(f)}" for f in extra))
    st.caption(CHECK_HELP[data["kind"]])
    sure = st.checkbox(fmt.check_label, value=page.checked,
                       key=f"{P}_ok_{book_id}_{index}_{int(page.checked)}")
    if sure != page.checked:
        _act(ctx, book_id, lambda s, b: wbs.set_checked(s, b, index, sure))

    with st.expander("Change this page's words", icon=":material/edit_note:"):
        with st.form(f"{P}_edit_{book_id}_{index}"):
            topic = st.text_input("Topic", value=page.topic, max_chars=40)
            # Each piece of text the format uses, under the format's own label for it.
            texts = {"question": "", "answer": "", "fact": "", "myth": "", "truth": ""}
            for slot in fmt.slots:
                label, value = slot.label_for(data["level"]), getattr(page, slot.field)
                texts[slot.field] = (
                    st.text_area(label, value=value, max_chars=slot.max_chars, height=150 if slot.max_chars > 500 else
                                 90) if slot.max_chars >= 500 else
                    st.text_input(label, value=value, max_chars=slot.max_chars))
            idea = st.text_area("Picture idea", value=page.picture_idea, max_chars=600, height=80)
            fact_lines = "\n".join(page.facts)
            if fmt.facts:
                fact_lines = st.text_area("Facts to check (one per line)", value=fact_lines, height=90)
            st.caption("Changing the words asks you to check " + (
                "the facts of this page again." if fmt.picture_required else "this page again."))
            if st.form_submit_button("Save this page"):
                def save(session, book):
                    wbs.update_page(session, book, index, topic=topic, picture_idea=idea, facts=fact_lines, **texts)
                _act(ctx, book_id, save, f"{One} {index + 1} saved.")
    with st.expander(f"Move or remove this {fmt.one}", icon=":material/swap_vert:"):
        up, down = st.columns(2)
        if up.button("Move up", key=f"{P}_up1_{book_id}_{index}", disabled=index == 0, width="stretch"):
            st.session_state[key] = index - 1
            _act(ctx, book_id, lambda s, b: wbs.move_page(s, b, index, -1))
        if down.button("Move down", key=f"{P}_dn1_{book_id}_{index}", disabled=index >= len(pages) - 1,
                       width="stretch"):
            st.session_state[key] = index + 1
            _act(ctx, book_id, lambda s, b: wbs.move_page(s, b, index, 1))
        sure_rm = st.checkbox(f"Yes, remove this {fmt.one} and its picture", key=f"{P}_rm_ok_{book_id}_{index}")
        if st.button(f"Remove this {fmt.one}", key=f"{P}_rm_{book_id}_{index}", disabled=not sure_rm):
            st.session_state[key] = max(0, index - 1)
            _act(ctx, book_id, lambda s, b: wbs.remove_page(s, b, index, ctx.settings.resolved_data_dir),
                 f"{One} removed.")


def _more(ctx: AppContext, book_id: str, data: dict, count: int) -> None:
    fmt = wb.get_format(data["kind"])
    theme.section(3, f"Add more {fmt.many}")
    with st.expander(f"Ask for more {fmt.many} (the book has {count})", icon=":material/add_circle:"):
        if data["paper"] == PaperType.STANDARD_COLOR_WHITE and count < 70:
            st.caption(f"Standard color needs a 72-page book: about {70 - count} more {fmt.many} would fill it "
                       "instead of 'Your turn' pages.")
        more = int(st.number_input("How many more", min_value=1, max_value=wb.PLAN_BATCH, value=min(
            wb.PLAN_BATCH, max(5, 70 - count)), step=5, key=f"{P}_more_n_{book_id}"))
        with session_scope(ctx.session_factory) as session:
            request = wbs.more_request(wbs.get(session, book_id), more)
        answer = None
        if orp.is_ready(ctx):
            outcome = orp.render_run(ctx, orr.Task.WRITING, request, key=f"{P}_more_openrouter_{book_id}",
                                     label="Write them with OpenRouter")
            if outcome is not None:
                answer = outcome.result.text
        st.caption(COPY_HELP)
        st.code(format_prompt_for_copy(request), language=None, wrap_lines=True, height=180)
        pasted = draft_text_area(ctx, "Paste Claude's answer here", key=f"{P}_more_answer_{book_id}",
                                 scope=f"page-book-more:{book_id}", height=160)
        if st.button(f"Add these {fmt.many}", key=f"{P}_more_add_{book_id}", type="primary") or answer is not None:
            text = answer if answer is not None else pasted
            try:
                with session_scope(ctx.session_factory) as session:
                    added, skipped = wbs.add_from_plan(session, wbs.get(session, book_id), text)
            except cs.ColoringError as exc:
                st.error(theme.no_images(str(exc)))
                return
            forget(ctx, f"{P}_more_answer_{book_id}", f"page-book-more:{book_id}")
            note = f" ({theme.plural(skipped, fmt.one)} already in the book left out)" if skipped else ""
            _say(f"{theme.plural(added, fmt.one)} added{note}.")


def _cover(ctx: AppContext, book_id: str, data: dict, cover_png: bytes | None) -> None:
    theme.section(4, "Cover")
    render_cover_panel(ctx, P, book_id, cover_png, lambda change, done: _act(ctx, book_id, change, done))
    st.caption("The front cover shows up to six of the book's pictures under its title, or one big cover picture if you "
               "add one below. Change the colors in Book details. The back cover shows the back cover text, with the "
               "barcode area left clear.")
    fmt, root = wb.get_format(data["kind"]), ctx.settings.resolved_data_dir
    own = wb.picture_from_dict(data["options"]["cover_picture"])
    with st.expander("Change the cover picture" if own else "Add a cover picture (optional)",
                     icon=":material/add_photo_alternate:"):
        st.caption("Copy this into ChatGPT, Gemini or another picture tool you may use, save the picture it makes, "
                   "then upload it here. The app adds the title and author itself.")
        st.code(wb.cover_prompt(data["title"], data["options"]["subject"], data["options"]["picture_style"],
                                wb.get_ages(data["level"]), fmt.key), language=None, wrap_lines=True)
        nonce = st.session_state.get(f"{P}_cover_n_{book_id}", 0)
        upload = st.file_uploader("Upload the cover picture (PNG or JPG)", type=["png", "jpg", "jpeg"],
                                  key=f"{P}_cover_up_{book_id}_{nonce}", max_upload_size=25)
        if upload is not None:
            st.session_state[f"{P}_cover_n_{book_id}"] = nonce + 1
            _act(ctx, book_id, lambda s, b: wbs.set_cover_picture(s, b, upload.name, upload.getvalue(), root),
                 "Cover picture added.")
        if own is not None:
            st.caption(f"Cover picture: {own.width} x {own.height} pixels.")
            if st.button("Remove the cover picture", key=f"{P}_cover_rm_{book_id}"):
                _act(ctx, book_id, lambda s, b: wbs.remove_cover_picture(s, b, root), "Cover picture removed.")


def _files(ctx: AppContext, book_id: str, data: dict) -> None:
    fmt = wb.get_format(data["kind"])
    theme.section(5, "Make the book files")
    st.caption("Makes the print interior PDF, the full paperback cover PDF (back, spine and front) and a front "
               "cover picture, then checks them: the KDP sizes, every picture, the text and "
               + ("your fact checks." if fmt.picture_required else "the pages you ticked."))
    if st.button("Make the book files", type="primary", key=f"{P}_build_{book_id}"):
        with st.spinner("Making the files… a book with many pictures takes a little while."):
            try:
                with session_scope(ctx.session_factory) as session:
                    summary = cs.build_files(session, wbs.get(session, book_id),
                                             ctx.settings.resolved_data_dir)
            except cs.ColoringError as exc:
                _fail(str(exc))
                return
        if not summary.passed:
            _warn("The files were made, but some checks failed. See the list below.")
        _say("The files are ready.")
    build = data["build"]
    if not build:
        return
    if not data["built"]:
        st.warning("You changed the book after these files were made. Press “Make the book files” again.")
    fails = [c for c in build["checks"] if c["status"] == CheckStatus.FAIL.value]
    st.markdown(f"**{build['page_count']} pages**, {theme.plural(build['designs'], fmt.one)}. "
                + ("All checks passed." if not fails else f"{theme.plural(len(fails), 'check')} failed."))
    with st.expander("File checks", expanded=bool(fails)):
        for check in build["checks"]:
            st.markdown(f"{STATUS_ICONS.get(check['status'], '')} **{check['name']}**: "
                        f"{theme.no_images(check['detail'])}")
        for note in build.get("notes", []):
            st.caption(note)
    with session_scope(ctx.session_factory) as session:
        book = wbs.get(session, book_id)
        downloads = []
        for kind, (_, _, label) in cs.FILE_KINDS.items():
            try:
                downloads.append((kind, label, *cs.read_file(ctx.settings.resolved_data_dir, book, kind)))
            except cs.ColoringError as exc:
                st.error(str(exc))
    for kind, label, name, payload, media in downloads:
        st.download_button(f"Download {label}", data=payload, file_name=name, mime=media,
                           key=f"{P}_dl_{book_id}_{kind}_{hashlib.sha256(payload).hexdigest()[:8]}")
    if data["built"] and not fails:
        open_book_button("kdp-listing-builder", "Next: write the KDP listing", data["kind"], book_id,
                         key=f"{P}_listing_{book_id}")
        st.caption("The listing is the description, keywords, reading age and price. After it, you approve the "
                   "book and download the package with the KDP steps. The app never uploads anything for you.")
    else:
        ready = "has its picture and checked facts" if fmt.picture_required else "is ticked"
        st.info(f"Make the book files again once every page {ready} and every check passes. Then the button to write "
                "the KDP listing shows here.")
