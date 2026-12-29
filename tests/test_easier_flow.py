"""The shorter path from a made book to KDP: menu order, the "show every page" choice, the "Next" buttons that
open the right book, the earnings line on the price, and two-per-row previews on phones."""

from __future__ import annotations

import random

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from kdp_autopilot.config import reset_settings_cache
from kdp_autopilot.db.session import create_db_engine, make_session_factory, session_scope
from kdp_autopilot.domain.enums import PaperType
from kdp_autopilot.listing.rules import ListingRules, minimum_paperback_price, paperback_royalty
from kdp_autopilot.makers.kinds import PUZZLE
from kdp_autopilot.services import coloring as cs
from kdp_autopilot.services import coloring_publishing as cp
from kdp_autopilot.services import ui_prefs
from kdp_autopilot.ui import theme
from kdp_autopilot.ui.coloring_kdp_pages import OPEN_BOOK_KEYS, price_line
from kdp_autopilot.ui.navigation import GROUPS, SHORT_MENU, menu, short_menu
from tests import coloring_flow as cf
from tests.test_kdp_ui import LISTING, MANAGER, env, run, submit, texts  # noqa: F401  (env is a fixture)
from tests.conftest import PROJECT_ROOT as ROOT
from tests.test_quality_ui import widget


# --- menu ----------------------------------------------------------------------------------------------------

def test_publishing_pages_come_right_after_the_book_makers():
    assert GROUPS[:3] == ("Workspace", "Publishing", "Research")
    titles = [s.title for s in short_menu()]
    assert len(titles) == SHORT_MENU
    assert titles[:13] == ["Home", "My books", "Create a book", "Coloring book", "Puzzle book",
                           "Journal and planner", "Tracing book", "Why book", "KDP Listing Builder", "Publishing Manager",
                           "Sales Analytics", "Pricing and Promotions", "Ads and True Profit"]  # v0.21: the Why book maker joins the makers; v0.27: Tracing book
    assert "Research a niche" in titles
    # Every page is still in the menu exactly once; the rest sit behind "View more".
    flat = [s.key for items in menu().values() for s in items]
    assert len(flat) == len(set(flat)) > SHORT_MENU


def test_full_menu_choice_is_stored_and_on_by_default(env):
    # v0.18: every page shows until the owner chooses the short menu (a hidden page looked missing).
    with session_scope(env.session_factory) as s:
        assert ui_prefs.full_menu(s) is True
        ui_prefs.set_full_menu(s, False)
    with session_scope(env.session_factory) as s:
        assert ui_prefs.full_menu(s) is False
        ui_prefs.set_full_menu(s, True)
    with session_scope(env.session_factory) as s:
        assert ui_prefs.full_menu(s) is True


SETTINGS = """
from kdp_autopilot.services.bootstrap import bootstrap
from kdp_autopilot.ui import pages
pages.render_settings(bootstrap())
"""


def test_settings_page_turns_the_full_menu_on_and_off(env):
    at = run(SETTINGS)
    toggle = widget(at.toggle, "Always show every page in the menu")
    assert toggle.value is True
    assert "KDP Listing Builder" in " ".join(c.value for c in at.caption)
    toggle.set_value(False).run()
    assert not at.exception
    with session_scope(env.session_factory) as s:
        assert ui_prefs.full_menu(s) is False
    widget(at.toggle, "Always show every page in the menu").set_value(True).run()
    with session_scope(env.session_factory) as s:
        assert ui_prefs.full_menu(s) is True


SHELL = """
import streamlit as st
_real = st.navigation
def _spy(pages, **kwargs):
    st.session_state["nav_expanded"] = kwargs.get("expanded")
    return _real(pages, **kwargs)
st.navigation = _spy
try:
    from kdp_autopilot.ui import shell
    shell.run()
finally:
    st.navigation = _real
"""


