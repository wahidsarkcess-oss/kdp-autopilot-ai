"""Research data services: niches, sources, competitors, snapshots and owner notes.

All writes go through here so every change is validated and audited. The
caller owns the transaction (``session_scope``).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from kdp_autopilot.db.models import Competitor, CompetitorSnapshot, Niche, NicheEvidence, ResearchSource
from kdp_autopilot.domain.enums import RELEVANCE_LABELS, BookFormat, BsrStore, Relevance, RelevanceSource, SourceType
from kdp_autopilot.research.bestseller_paste import book_key
from kdp_autopilot.research.classify import NicheProfile, classify
from kdp_autopilot.research.csv_import import CsvPreview
from kdp_autopilot.research.marketplaces import DEFAULT_MARKETPLACE, MARKETPLACES, get_marketplace
from kdp_autopilot.research.schemas import CompetitorInput, EvidenceInput, PublicSourceInput
from kdp_autopilot.services.audit import record_audit

OWNER = "owner"
_MARKET_FIELDS = ("price_cents", "currency", "rating", "review_count", "best_sellers_rank")
_DETAIL_FIELDS = (
    "title", "author", "book_format", "category", "page_count", "publication_date", "amazon_url", "asin", "notes",
    "import_note",
)


class ResearchError(ValueError):
    """A research change was refused (shown to the owner as is)."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(value: datetime) -> datetime:
    # SQLite returns naive datetimes; everything is stored in UTC.
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


# --- niches --------------------------------------------------------------------------

def list_niches(session: Session) -> list[Niche]:
    return list(session.scalars(select(Niche).order_by(func.lower(Niche.name))))


def get_niche(session: Session, niche_id: int) -> Niche:
    niche = session.get(Niche, niche_id)
    if niche is None:
        raise ResearchError(f"Niche {niche_id} does not exist")
    return niche


def _clean_market(marketplace: str | None) -> str:
    key = (marketplace or DEFAULT_MARKETPLACE).strip().lower().removeprefix("www.")
    if key not in MARKETPLACES:
        raise ResearchError(f"Amazon store must be one of {', '.join(MARKETPLACES)}")
    return key


def _clean_category(category_name: str | None) -> str | None:
    category_name = (category_name or "").strip() or None
    if category_name and len(category_name) > 300:
        raise ResearchError("Category must be 300 characters or fewer")
    return category_name


_PROFILE_LIMITS = {"product_type": 100, "subject": 200, "audience": 100, "keywords": 500}
_PROFILE_LABELS = {"product_type": "Kind of book", "subject": "Subject", "audience": "Audience", "keywords": "Keywords"}


def _clean_profile(**values: str | None) -> dict[str, str | None]:
    out: dict[str, str | None] = {}
    for key, value in values.items():
        value = " ".join((value or "").split()) or None
        if value and len(value) > _PROFILE_LIMITS[key]:
            raise ResearchError(f"{_PROFILE_LABELS[key]} must be {_PROFILE_LIMITS[key]} characters or fewer")
        out[key] = value
    return out


def niche_profile(niche: Niche) -> NicheProfile:
    return NicheProfile(product_type=niche.product_type, subject=niche.subject, audience=niche.audience,
                        keywords=niche.keywords, niche_name=niche.name)


def _auto_classify(competitor: Competitor, profile: NicheProfile) -> None:
    """Work out the class again, unless the owner chose it."""
    if competitor.relevance_source == RelevanceSource.OWNER:
        return
    result = classify(profile, competitor.title, competitor.category)
    if result is None:
        competitor.relevance = competitor.relevance_source = competitor.relevance_reason = None
    else:
        competitor.relevance = result.relevance
        competitor.relevance_source = RelevanceSource.AUTO
        competitor.relevance_reason = result.reason


