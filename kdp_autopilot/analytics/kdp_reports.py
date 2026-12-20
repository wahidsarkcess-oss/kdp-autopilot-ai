"""Reading KDP sales reports: KDP's Excel downloads (.xlsx) or reports saved as CSV.

KDP offers its reports as Excel downloads. Import the .xlsx file directly and
choose the sheet (eBook royalty, paperback royalty, KENP read, orders), or save
a sheet as "CSV UTF-8" and import that. Three kinds of report are recognised
from their column headers:

* **Royalty** reports: date, title, ASIN/ISBN, marketplace, royalty type,
  transaction type, units sold / refunded / net, average prices, delivery or
  printing cost, and the royalty KDP estimated, with its currency.
* **KENP read** reports: date, title, ASIN, marketplace and Kindle Edition
  Normalized Pages read.
* **Orders** reports: date, title, ASIN, marketplace, units ordered (paid) and
  free units.

The header row does not have to be the first row (title lines above it are
skipped), "Total" lines are skipped, and blank cells stay unknown. The column
names were written from KDP's report layouts as known when this was written;
where KDP uses another name, rename the column to one listed in
``COLUMN_ALIASES`` (or use the template from ``template_csv``).

Parsing never touches the database. ``parse_sales_report`` returns a preview
with every valid line (and its de-duplication key), every row error and the
warnings; the sales service decides what is saved.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import zipfile
from collections import Counter
from dataclasses import dataclass, field
from datetime import date

from kdp_autopilot.analytics import values as v
from kdp_autopilot.domain.enums import BookFormat, PeriodGranularity, SalesReportKind
from kdp_autopilot.analytics import xlsx
from kdp_autopilot.files import UploadError, check_text_upload, sanitize_filename

MAX_REPORT_BYTES = 10 * 1024 * 1024
MAX_REPORT_ROWS = 50_000
HEADER_SEARCH_ROWS = 20


def normalize_header(header: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(header).strip().lower()).strip("_")


COLUMN_ALIASES: dict[str, tuple[str, ...]] = {
    "date": ("date", "royalty_date", "sales_date", "order_date", "period", "month", "royalty_month",
             "sales_period", "transaction_date"),
    "title": ("title", "book_title"),
    "author": ("author_name", "author", "authors"),
    "identifier": ("asin", "asin_isbn", "isbn", "asin_or_isbn", "isbn_asin", "isbn_or_asin", "isbn_13"),
    "marketplace": ("marketplace", "store", "amazon_marketplace"),
    "book_format": ("format", "book_format", "binding", "edition_format"),
    "royalty_type": ("royalty_type", "royalty_rate", "royalty_plan"),
    "transaction_type": ("transaction_type", "type_of_transaction"),
    "units_sold": ("units_sold", "gross_units_sold", "sold_units"),
    "units_refunded": ("units_refunded", "refunded_units", "refunds", "returned_units"),
    "net_units": ("net_units_sold", "net_units", "net_sold"),
    "list_price": ("avg_list_price_without_tax", "avg_list_price", "list_price", "average_list_price"),
    "offer_price": ("avg_offer_price_without_tax", "avg_offer_price", "offer_price", "average_offer_price"),
    "delivery_cost": ("avg_delivery_cost", "delivery_cost", "average_delivery_cost"),
    "file_size": ("avg_file_size_mb", "file_size_mb", "avg_file_size"),
    "manufacturing_cost": ("avg_manufacturing_cost", "manufacturing_cost", "printing_cost", "avg_printing_cost",
                           "average_printing_cost"),
    "royalty": ("royalty", "royalties", "estimated_royalty", "estimated_royalties", "royalty_amount"),
    "currency": ("currency", "currency_code", "royalty_currency"),
    "kenp_pages": ("kindle_edition_normalized_pages_kenp_read", "kindle_edition_normalized_pages_kenp",
                   "kenp_read", "kenp", "kenp_pages_read", "kenp_pages", "pages_read",
                   "kindle_edition_normalized_pages_read"),
    "units_ordered": ("units_ordered", "paid_units", "paid_orders", "ordered_units", "net_units_ordered",
                      "orders", "paid_units_ordered"),
    "free_units": ("free_units", "free_orders", "units_free", "free_units_ordered"),
}
_ALIAS_LOOKUP = {alias: canonical for canonical, aliases in COLUMN_ALIASES.items() for alias in aliases}

# Which fields each kind of report needs.
KIND_REQUIRED: dict[SalesReportKind, tuple[str, ...]] = {
    SalesReportKind.ROYALTY: ("date", "royalty"),
    SalesReportKind.KENP: ("date", "kenp_pages"),
    SalesReportKind.ORDERS: ("date", "units_ordered"),
}

_FORMAT_WORDS: dict[str, BookFormat] = {
    "kindle": BookFormat.KINDLE, "ebook": BookFormat.KINDLE, "e_book": BookFormat.KINDLE,
    "kindle_ebook": BookFormat.KINDLE, "kindle_edition": BookFormat.KINDLE, "digital": BookFormat.KINDLE,
    "paperback": BookFormat.PAPERBACK, "print": BookFormat.PAPERBACK, "softcover": BookFormat.PAPERBACK,
    "hardcover": BookFormat.HARDCOVER, "hardback": BookFormat.HARDCOVER,
}


class ReportError(ValueError):
    """The whole file was refused."""


@dataclass(frozen=True)
class RowError:
    row: int  # spreadsheet row number (first row of the file is 1)
    message: str


@dataclass
class SalesLine:
    """One validated report line. Unknown values are None."""

    row: int
    kind: SalesReportKind
    period_start: date
    period_end: date
    granularity: PeriodGranularity
    title: str | None
    author: str | None
    identifier: str | None
    marketplace: str | None
    book_format: BookFormat | None
    royalty_type: str | None = None
    transaction_type: str | None = None
    units_sold: int | None = None
    units_refunded: int | None = None
    net_units: int | None = None
    units_ordered: int | None = None
    free_units: int | None = None
    kenp_pages: int | None = None
    list_price_micros: int | None = None
    offer_price_micros: int | None = None
    delivery_cost_micros: int | None = None
    manufacturing_cost_micros: int | None = None
    royalty_micros: int | None = None
    currency: str | None = None
    occurrence: int = 1  # 2, 3... when KDP lists the same book, period and type more than once
    line_key: str = ""
    value_hash: str = ""

    FIGURES = ("units_sold", "units_refunded", "net_units", "units_ordered", "free_units", "kenp_pages",
               "list_price_micros", "offer_price_micros", "delivery_cost_micros", "manufacturing_cost_micros",
               "royalty_micros", "currency", "title", "author")

    def identity(self) -> dict:
        """What makes this line the same line in another file (the figures are not part of it)."""
        return {
            "kind": self.kind.value,
            "granularity": self.granularity.value,
            "period_start": self.period_start.isoformat(),
            "book": self.identifier or ("title:" + (self.title or "").strip().lower()),
            "marketplace": self.marketplace or "",
            "format": self.book_format.value if self.book_format else "",
            "royalty_type": (self.royalty_type or "").strip().lower(),
            "transaction_type": (self.transaction_type or "").strip().lower(),
            "occurrence": self.occurrence,
        }

    def figures(self) -> dict:
        return {name: getattr(self, name) for name in self.FIGURES}

    def finish_keys(self) -> None:
        self.line_key = _sha(self.identity())
        self.value_hash = _sha(self.figures())

    @property
    def effective_net_units(self) -> int | None:
        if self.net_units is not None:
            return self.net_units
        if self.units_sold is not None and self.units_refunded is not None:
            return self.units_sold - self.units_refunded
        return None


def _sha(data: dict) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True, default=str).encode("utf-8")).hexdigest()


@dataclass
class ReportPreview:
    filename: str
    file_sha256: str
    kind: SalesReportKind
    header_row: int
    total_rows: int
    lines: list[SalesLine] = field(default_factory=list)
    errors: list[RowError] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    column_map: dict[str, str] = field(default_factory=dict)  # original header -> field
    inferred_format: BookFormat | None = None

    @property
    def ok(self) -> bool:
        return bool(self.lines)

    @property
    def period_range(self) -> tuple[date, date] | None:
        if not self.lines:
            return None
        return min(x.period_start for x in self.lines), max(x.period_end for x in self.lines)


def map_columns(headers: list[str]) -> tuple[dict[str, str], list[str]]:
    mapping: dict[str, str] = {}
    ignored: list[str] = []
    used: dict[str, str] = {}
    for header in headers:
        if not str(header).strip():
            continue
        target = _ALIAS_LOOKUP.get(normalize_header(header))
        if target is None:
            ignored.append(str(header))
            continue
        if target in used:
            raise ReportError(f"Columns '{used[target]}' and '{header}' both mean '{target}'. Keep only one")
        used[target] = str(header)
        mapping[str(header)] = target
    return mapping, ignored


def detect_kind(fields: set[str]) -> SalesReportKind:
    if "kenp_pages" in fields and "royalty" not in fields:
        return SalesReportKind.KENP
    if "royalty" in fields:
        return SalesReportKind.ROYALTY
    if "units_ordered" in fields:
        return SalesReportKind.ORDERS
    raise ReportError(
        "This does not look like a KDP royalty, KENP or orders report: no column for royalty, KENP pages read "
        "or units ordered was found. Check that the file (or the chosen sheet) is a KDP report, or use the template"
    )


def _find_header(rows: list[list[str]]) -> int:
    for index, row in enumerate(rows[:HEADER_SEARCH_ROWS]):
        known = {_ALIAS_LOOKUP.get(normalize_header(cell)) for cell in row} - {None}
        if "date" in known and len(known) >= 3:
            return index
    raise ReportError(
        f"No header row was found in the first {HEADER_SEARCH_ROWS} rows. The header needs a date column and at "
        "least two other KDP columns (for example Title and Royalty)"
    )


def _infer_format(fields: set[str], kind: SalesReportKind) -> BookFormat | None:
    if kind == SalesReportKind.KENP:
        return BookFormat.KINDLE
    if "delivery_cost" in fields or "file_size" in fields:
        return BookFormat.KINDLE
    if "manufacturing_cost" in fields:
        return BookFormat.PAPERBACK
    return None


def _fallback_format(inferred: BookFormat | None, chosen: BookFormat | None) -> BookFormat | None:
    """The format for lines without a format cell: the owner's pick, checked against the columns."""
    if chosen is None or inferred is None:
        return chosen or inferred
    if inferred == chosen or (inferred == BookFormat.PAPERBACK and chosen == BookFormat.HARDCOVER):
        return chosen
    raise ReportError(f"You picked {chosen.value} but the columns are those of a {inferred.value} report")


