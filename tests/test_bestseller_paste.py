"""Pasted best-seller lists: reading, checking, saving and scoring.

Every title, author and number here is made up. The samples copy the shape of
text copied from Amazon.com list pages on a PC, on iPhone Safari and from a
search results page, including the page clutter that comes with them.
"""

from __future__ import annotations

import socket
from datetime import datetime, timezone
from decimal import Decimal

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from kdp_autopilot.config import Settings, reset_settings_cache
from kdp_autopilot.domain.enums import BsrStore
from kdp_autopilot.db.models import Competitor, CompetitorSnapshot, Niche, ResearchSource
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import BookFormat, ScoreFactor, ScoreStatus, SourceType
from kdp_autopilot.research import bestseller_paste as paste
from kdp_autopilot.research.schemas import EvidenceInput
from kdp_autopilot.services import opportunities, research
from kdp_autopilot.services.bootstrap import bootstrap

CAPTURED = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)

DESKTOP = """\
Amazon Best Sellers
Our most popular products based on sales. Updated frequently.
Any Department
Books
Medical Books
Nursing
Best Sellers in Nursing
Top 100 Paid
Top 100 Free
#1
Synthetic NCLEX Review: Practice Questions for Labor and Delivery Nurses
Synthetic NCLEX Review: Practice Questions for Labor and Delivery Nurses
Alex Example
4.7 out of 5 stars
12,345
Paperback
$39.99
#2
Save the Cat! Synthetic Nursing Notes Pocket Guide
Jordan Sample
4.5 out of 5 stars
(842)
Spiral-bound
$24.95$29.95
#3
A Very Long Synthetic Title For A Fluids And Electrolytes Workbook That Gets Cut Short On The...
Pat Writer
3.8 out of 5 stars 57
Kindle Edition
$9.99
#4
Synthetic Pharmacology Flashcards
Cards
1 offer from $12.00
#5
Page 1 of 2
Previous page
Next page
"""

IPHONE = """\
Best Sellers in Self-Help
Top 100 Paid
#1 Synthetic Habits Handbook
Sam Writer
4.8
★★★★★
(152,345)
Hardcover
$14.99
#2
‎Delivery Room Diaries‎
Riley Author
4.4 out of 5 stars
12.3K
Kindle
$4.99
#3
Untitled Synthetic Thing
#4
Delivery Room Diaries
Riley Author
4.4 out of 5 stars
12.3K
Kindle
$4.99
#5
Synthetic Euro Book
Casey Author
4.1 out of 5 stars
88
Paperback
€12,99
"""

SEARCH = """\
1-16 of over 3,000 results for "synthetic care plans"
Results
Check each product page for other buying options.
Sponsored Ad - Synthetic Ad Book For Nurses
by Ad Person | Jan 5, 2025
4.2 out of 5 stars 310
Paperback
$19.99
FREE delivery Tue, Dec 17 on $35 of items shipped by Amazon
#1 Best Seller
in Nursing Care Planning
Synthetic Care Plans Handbook
by Morgan Author and Taylor Author | Mar 1, 2024
4.6 out of 5 stars 2,104
Paperback
$34.99$45.00
List: $45.00
FREE delivery Wed, Dec 18
More Buying Choices
$20.00 (30 used & new offers)
Kindle
$29.99
Available instantly
Synthetic Care Planning Made Simple
by Quinn Author (Author), Drew Artist (Illustrator)
4.0 out of 5 stars 51
Kindle $9.99 - $19.99
Other formats: Paperback
"""


def book(preview, rank):
    return next(b for b in preview.books if b.list_rank == rank)


# --- reading the text ------------------------------------------------------------------

