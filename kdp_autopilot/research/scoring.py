"""Opportunity scoring engine (pure functions, no database, no network).

Scores a niche from 0 to 100 using seven weighted factors. Each factor is
either scored from recorded evidence or marked NOT_EVALUABLE with the
information it is missing. Missing data is never treated as zero: the
overall score is the weighted average of the factors that could be scored,
and the share of weight they cover is reported.

Engine 3.0 scores competition, demand and pricing on the books that compete
with the owner's planned book: direct competitors count fully, related ones
at half weight, and indirect or unrelated books are shown but not scored.
Books that are not sorted yet all count, as in engine 2.0. Best Sellers Ranks
from different Amazon stores (Books, Kindle Store) are never mixed.

The result is INSUFFICIENT_DATA (with no overall score) when:
* fewer than ``MIN_COMPETITORS`` competitors have any market data, or
* estimated reader demand cannot be scored, or
* the scored factors cover less than ``MIN_WEIGHT_COVERAGE`` of the weight.

PURSUE needs an overall score of ``YES_SCORE``, enough confidence and
competition that is not hard. Competition is only one of seven factors, so
without that last rule a niche whose books have thousands of ratings each
could still be recommended. Scores saved before the rule are read with it too;
the saved numbers never change.

Every number here is an internal decision-support estimate. Best Sellers
Rank is used only as a relative demand signal; no sales figures are
calculated or implied. The score bands are documented heuristics, kept in
one place so they can be reviewed and tuned.
"""

from __future__ import annotations

import statistics
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timezone
from typing import Any

from kdp_autopilot.domain.enums import (
    SCORE_FACTOR_LABELS,
    BSR_STORE_LABELS,
    BookFormat,
    BsrStore,
    Confidence,
    Freshness,
    Recommendation,
    Relevance,
    ScoreFactor,
    ScoreStatus,
)
from kdp_autopilot.research.schemas import ScoringWeights

ENGINE_VERSION = "3.0"
MIN_COMPETITORS = 3
MIN_WEIGHT_COVERAGE = 0.70
FRESH_DAYS = 30
STALE_DAYS = 90
OWNER_BLEND = 0.30  # share of an owner judgment when blended with measured data
# How much each class counts when competition, demand and pricing are measured.
RELEVANCE_WEIGHTS: dict[Relevance | None, float] = {
    Relevance.DIRECT: 1.0, Relevance.RELATED: 0.5, None: 0.5, Relevance.INDIRECT: 0.0, Relevance.UNRELATED: 0.0,
}
LOW_MARKET_RELEVANCE = 0.40  # below this share of direct + related books, the list is mostly other books
CROWDED_DIRECT_SHARE = 0.60  # most of the list is the same book as yours
OPEN_DIRECT_SHARE = 0.25
CONCENTRATION_ADJUST = 5.0
# Competition score bands for the plain competition level (higher score = easier).
COMPETITION_LEVELS: tuple[tuple[float, str], ...] = ((65, "LOW"), (40, "MEDIUM"))
YES_SCORE = 70.0  # the overall score a PURSUE needs
HELD_BACK_REASON = "The score is high enough for a yes, but competition is hard, so the verdict stays at maybe"

DISCLAIMER = (
    "Internal decision-support estimate based only on the evidence recorded in this app. "
    "It is not a prediction of Amazon rankings or sales, and no sales figures are calculated. "
    "Best Sellers Rank is used only as a relative demand signal."
)

# (upper bound inclusive, score). Lower rank number = more demand.
BSR_BANDS: tuple[tuple[int, float], ...] = (
    (2_000, 100), (10_000, 90), (30_000, 75), (100_000, 60), (300_000, 40), (1_000_000, 20),
)
BSR_FLOOR = 5.0
# (upper bound exclusive, score). Fewer reviews on competing books = easier to compete.
REVIEW_BANDS: tuple[tuple[int, float], ...] = (
    (50, 95), (150, 80), (400, 65), (1_000, 45), (3_000, 25),
)
REVIEW_FLOOR = 10.0
# From this typical (median) number of ratings on, competition is hard.
HARD_RATINGS = max(bound for bound, score in REVIEW_BANDS if score >= COMPETITION_LEVELS[-1][0])
WEAK_RATING = 4.0  # competitors rated below this suggest unmet reader needs
# (minimum price in cents, score)
EBOOK_PRICE_BANDS: tuple[tuple[int, float], ...] = ((999, 90), (699, 75), (499, 60), (299, 45))
EBOOK_PRICE_FLOOR = 20.0
PRINT_PRICE_BANDS: tuple[tuple[int, float], ...] = ((1999, 90), (1499, 75), (999, 55), (699, 35))
PRINT_PRICE_FLOOR = 15.0