def _format_from_text(value: str) -> BookFormat:
    key = normalize_header(value)
    if key in _FORMAT_WORDS:
        return _FORMAT_WORDS[key]
    for word, fmt in _FORMAT_WORDS.items():
        if word in key:
            return fmt
    raise ValueError(f"'{value}' is not a format this app knows (Kindle, eBook, Paperback or Hardcover)")


def _is_total_row(values: dict[str, str]) -> bool:
    if (values.get("identifier") or "").strip():
        return False
    date_cell = (values.get("date") or "").strip().lower()
    title_cell = (values.get("title") or "").strip().lower()
    if re.search(r"\btotals?\b", date_cell):
        return True
    return not date_cell and bool(re.fullmatch(r"(grand |sub ?)?totals?:?", title_cell))


def parse_sales_report(
    filename: str,
    data: bytes,
    *,
    default_format: BookFormat | None = None,
    default_marketplace: str | None = None,
    today: date | None = None,
    sheet: str | None = None,
) -> ReportPreview:
    """Validate a KDP report saved as CSV, or one sheet of KDP's Excel download (.xlsx).

    For a workbook, ``sheet`` names the sheet to read (it may be left out when the workbook has one sheet;
    see ``workbook_sheets``). Raises UploadError / ReportError when the whole file is unusable.
    """
    safe = sanitize_filename(filename)
    if xlsx.is_xlsx(data) and not safe.lower().endswith(".xlsx"):
        raise UploadError("This is an Excel workbook saved with another name. Upload it with its .xlsx name, as "
                          "KDP gives it")
    if safe.lower().endswith(".xlsx"):
        rows, label, file_sha = _workbook_rows(safe, data, sheet)
    else:
        upload = check_text_upload(filename, data, allowed_extensions=("csv", "xlsx"), max_bytes=MAX_REPORT_BYTES)
        file_sha = hashlib.sha256(data).hexdigest()
        label = upload.filename
        try:
            rows = list(csv.reader(io.StringIO(upload.text, newline="")))
        except csv.Error as exc:
            raise ReportError(f"The file could not be read as CSV: {exc}") from None
    return _preview_from_rows(label, file_sha, rows, default_format=default_format,
                              default_marketplace=default_marketplace, today=today)


