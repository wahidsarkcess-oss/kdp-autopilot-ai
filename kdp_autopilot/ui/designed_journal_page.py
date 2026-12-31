"""Designed journals on the Journal and planner page: start one for any readers or from a ready-made journal, change
its look, page plan, words and cover, look through every page and make the print files.

UI only. Changes go through ``kdp_autopilot.services.designed_journals`` and ``services.coloring``.
"""

from __future__ import annotations

import io
import json

import streamlit as st

from kdp_autopilot.ai.manual import format_prompt_for_copy
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import PAPER_TYPE_LABELS, PaperType
from kdp_autopilot.makers.designed import book as db
from kdp_autopilot.makers.designed import cover as dc
from kdp_autopilot.makers.designed import own, plans
from kdp_autopilot.makers.designed.themes import THEME_LABELS, get_theme
from kdp_autopilot.makers.journal_book import SPACING_IN
from kdp_autopilot.makers.kinds import JOURNAL, get_kind
from kdp_autopilot.makers.layout import BookText
from kdp_autopilot.production.cover import CoverDesign
from kdp_autopilot.production.kdp_specs import DEFAULT_SPEC
from kdp_autopilot.services import coloring as cs
from kdp_autopilot.services import coloring_publishing as cp
from kdp_autopilot.services import designed_journals as dj
from kdp_autopilot.services import drafts
from kdp_autopilot.services import kept_forms as kf
from kdp_autopilot.services import openrouter as orr
from kdp_autopilot.services.bootstrap import AppContext
from kdp_autopilot.services.production import load_spec
from kdp_autopilot.ui import kept_form, theme
from kdp_autopilot.ui import openrouter_panel as orp
from kdp_autopilot.ui.book_header import render_book_header
from kdp_autopilot.ui.coloring_kdp_pages import price_line
from kdp_autopilot.ui.drafts import draft_text_area, forget
from kdp_autopilot.ui.series import render_make_another

PRESET_NEXT = "jd_preset_next"  # another page can open this one on a ready-made journal, or on own.KEY
READERS_NEXT = "jd_readers_next"  # ... with (who it is for, what it is about) filled in
CHOICES = (own.KEY, *plans.OFFERED)
WRITERS = {own.CLAUDE: "Claude writes them for exactly these readers (best, by copy and paste)",
           own.APP: "The app's own general questions (quickest)"}
COPY_HELP = ("Copy this prompt (the copy button is at its top right), paste it into a new chat at claude.ai, then copy "
             "Claude's whole answer and paste it in the box below.")
ANSWER = "journal-words"  # the draft scope of the box for Claude's answer
WHO = "journal-readers"  # ... and of who and what it is about, kept while the owner is in the Claude app
COLOR, INK = "color", "ink"
PRINTING = {COLOR: "Color pages, painted drawings", INK: "Black-and-white pages, ink drawings (cheaper to print)"}
PAPERS = {COLOR: (PaperType.STANDARD_COLOR_WHITE, PaperType.PREMIUM_COLOR_WHITE),
          INK: (PaperType.BW_WHITE, PaperType.BW_CREAM)}
COLUMNS = 4


@st.cache_data(max_entries=120, show_spinner=False)
def _sample(preset_key: str, words_json: str, look: str, grey: bool, what: str) -> bytes:
    """A small picture of a journal's cover, or of its first page of one kind, before it is made."""
    preset = own.preset(own.from_dict(json.loads(words_json))) if words_json else plans.get_preset(preset_key)
    spec = DEFAULT_SPEC
    trim = spec.trim("6x9")
    if what == "cover":
        design = CoverDesign(title=preset.title, subtitle=preset.subtitle, author="Your name")
        look_of = dc.CoverLook(get_theme(look), dj.DEFAULT_LAYOUT, dj.DEFAULT_GROUND, 1)
        return dc.preview_png(look_of, design, spec, trim.width_in, trim.height_in, 300)
    paper = PaperType.BW_WHITE if grey else PaperType.STANDARD_COLOR_WHITE
    content = db.DesignedContent(BookText(preset.title, preset.subtitle, "Your name", "Your name", 2026),
                                 get_theme(look), preset, preset.plan, SPACING_IN["college"] * db.PT, 1)
    listed, _ = db.content_pages(content, 24)
    page = next(i for i, (style, _) in enumerate(listed) if style == what) + db.FRONT_PAGES
    out = io.BytesIO()
    db.page_image(content, spec, trim=trim, paper=paper, page=page, width_px=300).save(out, format="PNG")
    return out.getvalue()


