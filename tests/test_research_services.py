import json
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from kdp_autopilot.db.models import AuditLog, Competitor, CompetitorSnapshot, NicheEvidence, ResearchSource
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import BookFormat, BsrStore, ScoreFactor, ScoreStatus, SourceType
from kdp_autopilot.research.csv_import import parse_competitor_csv
from kdp_autopilot.research.schemas import CompetitorInput, EvidenceInput, PublicSourceInput, ScoringWeights, DEFAULT_WEIGHTS
from kdp_autopilot.services import opportunities, research
from kdp_autopilot.services.opportunities import WEIGHTS_KEY
from kdp_autopilot.db.models import UserSetting
from tests.factories import csv_bytes, fake_asin


def _niche(factory, name="Synthetic niche"):
    with session_scope(factory) as s:
        return research.create_niche(s, name).id


def _actions(factory):
    with session_scope(factory) as s:
        return [a.action for a in s.scalars(select(AuditLog).order_by(AuditLog.id))]


def test_create_niche_validates_and_audits(session_factory):
    niche_id = _niche(session_factory, "Nurse planners")
    with session_scope(session_factory) as s:
        with pytest.raises(research.ResearchError, match="already exists"):
            research.create_niche(s, "  NURSE PLANNERS ")
        with pytest.raises(research.ResearchError, match="between 2 and 200"):
            research.create_niche(s, "x")
        assert [n.id for n in research.list_niches(s)] == [niche_id]
    assert "niche_created" in _actions(session_factory)


def test_manual_and_url_entries_create_sources(session_factory):
    niche_id = _niche(session_factory)
    with session_scope(session_factory) as s:
        manual = research.save_competitor(s, niche_id, CompetitorInput(title="Synthetic manual", price_usd="7.99"))
        linked = research.save_competitor(s, niche_id, CompetitorInput(
            title="Synthetic linked", amazon_url=f"https://www.amazon.com/x/dp/{fake_asin(1)}/ref=z"))
        assert manual.created and linked.created
        assert manual.competitor.research_source.source_type == SourceType.MANUAL_ENTRY
        assert linked.competitor.research_source.source_type == SourceType.USER_PROVIDED_URL
        assert linked.competitor.research_source.url == f"https://www.amazon.com/dp/{fake_asin(1)}"
        assert manual.competitor.price_cents == 799 and manual.competitor.rating is None
        assert len(manual.competitor.snapshots) == 1


def test_same_asin_records_a_new_observation_not_a_duplicate(session_factory):
    niche_id = _niche(session_factory)
    first_day = datetime(2026, 11, 1, 12, tzinfo=timezone.utc)
    with session_scope(session_factory) as s:
        research.save_competitor(s, niche_id, CompetitorInput(
            title="Synthetic", asin=fake_asin(2), author="A. Writer", price_usd="9.99", best_sellers_rank=50_000,
            captured_at=first_day))
        result = research.save_competitor(s, niche_id, CompetitorInput(
            title="Synthetic (2nd ed.)", asin=fake_asin(2), price_usd="11.99", best_sellers_rank=20_000,
            captured_at=first_day + timedelta(days=10)))
        assert not result.created and result.became_latest
        comp = result.competitor
        assert comp.title == "Synthetic (2nd ed.)" and comp.author == "A. Writer"  # blanks never erase details
        assert comp.price_cents == 1199 and comp.best_sellers_rank == 20_000
        assert [h.best_sellers_rank for h in research.competitor_history(s, comp.id)] == [50_000, 20_000]
        # an older observation is kept as history only
        older = research.save_competitor(s, niche_id, CompetitorInput(
            title="Synthetic", asin=fake_asin(2), best_sellers_rank=90_000, captured_at=first_day - timedelta(days=30)))
        assert not older.became_latest and older.competitor.best_sellers_rank == 20_000
        assert len(research.competitor_history(s, comp.id)) == 3
        assert s.scalar(select(Competitor).where(Competitor.asin == fake_asin(2))) is comp


