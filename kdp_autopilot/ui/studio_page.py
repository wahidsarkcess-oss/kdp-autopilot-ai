"""Home: the Creator Studio dashboard (v0.18). Every number comes from the app's own records (services/studio.py);
anything not there yet says so. Every button opens a real page of the app."""

from __future__ import annotations

import base64
from datetime import datetime

import streamlit as st

from kdp_autopilot import APP_NAME, __version__
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.services import home
from kdp_autopilot.services import studio as sd
from kdp_autopilot.services.bootstrap import AppContext
from kdp_autopilot.services.health import run_health_checks
from kdp_autopilot.services.stats import dashboard_stats
from kdp_autopilot.ui import appearance, theme
from kdp_autopilot.ui.pages import _ago, _health_summary, _open_page, _sales_and_activity, _start_cards

TAGLINE = "Create • Publish • Grow"
HERO_ART = theme.ASSETS / "hero.svg"
DOTS = {sd.OK: ("ok", "&#10003;"), sd.WARN: ("warn", "!"), sd.BAD: ("bad", "&#10005;"), sd.TODO: ("todo", "&#8226;")}
STATUS_LED = {sd.ACTIVE: "on", sd.NOT_SET_UP: "wait", sd.UNAVAILABLE: "off", sd.OFF: "off"}


def _greeting() -> str:
    hour = datetime.now().hour
    return "Good morning" if hour < 12 else "Good afternoon" if hour < 18 else "Good evening"


def render_studio(ctx: AppContext) -> None:
    st.title("Home")
    root = ctx.settings.resolved_data_dir
    with session_scope(ctx.session_factory) as session:
        view = home.overview(session, root)
        kpis = sd.kpis(session, view)
        ai = sd.ai_status(session, ctx.settings)
    _top_bar(ctx, view, ai)
    _hero()
    _kpis(kpis)
    left, right = st.columns([1.35, 1], gap="medium")
    with left:
        _continue(ctx, view)
    with right:
        _readiness(ctx)
    left, right = st.columns([1.35, 1], gap="medium")
    with left:
        _spotlight(ctx)
    with right:
        _assistant(ai)
    _quick_tools()
    st.subheader("Start a new book")
    _start_cards()
    _sales_and_activity(ctx)
    _status(ctx)


# --- A. top bar --------------------------------------------------------------------------------------------------

def _top_bar(ctx: AppContext, view: home.Overview, ai: sd.AiStatus) -> None:
    with st.container(key="studiocard_topbar"):
        hello, tools = st.columns([2.2, 4.3], vertical_alignment="center")
        search, alerts, status, look = tools.columns([1, 1, 1, 1.3], vertical_alignment="center")
        hello.html(f'<div class="kdp-topbar-hello">{theme.esc(_greeting())}</div>'
                   f'<div class="kdp-topbar-sub">Welcome back · {theme.esc(datetime.now().strftime("%a %d %b %Y"))}</div>')
        with search.popover("Search", icon=":material/search:", width="stretch"):
            query = st.text_input("Find a book", key="studio_q", placeholder="A word from the title")
            found = sd.search(view, query)
            if query and not found:
                st.caption("No book has that in its title.")
            for i, card in enumerate(found):
                st.markdown(f"**{theme.md(card.title)}** · {theme.md(card.stage)}")
                _open_page(card.page_key, "Open", key=f"studio_q_go_{i}", select=(card.kind, card.book_id))
            if not query:
                st.caption("Search your books by title. My books lists them all.")
        notes = sd.notifications(view)
        label = f"Alerts ({len(notes)})" if notes else "Alerts"
        with alerts.popover(label, icon=":material/notifications:", width="stretch"):
            if not notes:
                st.caption("Nothing needs your attention: the tracker found no problem on any book.")
            for i, (title, problem, page) in enumerate(notes):
                st.markdown(f"**{theme.md(title)}**: {theme.no_images(problem)}")
                _open_page(page, "Fix it", key=f"studio_alert_{i}")
        with status.popover(f"AI: {ai.active} on", icon=":material/smart_toy:", width="stretch"):
            for service in ai.services:
                _ai_line(service)
        with look:
            appearance.switch(ctx, key="theme_switch_home")


# --- B. hero -----------------------------------------------------------------------------------------------------

def _hero() -> None:
    art = base64.b64encode(HERO_ART.read_bytes()).decode("ascii")
    st.html('<div class="kdp-hero"><div class="kdp-hero-text"><div class="kdp-eyebrow">Creator Studio</div>'
            '<h2>Your KDP Success Journey <span class="hl">Starts Here</span></h2>'
            "<p>Research, create, and publish amazing books with smart AI tools.</p>"
            f'<div class="kdp-tagline">{theme.esc(TAGLINE)}</div></div>'
            f'<div class="kdp-hero-art"><img src="data:image/svg+xml;base64,{art}" alt=""></div></div>')
    a, b, _ = st.columns([1, 1, 1.6])
    with a:
        _open_page("create-book", "CREATE A BOOK", key="studio_hero_create", icon=":material/add:", primary=True)
    with b:
        _open_page("opportunities", "EXPLORE OPPORTUNITIES", key="studio_hero_explore", icon=":material/insights:")


