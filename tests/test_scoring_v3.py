"""Phase D: scoring engine 3.0 (classes, rank stores, concentration, indicators, feasibility hints)."""

import json
from datetime import datetime, timedelta, timezone

from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import BookFormat, BsrStore, Confidence, Relevance, ScoreFactor, ScoreStatus
from kdp_autopilot.research.feasibility import feasibility_hints
from kdp_autopilot.research.schemas import CompetitorInput, EvidenceInput
from kdp_autopilot.research.scoring import (
    ENGINE_VERSION,
    CompetitorObservation,
    EvidenceItem,
    OpportunityResult,
    score_opportunity,
    weighted_median,
)
from kdp_autopilot.services import opportunities, research
from tests.factories import fake_asin

NOW = datetime(2026, 12, 16, tzinfo=timezone.utc)


def obs(i, relevance=None, *, reviews=100, rank=20_000, store=BsrStore.BOOKS, price=1499, **kw):
    return CompetitorObservation(
        title=f"Synthetic {i}", captured_at=NOW - timedelta(days=1), book_format=BookFormat.PAPERBACK,
        price_cents=price, rating=4.3, review_count=reviews, best_sellers_rank=rank,
        bsr_store=store if rank else None, relevance=relevance, **kw)


def notes():
    return [EvidenceItem(f, 4, "Synthetic note", NOW - timedelta(days=1))
            for f in (ScoreFactor.CONTENT_GAPS, ScoreFactor.PRODUCTION_FEASIBILITY, ScoreFactor.LONG_TERM_RELEVANCE)]


def test_weighted_median():
    assert weighted_median([(1, 1), (2, 1), (3, 1), (4, 1)]) == 2.5
    assert weighted_median([(10, 1), (20, 1), (1000, 0.5)]) == 20
    assert weighted_median([(10, 0.5), (20, 0.5), (30, 1)]) == 25


def test_only_direct_and_related_books_are_measured():
    comps = [obs(i, Relevance.DIRECT, reviews=40) for i in range(3)] + [
        obs(10 + i, Relevance.UNRELATED, reviews=5000, rank=500) for i in range(5)]
    result = score_opportunity(comps, notes(), now=NOW)
    competition = result.factor(ScoreFactor.COMPETITION)
    assert "Median review count 40 across 3 direct and 0 related" in competition.evidence[0]
    assert "Median Best Sellers Rank in Books 20,000" in result.factor(ScoreFactor.READER_DEMAND).evidence[0]
    assert result.engine_version == ENGINE_VERSION == "3.0"
    assert result.scored_books == 3 and result.market_relevance == 0.375 and result.direct_share == 0.375
    assert any("5 indirect or unrelated book(s) are shown but not scored" in r for r in result.reasons)
    assert any("mostly other kinds of books" in r for r in result.reasons)


def test_related_books_count_half():
    comps = [obs(1, Relevance.DIRECT, reviews=10), obs(2, Relevance.DIRECT, reviews=20),
             obs(3, Relevance.RELATED, reviews=3000), obs(4, Relevance.RELATED, reviews=3000)]
    competition = score_opportunity(comps, notes(), now=NOW).factor(ScoreFactor.COMPETITION)
    # weights 1, 1, 0.5, 0.5: half of the weight (1.5) is passed at the second direct book
    assert "Median review count 20 across 2 direct and 2 related" in competition.evidence[0]


def test_too_few_competing_books_is_insufficient_even_with_unrelated_data():
    comps = [obs(1, Relevance.DIRECT), obs(2, Relevance.INDIRECT), obs(3, Relevance.UNRELATED),
             obs(4, Relevance.UNRELATED)]
    result = score_opportunity(comps, notes(), now=NOW)
    assert result.status == ScoreStatus.INSUFFICIENT_DATA and result.overall_score is None
    assert any("Only 1 direct or related competitor(s) have market data" in r for r in result.reasons)


def test_unsorted_lists_score_every_book_as_before():
    comps = [obs(i, reviews=100) for i in range(4)]
    result = score_opportunity(comps, notes(), now=NOW)
    assert result.status == ScoreStatus.SCORED and result.scored_books == 4 and result.market_relevance is None
    assert any("not sorted into direct and related" in r for r in result.reasons)
    assert "across 4 competitors" in result.factor(ScoreFactor.COMPETITION).evidence[0]


def test_rank_stores_are_scored_apart():
    comps = [obs(i, rank=5_000, store=BsrStore.KINDLE_STORE) for i in range(2)] + [
        obs(5 + i, rank=200_000, store=BsrStore.BOOKS) for i in range(3)]
    demand = score_opportunity(comps, notes(), now=NOW).factor(ScoreFactor.READER_DEMAND)
    assert "Median Best Sellers Rank in Books 200,000" in demand.evidence[0]
    assert any("2 rank(s) in Kindle Store (median 5,000) are kept apart" in e for e in demand.evidence)


