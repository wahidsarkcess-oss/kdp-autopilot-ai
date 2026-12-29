"""v0.30: large-print puzzle books. The sizes are measured on the drawn pages and again in the finished PDF."""

from __future__ import annotations

import itertools
import json
import random

import pytest
from pypdf import PdfReader
from streamlit.testing.v1 import AppTest

from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import CheckStatus, PaperType
from kdp_autopilot.listing import kdp_sheet as ks
from kdp_autopilot.makers import large_print as lp
from kdp_autopilot.makers import puzzle_book as pb
from kdp_autopilot.makers import puzzles as pz
from kdp_autopilot.makers import wordlists
from kdp_autopilot.makers.drawing import Text, bounds
from kdp_autopilot.makers.layout import BookText, live_size
from kdp_autopilot.production.fonts import FIRA, FIRA_SLAB
from kdp_autopilot.production.kdp_specs import DEFAULT_SPEC
from kdp_autopilot.services import book_covers as bc
from kdp_autopilot.services import coloring as cs
from kdp_autopilot.services import coloring_publishing as cp
from tests.test_coloring_ui import env, ok, widget  # noqa: F401  (env is a fixture)
from tests.test_kdp_ui import texts
from tests.test_maker_ui import PUZZLE_PAGE
from tests.test_makers import built, good_listing, puzzle_book

KINDS = ("word_search", "sudoku", "maze")
LEVELS = ("easy", "medium", "hard")
LONG_NAME = "Professor Emmanuel Kwabena Nana Osei-Tutu Agyeman-Prempeh of the Greater Accra Puzzle and Reading Society"
LONG_TITLE = ("The Complete Illustrated Companion to Extraordinarily Difficult Word Puzzles for Grandparents and Their "
              "Enthusiastic Grandchildren: A Very Generous Family Edition")
LONG_SUBTITLE = ("Word searches, sudoku and mazes for quiet afternoons, long journeys and rainy evenings, each one new, "
                 "with every single answer at the back of the book and plenty of room to write on every page")


def content(kinds, level="medium", count=12, large=True, title="Big Book of Puzzles", subtitle=None, author="Ama Mensah"):
    themes = wordlists.THEME_KEYS
    pages = tuple(pb.PuzzlePage(kind, i + 1, themes[i % len(themes)] if kind == "word_search" else None)
                  for i, kind in zip(range(count), itertools.cycle(kinds)))
    return pb.PuzzleContent(BookText(title, subtitle, author, author, 2026), level, pages, large=large)


def drawn(book, trim):
    trim = DEFAULT_SPEC.trim(trim)
    family = FIRA if book.large else FIRA_SLAB
    pages, _, _ = pb.build_pages(book, DEFAULT_SPEC, trim, PaperType.BW_WHITE, family)
    w, h = live_size(DEFAULT_SPEC, trim, len(pages))
    return [page(w, h) for page in pages], w, h


# --- the pages ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("trim", lp.TRIMS)
@pytest.mark.parametrize("level", LEVELS)
@pytest.mark.parametrize("kinds", [("word_search",), ("sudoku",), ("maze",), KINDS])
def test_every_text_is_large_black_inside_the_page_and_clear_of_other_text(trim, level, kinds):
    pages, w, h = drawn(content(kinds, level), trim)
    for number, items in enumerate(pages, 1):
        x0, y0, x1, y1 = bounds(items, FIRA)
        assert x0 >= -0.5 and y0 >= -0.5 and x1 <= w + 0.5 and y1 <= h + 0.5, number
        words = [i for i in items if isinstance(i, Text)]
        assert lp.measure((i.size, i.gray) for i in words).ok, number
        assert not any(i.style == "italic" for i in words)
        boxes = [bounds([i], FIRA) for i in words]
        # Capitals and figures are about 0.7 of the size high: only those must stay clear of each other.
        tight = [(a, b + i.size * 0.1, c, i.y) for i, (a, b, c, _) in zip(words, boxes)]
        for p, q in itertools.combinations(tight, 2):
            assert p[2] <= q[0] + 0.1 or q[2] <= p[0] + 0.1 or p[3] <= q[1] + 0.1 or q[3] <= p[1] + 0.1, (number, p, q)


