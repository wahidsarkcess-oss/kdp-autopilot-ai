"""Shared enumerations.

Only the vocabulary is defined in Phase 1. Rules about which status may follow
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
