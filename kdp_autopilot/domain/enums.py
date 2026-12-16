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


class BsrStore(str, Enum):
    """Which Amazon store a Best Sellers Rank belongs to. Ranks in different stores are different scales."""

    BOOKS = "BOOKS"  # "#12,345 in Books" (print books)
    KINDLE_STORE = "KINDLE_STORE"  # "#12,345 in Kindle Store" (Paid or Free)
    AUDIBLE = "AUDIBLE"  # "#12,345 in Audible Books & Originals"


BSR_STORE_LABELS: dict[BsrStore, str] = {
    BsrStore.BOOKS: "Books",
    BsrStore.KINDLE_STORE: "Kindle Store",
    BsrStore.AUDIBLE: "Audible",
}


class Relevance(str, Enum):
    """How close a competitor is to the owner's planned book."""

    DIRECT = "DIRECT"  # same kind of book on the same subject
    RELATED = "RELATED"  # same kind of book, other subject (or other audience)
    INDIRECT = "INDIRECT"  # same subject, other kind of book
    UNRELATED = "UNRELATED"  # neither; kept and shown, but not counted as competition


RELEVANCE_LABELS: dict[Relevance, str] = {
    Relevance.DIRECT: "Direct",
    Relevance.RELATED: "Related",
    Relevance.INDIRECT: "Indirect",
    Relevance.UNRELATED: "Unrelated",
}


class RelevanceSource(str, Enum):
    AUTO = "AUTO"  # set by the app's word rules; worked out again when the niche description changes
    OWNER = "OWNER"  # set by the owner; never overwritten by the app


def default_bsr_store(book_format: "BookFormat | None") -> "BsrStore | None":
    """The store a book's overall rank is usually shown in, judged from its format (None when unknown)."""
    if book_format is None:
        return None
    if book_format == BookFormat.KINDLE:
        return BsrStore.KINDLE_STORE
    if book_format == BookFormat.AUDIOBOOK:
        return BsrStore.AUDIBLE
    return BsrStore.BOOKS


def parse_bsr_store(value: object) -> "BsrStore | None":
    """Read a store name typed or imported by the owner (Books, Kindle Store, Audible). Blank is None."""
    if value is None:
        return None
    if isinstance(value, BsrStore):
        return value
    text = str(value).strip().lower().replace("_", " ")
    if not text or text == "nan":
        return None
    if text in ("books", "book", "print", "paperback", "hardcover"):
        return BsrStore.BOOKS
    if text.startswith("kindle") or text in ("ebook", "e-book"):
        return BsrStore.KINDLE_STORE
    if text.startswith("audible") or text.startswith("audio"):
        return BsrStore.AUDIBLE
    raise ValueError("BSR store must be Books, Kindle Store or Audible")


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


# --- Phase 4: originality and quality -------------------------------------------------

class FindingSeverity(str, Enum):
    """How serious an originality finding is. SERIOUS findings block publishing approval."""

    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    SERIOUS = "SERIOUS"


class FindingResolution(str, Enum):
    OPEN = "OPEN"
    DISMISSED = "DISMISSED"  # owner reviewed it and recorded why it is not a problem


class OriginalityCheck(str, Enum):
    """The originality checks from spec section 8."""

    INTERNAL_SIMILARITY = "INTERNAL_SIMILARITY"
    CHAPTER_REPETITION = "CHAPTER_REPETITION"
    PHRASE_MATCHING = "PHRASE_MATCHING"
    TITLE_MATCHING = "TITLE_MATCHING"
    CITATIONS = "CITATIONS"
    QUOTATIONS = "QUOTATIONS"
    TRADEMARK_RISK = "TRADEMARK_RISK"
    COPYRIGHT_RISK = "COPYRIGHT_RISK"
    CHARACTER_BRAND_SCREEN = "CHARACTER_BRAND_SCREEN"
    EMBEDDING_SIMILARITY = "EMBEDDING_SIMILARITY"


