"""CSV-only Ads actions and true-profit dashboard."""

from __future__ import annotations

import csv
import io
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

import streamlit as st

from kdp_autopilot.analytics.ad_automation import (AdReportError, AdThresholds, CsvAdsReportProvider,
                                                  KdpRoyaltyCsvParser, RoyaltyRow,
                                                  campaign_template_csv, classify_search_terms,
                                                  print_cost_from_market_rules,
                                                  recommend_targeting, true_profit)
from kdp_autopilot.analytics.kdp_reports import template_csv
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.files import spreadsheet_safe
from kdp_autopilot.listing.market_rules import PRINT_COSTS
from kdp_autopilot.domain.enums import PAPER_TYPE_LABELS, PaperType, SalesReportKind
from kdp_autopilot.production.kdp_specs import DEFAULT_SPEC
from kdp_autopilot.services import research
from kdp_autopilot.services.bootstrap import AppContext
from kdp_autopilot.ui.feature_switch import switched_off


def render_ad_automation(ctx: AppContext) -> None:
    st.title("Ads and True Profit")
    if not ctx.settings.feature_ad_automation:
        st.info(switched_off(ctx, "Ads and True Profit", "KDP_FEATURE_AD_AUTOMATION"))
        return
    st.caption("Review-only analysis of reports you upload. Nothing here edits bids, adds negative keywords, or calls Amazon.")
    tabs = st.tabs(["Search term actions", "Targeting suggestions", "True profit"])
    with tabs[0]:
        _search_terms()
    with tabs[1]:
        _targeting(ctx)
    with tabs[2]:
        _profit()


def _search_terms() -> None:
    st.subheader("Search term report")
    st.caption("Upload a CSV or download the schema template. Default thresholds: waste ≥10 clicks with 0 orders; winner orders >0 with ACoS ≤30%; watch ≥1,000 impressions with CTR ≤0.5%.")
    st.download_button("Search term CSV template", "date,campaign,search_term,impressions,clicks,spend,orders,sales,current_bid,title,currency\n",
                       file_name="amazon_ads_search_terms_template.csv", mime="text/csv", key="ad_search_template")
    uploaded = st.file_uploader("Amazon Ads search term CSV", type=["csv"], key="ad_search_upload", max_upload_size=25)
    if uploaded is None:
        return
    try:
        rows = CsvAdsReportProvider().search_terms(uploaded.name, uploaded.getvalue())
    except AdReportError as exc:
        st.error(str(exc))
        return
    campaigns = sorted({row.campaign for row in rows})
    settings = st.data_editor(
        [{"Campaign": name, "Min clicks": 10, "Target ACoS %": 30.0, "Watch impressions": 1000,
          "Max watch CTR %": 0.5, "Bid change %": 15.0} for name in campaigns],
        hide_index=True, width="stretch", key="ad_thresholds",
        column_config={"Campaign": st.column_config.TextColumn(disabled=True)},
    )
    thresholds = {}
    for item in settings:
        try:
            thresholds[item["Campaign"]] = AdThresholds(
                min_clicks=int(item["Min clicks"]), target_acos=Decimal(str(item["Target ACoS %"])) / 100,
                watch_impressions=int(item["Watch impressions"]),
                max_watch_ctr=Decimal(str(item["Max watch CTR %"])) / 100,
                bid_change_fraction=Decimal(str(item["Bid change %"])) / 100,
            )
        except (ValueError, TypeError, KeyError) as exc:
            st.error(f"Check threshold values for {item.get('Campaign', 'campaign')}: {exc}")
            return
    changes = classify_search_terms(rows, thresholds)
    if not changes:
        st.info("No search terms crossed the configured thresholds.")
        return
    st.dataframe([{"Term": change.term, "Campaign": change.campaign, "Action": change.action,
                   "Current bid": str(change.current_bid), "Suggested bid": (str(change.suggested_bid)
                                                                                if change.suggested_bid is not None else "—"),
                   "Estimated monthly savings or gain": str(change.estimated_monthly_savings_or_gain),
                   "Rationale": change.rationale} for change in changes], hide_index=True, width="stretch")


