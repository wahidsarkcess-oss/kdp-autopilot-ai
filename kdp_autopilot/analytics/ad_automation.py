"""CSV-only Amazon Ads analysis and title-level true-profit calculations.

Thresholds are deterministic and configurable per campaign.

KDP reports the royalty after it has taken off printing (paperbacks) or delivery
(70% Kindle plan), so nothing is taken off a second time here: net profit is the
reported royalty minus ad spend. Break-even ACoS compares one copy with one copy:
the royalty of an average copy sold, divided by the price of an average copy sold
through ads. Sales that did not come from ads therefore never raise it.
"""

from __future__ import annotations

import csv
import io
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Generic, TypeVar

from kdp_autopilot.analytics.kdp_reports import parse_sales_report
from kdp_autopilot.analytics.values import parse_decimal, parse_period, normalize_currency, PRIMARY_CURRENCY
from kdp_autopilot.files import check_text_upload
from kdp_autopilot.listing import market_rules
from kdp_autopilot.listing.rules import PrintCost, is_large_trim

T = TypeVar("T")


class AdReportError(ValueError):
    """The uploaded report is empty, malformed, or outside the documented schema."""


class ReportParser(ABC, Generic[T]):
    """Provider boundary for imported report data. CSV is the only adapter in this phase."""

    @abstractmethod
    def parse(self, filename: str, data: bytes) -> list[T]:
        """Validate report bytes and return normalized rows."""


@dataclass(frozen=True)
class AdThresholds:
    min_clicks: int = 10
    target_acos: Decimal = Decimal("0.30")
    watch_impressions: int = 1000
    max_watch_ctr: Decimal = Decimal("0.005")
    bid_change_fraction: Decimal = Decimal("0.15")

    def __post_init__(self):
        if self.min_clicks < 1 or self.watch_impressions < 1:
            raise ValueError("click and impression thresholds must be positive")
        if not Decimal("0") <= self.target_acos <= Decimal("1"):
            raise ValueError("target ACoS must be between 0 and 1")
        if not Decimal("0") <= self.max_watch_ctr <= Decimal("1"):
            raise ValueError("watch CTR must be between 0 and 1")
        if not Decimal("0") < self.bid_change_fraction <= Decimal("1"):
            raise ValueError("bid change fraction must be above 0 and at most 1")


@dataclass(frozen=True)
class SearchTermRow:
    report_date: date
    campaign: str
    term: str
    impressions: int
    clicks: int
    spend: Decimal
    orders: int
    sales: Decimal
    current_bid: Decimal
    title: str | None = None
    currency: str = PRIMARY_CURRENCY


@dataclass(frozen=True)
class CampaignRow:
    report_date: date
    campaign: str
    impressions: int
    clicks: int
    spend: Decimal
    orders: int
    sales: Decimal
    title: str | None = None
    currency: str = PRIMARY_CURRENCY


@dataclass(frozen=True)
class RoyaltyRow:
    """``royalties`` is what KDP pays, with printing already taken off; ``printing_cost`` is shown, never subtracted."""

    report_date: date
    title: str
    royalties: Decimal
    currency: str
    printing_cost: Decimal
    units: int = 0


@dataclass(frozen=True)
class ActionChange:
    term: str
    action: str
    current_bid: Decimal
    suggested_bid: Decimal | None
    rationale: str
    estimated_monthly_savings_or_gain: Decimal
    campaign: str


@dataclass(frozen=True)
class TargetingSuggestion:
    kind: str
    target: str
    rationale: str
    confidence: float


@dataclass(frozen=True)
class TargetingResult:
    suggestions: tuple[TargetingSuggestion, ...]
    insufficient_data: bool = False
    reason: str | None = None


@dataclass(frozen=True)
class ProfitRow:
    title: str
    currency: str
    royalties: Decimal  # as KDP reports them: printing is already taken off
    units: int
    ad_spend: Decimal
    printing_cost: Decimal
    net_profit: Decimal
    roas: Decimal | None
    acos: Decimal | None
    break_even_acos: Decimal | None