def _check_workbook(filename: str, data: bytes) -> None:
    if not data:
        raise UploadError("The file is empty")
    if len(data) > MAX_REPORT_BYTES:
        raise UploadError(f"The file is larger than {MAX_REPORT_BYTES // 1024} KB")
    if not xlsx.is_xlsx(data) or not zipfile.is_zipfile(io.BytesIO(data)):
        raise UploadError("The file is named .xlsx but is not an Excel workbook, or it is damaged")


def workbook_sheets(filename: str, data: bytes) -> list[tuple[str, SalesReportKind | None]]:
    """The sheets of a KDP Excel download, each with the report kind its header row shows (None: not a report).

    Lets the owner pick the sheet to import (KDP's monthly download holds several, for example eBook royalty,
    paperback royalty and KENP read).
    """
    _check_workbook(filename, data)
    try:
        sheets = xlsx.read_sheets(data, max_rows=MAX_REPORT_ROWS + 50)
    except xlsx.XlsxError as exc:
        raise ReportError(str(exc)) from None
    out = []
    for sheet in sheets:
        kind = None
        if any(any(c.strip() for c in r) for r in sheet.rows):
            try:
                header = _find_header(sheet.rows)
            except ReportError:
                out.append((sheet.name, None))  # a notes or summary sheet
                continue
            mapping, _ = map_columns(sheet.rows[header])
            fields = set(mapping.values())
            if fields & {"title", "identifier"}:
                try:
                    kind = detect_kind(fields)
                except ReportError:
                    kind = None
        out.append((sheet.name, kind))
    return out