def test_desktop_list_is_read():
    preview = paste.parse_bestseller_paste(DESKTOP)
    assert preview.mode == paste.MODE_BESTSELLER
    assert preview.list_name == "Best Sellers in Nursing"
    assert preview.category == "Nursing"
    assert [b.list_rank for b in preview.books] == [1, 2, 3, 4]

    first = book(preview, 1)
    assert first.title == "Synthetic NCLEX Review: Practice Questions for Labor and Delivery Nurses"
    assert first.author == "Alex Example"
    assert (first.rating, first.rating_count) == (4.7, 12345)
    assert first.book_format == BookFormat.PAPERBACK
    assert first.price_usd == Decimal("39.99")
    assert first.problems == []

    second = book(preview, 2)
    assert second.title.startswith("Save the Cat!")  # a title with an everyday word is not page clutter
    assert second.rating_count == 842
    assert second.price_usd == Decimal("24.95")  # the first (current) price, not the old one
    assert second.book_format == BookFormat.OTHER

    third = book(preview, 3)
    assert (third.rating, third.rating_count) == (3.8, 57)
    assert third.book_format == BookFormat.KINDLE
    assert any("cut the title short" in p for p in third.problems)


def test_missing_fields_stay_unknown_never_zero():
    flashcards = book(paste.parse_bestseller_paste(DESKTOP), 4)
    assert flashcards.title == "Synthetic Pharmacology Flashcards"
    assert flashcards.author is None
    assert flashcards.rating is None and flashcards.rating_count is None
    assert flashcards.price_usd is None  # "1 offer from $12.00" is a reseller offer, not the price
    assert "No star rating found" in flashcards.problems and "No price found" in flashcards.problems


def test_blocks_without_a_title_are_listed_not_invented():
    preview = paste.parse_bestseller_paste(DESKTOP)
    assert len(preview.unread) == 1
    assert preview.unread[0].label == "#5"
    assert "No title" in preview.unread[0].reason


def test_iphone_copy_is_read():
    preview = paste.parse_bestseller_paste(IPHONE)
    assert preview.category == "Self-Help"
    first = book(preview, 1)
    assert first.title == "Synthetic Habits Handbook"  # rank and title on one line
    assert (first.rating, first.rating_count) == (4.8, 152345)

    second = book(preview, 2)
    assert second.title == "Delivery Room Diaries"  # invisible marks removed
    assert second.rating_count == 12300 and second.rating_count_rounded
    assert any("rounded" in p for p in second.problems)

    third = book(preview, 3)
    assert third.rating is None and third.price_usd is None and third.book_format is None


def test_duplicate_rows_are_flagged_and_left_out_by_default():
    preview = paste.parse_bestseller_paste(IPHONE)
    dup = book(preview, 4)
    assert dup.duplicate_of == 2 and not dup.keep_by_default
    assert book(preview, 2).keep_by_default


def test_non_dollar_prices_are_left_out():
    euro = book(paste.parse_bestseller_paste(IPHONE), 5)
    assert euro.price_usd is None
    assert any("not in US dollars" in p for p in euro.problems)


def test_search_page_is_read_without_ranks():
    preview = paste.parse_bestseller_paste(SEARCH)
    assert preview.mode == paste.MODE_SEARCH  # the "#1 Best Seller" badge is not a list marker
    assert all(b.list_rank is None for b in preview.books)
    titles = [b.title for b in preview.books]
    assert titles == ["Synthetic Ad Book For Nurses", "Synthetic Care Plans Handbook",
                      "Synthetic Care Planning Made Simple"]
    ad, handbook, simple = preview.books
    assert ad.sponsored and not ad.keep_by_default
    assert handbook.author == "Morgan Author and Taylor Author"
    assert handbook.price_usd == Decimal("34.99")
    assert (handbook.rating, handbook.rating_count) == (4.6, 2104)
    assert simple.author == "Quinn Author, Drew Artist"
    assert simple.price_usd is None and any("range" in p for p in simple.problems)
    assert any("not a sales rank" in w for w in preview.warnings)


def test_overall_rank_is_read_but_category_ranks_are_not_list_markers():
    text = """Best Sellers in Nursing
#1
Synthetic Rank Book
Avery Author
4.2 out of 5 stars
310
Paperback
$15.99
Best Sellers Rank: #12,345 in Books (See Top 100 in Books)
#7 in Nursing Test Preparation
#2
Second Synthetic Book
Blake Author
"""
    preview = paste.parse_bestseller_paste(text)
    assert [b.list_rank for b in preview.books] == [1, 2]
    first = book(preview, 1)
    assert first.overall_bsr == 12345
    assert first.bsr_store == BsrStore.BOOKS
    assert book(preview, 2).overall_bsr is None and book(preview, 2).bsr_store is None


