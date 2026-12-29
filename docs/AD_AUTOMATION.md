# Ads automation and true profit

Enable **Ads and True Profit** with `KDP_FEATURE_AD_AUTOMATION=true`. It is off by default. The page analyzes uploaded
CSV files and provides review suggestions; it never changes bids, creates negative keywords, or contacts Amazon.

## Report schemas

Headers are case-insensitive; spaces and punctuation are normalized to underscores. Amounts accept ordinary currency
formats such as `$1,234.50`; counts must be non-negative whole numbers. Dates must be daily dates such as `2025-03-14`.
Rows with negative spend, sales, bids, counts, invalid dates, repeated search terms within a campaign/day, or repeated
campaign/day rows are refused with a row-specific message. Blank files and missing required columns are refused.

### Search term report

Required columns: `date,campaign,search_term,impressions,clicks,spend,orders,sales,current_bid`. Optional columns:
`title,currency`. Use `amazon_ads_search_terms_template.csv` from the page. One row per date, campaign and normalized term.

### Campaign report

Required columns: `date,campaign,impressions,clicks,spend,orders,sales`. Optional columns: `title,currency`. Use
`amazon_ads_campaign_template.csv`. One row per date and campaign. When both Ads report types are uploaded for true
profit, choose exactly one as the spend source; the UI never adds both together.

### KDP royalty report

Upload a KDP royalty CSV using KDP's `Royalty Date` (or `Date`), `Title` (or `ASIN/ISBN`), `Royalty`, and `Marketplace`
columns. Other recognized KDP columns include `Format`, `Units Sold`, `Units Refunded`, `Net Units Sold`, and
`Avg. Manufacturing Cost`. This uses the existing KDP parser and schema in `analytics/kdp_reports.py`. A per-unit
manufacturing cost from the report is multiplied by net units. Manual entry supports direct printing cost or an
estimate based on paper type and page count from `listing/market_rules.py`.

## Search term actions

Thresholds can be set separately for each campaign in the report table. Defaults:

| Rule | Default | Suggested action |
|---|---:|---|
| Clicks and zero orders | At least 10 clicks | `NEGATE_EXACT`; estimated monthly savings = observed spend / distinct report days × 30 |
| Orders with efficient ads | ACoS at most 30% | `RAISE_BID` by 15%; estimated monthly gain = attributed sales / report days × 30 × bid increase fraction |
| Low click-through | At least 1,000 impressions and CTR at most 0.5% | `LOWER_BID` by 15% when there are clicks; otherwise `PAUSE` |

The monthly numbers are linear estimates, not causal predictions. Bid changes and negative keywords are suggestions
only. The owner must verify the report, campaign, term, and current Ads settings before applying any change.

## Targeting suggestions

Select a P1 niche in the page. Product targets come only from recorded 10-character competitor ASINs. A saved niche
category creates a category suggestion. If neither at least three recorded competitor ASINs nor a saved category is
available, the recommender returns an explicit insufficient-data reason. Confidence is a deterministic data-coverage
indicator, not an expected performance probability. Product confidence is `min(0.95, 0.55 + 0.05 × recorded ASIN
count)`; category confidence is 0.60 when fewer than three ASINs are recorded and 0.75 otherwise.

## True-profit formulas

For each title and currency within the chosen date range:

```text
net profit       = gross KDP royalties - printing cost - Ads spend
ROAS             = Ads-attributed sales / Ads spend
ACoS             = Ads spend / Ads-attributed sales
break-even ACoS  = max(0, (gross KDP royalties - printing cost) / Ads-attributed sales)
```

ROAS, ACoS, and break-even ACoS are shown as unavailable when their denominator is zero. Break-even ACoS is the
maximum ACoS supported by the uploaded royalty and printing figures for Ads-attributed sales. It is the prominent
per-title metric. The export is a CSV of the displayed title/currency rows. Currency amounts are never converted;
use one currency for a comparable calculation. A report title must match the Ads `title` field (otherwise campaign
name is used) for an accurate join.

## Provider interface

`ReportParser` is the parser boundary used by the CSV search-term, campaign, and KDP royalty adapters.
`AdsReportProvider` is the source boundary implemented by `CsvAdsReportProvider`; this phase deliberately ships no
Amazon Ads API implementation. A later authorized API provider can return the same row models without changing
scoring or profit formulas.

## Limitations

- CSV-only; there is no live Amazon Ads API integration or automatic campaign change execution.
- Report schemas are point-in-time layouts. Ads exports may change headers or meanings; validate fresh exports before use.
- Search-term monthly savings/gains are simple linear estimates from the selected date window and do not predict lift.
- Targeting confidence reflects available P1 records, not performance probability or current ASIN eligibility.
- Break-even ACoS depends on uploaded royalty data and printing assumptions. Manual printing estimates use
  `market_rules.py`, whose point-in-time KDP rates and costs must be checked against current KDP settings.
- Title matching is text-based. Unmatched or differently named campaigns can split spend and royalties into separate rows.
