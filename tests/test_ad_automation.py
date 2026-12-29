from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from kdp_autopilot.analytics.ad_automation import (AdReportError, AdThresholds, CampaignCsvParser, CampaignRow,
                                                   CsvAdsReportProvider, KdpRoyaltyCsvParser, RoyaltyRow,
                                                   SearchTermCsvParser,
                                                   classify_search_terms, print_cost_from_market_rules,
                                                   recommend_targeting, true_profit)

FIXTURES = Path(__file__).parent / "fixtures"


def fixture_bytes(name):
    return (FIXTURES / name).read_bytes()


def test_search_term_fixture_and_currency_values_parse():
    rows = SearchTermCsvParser().parse("ads_search_terms.csv", fixture_bytes("ads_search_terms.csv"))
    assert len(rows) == 2
    assert rows[0].spend == Decimal("18.00")
    assert rows[1].current_bid == Decimal("0.75")
    assert CsvAdsReportProvider().search_terms("ads_search_terms.csv", fixture_bytes("ads_search_terms.csv")) == rows


@pytest.mark.parametrize("data, message", [
    (b"", "empty"),
    (b"date,campaign\n2025-03-14,Test\n", "Missing required columns"),
    (b"date,campaign,search_term,impressions,clicks,spend,orders,sales,current_bid\n"
     b"2025-03-14,Test,term,10,1,1,0,0,0.50\n2025-03-14,Test,term,20,2,2,0,0,0.60\n", "duplicate"),
    (b"date,campaign,search_term,impressions,clicks,spend,orders,sales,current_bid\n"
     b"2025-03-14,Test,term,10,1,-1,0,0,0.50\n", "negative"),
    (b"date,campaign,search_term,impressions,clicks,spend,orders,sales,current_bid\n"
     b"2025-03-14,Test,term,10,11,1,0,0,0.50\n", "exceed"),
    (b"date,campaign,search_term,impressions,clicks,spend,orders,sales,current_bid\n"
     b"bad,Test,term,10,1,1,0,0,0.50\n", "Date"),
])
def test_search_term_parser_rejects_bad_inputs(data, message):
    with pytest.raises(AdReportError, match=message):
        SearchTermCsvParser().parse("bad.csv", data)


@pytest.mark.parametrize("parser, filename, data", [
    (SearchTermCsvParser(), "eu-search.csv",
     b"date,campaign,search_term,impressions,clicks,spend,orders,sales,current_bid\n"
     b"2025-03-14,Test,term,100,1,\"1.234,56\",0,0,0.50\n"),
    (CampaignCsvParser(), "eu-campaign.csv",
     b"date,campaign,impressions,clicks,spend,orders,sales\n"
     b"2025-03-14,Test,100,1,\"1.234,56\",0,0\n"),
    (KdpRoyaltyCsvParser(), "eu-royalty.csv",
     b"Royalty Date,Title,ASIN/ISBN,Marketplace,Format,Units Sold,Units Refunded,Net Units Sold,"
     b"Avg. Manufacturing Cost,Royalty,Currency\n"
     b"2025-03-14,Test Book,B012345678,Amazon.com,Paperback,1,0,1,0,\"1.234,56\",USD\n"),
])
def test_csv_parsers_reject_european_decimal_comma_without_silent_misparse(parser, filename, data):
    with pytest.raises(AdReportError) as error:
        parser.parse(filename, data)
    assert any(word in str(error.value).lower() for word in ("amount", "royalty", "invalid", "fields"))


def test_campaign_fixture_and_duplicate_campaign_day_validation():
    rows = CampaignCsvParser().parse("ads_campaign.csv", fixture_bytes("ads_campaign.csv"))
    assert rows[0].campaign == "Spring Coloring" and rows[0].spend == Decimal("21.00")
    assert CsvAdsReportProvider().campaigns("ads_campaign.csv", fixture_bytes("ads_campaign.csv")) == rows
    duplicated = (b"date,campaign,impressions,clicks,spend,orders,sales\n"
                  b"2025-03-14,Test,1,1,1,1,2\n2025-03-14,Test,2,2,2,2,4\n")
    with pytest.raises(AdReportError, match="duplicate"):
        CampaignCsvParser().parse("duplicate.csv", duplicated)


def test_kdp_royalty_fixture_uses_existing_parser_and_print_cost():
    rows = KdpRoyaltyCsvParser().parse("kdp_royalty.csv", fixture_bytes("kdp_royalty.csv"))
    assert rows == [RoyaltyRow(date(2025, 3, 14), "Floral Coloring", Decimal("8"), "USD", Decimal("4.6"), 2)]


def test_campaign_thresholds_return_actionable_changeset():
    rows = SearchTermCsvParser().parse("ads_search_terms.csv", fixture_bytes("ads_search_terms.csv"))
    changes = classify_search_terms(rows, {"Spring Coloring": AdThresholds(min_clicks=10)})
    assert [(c.term, c.action, c.suggested_bid) for c in changes] == [
        ("adult floral coloring book", "NEGATE_EXACT", None),
        ("botanical coloring book", "RAISE_BID", Decimal("0.86")),
    ]
    assert changes[0].estimated_monthly_savings_or_gain == Decimal("540.00")


def test_watch_term_pauses_zero_ctr_or_lowers_bid():
    data = (b"date,campaign,search_term,impressions,clicks,spend,orders,sales,current_bid\n"
            b"2025-03-14,Test,zero click,2000,0,0,0,0,0.50\n"
            b"2025-03-14,Test,weak click,2000,2,2,0,0,0.50\n")
    changes = classify_search_terms(SearchTermCsvParser().parse("watch.csv", data))
    assert [(x.term, x.action, x.suggested_bid) for x in changes] == [
        ("zero click", "PAUSE", None), ("weak click", "LOWER_BID", Decimal("0.43"))]


