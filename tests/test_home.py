"""The Home page: every book with its stage and next step, recent activity, sales, and the premium shell."""

from __future__ import annotations

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from kdp_autopilot.config import Settings, reset_settings_cache
from kdp_autopilot.db.models import Project
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import PublicationStatus
from kdp_autopilot.services import home
from kdp_autopilot.services import quick_book as qb
from kdp_autopilot.services.bootstrap import bootstrap
from kdp_autopilot.ui import theme
from kdp_autopilot.ui.navigation import GROUPS, all_sections, menu
from tests.coloring_flow import built_book, ready_book
from tests.test_quick_book import plan, write_batch
from tests.test_sales import US, imported, report


def _book(factory, topic="Small garden ponds") -> str:
    with session_scope(factory) as s:
        return qb.start_book(s, topic=topic, accept_unscored=True).id


def _view(factory) -> home.Overview:
    with session_scope(factory) as s:
        return home.overview(s)


def test_no_books_means_an_empty_overview(session_factory):
    view = _view(session_factory)
    assert view.books == [] and view.in_progress == view.ready == view.published == 0


def test_a_new_book_asks_for_its_plan_then_its_chapters(session_factory):
    pid = _book(session_factory)
    card = _view(session_factory).books[0]
    assert (card.kind, card.book_id, card.stage, card.page_key) == ("text", pid, "Planning", "create-book")
    assert "Plan the book" in card.next_step

    plan(session_factory, pid)
    card = _view(session_factory).books[0]
    assert card.stage == "Writing" and card.title == "Still Water at Home"
    assert card.detail.startswith("0 of ") and "chapters written" in card.detail
    write_batch(session_factory, pid, 2)
    card = _view(session_factory).books[0]
    assert card.detail.startswith("2 of ")
    assert 0 < card.progress < 1


def test_publishing_status_wins_after_approval(session_factory):
    pid = _book(session_factory)
    with session_scope(session_factory) as s:
        s.get(Project, pid).status = PublicationStatus.PUBLISHED
    view = _view(session_factory)
    card = view.books[0]
    assert card.stage == "Published" and card.page_key == "sales-analytics" and card.progress == 1.0
    assert view.published == 1 and view.in_progress == 0


def test_coloring_books_show_their_next_step(session_factory, settings):
    root = settings.data_dir / "files"
    first = built_book(session_factory, root, title="Calm Patterns")
    card = next(c for c in _view(session_factory).books if c.book_id == first)
    assert card.kind == "coloring" and card.stage == "Files ready" and card.page_key == "kdp-listing-builder"
    assert card.detail == "Coloring book · 4 designs"

    second = ready_book(session_factory, root, title="Bold Mandalas")["book"]
    view = _view(session_factory)
    card = next(c for c in view.books if c.book_id == second)
    assert card.stage == "Listing ready" and card.page_key == "publishing-manager"
    assert view.coloring == 2 and view.ready == 1 and view.in_progress == 1


def test_recent_activity_is_plain_words_and_leaves_out_sign_ins(session_factory):
    from kdp_autopilot.services.audit import record_audit
    _book(session_factory)
    with session_scope(session_factory) as s:
        record_audit(s, "owner_login", actor="owner")
        record_audit(s, "something_new_happened", actor="owner")
    with session_scope(session_factory) as s:
        texts = [a.text for a in home.recent_activity(s)]
    assert "Started a book" in texts and "Something new happened" in texts
    assert not any("login" in t.lower() for t in texts)
    assert home.activity_label("coloring.files_made") == "Made coloring book files"


def test_sales_summary_is_none_until_a_report_is_imported(session_factory):
    with session_scope(session_factory) as s:
        assert home.sales_summary(s) is None
    imported(session_factory, report(US, month="2026-11", royalty="34.58"))
    with session_scope(session_factory) as s:
        summary = home.sales_summary(s)
    assert summary.currency == "USD" and summary.units == 10
    assert summary.money(summary.royalty_micros) == summary.money(summary.latest_royalty_micros)
    assert "34.58" in summary.money(summary.royalty_micros)
    assert summary.latest_month == "Nov 2026"


def test_menu_groups_every_page_once_with_home_first():
    grouped = menu()
    assert list(grouped) == list(GROUPS)
    flat = [s.key for items in grouped.values() for s in items]
    assert sorted(flat) == sorted(s.key for s in all_sections())
    assert [s.title for s in grouped[""]] == ["Home", "My books"]
    assert [s.title for s in grouped["Make a book"]] == ["Create a book", "Coloring book", "Puzzle book",
                                                         "Journal and planner", "Tracing book", "Why book"]


def test_hero_and_pills_escape_book_titles():
    assert "<script>" not in theme.pill("<script>x</script>")
    assert theme.esc('"<b>"') == "&quot;&lt;b&gt;&quot;"
    assert theme.LOGO.exists() and theme.ICON.exists()
    assert "@media (max-width: 640px)" in theme.CSS  # phones get their own spacing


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


HOME = """
from kdp_autopilot.services.bootstrap import bootstrap
from kdp_autopilot.ui import pages
pages.render_dashboard(bootstrap())
"""


def test_home_page_lists_books_with_their_next_step(env):
    pid = _book(env.session_factory, "Small garden ponds")
    plan(env.session_factory, pid)
    built_book(env.session_factory, env.settings.data_dir / "files", title="Calm Patterns")
    at = AppTest.from_string(HOME, default_timeout=60).run()
    assert not at.exception, at.exception
    assert at.title[0].value == "Home"
    # v0.18 Creator Studio cards: real counts only; nothing checked or researched yet says so
    cards = {m.label.split(": ", 1)[-1]: m.value for m in at.metric[:4]}
    assert cards == {"Books in progress": "2", "Ready to publish": "0", "Research opportunities": "0",
                     "Quality score": "Not checked yet"}, cards
    text = " ".join(m.value for m in at.markdown)
    assert "**Next:**" in text and "Write the next chapters." in text
    assert "Write its KDP listing" in text
    assert "No books yet" not in text
    assert "No sales yet" in " ".join(c.value for c in at.caption)


def test_continue_opens_the_book_on_its_page(tmp_path, monkeypatch):
    from tests.test_ui import _app, _sign_in
    at = _app(tmp_path, monkeypatch).run()
    at = _sign_in(at, tmp_path)
    from kdp_autopilot.db.session import create_db_engine, make_session_factory
    engine = create_db_engine(tmp_path / "data" / "kdp_autopilot.db")
    try:
        factory = make_session_factory(engine)
        first = _book(factory, "Small garden ponds")
        second = _book(factory, "Quiet balcony gardens")
    finally:
        engine.dispose()
    at.run()
    assert at.title[0].value == "Home"
    continues = [b for b in at.button if b.label == "Continue"]
    assert len(continues) == 2
    continues[1].click().run()  # the older book, not the one Create a book would show first
    assert not at.exception, at.exception
    assert at.title[0].value == "Create a book"
    assert at.session_state["cb_project"] == first
    assert second != first
