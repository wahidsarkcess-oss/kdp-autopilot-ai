""""Make another like this" (the next book of a series) and the copy-ready KDP form fields (synthetic data)."""

from __future__ import annotations

import random

import pytest
from sqlalchemy import select
from streamlit.testing.v1 import AppTest

from kdp_autopilot.db.models import AuditLog, UserSetting
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import AIDisclosure, PaperType
from kdp_autopilot.listing.coloring import ColoringListingData
from kdp_autopilot.makers.kinds import JOURNAL, PUZZLE
from kdp_autopilot.services import coloring as cs
from kdp_autopilot.services import coloring_publishing as cp
from tests import coloring_flow as cf
from tests import kdp_flow as kf
from tests.test_kdp_ui import MANAGER, env, run, texts  # noqa: F401  (env is a fixture)
from tests.test_quality_ui import widget
from tests.page_flow import look_through


# --- titles -----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("title, expected", [
    ("Calm Mandalas", "Calm Mandalas, Volume 2"),
    ("Calm Mandalas, Volume 2", "Calm Mandalas, Volume 3"),
    ("Calm Mandalas Vol. 9", "Calm Mandalas Vol. 10"),
    ("Calm Mandalas vol 3", "Calm Mandalas vol 4"),
    ("  Spaced   title  ", "Spaced title, Volume 2"),
])
def test_next_volume_title(title, expected):
    assert cs.next_volume_title(title) == expected


def test_next_volume_title_stays_within_the_title_limit():
    assert len(cs.next_volume_title("x" * 200)) == 200


# --- making the next book ---------------------------------------------------------------------------------------

def test_make_another_keeps_the_settings_and_draws_new_pages(env):
    root = env.settings.resolved_data_dir
    source_id = cf.built_book(env.session_factory, root, designs=6)
    with session_scope(env.session_factory) as s:
        source = cs.get_book(s, source_id)
        cs.update_details(s, source, title=source.title, subtitle="Relaxing patterns", author=source.author,
                          level="detailed", trim_key=source.trim_key, paper=PaperType.BW_CREAM,
                          back_text="My own back cover words.")
        cs.set_cover(s, source, palette="pastel" if "pastel" in cs.PALETTES else source.cover_palette)
        new = cs.make_another(s, source, title=cs.next_volume_title(source.title), subtitle="More patterns",
                              trim_key="8x10", designs=8, rng=random.Random(99))
        assert new.id != source.id and new.kind == "coloring" and new.title == "Calm Patterns, Volume 2"
        assert new.subtitle == "More patterns" and new.author == source.author and new.paper == PaperType.BW_CREAM
        assert cs.styles_of(new) == cs.styles_of(source) and new.level == "detailed" and new.trim_key == "8x10"
        assert (new.cover_style, new.cover_palette, new.back_text) == (source.cover_style, source.cover_palette,
                                                                       "My own back cover words.")
        assert len(cs.pages_of(new)) == 8 and new.built_at is None  # files are made again by the owner
        assert {p.seed for p in cs.pages_of(new)}.isdisjoint({p.seed for p in cs.pages_of(source)})
        assert cs.based_on(s, new.id).id == source.id and cs.based_on(s, source.id) is None
        entry = s.scalars(select(AuditLog).where(AuditLog.action.like("%book_made_from"))).one()
        assert source_id in entry.details


def test_make_another_puzzle_book_keeps_the_word_lists(env):
    with session_scope(env.session_factory) as s:
        source = cs.create_book(s, kind=PUZZLE, title="Word Fun", author="Test Author", styles=["word_search"],
                                designs=3, themes=["animals"], custom_words=["MAPLE", "CEDAR", "BIRCH", "ASPEN", "ALDER", "LARCH"],
                                rng=random.Random(1))
        new = cs.make_another(s, source, title="Word Fun, Volume 2", rng=random.Random(2))
        assert new.kind == PUZZLE and cs.options_of(new) == cs.options_of(source)
        assert len(cs.pages_of(new)) == 3


def test_make_another_journal_keeps_its_page_types(env):
    with session_scope(env.session_factory) as s:
        source = cs.create_book(s, kind=JOURNAL, title="Daily Notes", author="Test Author", rng=random.Random(1))
        new = cs.make_another(s, source, title="Daily Notes, Volume 2", rng=random.Random(2))
        assert new.kind == JOURNAL and cs.styles_of(new) == cs.styles_of(source)


def test_make_another_checks_the_new_values(env):
    root = env.settings.resolved_data_dir
    source_id = cf.built_book(env.session_factory, root)
    with session_scope(env.session_factory) as s:
        with pytest.raises(cs.ColoringError):
            cs.make_another(s, cs.get_book(s, source_id), title="   ")
        with pytest.raises(cs.ColoringError):
            cs.make_another(s, cs.get_book(s, source_id), title="Too many", designs=10_000)


