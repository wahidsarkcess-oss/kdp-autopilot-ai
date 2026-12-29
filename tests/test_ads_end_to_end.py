"""Ads and True Profit from the uploaded reports to the figures on screen, through the whole app in online mode.

Every expected figure is worked out by hand here, from KDP's published formula (Paperback Royalty help page):
(royalty rate x list price) - printing cost = royalty. Synthetic books and reports, no network.

"Night Shift Notes": 120 pages, black ink, 6 x 9, $9.99
    printing  1.00 + 120 x 0.012 = 2.44        royalty  0.60 x 9.99 - 2.44 = 5.994 - 2.44 = 3.55 a copy
    10 copies pay 35.50. Ads cost 10.00 and sold 2 of them (19.98).
    net profit 35.50 - 10.00 = 25.50    ACoS 10.00 / 19.98 = 50.1%    ROAS 1.998    break-even 3.55 / 9.99 = 35.5%

"Big Letter Search": 100 pages, black ink, 8.5 x 11 (large size), $12.99
    printing  2.84                             royalty  0.60 x 12.99 - 2.84 = 7.794 - 2.84 = 4.95 a copy
    3 copies pay 14.85. Ads cost 20.00 and sold all 3 (38.97).
    net profit 14.85 - 20.00 = -5.15    ACoS 20.00 / 38.97 = 51.3%    ROAS 1.95     break-even 4.95 / 12.99 = 38.1%
"""

from __future__ import annotations

import csv
import io

import pytest

from kdp_autopilot.domain.enums import PaperType
from kdp_autopilot.listing.rules import DEFAULT_RULES, paperback_royalty, printing_cost
from tests.test_whole_app import owner, signed_in  # noqa: F401  (fixtures)

KDP_REPORT = """Royalty Date,Title,ASIN/ISBN,Marketplace,Format,Units Sold,Units Refunded,Net Units Sold,Avg. Manufacturing Cost,Royalty,Currency
2026-12-01,Night Shift Notes,B0TESTAAA1,Amazon.com,Paperback,7,1,6,$2.44,$21.30,USD
2026-12-02,Night Shift Notes,B0TESTAAA1,Amazon.com,Paperback,4,0,4,$2.44,$14.20,USD
2026-12-02,Big Letter Search,B0TESTBBB2,Amazon.com,Paperback,3,0,3,$2.84,$14.85,USD
"""
CAMPAIGNS = """date,campaign,impressions,clicks,spend,orders,sales,title,currency
2026-12-01,Notes ads,2000,15,$6.00,1,$9.99,Night Shift Notes,USD
2026-12-02,Notes ads,1500,10,$4.00,1,$9.99,Night Shift Notes,USD
2026-12-02,Search ads,3000,40,$20.00,3,$38.97,Big Letter Search,USD
"""
# The same ads, split by what people searched for: 10.00 and 20.00 again.
SEARCH_TERMS = """date,campaign,search_term,impressions,clicks,spend,orders,sales,current_bid,title,currency
2026-12-01,Notes ads,nurse notebook,900,9,$4.00,2,$19.98,$0.40,Night Shift Notes,USD
2026-12-02,Notes ads,night light,1100,16,$6.00,0,$0.00,$0.50,Night Shift Notes,USD
2026-12-02,Search ads,large word search,3000,40,$20.00,3,$38.97,$0.50,Big Letter Search,USD
"""
NOTES = {"Title": "Night Shift Notes", "Currency": "USD", "Royalties": "35.50", "Copies": 10, "Ad spend": "10.00",
         "Net profit": "25.50", "ROAS": "2.00", "ACoS": "50.1%", "Break-even ACoS": "35.5%",
         "Printing (already taken off)": "24.40"}
SEARCH = {"Title": "Big Letter Search", "Currency": "USD", "Royalties": "14.85", "Copies": 3, "Ad spend": "20.00",
          "Net profit": "-5.15", "ROAS": "1.95", "ACoS": "51.3%", "Break-even ACoS": "38.1%",
          "Printing (already taken off)": "8.52"}


@pytest.fixture
def ads_page(monkeypatch, request):
    monkeypatch.setenv("KDP_FEATURE_AD_AUTOMATION", "true")
    return request.getfixturevalue("signed_in").go("ad-automation")


def upload(o, key, name, text):
    [box] = [f for f in o.at.file_uploader if f.key == key]
    box.set_value((name, text.encode(), "text/csv")).run()
    return o.ok()


def profit_table(o):
    [table] = [d.value for d in o.at.dataframe if "Net profit" in d.value.columns]
    return {row["Title"]: row for row in table.to_dict("records")}


def break_even(o):
    [metric] = [m for m in o.at.metric if m.label.startswith("Break-even ACoS")]
    return metric.value


def test_the_royalties_in_the_report_are_what_the_price_page_works_out():
    assert printing_cost(DEFAULT_RULES, PaperType.BW_WHITE, 120, "6x9") == 2.44
    assert paperback_royalty(DEFAULT_RULES, 9.99, PaperType.BW_WHITE, 120, "6x9") == 3.55
    assert printing_cost(DEFAULT_RULES, PaperType.BW_WHITE, 100, "8.5x11") == 2.84
    assert paperback_royalty(DEFAULT_RULES, 12.99, PaperType.BW_WHITE, 100, "8.5x11") == 4.95


