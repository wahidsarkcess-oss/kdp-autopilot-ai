"""Puzzle books and journals: the puzzle makers, the print pages, the service, the KDP listing, sales and Home."""

from __future__ import annotations

import io
import json
import random
import zipfile
from collections import deque

import pytest
from pypdf import PdfReader
from sqlalchemy import select

from kdp_autopilot.db.models import AuditLog, ColoringPublication
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import CheckStatus, PublicationStatus
from kdp_autopilot.listing.coloring import ai_items, rights_items
from kdp_autopilot.makers import journal_book as jb
from kdp_autopilot.makers import puzzles as pz
from kdp_autopilot.makers import wordlists
from kdp_autopilot.makers.kinds import KINDS
from kdp_autopilot.services import coloring as cs
from kdp_autopilot.services import coloring_publishing as cp
from kdp_autopilot.services import home
from kdp_autopilot.services import sales as svc
from tests import kdp_flow as kf
from tests.page_flow import look_through

# --- the puzzle makers ------------------------------------------------------------------------------


@pytest.mark.parametrize("level", ["easy", "medium", "hard"])
def test_word_search_hides_every_word_exactly_once(level):
    words = pz.theme_words("animals")
    for seed in range(8):
        ws = pz.word_search(seed, level, words)
        settings = pz.WORD_SEARCH_LEVELS[level]
        assert ws.size == settings.size and len(ws.grid) == ws.size and all(len(r) == ws.size for r in ws.grid)
        assert len(ws.words) == settings.words and list(ws.words) == sorted(ws.words)
        grid = [list(row) for row in ws.grid]
        for word in ws.words:
            assert pz._occurrences(grid, word) == 1
        for word, r, c, dr, dc in ws.placements:
            assert (dr, dc) in settings.directions
            assert "".join(grid[r + i * dr][c + i * dc] for i in range(len(word))) == word
    assert pz.word_search(3, level, words) == pz.word_search(3, level, words)  # the same seed, the same puzzle


def _valid_solution(grid) -> bool:
    rows = [grid[r * 9:(r + 1) * 9] for r in range(9)]
    cols = [grid[c::9] for c in range(9)]
    boxes = [[grid[(br * 3 + i) * 9 + bc * 3 + j] for i in range(3) for j in range(3)]
             for br in range(3) for bc in range(3)]
    return all(sorted(group) == list(range(1, 10)) for group in rows + cols + boxes)


@pytest.mark.parametrize("level", ["easy", "medium", "hard"])
def test_sudoku_has_one_solution_that_matches_the_givens(level):
    for seed in range(4):
        sd = pz.sudoku(seed, level)
        assert _valid_solution(sd.solution)
        assert all(p in (0, s) for p, s in zip(sd.puzzle, sd.solution))
        assert pz.count_solutions(list(sd.puzzle)) == 1
    easy, hard = pz.sudoku(1, "easy"), pz.sudoku(1, "hard")
    assert easy.givens > hard.givens


def test_maze_path_joins_the_openings_through_open_walls():
    for seed in range(10):
        mz = pz.maze(seed, "medium", 12, 14)
        assert mz.path[0] == (0, mz.entrance) and mz.path[-1] == (mz.rows - 1, mz.exit)
        for (r1, c1), (r2, c2) in zip(mz.path, mz.path[1:]):
            assert abs(r1 - r2) + abs(c1 - c2) == 1
            if r1 == r2:
                assert not mz.east[r1 * mz.cols + min(c1, c2)]
            else:
                assert not mz.south[min(r1, r2) * mz.cols + c1]
        # a "perfect" maze: every square can be reached
        seen, todo = {(0, 0)}, deque([(0, 0)])
        while todo:
            r, c = todo.popleft()
            steps = []
            if c + 1 < mz.cols and not mz.east[r * mz.cols + c]:
                steps.append((r, c + 1))
            if c > 0 and not mz.east[r * mz.cols + c - 1]:
                steps.append((r, c - 1))
            if r + 1 < mz.rows and not mz.south[r * mz.cols + c]:
                steps.append((r + 1, c))
            if r > 0 and not mz.south[(r - 1) * mz.cols + c]:
                steps.append((r - 1, c))
            for step in steps:
                if step not in seen:
                    seen.add(step)
                    todo.append(step)
        assert len(seen) == mz.rows * mz.cols


def test_word_lists_are_clean_and_own_words_are_checked():
    for key in wordlists.THEME_KEYS:
        words = wordlists.words_of(key)
        assert len(words) >= 30 and len(set(words)) == len(words)
        assert all(w.isalpha() and w.isupper() and 3 <= len(w) <= 14 for w in words)
    kept, dropped = wordlists.clean_words("apple, Banana\nkiwi, x1, ok, apple, verylongwordthatistoolong")
    assert kept == ["APPLE", "BANANA", "KIWI"] and dropped == ["x1", "ok", "verylongwordthatistoolong"]