def _header(value: str) -> str:
    return "_".join("".join(ch.lower() if ch.isalnum() else " " for ch in value).split())


def _read_csv(filename: str, data: bytes, required: set[str], unique_by: set[str] | None = None
              ) -> list[dict[str, str]]:
    try:
        safe = check_text_upload(filename, data, allowed_extensions={"csv"}, max_bytes=10 * 1024 * 1024)
    except Exception as exc:
        raise AdReportError(str(exc)) from None
    try:
        reader = csv.DictReader(io.StringIO(safe.text, newline=""))
        headers = [_header(x or "") for x in (reader.fieldnames or [])]
        if not headers or not any(headers):
            raise AdReportError("The file is empty or has no header row")
        if len(headers) != len(set(headers)):
            raise AdReportError("The report has duplicate column names")
        missing = sorted(required - set(headers))
        if missing:
            raise AdReportError("Missing required columns: " + ", ".join(missing))
        rows = []
        seen = set()
        for line_number, raw in enumerate(reader, start=2):
            if not raw or not any((value or "").strip() for value in raw.values()):
                continue
            if None in raw:
                raise AdReportError(f"Row {line_number}: too many fields")
            row = {_header(k): (v or "").strip() for k, v in raw.items() if k is not None}
            key = tuple(row.get(name, "").casefold() for name in sorted(unique_by or required))
            if key in seen:
                raise AdReportError(f"Row {line_number}: duplicate report row")
            seen.add(key)
            rows.append(row)
        if not rows:
            raise AdReportError("The report has a header but no data rows")
        return rows
    except csv.Error as exc:
        raise AdReportError(f"The CSV could not be read: {exc}") from None


def _money(row: dict[str, str], key: str, *, allow_blank: bool = False) -> Decimal:
    raw = row.get(key, "")
    if allow_blank and not raw:
        return Decimal(0)
    try:
        value = parse_decimal(raw)
    except ValueError:
        value = None
    if value is None:
        raise ValueError(f"{key.replace('_', ' ').capitalize()}: enter a valid amount")
    if value < 0:
        raise ValueError(f"{key.replace('_', ' ').capitalize()}: negative values are not allowed")
    return value


def _integer(row: dict[str, str], key: str, *, allow_blank: bool = False) -> int:
    raw = row.get(key, "")
    if allow_blank and not raw:
        return 0
    try:
        value = Decimal(raw.replace(",", ""))
    except (InvalidOperation, AttributeError):
        raise ValueError(f"{key.replace('_', ' ').capitalize()}: enter a whole number") from None
    if value != value.to_integral_value() or value < 0:
        raise ValueError(f"{key.replace('_', ' ').capitalize()}: enter a non-negative whole number")
    return int(value)


class SearchTermCsvParser(ReportParser[SearchTermRow]):
    """Amazon Ads search term export. Required normalized columns are documented in docs/AD_AUTOMATION.md."""

    REQUIRED = {"date", "campaign", "search_term", "impressions", "clicks", "spend", "orders", "sales", "current_bid"}

    def parse(self, filename: str, data: bytes) -> list[SearchTermRow]:
        parsed = []
        unique = {"date", "campaign", "search_term"}
        for number, row in enumerate(_read_csv(filename, data, self.REQUIRED, unique), start=2):
            try:
                try:
                    period = parse_period(row["date"])
                except ValueError as exc:
                    raise ValueError(f"Date: {exc}") from None
                if period is None or period[0] != period[1]:
                    raise ValueError("Date: use a day, for example 2025-03-14")
                campaign, term = row["campaign"].strip(), row["search_term"].strip()
                if not campaign or not term:
                    raise ValueError("Campaign and search term are required")
                currency = normalize_currency(row.get("currency")) or PRIMARY_CURRENCY
                impressions, clicks = _integer(row, "impressions"), _integer(row, "clicks")
                if clicks > impressions:
                    raise ValueError("Clicks cannot exceed impressions")
                parsed.append(SearchTermRow(period[0], campaign, term, impressions,
                                            clicks, _money(row, "spend"),
                                            _integer(row, "orders"), _money(row, "sales"),
                                            _money(row, "current_bid"), row.get("title") or None, currency))
            except ValueError as exc:
                raise AdReportError(f"Row {number}: {exc}") from None
        return parsed