def test_kindle_store_rank_keeps_its_store():
    text = """#1
Synthetic Kindle Book
Avery Author
4.2 out of 5 stars
310
Kindle Edition
$4.99
Best Sellers Rank: #2,345 in Kindle Store (See Top 100 in Kindle Store)
"""
    preview = paste.parse_bestseller_paste(text)
    only = preview.books[0]
    assert (only.overall_bsr, only.bsr_store) == (2345, BsrStore.KINDLE_STORE)
    rows = paste.preview_rows(preview)
    assert rows[0][paste.COL_BSR_STORE] == "Kindle Store"
    items, problems, _ = paste.rows_to_inputs(rows, preview=preview, category=None, captured_at=CAPTURED)
    assert problems == []
    assert dict(items)[1].bsr_store == BsrStore.KINDLE_STORE
    rows[0][paste.COL_BSR_STORE] = "Books"  # the owner corrects the store in the table
    items, _, _ = paste.rows_to_inputs(rows, preview=preview, category=None, captured_at=CAPTURED)
    assert dict(items)[1].bsr_store == BsrStore.BOOKS


def test_review_text_is_never_taken():
    text = """#1
Synthetic Book
Robin Author
4.1 out of 5 stars
77
Paperback
$11.99
I bought this for my exam and it was the best review book I have ever used, five stars from me.
"""
    only = paste.parse_bestseller_paste(text).books[0]
    stored = " ".join(str(v) for v in vars(only).values())
    assert "best review book" not in stored


@pytest.mark.parametrize("text, message", [
    ("", "Nothing was pasted"),
    ("   \n  ", "Nothing was pasted"),
    ("Hello there\nThis is not a list", "No books were found"),
    ("#1\n#2\n#3", "no title could be read"),
])
def test_unusable_text_is_refused(text, message):
    with pytest.raises(paste.PasteError, match=message):
        paste.parse_bestseller_paste(text)


def test_huge_paste_is_refused():
    with pytest.raises(paste.PasteError, match="too long"):
        paste.parse_bestseller_paste("#1\nTitle\n" * 40_000)


def test_parse_count():
    assert paste.parse_count("152,345") == (152345, False)
    assert paste.parse_count("(88)") == (88, False)
    assert paste.parse_count("12.3K") == (12300, True)
    assert paste.parse_count("1.2M") == (1_200_000, True)
    assert paste.parse_count("many") == (None, False)


