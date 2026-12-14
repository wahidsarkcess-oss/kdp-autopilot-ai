"""SQLAlchemy models.

Phase 1 (schema v1): settings, audit trail, AI usage/cost ledger, projects,
niches, research sources and competitors.
Phase 2 (schema v2): competitor ASIN / Best Sellers Rank / page count /
publication date, competitor snapshots (research history), niche evidence
(owner research notes per scoring factor) and opportunity scores.

The remaining tables named in the spec (manuscripts, chapters, versions,
originality and quality reports, assets, metadata, approvals, publications,
sales, expenses, book ideas) are added in the phase that uses them, through
the schema-upgrade process in ``kdp_autopilot.db.migrations``.

Design rules applied here:
* Missing data stays NULL. Rating, review count and price are nullable so an
  unknown value is never stored as zero.
* Money is stored as integers (cents / micro-dollars) to avoid float errors.
* Foreign keys use RESTRICT so research evidence cannot vanish silently.
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    Enum,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from kdp_autopilot.db.base import Base, TimestampMixin, new_uuid, utcnow
from kdp_autopilot.domain.enums import (
    BookFormat,
    BookType,
    Confidence,
    Freshness,
    PublicationStatus,
    Recommendation,
    ScoreFactor,
    ScoreStatus,
    SourceType,
)


def _enum(enum_cls, name: str) -> Enum:
    # Store enum values as text with a CHECK constraint (portable, readable in SQLite).
    return Enum(enum_cls, name=name, native_enum=False, create_constraint=True, validate_strings=True)


class UserSetting(TimestampMixin, Base):
    """Key/value settings the owner changes from the UI (non-secret values only)."""

    __tablename__ = "user_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    key: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    value: Mapped[str] = mapped_column(Text, nullable=False)


class AuditLog(Base):
    """Append-only record of significant actions."""

    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False, index=True)
    actor: Mapped[str] = mapped_column(String(100), nullable=False)
    action: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    entity_type: Mapped[str | None] = mapped_column(String(100))
    entity_id: Mapped[str | None] = mapped_column(String(100))
    details: Mapped[str | None] = mapped_column(Text)  # JSON text


class AIUsage(Base):
    """Ledger of AI calls. External cost is tracked so the spend cap can be enforced."""

    __tablename__ = "ai_usage"
    __table_args__ = (
        CheckConstraint("cost_microusd >= 0", name="cost_non_negative"),
        CheckConstraint("input_tokens IS NULL OR input_tokens >= 0", name="input_tokens_non_negative"),
        CheckConstraint("output_tokens IS NULL OR output_tokens >= 0", name="output_tokens_non_negative"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False, index=True)
    provider: Mapped[str] = mapped_column(String(50), nullable=False)  # e.g. manual_claude, ollama
    operation: Mapped[str] = mapped_column(String(100), nullable=False)
    model: Mapped[str | None] = mapped_column(String(100))
    is_external: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    cost_microusd: Mapped[int] = mapped_column(Integer, default=0, nullable=False)  # 1 USD = 1_000_000


class Niche(TimestampMixin, Base):
    __tablename__ = "niches"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(200), unique=True, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    marketplace: Mapped[str] = mapped_column(String(50), default="amazon.com", nullable=False)

    research_sources: Mapped[list[ResearchSource]] = relationship(back_populates="niche")
    competitors: Mapped[list[Competitor]] = relationship(back_populates="niche")
    projects: Mapped[list[Project]] = relationship(back_populates="niche")
    evidence: Mapped[list[NicheEvidence]] = relationship(back_populates="niche")
    opportunity_scores: Mapped[list[OpportunityScore]] = relationship(back_populates="niche")


class ResearchSource(TimestampMixin, Base):
    """Where a piece of research evidence came from, and when it was captured."""

    __tablename__ = "research_sources"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    niche_id: Mapped[int | None] = mapped_column(ForeignKey("niches.id", ondelete="RESTRICT"), index=True)
    source_type: Mapped[SourceType] = mapped_column(_enum(SourceType, "source_type"), nullable=False)
    url: Mapped[str | None] = mapped_column(String(2000))
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    notes: Mapped[str | None] = mapped_column(Text)

    niche: Mapped[Niche | None] = relationship(back_populates="research_sources")
    competitors: Mapped[list[Competitor]] = relationship(back_populates="research_source")


class Competitor(TimestampMixin, Base):
    """Metadata about a competing book, as lawfully captured. Never interiors or reviews."""

    __tablename__ = "competitors"
    __table_args__ = (
        CheckConstraint("rating IS NULL OR (rating >= 0 AND rating <= 5)", name="rating_range"),
        CheckConstraint("review_count IS NULL OR review_count >= 0", name="review_count_non_negative"),
        CheckConstraint("price_cents IS NULL OR price_cents >= 0", name="price_non_negative"),
        # Phase 2 columns (added by migration 2 as column constraints with these same names)
        CheckConstraint("best_sellers_rank IS NULL OR best_sellers_rank >= 1", name="bsr_positive"),
        CheckConstraint("page_count IS NULL OR page_count >= 1", name="page_count_positive"),
        Index("uq_competitors_niche_asin", "niche_id", "asin", unique=True),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    niche_id: Mapped[int] = mapped_column(ForeignKey("niches.id", ondelete="RESTRICT"), nullable=False, index=True)
    research_source_id: Mapped[int | None] = mapped_column(
        ForeignKey("research_sources.id", ondelete="RESTRICT"), index=True
    )
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    author: Mapped[str | None] = mapped_column(String(300))
    book_format: Mapped[BookFormat | None] = mapped_column(_enum(BookFormat, "book_format"))
    category: Mapped[str | None] = mapped_column(String(300))
    price_cents: Mapped[int | None] = mapped_column(Integer)
    currency: Mapped[str] = mapped_column(String(3), default="USD", nullable=False)
    rating: Mapped[float | None] = mapped_column()
    review_count: Mapped[int | None] = mapped_column(Integer)
    amazon_url: Mapped[str | None] = mapped_column(String(2000))
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    notes: Mapped[str | None] = mapped_column(Text)
    # Phase 2
    asin: Mapped[str | None] = mapped_column(String(10))
    best_sellers_rank: Mapped[int | None] = mapped_column(Integer)
    page_count: Mapped[int | None] = mapped_column(Integer)
    publication_date: Mapped[date | None] = mapped_column(Date)

    niche: Mapped[Niche] = relationship(back_populates="competitors")
    research_source: Mapped[ResearchSource | None] = relationship(back_populates="competitors")
    snapshots: Mapped[list[CompetitorSnapshot]] = relationship(
        back_populates="competitor",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="CompetitorSnapshot.captured_at",
    )


class CompetitorSnapshot(Base):
    """One dated observation of a competitor's market fields (research history).

    Every capture of a competitor adds a snapshot, so changes in price, rating,
    review count and rank over time are kept. Unknown values stay NULL.
    """

    __tablename__ = "competitor_snapshots"
    __table_args__ = (
        CheckConstraint("rating IS NULL OR (rating >= 0 AND rating <= 5)", name="rating_range"),
        CheckConstraint("review_count IS NULL OR review_count >= 0", name="review_count_non_negative"),
        CheckConstraint("price_cents IS NULL OR price_cents >= 0", name="price_non_negative"),
        CheckConstraint("best_sellers_rank IS NULL OR best_sellers_rank >= 1", name="bsr_positive"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    competitor_id: Mapped[int] = mapped_column(
        ForeignKey("competitors.id", ondelete="CASCADE"), nullable=False, index=True
    )
    research_source_id: Mapped[int | None] = mapped_column(
        ForeignKey("research_sources.id", ondelete="RESTRICT"), index=True
    )
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    price_cents: Mapped[int | None] = mapped_column(Integer)
    currency: Mapped[str] = mapped_column(String(3), default="USD", nullable=False)
    rating: Mapped[float | None] = mapped_column()
    review_count: Mapped[int | None] = mapped_column(Integer)
    best_sellers_rank: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    competitor: Mapped[Competitor] = relationship(back_populates="snapshots")
    research_source: Mapped[ResearchSource | None] = relationship()


class NicheEvidence(TimestampMixin, Base):
    """An owner research note for one scoring factor, with a 1-5 judgment.

    Used for factors that cannot be measured from competitor metadata (reader
    problems and content gaps, production feasibility, long-term relevance)
    and as supporting evidence for the others.
    """

    __tablename__ = "niche_evidence"
    __table_args__ = (CheckConstraint("rating >= 1 AND rating <= 5", name="rating_range"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    niche_id: Mapped[int] = mapped_column(ForeignKey("niches.id", ondelete="RESTRICT"), nullable=False, index=True)
    research_source_id: Mapped[int | None] = mapped_column(
        ForeignKey("research_sources.id", ondelete="RESTRICT"), index=True
    )
    factor: Mapped[ScoreFactor] = mapped_column(_enum(ScoreFactor, "score_factor"), nullable=False)
    rating: Mapped[int] = mapped_column(Integer, nullable=False)
    note: Mapped[str] = mapped_column(Text, nullable=False)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    niche: Mapped[Niche] = relationship(back_populates="evidence")
    research_source: Mapped[ResearchSource | None] = relationship()


class OpportunityScore(Base):
    """A saved run of the opportunity scoring engine for one niche.

    The full factor breakdown (scores, evidence, missing information) is kept
    as JSON so a past result can be shown exactly as it was computed.
    """

    __tablename__ = "opportunity_scores"
    __table_args__ = (
        CheckConstraint("overall_score IS NULL OR (overall_score >= 0 AND overall_score <= 100)", name="score_range"),
        CheckConstraint("weight_coverage >= 0 AND weight_coverage <= 1", name="coverage_range"),
        CheckConstraint("status = 'SCORED' OR overall_score IS NULL", name="insufficient_has_no_score"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    niche_id: Mapped[int] = mapped_column(ForeignKey("niches.id", ondelete="RESTRICT"), nullable=False, index=True)
    scored_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False, index=True)
    status: Mapped[ScoreStatus] = mapped_column(_enum(ScoreStatus, "score_status"), nullable=False)
    overall_score: Mapped[float | None] = mapped_column(Float)
    confidence: Mapped[Confidence] = mapped_column(_enum(Confidence, "confidence"), nullable=False)
    recommendation: Mapped[Recommendation] = mapped_column(_enum(Recommendation, "recommendation"), nullable=False)
    freshness: Mapped[Freshness] = mapped_column(_enum(Freshness, "freshness"), nullable=False)
    newest_evidence_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    oldest_evidence_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    weight_coverage: Mapped[float] = mapped_column(Float, nullable=False)
    competitor_count: Mapped[int] = mapped_column(Integer, nullable=False)
    engine_version: Mapped[str] = mapped_column(String(20), nullable=False)
    weights_json: Mapped[str] = mapped_column(Text, nullable=False)
    result_json: Mapped[str] = mapped_column(Text, nullable=False)

    niche: Mapped[Niche] = relationship(back_populates="opportunity_scores")


class Project(TimestampMixin, Base):
    """One book project. ``id`` is the unique project ID required by the spec."""

    __tablename__ = "projects"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    working_title: Mapped[str] = mapped_column(String(500), nullable=False)
    book_type: Mapped[BookType | None] = mapped_column(_enum(BookType, "book_type"))
    status: Mapped[PublicationStatus] = mapped_column(
        _enum(PublicationStatus, "publication_status"), default=PublicationStatus.DRAFT, nullable=False, index=True
    )
    niche_id: Mapped[int | None] = mapped_column(ForeignKey("niches.id", ondelete="RESTRICT"), index=True)
    notes: Mapped[str | None] = mapped_column(Text)

    niche: Mapped[Niche | None] = relationship(back_populates="projects")
