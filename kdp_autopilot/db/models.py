"""Initial SQLAlchemy models (Phase 1).

Phase 1 covers the foundation tables: settings, audit trail, AI usage/cost
ledger, projects, niches, research sources and competitors. The remaining
tables named in the spec (manuscripts, chapters, versions, originality and
quality reports, assets, metadata, approvals, publications, sales, expenses,
opportunity scores, book ideas) are added in the phase that uses them,
through the schema-upgrade process in ``kdp_autopilot.db.migrations``.

Design rules applied here:
* Missing data stays NULL. Rating, review count and price are nullable so an
  unknown value is never stored as zero.
* Money is stored as integers (cents / micro-dollars) to avoid float errors.
* Foreign keys use RESTRICT so research evidence cannot vanish silently.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from kdp_autopilot.db.base import Base, TimestampMixin, new_uuid, utcnow
from kdp_autopilot.domain.enums import BookFormat, BookType, PublicationStatus, SourceType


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

    niche: Mapped[Niche] = relationship(back_populates="competitors")
    research_source: Mapped[ResearchSource | None] = relationship(back_populates="competitors")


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
