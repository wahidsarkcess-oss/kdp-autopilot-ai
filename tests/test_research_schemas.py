from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from pydantic import ValidationError

from kdp_autopilot.domain.enums import BookFormat, ScoreFactor
from kdp_autopilot.research.schemas import (
    DEFAULT_WEIGHTS,
    CompetitorInput,
    EvidenceInput,
    PublicSourceInput,
    ScoringWeights,
)


def test_blank_values_stay_unknown_not_zero():
    item = CompetitorInput(title="Synthetic", price_usd="", rating=" ", review_count=None, best_sellers_rank="")
    assert item.price_usd is None and item.price_cents is None
    assert item.rating is None and item.review_count is None and item.best_sellers_rank is None


def test_cleans_human_formatted_numbers():
    item = CompetitorInput(title="Synthetic", price_usd="$12.99", review_count="1,234", best_sellers_rank="#45,210",
                           rating="4.6 out of 5 stars", page_count="212.0", book_format="Kindle Edition")
    assert item.price_cents == 1299
    assert item.review_count == 1234 and item.best_sellers_rank == 45210
    assert item.rating == 4.6 and item.page_count == 212
    assert item.book_format == BookFormat.KINDLE


@pytest.mark.parametrize("field, value", [
    ("rating", 5.5), ("rating", -1), ("review_count", -3), ("best_sellers_rank", 0), ("price_usd", "-1"),
    ("price_usd", "abc"), ("price_usd", "12.999"), ("price_usd", "5000"), ("page_count", 0), ("review_count", 2.5),
    ("book_format", "scroll"), ("publication_date", "next tuesday"), ("title", ""),
])
def test_rejects_invalid_values(field, value):
    data = {"title": "Synthetic", field: value}
    with pytest.raises(ValidationError):
        CompetitorInput(**data)


def test_rejects_future_capture_and_far_future_publication():
    tomorrow = datetime.now(timezone.utc) + timedelta(days=2)
    with pytest.raises(ValidationError, match="future"):
        CompetitorInput(title="Synthetic", captured_at=tomorrow)
    with pytest.raises(ValidationError, match="year"):
        CompetitorInput(title="Synthetic", publication_date=date.today() + timedelta(days=500))
    # a pre-order a few weeks out is fine
    assert CompetitorInput(title="Synthetic", publication_date=date.today() + timedelta(days=20)).publication_date


def test_date_only_capture_is_noon_utc():
    item = CompetitorInput(title="Synthetic", captured_at="2026-11-02")
    assert item.captured_at == datetime(2026, 11, 2, 12, 0, tzinfo=timezone.utc)


def test_url_sets_asin_and_canonical_link():
    item = CompetitorInput(title="Synthetic", amazon_url="https://www.amazon.com/x/dp/B0TEST0003/ref=abc")
    assert item.asin == "B0TEST0003"
    assert item.amazon_url == "https://www.amazon.com/dp/B0TEST0003"
    only_asin = CompetitorInput(title="Synthetic", asin="b0test0004")
    assert only_asin.amazon_url == "https://www.amazon.com/dp/B0TEST0004"


def test_url_and_asin_must_agree():
    with pytest.raises(ValidationError, match="does not match"):
        CompetitorInput(title="Synthetic", amazon_url="https://www.amazon.com/dp/B0TEST0003", asin="B0TEST0009")
    with pytest.raises(ValidationError, match="This link is from amazon.de"):
        CompetitorInput(title="Synthetic", amazon_url="https://www.amazon.de/dp/B0TEST0003")


def test_store_prices_and_links():
    de = CompetitorInput(marketplace="amazon.de", title="Synthetic", price_usd="12,99 €",
                         amazon_url="https://www.amazon.de/dp/B0TEST0003")
    assert str(de.price_usd) == "12.99" and de.currency == "EUR"
    assert de.amazon_url == "https://www.amazon.de/dp/B0TEST0003"
    uk = CompetitorInput(marketplace="amazon.co.uk", title="Synthetic", price_usd="£7.99")
    assert str(uk.price_usd) == "7.99" and uk.currency == "GBP"
    ca = CompetitorInput(marketplace="amazon.ca", title="Synthetic", price_usd="CDN$ 14.50")
    assert str(ca.price_usd) == "14.50" and ca.currency == "CAD"
    with pytest.raises(ValidationError):
        CompetitorInput(marketplace="amazon.xyz", title="Synthetic")


def test_notes_are_capped_to_keep_out_copied_text():
    with pytest.raises(ValidationError):
        CompetitorInput(title="Synthetic", notes="x" * 2001)


def test_unknown_fields_are_refused():
    with pytest.raises(ValidationError):
        CompetitorInput(title="Synthetic", review_text="copied review")


def test_evidence_input_rules():
    ok = EvidenceInput(factor="CONTENT_GAPS", rating=4, note="Readers ask for worked examples")
    assert ok.factor == ScoreFactor.CONTENT_GAPS and ok.observed_at is None
    for bad in ({"rating": 0}, {"rating": 6}, {"note": "short"}, {"source_url": "javascript:alert(1)"},
                {"source_url": "notaurl"}):
        with pytest.raises(ValidationError):
            EvidenceInput(**({"factor": "PRICING", "rating": 3, "note": "Long enough note"} | bad))


def test_public_source_needs_web_link_and_notes():
    assert PublicSourceInput(url="https://example.org/thread", notes="Forum thread").url
    with pytest.raises(ValidationError):
        PublicSourceInput(url="file:///etc/passwd", notes="nope")
    with pytest.raises(ValidationError):
        PublicSourceInput(url="https://example.org", notes="")


def test_default_weights_match_spec():
    weights = ScoringWeights()
    assert weights.weights == DEFAULT_WEIGHTS
    assert weights.weights[ScoreFactor.READER_DEMAND] == 25
    assert weights.weights[ScoreFactor.LONG_TERM_RELEVANCE] == 5
    assert sum(weights.weights.values()) == 100
    assert weights.fraction(ScoreFactor.COMPETITION) == 0.2


def test_weights_must_add_to_100_and_cover_every_factor():
    bad = dict(DEFAULT_WEIGHTS) | {ScoreFactor.PRICING: 20}
    with pytest.raises(ValidationError, match="add up to 100"):
        ScoringWeights(weights=bad)
    partial = {k: v for k, v in DEFAULT_WEIGHTS.items() if k != ScoreFactor.PRICING}
    with pytest.raises(ValidationError, match="missing"):
        ScoringWeights(weights=partial)
    negative = dict(DEFAULT_WEIGHTS) | {ScoreFactor.PRICING: -10, ScoreFactor.READER_DEMAND: 45}
    with pytest.raises(ValidationError):
        ScoringWeights(weights=negative)
    shifted = dict(DEFAULT_WEIGHTS) | {ScoreFactor.PRICING: 0, ScoreFactor.READER_DEMAND: 35}
    assert ScoringWeights(weights=shifted).weights[ScoreFactor.PRICING] == 0


def test_price_decimal_is_exact():
    assert CompetitorInput(title="Synthetic", price_usd=Decimal("0.29")).price_cents == 29
