"""SQLAlchemy models.

Phase 1 (schema v1): settings, audit trail, AI usage/cost ledger, projects,
niches, research sources and competitors.
Phase 2 (schema v2): competitor ASIN / Best Sellers Rank / page count /
publication date, competitor snapshots (research history), niche evidence
(owner research notes per scoring factor) and opportunity scores.

Phase 3 (schema v3): AI generation records (prompts and answers), book
ideas (concepts), manuscripts, chapters, immutable chapter revisions and
manuscript versions; projects link to the opportunity score they started from.

Phase 4 (schema v4): comparison library, originality reports and findings,
quality reports and the owner's rights / AI-use declarations.

Phase 5 (schema v5): stored files (assets, content-addressed with SHA-256),
cover design versions, production builds and the files each build wrote;
quality reports record the production build whose files they checked.

Phase 6 (schema v6): owner account and sessions, KDP listing versions (with
their description TXT and metadata JSON files), publication approvals tied to
exact versions and file hashes, publication status events and publications
(ASIN per format); quality reports record the listing version they checked.

Coloring books (v8) and their KDP listing, approval and publishing records (v9)
are described next to their models below.

Phase 7 (schema v7): sales report imports and their lines (estimated
royalties, KENP pages read, units ordered), the owner's identifier-to-book
links, KENP per-page rates, royalty payments (paid, kept apart from
estimates) and expenses.

Design rules applied here:
* Missing data stays NULL. Rating, review count and price are nullable so an
  unknown value is never stored as zero.
* Money is stored as integers (cents / micro-dollars) to avoid float errors.
* Foreign keys use RESTRICT so research evidence cannot vanish silently.
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    DDL,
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
    UniqueConstraint,
    event,
)
from sqlalchemy import text as text_clause
from sqlalchemy.orm import Mapped, mapped_column, relationship

from kdp_autopilot.db.base import Base, TimestampMixin, new_uuid, utcnow
from kdp_autopilot.domain.enums import (
    AIDisclosure,
    AssetKind,
    EntrySource,
    ExpenseCategory,
    PeriodGranularity,
    SalesImportStatus,
    SalesReportKind,
    PublicationFormat,
    BookFormat,
    BsrStore,
    Relevance,
    RelevanceSource,
    BookType,
    CheckStatus,
    ComparisonRights,
    Confidence,
    FindingResolution,
    FindingSeverity,
    Freshness,
    GenerationStage,
    GenerationStatus,
    OriginalityCheck,
    PaperType,
    PublicationStatus,
    Recommendation,
    RevisionSource,
    RightsBasis,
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
    __table_args__ = (CheckConstraint(
        "estimated_startup_cost_cents IS NULL OR estimated_startup_cost_cents >= 0",
        name="estimated_startup_cost_non_negative",
    ),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(200), unique=True, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    marketplace: Mapped[str] = mapped_column(String(50), default="amazon.com", nullable=False)
    # The Amazon category the niche is researched in, as the owner names it (for example "Coloring Books for Grown-Ups").
    category_name: Mapped[str | None] = mapped_column(String(300))
    # v13: the owner's planned book, used to sort competitors (for example "coloring book", "animals", "kids").
    product_type: Mapped[str | None] = mapped_column(String(100))
    subject: Mapped[str | None] = mapped_column(String(200))
    audience: Mapped[str | None] = mapped_column(String(100))
    keywords: Mapped[str | None] = mapped_column(String(500))
    # Optional owner-entered expected launch/setup spend, used only for budget filtering.
    estimated_startup_cost_cents: Mapped[int | None] = mapped_column(Integer)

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
        # v11 column (added by migration 11 as a column constraint with this same name)
        CheckConstraint("list_position IS NULL OR list_position >= 1", name="list_position_positive"),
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
    # v11: the owner's own notes stay in ``notes``; the note an imported list writes goes here instead.
    import_note: Mapped[str | None] = mapped_column(Text)
    # v11: place on the newest best-seller list this book was seen on (not Amazon's Best Sellers Rank).
    list_position: Mapped[int | None] = mapped_column(Integer)
    list_name: Mapped[str | None] = mapped_column(String(300))
    # v11: the store the latest known rank belongs to, and when that rank was seen. A later observation without
    # a rank keeps this last known rank (with its own date) instead of wiping it.
    bsr_store: Mapped[BsrStore | None] = mapped_column(_enum(BsrStore, "bsr_store"))
    bsr_observed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # v13: how close this book is to the owner's planned book. NULL until the niche is described.
    relevance: Mapped[Relevance | None] = mapped_column(_enum(Relevance, "relevance"))
    relevance_source: Mapped[RelevanceSource | None] = mapped_column(_enum(RelevanceSource, "relevance_source"))
    relevance_reason: Mapped[str | None] = mapped_column(String(300))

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
        CheckConstraint("list_position IS NULL OR list_position >= 1", name="list_position_positive"),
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
    # v11
    bsr_store: Mapped[BsrStore | None] = mapped_column(_enum(BsrStore, "bsr_store"))
    list_position: Mapped[int | None] = mapped_column(Integer)
    list_name: Mapped[str | None] = mapped_column(String(300))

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
    # Phase 3: the scoring run the owner started this book from.
    opportunity_score_id: Mapped[int | None] = mapped_column(
        ForeignKey("opportunity_scores.id", ondelete="RESTRICT"), index=True
    )

    niche: Mapped[Niche | None] = relationship(back_populates="projects")
    opportunity_score: Mapped[OpportunityScore | None] = relationship()
    ideas: Mapped[list[BookIdea]] = relationship(back_populates="project", order_by="BookIdea.id")
    generations: Mapped[list[GenerationRecord]] = relationship(
        back_populates="project", order_by="GenerationRecord.id"
    )
    manuscript: Mapped[Manuscript | None] = relationship(back_populates="project", uselist=False)


# --- Phase 3: AI book factory ---------------------------------------------------------

class GenerationRecord(Base):
    """One AI request for a Book Factory stage: the exact prompt, the answer and the outcome.

    Manual Claude requests wait in AWAITING_RESPONSE until the owner pastes
    Claude's answer. Every answer is validated before it is used.
    """

    __tablename__ = "generation_requests"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False, index=True)
    stage: Mapped[GenerationStage] = mapped_column(_enum(GenerationStage, "generation_stage"), nullable=False)
    chapter_id: Mapped[int | None] = mapped_column(ForeignKey("chapters.id", ondelete="RESTRICT"), index=True)
    provider: Mapped[str] = mapped_column(String(50), nullable=False)
    model: Mapped[str | None] = mapped_column(String(200))
    status: Mapped[GenerationStatus] = mapped_column(
        _enum(GenerationStatus, "generation_status"), nullable=False, index=True
    )
    system_text: Mapped[str] = mapped_column(Text, nullable=False)
    prompt_text: Mapped[str] = mapped_column(Text, nullable=False)
    response_text: Mapped[str | None] = mapped_column(Text)
    parsed_json: Mapped[str | None] = mapped_column(Text)
    warnings_json: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    project: Mapped[Project] = relationship(back_populates="generations")
    chapter: Mapped[Chapter | None] = relationship()


class BookIdea(Base):
    """One generated book concept. Five are created per concept run; the owner selects one."""

    __tablename__ = "book_ideas"
    __table_args__ = (
        CheckConstraint("position >= 1 AND position <= 5", name="position_range"),
        CheckConstraint("estimated_pages IS NULL OR estimated_pages >= 1", name="pages_positive"),
        UniqueConstraint("generation_id", "position", name="uq_book_ideas_generation_position"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False, index=True)
    generation_id: Mapped[int] = mapped_column(
        ForeignKey("generation_requests.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    working_title: Mapped[str] = mapped_column(String(200), nullable=False)
    premise: Mapped[str] = mapped_column(Text, nullable=False)
    target_reader: Mapped[str] = mapped_column(Text, nullable=False)
    angle: Mapped[str] = mapped_column(Text, nullable=False)
    book_type: Mapped[BookType] = mapped_column(_enum(BookType, "idea_book_type"), nullable=False)
    estimated_pages: Mapped[int | None] = mapped_column(Integer)
    selected: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    project: Mapped[Project] = relationship(back_populates="ideas")


class Manuscript(TimestampMixin, Base):
    """The book plan and text for one project (one manuscript per project)."""

    __tablename__ = "manuscripts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False, unique=True
    )
    concept_id: Mapped[int | None] = mapped_column(ForeignKey("book_ideas.id", ondelete="RESTRICT"))
    title: Mapped[str | None] = mapped_column(String(200))
    subtitle: Mapped[str | None] = mapped_column(String(250))
    target_reader: Mapped[str | None] = mapped_column(Text)
    reader_needs_json: Mapped[str | None] = mapped_column(Text)
    learning_outcomes_json: Mapped[str | None] = mapped_column(Text)
    reading_level: Mapped[str | None] = mapped_column(String(100))
    age_range: Mapped[str | None] = mapped_column(String(50))
    tone: Mapped[str | None] = mapped_column(String(200))

    project: Mapped[Project] = relationship(back_populates="manuscript")
    concept: Mapped[BookIdea | None] = relationship()
    chapters: Mapped[list[Chapter]] = relationship(back_populates="manuscript", order_by="Chapter.position")
    versions: Mapped[list[ManuscriptVersion]] = relationship(
        back_populates="manuscript", order_by="ManuscriptVersion.version_no"
    )


class Chapter(TimestampMixin, Base):
    """One entry of the table of contents, with its writing brief. Text lives in revisions."""

    __tablename__ = "chapters"
    __table_args__ = (
        CheckConstraint("position >= 1", name="position_positive"),
        CheckConstraint("target_words IS NULL OR target_words >= 1", name="target_words_positive"),
        UniqueConstraint("manuscript_id", "position", name="uq_chapters_manuscript_position"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    manuscript_id: Mapped[int] = mapped_column(
        ForeignKey("manuscripts.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    key_points_json: Mapped[str] = mapped_column(Text, nullable=False)
    brief_purpose: Mapped[str | None] = mapped_column(Text)
    brief_points_json: Mapped[str | None] = mapped_column(Text)
    brief_activities_json: Mapped[str | None] = mapped_column(Text)
    target_words: Mapped[int | None] = mapped_column(Integer)

    manuscript: Mapped[Manuscript] = relationship(back_populates="chapters")
    revisions: Mapped[list[ChapterRevision]] = relationship(
        back_populates="chapter", order_by="ChapterRevision.revision_no"
    )


class ChapterRevision(Base):
    """An immutable copy of a chapter's text. Edits add a revision; nothing is overwritten.

    A database trigger refuses UPDATE and DELETE on this table.
    """

    __tablename__ = "chapter_revisions"
    __table_args__ = (
        CheckConstraint("revision_no >= 1", name="revision_positive"),
        CheckConstraint("word_count >= 0", name="word_count_non_negative"),
        UniqueConstraint("chapter_id", "revision_no", name="uq_chapter_revisions_chapter_revision"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    chapter_id: Mapped[int] = mapped_column(ForeignKey("chapters.id", ondelete="RESTRICT"), nullable=False, index=True)
    revision_no: Mapped[int] = mapped_column(Integer, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    word_count: Mapped[int] = mapped_column(Integer, nullable=False)
    source: Mapped[RevisionSource] = mapped_column(_enum(RevisionSource, "revision_source"), nullable=False)
    generation_id: Mapped[int | None] = mapped_column(ForeignKey("generation_requests.id", ondelete="RESTRICT"))
    validation_status: Mapped[CheckStatus] = mapped_column(_enum(CheckStatus, "check_status"), nullable=False)
    validation_json: Mapped[str] = mapped_column(Text, nullable=False)
    note: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    chapter: Mapped[Chapter] = relationship(back_populates="revisions")


class ManuscriptVersion(Base):
    """A saved snapshot of the whole manuscript: which revision of every chapter, plus title.

    ``locked_at`` marks the owner's content approval. A trigger refuses any
    change to a locked version and any DELETE, so an approved manuscript can
    never be overwritten silently; later edits always become a new version.
    (Publication approval, tied to cover and metadata too, is Phase 6.)
    """

    __tablename__ = "manuscript_versions"
    __table_args__ = (
        CheckConstraint("version_no >= 1", name="version_positive"),
        UniqueConstraint("manuscript_id", "version_no", name="uq_manuscript_versions_manuscript_version"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    manuscript_id: Mapped[int] = mapped_column(
        ForeignKey("manuscripts.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    version_no: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    subtitle: Mapped[str | None] = mapped_column(String(250))
    chapters_json: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    word_count: Mapped[int] = mapped_column(Integer, nullable=False)
    note: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    locked_by: Mapped[str | None] = mapped_column(String(100))

    manuscript: Mapped[Manuscript] = relationship(back_populates="versions")


# --- Phase 4: originality and quality --------------------------------------------------

class ComparisonDocument(Base):
    """Lawful comparison material the owner adds for phrase matching (own work, public domain, licensed).

    Never competitor interiors or reviews: the owner records why the text may be kept.
    """

    __tablename__ = "comparison_documents"
    __table_args__ = (CheckConstraint("word_count >= 0", name="word_count_non_negative"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    author: Mapped[str | None] = mapped_column(String(300))
    rights_basis: Mapped[ComparisonRights] = mapped_column(_enum(ComparisonRights, "comparison_rights"),
                                                           nullable=False)
    source_note: Mapped[str | None] = mapped_column(Text)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    word_count: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class OriginalityReport(Base):
    """One run of the Originality Guard on one saved manuscript version."""

    __tablename__ = "originality_reports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False, index=True)
    manuscript_version_id: Mapped[int] = mapped_column(
        ForeignKey("manuscript_versions.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    version_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    engine_version: Mapped[str] = mapped_column(String(20), nullable=False)
    overall_status: Mapped[CheckStatus] = mapped_column(_enum(CheckStatus, "originality_status"), nullable=False)
    checks_json: Mapped[str] = mapped_column(Text, nullable=False)  # per-check status and detail
    settings_json: Mapped[str] = mapped_column(Text, nullable=False)  # thresholds and inputs used
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reviewed_by: Mapped[str | None] = mapped_column(String(100))
    review_note: Mapped[str | None] = mapped_column(Text)

    findings: Mapped[list[OriginalityFinding]] = relationship(back_populates="report",
                                                               order_by="OriginalityFinding.id")
    manuscript_version: Mapped[ManuscriptVersion] = relationship()


class OriginalityFinding(Base):
    """One finding with its source evidence and confidence. SERIOUS findings block publishing approval."""

    __tablename__ = "originality_findings"
    __table_args__ = (
        CheckConstraint("resolution = 'OPEN' OR (resolution_note IS NOT NULL AND resolved_at IS NOT NULL)",
                        name="resolution_has_note"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    report_id: Mapped[int] = mapped_column(ForeignKey("originality_reports.id", ondelete="RESTRICT"),
                                           nullable=False, index=True)
    check_key: Mapped[OriginalityCheck] = mapped_column(_enum(OriginalityCheck, "originality_check"), nullable=False)
    severity: Mapped[FindingSeverity] = mapped_column(_enum(FindingSeverity, "finding_severity"), nullable=False)
    confidence: Mapped[Confidence] = mapped_column(_enum(Confidence, "finding_confidence"), nullable=False)
    blocking: Mapped[bool] = mapped_column(Boolean, nullable=False)
    location: Mapped[str | None] = mapped_column(String(300))
    message: Mapped[str] = mapped_column(Text, nullable=False)
    evidence_json: Mapped[str] = mapped_column(Text, nullable=False)
    resolution: Mapped[FindingResolution] = mapped_column(
        _enum(FindingResolution, "finding_resolution"), default=FindingResolution.OPEN, nullable=False
    )
    resolution_note: Mapped[str | None] = mapped_column(Text)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_by: Mapped[str | None] = mapped_column(String(100))

    report: Mapped[OriginalityReport] = relationship(back_populates="findings")


class QualityReport(Base):
    """One quality-control run (content, formatting, compliance) on one saved manuscript version."""

    __tablename__ = "quality_reports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False, index=True)
    manuscript_version_id: Mapped[int] = mapped_column(
        ForeignKey("manuscript_versions.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    originality_report_id: Mapped[int | None] = mapped_column(
        ForeignKey("originality_reports.id", ondelete="RESTRICT"), index=True
    )
    declaration_id: Mapped[int | None] = mapped_column(
        ForeignKey("compliance_declarations.id", ondelete="RESTRICT"), index=True
    )
    version_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    engine_version: Mapped[str] = mapped_column(String(20), nullable=False)
    overall_status: Mapped[CheckStatus] = mapped_column(_enum(CheckStatus, "quality_status"), nullable=False)
    content_status: Mapped[CheckStatus] = mapped_column(_enum(CheckStatus, "quality_content_status"), nullable=False)
    formatting_status: Mapped[CheckStatus] = mapped_column(_enum(CheckStatus, "quality_formatting_status"),
                                                           nullable=False)
    compliance_status: Mapped[CheckStatus] = mapped_column(_enum(CheckStatus, "quality_compliance_status"),
                                                           nullable=False)
    checks_json: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reviewed_by: Mapped[str | None] = mapped_column(String(100))
    review_note: Mapped[str | None] = mapped_column(Text)
    # Phase 5: the production build whose files the formatting checks read (NULL = no build yet).
    production_build_id: Mapped[int | None] = mapped_column(
        ForeignKey("production_builds.id", ondelete="RESTRICT"), index=True
    )

    # Phase 6: the KDP listing version whose metadata and description were checked (NULL = none yet).
    listing_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("listing_versions.id", ondelete="RESTRICT"), index=True
    )

    manuscript_version: Mapped[ManuscriptVersion] = relationship()
    originality_report: Mapped[OriginalityReport | None] = relationship()


class ComplianceDeclaration(Base):
    """The owner's rights and AI-use declaration for a project. Append-only: the newest one applies."""

    __tablename__ = "compliance_declarations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False, index=True)
    rights_basis: Mapped[RightsBasis] = mapped_column(_enum(RightsBasis, "rights_basis"), nullable=False)
    ai_text: Mapped[AIDisclosure] = mapped_column(_enum(AIDisclosure, "ai_text_disclosure"), nullable=False)
    ai_images: Mapped[AIDisclosure] = mapped_column(_enum(AIDisclosure, "ai_images_disclosure"), nullable=False)
    ai_translation: Mapped[AIDisclosure] = mapped_column(_enum(AIDisclosure, "ai_translation_disclosure"),
                                                         nullable=False)
    notes: Mapped[str | None] = mapped_column(Text)
    declared_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    declared_by: Mapped[str] = mapped_column(String(100), nullable=False)