@st.cache_data(max_entries=400, show_spinner=False)
def _page_png(_ctx: AppContext, book_id: str, state: str, page: int, width_px: int) -> bytes:
    # ``state`` is only here so the cache forgets a picture when the book changes.
    with session_scope(_ctx.session_factory) as session:
        return dj.page_png(load_spec(session), cs.get_book(session, book_id), page, width_px)


def _say(message: str) -> None:
    st.session_state["jr_flash"] = message
    st.rerun()


def _act(ctx: AppContext, book_id: str, action, done: str | None = None) -> None:
    from kdp_autopilot.ui import maker_pages  # imported here: it opens this page

    maker_pages._act(ctx, JOURNAL, book_id, action, done)


# ------------------------------------------------------------------------------------------ a new journal

def render_new(ctx: AppContext, trims: dict[str, str]) -> None:
    if (wanted := st.session_state.pop(PRESET_NEXT, None)) in CHOICES:
        st.session_state["jd_preset"] = wanted
    if typed := st.session_state.pop(READERS_NEXT, None):
        st.session_state["jd_own_readers"], st.session_state["jd_own_topic"] = typed
    key = st.selectbox("Who is the journal for?", CHOICES, key="jd_preset",
                       format_func=lambda k: own.LABEL if k == own.KEY else f"Ready-made: {plans.PRESETS[k].label}")
    if key == own.KEY:
        _new_own(ctx, trims)
        return
    preset = plans.PRESETS[key]
    st.markdown(f"**{preset.buyers}.** {preset.why}")
    look, ink = _look_and_samples(key, preset, None)
    form = _new_form(key, preset, trims, ink)
    if form is not None:
        _make(ctx, dict(form, preset=key, look=look))


def _look_and_samples(key: str, preset: plans.Preset, words: own.Words | None) -> tuple[str, str]:
    looks = list(THEME_LABELS)
    look = st.selectbox("Look", looks, index=looks.index(preset.theme), key=f"jd_look_{key}_{preset.theme}",
                        format_func=lambda k: THEME_LABELS[k])
    ink = st.radio("Printing", list(PRINTING), key="jd_ink", format_func=lambda k: PRINTING[k])
    shown = ["cover", *[s for s in ("weekly_reflection", preset.plan.daily, "month_review") if s]]
    words_json = json.dumps(words.to_dict(), sort_keys=True) if words else ""
    with st.container(key="kdp_grid_jd_samples"):  # two per row on a phone (theme.CSS)
        for column, what in zip(st.columns(COLUMNS), shown):
            with column:
                st.image(_sample(key, words_json, look, ink == INK, what), width="stretch",
                         caption="Cover" if what == "cover" else _page_label(what, words))
    st.caption(f"{plans.page_count(preset.plan)} pages to start with: {_plan_words(preset.plan)}. You can change every "
               "part of it after you make it.")
    return look, ink


def _page_label(style: str, words: own.Words | None = None) -> str:
    """What a page is called on the screen; an own journal's pages have the names it gives them."""
    if words is not None and style in ("own_day", "own_table"):
        return words.day_title if style == "own_day" else words.table_title
    return plans.PAGE_LABELS[style].split(" (")[0]


def _new_form(key: str, preset: plans.Preset, trims: dict[str, str], ink: str, *, from_answer: bool = False
              ) -> dict | None:
    """The last boxes and the button. None until the button is pressed."""
    info = get_kind(JOURNAL)
    empty = " (leave empty to use Claude's)" if from_answer else ""
    with st.form(f"jd_new_{key}"):
        title = st.text_input("Journal title" + empty, "" if from_answer else preset.title, max_chars=200,
                              key=f"jd_title_{key}_{preset.title}_{from_answer}",
                              help="Search Amazon for the title before you publish, and change it if a book like "
                                   "yours already has it.")
        subtitle = st.text_input("Journal subtitle (optional)" + empty, "" if from_answer else preset.subtitle,
                                 max_chars=250, key=f"jd_subtitle_{key}_{preset.subtitle}_{from_answer}")
        author = st.text_input("Author name on the cover", key="jd_author")
        trim = st.selectbox("Journal size", list(trims), format_func=lambda k: trims[k])
        paper = st.selectbox("Paper for the pages", PAPERS[ink], format_func=lambda q: PAPER_TYPE_LABELS[q],
                             key=f"jd_paper_{key}_{ink}")
        levels = [k for k, _ in info.levels]
        level = st.radio("Space between the lines", levels, index=levels.index(info.default_level),
                         format_func=lambda k: info.level_labels[k])
        go = st.form_submit_button("Make this journal", type="primary", icon=":material/menu_book:")
    if not go:
        return None
    return dict(title=title, subtitle=subtitle, author=author, trim_key=trim, paper=PaperType(paper), level=level)