def _targeting(ctx: AppContext) -> None:
    st.subheader("Targeting suggestions from recorded niche research")
    with session_scope(ctx.session_factory) as session:
        niches = research.list_niches(session)
        if not niches:
            st.info("Record a niche in Market Scanner first.")
            return
        labels = {n.id: n.name for n in niches}
        niche_id = st.selectbox("Research niche", list(labels), format_func=labels.get, key="ad_target_niche")
        niche = research.get_niche(session, niche_id)
        competitors = research.list_competitors(session, niche_id)
        source = [(row.asin, row.title) for row in competitors]
        result = recommend_targeting(category=niche.category_name, competitors=source)
    if result.insufficient_data:
        st.warning("Insufficient data: " + (result.reason or "record competitor data or a category"))
        return
    st.caption("Suggestions are review prompts. Confirm ASINs and category eligibility in Ads before acting.")
    st.dataframe([{"Target type": item.kind, "Target": item.target, "Confidence": f"{item.confidence:.0%}",
                   "Rationale": item.rationale} for item in result.suggestions], hide_index=True, width="stretch")


ALREADY_OFF, OWN_AMOUNT, ESTIMATE = "already", "own", "estimate"
PRINTING_CHOICES = {ALREADY_OFF: "Already taken off, as KDP reports it", OWN_AMOUNT: "Take off an amount I enter",
                    ESTIMATE: "Take off an estimate from KDP's printing costs"}


def _manual_royalty() -> RoyaltyRow | None:
    st.markdown("**Add a royalty by hand**")
    with st.form("manual_royalty_entry"):
        cols = st.columns(3)
        day = cols[0].date_input("Royalty date", value=date.today().replace(day=1))
        title = cols[1].text_input("Book title")
        royalties = cols[2].number_input("Royalty (USD)", min_value=0.0, step=1.0)
        units = st.number_input("Copies sold", min_value=0, step=1, value=0,
                                help="Needed for the break-even ACoS, which compares one copy with one copy.")
        printing = st.selectbox("Printing cost", list(PRINTING_CHOICES), format_func=PRINTING_CHOICES.get,
                                help="KDP's royalty for a paperback already has printing taken off. Choose another "
                                     "line only when you typed a royalty from before printing.")
        amount = st.number_input("Printing cost for all copies (only for an amount you enter)", min_value=0.0,
                                 step=1.0)
        e1, e2, e3 = st.columns(3)
        paper = e1.selectbox("Paper and ink (estimate)", list(PRINT_COSTS),
                             format_func=lambda key: PAPER_TYPE_LABELS[PaperType(key)])
        pages = e2.number_input("Pages (estimate)", min_value=24, max_value=828, step=2, value=120)
        trim = e3.selectbox("Book size (estimate)", [t.key for t in DEFAULT_SPEC.trim_sizes],
                            index=[t.key for t in DEFAULT_SPEC.trim_sizes].index("6x9"),
                            format_func=lambda key: DEFAULT_SPEC.trim(key).label)
        submitted = st.form_submit_button("Add this royalty")
    if not submitted:
        return None
    if not title.strip():
        st.error("Enter the book title.")
        return None
    cost = Decimal(0)
    if printing == OWN_AMOUNT:
        cost = Decimal(str(amount))
    elif printing == ESTIMATE:
        cost = print_cost_from_market_rules(paper_type=paper, page_count=int(pages), units=int(units), trim=trim)
    row = RoyaltyRow(day, title.strip(), Decimal(str(royalties)) - cost, "USD", cost, int(units))
    st.session_state.setdefault("ad_manual_royalties", []).append(row)
    return row


def _amount(value: Decimal) -> str:
    return f"{value.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)}"


