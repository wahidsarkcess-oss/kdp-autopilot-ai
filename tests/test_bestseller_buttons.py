"""The buttons that open Amazon's Best Sellers pages: plain links for the owner's browser, never opened by the app."""

from __future__ import annotations

import socket
from urllib.parse import urlsplit

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from kdp_autopilot.config import Settings, reset_settings_cache
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.research.amazon_urls import ALL_BOOKS, bestseller_pages, clean_page_url
from kdp_autopilot.research.marketplaces import MARKETPLACES
from kdp_autopilot.services import research
from kdp_autopilot.services.bootstrap import bootstrap

SCANNER = """
from kdp_autopilot.services.bootstrap import bootstrap
from kdp_autopilot.ui import research_pages
research_pages.render_market_scanner(bootstrap())
"""
GUIDED = """
from kdp_autopilot.services import research_flow as flow
from kdp_autopilot.services.bootstrap import bootstrap
from kdp_autopilot.ui import research_flow_page
research_flow_page._step_import(bootstrap(), {niche_id}, flow.FlowState({niche_id}))
"""
STORE = "Amazon store the list is from"


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("KDP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("KDP_ENVIRONMENT", "test")
    monkeypatch.chdir(tmp_path)
    reset_settings_cache()
    st.cache_resource.clear()
    ctx = bootstrap(Settings(environment="test", data_dir=tmp_path / "data"))
    yield ctx
    ctx.engine.dispose()


def links(at: AppTest) -> dict[str, str]:
    return {b.proto.label: b.proto.url for b in at.get("link_button")}


def expected(store: str) -> dict[str, str]:
    return {p.label: p.url for p in bestseller_pages(store)}


@pytest.mark.parametrize("store", MARKETPLACES)
def test_every_link_is_a_clean_https_page_on_that_stores_own_domain(store):
    pages = bestseller_pages(store)
    for page in pages:
        parts = urlsplit(page.url)
        assert parts.scheme == "https" and parts.netloc == f"www.{store}", page
        assert not parts.query and not parts.fragment and "tag=" not in page.url and "/ref=" not in page.url, page
        assert "/zgbs/books" in parts.path or parts.path.startswith("/gp/bestsellers/books"), page
        assert clean_page_url(page.url, store) == page.url  # the optional page link accepts it as it is
    assert pages[-1].label == ALL_BOOKS
    assert len({p.label for p in pages}) == len({p.url for p in pages}) == len(pages)


def test_the_kinds_of_book_the_app_makes_have_a_button():
    us = expected("amazon.com")
    assert {"Nursing", "Journals", "Puzzles and games", "Word search", "Adult coloring", "Children's books",
            "Kids' activity books", "Self-help", ALL_BOOKS} == set(us)
    assert "Journals" not in expected("amazon.co.uk")  # no address was found, so there is no button


def test_market_scanner_shows_the_buttons_without_a_niche_and_makes_no_request(env, monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("the app tried to open a network connection")

    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    at = AppTest.from_string(SCANNER, default_timeout=30).run()
    assert not at.exception
    assert links(at) == expected("amazon.com")
    assert any("Amazon.com (US)" in c.value and "new tab" in c.value for c in at.caption)


def test_buttons_follow_the_store(env):
    at = AppTest.from_string(SCANNER, default_timeout=30).run()
    for store in ("amazon.co.uk", "amazon.de"):
        next(s for s in at.selectbox if s.label == STORE).select(store).run()
        assert not at.exception
        assert links(at) == expected(store)
        assert any(MARKETPLACES[store].label in c.value and "new tab" in c.value for c in at.caption)
    assert list(links(at)) == [ALL_BOOKS]


def test_guided_research_has_the_same_buttons_for_the_niches_store(env):
    with session_scope(env.session_factory) as s:
        niche_id = research.create_niche(s, "Synthetic niche", marketplace="amazon.co.uk").id
    at = AppTest.from_string(GUIDED.format(niche_id=niche_id), default_timeout=30).run()
    assert not at.exception
    assert links(at) == expected("amazon.co.uk")


def test_the_steps_do_not_promise_select_all_on_an_iphone(env):
    at = AppTest.from_string(SCANNER, default_timeout=30).run()
    text = "\n".join(m.value for m in at.markdown)
    assert "Copy it on your iPhone" in text and "Open in New Tab" in text
    assert "Select All" not in text