def _make(ctx: AppContext, values: dict, left_out: tuple[str, ...] = ()) -> None:
    try:
        with session_scope(ctx.session_factory) as session:
            book = dj.create(session, **values)
            book_id, count = book.id, len(cs.pages_of(book))
    except cs.ColoringError as exc:
        st.error(theme.no_images(str(exc)))
        return
    if values.get("words") and values["words"].source == own.CLAUDE:
        forget(ctx, "jd_own_answer", ANSWER)
    if values.get("words"):
        with session_scope(ctx.session_factory) as session:
            drafts.clear_draft(session, WHO)
    _left_out_note(left_out)
    st.session_state["jr_select_next"] = book_id
    _say(f"Your {count}-page journal is ready to look at below.")


def _left_out_note(left_out: tuple[str, ...]) -> None:
    if left_out:
        st.session_state["jr_warning"] = theme.no_images(
            f"{theme.plural(len(left_out), 'piece')} of Claude's answer {'was' if len(left_out) == 1 else 'were'} left out: "
            + "; ".join(left_out[:6]) + ("; and more" if len(left_out) > 6 else "") + ".")


# ------------------------------------------------------------------------------------------ any readers

WHO_BOXES = ("jd_own_readers", "jd_own_topic", "jd_own_shape")


def _fill_who(ctx: AppContext) -> None:
    """Put back who and what it is about after a reload: the owner was in the Claude app in between."""
    if any(k in st.session_state for k in WHO_BOXES):
        return
    with session_scope(ctx.session_factory) as session:
        draft = drafts.load_draft(session, WHO)
    try:
        values = json.loads(draft.text) if draft else []
    except ValueError:
        return
    if len(values) == len(WHO_BOXES) and values[2] in own.SHAPES:
        st.session_state.update(zip(WHO_BOXES, values))


def _keep_who(ctx: AppContext, *values: str) -> None:
    text = json.dumps(values)
    if st.session_state.get("jd_own_kept") != text:
        with session_scope(ctx.session_factory) as session:
            drafts.save_draft(session, WHO, text)
        st.session_state["jd_own_kept"] = text


def _new_own(ctx: AppContext, trims: dict[str, str]) -> None:
    """A journal for readers the owner types in."""
    _fill_who(ctx)
    st.caption("For any niche: anglers, dog trainers, new runners, book lovers. Say who will write in it and what it is "
               "about, in a few words.")
    readers = st.text_input("Who will write in it?", key="jd_own_readers", max_chars=own.READERS,
                            placeholder="for example: weekend anglers")
    topic = st.text_input("What is it about?", key="jd_own_topic", max_chars=own.TOPIC,
                          placeholder="for example: bass fishing")
    shape = st.radio("What kind of journal?", list(own.SHAPES), key="jd_own_shape", format_func=own.SHAPES.get)
    if not readers.strip() or not topic.strip():
        st.info("Fill in both boxes and the look, the sample pages and the next steps show here.",
                icon=":material/edit:")
        return
    try:
        words = dj.general_words(readers, topic, shape)
    except cs.ColoringError as exc:
        st.error(theme.no_images(str(exc)))
        return
    _keep_who(ctx, readers, topic, shape)
    writer = st.radio("Who writes the questions?", list(WRITERS), key="jd_own_writer", format_func=WRITERS.get)
    result = None
    answer = ""
    if writer == own.CLAUDE:
        answer, result = _claude_words(ctx, readers, topic, shape)
        words = result.words if result else words
    preset = own.preset(words)
    look, ink = _look_and_samples(own.KEY, preset, words)
    if writer == own.CLAUDE and result is None:
        st.caption("These samples show the app's general words. Claude's words show here once you paste the answer.")
    form = _new_form(own.KEY, preset, trims, ink, from_answer=writer == own.CLAUDE and result is None)
    if form is None:
        return
    if writer == own.CLAUDE and result is None:
        st.error("Paste Claude's answer first (step 2), or choose the app's own general questions." if not answer.strip() else
                 "Claude's answer can't be used yet: see the message under the box in step 2.")
        return
    form["title"] = form["title"].strip() or words.title
    form["subtitle"] = form["subtitle"].strip() or (words.subtitle if form["title"] == words.title else "")
    _make(ctx, dict(form, preset=own.KEY, look=look, words=words), result.left_out if result else ())