def test_reading_opens_no_network_connection(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("network used")
    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    for text in (DESKTOP, IPHONE, SEARCH):
        paste.parse_bestseller_paste(text)


# --- the checked table -----------------------------------------------------------------

def test_rows_become_inputs_with_edits():
    preview = paste.parse_bestseller_paste(DESKTOP)
    rows = paste.preview_rows(preview)
    rows[0][paste.COL_BSR] = 4321.0
    rows[3][paste.COL_KEEP] = False
    rows[1][paste.COL_RATINGS] = float("nan")  # cleared in the table
    rows[2][paste.COL_TITLE] = "A Very Long Synthetic Title, Typed In Full"
    items, problems, left_out = paste.rows_to_inputs(rows, preview=preview, category="Nursing",
                                                     captured_at=CAPTURED)
    assert problems == [] and left_out == 1
    by_row = dict(items)
    assert by_row[1].best_sellers_rank == 4321  # typed overall rank
    assert by_row[2].best_sellers_rank is None  # the list position never becomes a Best Sellers Rank
    assert by_row[2].review_count is None
    assert by_row[3].title == "A Very Long Synthetic Title, Typed In Full"
    assert by_row[1].category == "Nursing"
    assert by_row[1].notes is None  # the owner's own notes are never filled in by a paste
    assert by_row[1].import_note == "#1 on Best Sellers in Nursing, captured 2026-12-10."
    assert by_row[1].list_position == 1 and by_row[1].list_name == "Best Sellers in Nursing"
    assert by_row[2].list_position == 2
    assert by_row[1].price_usd == Decimal("39.99")


def test_bad_rows_are_reported_not_saved():
    preview = paste.parse_bestseller_paste(DESKTOP)
    rows = paste.preview_rows(preview)
    rows[0][paste.COL_STARS] = 7
    rows[1][paste.COL_TITLE] = "  "
    items, problems, _ = paste.rows_to_inputs(rows, preview=preview, category=None, captured_at=CAPTURED)
    assert {p.row for p in problems} == {1, 2}
    assert [row for row, _ in items] == [3, 4]


def test_rounded_count_note_is_kept_until_edited():
    preview = paste.parse_bestseller_paste(IPHONE)
    rows = paste.preview_rows(preview)
    items, _, _ = paste.rows_to_inputs(rows, preview=preview, category=None, captured_at=CAPTURED)
    assert "shown rounded" in dict(items)[2].import_note
    rows[1][paste.COL_RATINGS] = 12_288
    items, _, _ = paste.rows_to_inputs(rows, preview=preview, category=None, captured_at=CAPTURED)
    assert "shown rounded" not in dict(items)[2].import_note


def test_search_rows_get_a_position_note_not_a_rank():
    preview = paste.parse_bestseller_paste(SEARCH)
    items, _, _ = paste.rows_to_inputs(paste.preview_rows(preview), preview=preview, category=None,
                                       captured_at=CAPTURED)
    note = dict(items)[2].import_note
    assert note.startswith("Position 2 in pasted Amazon search results (not a sales rank)")
    assert dict(items)[2].list_position is None  # a search position is not a best-seller list place


def test_source_link_is_checked_and_cleaned():
    assert paste.clean_source_url("") is None
    assert paste.clean_source_url(
        "https://www.amazon.com/gp/bestsellers/books/282840/ref=zg_bs_nav_books_2?tag=x"
    ) == "https://www.amazon.com/gp/bestsellers/books/282840/ref=zg_bs_nav_books_2"
    assert paste.clean_source_url("m.amazon.com/gp/bestsellers") == "https://m.amazon.com/gp/bestsellers"
    for bad in ("https://www.amazon.co.uk/gp/bestsellers", "https://evil.example/amazon.com", "two words"):
        with pytest.raises(paste.PasteError):
            paste.clean_source_url(bad)


def test_quick_read_lines():
    summary = paste.summarize_books(paste.parse_bestseller_paste(DESKTOP).books)
    assert summary.books == 4 and summary.with_ratings == 3
    assert summary.beatable == 1 and summary.weak_rated == 1
    assert (summary.price_low, summary.price_high) == (Decimal("9.99"), Decimal("39.99"))
    text = " ".join(summary.lines())
    assert "Median number of ratings: 842" in text


# --- saving and scoring ----------------------------------------------------------------

def _inputs(text, edits=None):
    edits = edits or {}
    preview = paste.parse_bestseller_paste(text)
    rows = paste.preview_rows(preview)
    for row in rows:
        for key, value in edits.get(row[paste.COL_ROW], {}).items():
            row[key] = value
    items, problems, left_out = paste.rows_to_inputs(rows, preview=preview, category=preview.category,
                                                     captured_at=CAPTURED)
    assert not problems
    return preview, [item for _, item in items], left_out


def test_pasted_list_is_saved_with_one_source(session_factory):
    preview, items, left_out = _inputs(DESKTOP)
    with session_scope(session_factory) as s:
        niche_id = research.create_niche(s, "Synthetic nursing").id
        summary = research.import_pasted_list(s, niche_id, items, list_name=preview.list_name,
                                              source_url="https://www.amazon.com/gp/bestsellers/books",
                                              captured_at=CAPTURED, skipped_rows=left_out)
    assert (summary.created, summary.updated, summary.history_only) == (4, 0, 0)
    with session_scope(session_factory) as s:
        sources = s.query(ResearchSource).all()
        assert len(sources) == 1 and sources[0].source_type == SourceType.USER_PROVIDED_URL
        assert "did not visit Amazon" in sources[0].notes
        comps = research.list_competitors(s, niche_id)
        assert len(comps) == 4
        assert all(c.category == "Nursing" for c in comps)
        assert all(c.best_sellers_rank is None for c in comps)
        flash = next(c for c in comps if c.title == "Synthetic Pharmacology Flashcards")
        assert flash.price_cents is None and flash.rating is None and flash.review_count is None


def test_pasting_the_same_list_again_adds_observations_not_duplicates(session_factory):
    preview, items, _ = _inputs(DESKTOP)
    with session_scope(session_factory) as s:
        niche_id = research.create_niche(s, "Synthetic nursing").id
        research.import_pasted_list(s, niche_id, items, list_name=preview.list_name, source_url=None,
                                    captured_at=CAPTURED)
    later = datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc)
    preview2 = paste.parse_bestseller_paste(DESKTOP.replace("Alex Example", "ALEX EXAMPLE.").replace("12,345", "13,000"))
    items2, _, _ = paste.rows_to_inputs(paste.preview_rows(preview2), preview=preview2, category="Nursing",
                                        captured_at=later)
    with session_scope(session_factory) as s:
        summary = research.import_pasted_list(s, niche_id, [i for _, i in items2], list_name=preview2.list_name,
                                              source_url=None, captured_at=later)
        assert (summary.created, summary.updated) == (0, 4)
        assert s.query(Competitor).count() == 4
        assert s.query(CompetitorSnapshot).count() == 8
        top = next(c for c in research.list_competitors(s, niche_id) if c.title.startswith("Synthetic NCLEX"))
        assert top.review_count == 13000
        assert s.query(ResearchSource).filter_by(source_type=SourceType.MANUAL_ENTRY).count() == 2


