"""Streamlit application shell: page config, start-up and navigation."""

from __future__ import annotations

from functools import partial

import streamlit as st

from kdp_autopilot import APP_NAME
from kdp_autopilot.backup import heartbeat
from kdp_autopilot.cloud_sync import CloudSyncError
from kdp_autopilot.config import ConfigError
from kdp_autopilot.db.migrations import MigrationError
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.services import ui_prefs
from kdp_autopilot.services.bootstrap import AppContext, bootstrap
from kdp_autopilot.ui import (ad_automation_page, analytics_pages, appearance, help_page, coloring_page,
                              create_book_page, dashboard_pages, device_cookie, factory_pages, kdp_pages,
                              keyword_page, library_page, login, maker_pages, pages, pricing_page,
                              production_pages, quality_pages, research_flow_page,
                              research_pages,
                              theme, tracing_page, why_book_page)
from kdp_autopilot.ui.navigation import SHORT_MENU, Section, all_sections, menu


@st.cache_resource(show_spinner="Starting KDP Autopilot AI…")
def _get_context() -> AppContext:
    return bootstrap()


def _page_for(section: Section, ctx: AppContext) -> st.Page:
    renderers = {
        "create-book": create_book_page.render_create_book,
        "coloring-book": coloring_page.render_coloring_book,
        "puzzle-book": maker_pages.render_puzzle_book,
        "journal-maker": maker_pages.render_journal_maker,
        "tracing-book": tracing_page.render_tracing_book,
        "why-book": why_book_page.render_why_book,
        "dashboard": pages.render_dashboard,
        "my-books": library_page.render_my_books,
        "settings": pages.render_settings,
        "help": help_page.render_help,
        "research-a-niche": research_flow_page.render_research_flow,
        "market-scanner": research_pages.render_market_scanner,
        "research-dashboard": dashboard_pages.render_research_dashboard,
        "opportunities": research_pages.render_opportunities,
        "keyword-intelligence": keyword_page.render_keyword_intelligence,
        "research-library": research_pages.render_research_library,
        "book-factory": factory_pages.render_book_factory,
        "manuscript-editor": factory_pages.render_manuscript_editor,
        "cover-studio": production_pages.render_cover_studio,
        "originality-guard": quality_pages.render_originality_guard,
        "quality-control": quality_pages.render_quality_control,
        "kdp-listing-builder": kdp_pages.render_listing_builder,
        "pricing-tools": pricing_page.render_pricing_tools,
        "publishing-manager": kdp_pages.render_publishing_manager,
        "sales-analytics": analytics_pages.render_sales_analytics,
        "ad-automation": ad_automation_page.render_ad_automation,
        "system-health": pages.render_health,
    }
    renderer = renderers.get(section.key)
    if section.built and renderer is None:
        raise RuntimeError(f"Section {section.key} is marked built but has no renderer")
    target = partial(renderer, ctx) if renderer else partial(pages.render_planned, section)
    return st.Page(
        target,
        title=section.title,
        icon=section.icon,
        url_path=section.key,
        default=section.key == "dashboard",
    )


def run() -> None:
    # "auto" collapses the sidebar into a menu button on phones.
    st.set_page_config(page_title=APP_NAME, page_icon=str(theme.ICON), layout="wide",
                       initial_sidebar_state="auto")
    try:
        ctx = _get_context()
    except (ConfigError, MigrationError, CloudSyncError) as exc:
        theme.apply()
        st.error(f"KDP Autopilot AI could not start: {exc}")
        if isinstance(exc, CloudSyncError):
            st.caption("Your saved online copy was not changed. Reload this page to try again.")
        st.stop()
    theme.apply(appearance.saved(ctx))
    heartbeat(ctx.settings)  # lets the restore command see that the app is in use

    if ctx.settings.require_login:
        login.restore_from_cookie(ctx)  # "keep me signed in on this device"
    device_cookie.apply_pending()  # writes or deletes that cookie after a sign-in or sign-out
    if ctx.settings.require_login and not login.signed_in(ctx):
        # Nothing but the sign-in page is built until the owner signs in, whatever address was opened.
        login.render_gate(ctx)
        return
    theme.brand()
    appearance.sync(ctx)
    with st.sidebar:
        appearance.switch(ctx, key="theme_switch_sidebar")
    login.sidebar_account(ctx)

    built = {s.key: _page_for(s, ctx) for s in all_sections()}
    st.session_state["_nav_pages"] = built  # lets a page link to another page of the menu
    navigation = {group: [built[s.key] for s in sections] for group, sections in menu().items()}
    with session_scope(ctx.session_factory) as session:
        full = ui_prefs.full_menu(session)
    # The short menu shows the first SHORT_MENU pages, then Streamlit's "View more" button.
    st.navigation(navigation, expanded=True if full else SHORT_MENU).run()