def test_from_uploaded_reports_to_the_true_profit_figures(ads_page):
    o = upload(ads_page, "ad_profit_campaign", "campaigns.csv", CAMPAIGNS)
    upload(o, "ad_profit_royalty", "royalties.csv", KDP_REPORT)
    assert profit_table(o) == {"Night Shift Notes": NOTES, "Big Letter Search": SEARCH}
    assert break_even(o) == "38.1%"  # the first title in the list
    [pick] = [s for s in o.at.selectbox if s.key == "ad_break_even_title"]
    pick.set_value(1).run()
    assert break_even(o) == "35.5%"

    # One day only: 6 copies pay 21.30, ads 6.00 -> 15.30, and the break-even of a copy is the same.
    [end] = [d for d in o.at.date_input if d.key == "ad_profit_to"]
    end.set_value(end.value.replace(day=1)).run()
    day = profit_table(o)
    assert list(day) == ["Night Shift Notes"]
    assert (day["Night Shift Notes"]["Royalties"], day["Night Shift Notes"]["Net profit"]) == ("21.30", "15.30")
    assert day["Night Shift Notes"]["Break-even ACoS"] == "35.5%"


def test_two_ad_reports_are_never_added_together_and_the_search_terms_get_their_actions(ads_page):
    o = upload(ads_page, "ad_profit_campaign", "campaigns.csv", CAMPAIGNS)
    upload(o, "ad_profit_search", "terms.csv", SEARCH_TERMS)
    upload(o, "ad_profit_royalty", "royalties.csv", KDP_REPORT)
    assert profit_table(o) == {"Night Shift Notes": NOTES, "Big Letter Search": SEARCH}
    [source] = [r for r in o.at.radio if r.label == "Ads spend source"]
    source.set_value("Campaign report").run()
    assert profit_table(o) == {"Night Shift Notes": NOTES, "Big Letter Search": SEARCH}

    upload(o, "ad_search_upload", "terms.csv", SEARCH_TERMS)
    [actions] = [d.value for d in o.at.dataframe if "Suggested bid" in d.value.columns]
    got = {r["Term"]: (r["Action"], r["Suggested bid"], r["Estimated monthly savings or gain"])
           for r in actions.to_dict("records")}
    # 16 clicks, no order: 6.00 in 2 days is 90.00 a month. 4.00 / 19.98 = 20% ACoS: bid 0.40 + 15% = 0.46,
    # and 19.98 / 2 x 30 x 15% = 44.96. The word search term (51% ACoS, 1.3% clicks) crosses no line.
    assert got == {"night light": ("NEGATE_EXACT", "—", "90.00"), "nurse notebook": ("RAISE_BID", "0.46", "44.96")}


def test_a_royalty_typed_by_hand_is_not_charged_for_printing_twice(ads_page):
    o = upload(ads_page, "ad_profit_campaign", "campaigns.csv", CAMPAIGNS)

    def add(amount, printing):
        [day] = [d for d in o.at.date_input if d.label == "Royalty date"]
        day.set_value(day.value.replace(year=2026, month=12, day=2))
        o.fill("text_input", "Book title", "Night Shift Notes").fill("number_input", "Royalty (USD)", amount)
        o.fill("number_input", "Copies sold", 10).fill("selectbox", "Printing cost", printing)
        o.press("Add this royalty")
        row = profit_table(o)["Night Shift Notes"]
        o.at.session_state["ad_manual_royalties"] = []
        return row["Royalties"], row["Net profit"], row["Break-even ACoS"]

    assert add(35.50, "already") == ("35.50", "25.50", "35.5%")  # as KDP reports it
    # From before printing: 10 x 5.99 = 59.90, less the estimate of 10 x 2.44 = 24.40.
    assert add(59.90, "estimate") == ("35.50", "25.50", "35.5%")


def test_the_download_holds_the_same_figures_and_no_formulas(ads_page, monkeypatch):
    import streamlit as st
    files = {}
    real = st.download_button
    monkeypatch.setattr(st, "download_button", lambda label, data, *a, **k: (files.__setitem__(k.get("key"), data),
                                                                             real(label, data, *a, **k))[1])
    o = upload(ads_page, "ad_profit_campaign", "campaigns.csv",
               CAMPAIGNS + "2026-12-02,=1+1,10,1,$1.00,0,$0.00,=1+1,USD\n")
    upload(o, "ad_profit_royalty", "royalties.csv", KDP_REPORT)
    rows = {r["Title"]: r for r in csv.DictReader(io.StringIO(files["ad_profit_export"]))}
    assert rows["Night Shift Notes"] == {k: str(v) for k, v in NOTES.items()}
    assert not any(t.startswith("=") for t in rows)
    assert rows["Big Letter Search"]["Net profit"] == "-5.15"  # a loss stays a number a spreadsheet can add up


def test_the_page_is_off_until_the_owner_switches_it_on(signed_in):  # noqa: F811
    o = signed_in.go("ad-automation")
    assert 'KDP_FEATURE_AD_AUTOMATION = "true"' in o.text() and "Settings > Secrets" in o.text()
    assert not list(o.at.file_uploader)
