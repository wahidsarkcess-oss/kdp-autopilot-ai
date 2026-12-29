from datetime import date

from kdp_autopilot.listing import market_rules


def test_kdp_pricing_sources_were_verified_within_180_days():
    verified = date.fromisoformat(market_rules.LAST_VERIFIED)
    age_days = (date.today() - verified).days
    # This forcing function prompts KDP pricing re-verification before defaults can go stale.
    assert 0 <= age_days <= 180
