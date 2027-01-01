"""Phase C: competitor classes (direct, related, indirect, unrelated) from the owner's planned book."""

import sqlite3

import pytest
from sqlalchemy import text

from kdp_autopilot.db.migrations import LATEST_VERSION, upgrade_database
from kdp_autopilot.db.models import Competitor
from kdp_autopilot.db.session import create_db_engine, session_scope
from kdp_autopilot.domain.enums import Relevance, RelevanceSource
from kdp_autopilot.research.classify import NicheProfile, classify
from kdp_autopilot.research.schemas import CompetitorInput
from kdp_autopilot.services import research
from tests.factories import fake_asin

ANIMALS = NicheProfile("coloring book", "animals", "kids", niche_name="Animal coloring for kids")


@pytest.mark.parametrize("title, category, expected", [
    ("Cute Animals Coloring Book for Kids Ages 4-8", None, Relevance.DIRECT),
    ("Big Cats: A Colouring Book for Toddlers", None, Relevance.DIRECT),  # British spelling, cats are animals
    ("Ocean Creatures Coloring Pages", None, Relevance.DIRECT),
    ("Mandala Coloring Book: Stress Relief Patterns", None, Relevance.RELATED),  # same kind, other subject
    ("Animal Coloring Book for Adults", None, Relevance.RELATED),  # same kind and subject, other audience
    ("Farm Animals Sticker Book", None, Relevance.INDIRECT),  # same subject, other kind
    ("Wild Kratts Stories", None, Relevance.UNRELATED),
    ("NCLEX-RN Review Made Incredibly Easy", None, Relevance.UNRELATED),
    ("Unicorns", "Children's Coloring Books", Relevance.RELATED),  # the kind comes from the store category
])
def test_animal_coloring_examples(title, category, expected):
    result = classify(ANIMALS, title, category)
    assert result is not None and result.relevance == expected, result


def test_reasons_say_what_was_found_and_where():
    direct = classify(ANIMALS, "Big Cats: A Colouring Book for Toddlers")
    assert "'cat' in its title" in direct.reason and "coloring book" in direct.reason
    related = classify(ANIMALS, "Unicorns", "Children's Coloring Books")
    assert "in its category" in related.reason and "no word for animals" in related.reason
    adults = classify(ANIMALS, "Animal Coloring Book for Adults")
    assert "written for adults" in adults.reason and "for kids" in adults.reason
    assert len(classify(ANIMALS, "x " * 400).reason) <= 300


def test_the_niche_name_used_as_a_category_is_not_evidence():
    result = classify(ANIMALS, "Wild Kratts Stories", "Animal coloring for kids")
    assert result.relevance == Relevance.UNRELATED


def test_other_kinds_and_unknown_words():
    nclex = NicheProfile("practice questions workbook", "nursing, NCLEX")
    assert classify(nclex, "NCLEX-RN Practice Questions 2026").relevance == Relevance.DIRECT
    assert classify(nclex, "Nursing Drug Handbook").relevance == Relevance.INDIRECT
    own = NicheProfile("cross stitch pattern book", "birds")
    assert classify(own, "Garden Birds Cross Stitch Patterns").relevance == Relevance.DIRECT
    assert classify(own, "Cross Stitch for Beginners").relevance == Relevance.RELATED
    keywords = NicheProfile("journal", None, keywords="gratitude, mindfulness")
    assert classify(keywords, "Daily Gratitude Journal for Women").relevance == Relevance.DIRECT
    assert classify(NicheProfile(), "Anything") is None
    assert classify(NicheProfile(audience="kids"), "Anything") is None  # an audience alone sorts nothing


def _comp(s, niche_id, i, title, category=None):
    return research.save_competitor(s, niche_id, CompetitorInput(title=title, asin=fake_asin(500 + i),
                                                                 category=category)).competitor


def test_books_are_sorted_when_saved_and_when_the_niche_is_described(session_factory):
    with session_scope(session_factory) as s:
        nid = research.create_niche(s, "Synthetic animal coloring").id
        before = _comp(s, nid, 1, "Cute Animals Coloring Book for Kids")
        assert before.relevance is None  # nothing to compare with yet
        summary = research.update_niche_profile(s, nid, product_type="coloring book", subject="animals",
                                                audience="kids", keywords=None)
        assert summary.counts[Relevance.DIRECT] == 1
        assert before.relevance == Relevance.DIRECT and before.relevance_source == RelevanceSource.AUTO
        later = _comp(s, nid, 2, "Mandala Coloring Book")
        assert later.relevance == Relevance.RELATED
        assert "1 direct, 1 related, 0 indirect, 0 unrelated" in research.classify_niche(s, nid).line()