@pytest.mark.parametrize("trim", lp.TRIMS)
def test_the_longest_words_and_the_thickest_book_still_fit(trim):
    book = content(KINDS, "hard", 200, title=LONG_TITLE, subtitle=LONG_SUBTITLE, author=LONG_NAME)
    pages, w, h = drawn(book, trim)
    assert len(pages) % 2 == 0 and len(pages) > 260
    for number in (1, 2, 3, 4, 5, 203, len(pages) - 1, len(pages)):
        items = pages[number - 1]
        x0, y0, x1, y1 = bounds(items, FIRA)
        assert x0 >= -0.5 and y0 >= -0.5 and x1 <= w + 0.5 and y1 <= h + 0.5, number
        assert min(i.size for i in items if isinstance(i, Text)) >= lp.POINTS
    title = [i for i in pages[0] if isinstance(i, Text)]
    assert {round(i.x, 1) for i in title} == {round(w / 2, 1)}  # every line in the middle
    lines = sorted((i.y, i.size) for i in title)
    assert all(b[0] - a[0] >= b[1] * 0.9 for a, b in itertools.pairwise(lines))  # no line on top of another


def test_the_finished_pdf_itself_has_no_smaller_text(tmp_path):
    pdf = tmp_path / "book.pdf"
    result = pb.render_interior(pdf, content(KINDS, "hard", 9), DEFAULT_SPEC, trim=DEFAULT_SPEC.trim("8x10"),
                                paper=PaperType.BW_WHITE, family=FIRA)
    assert result.text.ok and not result.out_of_bounds
    sizes = []

    def seen(text, cm, tm, font, size):
        if text.strip():
            sizes.append(size * abs(tm[3]) * abs(cm[3]))
    for page in PdfReader(str(pdf)).pages:
        page.extract_text(visitor_text=seen)
    assert len(sizes) > 200 and min(sizes) >= 18


def test_answers_keep_the_order_and_every_puzzle_has_one():
    assert pb.large_answer_pages(["word_search"] * 3) == [[[0], [1]], [[2]]]
    assert pb.large_answer_pages(["sudoku"] * 5) == [[[0, 1], [2, 3]], [[4]]]
    assert pb.large_answer_pages(["word_search", "sudoku", "maze", "word_search"]) == [[[0], [1, 2]], [[3]]]
    rng = random.Random(1)
    for _ in range(30):
        kinds = [rng.choice(KINDS) for _ in range(rng.randint(1, 40))]
        flat = [i for page in pb.large_answer_pages(kinds) for row in page for i in row]
        assert flat == list(range(len(kinds)))
    pages, _, _ = drawn(content(KINDS, count=14), "8x10")
    said = [" ".join(i.text for i in p if isinstance(i, Text) and i.size >= 20) for p in pages[16:]]
    text = " ".join(said)
    assert all(f"Puzzle {n}" in text for n in range(1, 15))


@pytest.mark.parametrize("level", LEVELS)
def test_large_word_searches_hide_every_word_exactly_once(level):
    spec = pz.word_search_level(level, True)
    for seed, theme in enumerate(wordlists.THEME_KEYS):
        words = pz.theme_words(theme)
        ws = pz.word_search(seed, level, words, True)
        assert ws.size == spec.size and 0.8 * spec.words <= len(ws.words) <= spec.words
        grid = [list(row) for row in ws.grid]
        for word, r, c, dr, dc in ws.placements:
            assert (dr, dc) in spec.directions and pz._occurrences(grid, word) == 1
            assert "".join(grid[r + k * dr][c + k * dc] for k in range(len(word))) == word
        assert ws != pz.word_search(seed, level, words)


# --- the maze answers (wrong before v0.30, in normal print too) -----------------------------------------------------

@pytest.mark.parametrize("trim,large", [("8.5x11", False), ("8x10", False), ("6x9", False), ("8.5x11", True), ("8x10", True)])
@pytest.mark.parametrize("level", LEVELS)
def test_maze_answers_show_the_mazes_of_the_book(monkeypatch, trim, large, level):
    real, asked = pz.maze, []
    monkeypatch.setattr(pz, "maze", lambda seed, lv, cols, rows: asked.append((seed, cols, rows)) or real(seed, lv, cols, rows))
    count = 11
    book = content(("maze",), level, count, large)
    trim = DEFAULT_SPEC.trim(trim)
    pages, _, _ = pb.build_pages(book, DEFAULT_SPEC, trim, PaperType.BW_WHITE, FIRA)
    w, h = live_size(DEFAULT_SPEC, trim, len(pages))
    for page in pages[2:2 + count]:
        page(w, h)
    puzzles, asked[:] = list(asked), []
    for page in pages[2 + count:]:
        page(w, h)
    assert len(puzzles) == count and asked == puzzles