def test_older_data_without_a_store_still_scores():
    comps = [obs(i, store=None) for i in range(3)]
    demand = score_opportunity(comps, notes(), now=NOW).factor(ScoreFactor.READER_DEMAND)
    assert demand.evaluated and "Median Best Sellers Rank 20,000 across 3" in demand.evidence[0]


def test_direct_concentration_moves_competition():
    crowded = [obs(i, Relevance.DIRECT) for i in range(4)]
    open_ = [obs(1, Relevance.DIRECT), obs(2, Relevance.RELATED), obs(3, Relevance.RELATED), obs(4, Relevance.RELATED),
             obs(5, Relevance.RELATED)]
    c = score_opportunity(crowded, notes(), now=NOW).factor(ScoreFactor.COMPETITION)
    o = score_opportunity(open_, notes(), now=NOW).factor(ScoreFactor.COMPETITION)
    assert any("crowded" in e for e in c.evidence) and any("Only 20%" in e for e in o.evidence)
    assert o.score - c.score == 10


def test_competition_level_and_demand_indicators():
    comps = [obs(i, Relevance.DIRECT, reviews=30, rank=8_000, list_position=i + 1, review_gain=30, gain_days=30)
             for i in range(3)]
    result = score_opportunity(comps, notes(), now=NOW)
    assert result.competition_level == "LOW"
    text = " | ".join(result.demand_indicators)
    assert "Best Sellers Rank known for 3 of 3 competing books (Books)" in text
    assert "3 competing book(s) rank inside the top 10,000" in text
    assert "the highest at #1" in text
    assert "median of 30 ratings a month" in text and "not how many books sell" in text
    heavy = score_opportunity([obs(i, Relevance.DIRECT, reviews=5000) for i in range(3)], notes(), now=NOW)
    assert heavy.competition_level == "HIGH"


def test_low_market_relevance_lowers_confidence():
    close = [obs(i, Relevance.DIRECT) for i in range(10)]
    far = close + [obs(20 + i, Relevance.UNRELATED) for i in range(20)]
    assert score_opportunity(close, notes(), now=NOW).confidence == Confidence.HIGH
    assert score_opportunity(far, notes(), now=NOW).confidence == Confidence.MEDIUM


def test_feasibility_hints():
    assert "not animals" in feasibility_hints("coloring book", "animals")[0]
    assert "can make these pages" in feasibility_hints("colouring book", "mandalas")[0]
    assert "word searches" in feasibility_hints("puzzle book", "animals")[0]
    assert "only" in feasibility_hints("crossword puzzle book", None)[0]
    assert "lined, dotted" in feasibility_hints("gratitude journal", None)[0]
    assert "does not draw illustrations" in feasibility_hints("picture book", "bedtime")[0]
    assert feasibility_hints(None, "animals") == [] and feasibility_hints("knitting patterns", None) == []
    result = score_opportunity([obs(i) for i in range(3)], [], now=NOW,
                               feasibility_hints=feasibility_hints("coloring book", "dinosaurs"))
    feasibility = result.factor(ScoreFactor.PRODUCTION_FEASIBILITY)
    assert not feasibility.evaluated  # a hint is context, never a score
    assert any("Context (not scored)" in e and "not dinosaurs" in e for e in feasibility.evidence)


def test_engine_2_results_still_load():
    v3 = score_opportunity([obs(i) for i in range(3)], notes(), now=NOW).to_dict()
    for key in ("competition_level", "demand_indicators", "market_relevance", "direct_share", "scored_books",
                "engine_version"):
        v3.pop(key)
    old = OpportunityResult.from_dict(json.loads(json.dumps(v3)))
    assert old.engine_version == "2.0" and old.competition_level is None and old.demand_indicators == []
    assert OpportunityResult.from_dict(score_opportunity([obs(i) for i in range(3)], notes(), now=NOW)
                                       .to_dict()).competition_level is not None


def test_run_scoring_uses_classes_history_and_hints(session_factory):
    with session_scope(session_factory) as s:
        nid = research.create_niche(s, "Synthetic dino coloring", product_type="coloring book",
                                    subject="dinosaurs").id
        titles = ["Dinosaur Coloring Book for Kids", "Dino Coloring Pages", "T-Rex Coloring Book",
                  "Cooking for Beginners"]
        for day, reviews in ((0, 100), (30, 130)):
            for i, title in enumerate(titles):
                research.save_competitor(s, nid, CompetitorInput(
                    title=title, asin=fake_asin(900 + i), review_count=reviews, rating=4.5, price_usd="9.99",
                    best_sellers_rank=50_000, book_format="paperback",
                    captured_at=NOW - timedelta(days=40 - day)))
        research.add_evidence(s, nid, EvidenceInput(factor=ScoreFactor.CONTENT_GAPS, rating=4, note="Synthetic gap"))
        _, result = opportunities.run_scoring(s, nid, now=NOW)
    assert result.status == ScoreStatus.SCORED
    assert result.direct_share == 0.75 and result.scored_books == 3
    assert any("30 ratings a month" in line for line in result.demand_indicators)
    assert any("not dinosaurs" in e for e in result.factor(ScoreFactor.PRODUCTION_FEASIBILITY).evidence)
