"""Direct-royalty scenarios for Kindle Countdown Deals and Free Book Promotions.

All sales response and read-through values are owner assumptions. The module
never predicts a lift from a discount or treats free downloads as royalties.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from kdp_autopilot.listing.rules import ListingRules, kindle_royalty

COUNTDOWN_MIN_REGULAR_PRICE = 2.99
COUNTDOWN_MAX_REGULAR_PRICE = 24.99
COUNTDOWN_MIN_DECREASE = 1.00
COUNTDOWN_MIN_DAYS = 1
COUNTDOWN_MAX_DAYS = 7
FREE_PROMO_MAX_DAYS = 5


class PromotionError(ValueError):
    """Invalid promotion constraints or user scenario assumptions."""


@dataclass(frozen=True)
class CountdownScenario:
    discount_percent: int
    regular_price: float
    promo_price: float
    duration_days: int
    expected_daily_unit_multiplier: float
    expected_promo_units: float
    expected_promo_royalties: float
    baseline_royalties: float
    estimated_change_vs_baseline: float


@dataclass(frozen=True)
class FreePromoScenario:
    duration_days: int
    expected_free_downloads: float
    expected_lost_baseline_royalties: float
    assumed_incremental_paid_units: float
    assumed_readthrough_royalties: float
    estimated_change_vs_baseline: float


def countdown_scenarios(*, rules: ListingRules, regular_price: float, plan_70: bool, size_bytes: int,
                        baseline_paid_units_per_day: float,
                        expected_lift_by_discount: dict[int, float]) -> list[CountdownScenario]:
    """Enumerate one-price-level Countdown scenarios for whole-day durations.

    Each multiplier maps a discount percentage to expected promo units per
    baseline unit. It is supplied by the owner, not inferred from Amazon data.
    KDP permits up to five price increments; this model intentionally evaluates
    a single-price level at a time.
    """
    if not COUNTDOWN_MIN_REGULAR_PRICE <= regular_price <= COUNTDOWN_MAX_REGULAR_PRICE:
        raise PromotionError("Amazon.com Countdown Deals require a regular Kindle price from $2.99 to $24.99")
    if plan_70 and not rules.kindle_70_min_price <= regular_price <= rules.kindle_70_max_price:
        raise PromotionError("The regular price is outside the configured 70% royalty price band")
    if not math.isfinite(baseline_paid_units_per_day) or baseline_paid_units_per_day < 0 or size_bytes < 0:
        raise PromotionError("Daily sales and file size cannot be negative")
    if not expected_lift_by_discount:
        raise PromotionError("Enter at least one discount and its expected sales multiplier")
    regular_royalty = kindle_royalty(rules, regular_price, plan_70, size_bytes)
    out: list[CountdownScenario] = []
    for discount, multiplier in expected_lift_by_discount.items():
        if isinstance(discount, bool) or not 1 <= discount <= 99:
            raise PromotionError("Discount percentages must be whole numbers from 1 to 99")
        if not math.isfinite(multiplier) or multiplier < 0:
            raise PromotionError("Expected sales multipliers cannot be negative")
        promo_price = round(regular_price * (100 - discount) / 100, 2)
        if regular_price - promo_price + 1e-9 < COUNTDOWN_MIN_DECREASE:
            continue
        if promo_price < 0.99:
            continue
        promo_royalty = kindle_royalty(rules, promo_price, plan_70, size_bytes)
        for days in range(COUNTDOWN_MIN_DAYS, COUNTDOWN_MAX_DAYS + 1):
            baseline_units = baseline_paid_units_per_day * days
            promo_units = baseline_paid_units_per_day * multiplier * days
            baseline_total = round(baseline_units * regular_royalty, 2)
            promo_total = round(promo_units * promo_royalty, 2)
            out.append(CountdownScenario(
                discount_percent=discount, regular_price=round(regular_price, 2), promo_price=promo_price,
                duration_days=days, expected_daily_unit_multiplier=multiplier,
                expected_promo_units=round(promo_units, 2), expected_promo_royalties=promo_total,
                baseline_royalties=baseline_total,
                estimated_change_vs_baseline=round(promo_total - baseline_total, 2),
            ))
    return sorted(out, key=lambda row: (-row.estimated_change_vs_baseline, row.discount_percent,
                                        row.duration_days))


def best_countdown_scenario(**kwargs) -> CountdownScenario | None:
    """Return the highest modeled royalty change, or None if no valid plan exists."""
    scenarios = countdown_scenarios(**kwargs)
    return scenarios[0] if scenarios else None


def free_promo_scenarios(*, rules: ListingRules, regular_price: float, plan_70: bool, size_bytes: int,
                         baseline_paid_units_per_day: float, expected_free_downloads_per_day: float,
                         assumed_incremental_paid_units_per_free_day: float) -> list[FreePromoScenario]:
    """Compare 1..5 free-promo days; free copies earn no direct royalty.

    The read-through input is an explicit owner assumption of incremental paid
    units attributable to each promotion day. KENP is excluded because its
    realized per-page rate and attribution are not predictable here.
    """
    if not 0.99 <= regular_price <= rules.kindle_max_price:
        raise PromotionError("Regular Kindle price must be inside the configured Kindle price range")
    if plan_70 and not rules.kindle_70_min_price <= regular_price <= rules.kindle_70_max_price:
        raise PromotionError("The regular price is outside the configured 70% royalty price band")
    assumptions = (baseline_paid_units_per_day, expected_free_downloads_per_day,
                   assumed_incremental_paid_units_per_free_day)
    if any(not math.isfinite(value) or value < 0 for value in assumptions) or size_bytes < 0:
        raise PromotionError("Sales assumptions and file size cannot be negative")
    royalty = kindle_royalty(rules, regular_price, plan_70, size_bytes)
    scenarios = []
    for days in range(1, FREE_PROMO_MAX_DAYS + 1):
        lost = round(baseline_paid_units_per_day * days * royalty, 2)
        incremental_units = assumed_incremental_paid_units_per_free_day * days
        readthrough = round(incremental_units * royalty, 2)
        scenarios.append(FreePromoScenario(
            duration_days=days,
            expected_free_downloads=round(expected_free_downloads_per_day * days, 2),
            expected_lost_baseline_royalties=lost,
            assumed_incremental_paid_units=round(incremental_units, 2),
            assumed_readthrough_royalties=readthrough,
            estimated_change_vs_baseline=round(readthrough - lost, 2),
        ))
    return sorted(scenarios, key=lambda row: (-row.estimated_change_vs_baseline, row.duration_days))
