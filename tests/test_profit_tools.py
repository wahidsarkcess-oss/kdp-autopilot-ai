from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from kdp_autopilot.domain.enums import Confidence, Freshness, Recommendation, ScoreFactor, ScoreStatus
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.listing.promotions import PromotionError, countdown_scenarios, free_promo_scenarios
from kdp_autopilot.listing.rules import DEFAULT_RULES, minimum_price_for_margin
from kdp_autopilot.research.scoring import FactorResult, OpportunityResult
from kdp_autopilot.services import opportunities
from kdp_autopilot.services.research import create_niche


def test_us_ebook_70_percent_band_defaults_to_current_kdp_ceiling():
    assert DEFAULT_RULES.kindle_70_min_price == 2.99
    assert DEFAULT_RULES.kindle_70_max_price == 12.99


def test_minimum_margin_price_uses_cent_precision_and_delivery_cost():
    price = minimum_price_for_margin(DEFAULT_RULES, target_margin=0.68, book_format="ebook", plan_70=True,
                                     size_bytes=1024 * 1024)
    assert price == 5.35
    previous = minimum_price_for_margin(DEFAULT_RULES, target_margin=0.6801, book_format="ebook", plan_70=True,
                                        size_bytes=1024 * 1024)
    assert previous == 5.35


def test_margin_calculator_returns_none_when_target_is_unreachable():
    assert minimum_price_for_margin(DEFAULT_RULES, target_margin=0.8, book_format="ebook", plan_70=True,
                                    size_bytes=1024 * 1024) is None
    with pytest.raises(ValueError, match="less than 1"):
        minimum_price_for_margin(DEFAULT_RULES, target_margin=1, book_format="ebook")


def test_countdown_scenarios_rank_only_owner_assumptions_and_keep_70_percent_below_299():
    scenarios = countdown_scenarios(
        rules=DEFAULT_RULES, regular_price=4.99, plan_70=True, size_bytes=0, baseline_paid_units_per_day=1,
        expected_lift_by_discount={25: 1, 50: 2, 60: 3},
    )
    best = scenarios[0]
    assert best.discount_percent == 60 and best.duration_days == 7
    assert best.promo_price == 2.0
    assert best.estimated_change_vs_baseline > 0
    assert len(scenarios) == 21  # three tested discounts across seven days


def test_countdown_rejects_ineligible_regular_price_and_filters_sub_dollar_prices():
    with pytest.raises(PromotionError, match="regular Kindle price"):
        countdown_scenarios(rules=DEFAULT_RULES, regular_price=2.50, plan_70=True, size_bytes=0,
                            baseline_paid_units_per_day=1, expected_lift_by_discount={50: 2})
    scenarios = countdown_scenarios(rules=DEFAULT_RULES, regular_price=2.99, plan_70=True, size_bytes=0,
                                    baseline_paid_units_per_day=1, expected_lift_by_discount={70: 2})
    assert scenarios == []


def test_free_promotion_is_zero_direct_revenue_and_compares_readthrough_assumption():
    scenarios = free_promo_scenarios(
        rules=DEFAULT_RULES, regular_price=4.99, plan_70=True, size_bytes=0,
        baseline_paid_units_per_day=1, expected_free_downloads_per_day=100,
        assumed_incremental_paid_units_per_free_day=2,
    )
    assert scenarios[0].duration_days == 5
    assert scenarios[0].expected_free_downloads == 500
    assert scenarios[0].assumed_readthrough_royalties > scenarios[0].expected_lost_baseline_royalties


def _score(score: float):
    comp = FactorResult(ScoreFactor.COMPETITION, "Competition opportunity", 20, score, "synthetic")
    return OpportunityResult(
        status=ScoreStatus.SCORED, overall_score=score, confidence=Confidence.HIGH,
        recommendation=Recommendation.PURSUE, reasons=["Good evidence"], factors=[comp],
        missing_information=[], freshness=Freshness.FRESH, newest_evidence_at=None, oldest_evidence_at=None,
        newest_age_days=1, weight_coverage=1.0, competitor_count=6,
        scored_at=datetime.now(timezone.utc),
    )


def test_competition_difficulty_is_the_complement_of_competition_opportunity():
    assert _score(72.5).competition_difficulty_score == 27.5
    sparse = _score(72.5)
    sparse.competitor_count = 2
    assert sparse.competition_difficulty_score is None
    assert "at least 3 competitors" in sparse.competition_difficulty_reason
    missing = _score(72.5)
    missing.factors[0].score = None
    assert missing.competition_difficulty_score is None
    assert "not scored" in missing.competition_difficulty_reason


def test_niche_recommendations_filter_by_category_and_owner_budget(session_factory, monkeypatch):
    with session_scope(session_factory) as session:
        a = create_niche(session, "Garden", category_name="Books / Gardening", estimated_startup_cost_cents=15000)
        b = create_niche(session, "Garden workbook", category_name="Books / Gardening",
                         estimated_startup_cost_cents=50000)
        c = create_niche(session, "Cooking", category_name="Books / Cooking", estimated_startup_cost_cents=10000)
        latest = {a.id: SimpleNamespace(status=ScoreStatus.SCORED, overall_score=71),
                  b.id: SimpleNamespace(status=ScoreStatus.SCORED, overall_score=92),
                  c.id: SimpleNamespace(status=ScoreStatus.SCORED, overall_score=99)}
        scores = {a.id: _score(71), b.id: _score(92), c.id: _score(99)}
        monkeypatch.setattr(opportunities, "latest_score", lambda _s, niche_id: latest[niche_id])
        monkeypatch.setattr(opportunities, "load_result", lambda row: scores[next(k for k, v in latest.items() if v is row)])
        results = opportunities.recommend_niches(session, category_query="gardening", budget_cents=20000)
        assert [r.name for r in results] == ["Garden"]
        assert results[0].startup_cost_cents == 15000
        assert "within the $200.00 budget" in results[0].rationale[-1]