def test_deleting_a_book_forgets_its_series_link(env):
    root = env.settings.resolved_data_dir
    source_id = cf.built_book(env.session_factory, root)
    with session_scope(env.session_factory) as s:
        new_id = cs.make_another(s, cs.get_book(s, source_id), title="Next one").id
    with session_scope(env.session_factory) as s:
        cs.delete_book(s, cs.get_book(s, source_id), root)
    with session_scope(env.session_factory) as s:
        assert cs.based_on(s, new_id) is None  # the earlier book is gone; the new one stays
        cs.delete_book(s, cs.get_book(s, new_id), root)
    with session_scope(env.session_factory) as s:
        assert s.scalar(select(UserSetting).where(UserSetting.key == cs.BASED_ON_KEY + new_id)) is None


# --- the next book's listing ------------------------------------------------------------------------------------

def test_next_book_listing_starts_from_the_earlier_listing(env):
    root = env.settings.resolved_data_dir
    source_id = cf.built_book(env.session_factory, root)
    data = cf.good_listing(env.session_factory, root, source_id, keywords=["calm patterns", "adult coloring"],
                           categories=["Crafts > Coloring Books for Grown-Ups"], paperback_price=9.99,
                           reading_age_min=12, reading_age_max=99)
    cf.save_listing(env.session_factory, root, source_id, data)
    with session_scope(env.session_factory) as s:
        new = cs.make_another(s, cs.get_book(s, source_id), title="Calm Patterns, Volume 2", designs=6)
        cs.build_files(s, new, root)
        new_id = new.id
    with session_scope(env.session_factory) as s:
        draft = cp.draft_for(s, new_id, root)
    listing = draft.listing
    assert listing.title == "Calm Patterns, Volume 2"
    assert listing.keywords == ["calm patterns", "adult coloring"]
    assert listing.categories == ["Crafts > Coloring Books for Grown-Ups"]
    assert (listing.reading_age_min, listing.reading_age_max) == (12, 99)
    assert listing.paperback_price == 9.99
    assert "6 designs" in listing.description  # drafted from the new book, not copied
    assert draft.notes[0].startswith("Keywords, categories, reading age and price come from 'Calm Patterns'")
    assert not listing.rights_checklist and not listing.description_confirmed  # the owner ticks these again


def test_next_book_price_is_raised_to_the_new_minimum(env):
    root = env.settings.resolved_data_dir
    source_id = cf.built_book(env.session_factory, root, designs=2)
    cf.save_listing(env.session_factory, root, source_id)
    with session_scope(env.session_factory) as s:
        row = cp.latest_listing(s, source_id)
        earlier = cp.listing_data(row).paperback_price
        new = cs.make_another(s, cs.get_book(s, source_id), title="Big one", designs=100)
        cs.build_files(s, new, root)
        facts = cp.facts_for(s, new, root)
        minimum = cp.lst.load_rules(s)
        from kdp_autopilot.listing.rules import minimum_paperback_price
        minimum = minimum_paperback_price(minimum, facts.paper, facts.page_count, trim=facts.trim_key)
        draft = cp.draft_for(s, new.id, root)
    assert draft.listing.paperback_price == round(max(earlier, minimum), 2)
    if earlier < minimum:
        assert "raised to KDP's minimum" in draft.notes[0]


def test_a_book_without_an_earlier_listing_gets_the_usual_draft(env):
    root = env.settings.resolved_data_dir
    source_id = cf.built_book(env.session_factory, root)
    with session_scope(env.session_factory) as s:
        new = cs.make_another(s, cs.get_book(s, source_id), title="Second")
        cs.build_files(s, new, root)
        draft = cp.draft_for(s, new.id, root)
    assert not any("come from" in n for n in draft.notes)


# --- the KDP form, ready to copy --------------------------------------------------------------------------------

def _listing(**changes) -> ColoringListingData:
    base = dict(title="Calm Patterns", subtitle="Relaxing designs", author="Mary Ann Smith",
                description="<p>30 designs &amp; more.</p><p><b>Inside:</b></p><ul><li>Big shapes</li>"
                            "<li>One per page</li></ul>",
                keywords=["calm", "", "mandala"], categories=["Crafts > Coloring"], paperback_price=7.99,
                sell_kindle=False, ai_text=AIDisclosure.NONE, ai_images=AIDisclosure.NONE)
    base.update(changes)
    return ColoringListingData(**base)


SNAPSHOT = {"book_kind": "coloring_book", "paperback": {"trim": "8.5x11", "paper": "BW_WHITE", "pages": 64}}