def create_niche(session: Session, name: str, description: str | None = None, *, marketplace: str | None = None,
                 category_name: str | None = None, product_type: str | None = None, subject: str | None = None,
                 audience: str | None = None, keywords: str | None = None,
                 estimated_startup_cost_cents: int | None = None, actor: str = OWNER) -> Niche:
    name = (name or "").strip()
    if not 2 <= len(name) <= 200:
        raise ResearchError("Niche name must be between 2 and 200 characters")
    clash = session.scalar(select(Niche).where(func.lower(Niche.name) == name.lower()))
    if clash is not None:
        raise ResearchError(f"A niche called '{clash.name}' already exists")
    description = (description or "").strip() or None
    if description and len(description) > 2000:
        raise ResearchError("Niche description must be 2000 characters or fewer")
    profile = _clean_profile(product_type=product_type, subject=subject, audience=audience, keywords=keywords)
    if estimated_startup_cost_cents is not None and estimated_startup_cost_cents < 0:
        raise ResearchError("Estimated startup cost cannot be negative")
    niche = Niche(name=name, description=description, marketplace=_clean_market(marketplace),
                  category_name=_clean_category(category_name),
                  estimated_startup_cost_cents=estimated_startup_cost_cents, **profile)
    session.add(niche)
    session.flush()
    record_audit(session, "niche_created", actor=actor, entity_type="niche", entity_id=str(niche.id),
                 details={"name": name, "marketplace": niche.marketplace})
    return niche


def update_niche_startup_cost(session: Session, niche_id: int, amount_cents: int | None,
                              *, actor: str = OWNER) -> Niche:
    """Save or clear the owner's non-binding startup-cost estimate for a niche."""
    niche = get_niche(session, niche_id)
    if amount_cents is not None and (isinstance(amount_cents, bool) or amount_cents < 0):
        raise ResearchError("Estimated startup cost must be zero or more")
    niche.estimated_startup_cost_cents = amount_cents
    session.flush()
    record_audit(session, "niche_startup_cost_changed", actor=actor, entity_type="niche", entity_id=str(niche.id),
                 details={"amount_cents": amount_cents})
    return niche


def update_niche_market(session: Session, niche_id: int, *, marketplace: str | None, category_name: str | None,
                        actor: str = OWNER) -> Niche:
    """Change the Amazon store or category a niche is researched in.

    The store can only change while the niche has no books, because saved prices are in the old store's
    currency and are never converted.
    """
    niche = get_niche(session, niche_id)
    market = _clean_market(marketplace)
    if market != niche.marketplace:
        has_books = session.scalar(select(func.count()).select_from(Competitor)
                                   .where(Competitor.niche_id == niche_id))
        if has_books:
            raise ResearchError(
                f"This niche already has books from {get_marketplace(niche.marketplace).label}, with prices in "
                f"{get_marketplace(niche.marketplace).currency}. Make a new niche to research another Amazon store")
    niche.marketplace = market
    niche.category_name = _clean_category(category_name)
    session.flush()
    record_audit(session, "niche_market_changed", actor=actor, entity_type="niche", entity_id=str(niche.id),
                 details={"marketplace": niche.marketplace, "category": niche.category_name})
    return niche


def niche_marketplace(session: Session, niche_id: int) -> str:
    return get_niche(session, niche_id).marketplace or DEFAULT_MARKETPLACE


@dataclass
class ClassifySummary:
    counts: dict[Relevance | None, int]
    kept_by_owner: int

    def line(self) -> str:
        parts = [f"{self.counts.get(r, 0)} {RELEVANCE_LABELS[r].lower()}" for r in Relevance]
        if self.counts.get(None):
            parts.append(f"{self.counts[None]} not sorted")
        text = ", ".join(parts)
        if self.kept_by_owner:
            text += f" ({self.kept_by_owner} set by you, kept as you set them)"
        return text


def classify_niche(session: Session, niche_id: int) -> ClassifySummary:
    """Sort every competitor in the niche again. Classes the owner chose are kept."""
    niche = get_niche(session, niche_id)
    profile = niche_profile(niche)
    counts: dict[Relevance | None, int] = {}
    kept = 0
    for competitor in session.scalars(select(Competitor).where(Competitor.niche_id == niche_id)):
        if competitor.relevance_source == RelevanceSource.OWNER:
            kept += 1
        else:
            _auto_classify(competitor, profile)
        counts[competitor.relevance] = counts.get(competitor.relevance, 0) + 1
    session.flush()
    return ClassifySummary(counts, kept)


def update_niche_profile(session: Session, niche_id: int, *, product_type: str | None, subject: str | None,
                         audience: str | None, keywords: str | None, actor: str = OWNER) -> ClassifySummary:
    """Save the description of the owner's planned book and sort the niche's competitors again."""
    niche = get_niche(session, niche_id)
    values = _clean_profile(product_type=product_type, subject=subject, audience=audience, keywords=keywords)
    for key, value in values.items():
        setattr(niche, key, value)
    session.flush()
    record_audit(session, "niche_profile_changed", actor=actor, entity_type="niche", entity_id=str(niche.id),
                 details=values)
    return classify_niche(session, niche_id)