def _claude_words(ctx: AppContext, readers: str, topic: str, shape: str) -> tuple[str, own.Result | None]:
    """The prompt and the box for the answer. (what is in the box, the words in it when they can be used)."""
    with session_scope(ctx.session_factory) as session:
        request = dj.words_request(session, readers, topic, shape)
    st.markdown("**Step 1. Copy this prompt into Claude**")
    answer = None
    if orp.is_ready(ctx):
        st.caption("Or let OpenRouter write the words with one button:")
        outcome = orp.render_run(ctx, orr.Task.WRITING, request, key="jd_own_openrouter",
                                 label="Write the words with OpenRouter")
        if outcome is not None:
            st.session_state["jd_own_from_openrouter"] = (readers, topic, shape, outcome.result.text)
        held = st.session_state.get("jd_own_from_openrouter")
        answer = held[3] if held and held[:3] == (readers, topic, shape) else None
    st.caption(COPY_HELP)
    st.code(format_prompt_for_copy(request), language=None, wrap_lines=True, height=200)
    st.markdown("**Step 2. Paste Claude's whole answer**")
    pasted = draft_text_area(ctx, "Claude's answer", key="jd_own_answer", scope=ANSWER, height=160)
    answer = pasted if pasted.strip() else answer or ""
    if not answer.strip():
        return answer, None
    try:
        with session_scope(ctx.session_factory) as session:
            result = dj.read_words(session, answer, readers, topic, shape)
    except cs.ColoringError as exc:
        st.error(theme.no_images(str(exc)))
        return answer, None
    st.success(f"The answer works: {len(result.words.questions)} questions for {theme.md(result.words.readers)}"
               + (f", {len(result.left_out)} left out." if result.left_out else ".")
               + f" Title idea: {theme.md(result.words.title)}.")
    return answer, result


def _plan_words(plan: plans.Plan) -> str:
    week = [plans.PAGE_LABELS[p].split(" (")[0].lower() for p in plan.week]
    if plan.daily and plan.days:
        week.append(f"{plan.days} × {plans.PAGE_LABELS[plan.daily].split(' (')[0].lower()}")
    each = f", each week with {cs._join(week)}" if week else ""
    return f"{theme.plural(plan.months, 'month')} of {theme.plural(plan.weeks, 'week')}{each}"


# ------------------------------------------------------------------------------------------ one journal

def render_book(ctx: AppContext, book_id: str, trims: dict[str, str]) -> None:
    from kdp_autopilot.ui import maker_pages

    info = get_kind(JOURNAL)
    with session_scope(ctx.session_factory) as session:
        book = cs.get_book(session, book_id, JOURNAL)
        design = dj.design_of(book)
        styles = [p.style for p in cs.pages_of(book)]
        total, added = cs.page_count_preview(session, book)
        rules = cp.lst.load_rules(session)
        data = dict(title=book.title, subtitle=book.subtitle or "", author=book.author, level=book.level,
                    trim=book.trim_key, paper=book.paper, back_text=book.back_text or "",
                    default_back=cs.default_back_text(book), layout=book.cover_style, ground=book.cover_palette,
                    built=book.built_at is not None, build=cs.last_build(book), state=cp.book_state_hash(book))
        try:
            cover_png = cs.cover_preview_png(load_spec(session), book)
        except Exception:  # noqa: BLE001 - a preview problem must not hide the rest of the page
            cover_png = None
    more = f" ({theme.plural(added, 'notes page')} added at the end)" if added else ""
    render_book_header(ctx, JOURNAL, book_id,
                       f"**{theme.md(design.preset.label)}** · {trims.get(data['trim'], data['trim'])} · "
                       f"the book will have **{total} pages**{more}", cover_png)
    st.caption(price_line(rules, data["paper"], total, None, data["trim"]))

    if design.words is not None:
        questions = kept_form.open_form(ctx, kf.QUESTIONS + book_id, prefix="jd_w", save_label="Save these words",
                                        saved=_word_boxes(design.words))
        where = "Change the words on the pages"
    else:
        questions = kept_form.open_form(ctx, kf.QUESTIONS + book_id, prefix="jd_q", save_label="Save my questions",
                                        saved={"own": "\n".join(design.questions)})
        where = "Add your own weekly questions"
    if questions.put_back:  # their panel is far down the page
        what = "words" if design.words is not None else "weekly questions"
        st.info(f"The {what} you typed and didn't save are back, under “{where}” below.", icon=":material/restore:")
    _details(ctx, book_id, data, trims, info)
    _pages(ctx, book_id, data, design, styles, total, questions)
    _cover(ctx, book_id, data, cover_png, design.theme.plain)
    maker_pages._files(ctx, JOURNAL, book_id, data)
    render_make_another(ctx, JOURNAL, book_id, trims)
    maker_pages._delete(ctx, JOURNAL, book_id)