# --- C. performance cards ----------------------------------------------------------------------------------------

def _kpis(k: sd.Kpis) -> None:
    if k.quality_percent is None:
        quality, quality_note = "Not checked yet", "Run the quality checks on a book's approved text."
    else:
        quality = f"{k.quality_percent:.0f}%"
        quality_note = (f"Checks passed in the latest quality report of {k.quality_books} book(s) "
                        f"({k.quality_checks} checks).")
    research_note = (f"{k.niches_worth_pursuing} worth pursuing, from your own research." if k.niches_scored else
                     "No niche scored yet. Research one to see if a book can sell.")
    cards = (
        (":material/edit_note: Books in progress", str(k.in_progress),
         "Being planned, written or made." if k.books else "No books yet.", "my-books", "My books"),
        (":material/rocket_launch: Ready to publish", str(k.ready),
         "Files made, waiting for checks, the listing or your approval.", "publishing-manager",
         "Publishing"),
        (":material/insights: Research opportunities", str(k.niches_scored), research_note, "opportunities",
         "Opportunities"),
        (":material/verified: Quality score", quality, quality_note, "quality-control", "Quality Control"),
    )
    with st.container(key="kpirow_studio"):
        for i, (col, (label, value, note, page, action)) in enumerate(zip(st.columns(4), cards, strict=True)):
            with col, st.container(border=True, key=f"studiocard_kpi_{i}"):
                if value.isdigit() or value.endswith("%"):
                    st.metric(label, value)
                else:  # a word, not a number: a smaller face so it reads whole
                    with st.container(key=f"kpina_{i}"):
                        st.metric(label, value)
                st.caption(note)
                _open_page(page, action, key=f"studio_kpi_go_{i}")


# --- D. continue your work ---------------------------------------------------------------------------------------

def _continue(ctx: AppContext, view: home.Overview) -> None:
    with st.container(border=True, key="studiocard_continue"):
        st.html('<div class="kdp-panel-title">Continue your work</div>')
        cards = sd.active_books(view)
        if not cards:
            st.markdown("**No books yet.** Start one with Create a book: a written book takes an evening or two "
                        "with Claude, and a coloring book, puzzle book or journal takes a few minutes.")
            return
        root = ctx.settings.resolved_data_dir
        with session_scope(ctx.session_factory) as session:
            thumbs = {c.book_id: sd.cover_thumbnail(session, root, c) for c in cards}
        for i, card in enumerate(cards):
            thumb = thumbs[card.book_id]
            picture = (f'<div class="kdp-thumb"><img src="{thumb}" alt=""></div>' if thumb else
                       f'<div class="kdp-thumb">{theme.esc(sd.initials(card.title))}</div>')
            percent = round(min(max(card.progress, 0.0), 1.0) * 100)
            when = f" · updated {theme.esc(_ago(card.updated_at))}" if card.updated_at else ""
            text, action = st.columns([3, 1.1], vertical_alignment="center")
            text.html(f'<div class="kdp-row">{picture}<div class="grow">'
                      f'<div class="kdp-book-title">{theme.esc(card.title)}</div>'
                      f'<div style="margin:0.25rem 0">{theme.pill(card.stage, "wait" if card.problems else "")}</div>'
                      f'<div class="kdp-muted">{percent}% done{when}</div>'
                      f'<div class="kdp-bar"><span style="width:{percent}%"></span></div></div></div>')
            with action:
                _open_page(card.page_key, "Continue", key=f"home_go_{i}", primary=i == 0,
                           select=(card.kind, card.book_id))
            st.markdown(f"**Next:** {theme.no_images(card.next_step)}")
            for problem in card.problems[:2]:
                st.warning(theme.no_images(problem), icon=":material/error:")
        if len(view.books) > len(cards):
            st.caption(f"{len(view.books) - len(cards)} more book(s) in My books.")
        _open_page("my-books", "All my books: open, download or delete", key="home_my_books",
                   icon=":material/folder_open:")


# --- E. publishing readiness -------------------------------------------------------------------------------------

def _readiness(ctx: AppContext) -> None:
    with st.container(border=True, key="studiocard_ready"):
        st.html('<div class="kdp-panel-title">Publishing readiness</div>')
        with session_scope(ctx.session_factory) as session:
            books = sd.written_books(session)
        if not books:
            st.caption("When you write a book, its publishing checks show here: manuscript, claims, originality, "
                       "quality, files, listing and your approval.")
            return
        names = dict(books)
        chosen = st.selectbox("Book", list(names), format_func=names.get, key="studio_ready_book",
                              label_visibility="collapsed") if len(books) > 1 else books[0][0]
        with session_scope(ctx.session_factory) as session:
            checks = sd.readiness(session, ctx.settings.resolved_data_dir, chosen)
        rows = []
        for check in checks:
            cls, mark = DOTS[check.status]
            rows.append(f'<div class="kdp-check"><span class="dot {cls}">{mark}</span><div>'
                        f'<div class="name">{theme.esc(check.name)}</div>'
                        f'<div class="why">{theme.esc(check.detail)}</div></div></div>')
        st.html("".join(rows))
        done = sum(1 for c in checks if c.status == sd.OK)
        st.caption(f"{done} of {len(checks)} done. Green: done · amber: started · red: a problem to fix · grey: "
                   "not started. Nothing is published without your approval.")
        nxt = next((c for c in checks if c.status != sd.OK), None)
        if nxt is not None:
            _open_page(nxt.page_key, f"Next: {nxt.name}", key="studio_ready_go", select=("text", chosen))