class CampaignCsvParser(ReportParser[CampaignRow]):
    REQUIRED = {"date", "campaign", "impressions", "clicks", "spend", "orders", "sales"}

    def parse(self, filename: str, data: bytes) -> list[CampaignRow]:
        parsed = []
        unique = {"date", "campaign"}
        for number, row in enumerate(_read_csv(filename, data, self.REQUIRED, unique), start=2):
            try:
                try:
                    period = parse_period(row["date"])
                except ValueError as exc:
                    raise ValueError(f"Date: {exc}") from None
                if period is None or period[0] != period[1]:
                    raise ValueError("Date: use a day, for example 2025-03-14")
                if not row["campaign"].strip():
                    raise ValueError("Campaign is required")
                impressions, clicks = _integer(row, "impressions"), _integer(row, "clicks")
                if clicks > impressions:
                    raise ValueError("Clicks cannot exceed impressions")
                parsed.append(CampaignRow(period[0], row["campaign"].strip(), impressions,
                                          clicks, _money(row, "spend"), _integer(row, "orders"),
                                          _money(row, "sales"), row.get("title") or None,
                                          normalize_currency(row.get("currency")) or PRIMARY_CURRENCY))
            except ValueError as exc:
                raise AdReportError(f"Row {number}: {exc}") from None
        return parsed


class KdpRoyaltyCsvParser(ReportParser[RoyaltyRow]):
    """Adapter over the established KDP royalty parser; the KDP source schema stays centralized there."""

    def parse(self, filename: str, data: bytes) -> list[RoyaltyRow]:
        try:
            preview = parse_sales_report(filename, data)
        except (ValueError, OSError) as exc:
            raise AdReportError(str(exc)) from None
        if preview.errors:
            details = "; ".join(f"row {item.row}: {item.message}" for item in preview.errors[:5])
            raise AdReportError("KDP royalty report contains invalid rows: " + details)
        if preview.kind.value != "ROYALTY":
            raise AdReportError("Choose a KDP royalty report, not KENP or orders")
        out = []
        for line in preview.lines:
            title = line.title or line.identifier
            if not title or line.royalty_micros is None:
                continue
            royalty = Decimal(line.royalty_micros) / 1_000_000
            printing_per_unit = Decimal(line.manufacturing_cost_micros or 0) / 1_000_000
            printing = printing_per_unit * max(line.effective_net_units or 0, 0)
            # KDP has already taken this cost off the royalty; it is kept only to show it.
            out.append(RoyaltyRow(line.period_start, title, royalty, line.currency or PRIMARY_CURRENCY,
                                  printing, line.effective_net_units or 0))
        if not out:
            raise AdReportError("The KDP report has no rows with both title and royalty")
        return out


def print_cost_from_market_rules(*, paper_type: str, page_count: int, units: int = 1,
                                 trim: str | None = None) -> Decimal:
    """Estimate print cost using the versioned KDP assumptions; callers must label it an estimate.

    ``trim`` ("8.5x11") matters: KDP charges more to print a large book.
    """
    if paper_type not in market_rules.PRINT_COSTS:
        raise ValueError("Choose a supported paper type")
    if isinstance(page_count, bool) or page_count < 1 or units < 0:
        raise ValueError("Page count must be positive and units cannot be negative")
    # The same sum the listing pages use, so a book never has two printing costs.
    per_copy = PrintCost(**market_rules.PRINT_COSTS[paper_type]).cost(page_count, large=is_large_trim(trim))
    return Decimal(str(per_copy)) * units