def set_competitor_relevance(session: Session, competitor_id: int, relevance: Relevance | None, *,
                             actor: str = OWNER) -> Competitor:
    """The owner's own class for a book (kept from then on). None hands the choice back to the app."""
    competitor = session.get(Competitor, competitor_id)
    if competitor is None:
        raise ResearchError(f"Competitor {competitor_id} does not exist")
    if relevance is None:
        competitor.relevance_source = RelevanceSource.AUTO
        _auto_classify(competitor, niche_profile(competitor.niche))
    else:
        competitor.relevance = Relevance(relevance)
        competitor.relevance_source = RelevanceSource.OWNER
        competitor.relevance_reason = "Set by you"
    session.flush()
    record_audit(session, "competitor_class_set", actor=actor, entity_type="competitor",
                 entity_id=str(competitor_id),
                 details={"relevance": competitor.relevance.value if competitor.relevance else None,
                          "by": "owner" if relevance is not None else "app"})
    return competitor


# --- sources -------------------------------------------------------------------------

def create_source(
    session: Session,
    niche_id: int | None,
    source_type: SourceType,
    *,
    url: str | None = None,
    captured_at: datetime | None = None,
    notes: str | None = None,
    actor: str = OWNER,
) -> ResearchSource:
    source = ResearchSource(
        niche_id=niche_id, source_type=source_type, url=url, captured_at=captured_at or _now(), notes=notes
    )
    session.add(source)
    session.flush()
    record_audit(session, "research_source_added", actor=actor, entity_type="research_source",
                 entity_id=str(source.id), details={"type": source_type.value, "niche_id": niche_id})
    return source


def add_public_source(session: Session, niche_id: int, data: PublicSourceInput, *, actor: str = OWNER) -> ResearchSource:
    get_niche(session, niche_id)
    return create_source(session, niche_id, SourceType.PUBLIC_SOURCE, url=data.url,
                         captured_at=data.captured_at, notes=data.notes, actor=actor)


def list_sources(
    session: Session, niche_id: int | None = None, source_type: SourceType | None = None
) -> list[ResearchSource]:
    stmt = select(ResearchSource).options(selectinload(ResearchSource.niche))
    if niche_id is not None:
        stmt = stmt.where(ResearchSource.niche_id == niche_id)
    if source_type is not None:
        stmt = stmt.where(ResearchSource.source_type == source_type)
    return list(session.scalars(stmt.order_by(ResearchSource.captured_at.desc(), ResearchSource.id.desc())))


# --- competitors ---------------------------------------------------------------------

@dataclass(frozen=True)
class SaveResult:
    competitor: Competitor
    created: bool
    became_latest: bool  # False when an older observation was added as history only


def _snapshot(competitor: Competitor, item: CompetitorInput, source: ResearchSource | None,
              captured_at: datetime) -> CompetitorSnapshot:
    return CompetitorSnapshot(
        competitor=competitor, research_source=source, captured_at=captured_at, price_cents=item.price_cents,
        currency=item.currency, rating=item.rating, review_count=item.review_count,
        best_sellers_rank=item.best_sellers_rank, bsr_store=item.bsr_store,
        list_position=item.list_position, list_name=item.list_name if item.list_position is not None else None,
    )


def _apply_market(competitor: Competitor, item: CompetitorInput, captured_at: datetime,
                  source: ResearchSource | None) -> None:
    # A new observation replaces the latest price, rating and number of ratings, including unknowns: if one was
    # not captured this time it becomes unknown, not stale. The Best Sellers Rank is different: it is usually
    # typed in by hand from the book's own page, so an observation without one (for example a fresh paste of
    # the same list) keeps the last known rank together with the date it was seen. The snapshot still records
    # exactly what this observation had.
    competitor.price_cents = item.price_cents
    competitor.currency = item.currency
    competitor.rating = item.rating
    competitor.review_count = item.review_count
    if item.best_sellers_rank is not None:
        competitor.best_sellers_rank = item.best_sellers_rank
        competitor.bsr_store = item.bsr_store
        competitor.bsr_observed_at = captured_at
    if item.list_position is not None:
        competitor.list_position = item.list_position
        competitor.list_name = item.list_name
    competitor.captured_at = captured_at
    if source is not None:
        competitor.research_source = source