# Factors that can only come from owner research notes.
OWNER_ONLY_FACTORS = (
    ScoreFactor.CONTENT_GAPS,
    ScoreFactor.PRODUCTION_FEASIBILITY,
    ScoreFactor.LONG_TERM_RELEVANCE,
)


@dataclass(frozen=True)
class CompetitorObservation:
    title: str
    captured_at: datetime
    book_format: BookFormat | None = None
    price_cents: int | None = None
    rating: float | None = None
    review_count: int | None = None
    best_sellers_rank: int | None = None
    publication_date: date | None = None
    has_source: bool = False
    currency: str = "USD"  # prices are in the niche's store currency and never converted
    relevance: Relevance | None = None  # None: not sorted yet
    bsr_store: BsrStore | None = None  # None: older data, store not recorded
    list_position: int | None = None
    review_gain: int | None = None  # ratings gained since the previous session (never a sales figure)
    gain_days: int | None = None

    @property
    def has_market_data(self) -> bool:
        return any(
            v is not None for v in (self.price_cents, self.rating, self.review_count, self.best_sellers_rank)
        )


@dataclass(frozen=True)
class EvidenceItem:
    factor: ScoreFactor
    rating: int  # owner judgment 1 (poor) .. 5 (excellent)
    note: str
    observed_at: datetime
    source: str | None = None


@dataclass
class FactorResult:
    factor: ScoreFactor
    label: str
    weight: int
    score: float | None
    method: str
    evidence: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    data_points: int = 0

    @property
    def evaluated(self) -> bool:
        return self.score is not None


@dataclass
class OpportunityResult:
    status: ScoreStatus
    overall_score: float | None
    confidence: Confidence
    recommendation: Recommendation
    reasons: list[str]
    factors: list[FactorResult]
    missing_information: list[str]
    freshness: Freshness
    newest_evidence_at: datetime | None
    oldest_evidence_at: datetime | None
    newest_age_days: int | None
    weight_coverage: float
    competitor_count: int
    scored_at: datetime
    engine_version: str = ENGINE_VERSION
    disclaimer: str = DISCLAIMER
    competition_level: str | None = None  # LOW, MEDIUM or HIGH; None when competition was not scored
    demand_indicators: list[str] = field(default_factory=list)
    market_relevance: float | None = None  # share of sorted books that are direct or related
    direct_share: float | None = None  # share of sorted books that are direct
    scored_books: float | None = None  # weighted number of books measured (direct 1, related 0.5)

    def factor(self, factor: ScoreFactor) -> FactorResult:
        return next(f for f in self.factors if f.factor == factor)

    @property
    def competition_is_hard(self) -> bool:
        """Hard competition stands in the way of a yes, unless the owner gave the factor no weight at all."""
        factor = self.factor(ScoreFactor.COMPETITION)
        return factor.weight > 0 and (self.competition_level or _competition_level(factor)) == "HIGH"

    @property
    def held_back(self) -> bool:
        """The score would be enough for a yes, but competition is hard."""
        return self.overall_score is not None and self.overall_score >= YES_SCORE and self.competition_is_hard

    @property
    def rank_key(self) -> tuple[bool, bool, float]:
        """Sorts niches best first: a yes before any other verdict, then by score, unscored ones last."""
        return (self.overall_score is None, self.recommendation != Recommendation.PURSUE, -(self.overall_score or 0))

    @property
    def competition_difficulty_score(self) -> float | None:
        """0..100 where higher means harder; withheld when fewer than N competitors have data."""
        if self.competitor_count < MIN_COMPETITORS:
            return None
        opportunity = self.factor(ScoreFactor.COMPETITION).score
        return None if opportunity is None else round(100 - opportunity, 1)

    @property
    def competition_difficulty_reason(self) -> str | None:
        """Why a difficulty score is withheld, or None when a numeric score is available."""
        if self.competitor_count < MIN_COMPETITORS:
            return (f"Competition difficulty needs at least {MIN_COMPETITORS} competitors with recorded market "
                    f"data; this niche has {self.competitor_count}.")
        factor = self.factor(ScoreFactor.COMPETITION)
        if factor.score is None:
            return (factor.missing[0] if factor.missing else
                    "Competition difficulty is unavailable because the competition factor was not scored.")
        return None

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        return _jsonable(data)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "OpportunityResult":
        factors = [
            FactorResult(
                factor=ScoreFactor(f["factor"]), label=f["label"], weight=f["weight"], score=f["score"],
                method=f["method"], evidence=list(f["evidence"]), missing=list(f["missing"]),
                data_points=f["data_points"],
            )
            for f in data["factors"]
        ]

        def when(v):
            return datetime.fromisoformat(v) if v else None

        return _hold_back(cls(
            status=ScoreStatus(data["status"]),
            overall_score=data["overall_score"],
            confidence=Confidence(data["confidence"]),
            recommendation=Recommendation(data["recommendation"]),
            reasons=list(data["reasons"]),
            factors=factors,
            missing_information=list(data["missing_information"]),
            freshness=Freshness(data["freshness"]),
            newest_evidence_at=when(data["newest_evidence_at"]),
            oldest_evidence_at=when(data["oldest_evidence_at"]),
            newest_age_days=data["newest_age_days"],
            weight_coverage=data["weight_coverage"],
            competitor_count=data["competitor_count"],
            scored_at=when(data["scored_at"]),
            engine_version=data.get("engine_version", "2.0"),
            disclaimer=data.get("disclaimer", DISCLAIMER),
            competition_level=data.get("competition_level"),
            demand_indicators=list(data.get("demand_indicators") or []),
            market_relevance=data.get("market_relevance"),
            direct_share=data.get("direct_share"),
            scored_books=data.get("scored_books"),
        ))