def test_targeting_requires_p1_evidence_and_uses_recorded_data():
    empty = recommend_targeting(category=None, competitors=[("", "title")])
    assert empty.insufficient_data and "at least 3" in empty.reason
    result = recommend_targeting(category="Arts & Crafts", competitors=[("B012345678", "One"),
                                                                        ("B012345679", "Two"),
                                                                        ("B012345680", "Three")])
    assert not result.insufficient_data
    assert len([x for x in result.suggestions if x.kind == "PRODUCT"]) == 3
    assert any(x.kind == "CATEGORY" and x.target == "Arts & Crafts" for x in result.suggestions)
    assert all(0 <= x.confidence <= 1 for x in result.suggestions)


def test_market_rules_print_estimate_and_true_profit_metrics():
    estimated = print_cost_from_market_rules(paper_type="BW_WHITE", page_count=100, units=2)
    assert estimated == Decimal("4.60")
    ads = CampaignCsvParser().parse("ads_campaign.csv", fixture_bytes("ads_campaign.csv"))
    royalties = KdpRoyaltyCsvParser().parse("kdp_royalty.csv", fixture_bytes("kdp_royalty.csv"))
    row = true_profit(ads, royalties)[0]
    assert row.title == "Floral Coloring"
    assert row.royalties == Decimal("8") and row.units == 2
    assert row.printing_cost == Decimal("4.6")
    assert row.ad_spend == Decimal("21.00")
    assert row.net_profit == Decimal("-13")  # 8 - 21: KDP already took printing off the 8
    assert row.roas == Decimal("30") / Decimal("21")
    assert row.acos == Decimal("21") / Decimal("30")
    assert row.break_even_acos == Decimal("8") / Decimal("30")  # 4.00 a copy on a 15.00 book
    assert true_profit(ads, royalties, start=date(2025, 3, 15)) == []


def test_sales_without_ads_never_raise_the_break_even_acos():
    day = date(2026, 12, 1)
    ad = CampaignRow(day, "Book", 1000, 40, Decimal("10"), 2, Decimal("19.98"), "Book", "USD")
    for copies in (2, 10, 1000):
        row = true_profit([ad], [RoyaltyRow(day, "Book", Decimal("3.55") * copies, "USD", Decimal("2.44") * copies,
                                            copies)])[0]
        assert round(row.break_even_acos, 4) == Decimal("0.3554")  # 3.55 / 9.99, however many sold without ads
        assert row.net_profit == Decimal("3.55") * copies - 10


def test_break_even_acos_is_withheld_when_copies_or_ad_orders_are_unknown():
    day = date(2026, 12, 1)
    no_order = CampaignRow(day, "Book", 1000, 40, Decimal("10"), 0, Decimal("0"), "Book", "USD")
    sold = CampaignRow(day, "Book", 1000, 40, Decimal("10"), 1, Decimal("9.99"), "Book", "USD")
    known = RoyaltyRow(day, "Book", Decimal("3.55"), "USD", Decimal(0), 1)
    unknown = RoyaltyRow(day, "Book", Decimal("35.50"), "USD", Decimal(0), 0)
    assert true_profit([no_order], [known])[0].break_even_acos is None
    assert true_profit([sold], [unknown])[0].break_even_acos is None
    assert true_profit([sold], [known, unknown])[0].break_even_acos is None
    assert true_profit([sold], [])[0].break_even_acos is None
    refunds = RoyaltyRow(day, "Book", Decimal("-3.55"), "USD", Decimal(0), -1)
    assert true_profit([sold], [known, refunds])[0].break_even_acos is None


def test_large_books_use_the_large_printing_cost():
    def cost(**kwargs):
        return print_cost_from_market_rules(paper_type="BW_WHITE", **kwargs)
    assert cost(page_count=100, trim="8.5x11") == Decimal("2.84")
    assert cost(page_count=120, trim="8.5x11", units=2) == Decimal("6.08")  # 1.00 + 120 x 0.017 = 3.04 each
    assert cost(page_count=120, trim="6x9") == cost(page_count=120) == Decimal("2.44")
    assert print_cost_from_market_rules(paper_type="PREMIUM_COLOR_WHITE", page_count=60, trim="8.5x11") == Decimal("5.8")


def test_a_kdp_row_without_a_title_is_counted_under_its_asin():
    data = (b"Royalty Date,ASIN/ISBN,Marketplace,Net Units Sold,Royalty\n"
            b"2026-12-01,B0TESTAAA1,Amazon.com,2,7.10\n")
    [row] = KdpRoyaltyCsvParser().parse("r.csv", data)
    assert (row.title, row.royalties, row.units) == ("B0TESTAAA1", Decimal("7.1"), 2)


def test_break_even_acos_matches_hand_computed_70_percent_example():
    day = date(2025, 3, 14)
    # $9.99 × 70% royalty = $6.993; with no delivery or print cost, $6.993 ad spend is break-even.
    ad = CampaignRow(day, "Title", 100, 10, Decimal("6.993"), 1, Decimal("9.99"), "Title", "USD")
    royalty = RoyaltyRow(day, "Title", Decimal("6.993"), "USD", Decimal("0"), 1)
    result = true_profit([ad], [royalty])[0]
    assert result.net_profit == Decimal("0.000")
    assert result.break_even_acos == Decimal("0.70")
