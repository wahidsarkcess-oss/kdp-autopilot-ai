"""Shared enumerations.

Vocabulary shared across phases. Rules about which status may follow
which (and the owner-approval workflow) are built in Phase 6.
"""

from __future__ import annotations

from enum import Enum


class PublicationStatus(str, Enum):
    DRAFT = "DRAFT"
    RESEARCH_APPROVED = "RESEARCH_APPROVED"
    CONTENT_IN_PROGRESS = "CONTENT_IN_PROGRESS"
    CONTENT_COMPLETE = "CONTENT_COMPLETE"
    QUALITY_REVIEW = "QUALITY_REVIEW"
    QUALITY_FAILED = "QUALITY_FAILED"
    READY_FOR_APPROVAL = "READY_FOR_APPROVAL"
    OWNER_APPROVED = "OWNER_APPROVED"
    SUBMISSION_IN_PROGRESS = "SUBMISSION_IN_PROGRESS"
    SUBMITTED = "SUBMITTED"
    PUBLISHED = "PUBLISHED"
    REJECTED = "REJECTED"
    ON_HOLD = "ON_HOLD"


class CheckStatus(str, Enum):
    """Result of any check. A missing check is NOT_EVALUABLE, never PASS."""

    PASS = "PASS"
    WARNING = "WARNING"
    FAIL = "FAIL"
    NOT_EVALUABLE = "NOT_EVALUABLE"


class BookType(str, Enum):
    NONFICTION_GUIDE = "NONFICTION_GUIDE"
    EDUCATIONAL = "EDUCATIONAL"
    WORKBOOK = "WORKBOOK"
    CHILDRENS_STORY = "CHILDRENS_STORY"
    ACTIVITY_BOOK = "ACTIVITY_BOOK"
    JOURNAL_PLANNER = "JOURNAL_PLANNER"


class SourceType(str, Enum):
    """How a piece of research evidence was obtained."""

    USER_PROVIDED_URL = "USER_PROVIDED_URL"
    MANUAL_ENTRY = "MANUAL_ENTRY"
    CSV_IMPORT = "CSV_IMPORT"
    PUBLIC_SOURCE = "PUBLIC_SOURCE"
    AUTHORIZED_PROVIDER = "AUTHORIZED_PROVIDER"


class BookFormat(str, Enum):
    KINDLE = "KINDLE"
    PAPERBACK = "PAPERBACK"
    HARDCOVER = "HARDCOVER"
    AUDIOBOOK = "AUDIOBOOK"
    OTHER = "OTHER"


class ScoreFactor(str, Enum):
    """The seven opportunity-scoring factors from the spec."""

    READER_DEMAND = "READER_DEMAND"
    COMPETITION = "COMPETITION"
    CONTENT_GAPS = "CONTENT_GAPS"
    PRICING = "PRICING"
    EVIDENCE_QUALITY = "EVIDENCE_QUALITY"
    PRODUCTION_FEASIBILITY = "PRODUCTION_FEASIBILITY"
    LONG_TERM_RELEVANCE = "LONG_TERM_RELEVANCE"


SCORE_FACTOR_LABELS: dict[ScoreFactor, str] = {
    ScoreFactor.READER_DEMAND: "Estimated reader demand",
    ScoreFactor.COMPETITION: "Competition opportunity",
    ScoreFactor.CONTENT_GAPS: "Reader problems and content gaps",
    ScoreFactor.PRICING: "Pricing potential",
    ScoreFactor.EVIDENCE_QUALITY: "Evidence quality",
    ScoreFactor.PRODUCTION_FEASIBILITY: "Production feasibility",
    ScoreFactor.LONG_TERM_RELEVANCE: "Long-term relevance",
}


class ScoreStatus(str, Enum):
    SCORED = "SCORED"
    INSUFFICIENT_DATA = "INSUFFICIENT_DATA"


class Confidence(str, Enum):
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"


class Recommendation(str, Enum):
    PURSUE = "PURSUE"
    INVESTIGATE_FURTHER = "INVESTIGATE_FURTHER"
    NOT_RECOMMENDED = "NOT_RECOMMENDED"
    GATHER_MORE_DATA = "GATHER_MORE_DATA"


class Freshness(str, Enum):
    FRESH = "FRESH"  # newest evidence 30 days old or less
    AGING = "AGING"  # 31-90 days
    STALE = "STALE"  # older than 90 days
    UNKNOWN = "UNKNOWN"  # no dated evidence


BOOK_TYPE_LABELS: dict[BookType, str] = {
    BookType.NONFICTION_GUIDE: "Non-fiction guide",
    BookType.EDUCATIONAL: "Educational book",
    BookType.WORKBOOK: "Workbook",
    BookType.CHILDRENS_STORY: "Children's original story",
    BookType.ACTIVITY_BOOK: "Activity book",
    BookType.JOURNAL_PLANNER: "Journal or planner",
}


class GenerationStage(str, Enum):
    """Book Factory stages that produce AI output (spec section 7, stages 2-8)."""

    CONCEPTS = "CONCEPTS"
    TITLES = "TITLES"
    READER_PROFILE = "READER_PROFILE"
    OUTLINE = "OUTLINE"
    CHAPTER_BRIEFS = "CHAPTER_BRIEFS"
    CHAPTER = "CHAPTER"


STAGE_LABELS: dict[GenerationStage, str] = {
    GenerationStage.CONCEPTS: "Five original concepts",
    GenerationStage.TITLES: "Title and subtitle candidates",
    GenerationStage.READER_PROFILE: "Target reader and learning outcomes",
    GenerationStage.OUTLINE: "Table of contents",
    GenerationStage.CHAPTER_BRIEFS: "Chapter-by-chapter writing brief",
    GenerationStage.CHAPTER: "Chapter text",
}


class GenerationStatus(str, Enum):
    AWAITING_RESPONSE = "AWAITING_RESPONSE"  # manual prompt waiting for a pasted answer
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class RevisionSource(str, Enum):
    """Where a chapter revision's text came from."""

    MANUAL_CLAUDE = "MANUAL_CLAUDE"
    OLLAMA = "OLLAMA"
    OWNER_EDIT = "OWNER_EDIT"
