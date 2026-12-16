"""Validated inputs for research data (Pydantic).

Missing values stay ``None``: an empty cell is never turned into zero.
"""

from __future__ import annotations

import re
from datetime import date, datetime, time, timezone
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, field_validator, model_validator

from kdp_autopilot.domain.enums import BookFormat, BsrStore, ScoreFactor, default_bsr_store, parse_bsr_store
from kdp_autopilot.research.amazon_urls import AmazonUrlError, canonical_url, normalize_asin, parse_amazon_url
from kdp_autopilot.research.marketplaces import DEFAULT_MARKETPLACE, MARKETPLACES, get_marketplace

MAX_NOTES = 2000
MAX_PRICE_USD = Decimal("1000")
MAX_PAGES = 5000
MAX_LIST_POSITION = 1000

_FORMAT_ALIASES = {
    "kindle": BookFormat.KINDLE,
    "ebook": BookFormat.KINDLE,
    "e-book": BookFormat.KINDLE,
    "kindle edition": BookFormat.KINDLE,
    "paperback": BookFormat.PAPERBACK,
    "softcover": BookFormat.PAPERBACK,
    "hardcover": BookFormat.HARDCOVER,
    "hardback": BookFormat.HARDCOVER,
    "audiobook": BookFormat.AUDIOBOOK,
    "audible": BookFormat.AUDIOBOOK,
    "other": BookFormat.OTHER,
}


def _blank_to_none(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, float) and value != value:  # NaN from spreadsheets
        return None
    if isinstance(value, str):
        value = value.strip()
        return value or None
    return value


def _clean_number_text(value: Any) -> Any:
    value = _blank_to_none(value)
    if isinstance(value, str):
        value = value.replace(",", "").replace("$", "").replace("#", "").strip()
        value = re.sub(r"^(US|USD)\s*", "", value, flags=re.IGNORECASE)
        return value or None
    return value


_MONEY_MARKS = re.compile(r"(CDN\$|CA\$|C\$|AU\$|A\$|US\$|USD|GBP|CAD|AUD|EUR|[$£€])", re.IGNORECASE)


def clean_price_text(value: Any, decimal_comma: bool = False) -> Any:
    """Read a price as the store writes it: "$12.99", "£7.99", "CDN$ 14.50" or "12,99 €"."""
    value = _blank_to_none(value)
    if not isinstance(value, str):
        return value
    text = _MONEY_MARKS.sub("", value).replace("\u00a0", " ").strip()
    if decimal_comma and re.fullmatch(r"\d{1,3}(?:[.\s]\d{3})*,\d{1,2}|\d+,\d{1,2}", text):
        text = re.sub(r"[.\s]", "", text).replace(",", ".")
    else:
        text = text.replace(",", "")
    return text or None


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _parse_when(value: Any) -> Any:
    value = _blank_to_none(value)
    if isinstance(value, date) and not isinstance(value, datetime):
        return datetime.combine(value, time(12, 0), tzinfo=timezone.utc)
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError:
            raise ValueError("use a date like 2026-12-14 (YYYY-MM-DD)") from None
        if len(value) == 10:  # date only: noon UTC avoids day shifts in any time zone
            parsed = parsed.replace(hour=12)
        return _utc(parsed)
    if isinstance(value, datetime):
        return _utc(value)
    return value


def _not_future(value: datetime | None) -> datetime | None:
    if value is not None and value > datetime.now(timezone.utc):
        raise ValueError("cannot be in the future")
    return value


def _check_http_url(value: str | None) -> str | None:
    if value is None:
        return None
    parts = urlsplit(value)
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
        raise ValueError("must be a full web address starting with http:// or https://")
    if parts.username or parts.password:
        raise ValueError("must not contain a user name or password")
    if len(value) > 2000:
        raise ValueError("is too long")
    return value