def _details(ctx: AppContext, book_id: str, data: dict, trims: dict[str, str], info) -> None:
    theme.section(1, "Book details")
    keys, papers, levels = list(trims), [*PAPERS[COLOR], *PAPERS[INK]], [k for k, _ in info.levels]
    form = kept_form.open_form(
        ctx, kf.DETAILS + book_id, prefix="jd_d", save_label="Save changes",
        saved={"title": data["title"], "subtitle": data["subtitle"], "author": data["author"], "trim": data["trim"],
               "paper": data["paper"], "level": data["level"], "back": data["back_text"]},
        choices={"trim": keys, "paper": papers, "level": levels})
    with st.expander("Change the title, author, size or paper", icon=":material/edit:", expanded=form.put_back):
        form.notice()
        with st.container(border=True):  # not a Streamlit form: a form sends nothing before its button is pressed
            title = st.text_input("Title", form["title"], **form.box("title"))
            subtitle = st.text_input("Subtitle (optional)", form["subtitle"], **form.box("subtitle"))
            author = st.text_input("Author name", form["author"], **form.box("author"))
            trim = st.selectbox("Book size", keys, format_func=lambda k: trims[k], **form.pick("trim", keys))
            paper = st.selectbox("Paper", papers, format_func=lambda q: PAPER_TYPE_LABELS[q],
                                 help="Color paper prints the painted drawings. Black-and-white paper prints ink "
                                      "drawings of the same shapes and costs less.", **form.pick("paper", papers))
            level = st.radio(info.level_word, levels, format_func=lambda k: info.level_labels[k],
                             **form.pick("level", levels))
            back = st.text_area("Back cover text (leave empty to use the text below)", form["back"], max_chars=1500,
                                **form.box("back"))
            st.caption("Default: " + data["default_back"])
            if st.button("Save changes", key=form.key("save")):
                def change(session, book):
                    cs.update_details(session, book, title=title, subtitle=subtitle, author=author, level=level,
                                      trim_key=trim, paper=PaperType(paper), back_text=back)
                    form.saved(session)
                _act(ctx, book_id, change, "Saved.")
            form.status()