ORIGINALITY_CHECK_LABELS: dict[OriginalityCheck, str] = {
    OriginalityCheck.INTERNAL_SIMILARITY: "Similarity to other documents (TF-IDF)",
    OriginalityCheck.CHAPTER_REPETITION: "Chapter-to-chapter repetition",
    OriginalityCheck.PHRASE_MATCHING: "Phrase matching against comparison material",
    OriginalityCheck.TITLE_MATCHING: "Fuzzy title matching",
    OriginalityCheck.CITATIONS: "Citation verification",
    OriginalityCheck.QUOTATIONS: "Quotation checks",
    OriginalityCheck.TRADEMARK_RISK: "Trademark-risk flags",
    OriginalityCheck.COPYRIGHT_RISK: "Copyright-risk review",
    OriginalityCheck.CHARACTER_BRAND_SCREEN: "Character and brand-reference screening",
    OriginalityCheck.EMBEDDING_SIMILARITY: "Local embedding comparison (optional)",
}


class QualityCategory(str, Enum):
    CONTENT = "CONTENT"
    FORMATTING = "FORMATTING"
    COMPLIANCE = "COMPLIANCE"


class ComparisonRights(str, Enum):
    """Why the owner may lawfully keep a comparison text in the library."""

    OWN_WORK = "OWN_WORK"  # the owner's own earlier writing
    PUBLIC_DOMAIN = "PUBLIC_DOMAIN"
    LICENSED = "LICENSED"  # the owner holds a licence to use it
    SHORT_EXCERPT = "SHORT_EXCERPT"  # a short excerpt kept only for comparison


COMPARISON_RIGHTS_LABELS: dict[ComparisonRights, str] = {
    ComparisonRights.OWN_WORK: "My own earlier writing",
    ComparisonRights.PUBLIC_DOMAIN: "Public domain",
    ComparisonRights.LICENSED: "Licensed to me",
    ComparisonRights.SHORT_EXCERPT: "Short excerpt kept only for comparison",
}


class RightsBasis(str, Enum):
    """The owner's declaration of rights in the book's content."""

    OWN_ORIGINAL = "OWN_ORIGINAL"
    OWN_WITH_LICENSED_MATERIAL = "OWN_WITH_LICENSED_MATERIAL"
    PUBLIC_DOMAIN_BASED = "PUBLIC_DOMAIN_BASED"
    NOT_CONFIRMED = "NOT_CONFIRMED"


RIGHTS_BASIS_LABELS: dict[RightsBasis, str] = {
    RightsBasis.OWN_ORIGINAL: "I hold the rights: the content is my own original work",
    RightsBasis.OWN_WITH_LICENSED_MATERIAL: "My own work plus material I have a licence or permission to use",
    RightsBasis.PUBLIC_DOMAIN_BASED: "Based on public-domain material, with my own original additions",
    RightsBasis.NOT_CONFIRMED: "Not confirmed yet",
}


class AIDisclosure(str, Enum):
    NONE = "NONE"
    AI_ASSISTED = "AI_ASSISTED"
    AI_GENERATED = "AI_GENERATED"


AI_DISCLOSURE_LABELS: dict[AIDisclosure, str] = {
    AIDisclosure.NONE: "No AI tool was used",
    AIDisclosure.AI_ASSISTED: "AI-assisted (I created it; AI only helped edit, brainstorm or check)",
    AIDisclosure.AI_GENERATED: "AI-generated (an AI tool created the content, even if I edited it afterwards)",
}

AI_DISCLOSURE_SHORT: dict[str, str] = {"NONE": "no AI", "AI_ASSISTED": "AI-assisted", "AI_GENERATED": "AI-generated"}


def plain_status(value: object) -> str:
    """'CONTENT_COMPLETE' -> 'Content complete', for showing an enum value to a person."""
    raw = getattr(value, "value", value)
    return str(raw).replace("_", " ").capitalize()


# --- Phase 5: production studio -------------------------------------------------------

