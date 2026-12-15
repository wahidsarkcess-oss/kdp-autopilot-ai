"""Royalty calculations.

* ``KnownSum`` adds values while counting the unknown ones, so a total never
  hides missing data and a set of only unknown values gives ``None``, not 0.
* ``expected_royalty`` recalculates a royalty-report line from its prices and
  costs with KDP's published formulas (70% and 35% eBook plans, 60% paperback
  and hardcover, 40% expanded distribution) and compares it with the royalty
  KDP reported. KDP's figure is the one that counts; a difference is only a
  WARNING to look at (KDP rounds per sale and applies VAT, currency and
  promotion rules this app cannot see).
* ``kenp_royalty`` estimates KDP Select page-read earnings from the pages read
  and a per-page rate that the owner enters for each month and marketplace
  (KDP announces it after the month ends). Without a rate the estimate is
  unknown, never zero.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

from kdp_autopilot.analytics.values import MICROS, format_money
from kdp_autopilot.domain.enums import BookFormat, CheckStatus


@dataclass
class KnownSum:
    """Sum of the known values; ``missing`` counts the unknown ones."""

    total: int | None = None
    known: int = 0
    missing: int = 0

    def add(self, value: int | None) -> "KnownSum":
        if value is None:
            self.missing += 1
        else:
            self.total = (self.total or 0) + int(value)
            self.known += 1
        return self

    def extend(self, values) -> "KnownSum":
        for value in values:
            self.add(value)
        return self

    def merge(self, other: "KnownSum") -> "KnownSum":
        if other.total is not None:
            self.total = (self.total or 0) + other.total
        self.known += other.known
        self.missing += other.missing
        return self

    @property
    def complete(self) -> bool:
        return self.missing == 0 and self.known > 0


def royalty_rate(royalty_type: str | None) -> Decimal | None:
    """The plan percentage written in a report's royalty type ('70%', '35%', '60%', 'Standard 70%')."""
    if not royalty_type:
        return None
    match = re.search(r"(\d{2})\s*%", royalty_type) or re.fullmatch(r"\s*(\d{2})\s*", royalty_type)
    if not match:
        return None
    rate = int(match.group(1))
    if rate not in (35, 40, 50, 60, 70):
        return None
    return Decimal(rate) / 100


@dataclass(frozen=True)
class RoyaltyCheck:
    status: CheckStatus
    expected_micros: int | None
    reported_micros: int | None
    detail: str


def expected_royalty(
    *,
    book_format: BookFormat | None,
    royalty_type: str | None,
    net_units: int | None,
    list_price_micros: int | None,
    offer_price_micros: int | None,
    delivery_cost_micros: int | None,
    manufacturing_cost_micros: int | None,
    reported_micros: int | None,
    currency: str | None = "USD",
    transaction_type: str | None = None,
) -> RoyaltyCheck:
    """Recalculate one royalty line and compare it with the reported royalty."""

    def not_evaluable(why: str) -> RoyaltyCheck:
        return RoyaltyCheck(CheckStatus.NOT_EVALUABLE, None, reported_micros, why)

    if reported_micros is None:
        return not_evaluable("No royalty was reported on this line")
    if net_units is None:
        return not_evaluable("Units are unknown")
    if transaction_type and re.search(r"free|promo", transaction_type, re.I):
        expected = 0
        rate = None
    else:
        rate = royalty_rate(royalty_type)
        if rate is None:
            return not_evaluable(f"Royalty type '{royalty_type or 'blank'}' does not give a plan percentage")
        if book_format == BookFormat.KINDLE:
            price = offer_price_micros if offer_price_micros is not None else list_price_micros
            if price is None:
                return not_evaluable("No price on the line")
            if rate == Decimal("0.70"):
                if delivery_cost_micros is None:
                    return not_evaluable("70% plan line without a delivery cost")
                per_unit = (Decimal(price) - Decimal(delivery_cost_micros)) * rate
            else:
                per_unit = Decimal(price) * rate
        elif book_format in (BookFormat.PAPERBACK, BookFormat.HARDCOVER):
            price = list_price_micros if list_price_micros is not None else offer_price_micros
            if price is None or manufacturing_cost_micros is None:
                return not_evaluable("Print line without both a list price and a printing cost")
            per_unit = Decimal(price) * rate - Decimal(manufacturing_cost_micros)
        else:
            return not_evaluable("The format is unknown")
        expected = int((per_unit * net_units).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    difference = abs(expected - reported_micros)
    tolerance = max(MICROS // 100 * max(abs(net_units), 1), abs(reported_micros) // 100)  # 1 cent a unit or 1%
    text = (f"Recalculated {format_money(expected, currency)}"
            + (f" at {int(rate * 100)}%" if rate is not None else " (free or promotional line)")
            + f"; KDP reported {format_money(reported_micros, currency)}")
    if difference <= tolerance:
        return RoyaltyCheck(CheckStatus.PASS, expected, reported_micros, text)
    return RoyaltyCheck(CheckStatus.WARNING, expected, reported_micros,
                        text + ". KDP's figure counts; the difference may come from VAT, currency, promotions or "
                               "rounding. Check the line in your KDP report")


def kenp_royalty(pages: int | None, rate_micros_per_page: int | None) -> int | None:
    """Estimated page-read royalty in micro-units, or None when pages or the rate are unknown."""
    if pages is None or rate_micros_per_page is None:
        return None
    return pages * rate_micros_per_page


@dataclass
class RoyaltySummary:
    """Estimated and paid royalties for one currency, kept apart."""

    currency: str
    sales_royalty: KnownSum = field(default_factory=KnownSum)
    kenp_royalty: KnownSum = field(default_factory=KnownSum)
    paid: KnownSum = field(default_factory=KnownSum)

    @property
    def estimated_total(self) -> int | None:
        parts = [x.total for x in (self.sales_royalty, self.kenp_royalty) if x.total is not None]
        return sum(parts) if parts else None

    @property
    def estimated_complete(self) -> bool:
        return self.sales_royalty.missing == 0 and self.kenp_royalty.missing == 0