def test_same_title_in_another_format_is_a_separate_book(session_factory):
    preview, items, _ = _inputs(DESKTOP)
    with session_scope(session_factory) as s:
        niche_id = research.create_niche(s, "Synthetic nursing").id
        research.import_pasted_list(s, niche_id, items[:1], list_name=None, source_url=None, captured_at=CAPTURED)
        kindle = items[0].model_copy(update={"book_format": BookFormat.KINDLE})
        summary = research.import_pasted_list(s, niche_id, [kindle], list_name=None, source_url=None,
                                              captured_at=CAPTURED)
        assert summary.created == 1


def test_empty_selection_is_refused(session_factory):
    with session_scope(session_factory) as s:
        niche_id = research.create_niche(s, "Synthetic nursing").id
        with pytest.raises(research.ResearchError, match="Tick at least one"):
            research.import_pasted_list(s, niche_id, [], list_name=None, source_url=None, captured_at=CAPTURED)


def test_list_alone_scores_competition_and_pricing_but_not_demand(session_factory):
    preview, items, _ = _inputs(DESKTOP)
    with session_scope(session_factory) as s:
        niche_id = research.create_niche(s, "Synthetic nursing").id
        research.import_pasted_list(s, niche_id, items, list_name=preview.list_name, source_url=None,
                                    captured_at=CAPTURED)
        _, result = opportunities.run_scoring(s, niche_id)
    assert result.status == ScoreStatus.INSUFFICIENT_DATA  # list positions are never used as demand
    assert result.factor(ScoreFactor.COMPETITION).evaluated
    assert result.factor(ScoreFactor.PRICING).evaluated
    assert not result.factor(ScoreFactor.READER_DEMAND).evaluated


def test_typed_overall_ranks_and_a_note_give_a_full_score(session_factory):
    # book 3 is the Kindle edition, whose rank is in the Kindle Store, so three print books get ranks
    preview, items, _ = _inputs(DESKTOP, {
        1: {paste.COL_BSR: 3000}, 2: {paste.COL_BSR: 15000}, 4: {paste.COL_BSR: 40000},
    })
    with session_scope(session_factory) as s:
        niche_id = research.create_niche(s, "Synthetic nursing").id
        research.import_pasted_list(s, niche_id, items, list_name=preview.list_name, source_url=None,
                                    captured_at=datetime.now(timezone.utc))
        research.add_evidence(s, niche_id, EvidenceInput(factor=ScoreFactor.CONTENT_GAPS, rating=4,
                                                         note="Synthetic note on gaps readers mention"))
        _, result = opportunities.run_scoring(s, niche_id)
    assert result.status == ScoreStatus.SCORED
    assert result.factor(ScoreFactor.READER_DEMAND).evaluated
    assert result.overall_score is not None