def test_the_app_menu_follows_the_full_menu_choice(tmp_path, monkeypatch):
    monkeypatch.setenv("KDP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("KDP_ENVIRONMENT", "test")
    monkeypatch.setenv("KDP_REQUIRE_LOGIN", "false")
    monkeypatch.chdir(tmp_path)
    reset_settings_cache()
    st.cache_resource.clear()
    at = AppTest.from_string(SHELL, default_timeout=60).run()
    assert not at.exception, at.exception
    assert at.session_state["nav_expanded"] is True  # every page shows by default (v0.18)
    engine = create_db_engine(tmp_path / "data" / "kdp_autopilot.db")
    try:
        with session_scope(make_session_factory(engine)) as s:
            ui_prefs.set_full_menu(s, False)
    finally:
        engine.dispose()
    at.run()
    assert not at.exception, at.exception
    # v0.21: the short menu passes its length, so the Why book maker didn't push a page behind "View more"
    assert at.session_state["nav_expanded"] == SHORT_MENU
    st.cache_resource.clear()


# --- "Next" buttons open the right book ------------------------------------------------------------------------

def _second_book(env, kind=None):
    """Two made books of the same kind (plus a coloring book when ``kind`` is another kind); returns the one the
    page would NOT show by default (the last in its list), so only the "Next" request can select it."""
    root = env.settings.resolved_data_dir
    extra = {} if kind is None else {"kind": kind}
    with session_scope(env.session_factory) as s:
        if kind is not None:
            cs.create_book(s, title="A coloring book", author="Ama Mensah", styles=["mandala"], designs=2,
                           rng=random.Random(3))
        ids = []
        for n, title in enumerate(("First book", "Second book")):
            book = cs.create_book(s, title=title, author="Ama Mensah", designs=2, rng=random.Random(n), **extra)
            cs.build_files(s, book, root)
            ids.append(book.id)
    with session_scope(env.session_factory) as s:
        listed = [b.id for b in cs.list_books(s, kind or "coloring")]
    assert sorted(listed) == sorted(ids)
    return listed[-1]


def test_listing_builder_opens_on_the_book_a_next_button_asked_for(env):
    second = _second_book(env)
    at = AppTest.from_string(LISTING, default_timeout=120)
    at.session_state[OPEN_BOOK_KEYS["kdp-listing-builder"]] = ("coloring", second)
    at.run()
    assert not at.exception, at.exception
    assert widget(at.radio, "Which book?").value == "coloring"
    assert widget(at.selectbox, "Coloring book").value == second
    with session_scope(env.session_factory) as s:
        title = cs.get_book(s, second).title
    assert widget(at.text_input, "Title (from the book)").value == title
    assert OPEN_BOOK_KEYS["kdp-listing-builder"] not in at.session_state  # used once, then forgotten


def test_publishing_manager_opens_on_a_puzzle_book_a_next_button_asked_for(env):
    second = _second_book(env, kind=PUZZLE)
    at = AppTest.from_string(MANAGER, default_timeout=120)
    at.session_state[OPEN_BOOK_KEYS["publishing-manager"]] = ("puzzle", second)
    at.run()
    assert not at.exception, at.exception
    assert widget(at.radio, "Which book?").value == "puzzle"  # not the coloring book that is first in the list
    assert widget(at.selectbox, "Puzzle book").value == second
    assert OPEN_BOOK_KEYS["publishing-manager"] not in at.session_state


def test_a_request_for_a_deleted_book_is_ignored(env):
    root = env.settings.resolved_data_dir
    book_id = cf.built_book(env.session_factory, root)
    at = AppTest.from_string(LISTING, default_timeout=120)
    at.session_state[OPEN_BOOK_KEYS["kdp-listing-builder"]] = ("puzzle", "no-such-book")
    at.run()
    assert not at.exception, at.exception
    assert widget(at.selectbox, "Coloring book").value == book_id
    assert OPEN_BOOK_KEYS["kdp-listing-builder"] not in at.session_state


BUTTON = """
import streamlit as st
from kdp_autopilot.ui import coloring_kdp_pages as ckp
st.session_state["_nav_pages"] = {"kdp-listing-builder": "LISTING PAGE"}
_real = st.switch_page
st.switch_page = lambda page: st.session_state.__setitem__("switched_to", page)
try:
    ckp.open_book_button("kdp-listing-builder", "Next: write the KDP listing", "coloring", "book-7", key="next")
finally:
    st.switch_page = _real
"""


def test_next_button_remembers_the_book_and_opens_the_page():
    at = AppTest.from_string(BUTTON, default_timeout=30).run()
    assert "switched_to" not in at.session_state
    widget(at.button, "Next: write the KDP listing").click().run()
    assert not at.exception, at.exception
    assert at.session_state["switched_to"] == "LISTING PAGE"
    assert at.session_state[OPEN_BOOK_KEYS["kdp-listing-builder"]] == ("coloring", "book-7")


COLORING = """
from kdp_autopilot.services.bootstrap import bootstrap
from kdp_autopilot.ui import coloring_page
coloring_page.render_coloring_book(bootstrap())
"""


def test_coloring_page_offers_the_listing_only_when_the_files_are_current(env):
    root = env.settings.resolved_data_dir
    book_id = cf.built_book(env.session_factory, root)
    at = run(COLORING)
    assert "→ Next: write the KDP listing" in texts(at)  # a button in the real app (no menu in this test)
    with session_scope(env.session_factory) as s:
        cs.update_details(s, cs.get_book(s, book_id), title="Changed title", subtitle="", author="Ama Mensah",
                          level="medium", trim_key="8.5x11", paper=PaperType.BW_WHITE, back_text="")
    at = run(COLORING)
    assert "→ Next: write the KDP listing" not in texts(at)
    assert "Make the book files again" in texts(at)


PUZZLES = """
from kdp_autopilot.services.bootstrap import bootstrap
from kdp_autopilot.ui import maker_pages
maker_pages.render_puzzle_book(bootstrap())
"""


def test_puzzle_page_offers_the_listing_after_the_files_are_made(env):
    root = env.settings.resolved_data_dir
    with session_scope(env.session_factory) as s:
        book = cs.create_book(s, title="Puzzles", author="Ama Mensah", designs=2, rng=random.Random(1), kind=PUZZLE)
        cs.build_files(s, book, root)
    assert "→ Next: write the KDP listing" in texts(run(PUZZLES))


def test_saved_listing_offers_the_approval_next(env):
    root = env.settings.resolved_data_dir
    cf.ready_book(env.session_factory, root)
    at = run(LISTING)
    assert "This listing is ready" in texts(at)
    assert "→ Next: approve it in Publishing Manager" in texts(at)


# --- price ----------------------------------------------------------------------------------------------------

def test_price_line_says_what_one_sale_earns():
    rules = ListingRules()
    paper, pages = PaperType.BW_WHITE, 64
    earn = paperback_royalty(rules, 6.99, paper, pages)
    line = price_line(rules, paper, pages, 6.99)
    assert line.startswith(f"At $6.99 you earn about ${earn:.2f} per sale")
    assert f"KDP minimum about ${minimum_paperback_price(rules, paper, pages):.2f} for 64 pages" in line
    assert "raise the price" in price_line(rules, paper, pages, 1.00)
    assert price_line(rules, paper, pages, None).startswith("Printing about $")


def test_draft_names_the_suggested_price_and_the_earnings(env):
    root = env.settings.resolved_data_dir
    book_id = cf.built_book(env.session_factory, root)
    with session_scope(env.session_factory) as s:
        draft = cp.draft_for(s, book_id, root)
        rules = cp.lst.load_rules(s)
        facts = cp.facts_for(s, cs.get_book(s, book_id), root)
    price = draft.listing.paperback_price
    note = next(n for n in draft.notes if n.startswith("Suggested paperback price"))
    assert note.startswith(f"Suggested paperback price: ${price:.2f} · KDP minimum about")
    assert f"you earn about ${paperback_royalty(rules, price, facts.paper, facts.page_count, trim=facts.trim_key):.2f} per sale" in note
    assert "a little above the minimum" not in " ".join(draft.notes)


# --- phones ---------------------------------------------------------------------------------------------------

def test_previews_show_two_per_row_on_phones():
    phone = theme.CSS[theme.CSS.index("@media (max-width: 640px)"):]
    assert '[class*="st-key-kdp_grid_"] [data-testid="stColumn"]' in phone
    assert "calc(50% - 0.3rem)" in phone
    for name, key in (("coloring_page.py", 'key=f"kdp_grid_cl_'), ("maker_pages.py", 'key=f"kdp_grid_pz_'),
                      ("maker_pages.py", 'key=f"kdp_grid_jr_')):
        assert key in (ROOT / "kdp_autopilot" / "ui" / name).read_text("utf-8")


@pytest.mark.parametrize("page", ["kdp-listing-builder", "publishing-manager"])
def test_open_book_keys_cover_both_pages(page):
    assert OPEN_BOOK_KEYS[page].endswith("_open_book")