def _profit() -> None:
    st.subheader("True profit by title")
    st.caption("Upload either Ads report type. Choose one spend source if both are uploaded to avoid double counting.")
    templates = st.columns(3)
    templates[0].download_button("Campaign CSV template", campaign_template_csv(),
                                 file_name="amazon_ads_campaign_template.csv", mime="text/csv",
                                 key="ad_campaign_template")
    templates[1].download_button("KDP royalty CSV template", template_csv(SalesReportKind.ROYALTY),
                                 file_name="kdp_royalty_template.csv", mime="text/csv", key="ad_royalty_template")
    templates[2].download_button("Search term CSV template", "date,campaign,search_term,impressions,clicks,spend,orders,sales,current_bid,title,currency\n",
                                 file_name="amazon_ads_search_terms_template.csv", mime="text/csv",
                                 key="ad_profit_search_template")
    col1, col2 = st.columns(2)
    search_file = col1.file_uploader("Search term CSV", type=["csv"], key="ad_profit_search", max_upload_size=25)
    campaign_file = col2.file_uploader("Campaign CSV", type=["csv"], key="ad_profit_campaign", max_upload_size=25)
    royalty_file = st.file_uploader("KDP royalty CSV", type=["csv"], key="ad_profit_royalty", max_upload_size=25)
    ads = []
    ads_provider = CsvAdsReportProvider()
    if search_file and campaign_file:
        spend_source = st.radio("Ads spend source", ["Search term report", "Campaign report"], horizontal=True)
    else:
        spend_source = "Search term report" if search_file else "Campaign report"
    try:
        if spend_source == "Search term report" and search_file:
            ads = ads_provider.search_terms(search_file.name, search_file.getvalue())
        elif spend_source == "Campaign report" and campaign_file:
            ads = ads_provider.campaigns(campaign_file.name, campaign_file.getvalue())
        royalties = KdpRoyaltyCsvParser().parse(royalty_file.name, royalty_file.getvalue()) if royalty_file else []
    except AdReportError as exc:
        st.error(str(exc))
        return
    _manual_royalty()
    royalties.extend(st.session_state.get("ad_manual_royalties", []))
    if not ads and not royalties:
        st.info("Upload Ads and KDP reports or add a manual royalty row to calculate title profit.")
        return
    dates = [x.report_date for x in ads] + [x.report_date for x in royalties]
    c1, c2 = st.columns(2)
    start = c1.date_input("From", value=min(dates), key="ad_profit_from")
    end = c2.date_input("To", value=max(dates), key="ad_profit_to")
    if start > end:
        st.error("The start date is after the end date.")
        return
    results = true_profit(ads, royalties, start=start, end=end)
    if not results:
        st.info("No report rows match this date range.")
        return
    labels = [f"{row.title} ({row.currency})" for row in results]
    selected = st.selectbox("Break-even ACoS by title", range(len(results)), format_func=labels.__getitem__,
                            key="ad_break_even_title")
    break_even = results[selected].break_even_acos
    st.metric("Break-even ACoS · maximum affordable", "N/A" if break_even is None else f"{break_even:.1%}",
              help="The royalty of an average copy, divided by the price of an average copy sold through ads. Above "
                   "this ACoS, the ad sales of this title lose money under the uploaded figures.")
    if break_even is None:
        st.caption("Break-even ACoS needs copies sold in the royalty figures and at least one order from ads.")
    table = [{"Title": row.title, "Currency": row.currency, "Royalties": _amount(row.royalties), "Copies": row.units,
              "Ad spend": _amount(row.ad_spend), "Net profit": _amount(row.net_profit),
              "ROAS": "N/A" if row.roas is None else f"{row.roas:.2f}",
              "ACoS": "N/A" if row.acos is None else f"{row.acos:.1%}",
              "Break-even ACoS": "N/A" if row.break_even_acos is None else f"{row.break_even_acos:.1%}",
              "Printing (already taken off)": _amount(row.printing_cost)}
             for row in results]
    st.dataframe(table, hide_index=True, width="stretch")
    st.caption("Net profit is KDP's royalty minus ad spend. KDP takes printing and delivery off before it reports a "
               "royalty, so printing is shown but not taken off again. Page-read (KENP) earnings are not included.")
    out = io.StringIO(newline="")
    writer = csv.DictWriter(out, fieldnames=list(table[0]))
    writer.writeheader()
    writer.writerows([{**row, "Title": spreadsheet_safe(row["Title"])} for row in table])
    st.download_button("Download true-profit CSV", out.getvalue(), file_name="true-profit.csv", mime="text/csv",
                       key="ad_profit_export")