class CompetitorInput(BaseModel):
    """Metadata for one competing book, as entered by the owner or imported."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    # The Amazon store the niche is researched in. Set first, so the price and link checks can use it.
    marketplace: str = DEFAULT_MARKETPLACE
    title: str = Field(min_length=1, max_length=500)
    author: str | None = Field(default=None, max_length=300)
    book_format: BookFormat | None = None
    category: str | None = Field(default=None, max_length=300)
    # The price in the store's own currency (USD on Amazon.com, GBP on Amazon.co.uk ...). Never converted.
    # The name stays price_usd for files and code written before other stores were supported.
    price_usd: Decimal | None = Field(default=None, ge=0, le=MAX_PRICE_USD)
    rating: float | None = Field(default=None, ge=0, le=5)
    review_count: int | None = Field(default=None, ge=0)
    best_sellers_rank: int | None = Field(default=None, ge=1)
    page_count: int | None = Field(default=None, ge=1, le=MAX_PAGES)
    publication_date: date | None = None
    amazon_url: str | None = None
    asin: str | None = None
    captured_at: datetime | None = None
    notes: str | None = Field(default=None, max_length=MAX_NOTES)
    # The note an imported list writes about where the book was seen. Kept apart from the owner's own notes.
    import_note: str | None = Field(default=None, max_length=MAX_NOTES)
    # Place on a best-seller list (#1, #2 ...). Not Amazon's Best Sellers Rank, and not a sales figure.
    list_position: int | None = Field(default=None, ge=1, le=MAX_LIST_POSITION)
    list_name: str | None = Field(default=None, max_length=300)
    # The store the Best Sellers Rank belongs to. Filled from the format when a rank is given without one.
    bsr_store: BsrStore | None = None

    @field_validator("marketplace", mode="before")
    @classmethod
    def _market(cls, value: Any) -> Any:
        value = _blank_to_none(value)
        if value is None:
            return DEFAULT_MARKETPLACE
        key = str(value).strip().lower().removeprefix("www.")
        if key not in MARKETPLACES:
            raise ValueError(f"marketplace must be one of {', '.join(MARKETPLACES)}")
        return key

    @field_validator("title", "author", "category", "notes", "import_note", "list_name", "amazon_url", "asin",
                     mode="before")
    @classmethod
    def _blank(cls, value: Any) -> Any:
        value = _blank_to_none(value)
        return str(value) if value is not None and not isinstance(value, str) else value

    @field_validator("book_format", mode="before")
    @classmethod
    def _format(cls, value: Any) -> Any:
        value = _blank_to_none(value)
        if value is None or isinstance(value, BookFormat):
            return value
        key = str(value).strip().lower()
        if key in _FORMAT_ALIASES:
            return _FORMAT_ALIASES[key]
        try:
            return BookFormat(str(value).strip().upper())
        except ValueError:
            raise ValueError("format must be Kindle, Paperback, Hardcover, Audiobook or Other") from None

    @field_validator("price_usd", mode="before")
    @classmethod
    def _price(cls, value: Any, info: ValidationInfo) -> Any:
        value = clean_price_text(value, get_marketplace(info.data.get("marketplace")).decimal_comma)
        if value is None:
            return None
        try:
            return Decimal(str(value))
        except InvalidOperation:
            raise ValueError("price must be a number such as 12.99 (or 12,99 in euro stores)") from None

    @field_validator("price_usd")
    @classmethod
    def _price_cents_only(cls, value: Decimal | None) -> Decimal | None:
        if value is not None and value != value.quantize(Decimal("0.01")):
            raise ValueError("price can have at most 2 decimal places")
        return value

    @field_validator("rating", mode="before")
    @classmethod
    def _rating(cls, value: Any) -> Any:
        value = _clean_number_text(value)
        if isinstance(value, str):
            value = re.sub(r"\s*out of 5.*$", "", value, flags=re.IGNORECASE)
        return value

    @field_validator("bsr_store", mode="before")
    @classmethod
    def _store(cls, value: Any) -> Any:
        return parse_bsr_store(_blank_to_none(value))

    @field_validator("review_count", "best_sellers_rank", "page_count", "list_position", mode="before")
    @classmethod
    def _whole_number(cls, value: Any) -> Any:
        value = _clean_number_text(value)
        if value is None:
            return None
        if isinstance(value, float):
            if not value.is_integer():
                raise ValueError("must be a whole number")
            return int(value)
        if isinstance(value, str) and re.fullmatch(r"\d+\.0+", value):
            return int(value.split(".")[0])
        return value

    @field_validator("publication_date", mode="before")
    @classmethod
    def _pub_date(cls, value: Any) -> Any:
        value = _blank_to_none(value)
        if isinstance(value, datetime):
            return value.date()
        if isinstance(value, str):
            try:
                return date.fromisoformat(value[:10])
            except ValueError:
                raise ValueError("use a date like 2024-03-01 (YYYY-MM-DD)") from None
        return value

    @field_validator("publication_date")
    @classmethod
    def _pub_not_far_future(cls, value: date | None) -> date | None:
        # Pre-orders can be dated ahead; anything over a year out is a typo.
        if value is not None and (value - datetime.now(timezone.utc).date()).days > 366:
            raise ValueError("is more than a year in the future")
        return value

    @field_validator("captured_at", mode="before")
    @classmethod
    def _captured(cls, value: Any) -> Any:
        return _parse_when(value)

    @field_validator("captured_at")
    @classmethod
    def _captured_not_future(cls, value: datetime | None) -> datetime | None:
        return _not_future(value)

    @model_validator(mode="after")
    def _url_and_asin(self) -> "CompetitorInput":
        url_asin = None
        if self.amazon_url:
            try:
                parsed = parse_amazon_url(self.amazon_url, self.marketplace)
            except AmazonUrlError as exc:
                raise ValueError(f"amazon_url: {exc}") from None
            url_asin = parsed.asin
            self.amazon_url = parsed.canonical_url
        if self.asin:
            try:
                self.asin = normalize_asin(self.asin)
            except AmazonUrlError as exc:
                raise ValueError(f"asin: {exc}") from None
            if url_asin and url_asin != self.asin:
                raise ValueError(f"asin {self.asin} does not match the ASIN in the URL ({url_asin})")
        elif url_asin:
            self.asin = url_asin
        if self.asin and not self.amazon_url:
            self.amazon_url = canonical_url(self.asin, self.marketplace)
        if self.best_sellers_rank is None:
            self.bsr_store = None  # a store means nothing without a rank
        elif self.bsr_store is None:
            self.bsr_store = default_bsr_store(self.book_format)
        return self

    @property
    def price_cents(self) -> int | None:
        return None if self.price_usd is None else int(self.price_usd * 100)

    @property
    def currency(self) -> str:
        return get_marketplace(self.marketplace).currency


class EvidenceInput(BaseModel):
    """An owner research note for one scoring factor."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    factor: ScoreFactor
    rating: int = Field(ge=1, le=5)
    note: str = Field(min_length=10, max_length=MAX_NOTES)
    observed_at: datetime | None = None
    source_url: str | None = None

    @field_validator("source_url", mode="before")
    @classmethod
    def _blank(cls, value: Any) -> Any:
        return _blank_to_none(value)

    @field_validator("source_url")
    @classmethod
    def _url(cls, value: str | None) -> str | None:
        return _check_http_url(value)

    @field_validator("observed_at", mode="before")
    @classmethod
    def _when(cls, value: Any) -> Any:
        return _parse_when(value)

    @field_validator("observed_at")
    @classmethod
    def _when_not_future(cls, value: datetime | None) -> datetime | None:
        return _not_future(value)