def _hold_back(result: OpportunityResult) -> OpportunityResult:
    """No yes while competition is hard. Also applied when a saved result is read, so every page agrees."""
    if result.held_back:
        if result.recommendation == Recommendation.PURSUE:
            result.recommendation = Recommendation.INVESTIGATE_FURTHER
        if HELD_BACK_REASON not in result.reasons:
            result.reasons.insert(1, HELD_BACK_REASON)
    return result


def _jsonable(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_jsonable(v) for v in value]
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if hasattr(value, "value") and isinstance(value.value, str):
        return value.value
    return value


# --- band helpers -----------------------------------------------------------------

def bsr_score(rank: float) -> float:
    for bound, score in BSR_BANDS:
        if rank <= bound:
            return score
    return BSR_FLOOR


def review_score(median_reviews: float) -> float:
    for bound, score in REVIEW_BANDS:
        if median_reviews < bound:
            return score
    return REVIEW_FLOOR


def price_score(price_cents: int, book_format: BookFormat | None) -> float:
    if book_format == BookFormat.KINDLE:
        bands, floor = EBOOK_PRICE_BANDS, EBOOK_PRICE_FLOOR
    else:
        bands, floor = PRINT_PRICE_BANDS, PRINT_PRICE_FLOOR
    for minimum, score in bands:
        if price_cents >= minimum:
            return score
    return floor


def owner_score(items: Sequence[EvidenceItem]) -> float | None:
    """Average owner judgment, mapped from 1..5 to 0..100."""
    if not items:
        return None
    return round((statistics.fmean(i.rating for i in items) - 1) / 4 * 100, 1)


def _owner_lines(items: Sequence[EvidenceItem]) -> list[str]:
    lines = []
    for item in items:
        src = f" (source: {item.source})" if item.source else ""
        lines.append(f"Owner note, rated {item.rating}/5 on {item.observed_at:%Y-%m-%d}: {item.note}{src}")
    return lines


def _blend(measured: float, owner: float | None) -> float:
    if owner is None:
        return round(measured, 1)
    return round(measured * (1 - OWNER_BLEND) + owner * OWNER_BLEND, 1)


def weighted_median(pairs: Sequence[tuple[float, float]]) -> float:
    """Median of values with weights (the plain median when all weights are equal)."""
    items = sorted((v, w) for v, w in pairs if w > 0)
    if not items:
        raise ValueError("no weighted values")
    if len({w for _, w in items}) == 1:
        return float(statistics.median(v for v, _ in items))
    total = sum(w for _, w in items)
    running = 0.0
    for i, (value, weight) in enumerate(items):
        running += weight
        if running > total / 2:
            return float(value)
        if abs(running - total / 2) < 1e-9:
            return (value + items[i + 1][0]) / 2
    return float(items[-1][0])


