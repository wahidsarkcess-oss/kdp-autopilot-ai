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


def test_the_price_file_holds_every_value_of_the_default_rules():
    from kdp_autopilot.domain.enums import PaperType
    from kdp_autopilot.listing import market_rules
    from kdp_autopilot.listing.rules import LARGE_TRIM_COSTS, printing_cost
    assert LARGE_TRIM_COSTS[PaperType.BW_WHITE] == (2.84, 0.017)
    for paper in PaperType:
        saved = DEFAULT_RULES.print_costs[paper].model_dump()
        assert saved == market_rules.PRINT_COSTS[paper.value]  # large sizes included
        assert printing_cost(DEFAULT_RULES, paper, 200, "8.5x11") > printing_cost(DEFAULT_RULES, paper, 200, "6x9")


def test_target_margin_price_of_a_large_book_covers_its_higher_printing_cost():
    from kdp_autopilot.domain.enums import PaperType
    want = dict(target_margin=0.30, book_format="paperback", paper=PaperType.BW_WHITE, pages=120)
    # 0.6 x price - printing = 0.3 x price, so price = printing / 0.3: 2.44 -> 8.14, under 9.99 where KDP pays 50%.
    assert minimum_price_for_margin(DEFAULT_RULES, **want, trim="6x9") == 9.99
    assert minimum_price_for_margin(DEFAULT_RULES, **want, trim="8.5x11") == 10.13  # 3.04 / 0.3 = 10.133


PRICING = """
from kdp_autopilot.services.bootstrap import bootstrap
from kdp_autopilot.ui import pricing_page
pricing_page.render_pricing_tools(bootstrap())
"""
KEYWORDS = """
from kdp_autopilot.services.bootstrap import bootstrap
from kdp_autopilot.ui import keyword_page
keyword_page.render_keyword_intelligence(bootstrap())
"""


@pytest.fixture
def page(tmp_path, monkeypatch):
    import streamlit as st
    from streamlit.testing.v1 import AppTest

    from kdp_autopilot.config import reset_settings_cache

    monkeypatch.setenv("KDP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("KDP_ENVIRONMENT", "test")
    monkeypatch.chdir(tmp_path)

    def start(script, **env):
        for name, value in env.items():
            monkeypatch.setenv(name, value)
        reset_settings_cache()
        st.cache_resource.clear()
        at = AppTest.from_string(script, default_timeout=60).run()
        assert not at.exception, at.exception
        return at
    yield start
    reset_settings_cache()
    st.cache_resource.clear()


def test_pricing_page_charges_more_to_print_a_large_book(page):
    at = page(PRICING)
    at.radio(key="pricing_format").set_value("Paperback").run()

    def shown():
        return {m.label: m.value for m in at.metric}
    assert shown()["Estimated printing cost"] == "$2.44" and shown()["Estimated royalty per sale"] == "$3.55"
    at.selectbox(key="pricing_trim").set_value("8.5x11").run()
    assert not at.exception, at.exception
    assert shown()["Estimated printing cost"] == "$3.04" and shown()["Estimated royalty per sale"] == "$2.95"


def test_the_paid_keyword_service_is_asked_only_when_its_button_is_pressed(page, monkeypatch):
    from kdp_autopilot.db.session import create_db_engine, make_session_factory
    from kdp_autopilot.config import load_settings
    from kdp_autopilot.research import keyword_intelligence as ki

    calls = []
    monkeypatch.setattr(ki.DataForSEOKeywordProvider, "suggestions",
                        lambda self, seed: calls.append(seed) or [ki.KeywordMetric("garden journal for women", 900)])
    page(KEYWORDS, KDP_FEATURE_DATAFORSEO_KEYWORDS="true", KDP_DATAFORSEO_LOGIN="u", KDP_DATAFORSEO_PASSWORD="p")
    engine = create_db_engine(load_settings().resolved_db_path)
    with session_scope(make_session_factory(engine)) as session:
        create_niche(session, "Garden journals")
    engine.dispose()
    at = page(KEYWORDS)
    at.radio(key="keyword_source").set_value("DataForSEO live").run()
    at.text_input[0].set_value("garden journal").run()
    at.run()
    assert calls == []
    at.button(key="keyword_live_go").click().run()
    assert not at.exception, at.exception
    assert calls == ["garden journal"] and len(at.dataframe) == 1
    at.run()  # another tap on the page shows the same answer without asking again
    assert calls == ["garden journal"] and len(at.dataframe) == 1
    at.text_input[0].set_value("nurse journal").run()
    assert calls == ["garden journal"] and not at.dataframe