class ClaimReview(Base):
    """The owner's verdict on one factual claim in a project's text (schema v15). Append-only, enforced by
    triggers since schema v16: the newest row for a claim applies, and a withdrawn verdict is a new REOPENED row.

    A claim is found by ``quality.claims`` and identified by a hash of its normalised sentence, so a verdict stays
    with the sentence in later manuscript versions while it is unchanged, and is asked for again when the
    sentence is reworded. ``VERIFIED`` needs a source; ``NOT_A_CLAIM`` needs a note; ``REOPENED`` withdraws an
    earlier verdict.
    """

    __tablename__ = "claim_reviews"
    __table_args__ = (
        CheckConstraint("verdict IN ('VERIFIED', 'NOT_A_CLAIM', 'REOPENED')", name="verdict_known"),
        CheckConstraint("length(claim_key) = 32", name="claim_key_length"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False, index=True)
    claim_key: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    chapter_title: Mapped[str] = mapped_column(String(300), nullable=False)
    claim_text: Mapped[str] = mapped_column(Text, nullable=False)
    kinds: Mapped[str] = mapped_column(String(100), nullable=False)
    verdict: Mapped[str] = mapped_column(String(20), nullable=False)
    source: Mapped[str | None] = mapped_column(Text)
    note: Mapped[str | None] = mapped_column(Text)
    reviewed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    reviewed_by: Mapped[str] = mapped_column(String(100), nullable=False)
    # v17: the checked claim_evidence row a VERIFIED verdict rests on (NULL for verdicts with a free-text source,
    # including every verdict recorded before v17). A plain integer, checked by the service, so the column can
    # be added to the append-only table with ALTER TABLE.
    evidence_id: Mapped[int | None] = mapped_column(Integer)


EVIDENCE_SOURCE_TYPES = ("GUIDELINE", "JOURNAL_ARTICLE", "BOOK", "GOVERNMENT", "PROFESSIONAL_BODY", "WEBSITE",
                         "OTHER")


class EvidenceSource(Base):
    """One entry of the owner's reusable reference library (schema v17).

    Everything in it is typed by the owner from a source they hold: the app never looks anything up, and never
    fills in an author, date, DOI or page. A source can support several claims, but each link is a separate
    ``ClaimEvidence`` row the owner confirms claim by claim. Entries can be corrected (audited) or retired, never
    deleted: claim evidence keeps a snapshot of the citation as it was when it was linked.
    """

    __tablename__ = "evidence_sources"
    __table_args__ = (
        CheckConstraint("source_type IN ('GUIDELINE', 'JOURNAL_ARTICLE', 'BOOK', 'GOVERNMENT', "
                        "'PROFESSIONAL_BODY', 'WEBSITE', 'OTHER')", name="source_type_known"),
        CheckConstraint("length(trim(author_org)) > 0 AND length(trim(title)) > 0", name="source_named"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    author_org: Mapped[str] = mapped_column(String(300), nullable=False)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    published: Mapped[str | None] = mapped_column(String(40))  # as the source gives it: "2023", "March 2024"
    locator: Mapped[str | None] = mapped_column(String(1000))  # https URL or DOI
    source_type: Mapped[str] = mapped_column(String(30), nullable=False)
    passage: Mapped[str | None] = mapped_column(Text)  # the relevant passage, page or section
    last_checked_on: Mapped[date | None] = mapped_column(Date)
    notes: Mapped[str | None] = mapped_column(Text)
    retired: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    created_by: Mapped[str] = mapped_column(String(100), nullable=False)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ClaimEvidence(Base):
    """A source attached to one claim (schema v17). Append-only: the newest row per claim and source applies.

    ``SUPPLIED`` means the owner named the source but has not confirmed it says this; ``CHECKED`` means they
    opened it and confirmed that it supports this exact sentence (at ``section``); ``WITHDRAWN`` removes it.
    Only a CHECKED source lets a health, medical, research or science claim be verified.
    """

    __tablename__ = "claim_evidence"
    __table_args__ = (
        CheckConstraint("status IN ('SUPPLIED', 'CHECKED', 'WITHDRAWN')", name="evidence_status_known"),
        CheckConstraint("length(claim_key) = 32", name="evidence_claim_key_length"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False, index=True)
    claim_key: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("evidence_sources.id", ondelete="RESTRICT"), nullable=False,
                                           index=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    section: Mapped[str | None] = mapped_column(String(300))  # page, section or table in the source
    citation: Mapped[str] = mapped_column(Text, nullable=False)  # snapshot of the source when this row was made
    note: Mapped[str | None] = mapped_column(Text)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    recorded_by: Mapped[str] = mapped_column(String(100), nullable=False)


class ManualClaim(Base):
    """A claim the owner added from an exact manuscript passage (schema v18), because the rule-based screen can't
    find every clinical statement. Append-only: the newest row per claim applies; ``WITHDRAWN`` takes it back.

    A manual claim goes through exactly the same rules as a detected one: the same verdicts, the same checked
    evidence for health, medical, research and science claims, and the same publishing gate.
    """

    __tablename__ = "manual_claims"
    __table_args__ = (
        CheckConstraint("action IN ('ADDED', 'WITHDRAWN')", name="manual_claim_action_known"),
        CheckConstraint("length(claim_key) = 32", name="manual_claim_key_length"),
        CheckConstraint("length(trim(kinds)) > 0", name="manual_claim_has_kind"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False, index=True)
    claim_key: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    chapter_title: Mapped[str] = mapped_column(String(300), nullable=False)
    passage: Mapped[str] = mapped_column(Text, nullable=False)
    kinds: Mapped[str] = mapped_column(String(100), nullable=False)
    action: Mapped[str] = mapped_column(String(20), nullable=False)
    note: Mapped[str | None] = mapped_column(Text)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    recorded_by: Mapped[str] = mapped_column(String(100), nullable=False)


SOURCE_CHECK_OUTCOMES = ("REACHABLE", "UNREACHABLE", "UNVERIFIED")


class SourceCheck(Base):
    """One optional check of a library source's https address or DOI record (schema v18). Append-only.

    REACHABLE means the address answered; it never means the page supports a claim, and a check never changes a
    source or a verdict. ``registry_*`` hold what the DOI registry returned, shown beside the owner's own entry
    for comparison and never copied into it.
    """

    __tablename__ = "source_checks"
    __table_args__ = (
        CheckConstraint("outcome IN ('REACHABLE', 'UNREACHABLE', 'UNVERIFIED')", name="source_check_outcome_known"),
        CheckConstraint("target_kind IN ('URL', 'DOI')", name="source_check_kind_known"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("evidence_sources.id", ondelete="RESTRICT"), nullable=False,
                                           index=True)
    target_kind: Mapped[str] = mapped_column(String(10), nullable=False)
    target: Mapped[str] = mapped_column(String(1000), nullable=False)
    outcome: Mapped[str] = mapped_column(String(20), nullable=False)
    http_status: Mapped[int | None] = mapped_column(Integer)
    detail: Mapped[str] = mapped_column(Text, nullable=False)
    registry_title: Mapped[str | None] = mapped_column(Text)
    registry_year: Mapped[str | None] = mapped_column(String(20))
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    checked_by: Mapped[str] = mapped_column(String(100), nullable=False)


class ClaimRecord(Base):
    """One factual statement of one book, with a number that it keeps (schema v20).

    The statement itself never changes here: when its words change in the book, the new sentence gets its own record that
    ``replaces`` this one. What is known about it stands in ``ClaimEvent`` rows; the state shown to the owner is worked out
    from them (``services.claim_records``) and never stored, so it can't disagree with its own history.
    ``claim_key`` is the key that ``ClaimReview`` and ``ClaimEvidence`` use, so older verdicts belong to the same record.
    ``chapter_id`` is a plain number: a chapter that is planned again may go, its records stay.
    """

    __tablename__ = "claim_records"
    __table_args__ = (
        UniqueConstraint("project_id", "claim_key", name="uq_claim_records_project_key"),
        UniqueConstraint("project_id", "number", name="uq_claim_records_project_number"),
        CheckConstraint("length(claim_key) = 32", name="claim_record_key_length"),
        CheckConstraint("number >= 1", name="claim_record_number_positive"),
        CheckConstraint("risk IN ('HIGH', 'MEDIUM', 'LOW')", name="claim_record_risk_known"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False, index=True)
    number: Mapped[int] = mapped_column(Integer, nullable=False)
    claim_key: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    claim_text: Mapped[str] = mapped_column(Text, nullable=False)
    chapter_id: Mapped[int | None] = mapped_column(Integer)
    chapter_title: Mapped[str | None] = mapped_column(String(300))
    category: Mapped[str] = mapped_column(String(30), nullable=False)
    subject: Mapped[str] = mapped_column(String(30), nullable=False)
    risk: Mapped[str] = mapped_column(String(10), nullable=False)
    origin: Mapped[str] = mapped_column(String(20), nullable=False)  # who picked it: APP, PLAN, EDITOR, OWNER, CORRECTION
    replaces_id: Mapped[int | None] = mapped_column(Integer)  # the record of the sentence it took the place of
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


CLAIM_EVENT_KINDS = ("SUGGESTED", "OPENED", "NOT_OPENED", "PASTED", "COMPARED", "READ", "NO_FACT", "RESET", "RISK",
                     "PROPOSED", "REJECTED", "CORRECTED")


class ClaimEvent(Base):
    """One thing that happened to a statement (schema v20). Append-only, enforced by triggers.

    SUGGESTED: somebody named a source (``by`` AI or OWNER); nobody has opened it. OPENED / NOT_OPENED: the app visited the
    address. PASTED: the owner copied what the source says. COMPARED: Claude read the passage against the statement. READ: a
    person read the source and says what it says. Only READ can make a statement human verified.
    """

    __tablename__ = "claim_events"
    __table_args__ = (
        CheckConstraint("kind IN (" + ", ".join(f"'{k}'" for k in CLAIM_EVENT_KINDS) + ")", name="claim_event_kind_known"),
        CheckConstraint("by_whom IN ('APP', 'AI', 'OWNER')", name="claim_event_by_known"),
        CheckConstraint("verdict IS NULL OR verdict IN ('SUPPORTS', 'CONTRADICTS', 'INSUFFICIENT', 'DEPENDS')",
                        name="claim_event_verdict_known"),
        CheckConstraint("kind <> 'READ' OR by_whom = 'OWNER'", name="claim_event_read_by_a_person"),
        CheckConstraint("kind <> 'COMPARED' OR by_whom = 'AI'", name="claim_event_compared_by_ai"),
        CheckConstraint("kind NOT IN ('READ', 'COMPARED') OR verdict IS NOT NULL", name="claim_event_has_verdict"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    record_id: Mapped[int] = mapped_column(ForeignKey("claim_records.id", ondelete="RESTRICT"), nullable=False, index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    by_whom: Mapped[str] = mapped_column(String(10), nullable=False)
    reviewer: Mapped[str | None] = mapped_column(String(200))  # "you", "Claude, by copy and paste", or a named person
    verdict: Mapped[str | None] = mapped_column(String(20))
    source_key: Mapped[str | None] = mapped_column(String(32))
    source_name: Mapped[str | None] = mapped_column(String(400))
    organisation: Mapped[str | None] = mapped_column(String(300))
    title: Mapped[str | None] = mapped_column(String(500))
    url: Mapped[str | None] = mapped_column(String(1000))
    published: Mapped[str | None] = mapped_column(String(40))
    accessed_on: Mapped[str | None] = mapped_column(String(10))  # YYYY-MM-DD
    section: Mapped[str | None] = mapped_column(String(300))
    excerpt: Mapped[str | None] = mapped_column(Text)  # words of the source
    explanation: Mapped[str | None] = mapped_column(Text)
    detail: Mapped[str | None] = mapped_column(Text)  # JSON: the inspection, the proposed text and so on
    correction_id: Mapped[int | None] = mapped_column(Integer)
    version_no: Mapped[int | None] = mapped_column(Integer)  # the saved version whose text this was, if it was saved
    text_hash: Mapped[str | None] = mapped_column(String(64))  # of the whole manuscript at that moment
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


QUOTE_DISPOSITIONS = ("ORIGINAL", "ATTRIBUTED", "PUBLIC_DOMAIN", "LICENSED", "PERMISSION", "NEEDS_REWRITE",
                      "NEEDS_REVIEW", "REOPENED")


class QuotationReview(Base):
    """The owner's decision on one quoted passage (schema v17). Append-only: the newest row per quote applies.

    The app classifies quotations (dialogue, terminology, block quotation...) but never decides that one is cleared:
    the owner records what it is. Recording a decision never dismisses an originality finding.
    """

    __tablename__ = "quotation_reviews"
    __table_args__ = (
        CheckConstraint("disposition IN ('ORIGINAL', 'ATTRIBUTED', 'PUBLIC_DOMAIN', 'LICENSED', 'PERMISSION', "
                        "'NEEDS_REWRITE', 'NEEDS_REVIEW', 'REOPENED')", name="disposition_known"),
        CheckConstraint("length(quote_key) = 32", name="quote_key_length"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False, index=True)
    quote_key: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    chapter_title: Mapped[str] = mapped_column(String(300), nullable=False)
    passage: Mapped[str] = mapped_column(Text, nullable=False)
    category: Mapped[str] = mapped_column(String(30), nullable=False)  # what the screen classified it as
    word_count: Mapped[int] = mapped_column(Integer, nullable=False)
    disposition: Mapped[str] = mapped_column(String(20), nullable=False)
    note: Mapped[str | None] = mapped_column(Text)
    reviewed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    reviewed_by: Mapped[str] = mapped_column(String(100), nullable=False)


CORRECTION_STATUSES = ("PROPOSED", "ACCEPTED", "REJECTED", "APPLIED")


class ManuscriptCorrection(Base):
    """One proposed change to a chapter, made from a finding (schema v17).

    The owner writes the replacement text; nothing is replaced automatically. Accepted corrections are applied as
    new chapter revisions and a new manuscript version, so the approved version and its content hash stay as
    they were. Triggers keep the original passage and its finding unchangeable, let a decided correction move
    only from ACCEPTED to APPLIED, and refuse deletes.
    """

    __tablename__ = "manuscript_corrections"
    __table_args__ = (
        CheckConstraint("status IN ('PROPOSED', 'ACCEPTED', 'REJECTED', 'APPLIED')", name="correction_status_known"),
        CheckConstraint("status = 'PROPOSED' OR decided_at IS NOT NULL", name="correction_decided_at"),
        CheckConstraint("status <> 'APPLIED' OR applied_version_id IS NOT NULL", name="correction_applied_version"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False, index=True)
    base_version_id: Mapped[int] = mapped_column(ForeignKey("manuscript_versions.id", ondelete="RESTRICT"),
                                                 nullable=False, index=True)
    chapter_id: Mapped[int] = mapped_column(ForeignKey("chapters.id", ondelete="RESTRICT"), nullable=False,
                                            index=True)
    finding_kind: Mapped[str] = mapped_column(String(30), nullable=False)  # CLAIM, CITATION, QUOTATION, ...
    finding_key: Mapped[str | None] = mapped_column(String(64))
    finding_summary: Mapped[str] = mapped_column(String(500), nullable=False)
    original_text: Mapped[str] = mapped_column(Text, nullable=False)
    proposed_text: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="PROPOSED", nullable=False)
    decision_note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    created_by: Mapped[str] = mapped_column(String(100), nullable=False)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decided_by: Mapped[str | None] = mapped_column(String(100))
    applied_revision_id: Mapped[int | None] = mapped_column(ForeignKey("chapter_revisions.id",
                                                                       ondelete="RESTRICT"))
    applied_version_id: Mapped[int | None] = mapped_column(ForeignKey("manuscript_versions.id",
                                                                      ondelete="RESTRICT"))


class Asset(Base):
    """A stored file. Files live under the data folder, named by their SHA-256 hash. Append-only."""

    __tablename__ = "assets"
    __table_args__ = (
        CheckConstraint("size_bytes > 0", name="size_positive"),
        CheckConstraint("length(sha256) = 64", name="sha256_length"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False, index=True)
    kind: Mapped[AssetKind] = mapped_column(_enum(AssetKind, "asset_kind"), nullable=False)
    filename: Mapped[str] = mapped_column(String(200), nullable=False)  # sanitised download name
    rel_path: Mapped[str] = mapped_column(String(400), nullable=False)  # relative to the data folder
    sha256: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    media_type: Mapped[str] = mapped_column(String(100), nullable=False)
    width_px: Mapped[int | None] = mapped_column(Integer)
    height_px: Mapped[int | None] = mapped_column(Integer)
    details_json: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    created_by: Mapped[str] = mapped_column(String(100), nullable=False)


class CoverDesign(Base):
    """One saved version of a project's cover design (text, template, colours, optional picture). Append-only."""

    __tablename__ = "cover_designs"
    __table_args__ = (UniqueConstraint("project_id", "design_no"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False, index=True)
    design_no: Mapped[int] = mapped_column(Integer, nullable=False)
    design_json: Mapped[str] = mapped_column(Text, nullable=False)
    background_asset_id: Mapped[int | None] = mapped_column(ForeignKey("assets.id", ondelete="RESTRICT"), index=True)
    image_rights_confirmed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    created_by: Mapped[str] = mapped_column(String(100), nullable=False)

    background_asset: Mapped[Asset | None] = relationship()


class ProductionBuild(Base):
    """One run of the Production Studio: the files made from one manuscript version and cover design. Append-only."""

    __tablename__ = "production_builds"
    __table_args__ = (CheckConstraint("page_count > 0", name="page_count_positive"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False, index=True)
    manuscript_version_id: Mapped[int] = mapped_column(
        ForeignKey("manuscript_versions.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    cover_design_id: Mapped[int] = mapped_column(ForeignKey("cover_designs.id", ondelete="RESTRICT"), nullable=False,
                                                 index=True)
    version_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    settings_json: Mapped[str] = mapped_column(Text, nullable=False)  # print options chosen by the owner
    spec_json: Mapped[str] = mapped_column(Text, nullable=False)  # copy of the KDP spec profile used
    trim_key: Mapped[str] = mapped_column(String(20), nullable=False)
    paper: Mapped[PaperType] = mapped_column(_enum(PaperType, "paper_type"), nullable=False)
    bleed: Mapped[bool] = mapped_column(Boolean, nullable=False)
    page_count: Mapped[int] = mapped_column(Integer, nullable=False)
    spine_width_in: Mapped[float] = mapped_column(Float, nullable=False)
    layout_json: Mapped[str] = mapped_column(Text, nullable=False)  # margins, numbered pages, chapter pages
    formatting_status: Mapped[CheckStatus] = mapped_column(_enum(CheckStatus, "build_formatting_status"),
                                                           nullable=False)
    formatting_json: Mapped[str] = mapped_column(Text, nullable=False)
    notes_json: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    created_by: Mapped[str] = mapped_column(String(100), nullable=False)

    manuscript_version: Mapped[ManuscriptVersion] = relationship()
    cover_design: Mapped[CoverDesign] = relationship()
    files: Mapped[list["ProductionBuildAsset"]] = relationship(back_populates="build", order_by="ProductionBuildAsset.id")


class ProductionBuildAsset(Base):
    """Which stored file a build wrote for each role. Append-only."""

    __tablename__ = "production_build_assets"
    __table_args__ = (UniqueConstraint("build_id", "role"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    build_id: Mapped[int] = mapped_column(ForeignKey("production_builds.id", ondelete="RESTRICT"), nullable=False,
                                          index=True)
    asset_id: Mapped[int] = mapped_column(ForeignKey("assets.id", ondelete="RESTRICT"), nullable=False, index=True)
    role: Mapped[AssetKind] = mapped_column(_enum(AssetKind, "build_asset_role"), nullable=False)

    build: Mapped[ProductionBuild] = relationship(back_populates="files")
    asset: Mapped[Asset] = relationship()


# --- Phase 6: KDP management ------------------------------------------------------------

class OwnerAccount(Base):
    """The single owner login. Only a salted scrypt hash of the password is stored."""

    __tablename__ = "owner_accounts"
    __table_args__ = (
        CheckConstraint("id = 1", name="single_owner"),
        CheckConstraint("failed_attempts >= 0", name="failed_attempts_non_negative"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    password_hash: Mapped[str] = mapped_column(String(300), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    password_changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    failed_attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class OwnerSession(Base):
    """A signed-in browser session. Only the SHA-256 of the session token is stored."""

    __tablename__ = "owner_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    token_sha256: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    reauth_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # last password re-entry
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # "Keep me signed in on this device": the token is also kept in a cookie on that device (schema v14).
    remembered: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text_clause("0"))
    device: Mapped[str | None] = mapped_column(String(100))  # e.g. "iPhone · Safari", from the browser's own label
    token_set_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # when the token last changed


class ListingVersion(Base):
    """One saved KDP listing (metadata, description, checklists) and its two files. Append-only.

    The description TXT and listing metadata JSON are written to the data
    folder and recorded here with their SHA-256 hashes.
    """

    __tablename__ = "listing_versions"
    __table_args__ = (UniqueConstraint("project_id", "listing_no"),
                      CheckConstraint("length(content_hash) = 64", name="content_hash_length"))

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False, index=True)
    listing_no: Mapped[int] = mapped_column(Integer, nullable=False)
    manuscript_version_id: Mapped[int] = mapped_column(
        ForeignKey("manuscript_versions.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    production_build_id: Mapped[int | None] = mapped_column(
        ForeignKey("production_builds.id", ondelete="RESTRICT"), index=True
    )
    cover_design_id: Mapped[int | None] = mapped_column(ForeignKey("cover_designs.id", ondelete="RESTRICT"),
                                                        index=True)
    declaration_id: Mapped[int | None] = mapped_column(
        ForeignKey("compliance_declarations.id", ondelete="RESTRICT"), index=True
    )
    data_json: Mapped[str] = mapped_column(Text, nullable=False)  # what the owner entered
    snapshot_json: Mapped[str] = mapped_column(Text, nullable=False)  # specs, prices and declaration copied in
    rules_json: Mapped[str] = mapped_column(Text, nullable=False)  # listing rules profile used
    checks_json: Mapped[str] = mapped_column(Text, nullable=False)
    overall_status: Mapped[str] = mapped_column(String(20), nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    description_rel_path: Mapped[str] = mapped_column(String(400), nullable=False)
    description_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    metadata_rel_path: Mapped[str] = mapped_column(String(400), nullable=False)
    metadata_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    created_by: Mapped[str] = mapped_column(String(100), nullable=False)

    manuscript_version: Mapped[ManuscriptVersion] = relationship()
    production_build: Mapped[ProductionBuild | None] = relationship()


class PublicationApproval(Base):
    """The owner's publication approval, tied to exact versions and file hashes.

    A trigger refuses DELETE and any UPDATE except the one that records the
    invalidation, so what was approved can never be rewritten.
    """

    __tablename__ = "publication_approvals"
    __table_args__ = (
        CheckConstraint("length(fingerprint) = 64", name="fingerprint_length"),
        CheckConstraint("invalidated_at IS NULL OR invalidation_reason IS NOT NULL", name="invalidation_has_reason"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False, index=True)
    manuscript_version_id: Mapped[int] = mapped_column(
        ForeignKey("manuscript_versions.id", ondelete="RESTRICT"), nullable=False
    )
    manuscript_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    cover_design_id: Mapped[int] = mapped_column(ForeignKey("cover_designs.id", ondelete="RESTRICT"), nullable=False)
    production_build_id: Mapped[int] = mapped_column(ForeignKey("production_builds.id", ondelete="RESTRICT"),
                                                     nullable=False)
    listing_version_id: Mapped[int] = mapped_column(ForeignKey("listing_versions.id", ondelete="RESTRICT"),
                                                    nullable=False)
    declaration_id: Mapped[int] = mapped_column(ForeignKey("compliance_declarations.id", ondelete="RESTRICT"),
                                                nullable=False)
    quality_report_id: Mapped[int] = mapped_column(ForeignKey("quality_reports.id", ondelete="RESTRICT"),
                                                   nullable=False)
    originality_report_id: Mapped[int] = mapped_column(ForeignKey("originality_reports.id", ondelete="RESTRICT"),
                                                       nullable=False)
    approved_items_json: Mapped[str] = mapped_column(Text, nullable=False)  # every id and file hash approved
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    approved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    approved_by: Mapped[str] = mapped_column(String(100), nullable=False)
    owner_session_id: Mapped[int] = mapped_column(ForeignKey("owner_sessions.id", ondelete="RESTRICT"),
                                                  nullable=False)
    note: Mapped[str | None] = mapped_column(Text)
    invalidated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    invalidation_reason: Mapped[str | None] = mapped_column(Text)


class PublicationEvent(Base):
    """One publication status change (who, when, why). Append-only: the status history."""

    __tablename__ = "publication_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False, index=True)
    from_status: Mapped[PublicationStatus] = mapped_column(_enum(PublicationStatus, "event_from_status"),
                                                           nullable=False)
    to_status: Mapped[PublicationStatus] = mapped_column(_enum(PublicationStatus, "event_to_status"), nullable=False)
    approval_id: Mapped[int | None] = mapped_column(ForeignKey("publication_approvals.id", ondelete="RESTRICT"))
    actor: Mapped[str] = mapped_column(String(100), nullable=False)
    note: Mapped[str | None] = mapped_column(Text)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class Publication(TimestampMixin, Base):
    """One format of a book on KDP as the owner reports it: ASIN, dates and notes. Nothing is fetched."""

    __tablename__ = "publications"
    __table_args__ = (
        UniqueConstraint("project_id", "book_format", name="uq_publications_project_format"),
        CheckConstraint("asin IS NULL OR length(asin) = 10", name="asin_length"),
        Index("uq_publications_asin", "asin", unique=True),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False, index=True)
    book_format: Mapped[PublicationFormat] = mapped_column(_enum(PublicationFormat, "publication_format"),
                                                           nullable=False)
    marketplace: Mapped[str] = mapped_column(String(50), default="amazon.com", nullable=False)
    asin: Mapped[str | None] = mapped_column(String(10))
    approval_id: Mapped[int | None] = mapped_column(ForeignKey("publication_approvals.id", ondelete="RESTRICT"))
    submitted_on: Mapped[date | None] = mapped_column(Date)
    published_on: Mapped[date | None] = mapped_column(Date)
    notes: Mapped[str | None] = mapped_column(Text)


# --- Phase 7: business analytics --------------------------------------------------------
# Money is held in micro-units of its own currency (1 unit = 1_000_000) and never converted.

class SalesImport(Base):
    """One imported KDP report file. Withdrawing it stops its lines counting; nothing is deleted."""

    __tablename__ = "sales_imports"
    __table_args__ = (
        CheckConstraint("length(file_sha256) = 64", name="file_sha256_length"),
        CheckConstraint("status = 'ACTIVE' OR withdrawn_reason IS NOT NULL", name="withdrawal_has_reason"),
        # The same file cannot be active twice.
        Index("uq_sales_imports_active_file", "file_sha256", unique=True, sqlite_where=text_clause("status = 'ACTIVE'")),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    filename: Mapped[str] = mapped_column(String(200), nullable=False)
    file_sha256: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    report_kind: Mapped[SalesReportKind] = mapped_column(_enum(SalesReportKind, "sales_report_kind"), nullable=False)
    period_start: Mapped[date | None] = mapped_column(Date)
    period_end: Mapped[date | None] = mapped_column(Date)
    rows_in_file: Mapped[int] = mapped_column(Integer, nullable=False)
    added_count: Mapped[int] = mapped_column(Integer, nullable=False)
    duplicate_count: Mapped[int] = mapped_column(Integer, nullable=False)
    replaced_count: Mapped[int] = mapped_column(Integer, nullable=False)
    kept_older_count: Mapped[int] = mapped_column(Integer, nullable=False)
    error_count: Mapped[int] = mapped_column(Integer, nullable=False)
    column_map_json: Mapped[str] = mapped_column(Text, nullable=False)
    warnings_json: Mapped[str] = mapped_column(Text, nullable=False)
    errors_json: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[SalesImportStatus] = mapped_column(_enum(SalesImportStatus, "sales_import_status"),
                                                      default=SalesImportStatus.ACTIVE, nullable=False)
    imported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    imported_by: Mapped[str] = mapped_column(String(100), nullable=False)
    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    withdrawn_reason: Mapped[str | None] = mapped_column(Text)

    records: Mapped[list[SalesRecord]] = relationship(back_populates="sales_import",
                                                      foreign_keys="SalesRecord.import_id")


class SalesRecord(Base):
    """One line of a KDP report. Append-only (triggers): nothing about a line can change.

    ``line_key`` identifies the line across files (report kind, period, book,
    marketplace, format, royalty and transaction type, occurrence);
    ``value_hash`` covers its figures. Unknown figures stay NULL.

    Several active imports can hold a line with the same key (the same report
    imported again inside a bigger file, or a corrected report). Only one of
    them counts: the one with the highest ``precedence``. A line from a newer
    report that the owner chose to use gets its import id; a line the owner
    chose not to use, or an exact duplicate, gets minus its import id, so the
    line already counted keeps counting. Withdrawing an import lets the next
    line in order count again, so nothing is ever counted twice or lost.
    """

    __tablename__ = "sales_records"
    __table_args__ = (
        CheckConstraint("length(line_key) = 64", name="line_key_length"),
        CheckConstraint("units_sold IS NULL OR units_sold >= 0", name="units_sold_non_negative"),
        CheckConstraint("units_refunded IS NULL OR units_refunded >= 0", name="units_refunded_non_negative"),
        CheckConstraint("free_units IS NULL OR free_units >= 0", name="free_units_non_negative"),
        CheckConstraint("kenp_pages IS NULL OR kenp_pages >= 0", name="kenp_pages_non_negative"),
        CheckConstraint("period_end >= period_start", name="period_order"),
        CheckConstraint("precedence <> 0", name="precedence_not_zero"),
        Index("ix_sales_records_line_key", "line_key"),
        Index("ix_sales_records_period", "period_start"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    import_id: Mapped[int] = mapped_column(ForeignKey("sales_imports.id", ondelete="RESTRICT"), nullable=False,
                                           index=True)
    source_row: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[SalesReportKind] = mapped_column(_enum(SalesReportKind, "sales_record_kind"), nullable=False)
    line_key: Mapped[str] = mapped_column(String(64), nullable=False)
    value_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    period_start: Mapped[date] = mapped_column(Date, nullable=False)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    granularity: Mapped[PeriodGranularity] = mapped_column(_enum(PeriodGranularity, "period_granularity"),
                                                           nullable=False)
    title: Mapped[str | None] = mapped_column(String(500))
    author: Mapped[str | None] = mapped_column(String(300))
    identifier: Mapped[str | None] = mapped_column(String(13), index=True)
    marketplace: Mapped[str | None] = mapped_column(String(50))
    book_format: Mapped[BookFormat | None] = mapped_column(_enum(BookFormat, "sales_book_format"))
    royalty_type: Mapped[str | None] = mapped_column(String(50))
    transaction_type: Mapped[str | None] = mapped_column(String(100))
    units_sold: Mapped[int | None] = mapped_column(Integer)
    units_refunded: Mapped[int | None] = mapped_column(Integer)
    net_units: Mapped[int | None] = mapped_column(Integer)
    units_ordered: Mapped[int | None] = mapped_column(Integer)
    free_units: Mapped[int | None] = mapped_column(Integer)
    kenp_pages: Mapped[int | None] = mapped_column(Integer)
    list_price_micros: Mapped[int | None] = mapped_column(Integer)
    offer_price_micros: Mapped[int | None] = mapped_column(Integer)
    delivery_cost_micros: Mapped[int | None] = mapped_column(Integer)
    manufacturing_cost_micros: Mapped[int | None] = mapped_column(Integer)
    royalty_micros: Mapped[int | None] = mapped_column(Integer)
    currency: Mapped[str | None] = mapped_column(String(3))
    precedence: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    sales_import: Mapped[SalesImport] = relationship(back_populates="records", foreign_keys=[import_id])


class SalesIdentifier(Base):
    """The owner's link from an ASIN or ISBN in KDP reports to one of their book projects."""

    __tablename__ = "sales_identifiers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    identifier: Mapped[str] = mapped_column(String(13), nullable=False, unique=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False,
                                            index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    created_by: Mapped[str] = mapped_column(String(100), nullable=False)


class KenpRate(TimestampMixin, Base):
    """KDP Select per-page rate for one month and marketplace, as the owner reads it from KDP."""

    __tablename__ = "kenp_rates"
    __table_args__ = (
        UniqueConstraint("month", "marketplace", name="uq_kenp_rates_month_marketplace"),
        CheckConstraint("rate_micros_per_page > 0", name="rate_positive"),
        CheckConstraint("CAST(strftime('%d', month) AS INTEGER) = 1", name="month_is_first_day"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    month: Mapped[date] = mapped_column(Date, nullable=False)
    marketplace: Mapped[str] = mapped_column(String(50), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    rate_micros_per_page: Mapped[int] = mapped_column(Integer, nullable=False)
    note: Mapped[str | None] = mapped_column(Text)


class RoyaltyPayment(Base):
    """Royalties KDP actually paid (finalized), kept apart from the estimates in the reports."""

    __tablename__ = "royalty_payments"
    __table_args__ = (
        CheckConstraint("CAST(strftime('%d', royalty_month) AS INTEGER) = 1", name="month_is_first_day"),
        CheckConstraint("length(fingerprint) = 64", name="fingerprint_length"),
        UniqueConstraint("fingerprint", name="uq_royalty_payments_fingerprint"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    royalty_month: Mapped[date] = mapped_column(Date, nullable=False, index=True)  # month the sales happened
    marketplace: Mapped[str] = mapped_column(String(50), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    amount_micros: Mapped[int] = mapped_column(Integer, nullable=False)
    paid_on: Mapped[date | None] = mapped_column(Date)
    reference: Mapped[str | None] = mapped_column(String(200))
    note: Mapped[str | None] = mapped_column(Text)
    source: Mapped[EntrySource] = mapped_column(_enum(EntrySource, "payment_source"), nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    created_by: Mapped[str] = mapped_column(String(100), nullable=False)


class Expense(TimestampMixin, Base):
    """A business expense, optionally for one book. Money in micro-units of its currency."""

    __tablename__ = "expenses"
    __table_args__ = (
        CheckConstraint("amount_micros > 0", name="amount_positive"),
        CheckConstraint("length(fingerprint) = 64", name="fingerprint_length"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    spent_on: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    amount_micros: Mapped[int] = mapped_column(Integer, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    category: Mapped[ExpenseCategory] = mapped_column(_enum(ExpenseCategory, "expense_category"), nullable=False)
    project_id: Mapped[str | None] = mapped_column(ForeignKey("projects.id", ondelete="RESTRICT"), index=True)
    description: Mapped[str] = mapped_column(String(500), nullable=False)
    vendor: Mapped[str | None] = mapped_column(String(200))
    source: Mapped[EntrySource] = mapped_column(_enum(EntrySource, "expense_source"), nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, index=True)

    project: Mapped[Project | None] = relationship()


# --- Coloring books (schema v8) -------------------------------------------------------


class ColoringBook(TimestampMixin, Base):
    """A pattern coloring book: its details, the chosen designs and the last build.

    Designs are drawn by the app's own pattern engine from (style, seed), so a
    page is stored as those two values and redrawn exactly the same way.
    Files live in ``<data_dir>/coloring/<id>/`` and are listed in ``build_json``
    with their SHA-256.
    """

    __tablename__ = "coloring_books"
    __table_args__ = (CheckConstraint("engine_version >= 1", name="engine_version_positive"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    subtitle: Mapped[str | None] = mapped_column(String(250))
    author: Mapped[str] = mapped_column(String(120), nullable=False)
    level: Mapped[str] = mapped_column(String(20), nullable=False)
    trim_key: Mapped[str] = mapped_column(String(20), nullable=False)
    paper: Mapped[PaperType] = mapped_column(_enum(PaperType, "coloring_paper"), nullable=False)
    styles_json: Mapped[str] = mapped_column(Text, nullable=False)
    pages_json: Mapped[str] = mapped_column(Text, nullable=False)
    engine_version: Mapped[int] = mapped_column(Integer, nullable=False)
    cover_style: Mapped[str] = mapped_column(String(30), nullable=False)
    cover_seed: Mapped[int] = mapped_column(Integer, nullable=False)
    cover_palette: Mapped[str] = mapped_column(String(30), nullable=False)
    back_text: Mapped[str | None] = mapped_column(Text)
    build_json: Mapped[str | None] = mapped_column(Text)
    built_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Added in schema v10: the same record now holds puzzle books and journals too ("coloring", "puzzle",
    # "journal"). ``options_json`` keeps the few settings one kind needs (word search themes, own words).
    kind: Mapped[str] = mapped_column(String(20), nullable=False, default="coloring", server_default="coloring")
    options_json: Mapped[str | None] = mapped_column(Text)


# --- Coloring books on KDP (schema v9) ---------------------------------------------------

class ColoringListing(Base):
    """One saved KDP listing for a coloring book and its two files (description TXT, metadata JSON).

    Rows are never changed. They are removed only together with their book,
    and only while that book has never been approved.
    """

    __tablename__ = "coloring_listings"
    __table_args__ = (UniqueConstraint("book_id", "listing_no"),
                      CheckConstraint("length(content_hash) = 64", name="coloring_listing_hash_length"))

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    book_id: Mapped[str] = mapped_column(ForeignKey("coloring_books.id", ondelete="RESTRICT"), nullable=False,
                                         index=True)
    listing_no: Mapped[int] = mapped_column(Integer, nullable=False)
    book_state_hash: Mapped[str] = mapped_column(String(64), nullable=False)  # details and files it was made for
    data_json: Mapped[str] = mapped_column(Text, nullable=False)
    snapshot_json: Mapped[str] = mapped_column(Text, nullable=False)
    rules_json: Mapped[str] = mapped_column(Text, nullable=False)
    checks_json: Mapped[str] = mapped_column(Text, nullable=False)
    overall_status: Mapped[str] = mapped_column(String(20), nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    description_rel_path: Mapped[str] = mapped_column(String(400), nullable=False)
    description_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    metadata_rel_path: Mapped[str] = mapped_column(String(400), nullable=False)
    metadata_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    created_by: Mapped[str] = mapped_column(String(100), nullable=False)


class ColoringApproval(Base):
    """The owner's publication approval of a coloring book, tied to its listing and file hashes.

    Like publication approvals: never deleted, and only the invalidation can be recorded later.
    """

    __tablename__ = "coloring_approvals"
    __table_args__ = (
        CheckConstraint("length(fingerprint) = 64", name="coloring_fingerprint_length"),
        CheckConstraint("invalidated_at IS NULL OR invalidation_reason IS NOT NULL",
                        name="coloring_invalidation_has_reason"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    book_id: Mapped[str] = mapped_column(ForeignKey("coloring_books.id", ondelete="RESTRICT"), nullable=False,
                                         index=True)
    listing_id: Mapped[int] = mapped_column(ForeignKey("coloring_listings.id", ondelete="RESTRICT"), nullable=False)
    approved_items_json: Mapped[str] = mapped_column(Text, nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    approved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    approved_by: Mapped[str] = mapped_column(String(100), nullable=False)
    owner_session_id: Mapped[int] = mapped_column(ForeignKey("owner_sessions.id", ondelete="RESTRICT"),
                                                  nullable=False)
    note: Mapped[str | None] = mapped_column(Text)
    invalidated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    invalidation_reason: Mapped[str | None] = mapped_column(Text)


class ColoringPublication(TimestampMixin, Base):
    """Where a coloring book stands on KDP, as the owner reports it: status, ASIN and dates."""

    __tablename__ = "coloring_publications"
    __table_args__ = (CheckConstraint("asin IS NULL OR length(asin) = 10", name="coloring_asin_length"),
                      Index("uq_coloring_publications_asin", "asin", unique=True))

    book_id: Mapped[str] = mapped_column(ForeignKey("coloring_books.id", ondelete="RESTRICT"), primary_key=True)
    status: Mapped[PublicationStatus] = mapped_column(_enum(PublicationStatus, "coloring_publication_status"),
                                                      default=PublicationStatus.DRAFT, nullable=False)
    marketplace: Mapped[str] = mapped_column(String(50), default="amazon.com", nullable=False)
    asin: Mapped[str | None] = mapped_column(String(10))
    submitted_on: Mapped[date | None] = mapped_column(Date)
    published_on: Mapped[date | None] = mapped_column(Date)
    notes: Mapped[str | None] = mapped_column(Text)


class ColoringEvent(Base):
    """One publishing status change of a coloring book. Append-only."""

    __tablename__ = "coloring_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    book_id: Mapped[str] = mapped_column(ForeignKey("coloring_books.id", ondelete="RESTRICT"), nullable=False,
                                         index=True)
    from_status: Mapped[PublicationStatus] = mapped_column(_enum(PublicationStatus, "coloring_event_from"),
                                                           nullable=False)
    to_status: Mapped[PublicationStatus] = mapped_column(_enum(PublicationStatus, "coloring_event_to"),
                                                         nullable=False)
    approval_id: Mapped[int | None] = mapped_column(ForeignKey("coloring_approvals.id", ondelete="RESTRICT"))
    actor: Mapped[str] = mapped_column(String(100), nullable=False)
    note: Mapped[str | None] = mapped_column(Text)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


# --- Sales links for coloring, puzzle and journal books (schema v10) -------------------------

class MakerIdentifier(Base):
    """The owner's link from an ASIN or ISBN in KDP reports to one of their coloring, puzzle or journal books."""

    __tablename__ = "maker_identifiers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    identifier: Mapped[str] = mapped_column(String(13), nullable=False, unique=True)
    book_id: Mapped[str] = mapped_column(ForeignKey("coloring_books.id", ondelete="RESTRICT"), nullable=False,
                                         index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    created_by: Mapped[str] = mapped_column(String(100), nullable=False)


# Immutability triggers. Attached to the tables so they are created both for a
# fresh database (create_all) and by the v3 migration (Table.create).
IMMUTABILITY_TRIGGERS: dict[str, tuple[str, ...]] = {
    "sales_records": (
        "CREATE TRIGGER trg_sales_records_no_delete BEFORE DELETE ON sales_records "
        "BEGIN SELECT RAISE(ABORT, 'sales lines cannot be deleted; withdraw their import instead'); END",
        "CREATE TRIGGER trg_sales_records_no_update BEFORE UPDATE ON sales_records "
        "BEGIN SELECT RAISE(ABORT, 'sales lines are append-only'); END",
    ),
    "sales_imports": (
        "CREATE TRIGGER trg_sales_imports_no_delete BEFORE DELETE ON sales_imports "
        "BEGIN SELECT RAISE(ABORT, 'imports cannot be deleted; withdraw them instead'); END",
        "CREATE TRIGGER trg_sales_imports_withdrawn BEFORE UPDATE ON sales_imports "
        "WHEN OLD.status = 'WITHDRAWN' "
        "BEGIN SELECT RAISE(ABORT, 'a withdrawn import cannot be changed'); END",
        "CREATE TRIGGER trg_sales_imports_frozen BEFORE UPDATE ON sales_imports "
        "WHEN NEW.file_sha256 IS NOT OLD.file_sha256 OR NEW.report_kind IS NOT OLD.report_kind "
        "OR NEW.imported_at IS NOT OLD.imported_at OR NEW.added_count IS NOT OLD.added_count "
        "OR NEW.filename IS NOT OLD.filename OR NEW.status NOT IN ('ACTIVE', 'WITHDRAWN') "
        "BEGIN SELECT RAISE(ABORT, 'only the withdrawal of an import can be recorded'); END",
    ),
    "listing_versions": (
        "CREATE TRIGGER trg_listing_versions_no_update BEFORE UPDATE ON listing_versions "
        "BEGIN SELECT RAISE(ABORT, 'listing versions are append-only'); END",
        "CREATE TRIGGER trg_listing_versions_no_delete BEFORE DELETE ON listing_versions "
        "BEGIN SELECT RAISE(ABORT, 'listing versions are append-only'); END",
    ),
    "publication_events": (
        "CREATE TRIGGER trg_publication_events_no_update BEFORE UPDATE ON publication_events "
        "BEGIN SELECT RAISE(ABORT, 'publication events are append-only'); END",
        "CREATE TRIGGER trg_publication_events_no_delete BEFORE DELETE ON publication_events "
        "BEGIN SELECT RAISE(ABORT, 'publication events are append-only'); END",
    ),
    "publication_approvals": (
        "CREATE TRIGGER trg_publication_approvals_no_delete BEFORE DELETE ON publication_approvals "
        "BEGIN SELECT RAISE(ABORT, 'publication approvals cannot be deleted'); END",
        "CREATE TRIGGER trg_publication_approvals_invalidated BEFORE UPDATE ON publication_approvals "
        "WHEN OLD.invalidated_at IS NOT NULL "
        "BEGIN SELECT RAISE(ABORT, 'an invalidated approval cannot be changed'); END",
        "CREATE TRIGGER trg_publication_approvals_frozen BEFORE UPDATE ON publication_approvals "
        "WHEN NEW.project_id IS NOT OLD.project_id OR NEW.manuscript_version_id IS NOT OLD.manuscript_version_id "
        "OR NEW.manuscript_hash IS NOT OLD.manuscript_hash OR NEW.cover_design_id IS NOT OLD.cover_design_id "
        "OR NEW.production_build_id IS NOT OLD.production_build_id "
        "OR NEW.listing_version_id IS NOT OLD.listing_version_id OR NEW.declaration_id IS NOT OLD.declaration_id "
        "OR NEW.quality_report_id IS NOT OLD.quality_report_id "
        "OR NEW.originality_report_id IS NOT OLD.originality_report_id "
        "OR NEW.approved_items_json IS NOT OLD.approved_items_json OR NEW.fingerprint IS NOT OLD.fingerprint "
        "OR NEW.approved_at IS NOT OLD.approved_at OR NEW.approved_by IS NOT OLD.approved_by "
        "OR NEW.owner_session_id IS NOT OLD.owner_session_id OR NEW.note IS NOT OLD.note "
        "BEGIN SELECT RAISE(ABORT, 'what was approved cannot be changed'); END",
    ),
    "coloring_listings": (
        "CREATE TRIGGER trg_coloring_listings_no_update BEFORE UPDATE ON coloring_listings "
        "BEGIN SELECT RAISE(ABORT, 'coloring listings are append-only'); END",
    ),
    "coloring_events": (
        "CREATE TRIGGER trg_coloring_events_no_update BEFORE UPDATE ON coloring_events "
        "BEGIN SELECT RAISE(ABORT, 'coloring publishing events are append-only'); END",
        "CREATE TRIGGER trg_coloring_events_no_delete BEFORE DELETE ON coloring_events "
        "BEGIN SELECT RAISE(ABORT, 'coloring publishing events are append-only'); END",
    ),
    "coloring_approvals": (
        "CREATE TRIGGER trg_coloring_approvals_no_delete BEFORE DELETE ON coloring_approvals "
        "BEGIN SELECT RAISE(ABORT, 'coloring book approvals cannot be deleted'); END",
        "CREATE TRIGGER trg_coloring_approvals_invalidated BEFORE UPDATE ON coloring_approvals "
        "WHEN OLD.invalidated_at IS NOT NULL "
        "BEGIN SELECT RAISE(ABORT, 'an invalidated approval cannot be changed'); END",
        "CREATE TRIGGER trg_coloring_approvals_frozen BEFORE UPDATE ON coloring_approvals "
        "WHEN NEW.book_id IS NOT OLD.book_id OR NEW.listing_id IS NOT OLD.listing_id "
        "OR NEW.approved_items_json IS NOT OLD.approved_items_json OR NEW.fingerprint IS NOT OLD.fingerprint "
        "OR NEW.approved_at IS NOT OLD.approved_at OR NEW.approved_by IS NOT OLD.approved_by "
        "OR NEW.owner_session_id IS NOT OLD.owner_session_id OR NEW.note IS NOT OLD.note "
        "BEGIN SELECT RAISE(ABORT, 'what was approved cannot be changed'); END",
    ),
    "assets": (
        "CREATE TRIGGER trg_assets_no_update BEFORE UPDATE ON assets "
        "BEGIN SELECT RAISE(ABORT, 'stored files are append-only'); END",
        "CREATE TRIGGER trg_assets_no_delete BEFORE DELETE ON assets "
        "BEGIN SELECT RAISE(ABORT, 'stored files are append-only'); END",
    ),
    "cover_designs": (
        "CREATE TRIGGER trg_cover_designs_no_update BEFORE UPDATE ON cover_designs "
        "BEGIN SELECT RAISE(ABORT, 'cover designs are append-only'); END",
        "CREATE TRIGGER trg_cover_designs_no_delete BEFORE DELETE ON cover_designs "
        "BEGIN SELECT RAISE(ABORT, 'cover designs are append-only'); END",
    ),
    "production_builds": (
        "CREATE TRIGGER trg_production_builds_no_update BEFORE UPDATE ON production_builds "
        "BEGIN SELECT RAISE(ABORT, 'production builds are append-only'); END",
        "CREATE TRIGGER trg_production_builds_no_delete BEFORE DELETE ON production_builds "
        "BEGIN SELECT RAISE(ABORT, 'production builds are append-only'); END",
    ),
    "production_build_assets": (
        "CREATE TRIGGER trg_production_build_assets_no_update BEFORE UPDATE ON production_build_assets "
        "BEGIN SELECT RAISE(ABORT, 'production build files are append-only'); END",
        "CREATE TRIGGER trg_production_build_assets_no_delete BEFORE DELETE ON production_build_assets "
        "BEGIN SELECT RAISE(ABORT, 'production build files are append-only'); END",
    ),
    "chapter_revisions": (
        "CREATE TRIGGER trg_chapter_revisions_no_update BEFORE UPDATE ON chapter_revisions "
        "BEGIN SELECT RAISE(ABORT, 'chapter revisions are immutable'); END",
        "CREATE TRIGGER trg_chapter_revisions_no_delete BEFORE DELETE ON chapter_revisions "
        "BEGIN SELECT RAISE(ABORT, 'chapter revisions are immutable'); END",
    ),
    "compliance_declarations": (
        "CREATE TRIGGER trg_compliance_declarations_no_update BEFORE UPDATE ON compliance_declarations "
        "BEGIN SELECT RAISE(ABORT, 'compliance declarations are append-only'); END",
        "CREATE TRIGGER trg_compliance_declarations_no_delete BEFORE DELETE ON compliance_declarations "
        "BEGIN SELECT RAISE(ABORT, 'compliance declarations are append-only'); END",
    ),
    "manuscript_versions": (
        "CREATE TRIGGER trg_manuscript_versions_locked BEFORE UPDATE ON manuscript_versions "
        "WHEN OLD.locked_at IS NOT NULL "
        "BEGIN SELECT RAISE(ABORT, 'an approved manuscript version cannot be changed'); END",
        "CREATE TRIGGER trg_manuscript_versions_content BEFORE UPDATE ON manuscript_versions "
        "WHEN NEW.chapters_json IS NOT OLD.chapters_json OR NEW.content_hash IS NOT OLD.content_hash "
        "OR NEW.title IS NOT OLD.title OR NEW.subtitle IS NOT OLD.subtitle OR NEW.version_no IS NOT OLD.version_no "
        "BEGIN SELECT RAISE(ABORT, 'manuscript version content is immutable'); END",
        "CREATE TRIGGER trg_manuscript_versions_no_delete BEFORE DELETE ON manuscript_versions "
        "BEGIN SELECT RAISE(ABORT, 'manuscript versions cannot be deleted'); END",
    ),
}

# Claim verdicts (schema v16). IF NOT EXISTS: the v15 migration creates the table (which fires these too) and v16
# then adds them to databases whose table was made before the triggers existed.
CLAIM_REVIEW_TRIGGERS: tuple[str, ...] = (
    "CREATE TRIGGER IF NOT EXISTS trg_claim_reviews_no_update BEFORE UPDATE ON claim_reviews "
    "BEGIN SELECT RAISE(ABORT, 'claim verdicts are append-only; record a new verdict instead'); END",
    "CREATE TRIGGER IF NOT EXISTS trg_claim_reviews_no_delete BEFORE DELETE ON claim_reviews "
    "BEGIN SELECT RAISE(ABORT, 'claim verdicts cannot be deleted; reopen the claim instead'); END",
)
IMMUTABILITY_TRIGGERS["claim_reviews"] = CLAIM_REVIEW_TRIGGERS

# Schema v17: evidence, quotation decisions and corrections.
IMMUTABILITY_TRIGGERS["claim_evidence"] = (
    "CREATE TRIGGER IF NOT EXISTS trg_claim_evidence_no_update BEFORE UPDATE ON claim_evidence "
    "BEGIN SELECT RAISE(ABORT, 'claim evidence is append-only; record a new entry instead'); END",
    "CREATE TRIGGER IF NOT EXISTS trg_claim_evidence_no_delete BEFORE DELETE ON claim_evidence "
    "BEGIN SELECT RAISE(ABORT, 'claim evidence cannot be deleted; withdraw it instead'); END",
)
IMMUTABILITY_TRIGGERS["quotation_reviews"] = (
    "CREATE TRIGGER IF NOT EXISTS trg_quotation_reviews_no_update BEFORE UPDATE ON quotation_reviews "
    "BEGIN SELECT RAISE(ABORT, 'quotation decisions are append-only; record a new decision instead'); END",
    "CREATE TRIGGER IF NOT EXISTS trg_quotation_reviews_no_delete BEFORE DELETE ON quotation_reviews "
    "BEGIN SELECT RAISE(ABORT, 'quotation decisions cannot be deleted; reopen the quotation instead'); END",
)
IMMUTABILITY_TRIGGERS["evidence_sources"] = (
    "CREATE TRIGGER IF NOT EXISTS trg_evidence_sources_no_delete BEFORE DELETE ON evidence_sources "
    "BEGIN SELECT RAISE(ABORT, 'library sources cannot be deleted; retire them instead'); END",
)
IMMUTABILITY_TRIGGERS["manual_claims"] = (
    "CREATE TRIGGER IF NOT EXISTS trg_manual_claims_no_update BEFORE UPDATE ON manual_claims "
    "BEGIN SELECT RAISE(ABORT, 'manual claims are append-only; withdraw the claim instead'); END",
    "CREATE TRIGGER IF NOT EXISTS trg_manual_claims_no_delete BEFORE DELETE ON manual_claims "
    "BEGIN SELECT RAISE(ABORT, 'manual claims cannot be deleted; withdraw the claim instead'); END",
)
IMMUTABILITY_TRIGGERS["source_checks"] = (
    "CREATE TRIGGER IF NOT EXISTS trg_source_checks_no_update BEFORE UPDATE ON source_checks "
    "BEGIN SELECT RAISE(ABORT, 'source checks are append-only'); END",
    "CREATE TRIGGER IF NOT EXISTS trg_source_checks_no_delete BEFORE DELETE ON source_checks "
    "BEGIN SELECT RAISE(ABORT, 'source checks cannot be deleted'); END",
)
IMMUTABILITY_TRIGGERS["manuscript_corrections"] = (
    "CREATE TRIGGER IF NOT EXISTS trg_corrections_no_delete BEFORE DELETE ON manuscript_corrections "
    "BEGIN SELECT RAISE(ABORT, 'corrections cannot be deleted; reject them instead'); END",
    "CREATE TRIGGER IF NOT EXISTS trg_corrections_fixed BEFORE UPDATE ON manuscript_corrections "
    "WHEN NEW.original_text IS NOT OLD.original_text OR NEW.base_version_id IS NOT OLD.base_version_id "
    "OR NEW.chapter_id IS NOT OLD.chapter_id OR NEW.project_id IS NOT OLD.project_id "
    "OR NEW.finding_kind IS NOT OLD.finding_kind OR NEW.finding_key IS NOT OLD.finding_key "
    "OR NEW.created_at IS NOT OLD.created_at "
    "BEGIN SELECT RAISE(ABORT, 'the original passage of a correction cannot be changed'); END",
    "CREATE TRIGGER IF NOT EXISTS trg_corrections_decided BEFORE UPDATE ON manuscript_corrections "
    "WHEN OLD.status IN ('REJECTED', 'APPLIED') "
    "OR (OLD.status = 'ACCEPTED' AND (NEW.status <> 'APPLIED' OR NEW.proposed_text IS NOT OLD.proposed_text)) "
    "BEGIN SELECT RAISE(ABORT, 'a decided correction cannot be changed'); END",
)

# Schema v20: one record for each factual statement, and what happened to it.
IMMUTABILITY_TRIGGERS["claim_records"] = (
    "CREATE TRIGGER IF NOT EXISTS trg_claim_records_no_delete BEFORE DELETE ON claim_records "
    "BEGIN SELECT RAISE(ABORT, 'claim records cannot be deleted'); END",
    "CREATE TRIGGER IF NOT EXISTS trg_claim_records_fixed BEFORE UPDATE ON claim_records "
    "WHEN NEW.project_id IS NOT OLD.project_id OR NEW.number IS NOT OLD.number OR NEW.claim_key IS NOT OLD.claim_key "
    "OR NEW.claim_text IS NOT OLD.claim_text OR NEW.origin IS NOT OLD.origin OR NEW.created_at IS NOT OLD.created_at "
    "BEGIN SELECT RAISE(ABORT, 'the statement of a claim record cannot be changed'); END",
)
IMMUTABILITY_TRIGGERS["claim_events"] = (
    "CREATE TRIGGER IF NOT EXISTS trg_claim_events_no_update BEFORE UPDATE ON claim_events "
    "BEGIN SELECT RAISE(ABORT, 'claim events are append-only'); END",
    "CREATE TRIGGER IF NOT EXISTS trg_claim_events_no_delete BEFORE DELETE ON claim_events "
    "BEGIN SELECT RAISE(ABORT, 'claim events cannot be deleted'); END",
)

for _table_name, _statements in IMMUTABILITY_TRIGGERS.items():
    _table = Base.metadata.tables[_table_name]
    for _sql in _statements:
        event.listen(_table, "after_create", DDL(_sql).execute_if(dialect="sqlite"))