def test_old_files_with_mazes_are_pointed_out_and_not_approved(session_factory, settings, env):  # noqa: F811
    root = settings.resolved_data_dir
    book_id = built(session_factory, root, puzzle_book)
    with session_scope(session_factory) as s:
        book = cs.get_book(s, book_id)
        assert not cs.old_maze_answers(book)
        build = json.loads(book.build_json)
        del build["maze_answers"]  # files made by an older version
        book.build_json = json.dumps(build)
    with session_scope(session_factory) as s:
        book = cs.get_book(s, book_id)
        assert cs.old_maze_answers(book) and cs.OLD_MAZE_ANSWERS in cp.current_items(s, book_id, root).problems
        book.pages_json = json.dumps([p for p in json.loads(book.pages_json) if p["style"] != "maze"])
        assert not cs.old_maze_answers(book)  # no mazes in it


# --- the book ----------------------------------------------------------------------------------------------------

def large_book(s, **overrides):
    return puzzle_book(s, **{"title": "Big Evening Puzzles", "designs": 9, "large_print": True, **overrides})


def test_large_print_book_makes_checked_files(session_factory, settings):
    root = settings.resolved_data_dir
    with session_scope(session_factory) as s:
        book = large_book(s)
        assert cs.is_large_print(book) and bc.family_of(book) is FIRA
        total, _ = cs.page_count_preview(s, book)
        summary = cs.build_files(s, book, root)
        assert summary.passed, [(c.name, c.detail) for c in summary.checks if c.status == CheckStatus.FAIL]
        assert summary.page_count == total
        check = next(c for c in summary.checks if c.name == "Large print")
        assert check.status == CheckStatus.PASS and "18 point" in check.detail
        assert json.loads(book.build_json)["large_print_pt"] >= 18
        assert bc._job(book, "").large_print  # the band "LARGE PRINT" on the cover, drawn as a picture
        for solved in (False, True):
            assert cs.page_preview_png(cs.load_spec(s), book, 0, solved=solved).startswith(b"\x89PNG")


def test_normal_books_stay_as_they_are(session_factory, settings):
    with session_scope(session_factory) as s:
        book = puzzle_book(s)
        assert json.loads(book.options_json) == {"themes": ["animals", "fruit"], "custom_words": []}
        assert not cs.is_large_print(book) and "large_print" not in cp.book_state(book)
        summary = cs.build_files(s, book, settings.resolved_data_dir)
        assert "Large print" not in [c.name for c in summary.checks]
        assert cs.default_back_text(book).startswith("6 puzzles to solve")


def test_choices_that_do_not_go_with_large_print(session_factory):
    with session_scope(session_factory) as s:
        with pytest.raises(cs.ColoringError, match="8.5 x 11 or 8 x 10"):
            large_book(s, trim_key="6x9")
        with pytest.raises(cs.ColoringError, match="Only puzzle books"):
            cs.create_book(s, title="Pages", author="Ama Mensah", large_print=True)
        # Ten squares wide: words of eleven letters and more can't be hidden.
        long_words = "watermelon, strawberries, elderberries, gooseberries, pomegranates, passionfruit"
        with pytest.raises(cs.ColoringError, match="up to 10 letters, and only 1"):
            large_book(s, themes=[], custom_words=long_words)
        book = large_book(s, themes=[], custom_words=long_words, level="hard")
        with pytest.raises(cs.ColoringError, match="bigger page"):
            cs.update_details(s, book, title=book.title, author=book.author, subtitle=None, level="hard",
                              trim_key="6x9", paper=book.paper)


def test_switching_and_series_keep_the_rest(session_factory):
    with session_scope(session_factory) as s:
        book = puzzle_book(s, trim_key="8x10")
        pages, options = cs.pages_of(book), cs.options_of(book)
        same = dict(title=book.title, author=book.author, subtitle=None, level=book.level, trim_key="8x10", paper=book.paper)
        cs.update_details(s, book, **same, large_print=True)
        assert cs.is_large_print(book) and cs.pages_of(book) == pages and cs.options_of(book) == options
        cs.set_word_lists(s, book, ["ocean"], "")
        cs.update_details(s, book, **same)  # not said: it stays
        assert cs.is_large_print(book)
        volume = cs.make_another(s, book, title="Animal Word Search, Volume 2")
        assert cs.is_large_print(volume) and cs.options_of(volume)["themes"] == ["ocean"]
        cs.update_details(s, book, **same, large_print=False)
        assert not cs.is_large_print(book)


# --- who may say "large print" --------------------------------------------------------------------------------------