def test_kdp_fields_follow_the_form_and_hold_the_approved_values():
    fields = cp.kdp_form_fields(_listing(), SNAPSHOT)
    labels = [f.label for f in fields]
    assert labels[:7] == ["Language", "Book title", "Subtitle", "Author: first name", "Author: last name",
                          "Description (plain text)", "Description (with formatting tags)"]
    value = {f.label: f.value for f in fields}
    assert (value["Author: first name"], value["Author: last name"]) == ("Mary Ann", "Smith")
    assert value["Description (plain text)"] == "30 designs & more.\nInside:\n• Big shapes\n• One per page"
    assert value["Keyword 1"] == "calm" and value["Keyword 2"] == "mandala" and "Keyword 3" not in value
    assert value["Category 1"] == "Crafts > Coloring"
    assert value["Trim size"] == "8.5 x 11 in" and value["Bleed"] == "No bleed"
    assert value["Manuscript"] == "paperback-interior.pdf (64 pages)"
    assert value["Low-content book"] == "Leave unticked" and value["List price (USD)"] == "7.99"
    sections = list(dict.fromkeys(f.section for f in fields))
    assert sections == ["1. Paperback details", "2. Paperback content", "3. Rights and pricing"]
    assert all(f.value for f in fields)  # empty boxes are left out


def test_kdp_fields_for_a_journal_and_edge_cases():
    journal = {**SNAPSHOT, "book_kind": "journal_book"} if "journal_book" in cp.KIND_OF_BOOK_KIND else None
    if journal:
        value = {f.label: f.value for f in cp.kdp_form_fields(_listing(), journal)}
        assert value["Low-content book"] == "Tick it"
    assert cp.kdp_form_fields(None, SNAPSHOT) == []
    assert cp.split_author("Prince") == ("Prince", "") and cp.split_author("") == ("", "")
    value = {f.label: f.value for f in cp.kdp_form_fields(_listing(subtitle=None, paperback_isbn="9780306406157"),
                                                         SNAPSHOT)}
    assert "Subtitle" not in value and value["ISBN"] == "9780306406157"


def test_publishing_manager_shows_the_fields_to_copy_after_approval(env):
    root = env.settings.resolved_data_dir
    book = cf.ready_book(env.session_factory, root)
    token = kf.owner_token(env.session_factory)
    look_through(env.session_factory, root, book["book"], token)
    kf.fresh(env.session_factory, token)
    with session_scope(env.session_factory) as s:
        cp.approve(s, book["book"], token, root)
    at = AppTest.from_string(MANAGER, default_timeout=120)
    from kdp_autopilot.ui.kdp_pages import TOKEN_KEY
    at.session_state[TOKEN_KEY] = token
    at.run()
    assert not at.exception, at.exception
    assert "Enter on KDP" in texts(at)
    boxes = [c.value for c in at.code]
    assert "Calm Patterns" in boxes and "No bleed" in boxes
    assert any(b.startswith("4 designs to color") for b in boxes)  # the plain-text description


def test_fields_to_copy_are_not_shown_before_approval(env):
    root = env.settings.resolved_data_dir
    cf.ready_book(env.session_factory, root)
    at = run(MANAGER)
    assert "Enter on KDP" not in texts(at) and not at.code


# --- the button on the book pages -------------------------------------------------------------------------------

COLORING = """
from kdp_autopilot.services.bootstrap import bootstrap
from kdp_autopilot.ui import coloring_page
coloring_page.render_coloring_book(bootstrap())
"""

PUZZLES = """
from kdp_autopilot.services.bootstrap import bootstrap
from kdp_autopilot.ui import maker_pages
maker_pages.render_puzzle_book(bootstrap())
"""


def test_coloring_page_makes_the_next_book_and_opens_it(env):
    root = env.settings.resolved_data_dir
    source_id = cf.built_book(env.session_factory, root)
    at = run(COLORING)
    assert widget(at.text_input, "Title of the new book").value == "Calm Patterns, Volume 2"
    [b for b in at.number_input if b.label == "Number of designs"][-1].set_value(5)  # the one in the new panel
    next(b for b in at.button if b.label == "Make the new book").click().run()
    assert not at.exception, at.exception
    with session_scope(env.session_factory) as s:
        books = cs.list_books(s, "coloring")
        new = next(b for b in books if b.id != source_id)
        assert new.title == "Calm Patterns, Volume 2" and len(cs.pages_of(new)) == 5
        new_id = new.id
    assert widget(at.selectbox, "Coloring book").value == new_id
    assert any("'Calm Patterns, Volume 2' made with 5 new designs" in m.value for m in at.success)


def test_puzzle_page_offers_the_next_book_too(env):
    with session_scope(env.session_factory) as s:
        cs.create_book(s, kind=PUZZLE, title="Word Fun", author="Test Author", designs=2, rng=random.Random(1))
    at = run(PUZZLES)
    assert widget(at.text_input, "Title of the new book").value == "Word Fun, Volume 2"
    assert any(n.label == "Number of puzzles" for n in at.number_input)