def save_competitor(
    session: Session,
    niche_id: int,
    item: CompetitorInput,
    *,
    source: ResearchSource | None = None,
    match_title: bool = False,
    actor: str = OWNER,
) -> SaveResult:
    """Add a competitor, or record a new observation of one already in this niche (same ASIN).

    With ``match_title`` a book without an ASIN is also matched by title, author
    and format (used for pasted lists, which carry no ASIN). Every call stores a
    snapshot, so the research history is kept.
    """
    niche = get_niche(session, niche_id)
    if item.marketplace != (niche.marketplace or DEFAULT_MARKETPLACE):
        raise ResearchError(f"This book was read for {get_marketplace(item.marketplace).label}, but the niche is "
                            f"researched on {get_marketplace(niche.marketplace).label}")
    captured_at = item.captured_at or (source.captured_at if source is not None else _now())
    if source is None:
        source = create_source(
            session, niche_id,
            SourceType.USER_PROVIDED_URL if item.amazon_url else SourceType.MANUAL_ENTRY,
            url=item.amazon_url, captured_at=captured_at, actor=actor,
        )

    existing = None
    if item.asin:
        existing = session.scalar(
            select(Competitor).where(Competitor.niche_id == niche_id, Competitor.asin == item.asin)
        )
    elif match_title:
        existing = find_same_book(session, niche_id, item)

    if existing is None:
        competitor = Competitor(niche_id=niche_id, currency=item.currency, **{f: getattr(item, f) for f in _DETAIL_FIELDS})
        _apply_market(competitor, item, captured_at, source)
        _auto_classify(competitor, niche_profile(niche))
        session.add(competitor)
        session.add(_snapshot(competitor, item, source, captured_at))
        session.flush()
        record_audit(session, "competitor_added", actor=actor, entity_type="competitor",
                     entity_id=str(competitor.id), details={"niche_id": niche_id, "asin": item.asin,
                                                            "source_type": source.source_type.value})
        return SaveResult(competitor, True, True)

    became_latest = captured_at >= _aware(existing.captured_at)
    if became_latest:
        for f in _DETAIL_FIELDS:  # fill in or refresh details, but never erase them with blanks
            value = getattr(item, f)
            if value is not None:
                setattr(existing, f, value)
        _apply_market(existing, item, captured_at, source)
        _auto_classify(existing, niche_profile(niche))
    elif item.best_sellers_rank is not None and (
        existing.bsr_observed_at is None or captured_at > _aware(existing.bsr_observed_at)
    ):
        # An older observation, but its rank is newer than the last known one (or there was none).
        existing.best_sellers_rank = item.best_sellers_rank
        existing.bsr_store = item.bsr_store
        existing.bsr_observed_at = captured_at
    session.add(_snapshot(existing, item, source, captured_at))
    session.flush()
    record_audit(session, "competitor_observed", actor=actor, entity_type="competitor",
                 entity_id=str(existing.id), details={"niche_id": niche_id, "asin": item.asin,
                                                      "latest": became_latest})
    return SaveResult(existing, False, became_latest)


def find_same_book(session: Session, niche_id: int, item: CompetitorInput) -> Competitor | None:
    """A competitor in this niche with the same title and author (and format when both are known)."""
    key = book_key(item.title, item.author)
    candidates = session.scalars(
        select(Competitor).where(Competitor.niche_id == niche_id, func.lower(Competitor.title) == item.title.lower())
    )
    for comp in candidates:
        if book_key(comp.title, comp.author) != key:
            continue
        if item.book_format is not None and comp.book_format is not None and item.book_format != comp.book_format:
            continue
        return comp
    return None


@dataclass(frozen=True)
class ImportSummary:
    source_id: int
    created: int
    updated: int
    history_only: int
    skipped_rows: int


def import_competitors(session: Session, niche_id: int, preview: CsvPreview, *, actor: str = OWNER) -> ImportSummary:
    """Save the valid rows of a validated CSV preview as one CSV_IMPORT source."""
    get_niche(session, niche_id)
    if not preview.valid_rows:
        raise ResearchError("There are no valid rows to import")
    now = _now()
    source = create_source(
        session, niche_id, SourceType.CSV_IMPORT, captured_at=now,
        notes=f"CSV import of {preview.filename}: {len(preview.valid_rows)} valid rows, "
              f"{len(preview.errors)} rows with errors skipped",
        actor=actor,
    )
    created = updated = history = 0
    for _row, item in preview.valid_rows:
        result = save_competitor(session, niche_id, item, source=source, actor=actor)
        if result.created:
            created += 1
        elif result.became_latest:
            updated += 1
        else:
            history += 1
    record_audit(session, "competitors_imported", actor=actor, entity_type="research_source",
                 entity_id=str(source.id), details={"niche_id": niche_id, "file": preview.filename,
                                                    "created": created, "updated": updated,
                                                    "history_only": history, "skipped": len(preview.errors)})
    return ImportSummary(source.id, created, updated, history, len(preview.errors))