def _workbook_rows(safe: str, data: bytes, sheet: str | None) -> tuple[list[list[str]], str, str]:
    _check_workbook(safe, data)
    try:
        sheets = xlsx.read_sheets(data, max_rows=MAX_REPORT_ROWS + 50)
    except xlsx.XlsxError as exc:
        raise ReportError(str(exc)) from None
    if sheet is None:
        if len(sheets) > 1:
            raise ReportError("The workbook has more than one sheet. Choose the sheet to import")
        chosen = sheets[0]
    else:
        chosen = next((s for s in sheets if s.name == sheet), None)
        if chosen is None:
            raise ReportError(f"The workbook has no sheet named '{sheet}'")
    # Each sheet is its own import: the fingerprint covers the file and the sheet, so importing the eBook sheet
    # does not block the paperback sheet of the same download, and the same sheet cannot be imported twice.
    file_sha = hashlib.sha256(data + b"\x00sheet:" + chosen.name.encode("utf-8")).hexdigest()
    label = f"{safe} [{sanitize_filename(chosen.name, 'sheet')}]"[:200]
    return chosen.rows, label, file_sha


def _preview_from_rows(label: str, file_sha: str, rows: list[list[str]], *,
                       default_format: BookFormat | None, default_marketplace: str | None,
                       today: date | None) -> ReportPreview:
    if not any(any(c.strip() for c in r) for r in rows):
        raise ReportError("The file is empty")
    header_index = _find_header(rows)
    headers = rows[header_index]
    body = rows[header_index + 1:]
    if len(body) > MAX_REPORT_ROWS:
        raise ReportError(f"The file has {len(body):,} rows; the limit is {MAX_REPORT_ROWS:,} per import. "
                          "Split it by month")
    mapping, ignored = map_columns(headers)
    fields = set(mapping.values())
    kind = detect_kind(fields)
    missing = [f for f in KIND_REQUIRED[kind] if f not in fields]
    if "title" not in fields and "identifier" not in fields:
        missing.append("title or ASIN/ISBN")
    if missing:
        raise ReportError("This report needs a column for: " + ", ".join(missing))

    preview = ReportPreview(filename=label, file_sha256=file_sha, kind=kind, header_row=header_index + 1,
                            total_rows=0, column_map=mapping)
    if ignored:
        preview.warnings.append("Ignored columns: " + ", ".join(ignored))
    if header_index:
        preview.warnings.append(f"Skipped {header_index} line(s) above the header row")

    inferred = _infer_format(fields, kind)
    preview.inferred_format = inferred
    fallback = _fallback_format(inferred, default_format)
    if fallback is None and "book_format" not in fields:
        preview.warnings.append("The file has no format column and the format could not be told from its "
                                "columns; lines are saved with an unknown format. Pick a format before "
                                "importing to avoid this")
    if inferred == BookFormat.PAPERBACK and default_format is None:
        preview.warnings.append("Printing-cost column found: lines are treated as paperback. Pick Hardcover "
                                "before importing if this is a hardcover report")
    if default_marketplace is not None:
        default_marketplace = v.normalize_marketplace(default_marketplace)
    if "marketplace" not in fields:
        if default_marketplace is None:
            raise ReportError("The file has no marketplace column. Pick the marketplace before importing")
        preview.warnings.append(f"No marketplace column: every line is counted as {default_marketplace}")

    exact_seen: dict[tuple, int] = {}
    occurrences: Counter = Counter()
    positions = {target: headers.index(header) for header, target in mapping.items()}
    skipped_totals = 0
    for offset, raw in enumerate(body):
        row_number = header_index + 2 + offset
        values = {name: (raw[pos] if pos < len(raw) else "") for name, pos in positions.items()}
        if all(not str(x).strip() for x in values.values()):
            continue
        if _is_total_row(values):
            skipped_totals += 1
            continue
        preview.total_rows += 1
        try:
            line = _parse_row(row_number, kind, values, fallback_format=fallback,
                              default_marketplace=default_marketplace, today=today)
        except ValueError as exc:
            preview.errors.append(RowError(row_number, str(exc)))
            continue
        exact = (tuple(sorted(line.identity().items())), tuple(sorted(line.figures().items(), key=str)))
        if exact in exact_seen:
            preview.errors.append(RowError(
                row_number, f"Same line as row {exact_seen[exact]} (same book, date, type and figures); "
                            "skipped so it is not counted twice"))
            continue
        exact_seen[exact] = row_number
        base = dict(line.identity())
        occurrences[tuple(sorted(base.items()))] += 1
        line.occurrence = occurrences[tuple(sorted(base.items()))]
        line.finish_keys()
        preview.lines.append(line)
    if skipped_totals:
        preview.warnings.append(f"Skipped {skipped_totals} total line(s)")
    repeated = sum(1 for count in occurrences.values() if count > 1)
    if repeated:
        preview.warnings.append(f"{repeated} book/date/type combination(s) appear on more than one line with "
                                "different figures; each line is kept separately")
    unknown_royalty = sum(1 for x in preview.lines if kind == SalesReportKind.ROYALTY and x.royalty_micros is None)
    if unknown_royalty:
        preview.warnings.append(f"{unknown_royalty} line(s) have no royalty figure; they stay unknown, not zero")
    no_currency = sum(1 for x in preview.lines if x.royalty_micros is not None and x.currency is None)
    if no_currency:
        preview.warnings.append(f"{no_currency} line(s) have a royalty but no currency (unknown marketplace); "
                                "they are left out of money totals")
    if preview.total_rows == 0:
        preview.warnings.append("The file has a header row but no data rows")
    return preview


