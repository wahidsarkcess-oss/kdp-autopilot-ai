"""Configurable KDP listing rules: limits, prices, royalty rates and printing costs.

KDP changes these numbers from time to time, so none of them is a hard-coded
limit. ``DEFAULT_RULES`` holds the starting values this build uses, taken from
KDP's published help pages (prices, royalties and printing costs last compared
in December 2026, v0.24). The owner can edit every value in the
KDP Listing Builder; the edited profile is saved in the database, and every
listing version stores a copy of the profile it was checked against. Compare
the values with KDP's current help pages before publishing.
"""

from __future__ import annotations

import math

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from kdp_autopilot.domain.enums import PaperType

LARGE_TRIM_WIDTH_IN = 6.12  # KDP prints a book wider or taller than this at its higher "large trim" cost
LARGE_TRIM_HEIGHT_IN = 9.0


def is_large_trim(trim: str | None) -> bool:
    """Whether KDP charges its large-trim printing cost for a trim size such as "8.5x11"."""
    if not trim:
        return False
    width, _, height = str(trim).lower().partition("x")
    try:
        return float(width) > LARGE_TRIM_WIDTH_IN or float(height) > LARGE_TRIM_HEIGHT_IN
    except ValueError:
        return False


class PrintCost(BaseModel):
    """Printing cost for one paper type on amazon.com, in US dollars.

    Books up to ``short_max_pages`` pages cost ``short_fixed``; longer books
    cost ``long_fixed`` plus ``long_per_page`` for every page. ``large_short_fixed``
    and ``large_long_per_page`` take their place for a large trim size
    (``is_large_trim``).
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    short_max_pages: int = Field(ge=0, le=2000)
    short_fixed: float = Field(ge=0, lt=100)
    long_fixed: float = Field(ge=0, lt=100)
    long_per_page: float = Field(ge=0, lt=1)
    large_short_fixed: float | None = Field(default=None, ge=0, lt=100)
    large_long_per_page: float | None = Field(default=None, ge=0, lt=1)

    def cost(self, pages: int, *, large: bool = False) -> float:
        short, per_page = self.short_fixed, self.long_per_page
        if large:
            short = short if self.large_short_fixed is None else self.large_short_fixed
            per_page = per_page if self.large_long_per_page is None else self.large_long_per_page
        if pages <= self.short_max_pages:
            return round(short, 2)
        return round(self.long_fixed + per_page * pages, 2)


# KDP's large-trim values: (up to short_max_pages, each page of a longer book). Rules saved before v0.24 have none.
LARGE_TRIM_COSTS: dict[PaperType, tuple[float, float]] = {
    PaperType.BW_WHITE: (2.84, 0.017), PaperType.BW_CREAM: (2.84, 0.017),
    PaperType.STANDARD_COLOR_WHITE: (0.0, 0.0402), PaperType.PREMIUM_COLOR_WHITE: (4.20, 0.08),
}


class ListingRules(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    profile_note: str = Field(
        default="Starting values from KDP's help pages, compared in December 2026. KDP changes them from time to "
                "time: compare every number with KDP's current help pages before publishing.", max_length=500)
    marketplace: str = Field(default="amazon.com", min_length=3, max_length=50)
    currency: str = Field(default="USD", min_length=3, max_length=3)
    language: str = Field(default="English", min_length=2, max_length=40)
    title_subtitle_max_chars: int = Field(default=200, ge=20, le=1000)
    description_max_chars: int = Field(default=4000, ge=100, le=20000)
    description_min_chars: int = Field(default=150, ge=0, le=5000)
    keyword_slots: int = Field(default=7, ge=1, le=20)
    keyword_max_chars: int = Field(default=50, ge=5, le=200)
    max_categories: int = Field(default=3, ge=1, le=10)
    reading_age_min: int = Field(default=0, ge=0, le=99)
    reading_age_max: int = Field(default=18, ge=0, le=99)
    allowed_html_tags: tuple[str, ...] = ("b", "br", "em", "h4", "h5", "h6", "i", "li", "ol", "p", "strong", "u",
                                          "ul")
    kindle_min_price: float = Field(default=0.99, gt=0, lt=1000)
    kindle_max_price: float = Field(default=200.0, gt=0, lt=10000)
    kindle_70_min_price: float = Field(default=2.99, gt=0, lt=1000)
    kindle_70_max_price: float = Field(default=12.99, gt=0, lt=1000)
    kindle_70_rate: float = Field(default=0.70, gt=0, le=1)
    kindle_35_rate: float = Field(default=0.35, gt=0, le=1)
    kindle_delivery_per_mb: float = Field(default=0.15, ge=0, lt=10)
    paperback_max_price: float = Field(default=250.0, gt=0, lt=10000)
    paperback_rate: float = Field(default=0.60, gt=0, le=1)
    paperback_low_price_threshold: float = Field(default=9.99, ge=0, lt=1000)
    paperback_low_price_rate: float = Field(default=0.50, gt=0, le=1)
    print_costs: dict[PaperType, PrintCost] = Field(validate_default=True, default_factory=lambda: {
        PaperType.BW_WHITE: PrintCost(short_max_pages=110, short_fixed=2.30, long_fixed=1.00, long_per_page=0.012),
        PaperType.BW_CREAM: PrintCost(short_max_pages=110, short_fixed=2.30, long_fixed=1.00, long_per_page=0.012),
        PaperType.STANDARD_COLOR_WHITE: PrintCost(short_max_pages=0, short_fixed=0.0, long_fixed=1.00,
                                                  long_per_page=0.0255),
        PaperType.PREMIUM_COLOR_WHITE: PrintCost(short_max_pages=40, short_fixed=3.60, long_fixed=1.00,
                                                 long_per_page=0.065),
    })
    min_competitor_prices: int = Field(default=3, ge=1, le=50)

    @field_validator("allowed_html_tags")
    @classmethod
    def _tags(cls, value):
        out = tuple(sorted({t.strip().lower() for t in value if t.strip()}))
        for tag in out:
            if not tag.isalnum():
                raise ValueError(f"'{tag}' is not a tag name")
        return out

    @field_validator("print_costs")
    @classmethod
    def _costs(cls, value):
        missing = [p.value for p in PaperType if p not in value]
        if missing:
            raise ValueError("printing costs are missing for: " + ", ".join(missing))
        out = {}
        for paper, cost in value.items():
            short, per_page = LARGE_TRIM_COSTS.get(paper, (None, None))
            out[paper] = cost.model_copy(update={
                "large_short_fixed": short if cost.large_short_fixed is None else cost.large_short_fixed,
                "large_long_per_page": per_page if cost.large_long_per_page is None else cost.large_long_per_page})
        return out

    @model_validator(mode="after")
    def _consistent(self) -> "ListingRules":
        if self.kindle_min_price > self.kindle_max_price:
            raise ValueError("the Kindle minimum price must not be above the maximum")
        if self.kindle_70_min_price > self.kindle_70_max_price:
            raise ValueError("the 70% royalty price band is reversed")
        if self.reading_age_min > self.reading_age_max:
            raise ValueError("the reading age range is reversed")
        if self.description_min_chars > self.description_max_chars:
            raise ValueError("the description minimum must not be above the maximum")
        return self


DEFAULT_RULES = ListingRules()


def rules_from_json(raw: str | None) -> ListingRules:
    """The saved profile, or the defaults when nothing is saved."""
    if not raw:
        return DEFAULT_RULES
    return ListingRules.model_validate_json(raw)


# --- prices and royalties -----------------------------------------------------------------------

def _round_up(value: float) -> float:
    return math.ceil(round(value * 100, 6)) / 100


def printing_cost(rules: ListingRules, paper: PaperType, pages: int, trim: str | None = None) -> float:
    """What KDP charges to print one copy. ``trim`` ("8.5x11") matters: large books cost more to print."""
    return rules.print_costs[paper].cost(pages, large=is_large_trim(trim))


def paperback_rate(rules: ListingRules, price: float) -> float:
    return rules.paperback_low_price_rate if price < rules.paperback_low_price_threshold else rules.paperback_rate


def minimum_paperback_price(rules: ListingRules, paper: PaperType, pages: int, trim: str | None = None) -> float:
    """The lowest list price whose royalty covers the printing cost."""
    cost = printing_cost(rules, paper, pages, trim)
    low = _round_up(cost / rules.paperback_low_price_rate)
    if low < rules.paperback_low_price_threshold:
        return low
    return max(rules.paperback_low_price_threshold, _round_up(cost / rules.paperback_rate))


def paperback_royalty(rules: ListingRules, price: float, paper: PaperType, pages: int,
                      trim: str | None = None) -> float:
    """Estimated royalty per paperback sold on amazon.com (before tax). Can be negative."""
    return round(price * paperback_rate(rules, price) - printing_cost(rules, paper, pages, trim), 2)


def kindle_delivery_cost(rules: ListingRules, size_bytes: int) -> float:
    return round(rules.kindle_delivery_per_mb * size_bytes / (1024 * 1024), 2)


def kindle_royalty(rules: ListingRules, price: float, plan_70: bool, size_bytes: int) -> float:
    """Estimated royalty per eBook sold on amazon.com (before tax)."""
    if plan_70:
        return round((price - kindle_delivery_cost(rules, size_bytes)) * rules.kindle_70_rate, 2)
    return round(price * rules.kindle_35_rate, 2)


def median_price(prices_cents: list[int], minimum: int) -> float | None:
    """The median of competitor prices, or None with fewer than ``minimum`` prices. Never invented."""
    values = sorted(p for p in prices_cents if p and p > 0)
    if len(values) < minimum:
        return None
    mid = len(values) // 2
    cents = values[mid] if len(values) % 2 else (values[mid - 1] + values[mid]) / 2
    return round(cents / 100, 2)


def isbn13_valid(isbn: str) -> bool:
    digits = isbn.replace("-", "").replace(" ", "")
    if len(digits) != 13 or not digits.isdigit() or not digits.startswith(("978", "979")):
        return False
    total = sum(int(d) * (1 if i % 2 == 0 else 3) for i, d in enumerate(digits[:12]))
    return (10 - total % 10) % 10 == int(digits[12])