def test_the_owner_choice_is_never_overwritten(session_factory):
    with session_scope(session_factory) as s:
        nid = research.create_niche(s, "Synthetic owner choice", product_type="coloring book", subject="animals").id
        book = _comp(s, nid, 3, "Wild Kratts Stories")
        assert book.relevance == Relevance.UNRELATED
        research.set_competitor_relevance(s, book.id, Relevance.DIRECT)
        research.update_niche_profile(s, nid, product_type="puzzle book", subject="ocean", audience=None,
                                      keywords=None)
        summary = research.classify_niche(s, nid)
        assert book.relevance == Relevance.DIRECT and book.relevance_source == RelevanceSource.OWNER
        assert summary.kept_by_owner == 1 and "set by you" in summary.line()
        # a new observation of the same book keeps the owner's class too
        research.save_competitor(s, nid, CompetitorInput(title="Wild Kratts Stories", asin=fake_asin(503),
                                                         price_usd="9.99"))
        assert book.relevance == Relevance.DIRECT
        research.set_competitor_relevance(s, book.id, None)  # hand it back to the app
        assert book.relevance == Relevance.UNRELATED and book.relevance_source == RelevanceSource.AUTO


def test_unrelated_books_are_kept_and_can_be_filtered(session_factory):
    with session_scope(session_factory) as s:
        nid = research.create_niche(s, "Synthetic filter", product_type="coloring book", subject="animals").id
        _comp(s, nid, 4, "Animal Coloring Book")
        _comp(s, nid, 5, "A Novel About Something Else")
        assert len(research.list_competitors(s, nid)) == 2
        assert [c.title for c in research.list_competitors(s, nid, relevance=Relevance.UNRELATED)] == [
            "A Novel About Something Else"]


def test_profile_fields_are_checked(session_factory):
    with session_scope(session_factory) as s:
        nid = research.create_niche(s, "Synthetic limits").id
        with pytest.raises(research.ResearchError, match="Kind of book must be 100"):
            research.update_niche_profile(s, nid, product_type="x" * 101, subject=None, audience=None, keywords=None)


def _make_v12_database(path, settings):
    from tests.phase_db import make_like_v12
    engine = create_db_engine(path)
    upgrade_database(engine, path, settings.backup_dir)
    engine.dispose()
    with sqlite3.connect(path) as con:
        make_like_v12(con)
        con.execute("INSERT INTO niches (id, name, marketplace, created_at, updated_at) "
                    "VALUES (1, 'v12 niche', 'amazon.com', '2026-12-01', '2026-12-01')")
        con.execute("INSERT INTO competitors (id, niche_id, title, currency, captured_at, created_at, updated_at) "
                    "VALUES (1, 1, 'Old book', 'USD', '2026-12-10 00:00:00', '2026-12-10', '2026-12-10')")


def test_upgrade_v12_to_v13_keeps_books_unsorted(tmp_path, settings):
    db = tmp_path / "v12.db"
    _make_v12_database(db, settings)
    engine = create_db_engine(db)
    result = upgrade_database(engine, db, tmp_path / "backups")
    assert LATEST_VERSION == 20 and result.from_version == 12 and result.applied == (13, 14, 15, 16, 17, 18, 19, 20)
    with engine.connect() as conn:
        assert conn.execute(text("SELECT title, relevance, relevance_source FROM competitors")).one() == (
            "Old book", None, None)
        assert conn.execute(text("SELECT product_type FROM niches")).scalar() is None
    engine.dispose()


def test_v12_upgrade_matches_a_fresh_database(tmp_path, settings):
    from tests.test_migrations import _describe
    db = tmp_path / "v12.db"
    _make_v12_database(db, settings)
    upgraded = create_db_engine(db)
    upgrade_database(upgraded, db, tmp_path / "backups")
    fresh_path = tmp_path / "fresh.db"
    fresh = create_db_engine(fresh_path)
    upgrade_database(fresh, fresh_path, tmp_path / "b2")
    assert _describe(upgraded) == _describe(fresh)
    upgraded.dispose()
    fresh.dispose()