def _by_term(rows: list[SearchTermRow]) -> list[SearchTermRow]:
    """One row per campaign, search term and currency over the whole report, in the order terms first appear.

    A daily export has a row for every day. Judging each day on its own let a term that wastes a little every day
    never reach a threshold, and gave one term two opposite actions. The bid is the one on the latest day.
    """
    totals: dict[tuple[str, str, str], SearchTermRow] = {}
    for row in rows:
        key = (row.campaign, row.term, row.currency)
        seen = totals.get(key)
        if seen is None:
            totals[key] = row
            continue
        latest = row if row.report_date >= seen.report_date else seen
        totals[key] = SearchTermRow(
            report_date=latest.report_date, campaign=row.campaign, term=row.term,
            impressions=seen.impressions + row.impressions, clicks=seen.clicks + row.clicks,
            spend=seen.spend + row.spend, orders=seen.orders + row.orders, sales=seen.sales + row.sales,
            current_bid=latest.current_bid, title=seen.title or row.title, currency=row.currency)
    return list(totals.values())


def classify_search_terms(rows: list[SearchTermRow], thresholds_by_campaign: dict[str, AdThresholds] | None = None,
                          *, observed_days: int | None = None) -> list[ActionChange]:
    """Apply WASTE, WINNER, WATCH rules in that order to each search term's totals over the whole report;
    savings/gain are explicitly linear estimates."""
    thresholds_by_campaign = thresholds_by_campaign or {}
    days = max(observed_days or len({row.report_date for row in rows}) or 1, 1)
    changes = []
    for row in _by_term(rows):
        rules = thresholds_by_campaign.get(row.campaign, AdThresholds())
        if row.clicks >= rules.min_clicks and row.orders == 0:
            changes.append(ActionChange(row.term, "NEGATE_EXACT", row.current_bid, None,
                                        f"{row.clicks} clicks and zero orders; meets waste threshold {rules.min_clicks}.",
                                        (row.spend / days * Decimal(30)).quantize(Decimal("0.01")), row.campaign))
        elif row.orders > 0 and row.sales > 0 and row.spend / row.sales <= rules.target_acos:
            suggested = (row.current_bid * (1 + rules.bid_change_fraction)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            gain = (row.sales / days * Decimal(30) * rules.bid_change_fraction).quantize(Decimal("0.01"))
            changes.append(ActionChange(row.term, "RAISE_BID", row.current_bid, suggested,
                                        f"ACoS {row.spend / row.sales:.1%} is at or below target {rules.target_acos:.1%}.",
                                        gain, row.campaign))
        elif row.impressions >= rules.watch_impressions and row.clicks / row.impressions <= rules.max_watch_ctr:
            action = "PAUSE" if row.clicks == 0 else "LOWER_BID"
            suggested = None if action == "PAUSE" else (row.current_bid * (1 - rules.bid_change_fraction)).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP)
            estimated = (row.spend / days * Decimal(30) * rules.bid_change_fraction).quantize(Decimal("0.01"))
            changes.append(ActionChange(row.term, action, row.current_bid, suggested,
                                        f"CTR {row.clicks / row.impressions:.2%} is at or below watch threshold {rules.max_watch_ctr:.2%}.",
                                        estimated, row.campaign))
    return changes


def recommend_targeting(*, category: str | None, competitors: list[tuple[str | None, str | None]],
                        minimum_asins: int = 3) -> TargetingResult:
    """Use only recorded P1 niche data. ASINs and category strings are never fetched or inferred."""
    asins = sorted({asin.strip().upper() for asin, _ in competitors if asin and len(asin.strip()) == 10})
    if len(asins) < minimum_asins and not (category and category.strip()):
        return TargetingResult((), True, f"Need at least {minimum_asins} recorded competitor ASINs or a saved niche category.")
    suggestions = [TargetingSuggestion("PRODUCT", asin,
                                       "Recorded competitor ASIN from this niche; review relevance and current availability.",
                                       min(0.95, 0.55 + 0.05 * len(asins))) for asin in asins]
    if category and category.strip():
        suggestions.append(TargetingSuggestion("CATEGORY", category.strip(),
                                               "Saved P1 niche category; check category targeting eligibility and refine before use.",
                                               0.60 if len(asins) < minimum_asins else 0.75))
    return TargetingResult(tuple(suggestions))