def _pages(ctx: AppContext, book_id: str, data: dict, design: dj.Design, styles: list[str], total: int,
           questions: kept_form.Form) -> None:
    theme.section(2, "Look and pages")
    looks = list(THEME_LABELS)
    look = st.selectbox("Look", looks, index=looks.index(design.theme.key), key=f"jd_blook_{book_id}",
                        format_func=lambda k: THEME_LABELS[k])
    if look != design.theme.key:
        _act(ctx, book_id, lambda s, b: dj.set_look(s, b, look))
    if st.button("Draw new artwork", key=f"jd_redraw_{book_id}", icon=":material/brush:",
                 help="The same look, with every drawing on the pages and the cover made again."):
        _act(ctx, book_id, lambda s, b: dj.set_cover(s, b, new_drawing=True), "Every drawing is new.")
    counts: dict[str, int] = {}
    firsts: dict[str, int] = {}
    for index, style in enumerate(styles):
        counts[style] = counts.get(style, 0) + 1
        firsts.setdefault(style, index)
    with st.expander(f"See one of each page ({len(counts)} kinds)", expanded=True):
        with st.container(key=f"kdp_grid_jd_{book_id}"):
            kinds = list(counts.items())
            for start in range(0, len(kinds), COLUMNS):
                for column, (style, number) in zip(st.columns(COLUMNS), kinds[start:start + COLUMNS]):
                    with column:
                        st.image(_page_png(ctx, book_id, data["state"], firsts[style] + db.FRONT_PAGES, 300),
                                 caption=f"{_page_label(style, design.words)} · {number}", width="stretch")
    with st.expander("Look at any page, full size"):
        page = st.number_input("Page number", 1, total, 1, key=f"jd_page_{book_id}")
        st.image(_page_png(ctx, book_id, data["state"], int(page) - 1, 640), width=480,
                 caption=f"Page {int(page)} of {total}")
    with st.expander("Change the page plan", icon=":material/view_list:"):
        _plan_form(ctx, book_id, design)
    if design.words is not None:
        _own_words(ctx, book_id, design, questions)
        return
    with st.expander("Add your own weekly questions", icon=":material/help:", expanded=questions.put_back):
        repeat = plans.weeks_before_repeat(design.preset)
        st.caption(f"Each weekly reflection asks three questions. The app's own questions for these readers start to "
                   f"repeat after {repeat} weeks. Yours come first, one a week, in the order you write them.")
        questions.notice()
        with st.container(border=True):  # not a Streamlit form: a form sends nothing before its button is pressed
            own = st.text_area("Your questions, one on each line", questions["own"], height=160,
                               **questions.box("own"))
            if st.button("Save my questions", key=questions.key("save")):
                def change(session, book):
                    dj.set_questions(session, book, own)
                    questions.saved(session)
                _act(ctx, book_id, change, "Your questions are in the journal.")
            questions.status()


def _word_boxes(words: own.Words) -> dict[str, str]:
    """The printed words as text boxes: a list has one piece on each line."""
    return {name: value if isinstance(value := getattr(words, name), str) else "\n".join(value)
            for name in own.FIELD_LABELS}


HEIGHTS = {"questions": 320, "lines": 180, "welcome": 200, "about": 130, "review": 130, "day_prompts": 150,
           "day_fields": 90, "day_options": 120, "table_columns": 140}


def _own_words(ctx: AppContext, book_id: str, design: dj.Design, form: kept_form.Form) -> None:
    """For a journal for the owner's own readers: change every printed word, or have Claude write them."""
    words = design.words
    who = f"{words.readers}, about {words.topic}"
    if words.source == own.APP:
        st.info("This journal has the app's general questions. For questions that fit only these readers, open “Have Claude "
                "write the words” below.", icon=":material/lightbulb:")
    with st.expander("Change the words on the pages", icon=":material/edit_note:", expanded=form.put_back):
        st.caption(f"Written for {theme.md(who)}. Put each question, line or prompt on a line of its own. "
                   f"Questions start to repeat after {plans.weeks_before_repeat(design.preset)} weeks.")
        form.notice()
        with st.container(border=True):  # not a Streamlit form: a form sends nothing before its button is pressed
            values = {}
            for name, label in own.FIELD_LABELS.items():
                if name in HEIGHTS:
                    values[name] = st.text_area(label, form[name], height=HEIGHTS[name], **form.box(name))
                else:
                    values[name] = st.text_input(label, form[name], **form.box(name))
            if words.note:
                st.caption("The app adds this note to the welcome page: " + theme.md(words.note))
            if st.button("Save these words", key=form.key("save")):
                def change(session, book):
                    dj.edit_words(session, book, values)
                    form.saved(session)
                _act(ctx, book_id, change, "The new words are in the journal.")
            form.status()
    with st.expander("Have Claude write the words", icon=":material/smart_toy:"):
        st.caption("Replaces every word on the pages. The title, the look, the cover and a page plan you changed stay as "
                   "they are.")
        with session_scope(ctx.session_factory) as session:
            request = dj.words_request(session, words.readers, words.topic, words.shape, design.preset.title)
        st.caption(COPY_HELP)
        st.code(format_prompt_for_copy(request), language=None, wrap_lines=True, height=200)
        scope, key = kf.ANSWER + book_id, f"jd_answer_{book_id}"
        answer = draft_text_area(ctx, "Claude's answer", key=key, scope=scope, height=160)
        if st.button("Use these words", key=f"jd_use_{book_id}"):
            left: list[str] = []

            def replace_words(session, book):
                result = dj.read_words(session, answer, words.readers, words.topic, words.shape)
                left.extend(result.left_out)
                dj.set_words(session, book, result.words)
                _left_out_note(tuple(left))
            try:
                with session_scope(ctx.session_factory) as session:
                    replace_words(session, cs.get_book(session, book_id, JOURNAL))
            except cs.ColoringError as exc:
                st.error(theme.no_images(str(exc)))
                return
            forget(ctx, key, scope)
            _say("Claude's words are in the journal. Look through the pages.")


