"""Streamlit application shell: page config, start-up and navigation."""

from __future__ import annotations

from functools import partial

import streamlit as st

from kdp_autopilot import APP_NAME
from kdp_autopilot.config import ConfigError
from kdp_autopilot.db.migrations import MigrationError
from kdp_autopilot.services.bootstrap import AppContext, bootstrap
from kdp_autopilot.ui import analytics_pages, factory_pages, kdp_pages, pages, production_pages, quality_pages, research_pages
from kdp_autopilot.ui.navigation import HEALTH_SECTION, SECTIONS, Section


@st.cache_resource(show_spinner="Starting KDP Autopilot AI…")
def _get_context() -> AppContext:
    return bootstrap()


def _page_for(section: Section, ctx: AppContext) -> st.Page:
    renderers = {
        "dashboard": pages.render_dashboard,
        "settings": pages.render_settings,
        "market-scanner": research_pages.render_market_scanner,
        "opportunities": research_pages.render_opportunities,
        "research-library": research_pages.render_research_library,
        "book-factory": factory_pages.render_book_factory,
        "manuscript-editor": factory_pages.render_manuscript_editor,
        "cover-studio": production_pages.render_cover_studio,
        "originality-guard": quality_pages.render_originality_guard,
        "quality-control": quality_pages.render_quality_control,
        "kdp-listing-builder": kdp_pages.render_listing_builder,
        "publishing-manager": kdp_pages.render_publishing_manager,
        "sales-analytics": analytics_pages.render_sales_analytics,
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
    st.set_page_config(page_title=APP_NAME, page_icon=":material/menu_book:", layout="wide")
    try:
        ctx = _get_context()
    except (ConfigError, MigrationError) as exc:
        st.error(f"KDP Autopilot AI could not start: {exc}")
        st.stop()

    navigation = {
        "Workspace": [_page_for(s, ctx) for s in SECTIONS if s.key != "settings"],
        "System": [_page_for(s, ctx) for s in SECTIONS if s.key == "settings"] + [_page_for(HEALTH_SECTION, ctx)],
    }
    st.navigation(navigation).run()
