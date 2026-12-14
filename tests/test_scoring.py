import json
from datetime import timedelta

import pytest

from kdp_autopilot.domain.enums import (
    BookFormat,
    Confidence,
    Freshness,
    Recommendation,
    ScoreFactor,
    ScoreStatus,
)
from kdp_autopilot.research.schemas import DEFAULT_WEIGHTS, ScoringWeights
from kdp_autopilot.research.scoring import (
    BSR_FLOOR,
    DISCLAIMER,
    CompetitorObservation,
    OpportunityResult,
    bsr_score,
    owner_score,
    price_score,
    review_score,
    score_opportunity,
)
from tests.factories import ALL_OWNER_NOTES, NOW, notes, observations


def test_band_helpers():
    assert bsr_score(1_500) == 100 and bsr_score(10_000) == 90 and bsr_score(2_000_000) == BSR_FLOOR
    assert review_score(10) == 95 and review_score(150) == 65 and review_score(10_000) == 10
    assert price_score(999, BookFormat.KINDLE) == 90 and price_score(99, BookFormat.KINDLE) == 20
    assert price_score(1999, BookFormat.PAPERBACK) == 90 and price_score(1999, None) == 90
    assert owner_score([]) is None
    assert owner_score(notes((ScoreFactor.CONTENT_GAPS, 1))) == 0
    assert owner_score(notes((ScoreFactor.CONTENT_GAPS, 5), (ScoreFactor.CONTENT_GAPS, 3))) == 75


def test_no_data_is_insufficient_and_has_no_score():
    result = score_opportunity([], [], now=NOW)
    assert result.status == ScoreStatus.INSUFFICIENT_DATA
    assert result.overall_score is None
    assert result.recommendation == Recommendation.GATHER_MORE_DATA
    assert result.confidence == Confidence.LOW
    assert result.freshness == Freshness.UNKNOWN
    assert any("at least 3" in r for r in result.reasons)
    assert result.missing_information  # tells the owner what to add


def test_two_competitors_is_insufficient_even_with_owner_notes():
    result = score_opportunity(observations(2), notes(*ALL_OWNER_NOTES), now=NOW)
    assert result.status == ScoreStatus.INSUFFICIENT_DATA and result.overall_score is None


def test_demand_without_rank_data_is_insufficient():
    comps = [CompetitorObservation(title=f"S{i}", captured_at=NOW, price_cents=999, review_count=20, rating=4.0)
             for i in range(5)]
    result = score_opportunity(comps, notes(*ALL_OWNER_NOTES, (ScoreFactor.READER_DEMAND, 5)), now=NOW)
    assert result.status == ScoreStatus.INSUFFICIENT_DATA
    demand = result.factor(ScoreFactor.READER_DEMAND)
    assert demand.score is None and demand.missing
    assert "Estimated reader demand could not be scored" in result.reasons


def test_low_weight_coverage_is_insufficient():
    # market data only: demand 25 + competition 20 + pricing 10 + evidence 10 = 65% < 70%
    result = score_opportunity(observations(5), [], now=NOW)
    assert result.weight_coverage == pytest.approx(0.65)
    assert result.status == ScoreStatus.INSUFFICIENT_DATA


def test_missing_factor_is_not_treated_as_zero():
    with_gap_note = score_opportunity(observations(10), notes((ScoreFactor.CONTENT_GAPS, 5)), now=NOW)
    assert with_gap_note.status == ScoreStatus.SCORED
    assert with_gap_note.weight_coverage == pytest.approx(0.85)
    scored = [f for f in with_gap_note.factors if f.score is not None]
    expected = sum(f.score * f.weight for f in scored) / sum(f.weight for f in scored)
    assert with_gap_note.overall_score == pytest.approx(round(expected, 1))
    unscored = {f.factor for f in with_gap_note.factors if f.score is None}
    assert unscored == {ScoreFactor.PRODUCTION_FEASIBILITY, ScoreFactor.LONG_TERM_RELEVANCE}
    assert any("Not scored" in r for r in with_gap_note.reasons)


def test_full_evidence_scores_every_factor_with_high_confidence():
    result = score_opportunity(observations(10, bsr=5_000, reviews=40, price_cents=1999),
                               notes(*ALL_OWNER_NOTES), now=NOW)
    assert result.status == ScoreStatus.SCORED
    assert result.weight_coverage == 1
    assert all(f.score is not None for f in result.factors)
    assert result.confidence == Confidence.HIGH
    assert result.freshness == Freshness.FRESH
    assert result.recommendation == Recommendation.PURSUE
    assert result.factor(ScoreFactor.READER_DEMAND).score == 90
    assert result.factor(ScoreFactor.COMPETITION).score == 95
    assert result.factor(ScoreFactor.PRICING).score == 90
    assert result.factor(ScoreFactor.CONTENT_GAPS).score == 75
    assert 0 <= result.overall_score <= 100