class PublicSourceInput(BaseModel):
    """A permitted public research source (for example a forum thread or trends page)."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    url: str
    notes: str = Field(min_length=3, max_length=MAX_NOTES)
    captured_at: datetime | None = None

    @field_validator("url")
    @classmethod
    def _url(cls, value: str) -> str:
        return _check_http_url(value)  # type: ignore[return-value]

    @field_validator("captured_at", mode="before")
    @classmethod
    def _when(cls, value: Any) -> Any:
        return _parse_when(value)

    @field_validator("captured_at")
    @classmethod
    def _when_not_future(cls, value: datetime | None) -> datetime | None:
        return _not_future(value)


DEFAULT_WEIGHTS: dict[ScoreFactor, int] = {
    ScoreFactor.READER_DEMAND: 25,
    ScoreFactor.COMPETITION: 20,
    ScoreFactor.CONTENT_GAPS: 20,
    ScoreFactor.PRICING: 10,
    ScoreFactor.EVIDENCE_QUALITY: 10,
    ScoreFactor.PRODUCTION_FEASIBILITY: 10,
    ScoreFactor.LONG_TERM_RELEVANCE: 5,
}


class ScoringWeights(BaseModel):
    """Factor weights in whole percent. They must cover every factor and add up to 100."""

    model_config = ConfigDict(frozen=True)

    weights: dict[ScoreFactor, int] = Field(default_factory=lambda: dict(DEFAULT_WEIGHTS))

    @field_validator("weights")
    @classmethod
    def _valid(cls, value: dict[ScoreFactor, int]) -> dict[ScoreFactor, int]:
        missing = [f.value for f in ScoreFactor if f not in value]
        if missing:
            raise ValueError("missing weights for: " + ", ".join(missing))
        for factor, weight in value.items():
            if not 0 <= weight <= 100:
                raise ValueError(f"weight for {factor.value} must be between 0 and 100")
        total = sum(value.values())
        if total != 100:
            raise ValueError(f"weights must add up to 100 (they add up to {total})")
        return {f: value[f] for f in ScoreFactor}

    def fraction(self, factor: ScoreFactor) -> float:
        return self.weights[factor] / 100