@dataclass
class _Field:
    """The books that count for one measure, with their weights."""

    values: list[tuple[float, float]]  # (value, weight)
    books: list[CompetitorObservation]

    @property
    def weight(self) -> float:
        return round(sum(w for _, w in self.values), 2)

    def __len__(self) -> int:
        return len(self.values)


def _sorted(comps) -> bool:
    return any(c.relevance is not None for c in comps)


def _weight(c: CompetitorObservation, sorted_list: bool) -> float:
    return RELEVANCE_WEIGHTS[c.relevance] if sorted_list else 1.0


def _measure(comps, attr: str, *, keep=lambda c: True) -> _Field:
    sorted_list = _sorted(comps)
    books = [c for c in comps if getattr(c, attr) is not None and keep(c) and _weight(c, sorted_list) > 0]
    return _Field([(getattr(c, attr), _weight(c, sorted_list)) for c in books], books)


def _class_note(field_: _Field, comps) -> str:
    if not _sorted(comps):
        return f"{len(field_)} competitors"
    direct = sum(1 for c in field_.books if c.relevance == Relevance.DIRECT)
    related = len(field_) - direct
    return f"{direct} direct and {related} related competitors (related count half)"


def _age_days(when: datetime, now: datetime) -> int:
    return max(0, (now - when).days)


# --- factors ------------------------------------------------------------------------

_STORE_ORDER = {BsrStore.BOOKS: 0, None: 1, BsrStore.KINDLE_STORE: 2, BsrStore.AUDIBLE: 3}


def _store_name(store: BsrStore | None) -> str:
    return BSR_STORE_LABELS[store] if store else "a store that was not recorded"


def _rank_store(comps) -> tuple[BsrStore | None, list[tuple[BsrStore | None, _Field]]]:
    """The store whose ranks are scored (the one with most ranks) and the ranks of every store."""
    stores = sorted({c.bsr_store for c in comps if c.best_sellers_rank is not None}, key=_STORE_ORDER.get)
    groups = [(store, _measure(comps, "best_sellers_rank", keep=lambda c, s=store: c.bsr_store == s))
              for store in stores]
    groups = [(store, f) for store, f in groups if len(f)]
    if not groups:
        return None, []
    chosen = max(groups, key=lambda g: (len(g[1]), -_STORE_ORDER[g[0]]))[0]
    return chosen, groups


def _demand(comps, notes, weight) -> FactorResult:
    store, groups = _rank_store(comps)
    ranks = dict(groups).get(store) or _Field([], [])
    owner = [n for n in notes if n.factor == ScoreFactor.READER_DEMAND]
    result = FactorResult(ScoreFactor.READER_DEMAND, SCORE_FACTOR_LABELS[ScoreFactor.READER_DEMAND], weight,
                          None, "", data_points=len(ranks) + len(owner))
    labelled = len(groups) > 1 or (groups and store is not None)
    where = f" in {_store_name(store)}" if labelled else ""
    if len(ranks) >= MIN_COMPETITORS:
        median = weighted_median(ranks.values)
        measured = bsr_score(median)
        values = [v for v, _ in ranks.values]
        result.score = _blend(measured, owner_score(owner))
        result.method = "Median Best Sellers Rank of competing books (relative signal only)" + (
            ", blended 70/30 with owner notes" if owner else "")
        result.evidence.append(
            f"Median Best Sellers Rank{where} {median:,.0f} across {_class_note(ranks, comps)} "
            f"(best {min(values):,.0f}, worst {max(values):,.0f}); band score {measured:.0f}"
        )
    else:
        result.missing.append(
            f"Best Sellers Rank{where} for at least {MIN_COMPETITORS} competing books (have {len(ranks)})"
        )
        result.method = "Not evaluable: demand needs measured rank data; owner notes alone are not enough"
    for other, field_ in groups:
        if other != store:
            values = [v for v, _ in field_.values]
            result.evidence.append(
                f"{len(field_)} rank(s) in {_store_name(other)} (median {statistics.median(values):,.0f}) are "
                "kept apart: ranks from different Amazon stores are different scales and are not mixed")
    result.evidence.extend(_owner_lines(owner))
    return result


def _shares(comps) -> tuple[float | None, float | None, int]:
    """(market relevance, direct share, sorted books) of a sorted list."""
    sorted_books = [c for c in comps if c.relevance is not None]
    if not sorted_books:
        return None, None, 0
    n = len(sorted_books)
    direct = sum(1 for c in sorted_books if c.relevance == Relevance.DIRECT)
    related = sum(1 for c in sorted_books if c.relevance == Relevance.RELATED)
    return round((direct + related) / n, 4), round(direct / n, 4), n


