"""Designed journals on the Journal and planner page: start one from a ready-made journal, change its look, page
plan, questions and cover, look through every page and make the print files.

UI only. Changes go through ``kdp_autopilot.services.designed_journals`` and ``services.coloring``.
"""

from __future__ import annotations

import io

import streamlit as st

from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import PAPER_TYPE_LABELS, PaperType
from kdp_autopilot.makers.designed import book as db
from kdp_autopilot.makers.designed import cover as dc
from kdp_autopilot.makers.designed import plans
from kdp_autopilot.makers.designed.themes import THEME_LABELS, get_theme
from kdp_autopilot.makers.journal_book import SPACING_IN
from kdp_autopilot.makers.kinds import JOURNAL, get_kind
from kdp_autopilot.makers.layout import BookText
from kdp_autopilot.production.cover import CoverDesign
from kdp_autopilot.production.kdp_specs import DEFAULT_SPEC
from kdp_autopilot.services import coloring as cs
from kdp_autopilot.services import coloring_publishing as cp
from kdp_autopilot.services import designed_journals as dj
from kdp_autopilot.services import kept_forms as kf
from kdp_autopilot.services.bootstrap import AppContext
from kdp_autopilot.services.production import load_spec
from kdp_autopilot.ui import kept_form, theme
from kdp_autopilot.ui.book_header import render_book_header
from kdp_autopilot.ui.coloring_kdp_pages import price_line
from kdp_autopilot.ui.series import render_make_another

PRESET_NEXT = "jd_preset_next"  # another page can open this one on a ready-made journal
COLOR, INK = "color", "ink"
PRINTING = {COLOR: "Color pages, painted flowers", INK: "Black-and-white pages, ink drawings (cheaper to print)"}
PAPERS = {COLOR: (PaperType.STANDARD_COLOR_WHITE, PaperType.PREMIUM_COLOR_WHITE),
          INK: (PaperType.BW_WHITE, PaperType.BW_CREAM)}
COLUMNS = 4


@st.cache_data(max_entries=120, show_spinner=False)
def _sample(preset_key: str, look: str, grey: bool, what: str) -> bytes:
    """A small picture of a ready-made journal's cover, or of its first page of one kind."""
    preset = plans.get_preset(preset_key)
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
    info = get_kind(JOURNAL)
    if (wanted := st.session_state.pop(PRESET_NEXT, None)) in plans.PRESETS:
        st.session_state["jd_preset"] = wanted
    preset_key = st.selectbox("Who is the journal for?", list(plans.PRESETS), key="jd_preset",
                              format_func=lambda k: plans.PRESETS[k].label)
    preset = plans.PRESETS[preset_key]
    st.markdown(f"**{preset.buyers}.** {preset.why}")
    looks = list(THEME_LABELS)
    look = st.selectbox("Look", looks, index=looks.index(preset.theme), key=f"jd_look_{preset_key}",
                        format_func=lambda k: THEME_LABELS[k])
    ink = st.radio("Printing", list(PRINTING), key="jd_ink", format_func=lambda k: PRINTING[k])
    shown = ["cover", *[s for s in ("weekly_reflection", preset.plan.daily, "month_review") if s]]
    with st.container(key="kdp_grid_jd_samples"):  # two per row on a phone (theme.CSS)
        for column, what in zip(st.columns(COLUMNS), shown):
            with column:
                st.image(_sample(preset_key, look, ink == INK, what), width="stretch",
                         caption="Cover" if what == "cover" else plans.PAGE_LABELS[what].split(" (")[0])
    st.caption(f"{plans.page_count(preset.plan)} pages to start with: {_plan_words(preset.plan)}. You can change every "
               "part of it after you make it.")
    with st.form(f"jd_new_{preset_key}"):
        title = st.text_input("Journal title", preset.title, max_chars=200,
                              help="Search Amazon for the title before you publish, and change it if a book like "
                                   "yours already has it.")
        subtitle = st.text_input("Journal subtitle (optional)", preset.subtitle, max_chars=250)
        author = st.text_input("Author name on the cover")
        trim = st.selectbox("Journal size", list(trims), format_func=lambda k: trims[k])
        paper = st.selectbox("Paper for the pages", PAPERS[ink], format_func=lambda q: PAPER_TYPE_LABELS[q],
                             key=f"jd_paper_{preset_key}_{ink}")
        levels = [k for k, _ in info.levels]
        level = st.radio("Space between the lines", levels, index=levels.index(info.default_level),
                         format_func=lambda k: info.level_labels[k])
        go = st.form_submit_button("Make this journal", type="primary", icon=":material/local_florist:")
    if not go:
        return
    try:
        with session_scope(ctx.session_factory) as session:
            book = dj.create(session, preset=preset_key, look=look, title=title, subtitle=subtitle, author=author,
                             trim_key=trim, paper=PaperType(paper), level=level)
            book_id, count = book.id, len(cs.pages_of(book))
    except cs.ColoringError as exc:
        st.error(str(exc))
        return
    st.session_state["jr_select_next"] = book_id
    _say(f"Your {count}-page journal is ready to look at below.")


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
                       f"**{plans.PRESET_LABELS[design.preset.key]}** · {trims.get(data['trim'], data['trim'])} · "
                       f"the book will have **{total} pages**{more}", cover_png)
    st.caption(price_line(rules, data["paper"], total, None, data["trim"]))

    questions = kept_form.open_form(ctx, kf.QUESTIONS + book_id, prefix="jd_q", save_label="Save my questions",
                                    saved={"own": "\n".join(design.questions)})
    if questions.put_back:  # their panel is far down the page
        st.info("The weekly questions you typed and didn't save are back, under “Add your own weekly questions” "
                "below.", icon=":material/restore:")
    _details(ctx, book_id, data, trims, info)
    _pages(ctx, book_id, data, design, styles, total, questions)
    _cover(ctx, book_id, data, cover_png)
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
                                 help="Color paper prints the painted flowers. Black-and-white paper prints ink "
                                      "drawings of the same flowers and costs less.", **form.pick("paper", papers))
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
    if st.button("Draw new flowers", key=f"jd_redraw_{book_id}", icon=":material/local_florist:",
                 help="The same look, with every plant on the pages and the cover drawn again."):
        _act(ctx, book_id, lambda s, b: dj.set_cover(s, b, new_drawing=True), "Every flower is new.")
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
                                 caption=f"{plans.PAGE_LABELS[style].split(' (')[0]} · {number}", width="stretch")
    with st.expander("Look at any page, full size"):
        page = st.number_input("Page number", 1, total, 1, key=f"jd_page_{book_id}")
        st.image(_page_png(ctx, book_id, data["state"], int(page) - 1, 640), width=480,
                 caption=f"Page {int(page)} of {total}")
    with st.expander("Change the page plan", icon=":material/view_list:"):
        _plan_form(ctx, book_id, design)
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


