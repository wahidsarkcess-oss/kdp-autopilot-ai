"""CSV import of competitor metadata.

The import is two-step: ``parse_competitor_csv`` validates every row and
returns a preview (valid rows, row errors, warnings). Nothing is written
until the owner confirms, and then only valid rows are saved.

Columns that would carry review text, book descriptions or interior content
are refused outright, because the spec forbids copying them.
"""

from __future__ import annotations

import io
import re
from dataclasses import dataclass, field

import pandas as pd
from pydantic import ValidationError

from kdp_autopilot.files import UploadError, check_text_upload
from kdp_autopilot.research.marketplaces import get_marketplace
from kdp_autopilot.research.schemas import CompetitorInput

MAX_CSV_BYTES = 2 * 1024 * 1024
MAX_CSV_ROWS = 2000

# Canonical field -> accepted header spellings (after normalisation).
COLUMN_ALIASES: dict[str, tuple[str, ...]] = {
    "title": ("title", "book_title", "name"),
    "author": ("author", "authors", "author_name", "by"),
    "book_format": ("format", "book_format", "binding", "edition"),
    "category": ("category", "categories", "genre"),
    "price_usd": ("price", "price_usd", "list_price", "usd_price", "price_gbp", "price_cad", "price_aud", "price_eur",
                  "preis", "prix", "precio", "prezzo"),
    "rating": ("rating", "stars", "average_rating", "star_rating"),
    "review_count": ("review_count", "reviews", "ratings", "number_of_reviews", "rating_count", "ratings_count"),
    "best_sellers_rank": ("best_sellers_rank", "bsr", "sales_rank", "rank", "amazon_best_sellers_rank"),
    "bsr_store": ("bsr_store", "bsr_in", "rank_store", "bsr_category_store"),
    "list_position": ("list_position", "list_rank", "list_number", "bestseller_position", "best_seller_position",
                      "position"),
    "list_name": ("list_name", "bestseller_list", "best_seller_list"),
    "page_count": ("page_count", "pages", "print_length", "number_of_pages"),
    "publication_date": ("publication_date", "published", "pub_date", "release_date", "published_date"),
    "amazon_url": ("amazon_url", "url", "link", "product_url"),
    "asin": ("asin", "isbn10_asin"),
    "captured_at": ("captured_at", "capture_date", "date_captured", "captured", "observed_at", "date"),
    "notes": ("notes", "note", "research_notes", "comments"),
    "currency": ("currency", "currency_code", "price_currency"),
}

# Any header containing one of these is refused: the spec forbids copying them.
FORBIDDEN_COLUMN_MARKERS = (
    "review_text", "review_body", "review_title", "customer_review", "review_content",
    "description", "blurb", "excerpt", "look_inside", "interior", "sample_text", "book_text",
    "chapter", "full_text", "content",
)

REQUIRED_FIELDS = ("title",)


def normalize_header(header: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(header).strip().lower()).strip("_")


_ALIAS_LOOKUP = {alias: canonical for canonical, aliases in COLUMN_ALIASES.items() for alias in aliases}


class CsvImportError(ValueError):
    """The whole file was refused."""


@dataclass(frozen=True)
class RowError:
    row: int  # spreadsheet row number (header is row 1)
    message: str


@dataclass
class CsvPreview:
    filename: str
    total_rows: int
    valid_rows: list[tuple[int, CompetitorInput]] = field(default_factory=list)
    errors: list[RowError] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    column_map: dict[str, str] = field(default_factory=dict)  # original header -> field

    @property
    def ok(self) -> bool:
        return bool(self.valid_rows)


def _format_error(exc: ValidationError, labels: dict[str, str] | None = None) -> str:
    labels = labels or {}
    parts = []
    for err in exc.errors():
        loc = ".".join(str(x) for x in err["loc"]) or "row"
        loc = labels.get(loc, loc)
        msg = err["msg"].removeprefix("Value error, ")
        parts.append(f"{loc}: {msg}" if loc != "row" else msg)
    return "; ".join(parts)


