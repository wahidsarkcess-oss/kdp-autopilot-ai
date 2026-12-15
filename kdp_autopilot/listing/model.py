"""The listing the owner edits, and the facts a listing is checked against."""

from __future__ import annotations

from dataclasses import dataclass, field

from pydantic import BaseModel, ConfigDict, Field, field_validator

from kdp_autopilot.domain.enums import AIDisclosure, BookType, KindleRoyaltyPlan, PaperType, RightsBasis

# The rights checklist (spec section 11). The owner ticks each item; this app never ticks one for them.
RIGHTS_CHECKLIST: tuple[tuple[str, str], ...] = (
    ("hold_rights", "I hold the publishing rights to the text of this book."),
    ("no_unlicensed_material", "The book uses no third-party text, images or trademarks without permission."),
    ("cover_rights", "I have the rights to every picture and font on the cover."),
    ("public_domain_labelled", "If the book is based on public-domain work, it is clearly different and labelled "
                               "as KDP asks (tick if this does not apply)."),
    ("not_misleading", "The title, author name, description and keywords do not mislead readers."),
)

AI_LABELS = {AIDisclosure.NONE: "none", AIDisclosure.AI_ASSISTED: "AI-assisted",
             AIDisclosure.AI_GENERATED: "AI-generated"}


def ai_checklist(ai_text: AIDisclosure, ai_images: AIDisclosure, ai_translation: AIDisclosure
                 ) -> tuple[tuple[str, str], ...]:
    """The AI disclosure checklist for a declaration: the answers to give in KDP's AI content questions."""
    return (
        ("ai_text", f"On KDP I will answer that the text is: {AI_LABELS.get(ai_text, ai_text.value)}."),
        ("ai_images", f"On KDP I will answer that the images are: {AI_LABELS.get(ai_images, ai_images.value)}."),
        ("ai_translation", "On KDP I will answer that the translation is: "
                           f"{AI_LABELS.get(ai_translation, ai_translation.value)}."),
    )


def _clean(value: str | None) -> str:
    return " ".join((value or "").split())


class ListingData(BaseModel):
    """What the owner enters in the KDP Listing Builder. Every field is checked before it can be approved."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(default="", max_length=500)
    subtitle: str | None = Field(default=None, max_length=500)
    author: str = Field(default="", max_length=200)
    description: str = Field(default="", max_length=30000)
    keywords: list[str] = Field(default_factory=list, max_length=30)
    categories: list[str] = Field(default_factory=list, max_length=20)
    reading_age_min: int | None = Field(default=None, ge=0, le=99)
    reading_age_max: int | None = Field(default=None, ge=0, le=99)
    marketplace: str = Field(default="amazon.com", max_length=50)
    language: str = Field(default="English", max_length=40)
    sell_kindle: bool = True
    sell_paperback: bool = True
    kindle_price: float | None = Field(default=None, ge=0, lt=100000)
    kindle_royalty_plan: KindleRoyaltyPlan = KindleRoyaltyPlan.SEVENTY
    paperback_price: float | None = Field(default=None, ge=0, lt=100000)
    paperback_isbn: str | None = Field(default=None, max_length=20)
    rights_checklist: dict[str, bool] = Field(default_factory=dict)
    ai_checklist: dict[str, bool] = Field(default_factory=dict)
    description_confirmed: bool = False

    @field_validator("title", "author", "marketplace", "language")
    @classmethod
    def _strip(cls, value: str) -> str:
        return _clean(value)

    @field_validator("subtitle", "paperback_isbn")
    @classmethod
    def _strip_optional(cls, value: str | None) -> str | None:
        return _clean(value) or None

    @field_validator("description")
    @classmethod
    def _description(cls, value: str) -> str:
        return (value or "").replace("\r\n", "\n").strip()

    @field_validator("keywords", "categories")
    @classmethod
    def _list(cls, value: list[str]) -> list[str]:
        return [_clean(v) for v in value if _clean(v)]


@dataclass(frozen=True)
class CompetitorInfo:
    title: str
    author: str | None
    category: str | None
    price_cents: int | None
    is_paperback: bool | None  # None = format unknown
    is_kindle: bool | None


@dataclass(frozen=True)
class BuildInfo:
    """The production build the listing is for (Phase 5)."""

    build_id: int
    trim_key: str
    paper: PaperType
    bleed: bool
    page_count: int
    spine_width_in: float
    has_interior: bool
    has_cover_pdf: bool
    has_epub: bool
    has_kindle_cover: bool
    epub_size_bytes: int
    files_ok: bool  # every file present and unchanged
    matches_version: bool


@dataclass(frozen=True)
class ListingContext:
    """Facts about the book that a listing is checked against. Built by the listing service."""

    version_title: str
    version_subtitle: str | None
    book_type: BookType | None
    chapter_titles: tuple[str, ...]
    book_text: str  # plain text of every chapter
    niche_name: str | None = None
    target_reader: str | None = None
    age_range: str | None = None
    cover_author: str | None = None
    build: BuildInfo | None = None
    rights_basis: RightsBasis | None = None  # None = no declaration
    ai_text: AIDisclosure | None = None
    ai_images: AIDisclosure | None = None
    ai_translation: AIDisclosure | None = None
    competitors: tuple[CompetitorInfo, ...] = ()
    trademarks: tuple[str, ...] = ()
    premise: str | None = None
    learning_outcomes: tuple[str, ...] = field(default_factory=tuple)

    @property
    def competitor_titles(self) -> list[str]:
        return [c.title for c in self.competitors if c.title]

    @property
    def competitor_authors(self) -> list[str]:
        return sorted({c.author.strip() for c in self.competitors if c.author and c.author.strip()})

    @property
    def has_declaration(self) -> bool:
        return self.rights_basis is not None and self.ai_text is not None
