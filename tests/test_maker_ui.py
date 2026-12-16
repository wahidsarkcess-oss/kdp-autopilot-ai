"""Headless UI tests: the Puzzle book and Journal and planner pages, and those books in the KDP pages."""

from __future__ import annotations

import random

from streamlit.testing.v1 import AppTest

from kdp_autopilot.db.session import session_scope
from kdp_autopilot.services import coloring as cs
from tests.test_coloring_ui import env, ok, widget  # noqa: F401  (env is a fixture)
from tests.test_kdp_ui import LISTING, MANAGER, run, texts

PUZZLE_PAGE = """
from kdp_autopilot.services.bootstrap import bootstrap
from kdp_autopilot.ui import maker_pages
maker_pages.render_puzzle_book(bootstrap())
"""
JOURNAL_PAGE = """
from kdp_autopilot.services.bootstrap import bootstrap
from kdp_autopilot.ui import maker_pages
maker_pages.render_journal_maker(bootstrap())
"""


def _books(ctx, kind):
    with session_scope(ctx.session_factory) as s:
        return [(b.id, cs.pages_of(b), b.built_at) for b in cs.list_books(s, kind)]


def test_owner_makes_a_puzzle_book_from_the_page(env):
    at = ok(AppTest.from_string(PUZZLE_PAGE, default_timeout=180).run())
    widget(at.text_input, "Title").input("Brain Breaks")
    widget(at.text_input, "Author name (as it should show on the cover)").input("Test Author")
    widget(at.number_input, "Number of puzzles").set_value(4)
    widget(at.multiselect, "Puzzle types (pick one or more)").select("sudoku")
    widget(at.button, "Make the puzzles").click().run()
    ok(at)
    assert any("4 puzzles made" in s.value for s in at.success)
    [(book_id, pages, built)] = _books(env, "puzzle")
    assert len(pages) == 4 and {p.style for p in pages} == {"word_search", "sudoku"} and built is None
    assert [n.type for n in at.main].count("image") >= 5  # four puzzles and the cover

    widget(at.toggle, "Show the answers").set_value(True).run()
    ok(at)
    widget(at.button, "Make the book files").click().run()
    ok(at)
    assert any("ready" in s.value.lower() for s in at.success)
    assert [b.label for b in at.get("download_button")]
    assert _books(env, "puzzle")[0][2] is not None


def test_owner_makes_a_journal_from_the_page(env):
    at = ok(AppTest.from_string(JOURNAL_PAGE, default_timeout=180).run())
    widget(at.text_input, "Title").input("Morning Pages")
    widget(at.text_input, "Author name (as it should show on the cover)").input("Test Author")
    widget(at.number_input, "Number of pages").set_value(40)
    widget(at.multiselect, "Page types (pick one or more)").select("gratitude")
    widget(at.button, "Make the pages").click().run()
    ok(at)
    assert any("40-page journal" in s.value for s in at.success)
    [(_, pages, _)] = _books(env, "journal")
    assert [p.style for p in pages] == ["lined"] * 20 + ["gratitude"] * 20
    widget(at.button, "Make the book files").click().run()
    ok(at)
    assert _books(env, "journal")[0][2] is not None


def test_kdp_pages_offer_puzzle_books_and_journals(env):
    root = env.settings.resolved_data_dir
    with session_scope(env.session_factory) as s:
        book = cs.create_book(s, kind="puzzle", title="Brain Breaks", author="Test Author", styles=["maze"],
                              level="medium", designs=4, rng=random.Random(3))
        cs.build_files(s, book, root)
        cs.create_book(s, kind="journal", title="Morning Pages", author="Test Author", styles=["lined"],
                       designs=30, rng=random.Random(3))
    at = run(LISTING)
    which = widget(at.radio, "Which book?")
    assert which.options == ["Written book", "Puzzle book", "Journal or planner"] and which.value == "puzzle"
    assert "4 puzzles on" in texts(at) and "paperback only" in texts(at)
    assert widget(at.text_input, "Title (from the book)").value == "Brain Breaks"
    which.set_value("journal").run()
    assert not at.exception
    assert "Make the book files first: open the Journal and planner page" in texts(at)
    at = run(MANAGER)
    assert widget(at.radio, "Which book?").value == "puzzle"
    assert "Save the book's listing in the KDP Listing Builder first." in texts(at)
