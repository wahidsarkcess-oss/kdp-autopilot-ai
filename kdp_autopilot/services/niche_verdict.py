"""The plain verdict on a saved niche, and the few things the owner can add for it on the spot."""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import quote_plus

from sqlalchemy import select
from sqlalchemy.orm import Session

from kdp_autopilot.db.models import Competitor
from kdp_autopilot.domain.enums import BsrStore, Relevance, ScoreFactor, default_bsr_store
from kdp_autopilot.research.feasibility import feasibility_hints
from kdp_autopilot.research.marketplaces import DEFAULT_MARKETPLACE, get_marketplace
from kdp_autopilot.research.schemas import EvidenceInput
from kdp_autopilot.research.scoring import OpportunityResult, score_opportunity
from kdp_autopilot.research.verdict import Verdict, explain
from kdp_autopilot.services import opportunities, research

SPARE_BOOKS = 1  # one more book than needed is offered, in case one can't be found


@dataclass(frozen=True)
class RankBook:
    """A saved book without a Best Sellers Rank that the owner can look up."""

    competitor_id: int
    title: str
    list_position: int | None
    url: str  # its own page when the link is saved, else a search on the store; opened by the owner, never the app
    is_page: bool


@dataclass(frozen=True)
class NicheView:
    verdict: Verdict
    rank_books: list[RankBook]
    outdated: bool  # books, notes or weights changed since this result was made


def _fingerprint(result: OpportunityResult) -> tuple:
    """What a result was made from. Evidence quality is left out, because it drops a little as time passes."""
    return (result.competitor_count, result.market_relevance, result.direct_share,
            tuple((f.factor, f.weight, f.data_points, None if f.factor == ScoreFactor.EVIDENCE_QUALITY else f.score)
                  for f in result.factors))


def view(session: Session, niche_id: int, result: OpportunityResult) -> NicheView:
    """Everything the result panel shows for one niche. Reads only."""
    niche = research.get_niche(session, niche_id)
    books, notes = opportunities.gather_inputs(session, niche_id)
    now = score_opportunity(books, notes, opportunities.load_weights(session),
                            feasibility_hints=feasibility_hints(niche.product_type, niche.subject))
    verdict = explain(result, books)
    outdated = _fingerprint(now) != _fingerprint(result)
    offered: list[RankBook] = []
    if verdict.ranks_needed and verdict.rank_store is not None and not outdated:
        offered = rank_books(session, niche_id, verdict.rank_store, verdict.ranks_needed + SPARE_BOOKS)
    return NicheView(verdict, offered, outdated)


def _amazon_link(book: Competitor, marketplace: str) -> tuple[str, bool]:
    if book.amazon_url:
        return book.amazon_url, True
    words = " ".join(t for t in (book.title.rstrip(".… "), book.author) if t)
    return f"https://www.{get_marketplace(marketplace).domain}/s?k={quote_plus(words[:180])}", False


def rank_books(session: Session, niche_id: int, store: BsrStore, count: int) -> list[RankBook]:
    """Books to look up: direct competitors first, spread over the list so the top sellers alone don't decide."""
    marketplace = research.get_niche(session, niche_id).marketplace or DEFAULT_MARKETPLACE
    saved = list(session.scalars(select(Competitor).where(Competitor.niche_id == niche_id)))
    is_sorted = any(b.relevance is not None for b in saved)
    pool = [b for b in saved if b.best_sellers_rank is None
            and (default_bsr_store(b.book_format) or BsrStore.BOOKS) == store
            and (not is_sorted or b.relevance in (Relevance.DIRECT, Relevance.RELATED))]
    pool.sort(key=lambda b: (b.list_position is None, b.list_position or 0, b.id))
    direct = [b for b in pool if b.relevance == Relevance.DIRECT]
    chosen: list[Competitor] = []
    for group in (direct, [b for b in pool if b.relevance != Relevance.DIRECT]):
        want = min(count - len(chosen), len(group))
        chosen += [group[int((i + 0.5) * len(group) / want)] for i in range(want)]
    chosen.sort(key=pool.index)
    out, seen = [], set()
    for book in chosen:
        url, is_page = _amazon_link(book, marketplace)
        if url not in seen:
            seen.add(url)
            out.append(RankBook(book.id, book.title, book.list_position, url, is_page))
    return out


def add_missing(session: Session, niche_id: int, *, ranks: dict[int, int], store: BsrStore | None,
                notes: list[EvidenceInput]) -> OpportunityResult:
    """Save the ranks and notes the owner typed under the verdict, then score the niche again."""
    for competitor_id, rank in ranks.items():
        research.fill_missing_market(session, competitor_id, best_sellers_rank=rank, bsr_store=store)
    for note in notes:
        research.add_evidence(session, niche_id, note)
    _, result = opportunities.run_scoring(session, niche_id)
    return result