def test_same_asin_in_another_niche_is_separate(session_factory):
    a, b = _niche(session_factory, "Niche A"), _niche(session_factory, "Niche B")
    with session_scope(session_factory) as s:
        assert research.save_competitor(s, a, CompetitorInput(title="S", asin=fake_asin(3))).created
        assert research.save_competitor(s, b, CompetitorInput(title="S", asin=fake_asin(3))).created


def test_database_refuses_duplicate_asin_in_a_niche(session_factory):
    niche_id = _niche(session_factory)
    now = datetime.now(timezone.utc)
    with pytest.raises(IntegrityError):
        with session_scope(session_factory) as s:
            for _ in range(2):
                s.add(Competitor(niche_id=niche_id, title="S", asin=fake_asin(4), currency="USD", captured_at=now))
            s.flush()


def test_csv_import_end_to_end(session_factory):
    niche_id = _niche(session_factory)
    rows = [{"title": f"Synthetic {i}", "asin": fake_asin(10 + i), "price": "12.99", "reviews": 30 * i,
             "bsr": 10_000 * i, "format": "paperback"} for i in range(1, 6)]
    rows.append({"title": "Broken", "asin": "", "price": "free", "reviews": "", "bsr": "", "format": ""})
    preview = parse_competitor_csv("synthetic.csv", csv_bytes(rows))
    with session_scope(session_factory) as s:
        summary = research.import_competitors(s, niche_id, preview)
        assert (summary.created, summary.updated, summary.skipped_rows) == (5, 0, 1)
        source = s.get(ResearchSource, summary.source_id)
        assert source.source_type == SourceType.CSV_IMPORT and "synthetic.csv" in source.notes
        assert all(c.research_source_id == source.id for c in research.list_competitors(s, niche_id))
    with session_scope(session_factory) as s:  # importing the same file again updates, never duplicates
        again = research.import_competitors(s, niche_id, preview)
        assert (again.created, again.updated) == (0, 5)
        assert len(research.list_competitors(s, niche_id)) == 5
        assert s.query(CompetitorSnapshot).count() == 10
    assert _actions(session_factory).count("competitors_imported") == 2


def test_import_without_valid_rows_is_refused(session_factory):
    niche_id = _niche(session_factory)
    preview = parse_competitor_csv("x.csv", csv_bytes([{"title": "A", "rating": "9"}]))
    with session_scope(session_factory) as s:
        with pytest.raises(research.ResearchError, match="no valid rows"):
            research.import_competitors(s, niche_id, preview)


def test_unknown_niche_is_refused(session_factory):
    with session_scope(session_factory) as s:
        with pytest.raises(research.ResearchError, match="does not exist"):
            research.save_competitor(s, 999, CompetitorInput(title="S"))


def test_search_and_filters(session_factory):
    niche_id = _niche(session_factory)
    with session_scope(session_factory) as s:
        research.save_competitor(s, niche_id, CompetitorInput(title="Cardiac Nursing Notes", book_format="kindle",
                                                              best_sellers_rank=900))
        research.save_competitor(s, niche_id, CompetitorInput(title="Pharmacology Flashcards", author="Synthetic Author",
                                                              book_format="paperback", best_sellers_rank=100))
        research.save_competitor(s, niche_id, CompetitorInput(title="Unranked Workbook"))
        assert [c.title for c in research.list_competitors(s, niche_id)] == [
            "Pharmacology Flashcards", "Cardiac Nursing Notes", "Unranked Workbook"]  # best rank first, unknown last
        assert [c.title for c in research.list_competitors(s, niche_id, search="cardiac")] == ["Cardiac Nursing Notes"]
        assert [c.title for c in research.list_competitors(s, niche_id, search="synthetic auth")] == [
            "Pharmacology Flashcards"]
        assert len(research.list_competitors(s, niche_id, book_format=BookFormat.KINDLE)) == 1