def test_journal_sections_follow_the_chosen_order():
    assert jb.section_pages(("lined", "daily"), 5) == ["lined", "lined", "lined", "daily", "daily"]
    assert jb.page_count_for(30) == (32, 0) and jb.page_count_for(31) == (34, 1)


def test_every_journal_page_type_draws_inside_the_page():
    from kdp_autopilot.makers.drawing import bounds
    from kdp_autopilot.production.fonts import get_family

    from kdp_autopilot.production.fonts import available_families

    family = available_families()[0]
    for style, _ in KINDS["journal"].styles:
        for spacing in ("wide", "college", "narrow"):
            x0, y0, x1, y1 = bounds(jb.draw_page(style, spacing, 300, 450), family)
            assert x0 >= -0.5 and y0 >= -0.5 and x1 <= 300.5 and y1 <= 450.5, (style, spacing)


# --- puzzle books through the service ------------------------------------------------------------------

def puzzle_book(s, **overrides):
    values = dict(kind="puzzle", title="Animal Word Search", author="Test Author",
                  styles=["word_search", "sudoku", "maze"], level="easy", designs=6, trim_key="8.5x11",
                  themes=["animals", "fruit"], rng=random.Random(4))
    values.update(overrides)
    return cs.create_book(s, **values)


def journal_book(s, **overrides):
    values = dict(kind="journal", title="My Daily Planner", author="Test Author", styles=["daily", "lined"],
                  level="college", designs=30, trim_key="6x9", rng=random.Random(5))
    values.update(overrides)
    return cs.create_book(s, **values)


def test_puzzle_book_makes_checked_files_with_answers(session_factory, settings):
    root = settings.resolved_data_dir
    with session_scope(session_factory) as s:
        book = puzzle_book(s)
        pages = cs.pages_of(book)
        assert sorted(p.style for p in pages) == ["maze", "maze", "sudoku", "sudoku", "word_search", "word_search"]
        assert [p.theme for p in pages if p.style == "word_search"] == ["animals", "fruit"]
        summary = cs.build_files(s, book, root)
        assert summary.passed, [(c.name, c.detail) for c in summary.checks if c.status == CheckStatus.FAIL]
        assert summary.page_count >= 24 and summary.page_count % 2 == 0
        name, data, _ = cs.read_file(root, book, "interior")
        assert name == "animal-word-search-interior.pdf"
        reader = PdfReader(io.BytesIO(data))
        assert len(reader.pages) == summary.page_count
        text = " ".join(p.extract_text() or "" for p in reader.pages)
        assert "Puzzle 6" in text and "Answers" in text and "How to play" in text
        assert s.scalar(select(AuditLog.id).where(AuditLog.action == "puzzle.files_made")) is not None
        assert s.scalar(select(AuditLog.id).where(AuditLog.action == "coloring.files_made")) is None


def test_puzzle_book_choices_word_lists_and_new_puzzles(session_factory):
    with session_scope(session_factory) as s:
        with pytest.raises(cs.ColoringError):
            puzzle_book(s, styles=["mandala"])
        with pytest.raises(cs.ColoringError):
            puzzle_book(s, level="college")
        with pytest.raises(cs.ColoringError, match="6"):
            puzzle_book(s, themes=[], custom_words="cat, dog")
        book = puzzle_book(s, themes=["ocean"], custom_words="maple, cedar, birch, willow, aspen, spruce, alder")
        assert cs.options_of(book)["custom_words"][:2] == ["MAPLE", "CEDAR"]
        assert "custom" in cs.options_of(book)["themes"]
        before = cs.pages_of(book)
        cs.redraw_page(s, book, 1)
        after = cs.pages_of(book)
        assert after[1].seed != before[1].seed and after[0] == before[0]
        cs.set_word_lists(s, book, ["space"], "")
        assert {p.theme for p in cs.pages_of(book) if p.style == "word_search"} == {"space"}
        cs.set_design_count(s, book, 9)
        assert len(cs.pages_of(book)) == 9
        png = cs.page_preview_png(cs.load_spec(s), book, 0, solved=True)
        assert png.startswith(b"\x89PNG")