def _competition(comps, notes, weight) -> FactorResult:
    counts = _measure(comps, "review_count")
    ratings = _measure(comps, "rating")
    owner = [n for n in notes if n.factor == ScoreFactor.COMPETITION]
    result = FactorResult(ScoreFactor.COMPETITION, SCORE_FACTOR_LABELS[ScoreFactor.COMPETITION], weight,
                          None, "", data_points=len(counts) + len(owner))
    if len(counts) >= MIN_COMPETITORS:
        median = weighted_median(counts.values)
        measured = review_score(median)
        result.evidence.append(
            f"Median review count {median:,.0f} across {_class_note(counts, comps)} "
            f"(highest {max(v for v, _ in counts.values):,.0f}); band score {measured:.0f}"
        )
        if len(ratings) >= MIN_COMPETITORS:
            weak = sum(w for v, w in ratings.values if v < WEAK_RATING) / ratings.weight
            bonus = round(weak * 10, 1)
            measured = min(100.0, measured + bonus)
            result.evidence.append(
                f"{weak:.0%} of {len(ratings)} rated competing books are below {WEAK_RATING} stars (+{bonus:g})"
            )
        _, direct_share, n_sorted = _shares(comps)
        if direct_share is not None and n_sorted >= MIN_COMPETITORS:
            if direct_share >= CROWDED_DIRECT_SHARE:
                measured = max(0.0, measured - CONCENTRATION_ADJUST)
                result.evidence.append(f"{direct_share:.0%} of the {n_sorted} sorted books are direct competitors, "
                                       f"so the list is crowded with books like yours (-{CONCENTRATION_ADJUST:g})")
            elif direct_share < OPEN_DIRECT_SHARE:
                measured = min(100.0, measured + CONCENTRATION_ADJUST)
                result.evidence.append(f"Only {direct_share:.0%} of the {n_sorted} sorted books are direct "
                                       f"competitors (+{CONCENTRATION_ADJUST:g})")
        result.score = _blend(measured, owner_score(owner))
        result.method = "Median review count of competing books, weakly rated books and direct share" + (
            ", blended 70/30 with owner notes" if owner else "")
    else:
        result.missing.append(
            f"Review counts for at least {MIN_COMPETITORS} competing books (have {len(counts)})")
        result.method = "Not evaluable: needs competitor review counts"
    result.evidence.extend(_owner_lines(owner))
    return result


def _pricing(comps, notes, weight) -> FactorResult:
    sorted_list = _sorted(comps)
    all_priced = [c for c in comps if c.price_cents is not None and _weight(c, sorted_list) > 0]
    priced = [c for c in all_priced if (c.currency or "USD") == "USD"]
    other = sorted({c.currency for c in all_priced if (c.currency or "USD") != "USD"})
    owner = [n for n in notes if n.factor == ScoreFactor.PRICING]
    result = FactorResult(ScoreFactor.PRICING, SCORE_FACTOR_LABELS[ScoreFactor.PRICING], weight,
                          None, "", data_points=len(priced) + len(owner))
    if other and len(priced) < MIN_COMPETITORS:
        result.evidence.append(
            f"{len(all_priced) - len(priced)} competitor prices are in {', '.join(other)}. The price bands are set "
            "for US dollars, so these prices are kept but not scored"
        )
        if owner:
            result.score = owner_score(owner)
            result.method = f"Average of {len(owner)} owner Pricing note(s), rated 1-5 (price bands are in US dollars)"
        else:
            result.method = "Not evaluable: price bands are set for US dollars"
            result.missing.append("An owner Pricing note (1-5) saying how these prices compare for this store")
        result.evidence.extend(_owner_lines(owner))
        return result
    if len(priced) >= MIN_COMPETITORS:
        pairs = [(price_score(c.price_cents, c.book_format), _weight(c, sorted_list)) for c in priced]  # type: ignore[arg-type]
        measured = sum(v * w for v, w in pairs) / sum(w for _, w in pairs)
        prices = sorted(c.price_cents for c in priced)  # type: ignore[type-var]
        result.score = _blend(measured, owner_score(owner))
        result.method = "Competitor list prices against format-specific bands" + (
            ", blended 70/30 with owner notes" if owner else "")
        result.evidence.append(
            f"{len(priced)} competitor prices from ${prices[0] / 100:.2f} to ${prices[-1] / 100:.2f}, "
            f"median ${statistics.median(prices) / 100:.2f}; band score {measured:.0f}"
        )
        by_format: dict[str, list[int]] = {}
        for c in priced:
            by_format.setdefault(c.book_format.value.title() if c.book_format else "Unknown format", []).append(
                c.price_cents)  # type: ignore[arg-type]
        if len(by_format) > 1:
            result.evidence.append("By format: " + "; ".join(
                f"{name} ${min(v) / 100:.2f} to ${max(v) / 100:.2f} ({len(v)})" for name, v in sorted(by_format.items())))
        unknown = sum(1 for c in priced if c.book_format is None)
        if unknown:
            result.evidence.append(f"{unknown} priced competitors have no format; print price bands were used")
    else:
        result.missing.append(f"Prices for at least {MIN_COMPETITORS} competitors (have {len(priced)})")
        result.method = "Not evaluable: needs competitor prices"
    result.evidence.extend(_owner_lines(owner))
    return result