def _parse_row(row_number: int, kind: SalesReportKind, values: dict[str, str], *,
               fallback_format: BookFormat | None, default_marketplace: str | None,
               today: date | None) -> SalesLine:
    def field_value(name: str, reader, label: str):
        if name not in values:
            return None
        try:
            return reader(values[name])
        except ValueError as exc:
            raise ValueError(f"{label}: {exc}") from None

    period = field_value("date", lambda x: v.parse_period(x, today=today), "Date")
    if period is None:
        raise ValueError("Date: missing")
    title = (values.get("title") or "").strip() or None
    identifier = field_value("identifier", v.normalize_identifier, "ASIN/ISBN")
    if title is None and identifier is None:
        raise ValueError("No title and no ASIN/ISBN")
    if title and len(title) > 500:
        raise ValueError("Title: longer than 500 characters")
    marketplace = field_value("marketplace", v.normalize_marketplace, "Marketplace") or default_marketplace
    if marketplace is None:
        raise ValueError("Marketplace: missing")
    if "book_format" in values and not v.is_blank(values["book_format"]):
        book_format = field_value("book_format", _format_from_text, "Format")
    else:
        book_format = fallback_format
    currency = field_value("currency", v.normalize_currency, "Currency") or v.currency_for(marketplace)
    if (currency and marketplace in v.MARKETPLACE_CURRENCY and "currency" in values
            and not v.is_blank(values["currency"]) and currency != v.currency_for(marketplace)):
        raise ValueError(f"Currency: {currency} does not match {marketplace} ({v.currency_for(marketplace)})")
    author = (values.get("author") or "").strip()[:300] or None
    line = SalesLine(
        row=row_number, kind=kind, period_start=period[0], period_end=period[1],
        granularity=PeriodGranularity(period[2]), title=title, author=author, identifier=identifier,
        marketplace=marketplace, book_format=book_format, currency=currency,
    )
    if kind == SalesReportKind.ROYALTY:
        line.royalty_type = ((values.get("royalty_type") or "").strip() or None)
        line.transaction_type = ((values.get("transaction_type") or "").strip() or None)
        line.units_sold = field_value("units_sold", v.parse_int, "Units sold")
        line.units_refunded = field_value("units_refunded", v.parse_int, "Units refunded")
        line.net_units = field_value("net_units", lambda x: v.parse_int(x, allow_negative=True), "Net units")
        line.list_price_micros = field_value("list_price", lambda x: v.parse_money_micros(x, allow_negative=False),
                                             "List price")
        line.offer_price_micros = field_value("offer_price",
                                              lambda x: v.parse_money_micros(x, allow_negative=False), "Offer price")
        line.delivery_cost_micros = field_value("delivery_cost",
                                                lambda x: v.parse_money_micros(x, allow_negative=False),
                                                "Delivery cost")
        line.manufacturing_cost_micros = field_value(
            "manufacturing_cost", lambda x: v.parse_money_micros(x, allow_negative=False), "Printing cost")
        line.royalty_micros = field_value("royalty", v.parse_money_micros, "Royalty")
        if (line.units_sold is not None and line.units_refunded is not None and line.net_units is not None
                and line.units_sold - line.units_refunded != line.net_units):
            raise ValueError(f"Units: {line.units_sold} sold minus {line.units_refunded} refunded is not "
                             f"{line.net_units} net")
        if all(getattr(line, n) is None for n in ("units_sold", "units_refunded", "net_units", "royalty_micros")):
            raise ValueError("No units and no royalty on this line")
    elif kind == SalesReportKind.KENP:
        line.kenp_pages = field_value("kenp_pages", v.parse_int, "KENP pages read")
        if line.kenp_pages is None:
            raise ValueError("KENP pages read: missing")
        if line.book_format not in (None, BookFormat.KINDLE):
            raise ValueError("KENP pages are only read on Kindle eBooks")
        line.book_format = BookFormat.KINDLE
    else:
        line.units_ordered = field_value("units_ordered", lambda x: v.parse_int(x, allow_negative=True),
                                         "Units ordered")
        line.free_units = field_value("free_units", v.parse_int, "Free units")
        if line.units_ordered is None and line.free_units is None:
            raise ValueError("Units ordered: missing")
    return line