def import_pasted_list(
    session: Session,
    niche_id: int,
    items: list[CompetitorInput],
    *,
    list_name: str | None,
    source_url: str | None,
    captured_at: datetime,
    skipped_rows: int = 0,
    actor: str = OWNER,
) -> ImportSummary:
    """Save books read from a pasted Amazon list as one research source.

    The pasted text itself is not stored. Books are matched to ones already in
    the niche by ASIN, or by title, author and format, so pasting the same list
    again adds a new observation instead of a duplicate.
    """
    get_niche(session, niche_id)
    if not items:
        raise ResearchError("There are no books to save. Tick at least one row")
    label = list_name or "Amazon list"
    source = create_source(
        session, niche_id, SourceType.USER_PROVIDED_URL if source_url else SourceType.MANUAL_ENTRY,
        url=source_url, captured_at=captured_at,
        notes=f"Pasted from {label} by the owner: {len(items)} books saved, {skipped_rows} rows left out. "
              "The app did not visit Amazon.",
        actor=actor,
    )
    created = updated = history = 0
    for item in items:
        result = save_competitor(session, niche_id, item, source=source, match_title=True, actor=actor)
        if result.created:
            created += 1
        elif result.became_latest:
            updated += 1
        else:
            history += 1
    record_audit(session, "bestseller_list_pasted", actor=actor, entity_type="research_source",
                 entity_id=str(source.id), details={"niche_id": niche_id, "list": label, "created": created,
                                                    "updated": updated, "history_only": history,
                                                    "skipped": skipped_rows})
    return ImportSummary(source.id, created, updated, history, skipped_rows)


def update_competitor_details(
    session: Session,
    competitor_id: int,
    *,
    title: str,
    author: str | None,
    book_format: BookFormat | None,
    category: str | None,
    page_count: int | None,
    notes: str | None,
    actor: str = OWNER,
) -> Competitor:
    """Correct descriptive details. Market values change only through new observations."""
    competitor = session.get(Competitor, competitor_id)
    if competitor is None:
        raise ResearchError(f"Competitor {competitor_id} does not exist")
    checked = CompetitorInput(title=title, author=author, book_format=book_format, category=category,
                              page_count=page_count, notes=notes)
    for f in ("title", "author", "book_format", "category", "page_count", "notes"):
        setattr(competitor, f, getattr(checked, f))
    _auto_classify(competitor, niche_profile(competitor.niche))
    session.flush()
    record_audit(session, "competitor_edited", actor=actor, entity_type="competitor", entity_id=str(competitor_id))
    return competitor


def fill_missing_market(
    session: Session,
    competitor_id: int,
    *,
    best_sellers_rank: int | None = None,
    bsr_store: BsrStore | None = None,
    price: Any = None,
    actor: str = OWNER,
) -> list[str]:
    """Fill in a Best Sellers Rank or price that the latest observation is missing.

    Only empty values are filled; a value that was already recorded is never overwritten (record a new
    observation for that). The values are written to the book and to its latest snapshot, so they stay part of
    the same research session in the history. Returns the names of the fields that were filled.
    """
    competitor = session.get(Competitor, competitor_id)
    if competitor is None:
        raise ResearchError(f"Competitor {competitor_id} does not exist")
    checked = CompetitorInput(marketplace=competitor.niche.marketplace or DEFAULT_MARKETPLACE,
                              title=competitor.title, book_format=competitor.book_format,
                              best_sellers_rank=best_sellers_rank, bsr_store=bsr_store if best_sellers_rank else None,
                              price_usd=price)
    latest = max(competitor.snapshots, key=lambda snap: (_aware(snap.captured_at), snap.id), default=None)
    filled: list[str] = []
    now = _now()
    if checked.best_sellers_rank is not None and competitor.best_sellers_rank is None:
        competitor.best_sellers_rank = checked.best_sellers_rank
        competitor.bsr_store = checked.bsr_store
        competitor.bsr_observed_at = now
        if latest is not None and latest.best_sellers_rank is None:
            latest.best_sellers_rank = checked.best_sellers_rank
            latest.bsr_store = checked.bsr_store
        filled.append("Best Sellers Rank")
    if checked.price_cents is not None and competitor.price_cents is None:
        competitor.price_cents = checked.price_cents
        competitor.currency = checked.currency
        if latest is not None and latest.price_cents is None:
            latest.price_cents = checked.price_cents
            latest.currency = checked.currency
        filled.append("price")
    if filled:
        session.flush()
        record_audit(session, "competitor_market_filled", actor=actor, entity_type="competitor",
                     entity_id=str(competitor_id), details={"filled": filled})
    return filled