def test_edit_and_delete_competitor(session_factory):
    niche_id = _niche(session_factory)
    with session_scope(session_factory) as s:
        comp_id = research.save_competitor(s, niche_id, CompetitorInput(title="Old", price_usd="5")).competitor.id
    with session_scope(session_factory) as s:
        research.update_competitor_details(s, comp_id, title="New", author="", book_format=BookFormat.PAPERBACK,
                                           category="Nursing", page_count=120, notes="")
        comp = s.get(Competitor, comp_id)
        assert comp.title == "New" and comp.author is None and comp.price_cents == 500
    with session_scope(session_factory) as s:
        research.delete_competitor(s, comp_id)
    with session_scope(session_factory) as s:
        assert s.get(Competitor, comp_id) is None
        assert s.query(CompetitorSnapshot).count() == 0  # history goes with it
        assert s.query(ResearchSource).count() == 1  # the source record stays
        with pytest.raises(research.ResearchError):
            research.delete_competitor(s, comp_id)
    assert {"competitor_edited", "competitor_deleted"} <= set(_actions(session_factory))


def test_evidence_and_public_sources(session_factory):
    niche_id = _niche(session_factory)
    with session_scope(session_factory) as s:
        note = research.add_evidence(s, niche_id, EvidenceInput(
            factor=ScoreFactor.CONTENT_GAPS, rating=4, note="Students want rationales for each answer",
            source_url="https://example.org/forum/thread"))
        assert note.research_source.source_type == SourceType.PUBLIC_SOURCE
        research.add_public_source(s, niche_id, PublicSourceInput(url="https://example.org/trends", notes="Steady interest"))
        assert len(research.list_sources(s, niche_id)) == 2
        assert len(research.list_sources(s, niche_id, SourceType.PUBLIC_SOURCE)) == 2
        assert len(research.list_evidence(s, niche_id)) == 1
        note_id = note.id
    with session_scope(session_factory) as s:
        research.delete_evidence(s, note_id)
        assert s.query(NicheEvidence).count() == 0


def test_weights_persist_and_bad_saved_value_falls_back(session_factory):
    with session_scope(session_factory) as s:
        assert opportunities.load_weights(s).weights == DEFAULT_WEIGHTS
        custom = dict(DEFAULT_WEIGHTS) | {ScoreFactor.PRICING: 5, ScoreFactor.LONG_TERM_RELEVANCE: 10}
        opportunities.save_weights(s, ScoringWeights(weights=custom))
    with session_scope(session_factory) as s:
        assert opportunities.load_weights(s).weights[ScoreFactor.PRICING] == 5
        s.scalar(select(UserSetting).where(UserSetting.key == WEIGHTS_KEY)).value = json.dumps({"PRICING": 100})
    with session_scope(session_factory) as s:
        assert opportunities.load_weights(s).weights == DEFAULT_WEIGHTS
    assert "scoring_weights_changed" in _actions(session_factory)


def test_run_scoring_saves_result_and_history(session_factory):
    niche_id = _niche(session_factory)
    with session_scope(session_factory) as s:
        row, result = opportunities.run_scoring(s, niche_id)
        assert row.status == ScoreStatus.INSUFFICIENT_DATA and row.overall_score is None
    with session_scope(session_factory) as s:
        for i in range(6):
            research.save_competitor(s, niche_id, CompetitorInput(
                title=f"Synthetic {i}", asin=fake_asin(40 + i), price_usd="14.99", rating=4.1, review_count=80,
                best_sellers_rank=25_000, book_format="paperback"))
        for factor in (ScoreFactor.CONTENT_GAPS, ScoreFactor.PRODUCTION_FEASIBILITY, ScoreFactor.LONG_TERM_RELEVANCE):
            research.add_evidence(s, niche_id, EvidenceInput(factor=factor, rating=4, note="Synthetic research note"))
        row, result = opportunities.run_scoring(s, niche_id)
        assert row.status == ScoreStatus.SCORED and row.overall_score == result.overall_score
        assert row.weight_coverage == 1 and row.competitor_count == 6
        assert json.loads(row.weights_json)["READER_DEMAND"] == 25
    with session_scope(session_factory) as s:
        history = opportunities.score_history(s, niche_id)
        assert len(history) == 2 and history[0].status == ScoreStatus.SCORED
        loaded = opportunities.load_result(opportunities.latest_score(s, niche_id))
        assert loaded.overall_score == result.overall_score
        assert loaded.factor(ScoreFactor.READER_DEMAND).evidence
    assert _actions(session_factory).count("opportunity_scored") == 2