def _owner_factor(factor: ScoreFactor, comps, notes, weight, hint: str,
                  context: Sequence[str] = ()) -> FactorResult:
    owner = [n for n in notes if n.factor == factor]
    result = FactorResult(factor, SCORE_FACTOR_LABELS[factor], weight, owner_score(owner), "",
                          data_points=len(owner))
    if owner:
        result.method = f"Average of {len(owner)} owner research note(s), rated 1-5"
        result.evidence.extend(_owner_lines(owner))
    else:
        result.method = "Not evaluable: needs owner research notes"
        result.missing.append(hint)
    result.evidence.extend(f"Context (not scored): {line}" for line in context)
    if factor == ScoreFactor.CONTENT_GAPS:
        ratings = [c.rating for c in comps if c.rating is not None]
        if len(ratings) >= MIN_COMPETITORS:
            weak = sum(1 for r in ratings if r < WEAK_RATING)
            result.evidence.append(
                f"Context (not scored): {weak} of {len(ratings)} rated competitors are below {WEAK_RATING} stars"
            )
    return result


def _evidence_quality(comps, notes, weight, now) -> FactorResult:
    result = FactorResult(ScoreFactor.EVIDENCE_QUALITY, SCORE_FACTOR_LABELS[ScoreFactor.EVIDENCE_QUALITY],
                          weight, None, "Quantity, completeness, sourcing and age of the recorded evidence",
                          data_points=len(comps) + len(notes))
    n = len(comps)
    quantity = min(n / 10, 1.0) * 35
    if n:
        fields = ("price_cents", "rating", "review_count", "best_sellers_rank", "book_format")
        completeness = statistics.fmean(
            sum(getattr(c, f) is not None for f in fields) / len(fields) for c in comps
        ) * 25
        sourcing = sum(c.has_source for c in comps) / n * 15
        recent = sum(_age_days(c.captured_at, now) <= STALE_DAYS for c in comps) / n * 15
    else:
        completeness = sourcing = recent = 0.0
    owner_part = min(len(notes) / 4, 1.0) * 10
    result.score = round(quantity + completeness + sourcing + recent + owner_part, 1)
    result.evidence.append(
        f"{n} competitors (quantity {quantity:.0f}/35), field completeness {completeness:.0f}/25, "
        f"with source links {sourcing:.0f}/15, captured within {STALE_DAYS} days {recent:.0f}/15, "
        f"{len(notes)} owner notes {owner_part:.0f}/10"
    )
    if n < 10:
        result.missing.append(f"More competitors (10 or more recommended, have {n})")
    return result


# --- overall ------------------------------------------------------------------------

def _freshness(comps, notes, now) -> tuple[Freshness, datetime | None, datetime | None, int | None]:
    stamps = [c.captured_at for c in comps] + [n.observed_at for n in notes]
    if not stamps:
        return Freshness.UNKNOWN, None, None, None
    newest, oldest = max(stamps), min(stamps)
    age = _age_days(newest, now)
    if age <= FRESH_DAYS:
        label = Freshness.FRESH
    elif age <= STALE_DAYS:
        label = Freshness.AGING
    else:
        label = Freshness.STALE
    return label, newest, oldest, age


def _competition_level(factor: FactorResult) -> str | None:
    if factor.score is None:
        return None
    for bound, level in COMPETITION_LEVELS:
        if factor.score >= bound:
            return level
    return "HIGH"