def test_kindle_and_print_ranks_are_never_mixed(session_factory):
    preview, items, _ = _inputs(DESKTOP, {
        1: {paste.COL_BSR: 3000}, 2: {paste.COL_BSR: 15000}, 3: {paste.COL_BSR: 40000},
    })
    with session_scope(session_factory) as s:
        niche_id = research.create_niche(s, "Synthetic mixed stores").id
        research.import_pasted_list(s, niche_id, items, list_name=preview.list_name, source_url=None,
                                    captured_at=datetime.now(timezone.utc))
        _, result = opportunities.run_scoring(s, niche_id)
    demand = result.factor(ScoreFactor.READER_DEMAND)
    assert not demand.evaluated and result.status == ScoreStatus.INSUFFICIENT_DATA
    assert any("in Books for at least 3" in m for m in demand.missing)
    assert any("Kindle Store" in e and "not mixed" in e for e in demand.evidence)


# --- the page --------------------------------------------------------------------------

SCRIPT = """
from kdp_autopilot.services.bootstrap import bootstrap
from kdp_autopilot.ui import research_pages
research_pages.render_market_scanner(bootstrap())
"""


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


def _page() -> AppTest:
    return AppTest.from_string(SCRIPT, default_timeout=60)


def _paste_box(at):
    return next(t for t in at.text_area if t.label == "Paste the list here")


def _save_button(at):
    return next(b for b in at.button if b.label.startswith("Save ") and b.label != "Save and sort competitors")


def test_page_creates_the_niche_from_a_pasted_list(env):
    at = _page().run()
    assert not at.exception, at.exception
    _paste_box(at).input(DESKTOP).run()
    assert not at.exception, at.exception
    assert any("Read **4 books**" in m.value for m in at.markdown)
    assert next(t for t in at.text_input if t.label == "New niche name").value == "Nursing"
    assert _save_button(at).label == "Save 4 books and score the niche"
    _save_button(at).click().run()
    assert not at.exception, at.exception
    assert any("Saved to 'Nursing'" in s.value for s in at.success)
    assert any(e.label == "About the list you pasted" for e in at.expander)
    assert any("No verdict yet" in str(e.value) for e in at.get("html"))
    assert any(m.value == "**Add this to get a verdict**" for m in at.markdown)
    with session_scope(env.session_factory) as s:
        assert [n.name for n in s.query(Niche).all()] == ["Nursing"]
        assert s.query(Competitor).count() == 4


def test_page_shows_paste_tab_first_and_refuses_bad_text(env):
    with session_scope(env.session_factory) as s:
        research.create_niche(s, "Synthetic niche")
    at = _page().run()
    assert [t.label for t in at.tabs] == ["Paste best-seller list", "Add a book", "Import CSV", "Competitors"]
    _paste_box(at).input("nothing useful here").run()
    assert not at.exception, at.exception
    assert any("No books were found" in e.value for e in at.error)


def test_page_saves_into_the_selected_niche_and_rejects_foreign_links(env):
    with session_scope(env.session_factory) as s:
        niche_id = research.create_niche(s, "Synthetic niche").id
    at = _page().run()
    _paste_box(at).input(IPHONE).run()
    link = next(t for t in at.text_input if t.label.startswith("Link to the Amazon page"))
    link.input("https://www.example.com/list").run()
    _save_button(at).click().run()
    assert any("Not an Amazon link" in e.value for e in at.error)
    with session_scope(env.session_factory) as s:
        assert s.query(Competitor).count() == 0
    link.input("").run()
    _save_button(at).click().run()
    assert not at.exception, at.exception
    with session_scope(env.session_factory) as s:
        comps = research.list_competitors(s, niche_id)
        assert len(comps) == 4  # the duplicate row is left out
        assert s.query(Niche).count() == 1