def test_check_constraints_on_new_tables(session_factory):
    niche_id = _niche(session_factory)
    from kdp_autopilot.db.models import OpportunityScore
    now = datetime.now(timezone.utc)
    bad_rows = [
        NicheEvidence(niche_id=niche_id, factor=ScoreFactor.PRICING, rating=9, note="x", observed_at=now),
        OpportunityScore(niche_id=niche_id, status=ScoreStatus.INSUFFICIENT_DATA, overall_score=50.0,
                         confidence="LOW", recommendation="GATHER_MORE_DATA", freshness="FRESH", weight_coverage=0.5,
                         competitor_count=0, engine_version="2.0", weights_json="{}", result_json="{}"),
        Competitor(niche_id=niche_id, title="S", currency="USD", captured_at=now, best_sellers_rank=0),
    ]
    for row in bad_rows:
        with pytest.raises(IntegrityError):
            with session_scope(session_factory) as s:
                s.add(row)
                s.flush()


# --- v0.13: re-pasting a list keeps what the owner typed -----------------------------

def test_repaste_without_rank_keeps_the_typed_rank_and_the_owner_notes(session_factory):
    niche_id = _niche(session_factory)
    first = datetime.now(timezone.utc) - timedelta(days=2)
    later = first + timedelta(days=1)
    with session_scope(session_factory) as s:
        research.save_competitor(s, niche_id, CompetitorInput(
            title="Synthetic Animal Coloring", author="Avery Author", book_format=BookFormat.PAPERBACK,
            best_sellers_rank=1234, notes="MY OWN NOTE", captured_at=first))
    with session_scope(session_factory) as s:
        research.import_pasted_list(s, niche_id, [CompetitorInput(
            title="Synthetic Animal Coloring", author="Avery Author", rating=4.5, list_position=3,
            list_name="Best Sellers in Coloring", import_note="#3 on Best Sellers in Coloring, captured.",
            captured_at=later)], list_name="Best Sellers in Coloring", source_url=None, captured_at=later)
    with session_scope(session_factory) as s:
        (book,) = research.list_competitors(s, niche_id)
        assert book.notes == "MY OWN NOTE"
        assert book.import_note.startswith("#3 on Best Sellers")
        assert book.best_sellers_rank == 1234  # a paste with no rank leaves the typed rank alone
        assert book.bsr_store == BsrStore.BOOKS
        assert book.list_position == 3 and book.list_name == "Best Sellers in Coloring"
        assert book.rating == 4.5
        latest = max(book.snapshots, key=lambda x: x.captured_at)
        assert latest.list_position == 3 and latest.best_sellers_rank is None  # the history shows what was seen


def test_kindle_and_books_ranks_keep_their_store(session_factory):
    niche_id = _niche(session_factory)
    with session_scope(session_factory) as s:
        research.save_competitor(s, niche_id, CompetitorInput(
            title="Synthetic Kindle Book", book_format=BookFormat.KINDLE, best_sellers_rank=900))
        research.save_competitor(s, niche_id, CompetitorInput(
            title="Synthetic Paper Book", book_format=BookFormat.PAPERBACK, best_sellers_rank=900,
            bsr_store=BsrStore.KINDLE_STORE))
    with session_scope(session_factory) as s:
        stores = {c.title: c.bsr_store for c in research.list_competitors(s, niche_id)}
    assert stores == {"Synthetic Kindle Book": BsrStore.KINDLE_STORE, "Synthetic Paper Book": BsrStore.KINDLE_STORE}