@dataclass
class _Totals:
    royalties: Decimal = Decimal(0)
    printing: Decimal = Decimal(0)
    units: int = 0
    units_unknown: bool = False
    spend: Decimal = Decimal(0)
    sales: Decimal = Decimal(0)
    orders: int = 0


def break_even_acos(*, royalties: Decimal, units: int, ad_sales: Decimal, ad_orders: int) -> Decimal | None:
    """The highest ACoS at which an ad sale still pays for its ad, or None without copies and ad orders to compare.

    (royalties / copies sold) / (ad sales / ad orders). For example a $3.55 royalty on a $9.99 book gives 35.5%:
    spending more than $3.55 on ads for each copy the ads sell loses money.
    """
    if units <= 0 or ad_orders <= 0 or ad_sales <= 0:
        return None
    return max(Decimal(0), (royalties * ad_orders) / (ad_sales * units))


def true_profit(ads: list[CampaignRow] | list[SearchTermRow], royalties: list[RoyaltyRow], *,
                start: date | None = None, end: date | None = None) -> list[ProfitRow]:
    """Aggregate date-filtered reports by normalized title and currency without currency conversion."""
    groups: dict[tuple[str, str], _Totals] = {}
    for row in royalties:
        if start and row.report_date < start or end and row.report_date > end:
            continue
        bucket = groups.setdefault((row.title.strip(), row.currency), _Totals())
        bucket.royalties += row.royalties
        bucket.printing += row.printing_cost
        bucket.units += row.units
        # A royalty with no copies to go with it would make the royalty of one copy look too high.
        bucket.units_unknown |= row.units == 0 and row.royalties > 0
    for row in ads:
        if start and row.report_date < start or end and row.report_date > end:
            continue
        bucket = groups.setdefault(((row.title or row.campaign).strip(), row.currency), _Totals())
        bucket.spend += row.spend
        bucket.sales += row.sales
        bucket.orders += row.orders
    out = []
    for (title, currency), t in sorted(groups.items()):
        out.append(ProfitRow(
            title=title, currency=currency, royalties=t.royalties, units=t.units, ad_spend=t.spend,
            printing_cost=t.printing, net_profit=t.royalties - t.spend,
            roas=t.sales / t.spend if t.spend else None,
            acos=t.spend / t.sales if t.sales else None,
            break_even_acos=None if t.units_unknown else break_even_acos(
                royalties=t.royalties, units=t.units, ad_sales=t.sales, ad_orders=t.orders)))
    return out


def search_term_template_csv() -> str:
    return "date,campaign,search_term,impressions,clicks,spend,orders,sales,current_bid,title,currency\n"


def campaign_template_csv() -> str:
    return "date,campaign,impressions,clicks,spend,orders,sales,title,currency\n"


class AdsReportProvider(ABC):
    """Normalized Ads data source boundary for CSV now and a future authorized API adapter."""

    @abstractmethod
    def search_terms(self, filename: str, report: bytes) -> list[SearchTermRow]:
        """Return normalized search-term rows from the supplied source."""

    @abstractmethod
    def campaigns(self, filename: str, report: bytes) -> list[CampaignRow]:
        """Return normalized campaign rows from the supplied source."""


class CsvAdsReportProvider(AdsReportProvider):
    """Current report provider; its parsers validate owner-uploaded CSV only."""

    def search_terms(self, filename: str, report: bytes) -> list[SearchTermRow]:
        return SearchTermCsvParser().parse(filename, report)

    def campaigns(self, filename: str, report: bytes) -> list[CampaignRow]:
        return CampaignCsvParser().parse(filename, report)