def test_journal_makes_checked_files_in_sections(session_factory, settings):
    root = settings.resolved_data_dir
    with session_scope(session_factory) as s:
        book = journal_book(s)
        assert [p.style for p in cs.pages_of(book)] == ["daily"] * 15 + ["lined"] * 15
        total, added = cs.page_count_preview(s, book)
        summary = cs.build_files(s, book, root)
        assert summary.passed, [(c.name, c.detail) for c in summary.checks if c.status == CheckStatus.FAIL]
        assert summary.page_count == total and summary.page_count % 2 == 0 and summary.page_count >= 24
        text = " ".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(cs.read_file(root, book, "interior")[1]))
                        .pages)
        assert "This journal belongs to" in text and "Top 3 priorities" in text
        with pytest.raises(cs.ColoringError):
            cs.redraw_page(s, book, 0)
        cs.set_styles(s, book, ["gratitude"])
        assert {p.style for p in cs.pages_of(book)} == {"gratitude"} and book.built_at is None
        with pytest.raises(cs.ColoringError):
            journal_book(s, designs=10)  # too few pages for KDP's 24-page minimum


# --- the KDP listing and the Publishing Manager ------------------------------------------------------------

def good_listing(factory, root, book_id, kind, **changes):
    with session_scope(factory) as s:
        data = cp.draft_for(s, book_id, root).listing
    update = {"rights_checklist": {k: True for k, _ in rights_items(kind)},
              "ai_checklist": {k: True for k, _ in ai_items(data.ai_text, data.ai_images)},
              "description_confirmed": True}
    update.update(changes)
    return data.model_copy(update=update)


def built(factory, root, maker) -> str:
    with session_scope(factory) as s:
        book = maker(s)
        cs.build_files(s, book, root)
        return book.id


def test_puzzle_book_listing_draft_passes_its_checks(session_factory, settings):
    root = settings.resolved_data_dir
    book_id = built(session_factory, root, puzzle_book)
    with session_scope(session_factory) as s:
        draft = cp.draft_for(s, book_id, root)
    listing = draft.listing
    assert "6 puzzles" in listing.description and "answers at the back" in listing.description
    assert any("word search" in k for k in listing.keywords) and len(listing.keywords) <= 7
    assert any("Puzzles & Games" in c for c in listing.categories)
    assert any("generally not 'low-content'" in n for n in draft.notes)
    data = good_listing(session_factory, root, book_id, "puzzle")
    with session_scope(session_factory) as s:
        row = cp.save_listing(s, root, book_id, data)
        checks = {c.key: c for c in cp.listing_checks(row)}
        meta = json.loads(cp.read_listing_file(root, row, "metadata"))
    assert not [c for c in checks.values() if c.status == CheckStatus.FAIL], \
        [(c.key, c.detail, c.evidence) for c in checks.values() if c.status == CheckStatus.FAIL]
    assert meta["book_kind"] == "puzzle_book" and "puzzle" in meta["kdp_notes"]["ai_content"]

    wrong = good_listing(session_factory, root, book_id, "puzzle",
                         description="<p>50 puzzles with 20 sudoku inside, for Kindle.</p>")
    with session_scope(session_factory) as s:
        row = cp.save_listing(s, root, book_id, wrong)
        accuracy = {c.key: c for c in cp.listing_checks(row)}["description_accuracy"]
    assert accuracy.status == CheckStatus.FAIL
    assert any("50 puzzles" in e for e in accuracy.evidence) and any("20 sudoku" in e for e in accuracy.evidence)


def test_journal_listing_says_low_content_and_package_names_the_kind(session_factory, settings):
    root = settings.resolved_data_dir
    book_id = built(session_factory, root, journal_book)
    with session_scope(session_factory) as s:
        draft = cp.draft_for(s, book_id, root)
    assert "planner" in draft.listing.description.lower()
    assert any("Time Management" in c for c in draft.listing.categories)
    assert any("Low-content book" in n and "no free ISBN" in n for n in draft.notes)
    data = good_listing(session_factory, root, book_id, "journal")
    with session_scope(session_factory) as s:
        row = cp.save_listing(s, root, book_id, data)
        assert not [c for c in cp.listing_checks(row) if c.status == CheckStatus.FAIL]
    token = kf.owner_token(session_factory)
    look_through(session_factory, root, book_id, token)
    kf.fresh(session_factory, token)
    with session_scope(session_factory) as s:
        cp.approve(s, book_id, token, root, note="Fine.")
        assert cp.status_of(s, book_id) == PublicationStatus.OWNER_APPROVED
        name, package = cp.export_package(s, book_id, root)
    with zipfile.ZipFile(io.BytesIO(package)) as zf:
        manifest = json.loads(zf.read("manifest.json"))
        steps = zf.read("KDP-STEPS.md").decode()
    assert manifest["book_kind"] == "journal" and name.startswith("my-daily-planner")
    assert "Low-content" in steps and "no free KDP ISBN" in steps and "A journal or planner" in steps
    low = dict(cp.checklist_items(kind="journal"))["low_content"]
    assert "Low-content book" in low
    with session_scope(session_factory) as s:
        actions = {a for (a,) in s.execute(select(AuditLog.action))}
    assert {"journal.listing_saved", "journal.approved"} <= actions