def delete_competitor(session: Session, competitor_id: int, *, actor: str = OWNER) -> None:
    competitor = session.get(Competitor, competitor_id)
    if competitor is None:
        raise ResearchError(f"Competitor {competitor_id} does not exist")
    details = {"title": competitor.title, "asin": competitor.asin, "niche_id": competitor.niche_id,
               "snapshots": len(competitor.snapshots)}
    session.delete(competitor)
    session.flush()
    record_audit(session, "competitor_deleted", actor=actor, entity_type="competitor",
                 entity_id=str(competitor_id), details=details)


def list_competitors(
    session: Session,
    niche_id: int | None = None,
    *,
    search: str | None = None,
    book_format: BookFormat | None = None,
    relevance: Relevance | None = None,
) -> list[Competitor]:
    stmt = select(Competitor).options(selectinload(Competitor.niche), selectinload(Competitor.research_source))
    if niche_id is not None:
        stmt = stmt.where(Competitor.niche_id == niche_id)
    if relevance is not None:
        stmt = stmt.where(Competitor.relevance == relevance)
    if book_format is not None:
        stmt = stmt.where(Competitor.book_format == book_format)
    if search and search.strip():
        like = f"%{search.strip().lower()}%"
        stmt = stmt.where(or_(func.lower(Competitor.title).like(like), func.lower(Competitor.author).like(like),
                              func.lower(Competitor.category).like(like), func.lower(Competitor.asin).like(like)))
    return list(session.scalars(stmt.order_by(Competitor.best_sellers_rank.is_(None), Competitor.best_sellers_rank,
                                              Competitor.id)))


def competitor_history(session: Session, competitor_id: int) -> list[CompetitorSnapshot]:
    stmt = (select(CompetitorSnapshot).where(CompetitorSnapshot.competitor_id == competitor_id)
            .order_by(CompetitorSnapshot.captured_at, CompetitorSnapshot.id))
    return list(session.scalars(stmt))


# --- owner research notes ------------------------------------------------------------

def add_evidence(session: Session, niche_id: int, data: EvidenceInput, *, actor: str = OWNER) -> NicheEvidence:
    get_niche(session, niche_id)
    observed = data.observed_at or _now()
    source = None
    if data.source_url:
        source = create_source(session, niche_id, SourceType.PUBLIC_SOURCE, url=data.source_url,
                               captured_at=observed, notes=f"Cited by a {data.factor.value} research note",
                               actor=actor)
    evidence = NicheEvidence(niche_id=niche_id, factor=data.factor, rating=data.rating, note=data.note,
                             observed_at=observed, research_source=source)
    session.add(evidence)
    session.flush()
    record_audit(session, "evidence_added", actor=actor, entity_type="niche_evidence", entity_id=str(evidence.id),
                 details={"niche_id": niche_id, "factor": data.factor.value, "rating": data.rating})
    return evidence


def list_evidence(session: Session, niche_id: int) -> list[NicheEvidence]:
    stmt = (select(NicheEvidence).options(selectinload(NicheEvidence.research_source))
            .where(NicheEvidence.niche_id == niche_id).order_by(NicheEvidence.observed_at.desc(), NicheEvidence.id.desc()))
    return list(session.scalars(stmt))


def delete_evidence(session: Session, evidence_id: int, *, actor: str = OWNER) -> None:
    evidence = session.get(NicheEvidence, evidence_id)
    if evidence is None:
        raise ResearchError(f"Research note {evidence_id} does not exist")
    details = {"niche_id": evidence.niche_id, "factor": evidence.factor.value}
    session.delete(evidence)
    session.flush()
    record_audit(session, "evidence_deleted", actor=actor, entity_type="niche_evidence",
                 entity_id=str(evidence_id), details=details)