def test_weak_market_is_not_recommended():
    result = score_opportunity(observations(10, bsr=2_000_000, reviews=20_000, price_cents=299),
                               notes((ScoreFactor.CONTENT_GAPS, 1), (ScoreFactor.PRODUCTION_FEASIBILITY, 1),
                                     (ScoreFactor.LONG_TERM_RELEVANCE, 1)), now=NOW)
    assert result.status == ScoreStatus.SCORED and result.overall_score < 50
    assert result.recommendation == Recommendation.NOT_RECOMMENDED
    assert any(r.startswith("Weaknesses") for r in result.reasons)


def test_stale_research_lowers_confidence_and_blocks_pursue():
    result = score_opportunity(observations(10, days_old=200, bsr=5_000, reviews=40, price_cents=1999),
                               notes(*ALL_OWNER_NOTES, days_old=200), now=NOW)
    assert result.freshness == Freshness.STALE and result.newest_age_days == 200
    assert result.confidence == Confidence.LOW
    assert result.recommendation == Recommendation.INVESTIGATE_FURTHER
    assert any("refresh" in r for r in result.reasons)


def test_aging_research_is_reported():
    result = score_opportunity(observations(10, days_old=45), notes(*ALL_OWNER_NOTES, days_old=45), now=NOW)
    assert result.freshness == Freshness.AGING
    assert result.oldest_evidence_at == NOW - timedelta(days=45)


def test_owner_notes_are_blended_but_cannot_replace_measured_data():
    base = score_opportunity(observations(5, bsr=20_000), notes(*ALL_OWNER_NOTES), now=NOW)
    boosted = score_opportunity(observations(5, bsr=20_000),
                                notes(*ALL_OWNER_NOTES, (ScoreFactor.READER_DEMAND, 5)), now=NOW)
    assert base.factor(ScoreFactor.READER_DEMAND).score == 75
    assert boosted.factor(ScoreFactor.READER_DEMAND).score == pytest.approx(75 * 0.7 + 100 * 0.3)


def test_weakly_rated_competitors_add_to_competition_opportunity():
    strong = score_opportunity(observations(5, rating=4.6), notes(*ALL_OWNER_NOTES), now=NOW)
    weak = score_opportunity(observations(5, rating=3.5), notes(*ALL_OWNER_NOTES), now=NOW)
    assert weak.factor(ScoreFactor.COMPETITION).score == strong.factor(ScoreFactor.COMPETITION).score + 10


def test_custom_weights_change_the_score():
    comps, owner = observations(10, bsr=500_000, reviews=40), notes(*ALL_OWNER_NOTES)
    default = score_opportunity(comps, owner, now=NOW)
    demand_heavy = dict(DEFAULT_WEIGHTS) | {ScoreFactor.READER_DEMAND: 45, ScoreFactor.COMPETITION: 0}
    custom = score_opportunity(comps, owner, ScoringWeights(weights=demand_heavy), now=NOW)
    assert custom.overall_score < default.overall_score
    assert custom.factor(ScoreFactor.COMPETITION).weight == 0


def test_zero_weight_factor_does_not_count_as_missing():
    no_longterm = dict(DEFAULT_WEIGHTS) | {ScoreFactor.LONG_TERM_RELEVANCE: 0, ScoreFactor.READER_DEMAND: 30}
    result = score_opportunity(observations(10), notes((ScoreFactor.CONTENT_GAPS, 4),
                                                       (ScoreFactor.PRODUCTION_FEASIBILITY, 4)),
                               ScoringWeights(weights=no_longterm), now=NOW)
    assert result.weight_coverage == 1
    assert not any("long-term" in m.lower() for m in result.missing_information)


def test_every_factor_reports_evidence_or_missing_information():
    result = score_opportunity(observations(4), notes((ScoreFactor.CONTENT_GAPS, 3)), now=NOW)
    for factor in result.factors:
        assert factor.evidence or factor.missing, factor.factor


def test_no_sales_figures_in_output():
    result = score_opportunity(observations(10), notes(*ALL_OWNER_NOTES), now=NOW)
    text = json.dumps(result.to_dict()).lower()
    assert "sales per" not in text and "units" not in text and "copies" not in text
    assert result.disclaimer == DISCLAIMER and "not a prediction" in DISCLAIMER


def test_result_round_trips_through_json():
    result = score_opportunity(observations(6), notes(*ALL_OWNER_NOTES), now=NOW)
    again = OpportunityResult.from_dict(json.loads(json.dumps(result.to_dict())))
    assert again.to_dict() == result.to_dict()
    insufficient = score_opportunity([], [], now=NOW)
    assert OpportunityResult.from_dict(json.loads(json.dumps(insufficient.to_dict()))).overall_score is None


def test_scoring_is_deterministic():
    args = (observations(7), notes(*ALL_OWNER_NOTES))
    assert score_opportunity(*args, now=NOW).to_dict() == score_opportunity(*args, now=NOW).to_dict()