def _demand_indicators(comps, now) -> list[str]:
    """Plain signals shown beside the score. None of them is a sales figure, and none is scored here."""
    lines: list[str] = []
    sorted_list = _sorted(comps)
    counted = [c for c in comps if _weight(c, sorted_list) > 0]
    store, groups = _rank_store(comps)
    if groups:
        field_ = dict(groups)[store]
        lines.append(f"Best Sellers Rank known for {len(field_)} of {len(counted)} competing books"
                     + (f" ({_store_name(store)})" if store else ""))
        top = sum(1 for v, _ in field_.values if v <= 10_000)
        if top:
            lines.append(f"{top} competing book(s) rank inside the top 10,000")
    positions = [c.list_position for c in counted if c.list_position is not None]
    if positions:
        lines.append(f"{len(positions)} competing book(s) are on the pasted list, the highest at #{min(positions)}")
    gains = [(c.review_gain, c.gain_days) for c in counted if c.review_gain is not None and c.gain_days]
    if len(gains) >= MIN_COMPETITORS:
        per_month = statistics.median(g / d * 30 for g, d in gains)
        lines.append(f"Competing books gained a median of {per_month:,.0f} ratings a month between your two latest "
                     f"sessions ({len(gains)} books). Ratings show readers are active, not how many books sell")
    elif gains:
        lines.append(f"Ratings growth is known for {len(gains)} book(s); {MIN_COMPETITORS} are needed to show a median")
    ratings = [c.rating for c in counted if c.rating is not None]
    if len(ratings) >= MIN_COMPETITORS:
        lines.append(f"Average stars {statistics.fmean(ratings):.1f} across {len(ratings)} competing books")
    return lines


def _confidence(coverage: float, n_comps: int, freshness: Freshness) -> Confidence:
    if freshness in (Freshness.STALE, Freshness.UNKNOWN):
        return Confidence.LOW
    points = 0
    points += 2 if coverage >= 0.999 else 1 if coverage >= 0.85 else 0
    points += 2 if n_comps >= 10 else 1 if n_comps >= 5 else 0
    points += 2 if freshness == Freshness.FRESH else 1
    if points >= 5:
        return Confidence.HIGH
    if points >= 3:
        return Confidence.MEDIUM
    return Confidence.LOW