def _plan_form(ctx: AppContext, book_id: str, design: dj.Design) -> None:
    plan = design.plan
    mine = {s: _page_label(s, design.words) for s in ("own_day", "own_table")} if design.words is not None else {}
    names = {**plans.PAGE_LABELS, **mine}

    def offered(pages, now) -> list[str]:  # the two pages with own words only where the journal has such words
        return [p for p in pages if design.words is not None or p not in ("own_day", "own_table") or p in now]
    with st.form(f"jd_plan_{book_id}"):
        months = st.number_input("Months in the journal", 1, plans.MAX_MONTHS, plan.months)
        weeks = st.number_input("Weeks in each month", 1, plans.MAX_WEEKS, plan.weeks)
        picked = {}
        for slot, label in plans.SLOTS:
            picked[slot] = st.multiselect(label, offered(plans.SLOT_PAGES[slot], getattr(plan, slot)),
                                          default=list(getattr(plan, slot)),
                                          format_func=lambda k: names[k], key=f"jd_slot_{slot}_{book_id}")
        days = st.number_input("Daily pages in each week (0 for none)", 0, plans.MAX_DAYS, plan.days)
        now = plan.daily or design.preset.plan.daily or plans.DAILY[0]
        dailies = offered(plans.DAILY, (now,))
        daily = st.selectbox("Which daily page", dailies, format_func=lambda k: names[k], index=dailies.index(now))
        notes = st.number_input("Notes pages at the back", 0, plans.MAX_NOTES, plan.notes)
        style = st.radio("Notes pages are", plans.NOTES, format_func=lambda k: names[k].split(", ")[-1],
                         index=plans.NOTES.index(plan.notes_style), horizontal=True)
        st.caption("Pages come in the order you pick them. “My own numbers” is an empty table for anything a reader "
                   "wants to measure. No ready-made journal includes it: think twice before you add it to a "
                   "journal for new mothers.")
        save = st.form_submit_button("Save the page plan", type="primary")
    if save:
        new = {"months": months, "weeks": weeks, "days": days, "daily": daily, "notes": notes, "notes_style": style,
               **picked}
        _act(ctx, book_id, lambda s, b: dj.set_plan(s, b, new), "The page plan is saved.")
    if plan != design.preset.plan and st.button("Go back to the ready-made plan", key=f"jd_plan_reset_{book_id}"):
        for slot, _ in plans.SLOTS:
            st.session_state.pop(f"jd_slot_{slot}_{book_id}", None)
        _act(ctx, book_id, lambda s, b: dj.set_plan(s, b, design.preset.plan), "The ready-made plan is back.")


def _cover(ctx: AppContext, book_id: str, data: dict, cover_png: bytes | None, plain: bool) -> None:
    theme.section(3, "Cover")
    left, right = st.columns([1, 1])
    with left:
        if cover_png:
            st.image(cover_png, caption="Front cover", width=320)
        else:
            st.info("The cover preview could not be drawn.")
    with right:
        st.caption("The cover has the same drawings and colors as the pages.")
        layouts, grounds = list(dc.LAYOUTS), list(dc.GROUNDS)
        names = dc.PLAIN_LAYOUTS if plain else dc.LAYOUTS
        layout = st.selectbox("Cover layout", layouts, index=layouts.index(data["layout"]),
                              format_func=lambda k: names[k], key=f"jd_layout_{book_id}")
        ground = st.radio("Background", grounds, index=grounds.index(data["ground"]), horizontal=True,
                          format_func=lambda k: dc.GROUNDS[k], key=f"jd_ground_{book_id}")
        if (layout, ground) != (data["layout"], data["ground"]):
            _act(ctx, book_id, lambda s, b: dj.set_cover(s, b, layout=layout, ground=ground))