TEMPLATE_HEADERS: dict[SalesReportKind, tuple[str, ...]] = {
    SalesReportKind.ROYALTY: ("Royalty Date", "Title", "Author Name", "ASIN/ISBN", "Marketplace", "Format",
                              "Royalty Type", "Transaction Type", "Units Sold", "Units Refunded", "Net Units Sold",
                              "Avg. List Price without tax", "Avg. Offer Price without tax", "Avg. Delivery Cost",
                              "Avg. Manufacturing Cost", "Royalty", "Currency"),
    SalesReportKind.KENP: ("Date", "Title", "Author Name", "ASIN", "Marketplace",
                           "Kindle Edition Normalized Pages (KENP) Read"),
    SalesReportKind.ORDERS: ("Date", "Title", "Author Name", "ASIN/ISBN", "Marketplace", "Format", "Paid Units",
                             "Free Units"),
}


def template_csv(kind: SalesReportKind) -> str:
    out = io.StringIO()
    csv.writer(out, lineterminator="\n").writerow(TEMPLATE_HEADERS[kind])
    return out.getvalue()


__all__ = [
    "COLUMN_ALIASES", "ReportError", "ReportPreview", "RowError", "SalesLine", "map_columns", "detect_kind",
    "parse_sales_report", "template_csv", "workbook_sheets", "MAX_REPORT_BYTES", "MAX_REPORT_ROWS",
]