def score_opportunity(
    competitors: Sequence[CompetitorObservation],
    evidence: Sequence[EvidenceItem],
    weights: ScoringWeights | None = None,
    now: datetime | None = None,
    feasibility_hints: Sequence[str] = (),
) -> OpportunityResult:
    """Score one niche from its recorded competitors and owner notes."""
    weights = weights or ScoringWeights()
    now = now or datetime.now(timezone.utc)
    w = weights.weights
    comps = list(competitors)
    notes = list(evidence)

    factors = [
        _demand(comps, notes, w[ScoreFactor.READER_DEMAND]),
        _competition(comps, notes, w[ScoreFactor.COMPETITION]),
        _owner_factor(ScoreFactor.CONTENT_GAPS, comps, notes, w[ScoreFactor.CONTENT_GAPS],
                      "Owner notes on reader problems and content gaps (what readers want that books miss)"),
        _pricing(comps, notes, w[ScoreFactor.PRICING]),
        _evidence_quality(comps, notes, w[ScoreFactor.EVIDENCE_QUALITY], now),
        _owner_factor(ScoreFactor.PRODUCTION_FEASIBILITY, comps, notes, w[ScoreFactor.PRODUCTION_FEASIBILITY],
                      "Owner notes on production feasibility (can you produce this well, at what effort)",
                      feasibility_hints),
        _owner_factor(ScoreFactor.LONG_TERM_RELEVANCE, comps, notes, w[ScoreFactor.LONG_TERM_RELEVANCE],
                      "Owner notes on long-term relevance (evergreen or short-lived topic)"),
    ]

    scored = [f for f in factors if f.evaluated and f.weight > 0]
    coverage = round(sum(f.weight for f in scored) / 100, 4)
    sorted_list = _sorted(comps)
    competing = [c for c in comps if _weight(c, sorted_list) > 0]
    with_data = sum(1 for c in competing if c.has_market_data)
    relevance, direct_share, n_sorted = _shares(comps)
    extras = dict(
        competition_level=_competition_level(factors[1]),
        demand_indicators=_demand_indicators(comps, now),
        market_relevance=relevance, direct_share=direct_share,
        scored_books=round(sum(_weight(c, sorted_list) for c in competing), 2),
    )
    notes_on_list: list[str] = []
    if not sorted_list and comps:
        notes_on_list.append("Books are not sorted into direct and related competitors yet, so every book counts. "
                             "Describe your planned book in the Market Scanner to sort them")
    elif relevance is not None and relevance < LOW_MARKET_RELEVANCE and n_sorted >= MIN_COMPETITORS:
        notes_on_list.append(f"Only {relevance:.0%} of the {n_sorted} books are direct or related competitors, so "
                             "this list is mostly other kinds of books. A closer list would give a better reading")
    if sorted_list:
        left_out = len(comps) - len(competing)
        if left_out:
            notes_on_list.append(f"{left_out} indirect or unrelated book(s) are shown but not scored")
    freshness, newest, oldest, age = _freshness(comps, notes, now)
    missing = [m for f in factors if f.weight > 0 for m in f.missing]
    demand = factors[0]

    insufficient: list[str] = []
    if with_data < MIN_COMPETITORS:
        what = "direct or related competitor(s)" if sorted_list else "competitor(s)"
        insufficient.append(
            f"Only {with_data} {what} have market data; at least {MIN_COMPETITORS} are needed"
        )
    if demand.weight > 0 and not demand.evaluated:
        insufficient.append("Estimated reader demand could not be scored")
    if coverage < MIN_WEIGHT_COVERAGE:
        insufficient.append(
            f"Scored factors cover {coverage:.0%} of the weight; at least {MIN_WEIGHT_COVERAGE:.0%} is needed"
        )

    if insufficient:
        return OpportunityResult(
            status=ScoreStatus.INSUFFICIENT_DATA, overall_score=None, confidence=Confidence.LOW,
            recommendation=Recommendation.GATHER_MORE_DATA,
            reasons=insufficient + notes_on_list + ["Add the missing information below, then score again"],
            factors=factors, missing_information=missing, freshness=freshness, newest_evidence_at=newest,
            oldest_evidence_at=oldest, newest_age_days=age, weight_coverage=coverage,
            competitor_count=len(comps), scored_at=now, **extras,
        )

    overall = round(sum(f.score * f.weight for f in scored) / sum(f.weight for f in scored), 1)  # type: ignore[operator]
    confidence = _confidence(coverage, len(competing), freshness)
    if relevance is not None and relevance < LOW_MARKET_RELEVANCE and confidence != Confidence.LOW:
        confidence = Confidence.MEDIUM if confidence == Confidence.HIGH else Confidence.LOW
    if overall >= YES_SCORE and confidence != Confidence.LOW:
        rec = Recommendation.PURSUE
    elif overall >= 50:
        rec = Recommendation.INVESTIGATE_FURTHER
    else:
        rec = Recommendation.NOT_RECOMMENDED

    reasons = [f"Overall {overall:.1f}/100 with {confidence.value.lower()} confidence"]
    strong = sorted((f for f in scored if f.score >= 70), key=lambda f: -f.score)  # type: ignore[operator]
    weak = sorted((f for f in scored if f.score <= 40), key=lambda f: f.score)  # type: ignore[arg-type]
    if strong:
        reasons.append("Strengths: " + ", ".join(f"{f.label.lower()} ({f.score:.0f})" for f in strong[:3]))
    if weak:
        reasons.append("Weaknesses: " + ", ".join(f"{f.label.lower()} ({f.score:.0f})" for f in weak[:3]))
    unscored = [f.label.lower() for f in factors if not f.evaluated and f.weight > 0]
    if unscored:
        reasons.append(f"Not scored ({1 - coverage:.0%} of weight): " + ", ".join(unscored))
    if extras["competition_level"]:
        reasons.append(f"Competition level: {extras['competition_level'].lower()}")
    reasons.extend(notes_on_list)
    if overall >= YES_SCORE and confidence == Confidence.LOW:
        reasons.append("The score is high but confidence is low, so check the evidence before committing")
    if freshness == Freshness.STALE:
        reasons.append(f"Newest evidence is {age} days old; refresh the research")
    elif freshness == Freshness.AGING:
        reasons.append(f"Newest evidence is {age} days old")

    return _hold_back(OpportunityResult(
        status=ScoreStatus.SCORED, overall_score=overall, confidence=confidence, recommendation=rec,
        reasons=reasons, factors=factors, missing_information=missing, freshness=freshness,
        newest_evidence_at=newest, oldest_evidence_at=oldest, newest_age_days=age, weight_coverage=coverage,
        competitor_count=len(comps), scored_at=now, **extras,
    ))