class PaperType(str, Enum):
    """Ink and paper for a paperback. Each has its own page thickness (spine width) in the KDP spec profile."""

    BW_WHITE = "BW_WHITE"
    BW_CREAM = "BW_CREAM"
    STANDARD_COLOR_WHITE = "STANDARD_COLOR_WHITE"
    PREMIUM_COLOR_WHITE = "PREMIUM_COLOR_WHITE"


PAPER_TYPE_LABELS: dict[PaperType, str] = {
    PaperType.BW_WHITE: "Black ink, white paper",
    PaperType.BW_CREAM: "Black ink, cream paper",
    PaperType.STANDARD_COLOR_WHITE: "Standard colour ink, white paper",
    PaperType.PREMIUM_COLOR_WHITE: "Premium colour ink, white paper",
}


class CoverTemplate(str, Enum):
    CENTERED = "CENTERED"
    TOP_BAND = "TOP_BAND"
    BOTTOM_BAND = "BOTTOM_BAND"


COVER_TEMPLATE_LABELS: dict[CoverTemplate, str] = {
    CoverTemplate.CENTERED: "Title in the middle",
    CoverTemplate.TOP_BAND: "Title on a band at the top",
    CoverTemplate.BOTTOM_BAND: "Title on a band at the bottom",
}


class AssetKind(str, Enum):
    """Files the app stores. Every stored file has a SHA-256 hash; asset rows are append-only."""

    COVER_IMAGE_UPLOAD = "COVER_IMAGE_UPLOAD"  # owner-supplied background picture for the front cover
    MANUSCRIPT_DOCX = "MANUSCRIPT_DOCX"
    INTERIOR_PDF = "INTERIOR_PDF"
    EPUB = "EPUB"
    FRONT_COVER_PNG = "FRONT_COVER_PNG"
    KINDLE_COVER_JPG = "KINDLE_COVER_JPG"
    COVER_PDF = "COVER_PDF"
    MANUSCRIPT_MARKDOWN = "MANUSCRIPT_MARKDOWN"


ASSET_KIND_LABELS: dict[AssetKind, str] = {
    AssetKind.COVER_IMAGE_UPLOAD: "Cover picture (uploaded)",
    AssetKind.MANUSCRIPT_DOCX: "Editable manuscript (DOCX)",
    AssetKind.INTERIOR_PDF: "Print-ready interior (PDF)",
    AssetKind.EPUB: "Kindle eBook (EPUB)",
    AssetKind.FRONT_COVER_PNG: "Front cover (PNG)",
    AssetKind.KINDLE_COVER_JPG: "Kindle cover for KDP upload (JPG)",
    AssetKind.COVER_PDF: "Paperback full cover (PDF)",
    AssetKind.MANUSCRIPT_MARKDOWN: "Source manuscript (Markdown)",
}


# --- Phase 6: KDP management -------------------------------------------------------

#: Statuses before the owner starts submitting. Content edits and the quality gate may move a
#: project between these; once submission starts, only the Publishing Manager changes the status.
PRE_SUBMISSION_STATUSES = frozenset({
    PublicationStatus.DRAFT, PublicationStatus.RESEARCH_APPROVED, PublicationStatus.CONTENT_IN_PROGRESS,
    PublicationStatus.CONTENT_COMPLETE, PublicationStatus.QUALITY_REVIEW, PublicationStatus.QUALITY_FAILED,
    PublicationStatus.READY_FOR_APPROVAL, PublicationStatus.OWNER_APPROVED,
})

# Statuses that editing or approving the manuscript may change. A book on hold, submitted or published keeps
# its status when the text changes (the publishing approval is invalidated instead).
CONTENT_EDIT_STATUSES = PRE_SUBMISSION_STATUSES | frozenset({PublicationStatus.SUBMISSION_IN_PROGRESS,
                                                             PublicationStatus.REJECTED})