def _plan_form(ctx: AppContext, book_id: str, design: dj.Design) -> None:
    plan = design.plan
    names = plans.PAGE_LABELS
    with st.form(f"jd_plan_{book_id}"):
        months = st.number_input("Months in the journal", 1, plans.MAX_MONTHS, plan.months)
        weeks = st.number_input("Weeks in each month", 1, plans.MAX_WEEKS, plan.weeks)
        picked = {}
        for slot, label in plans.SLOTS:
            picked[slot] = st.multiselect(label, plans.SLOT_PAGES[slot], default=list(getattr(plan, slot)),
                                          format_func=lambda k: names[k], key=f"jd_slot_{slot}_{book_id}")
        days = st.number_input("Daily pages in each week (0 for none)", 0, plans.MAX_DAYS, plan.days)
        daily = st.selectbox("Which daily page", plans.DAILY, format_func=lambda k: names[k],
                             index=plans.DAILY.index(plan.daily or design.preset.plan.daily or plans.DAILY[0]))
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


def _cover(ctx: AppContext, book_id: str, data: dict, cover_png: bytes | None) -> None:
    theme.section(3, "Cover")
    left, right = st.columns([1, 1])
    with left:
        if cover_png:
            st.image(cover_png, caption="Front cover", width=320)
        else:
            st.info("The cover preview could not be drawn.")
    with right:
        st.caption("The cover has the same flowers and colors as the pages.")
        layouts, grounds = list(dc.LAYOUTS), list(dc.GROUNDS)
        layout = st.selectbox("Cover layout", layouts, index=layouts.index(data["layout"]),
                              format_func=lambda k: dc.LAYOUTS[k], key=f"jd_layout_{book_id}")
        ground = st.radio("Background", grounds, index=grounds.index(data["ground"]), horizontal=True,
                          format_func=lambda k: dc.GROUNDS[k], key=f"jd_ground_{book_id}")
        if (layout, ground) != (data["layout"], data["ground"]):
            _act(ctx, book_id, lambda s, b: dj.set_cover(s, b, layout=layout, ground=ground))