def test_the_words_that_claim_large_print():
    for text in ("Large Print Sudoku", "large-print puzzles", "LARGEPRINT", "Extra large print", "Big print mazes"):
        assert lp.claims(text), text
    for text in ("Large pages", "a large book in print", "Big Book of Puzzles", "", None):
        assert not lp.claims(text), text
    assert lp.giant_claims("Extra Large Print Word Search") and not lp.giant_claims("Large print")


def test_a_normal_book_may_not_call_itself_large_print(session_factory, settings):
    root = settings.resolved_data_dir
    with session_scope(session_factory) as s:
        summary = cs.build_files(s, puzzle_book(s, title="Large Print Animal Word Search"), root)
        assert [c.name for c in summary.checks if c.status == CheckStatus.FAIL] == ["Large print"]
    book_id = built(session_factory, root, puzzle_book)
    data = good_listing(session_factory, root, book_id, "puzzle", keywords=["large print word search"])
    with session_scope(session_factory) as s:
        check = {c.key: c for c in cp.listing_checks(cp.save_listing(s, root, book_id, data))}["large_print"]
    assert check.status == CheckStatus.FAIL and "keyword 'large print word search'" in check.evidence[0]


def test_large_print_listing_and_kdps_box(session_factory, settings):
    root = settings.resolved_data_dir
    book_id = built(session_factory, root, large_book)
    data = good_listing(session_factory, root, book_id, "puzzle")
    assert "18 point or bigger" in data.description and "large print word search for adults" in data.keywords
    assert len(data.keywords) <= 7
    with session_scope(session_factory) as s:
        row = cp.save_listing(s, root, book_id, data)
        checks = {c.key: c for c in cp.listing_checks(row)}
        assert not [(c.key, c.detail, c.evidence) for c in checks.values() if c.blocks_approval]
        assert checks["large_print"].status == CheckStatus.PASS
        snapshot = json.loads(row.snapshot_json)
        assert snapshot["paperback"]["large_print_pt"] >= 18
        assert any("Tick KDP's large-print box" in step for step in cp.guided_steps(data, snapshot))
        line = ks.sheets(data, ks.facts_from_made(data, snapshot, kind="puzzle", ai_note="x"))[0].line("large-print")
        assert line.value == "Tick it" and "18 point" in line.hint
        extra = data.model_copy(update={"keywords": ["extra large print word search"]})
        check = {c.key: c for c in cp.listing_checks(cp.save_listing(s, root, book_id, extra))}["large_print"]
        assert check.status == CheckStatus.WARNING


# --- on the screen --------------------------------------------------------------------------------------------------

def test_owner_makes_and_changes_a_large_print_book_on_the_page(env):  # noqa: F811
    at = ok(AppTest.from_string(PUZZLE_PAGE, default_timeout=180).run())
    assert len(widget(at.selectbox, "Book size").options) == 3
    widget(at.radio, "Print size").set_value("large").run()
    ok(at)
    assert len(widget(at.selectbox, "Book size").options) == 2  # no 6 x 9
    widget(at.text_input, "Title").input("Evening Puzzles")
    widget(at.text_input, "Author name (as it should show on the cover)").input("Ama Mensah")
    widget(at.number_input, "Number of puzzles").set_value(4)
    widget(at.button, "Make the puzzles").click().run()
    ok(at)
    with session_scope(env.session_factory) as s:
        [book] = cs.list_books(s, "puzzle")
        assert cs.is_large_print(book)
        book_id = book.id
    assert "Large print ·" in texts(at) and widget(at.radio, "Print size").value == "large"
    widget(at.button, "Make the book files").click().run()
    ok(at)
    assert "All checks passed." in texts(at) and "The smallest text inside is 18 point" in texts(at)

    widget(at.radio, "Print size").set_value("normal").run()
    assert "Save changes" in " ".join(i.value for i in at.info)
    widget(at.button, "Save changes").click().run()
    ok(at)
    with session_scope(env.session_factory) as s:
        book = cs.get_book(s, book_id)
        assert not cs.is_large_print(book) and book.built_at is None


def test_the_page_says_when_old_maze_answers_are_wrong(env):  # noqa: F811
    book_id = built(env.session_factory, env.settings.resolved_data_dir, puzzle_book)
    with session_scope(env.session_factory) as s:
        book = cs.get_book(s, book_id)
        book.build_json = json.dumps({k: v for k, v in json.loads(book.build_json).items() if k != "maze_answers"})
    at = AppTest.from_string(PUZZLE_PAGE, default_timeout=180).run()
    assert not at.exception and any(e.value == cs.OLD_MAZE_ANSWERS for e in at.error)
    widget(at.button, "Make the book files").click().run()
    ok(at)
    assert not at.error