PUBLICATION_STATUS_LABELS: dict[PublicationStatus, str] = {
    PublicationStatus.DRAFT: "Draft",
    PublicationStatus.RESEARCH_APPROVED: "Research approved",
    PublicationStatus.CONTENT_IN_PROGRESS: "Content in progress",
    PublicationStatus.CONTENT_COMPLETE: "Content complete",
    PublicationStatus.QUALITY_REVIEW: "Quality review",
    PublicationStatus.QUALITY_FAILED: "Quality failed",
    PublicationStatus.READY_FOR_APPROVAL: "Ready for your approval",
    PublicationStatus.OWNER_APPROVED: "Approved by you",
    PublicationStatus.SUBMISSION_IN_PROGRESS: "You are submitting on KDP",
    PublicationStatus.SUBMITTED: "Submitted on KDP",
    PublicationStatus.PUBLISHED: "Published",
    PublicationStatus.REJECTED: "Rejected by KDP",
    PublicationStatus.ON_HOLD: "On hold",
}


class ListingCheckGroup(str, Enum):
    """Which Quality Control check a listing check feeds."""

    METADATA = "METADATA"  # description, keywords, categories and the rest of the listing
    DESCRIPTION = "DESCRIPTION"  # accurate book description


class KindleRoyaltyPlan(str, Enum):
    SEVENTY = "70"
    THIRTY_FIVE = "35"


class PublicationFormat(str, Enum):
    KINDLE = "KINDLE"
    PAPERBACK = "PAPERBACK"


PUBLICATION_FORMAT_LABELS: dict[PublicationFormat, str] = {
    PublicationFormat.KINDLE: "Kindle eBook",
    PublicationFormat.PAPERBACK: "Paperback",
}


# --- Phase 7: business analytics ---------------------------------------------------------

class SalesReportKind(str, Enum):
    """Which KDP report a sales line came from."""

    ROYALTY = "ROYALTY"  # estimated royalties (units sold, refunds, royalty per line)
    KENP = "KENP"  # Kindle Edition Normalized Pages read (Kindle Unlimited / KDP Select)
    ORDERS = "ORDERS"  # units ordered (dashboard orders report)


SALES_REPORT_KIND_LABELS: dict[SalesReportKind, str] = {
    SalesReportKind.ROYALTY: "Royalty report (estimated royalties)",
    SalesReportKind.KENP: "KENP read report (pages read)",
    SalesReportKind.ORDERS: "Orders report (units ordered)",
}


class PeriodGranularity(str, Enum):
    DAY = "DAY"
    MONTH = "MONTH"


class SalesImportStatus(str, Enum):
    ACTIVE = "ACTIVE"
    WITHDRAWN = "WITHDRAWN"  # its lines no longer count; kept for the audit trail


class ExpenseCategory(str, Enum):
    ADVERTISING = "ADVERTISING"
    COVER_DESIGN = "COVER_DESIGN"
    EDITING = "EDITING"
    ILLUSTRATION = "ILLUSTRATION"
    ISBN = "ISBN"
    AUTHOR_COPIES = "AUTHOR_COPIES"
    SOFTWARE = "SOFTWARE"
    MARKETING = "MARKETING"
    OTHER = "OTHER"


EXPENSE_CATEGORY_LABELS: dict[ExpenseCategory, str] = {
    ExpenseCategory.ADVERTISING: "Advertising (for example Amazon Ads)",
    ExpenseCategory.COVER_DESIGN: "Cover design",
    ExpenseCategory.EDITING: "Editing and proofreading",
    ExpenseCategory.ILLUSTRATION: "Illustration and images",
    ExpenseCategory.ISBN: "ISBNs",
    ExpenseCategory.AUTHOR_COPIES: "Author copies and proofs",
    ExpenseCategory.SOFTWARE: "Software and tools",
    ExpenseCategory.MARKETING: "Other marketing",
    ExpenseCategory.OTHER: "Other",
}


class EntrySource(str, Enum):
    MANUAL = "MANUAL"
    CSV_IMPORT = "CSV_IMPORT"
