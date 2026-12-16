"""Opportunity scoring engine (pure functions, no database, no network).

Scores a niche from 0 to 100 using seven weighted factors. Each factor is
either scored from recorded evidence or marked NOT_EVALUABLE with the
information it is missing. Missing data is never treated as zero: the
overall score is the weighted average of the factors that could be scored,
and the share of weight they cover is reported.

The result is INSUFFICIENT_DATA (with no overall score) when:
* fewer than ``MIN_COMPETITORS`` competitors have any market data, or
* estimated reader demand cannot be scored, or
* the scored factors cover less than ``MIN_WEIGHT_COVERAGE`` of the weight.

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
    BookFormat,
    Confidence,
    Freshness,
    Recommendation,
    ScoreFactor,
    ScoreStatus,
)
from kdp_autopilot.research.schemas import ScoringWeights

ENGINE_VERSION = "2.0"
MIN_COMPETITORS = 3
MIN_WEIGHT_COVERAGE = 0.70
FRESH_DAYS = 30
STALE_DAYS = 90
OWNER_BLEND = 0.30  # share of an owner judgment when blended with measured data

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

    def factor(self, factor: ScoreFactor) -> FactorResult:
        return next(f for f in self.factors if f.factor == factor)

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

        return cls(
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
            engine_version=data.get("engine_version", ENGINE_VERSION),
            disclaimer=data.get("disclaimer", DISCLAIMER),
        )


def _jsonable(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_jsonable(v) for v in value]
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if hasattr(value, "value") and isinstance(getattr(value, "value"), str):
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


def _age_days(when: datetime, now: datetime) -> int:
    return max(0, (now - when).days)


# --- factors ------------------------------------------------------------------------

def _demand(comps, notes, weight) -> FactorResult:
    ranks = [c.best_sellers_rank for c in comps if c.best_sellers_rank is not None]
    owner = [n for n in notes if n.factor == ScoreFactor.READER_DEMAND]
    result = FactorResult(ScoreFactor.READER_DEMAND, SCORE_FACTOR_LABELS[ScoreFactor.READER_DEMAND], weight,
                          None, "", data_points=len(ranks) + len(owner))
    if len(ranks) >= MIN_COMPETITORS:
        median = statistics.median(ranks)
        measured = bsr_score(median)
        result.score = _blend(measured, owner_score(owner))
        result.method = "Median Best Sellers Rank of competitors (relative signal only)" + (
            ", blended 70/30 with owner notes" if owner else "")
        result.evidence.append(
            f"Median Best Sellers Rank {median:,.0f} across {len(ranks)} competitors "
            f"(best {min(ranks):,}, worst {max(ranks):,}); band score {measured:.0f}"
        )
    else:
        result.missing.append(
            f"Best Sellers Rank for at least {MIN_COMPETITORS} competitors (have {len(ranks)})"
        )
        result.method = "Not evaluable: demand needs measured rank data; owner notes alone are not enough"
    result.evidence.extend(_owner_lines(owner))
    return result


def _competition(comps, notes, weight) -> FactorResult:
    counts = [c.review_count for c in comps if c.review_count is not None]
    ratings = [c.rating for c in comps if c.rating is not None]
    owner = [n for n in notes if n.factor == ScoreFactor.COMPETITION]
    result = FactorResult(ScoreFactor.COMPETITION, SCORE_FACTOR_LABELS[ScoreFactor.COMPETITION], weight,
                          None, "", data_points=len(counts) + len(owner))
    if len(counts) >= MIN_COMPETITORS:
        median = statistics.median(counts)
        measured = review_score(median)
        result.evidence.append(
            f"Median review count {median:,.0f} across {len(counts)} competitors "
            f"(highest {max(counts):,}); band score {measured:.0f}"
        )
        if len(ratings) >= MIN_COMPETITORS:
            weak = sum(1 for r in ratings if r < WEAK_RATING) / len(ratings)
            bonus = round(weak * 10, 1)
            measured = min(100.0, measured + bonus)
            result.evidence.append(
                f"{weak:.0%} of {len(ratings)} rated competitors are below {WEAK_RATING} stars (+{bonus:g})"
            )
        result.score = _blend(measured, owner_score(owner))
        result.method = "Median competitor review count, plus weakly rated competitors" + (
            ", blended 70/30 with owner notes" if owner else "")
    else:
        result.missing.append(f"Review counts for at least {MIN_COMPETITORS} competitors (have {len(counts)})")
        result.method = "Not evaluable: needs competitor review counts"
    result.evidence.extend(_owner_lines(owner))
    return result


def _pricing(comps, notes, weight) -> FactorResult:
    all_priced = [c for c in comps if c.price_cents is not None]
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
        scores = [price_score(c.price_cents, c.book_format) for c in priced]  # type: ignore[arg-type]
        measured = statistics.fmean(scores)
        prices = sorted(c.price_cents for c in priced)  # type: ignore[type-var]
        result.score = _blend(measured, owner_score(owner))
        result.method = "Competitor list prices against format-specific bands" + (
            ", blended 70/30 with owner notes" if owner else "")
        result.evidence.append(
            f"{len(priced)} competitor prices from ${prices[0] / 100:.2f} to ${prices[-1] / 100:.2f}, "
            f"median ${statistics.median(prices) / 100:.2f}; band score {measured:.0f}"
        )
        unknown = sum(1 for c in priced if c.book_format is None)
        if unknown:
            result.evidence.append(f"{unknown} priced competitors have no format; print price bands were used")
    else:
        result.missing.append(f"Prices for at least {MIN_COMPETITORS} competitors (have {len(priced)})")
        result.method = "Not evaluable: needs competitor prices"
    result.evidence.extend(_owner_lines(owner))
    return result


def _owner_factor(factor: ScoreFactor, comps, notes, weight, hint: str) -> FactorResult:
    owner = [n for n in notes if n.factor == factor]
    result = FactorResult(factor, SCORE_FACTOR_LABELS[factor], weight, owner_score(owner), "",
                          data_points=len(owner))
    if owner:
        result.method = f"Average of {len(owner)} owner research note(s), rated 1-5"
        result.evidence.extend(_owner_lines(owner))
    else:
        result.method = "Not evaluable: needs owner research notes"
        result.missing.append(hint)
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
                      "Owner notes on production feasibility (can you produce this well, at what effort)"),
        _owner_factor(ScoreFactor.LONG_TERM_RELEVANCE, comps, notes, w[ScoreFactor.LONG_TERM_RELEVANCE],
                      "Owner notes on long-term relevance (evergreen or short-lived topic)"),
    ]

    scored = [f for f in factors if f.evaluated and f.weight > 0]
    coverage = round(sum(f.weight for f in scored) / 100, 4)
    with_data = sum(1 for c in comps if c.has_market_data)
    freshness, newest, oldest, age = _freshness(comps, notes, now)
    missing = [m for f in factors if f.weight > 0 for m in f.missing]
    demand = factors[0]

    insufficient: list[str] = []
    if with_data < MIN_COMPETITORS:
        insufficient.append(
            f"Only {with_data} competitor(s) have market data; at least {MIN_COMPETITORS} are needed"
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
            reasons=insufficient + ["Add the missing information below, then score again"],
            factors=factors, missing_information=missing, freshness=freshness, newest_evidence_at=newest,
            oldest_evidence_at=oldest, newest_age_days=age, weight_coverage=coverage,
            competitor_count=len(comps), scored_at=now,
        )

    overall = round(sum(f.score * f.weight for f in scored) / sum(f.weight for f in scored), 1)  # type: ignore[operator]
    confidence = _confidence(coverage, len(comps), freshness)
    if overall >= 70 and confidence != Confidence.LOW:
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
    if overall >= 70 and confidence == Confidence.LOW:
        reasons.append("The score is high but confidence is low, so check the evidence before committing")
    if freshness == Freshness.STALE:
        reasons.append(f"Newest evidence is {age} days old; refresh the research")
    elif freshness == Freshness.AGING:
        reasons.append(f"Newest evidence is {age} days old")

    return OpportunityResult(
        status=ScoreStatus.SCORED, overall_score=overall, confidence=confidence, recommendation=rec,
        reasons=reasons, factors=factors, missing_information=missing, freshness=freshness,
        newest_evidence_at=newest, oldest_evidence_at=oldest, newest_age_days=age, weight_coverage=coverage,
        competitor_count=len(comps), scored_at=now,
    )
