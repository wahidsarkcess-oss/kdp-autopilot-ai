"""Opportunity scoring services: weights, running the engine, saved results."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from kdp_autopilot.db.models import Competitor, Niche, NicheEvidence, OpportunityScore, UserSetting
from kdp_autopilot.domain.enums import BSR_STORE_LABELS, RELEVANCE_LABELS, ScoreFactor, ScoreStatus
from kdp_autopilot.logging_setup import get_logger
from kdp_autopilot.research.feasibility import feasibility_hints
from kdp_autopilot.research.schemas import ScoringWeights
from kdp_autopilot.research.scoring import (
    CompetitorObservation,
    EvidenceItem,
    OpportunityResult,
    score_opportunity,
)
from kdp_autopilot.research.verdict import short_result
from kdp_autopilot.services.audit import record_audit
from kdp_autopilot.services.research import OWNER, get_niche

WEIGHTS_KEY = "opportunity_weights"
log = get_logger("services.opportunities")


def _aware(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def load_weights(session: Session) -> ScoringWeights:
    """Saved weights, or the spec defaults if none are saved (or the saved value is invalid)."""
    row = session.scalar(select(UserSetting).where(UserSetting.key == WEIGHTS_KEY))
    if row is None:
        return ScoringWeights()
    try:
        raw = json.loads(row.value)
        return ScoringWeights(weights={ScoreFactor(k): int(v) for k, v in raw.items()})
    except (ValueError, TypeError, ValidationError) as exc:
        log.warning("Saved scoring weights are invalid (%s); using defaults", exc)
        return ScoringWeights()


def save_weights(session: Session, weights: ScoringWeights, *, actor: str = OWNER) -> None:
    value = json.dumps({f.value: w for f, w in weights.weights.items()})
    row = session.scalar(select(UserSetting).where(UserSetting.key == WEIGHTS_KEY))
    if row is None:
        session.add(UserSetting(key=WEIGHTS_KEY, value=value))
    else:
        row.value = value
    record_audit(session, "scoring_weights_changed", actor=actor, entity_type="user_setting",
                 entity_id=WEIGHTS_KEY, details=json.loads(value))


def review_gain(competitor: Competitor) -> tuple[int | None, int | None]:
    """(ratings gained, days) between the two latest observations that both have a ratings count."""
    counted = sorted((s for s in competitor.snapshots if s.review_count is not None),
                     key=lambda s: (_aware(s.captured_at), s.id or 0))
    if len(counted) < 2:
        return None, None
    before, after = counted[-2], counted[-1]
    days = (_aware(after.captured_at) - _aware(before.captured_at)).days
    if days < 1:
        return None, None
    return after.review_count - before.review_count, days  # type: ignore[operator]


def gather_inputs(session: Session, niche_id: int) -> tuple[list[CompetitorObservation], list[EvidenceItem]]:
    competitors = session.scalars(select(Competitor).where(Competitor.niche_id == niche_id))
    observations = []
    for c in competitors:
        gain, days = review_gain(c)
        observations.append(CompetitorObservation(
            title=c.title, captured_at=_aware(c.captured_at), book_format=c.book_format, price_cents=c.price_cents,
            rating=c.rating, review_count=c.review_count, best_sellers_rank=c.best_sellers_rank,
            publication_date=c.publication_date, currency=c.currency or "USD",
            has_source=bool(c.amazon_url or (c.research_source is not None and c.research_source.url)),
            relevance=c.relevance, bsr_store=c.bsr_store if c.best_sellers_rank is not None else None,
            list_position=c.list_position, review_gain=gain, gain_days=days,
        ))
    notes = session.scalars(select(NicheEvidence).where(NicheEvidence.niche_id == niche_id))
    evidence = [
        EvidenceItem(factor=n.factor, rating=n.rating, note=n.note, observed_at=_aware(n.observed_at),
                     source=n.research_source.url if n.research_source is not None else None)
        for n in notes
    ]
    return observations, evidence


def run_scoring(
    session: Session, niche_id: int, *, now: datetime | None = None, actor: str = OWNER
) -> tuple[OpportunityScore, OpportunityResult]:
    """Score a niche with the saved weights and store the result."""
    niche = get_niche(session, niche_id)
    weights = load_weights(session)
    observations, evidence = gather_inputs(session, niche_id)
    result = score_opportunity(observations, evidence, weights, now=now,
                               feasibility_hints=feasibility_hints(niche.product_type, niche.subject))
    row = OpportunityScore(
        niche_id=niche_id, scored_at=result.scored_at, status=result.status, overall_score=result.overall_score,
        confidence=result.confidence, recommendation=result.recommendation, freshness=result.freshness,
        newest_evidence_at=result.newest_evidence_at, oldest_evidence_at=result.oldest_evidence_at,
        weight_coverage=result.weight_coverage, competitor_count=result.competitor_count,
        engine_version=result.engine_version,
        weights_json=json.dumps({f.value: w for f, w in weights.weights.items()}),
        result_json=json.dumps(result.to_dict()),
    )
    session.add(row)
    session.flush()
    record_audit(session, "opportunity_scored", actor=actor, entity_type="opportunity_score",
                 entity_id=str(row.id), details={"niche_id": niche_id, "status": result.status.value,
                                                 "score": result.overall_score})
    return row, result


def load_result(row: OpportunityScore) -> OpportunityResult:
    return OpportunityResult.from_dict(json.loads(row.result_json))


def score_history(session: Session, niche_id: int) -> list[OpportunityScore]:
    stmt = (select(OpportunityScore).where(OpportunityScore.niche_id == niche_id)
            .order_by(OpportunityScore.scored_at.desc(), OpportunityScore.id.desc()))
    return list(session.scalars(stmt))


def latest_score(session: Session, niche_id: int) -> OpportunityScore | None:
    history = score_history(session, niche_id)
    return history[0] if history else None


@dataclass(frozen=True)
class NicheRecommendation:
    niche_id: int
    name: str
    category: str | None
    score: float
    confidence: str
    freshness: str
    startup_cost_cents: int | None
    recommendation: str
    rationale: tuple[str, ...]
    verdict: str  # the verdict in a few words


def recommend_niches(session: Session, *, category_query: str | None = None,
                     budget_cents: int | None = None) -> list[NicheRecommendation]:
    """Rank scored niches by existing opportunity evidence and owner-entered startup cost, a yes first.

    Budget filtering is conservative: a niche with no cost estimate is excluded
    when a budget is supplied. No production cost or market value is inferred.
    """
    if budget_cents is not None and (isinstance(budget_cents, bool) or budget_cents < 0):
        raise ValueError("budget_cents must be zero or more")
    category = (category_query or "").strip().casefold()
    rows: list[tuple[OpportunityResult, NicheRecommendation]] = []
    for niche in session.scalars(select(Niche).order_by(Niche.id)):
        if category and category not in (niche.category_name or "").casefold():
            continue
        cost = niche.estimated_startup_cost_cents
        if budget_cents is not None and (cost is None or cost > budget_cents):
            continue
        latest = latest_score(session, niche.id)
        if latest is None or latest.status != ScoreStatus.SCORED or latest.overall_score is None:
            continue
        result = load_result(latest)
        rationale = [f"Opportunity score {result.overall_score:.1f}/100 from recorded evidence.",
                     f"Confidence: {result.confidence.value}; evidence freshness: {result.freshness.value}."]
        rationale.extend(result.reasons[:3])
        if budget_cents is not None and cost is not None:
            rationale.append(f"Owner-entered startup estimate ${cost / 100:,.2f} is within the ${budget_cents / 100:,.2f} budget.")
        rows.append((result, NicheRecommendation(
            niche_id=niche.id, name=niche.name, category=niche.category_name, score=result.overall_score,
            confidence=result.confidence.value, freshness=result.freshness.value, startup_cost_cents=cost,
            recommendation=result.recommendation.value, rationale=tuple(rationale),
            verdict=short_result(result),
        )))
    rows.sort(key=lambda row: (row[0].rank_key, row[1].name.casefold(), row[1].niche_id))
    return [row for _, row in rows]


def build_report_data(session: Session, niche_id: int, *, now: datetime | None = None):
    """Collect everything the research report needs for one niche."""
    from kdp_autopilot.research.reports import NicheReportData, ReportCompetitor, ReportNote, ReportSource
    from kdp_autopilot.services.research import list_competitors, list_evidence, list_sources

    niche = get_niche(session, niche_id)
    latest = latest_score(session, niche_id)
    competitors = [
        ReportCompetitor(
            title=c.title, author=c.author, asin=c.asin, book_format=c.book_format.value if c.book_format else None,
            category=c.category, price_cents=c.price_cents, rating=c.rating, review_count=c.review_count,
            best_sellers_rank=c.best_sellers_rank, page_count=c.page_count, publication_date=c.publication_date,
            amazon_url=c.amazon_url, captured_at=_aware(c.captured_at),
            source_type=c.research_source.source_type.value if c.research_source else None,
            snapshot_count=len(c.snapshots), currency=c.currency or "USD",
            relevance=RELEVANCE_LABELS[c.relevance] if c.relevance else None, list_position=c.list_position,
            bsr_store=BSR_STORE_LABELS[c.bsr_store] if c.bsr_store else None,
        )
        for c in list_competitors(session, niche_id)
    ]
    sources = [
        ReportSource(source_type=s.source_type.value, url=s.url, captured_at=_aware(s.captured_at), notes=s.notes)
        for s in list_sources(session, niche_id)
    ]
    notes = [
        ReportNote(factor=n.factor.value, rating=n.rating, note=n.note, observed_at=_aware(n.observed_at),
                   source_url=n.research_source.url if n.research_source else None)
        for n in list_evidence(session, niche_id)
    ]
    return NicheReportData(
        niche_name=niche.name, niche_description=niche.description, marketplace=niche.marketplace,
        generated_at=now or datetime.now(timezone.utc), competitors=competitors, sources=sources, notes=notes,
        score=load_result(latest) if latest else None, planned_book=_planned_book(niche),
        category_name=niche.category_name, changes=_latest_changes(session, niche_id),
    )


def _planned_book(niche) -> str | None:
    parts = [p for p in (niche.product_type, niche.subject, niche.audience) if p]
    if not parts and not niche.keywords:
        return None
    text = " · ".join(parts)
    if niche.keywords:
        text = f"{text} (keywords: {niche.keywords})" if text else f"keywords: {niche.keywords}"
    return text


def _latest_changes(session: Session, niche_id: int) -> list[str]:
    """What changed between the two most recent research sessions, if there are two."""
    from kdp_autopilot.research.history import compare, sessions, summary_lines
    from kdp_autopilot.services.dashboard import observations

    obs = observations(session, niche_id)
    infos = sessions(obs)
    if len(infos) < 2:
        return []
    return summary_lines(compare(obs, infos[-2].key, infos[-1].key))
