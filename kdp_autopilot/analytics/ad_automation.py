"""CSV-only Amazon Ads analysis and title-level true-profit calculations.

Thresholds are deterministic and configurable per campaign. Break-even ACoS is
net royalty after printing cost divided by ad-attributed sales revenue.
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
    gross_royalties: Decimal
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
            if not line.title or line.royalty_micros is None:
                continue
            royalty = Decimal(line.royalty_micros) / 1_000_000
            printing_per_unit = Decimal(line.manufacturing_cost_micros or 0) / 1_000_000
            printing = printing_per_unit * max(line.effective_net_units or 0, 0)
            # KDP's report-provided manufacturing cost is preferred. Otherwise use market_rules estimates
            # only when a valid page-count and paper type are supplied separately by manual entry.
            out.append(RoyaltyRow(line.period_start, line.title, royalty, line.currency or PRIMARY_CURRENCY,
                                  printing, line.effective_net_units or 0))
        if not out:
            raise AdReportError("The KDP report has no rows with both title and royalty")
        return out


def print_cost_from_market_rules(*, paper_type: str, page_count: int, units: int = 1) -> Decimal:
    """Estimate print cost using the versioned KDP assumptions; callers must label it an estimate."""
    if paper_type not in market_rules.PRINT_COSTS:
        raise ValueError("Choose a supported paper type")
    if isinstance(page_count, bool) or page_count < 1 or units < 0:
        raise ValueError("Page count must be positive and units cannot be negative")
    config = market_rules.PRINT_COSTS[paper_type]
    if page_count <= config["short_max_pages"]:
        per_copy = Decimal(str(config["short_fixed"]))
    else:
        per_copy = Decimal(str(config["long_fixed"])) + Decimal(page_count) * Decimal(str(config["long_per_page"]))
    return (per_copy * units).quantize(Decimal("0.01"))


def classify_search_terms(rows: list[SearchTermRow], thresholds_by_campaign: dict[str, AdThresholds] | None = None,
                          *, observed_days: int | None = None) -> list[ActionChange]:
    """Apply WASTE, WINNER, WATCH rules in that order; savings/gain are explicitly linear estimates."""
    thresholds_by_campaign = thresholds_by_campaign or {}
    days = max(observed_days or len({row.report_date for row in rows}) or 1, 1)
    changes = []
    for row in rows:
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


def true_profit(ads: list[CampaignRow] | list[SearchTermRow], royalties: list[RoyaltyRow], *,
                start: date | None = None, end: date | None = None) -> list[ProfitRow]:
    """Aggregate date-filtered reports by normalized title and currency without currency conversion."""
    groups: dict[tuple[str, str], dict[str, Decimal]] = {}
    for row in royalties:
        if start and row.report_date < start or end and row.report_date > end:
            continue
        key = (row.title.strip(), row.currency)
        bucket = groups.setdefault(key, {"royalties": Decimal(0), "printing": Decimal(0), "spend": Decimal(0), "sales": Decimal(0)})
        bucket["royalties"] += row.royalties
        bucket["printing"] += row.printing_cost
    for row in ads:
        if start and row.report_date < start or end and row.report_date > end:
            continue
        title = (row.title or row.campaign).strip()
        key = (title, row.currency)
        bucket = groups.setdefault(key, {"royalties": Decimal(0), "printing": Decimal(0), "spend": Decimal(0), "sales": Decimal(0)})
        bucket["spend"] += row.spend
        bucket["sales"] += row.sales
    out = []
    for (title, currency), totals in sorted(groups.items()):
        margin_revenue = totals["royalties"] - totals["printing"]
        net = margin_revenue - totals["spend"]
        # Break-even ACoS = (royalties - printing cost) / Ads-attributed sales;
        # e.g. $6.993 net royalty / $9.99 sales = 70%, so $6.993 ad spend breaks even.
        out.append(ProfitRow(title, currency, totals["royalties"], totals["spend"], totals["printing"], net,
                             totals["sales"] / totals["spend"] if totals["spend"] else None,
                             totals["spend"] / totals["sales"] if totals["sales"] else None,
                             max(Decimal(0), margin_revenue / totals["sales"]) if totals["sales"] else None))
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