# --- F. research spotlight ---------------------------------------------------------------------------------------

def _spotlight(ctx: AppContext) -> None:
    with st.container(border=True, key="studiocard_research"):
        st.html('<div class="kdp-panel-title">Research spotlight</div>')
        with session_scope(ctx.session_factory) as session:
            niches = sd.spotlight(session)
        if not niches:
            st.caption("No niches researched yet. Paste an Amazon best-seller list to size up a niche before you "
                       "make a book; Research a niche walks you through it in 8 steps.")
            _open_page("research-a-niche", "Research a niche", key="home_research")
            return
        for n in niches:
            score = "not scored (too little data)" if n.score is None else f"{n.score:.0f}/100"
            demand = "not evaluated" if n.demand is None else f"{n.demand:.0f}/100"
            competition = "not evaluated" if n.competition is None else f"{n.competition:.0f}/100"
            st.markdown(f"**{theme.md(n.name)}** · {theme.md(n.recommendation)}")
            st.caption(f"Score {score} · demand {demand} · competition opportunity {competition} · "
                       f"{n.confidence.lower()} confidence · {n.competitors} competitor book(s) recorded")
        st.caption("From your own research only; the app never reads Amazon for you.")
        a, b = st.columns(2)
        with a:
            _open_page("opportunities", "Explore niches", key="home_research", icon=":material/insights:")
        with b:
            _open_page("research-a-niche", "Research a niche", key="home_research_flow", icon=":material/route:")


# --- H. AI assistant ---------------------------------------------------------------------------------------------

def _ai_line(service: sd.AiService) -> None:
    led = STATUS_LED[service.status]
    st.html(f'<div class="kdp-status"><span class="led {led}"></span>{theme.esc(service.name)}: '
            f'{theme.esc(service.status)}</div><div class="kdp-muted" style="margin:0.1rem 0 0.5rem 1rem">'
            f'{theme.esc(service.detail)}</div>')


def _assistant(ai: sd.AiStatus) -> None:
    with st.container(border=True, key="studiocard_ai"):
        st.html('<div class="kdp-panel-title">AI assistant</div>')
        for service in ai.services:
            _ai_line(service)
        st.caption("What it helps with: " + "; ".join(sd.CAPABILITIES).lower() + ". There is no chat in the app: "
                   "each step gives you a prompt for Claude, so you see and keep every answer.")
        _open_page("create-book", "Write with Claude", key="studio_ai_go", icon=":material/smart_toy:",
                   primary=True)


# --- G. quick tools ----------------------------------------------------------------------------------------------

TOOLS = (("book-factory", ":material/factory:", "Book Factory", "Concepts, outlines and chapters, step by step."),
         ("manuscript-editor", ":material/edit_note:", "Manuscript Editor", "Edit chapters with full history."),
         ("cover-studio", ":material/palette:", "Cover Studio", "Interior PDF, covers, EPUB and Word file."),
         ("originality-guard", ":material/policy:", "Originality Guard", "Similarity and copyright-risk checks."))


def _quick_tools() -> None:
    st.subheader("Quick tools")
    for col, (page, icon, title, text) in zip(st.columns(4), TOOLS, strict=True):
        with col, st.container(border=True, key=f"studiocard_tool_{page}"):
            st.markdown(f"##### {icon} {title}")
            st.caption(text)
            _open_page(page, "Open", key=f"studio_tool_go_{page}")


# --- system status and footer ------------------------------------------------------------------------------------

def _status(ctx: AppContext) -> None:
    report = run_health_checks(ctx.settings, ctx.engine)
    with session_scope(ctx.session_factory) as session:
        stats = dashboard_stats(session)
    with st.expander("System status and spending", icon=":material/verified_user:"):
        _health_summary(report)
        st.caption(f"External AI spend so far: ${stats.external_ai_spend_usd:.2f} (paid AI is off unless you turn "
                   f"it on). {stats.niches} niches and {stats.competitors} competitors researched. Full details "
                   "are on the System Health page.")
    st.caption("Nothing is ever published automatically. Every book needs your approval, and you submit it "
               "yourself on the official KDP website.")
    theme.footer(f"{APP_NAME} v{__version__}", f"Listings for {ctx.settings.marketplace} (research picks a store "
                 "per niche)", "Online, saved to your private GitHub repository" if ctx.settings.cloud_mode
                 else "Runs on your own computer")