# --- sales and Home -----------------------------------------------------------------------------------------

def _report_line(identifier: str, title: str) -> bytes:
    from tests.test_sales import HEADER

    row = f"2026-11,{title},A. Writer,{identifier},Amazon.com,Paperback,60%,Standard,3,0,3,9.99,9.99,,3.50,6.00,USD\n"
    return (HEADER + row).encode()


def test_sales_of_made_books_count_for_their_book(session_factory, settings):
    from datetime import date

    from kdp_autopilot.analytics import aggregate as agg
    from kdp_autopilot.analytics.kdp_reports import parse_sales_report

    root = settings.resolved_data_dir
    with session_scope(session_factory) as s:
        puzzle_id = puzzle_book(s).id
        journal_id = journal_book(s).id
        s.add(ColoringPublication(book_id=puzzle_id, status=PublicationStatus.PUBLISHED, marketplace="US",
                                  asin="B0PUZZLE01"))
    for identifier, title in (("B0PUZZLE01", "Animal Word Search"), ("B0JOURNAL1", "My Daily Planner")):
        preview = parse_sales_report(f"{identifier}.csv", _report_line(identifier, title), today=date(2026, 12, 15))
        with session_scope(session_factory) as s:
            svc.commit_import(s, preview)
    with session_scope(session_factory) as s:
        assert [u["identifier"] for u in svc.unlinked_identifiers(s)] == ["B0JOURNAL1"]
        choices = dict(svc.link_choices(s))
        assert choices[svc.maker_key(journal_id)] == "My Daily Planner (Journal)"
        assert svc.maker_key(journal_id) not in dict(svc.project_choices(s))  # expenses stay with written books
        svc.link_identifier(s, "b0journal1", svc.maker_key(journal_id))
        with pytest.raises(svc.SalesError, match="another"):
            svc.link_identifier(s, "B0PUZZLE01", svc.maker_key(journal_id))
        links = svc.book_links(s)
        assert links["B0PUZZLE01"].project_id == svc.maker_key(puzzle_id)
        assert links["B0PUZZLE01"].how == "ASIN recorded in Publishing Manager"
        assert links["B0JOURNAL1"].how == "your link" and svc.own_links(s) == ["B0JOURNAL1"]
        frame = svc.sales_frame(s)
        rates = svc.rates_lookup(s)
    assert set(frame["book"]) == {"Animal Word Search", "My Daily Planner"}
    assert set(agg.by_niche(frame, rates)["niche"]) == {"Puzzle books", "Journals and planners"}
    with session_scope(session_factory) as s:
        svc.unlink_identifier(s, "B0JOURNAL1")
        assert [u["identifier"] for u in svc.unlinked_identifiers(s)] == ["B0JOURNAL1"]
        cs.delete_book(s, cs.get_book(s, journal_id), root)


def test_coloring_book_sales_are_matched_by_its_asin(session_factory, settings):
    from datetime import date

    from kdp_autopilot.analytics.kdp_reports import parse_sales_report
    from tests import coloring_flow as cf

    book_id = cf.built_book(session_factory, settings.resolved_data_dir)
    with session_scope(session_factory) as s:
        s.add(ColoringPublication(book_id=book_id, status=PublicationStatus.PUBLISHED, marketplace="US",
                                  asin="B0COLOR001"))
    preview = parse_sales_report("c.csv", _report_line("B0COLOR001", "Calm Patterns"), today=date(2026, 12, 15))
    with session_scope(session_factory) as s:
        svc.commit_import(s, preview)
        frame = svc.sales_frame(s)
    assert list(frame["book"]) == ["Calm Patterns"] and list(frame["niche"]) == ["Coloring books"]


def test_home_shows_puzzle_books_and_journals_with_their_next_step(session_factory, settings):
    with session_scope(session_factory) as s:
        puzzle_book(s)
        journal_book(s)
        view = home.overview(s)
    cards = {c.kind: c for c in view.books}
    assert cards["puzzle"].page_key == "puzzle-book" and cards["puzzle"].detail == "Puzzle book · 6 puzzles"
    assert cards["journal"].page_key == "journal-maker" and cards["journal"].detail == "Journal · 30 pages"
    assert view.puzzle == 1 and view.journal == 1
    assert home.activity_label("puzzle.book_created") == "Started a puzzle book"
    assert home.activity_label("journal.something_new") == "Journal something new"
