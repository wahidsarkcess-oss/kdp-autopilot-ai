"""Research dashboard data: one niche at a glance, history between sessions, and the Home research card."""

from __future__ import annotations

import statistics
from dataclasses import dataclass, field
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from kdp_autopilot.db.models import Competitor, CompetitorSnapshot, Niche, NicheEvidence
from kdp_autopilot.domain.enums import BSR_STORE_LABELS, RELEVANCE_LABELS, BsrStore, Relevance, ScoreStatus
from kdp_autopilot.research.history import Observation, session_key
from kdp_autopilot.research.scoring import MIN_COMPETITORS
from kdp_autopilot.research.verdict import short_result
from kdp_autopilot.services.opportunities import latest_score, load_result
from kdp_autopilot.services.research import get_niche, niche_profile


def _aware(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


@dataclass(frozen=True)
class BookRow:
    id: int
    title: str
    relevance: Relevance | None
    book_format: str | None
    best_sellers_rank: int | None
    bsr_store: BsrStore | None
    list_position: int | None
    price_cents: int | None
    currency: str
    rating: float | None
    review_count: int | None

    @property
    def class_label(self) -> str:
        return RELEVANCE_LABELS[self.relevance] if self.relevance else "Not sorted"


@dataclass(frozen=True)
class ProgressStep:
    label: str
    done: bool
    detail: str


@dataclass
class NicheDashboard:
    niche_id: int
    niche_name: str
    marketplace: str
    books: list[BookRow]
    class_counts: dict[str, int]
    progress: list[ProgressStep]
    score_status: ScoreStatus | None = None
    score: float | None = None
    confidence: str | None = None
    recommendation: str | None = None
    verdict: str | None = None  # the verdict in a few words
    competition_level: str | None = None
    scored_at: datetime | None = None
    missing: list[str] = field(default_factory=list)

    @property
    def rank_store(self) -> BsrStore | None:
        """The store most ranks are in (charts show one store at a time)."""
        stores = [b.bsr_store for b in self.books if b.best_sellers_rank is not None]
        if not stores:
            return None
        return max(set(stores), key=lambda s: (stores.count(s), s == BsrStore.BOOKS))

    @property
    def rank_coverage(self) -> tuple[int, int]:
        return sum(1 for b in self.books if b.best_sellers_rank is not None), len(self.books)

    def best_by_rank(self, limit: int = 10) -> list[BookRow]:
        store = self.rank_store
        ranked = [b for b in self.books if b.best_sellers_rank is not None and b.bsr_store == store]
        return sorted(ranked, key=lambda b: b.best_sellers_rank)[:limit]  # type: ignore[arg-type,return-value]

    def best_by_position(self, limit: int = 10) -> list[BookRow]:
        listed = [b for b in self.books if b.list_position is not None]
        return sorted(listed, key=lambda b: b.list_position)[:limit]  # type: ignore[arg-type,return-value]

    def price_rows(self) -> list[dict]:
        return [{"Format": (b.book_format or "unknown").title(), "Price": b.price_cents / 100, "Class": b.class_label}
                for b in self.books if b.price_cents is not None]

    def rating_rows(self) -> list[dict]:
        return [{"Book": b.title, "Stars": b.rating, "Ratings": b.review_count, "Class": b.class_label}
                for b in self.books if b.rating is not None and b.review_count is not None]

    def stats(self) -> dict[str, float | int | None]:
        ratings = [b.rating for b in self.books if b.rating is not None]
        reviews = [b.review_count for b in self.books if b.review_count is not None]
        return {
            "books": len(self.books),
            "direct": self.class_counts.get(RELEVANCE_LABELS[Relevance.DIRECT], 0),
            "related": self.class_counts.get(RELEVANCE_LABELS[Relevance.RELATED], 0),
            "average_stars": round(statistics.fmean(ratings), 2) if ratings else None,
            "median_ratings": statistics.median(reviews) if reviews else None,
        }


def niche_dashboard(session: Session, niche_id: int) -> NicheDashboard:
    niche = get_niche(session, niche_id)
    comps = list(session.scalars(select(Competitor).where(Competitor.niche_id == niche_id)))
    books = [BookRow(c.id, c.title, c.relevance, c.book_format.value if c.book_format else None,
                     c.best_sellers_rank, c.bsr_store if c.best_sellers_rank else None, c.list_position,
                     c.price_cents, c.currency or "USD", c.rating, c.review_count) for c in comps]
    counts: dict[str, int] = {}
    for b in books:
        counts[b.class_label] = counts.get(b.class_label, 0) + 1
    notes = session.scalar(select(func.count()).select_from(NicheEvidence).where(NicheEvidence.niche_id == niche_id))
    ranked = sum(1 for b in books if b.best_sellers_rank is not None)
    latest = latest_score(session, niche_id)
    described = not niche_profile(niche).is_empty
    progress = [
        ProgressStep("Store chosen", True, niche.marketplace),
        ProgressStep("Planned book described", described,
                     "Kind, subject and audience are set" if described else "Describe it in the Market Scanner"),
        ProgressStep(f"{MIN_COMPETITORS}+ books recorded", len(books) >= MIN_COMPETITORS, f"{len(books)} books"),
        ProgressStep(f"{MIN_COMPETITORS}+ Best Sellers Ranks", ranked >= MIN_COMPETITORS, f"{ranked} of {len(books)}"),
        ProgressStep("Research notes added", bool(notes), f"{notes} note(s)"),
        ProgressStep("Scored", latest is not None and latest.status == ScoreStatus.SCORED,
                     "Not scored yet" if latest is None else latest.status.value.replace("_", " ").title()),
    ]
    board = NicheDashboard(niche.id, niche.name, niche.marketplace, books, counts, progress)
    if latest is not None:
        result = load_result(latest)
        board.score_status = result.status
        board.score = result.overall_score
        board.confidence = result.confidence.value
        board.recommendation = result.recommendation.value
        board.verdict = short_result(result)
        board.competition_level = result.competition_level
        board.scored_at = result.scored_at
        board.missing = list(result.missing_information)
    return board


def observations(session: Session, niche_id: int) -> list[Observation]:
    """Every saved observation of the niche's books, tagged with its research session."""
    get_niche(session, niche_id)
    stmt = (select(CompetitorSnapshot).join(Competitor).where(Competitor.niche_id == niche_id)
            .options(selectinload(CompetitorSnapshot.competitor), selectinload(CompetitorSnapshot.research_source)))
    rows = []
    for snap in session.scalars(stmt):
        source = snap.research_source
        if source is None:
            kind = "MANUAL"
        elif (source.notes or "").startswith("Pasted"):
            kind = "PASTE"
        else:
            kind = source.source_type.value
        captured = _aware(snap.captured_at)
        rows.append(Observation(
            competitor_id=snap.competitor_id, title=snap.competitor.title,
            session_key=session_key(snap.research_source_id, captured), session_kind=kind, captured_at=captured,
            snapshot_id=snap.id, relevance=snap.competitor.relevance, best_sellers_rank=snap.best_sellers_rank,
            bsr_store=snap.bsr_store, price_cents=snap.price_cents, currency=snap.currency or "USD",
            rating=snap.rating, review_count=snap.review_count, list_position=snap.list_position))
    return rows


@dataclass(frozen=True)
class ResearchCard:
    niches: int
    books: int
    best_niche: str | None
    best_score: float | None
    last_scored_at: datetime | None


def research_card(session: Session) -> ResearchCard:
    """What the Home page shows about research: counts and the best scored niche."""
    niches = session.scalar(select(func.count()).select_from(Niche)) or 0
    books = session.scalar(select(func.count()).select_from(Competitor)) or 0
    best_name = best_score = best_key = last = None
    for niche in session.scalars(select(Niche)):
        row = latest_score(session, niche.id)
        if row is None:
            continue
        when = _aware(row.scored_at)
        last = when if last is None or when > last else last
        key = load_result(row).rank_key
        if row.overall_score is not None and (best_key is None or key < best_key):
            best_name, best_score, best_key = niche.name, row.overall_score, key
    return ResearchCard(niches, books, best_name, best_score, last)


def store_label(store: BsrStore | None) -> str:
    return BSR_STORE_LABELS[store] if store else "store not recorded"
