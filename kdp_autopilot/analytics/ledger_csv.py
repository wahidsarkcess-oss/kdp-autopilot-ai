"""CSV import of expenses and royalty payments (pure: validation only, no database).

Expenses: ``date``, ``amount`` and ``category`` are needed; ``currency``
(default USD), ``book`` (project title or ID), ``description`` and ``vendor``
are optional. Unknown categories become OTHER with a warning.

Payments (finalized royalties KDP paid): ``royalty month`` (the month the
sales happened), ``marketplace`` and ``amount`` are needed; ``currency``
(otherwise the marketplace's), ``payment date`` and ``reference`` are optional.
KDP's own payment report layout was not checked against the live site; rename
its columns to these names if they differ.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from dataclasses import dataclass, field
from datetime import date

from kdp_autopilot.analytics import values as v
from kdp_autopilot.analytics.kdp_reports import RowError, normalize_header
from kdp_autopilot.domain.enums import ExpenseCategory
from kdp_autopilot.files import check_text_upload

MAX_LEDGER_BYTES = 2 * 1024 * 1024
MAX_LEDGER_ROWS = 5000


class LedgerError(ValueError):
    """The whole file was refused."""


EXPENSE_ALIASES = {
    "date": ("date", "spent_on", "expense_date", "paid_date", "transaction_date"),
    "amount": ("amount", "cost", "spend", "total", "amount_usd", "price"),
    "currency": ("currency", "currency_code"),
    "category": ("category", "type", "expense_type"),
    "book": ("book", "project", "book_title", "title", "project_id"),
    "description": ("description", "details", "item", "memo", "note", "notes"),
    "vendor": ("vendor", "payee", "supplier", "paid_to"),
}
PAYMENT_ALIASES = {
    "royalty_month": ("royalty_month", "royalty_period", "sales_period", "accrual_period", "period", "month",
                      "sales_month"),
    "marketplace": ("marketplace", "store"),
    "amount": ("amount", "payment_amount", "royalty_paid", "paid_amount", "amount_paid", "payment"),
    "currency": ("currency", "payment_currency", "currency_code"),
    "paid_on": ("payment_date", "paid_on", "date_paid", "paid_date"),
    "reference": ("reference", "payment_reference", "payment_id", "reference_number"),
}

_CATEGORY_WORDS = {
    "ads": ExpenseCategory.ADVERTISING, "advert": ExpenseCategory.ADVERTISING, "advertising": ExpenseCategory.ADVERTISING,
    "amazon_ads": ExpenseCategory.ADVERTISING, "ppc": ExpenseCategory.ADVERTISING,
    "cover": ExpenseCategory.COVER_DESIGN, "cover_design": ExpenseCategory.COVER_DESIGN,
    "editing": ExpenseCategory.EDITING, "proofreading": ExpenseCategory.EDITING, "editor": ExpenseCategory.EDITING,
    "illustration": ExpenseCategory.ILLUSTRATION, "images": ExpenseCategory.ILLUSTRATION,
    "isbn": ExpenseCategory.ISBN, "isbns": ExpenseCategory.ISBN,
    "author_copies": ExpenseCategory.AUTHOR_COPIES, "proof_copies": ExpenseCategory.AUTHOR_COPIES,
    "proofs": ExpenseCategory.AUTHOR_COPIES, "software": ExpenseCategory.SOFTWARE, "tools": ExpenseCategory.SOFTWARE,
    "marketing": ExpenseCategory.MARKETING, "promotion": ExpenseCategory.MARKETING, "other": ExpenseCategory.OTHER,
}


def category_from_text(text: str) -> ExpenseCategory | None:
    key = normalize_header(text)
    if not key:
        return None
    upper = key.upper()
    if upper in ExpenseCategory.__members__:
        return ExpenseCategory[upper]
    return _CATEGORY_WORDS.get(key)


def fingerprint(data: dict) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def expense_fingerprint(spent_on: date, amount_micros: int, currency: str, category: ExpenseCategory,
                        project_id: str | None, description: str, vendor: str | None) -> str:
    return fingerprint({"date": spent_on.isoformat(), "amount": amount_micros, "currency": currency,
                        "category": category.value, "project": project_id or "",
                        "description": " ".join(description.lower().split()),
                        "vendor": " ".join((vendor or "").lower().split())})


def payment_fingerprint(royalty_month: date, marketplace: str, currency: str, amount_micros: int,
                        paid_on: date | None, reference: str | None) -> str:
    return fingerprint({"month": royalty_month.isoformat(), "marketplace": marketplace, "currency": currency,
                        "amount": amount_micros, "paid_on": paid_on.isoformat() if paid_on else "",
                        "reference": (reference or "").strip().lower()})


@dataclass
class ExpenseRow:
    row: int
    spent_on: date
    amount_micros: int
    currency: str
    category: ExpenseCategory
    book: str | None  # as written; the service resolves it to a project
    description: str
    vendor: str | None


@dataclass
class PaymentRow:
    row: int
    royalty_month: date
    marketplace: str
    currency: str
    amount_micros: int
    paid_on: date | None
    reference: str | None


@dataclass
class LedgerPreview:
    filename: str
    total_rows: int = 0
    rows: list = field(default_factory=list)
    errors: list[RowError] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _read(filename: str, data: bytes, aliases: dict[str, tuple[str, ...]], required: tuple[str, ...]
          ) -> tuple[LedgerPreview, list[tuple[int, dict[str, str]]]]:
    upload = check_text_upload(filename, data, allowed_extensions=("csv",), max_bytes=MAX_LEDGER_BYTES)
    try:
        rows = list(csv.reader(io.StringIO(upload.text, newline="")))
    except csv.Error as exc:
        raise LedgerError(f"The file could not be read as CSV: {exc}") from None
    if not rows:
        raise LedgerError("The file is empty")
    lookup = {alias: name for name, names in aliases.items() for alias in names}
    positions: dict[str, int] = {}
    ignored = []
    for index, header in enumerate(rows[0]):
        name = lookup.get(normalize_header(header))
        if name is None:
            if header.strip():
                ignored.append(header)
            continue
        if name in positions:
            raise LedgerError(f"Two columns mean '{name}'. Keep only one")
        positions[name] = index
    missing = [r for r in required if r not in positions]
    if missing:
        raise LedgerError("The file needs a column for: " + ", ".join(missing))
    if len(rows) - 1 > MAX_LEDGER_ROWS:
        raise LedgerError(f"The file has more than {MAX_LEDGER_ROWS:,} rows")
    preview = LedgerPreview(filename=upload.filename)
    if ignored:
        preview.warnings.append("Ignored columns: " + ", ".join(ignored))
    records = []
    for offset, raw in enumerate(rows[1:]):
        values = {name: (raw[pos] if pos < len(raw) else "").strip() for name, pos in positions.items()}
        if not any(values.values()):
            continue
        records.append((offset + 2, values))
    preview.total_rows = len(records)
    return preview, records


def parse_expenses_csv(filename: str, data: bytes, *, today: date | None = None) -> LedgerPreview:
    preview, records = _read(filename, data, EXPENSE_ALIASES, ("date", "amount", "category"))
    seen: dict[tuple, int] = {}
    for row, values in records:
        try:
            period = v.parse_period(values["date"], today=today)
            if period is None:
                raise ValueError("Date: missing")
            if period[2] != "DAY":
                raise ValueError("Date: give the day the money was spent")
            amount = v.parse_money_micros(values["amount"], allow_negative=False)
            if not amount:
                raise ValueError("Amount: missing or zero")
            currency = v.normalize_currency(values.get("currency")) or v.PRIMARY_CURRENCY
            category = category_from_text(values["category"])
            if category is None:
                if not values["category"]:
                    raise ValueError("Category: missing")
                preview.warnings.append(f"Row {row}: category '{values['category']}' is not known; saved as Other")
                category = ExpenseCategory.OTHER
            description = values.get("description") or values["category"]
            if len(description) > 500:
                raise ValueError("Description: longer than 500 characters")
            vendor = (values.get("vendor") or "")[:200] or None
        except ValueError as exc:
            preview.errors.append(RowError(row, str(exc)))
            continue
        item = ExpenseRow(row, period[0], amount, currency, category, values.get("book") or None, description, vendor)
        key = (item.spent_on, item.amount_micros, item.currency, item.category, (item.book or "").lower(),
               item.description.lower(), (item.vendor or "").lower())
        if key in seen:
            preview.warnings.append(f"Row {row} repeats row {seen[key]} exactly; both are kept as two expenses")
        seen.setdefault(key, row)
        preview.rows.append(item)
    return preview


def parse_payments_csv(filename: str, data: bytes, *, today: date | None = None) -> LedgerPreview:
    preview, records = _read(filename, data, PAYMENT_ALIASES, ("royalty_month", "marketplace", "amount"))
    for row, values in records:
        try:
            period = v.parse_period(values["royalty_month"], today=today)
            if period is None:
                raise ValueError("Royalty month: missing")
            marketplace = v.normalize_marketplace(values["marketplace"])
            if marketplace is None:
                raise ValueError("Marketplace: missing")
            amount = v.parse_money_micros(values["amount"])
            if amount is None:
                raise ValueError("Amount: missing")
            currency = v.normalize_currency(values.get("currency")) or v.currency_for(marketplace)
            if currency is None:
                raise ValueError("Currency: missing and not known for this marketplace")
            paid = v.parse_period(values.get("paid_on"), today=today) if values.get("paid_on") else None
            if paid and paid[2] != "DAY":
                raise ValueError("Payment date: give the day")
            reference = (values.get("reference") or "")[:200] or None
            if re.search(r"\d{8,}", reference or "") and len(re.sub(r"\D", "", reference or "")) >= 12:
                raise ValueError("Reference: looks like a bank account or card number; leave it out")
        except ValueError as exc:
            preview.errors.append(RowError(row, str(exc)))
            continue
        preview.rows.append(PaymentRow(row, v.month_start(period[0]), marketplace, currency, amount,
                                       paid[0] if paid else None, reference))
    return preview


def expense_template_csv() -> str:
    return "date,amount,currency,category,book,description,vendor\n"


def payment_template_csv() -> str:
    return "royalty_month,marketplace,amount,currency,payment_date,reference\n"