def map_columns(headers: list[str]) -> tuple[dict[str, str], list[str]]:
    """Map original headers to fields. Returns (mapping, ignored headers)."""
    mapping: dict[str, str] = {}
    ignored: list[str] = []
    used: set[str] = set()
    for header in headers:
        norm = normalize_header(header)
        if any(marker in norm for marker in FORBIDDEN_COLUMN_MARKERS):
            raise CsvImportError(
                f"Column '{header}' looks like review text, a book description or interior content. "
                "Those must not be copied into research. Remove the column and import again"
            )
        target = _ALIAS_LOOKUP.get(norm)
        if target is None:
            ignored.append(str(header))
            continue
        if target in used:
            raise CsvImportError(f"Two columns map to '{target}'. Keep only one of them")
        used.add(target)
        mapping[str(header)] = target
    missing = [f for f in REQUIRED_FIELDS if f not in used]
    if missing:
        raise CsvImportError("The file needs a column named: " + ", ".join(missing))
    return mapping, ignored


def parse_competitor_csv(filename: str, data: bytes, marketplace: str = "amazon.com") -> CsvPreview:
    """Validate a competitor CSV for a niche's Amazon store (prices in that store's currency).

    Raises UploadError/CsvImportError if the whole file is unusable.
    """
    upload = check_text_upload(filename, data, allowed_extensions=("csv",), max_bytes=MAX_CSV_BYTES)
    try:
        frame = pd.read_csv(
            io.StringIO(upload.text),
            dtype=str,
            keep_default_na=False,
            skip_blank_lines=True,
            on_bad_lines="error",
        )
    except (pd.errors.ParserError, pd.errors.EmptyDataError) as exc:
        raise CsvImportError(f"The file could not be read as CSV: {exc}") from None
    if frame.empty and not len(frame.columns):
        raise CsvImportError("The file has no header row")
    if len(frame) > MAX_CSV_ROWS:
        raise CsvImportError(f"The file has {len(frame)} rows; the limit is {MAX_CSV_ROWS} per import")

    mapping, ignored = map_columns(list(frame.columns))
    preview = CsvPreview(filename=upload.filename, total_rows=len(frame), column_map=mapping)
    if ignored:
        preview.warnings.append("Ignored columns: " + ", ".join(ignored))
    for header, target in mapping.items():
        if target == "best_sellers_rank" and normalize_header(header) == "rank":
            preview.warnings.append(
                f"Column '{header}' was read as Amazon's Best Sellers Rank. If it is the place on a best-seller "
                "list (#1, #2 ...), rename the column to list_position and import again."
            )

    labels = {target: header for header, target in mapping.items()}
    seen_asins: dict[str, int] = {}
    store_currency = get_marketplace(marketplace).currency
    for index, record in enumerate(frame.to_dict(orient="records")):
        row_number = index + 2
        values = {mapping[col]: record[col] for col in mapping}
        if all(not str(v).strip() for v in values.values()):
            continue  # fully blank row
        currency = str(values.pop("currency", "") or "").strip().upper()
        if currency and currency != store_currency:
            preview.errors.append(RowError(
                row_number, f"Price is in {currency}, but this niche's Amazon store uses {store_currency}. "
                            "Prices are never converted: import it into a niche on the matching store"))
            continue
        try:
            item = CompetitorInput(marketplace=marketplace, **values)
        except ValidationError as exc:
            preview.errors.append(RowError(row_number, _format_error(exc, labels)))
            continue
        if item.asin:
            if item.asin in seen_asins:
                preview.errors.append(
                    RowError(row_number, f"ASIN {item.asin} already appears on row {seen_asins[item.asin]}")
                )
                continue
            seen_asins[item.asin] = row_number
        preview.valid_rows.append((row_number, item))
    if preview.total_rows == 0:
        preview.warnings.append("The file has a header row but no data rows")
    return preview


__all__ = [
    "CsvImportError",
    "CsvPreview",
    "RowError",
    "UploadError",
    "parse_competitor_csv",
    "map_columns",
    "normalize_header",
]
