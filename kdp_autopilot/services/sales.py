"""Phase 7 sales service: report imports, duplicate handling, book links, KENP rates, payments and expenses.

How duplicates are kept out
---------------------------
* The same file (by SHA-256) cannot be imported while an earlier import of it is active.
* Every line has a ``line_key`` (report kind, period, book, marketplace, format,
  royalty and transaction type, occurrence). When an active import already
  holds a line with that key:
  - same figures: the new line is a **duplicate** and does not count;
  - different figures: a **conflict**. The owner chooses to use the newer
    figures (``USE_NEW``) or keep the ones already counted (``KEEP_EXISTING``).
    Without a choice the import is refused, so nothing is added twice.
* Exactly one line counts for each key: the one with the highest precedence
  among active imports (see ``SalesRecord``). Withdrawing an import lets the
  line it replaced count again.

Nothing here contacts Amazon or KDP; reports are files the owner downloads and uploads.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from decimal import Decimal

import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from kdp_autopilot.analytics import values as v
from kdp_autopilot.analytics.kdp_reports import ReportPreview, SalesLine
from kdp_autopilot.analytics.ledger_csv import LedgerPreview, expense_fingerprint, payment_fingerprint
from kdp_autopilot.db.models import (
    ColoringBook,
    ColoringListing,
    ColoringPublication,
    MakerIdentifier,
    Expense,
    KenpRate,
    ListingVersion,
    Niche,
    Project,
    Publication,
    RoyaltyPayment,
    SalesIdentifier,
    SalesImport,
    SalesRecord,
)
from kdp_autopilot.domain.enums import (
    EntrySource,
    ExpenseCategory,
    PeriodGranularity,
    SalesImportStatus,
    SalesReportKind,
)
from kdp_autopilot.makers.kinds import PAGE_KINDS, TRACING, get_kind
from kdp_autopilot.services.audit import record_audit

OWNER = "owner"
USE_NEW = "USE_NEW"
KEEP_EXISTING = "KEEP_EXISTING"
CONFLICT_POLICIES = (USE_NEW, KEEP_EXISTING)


class SalesError(ValueError):
    pass


class DuplicateEntryError(SalesError):
    """An entry with the same details already exists."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


# --- report import ----------------------------------------------------------------------------

def counting_records(session: Session, kinds: tuple[SalesReportKind, ...] | None = None) -> list[SalesRecord]:
    """The one line that counts for each line key, from active imports."""
    stmt = (select(SalesRecord).join(SalesImport, SalesRecord.import_id == SalesImport.id)
            .where(SalesImport.status == SalesImportStatus.ACTIVE)
            .order_by(SalesRecord.line_key, SalesRecord.precedence.desc()))
    if kinds:
        stmt = stmt.where(SalesRecord.kind.in_(kinds))
    chosen: dict[str, SalesRecord] = {}
    for record in session.scalars(stmt):
        chosen.setdefault(record.line_key, record)
    return list(chosen.values())


def _counting_by_key(session: Session, keys: set[str]) -> dict[str, SalesRecord]:
    found: dict[str, SalesRecord] = {}
    key_list = list(keys)
    for start in range(0, len(key_list), 500):
        chunk = key_list[start:start + 500]
        stmt = (select(SalesRecord).join(SalesImport, SalesRecord.import_id == SalesImport.id)
                .where(SalesImport.status == SalesImportStatus.ACTIVE, SalesRecord.line_key.in_(chunk))
                .order_by(SalesRecord.precedence.desc()))
        for record in session.scalars(stmt):
            found.setdefault(record.line_key, record)
    return found


@dataclass
class ImportPlan:
    """What an import would do, shown to the owner before anything is saved."""

    new: list[SalesLine] = field(default_factory=list)
    duplicates: list[SalesLine] = field(default_factory=list)
    conflicts: list[tuple[SalesLine, SalesRecord]] = field(default_factory=list)
    same_file_import: SalesImport | None = None
    overlap_notes: list[str] = field(default_factory=list)

    @property
    def can_import(self) -> bool:
        return self.same_file_import is None and bool(self.new or self.conflicts)


def plan_import(session: Session, preview: ReportPreview) -> ImportPlan:
    plan = ImportPlan()
    plan.same_file_import = session.scalar(select(SalesImport).where(
        SalesImport.file_sha256 == preview.file_sha256, SalesImport.status == SalesImportStatus.ACTIVE))
    existing = _counting_by_key(session, {line.line_key for line in preview.lines})
    for line in preview.lines:
        record = existing.get(line.line_key)
        if record is None:
            plan.new.append(line)
        elif record.value_hash == line.value_hash:
            plan.duplicates.append(line)
        else:
            plan.conflicts.append((line, record))
    plan.overlap_notes = _granularity_overlap(session, preview)
    return plan


def _granularity_overlap(session: Session, preview: ReportPreview) -> list[str]:
    """Day lines and month lines for the same month are both kept; reports use the month lines then."""
    months_new = {(line.kind, v.month_start(line.period_start), line.granularity) for line in preview.lines}
    notes = []
    kinds = {k for k, _, _ in months_new}
    for kind in kinds:
        new_day = {m for k, m, g in months_new if k == kind and g == PeriodGranularity.DAY}
        new_month = {m for k, m, g in months_new if k == kind and g == PeriodGranularity.MONTH}
        stored = session.execute(
            select(SalesRecord.period_start, SalesRecord.granularity).join(SalesImport)
            .where(SalesImport.status == SalesImportStatus.ACTIVE, SalesRecord.kind == kind).distinct()).all()
        old_day = {v.month_start(p) for p, g in stored if g == PeriodGranularity.DAY}
        old_month = {v.month_start(p) for p, g in stored if g == PeriodGranularity.MONTH}
        both = sorted((new_day & old_month) | (new_month & old_day) | (new_day & new_month))
        if both:
            months = ", ".join(m.strftime("%b %Y") for m in both)
            notes.append(f"{kind.value}: daily and monthly lines both exist for {months}. Monthly totals use the "
                         "monthly lines for those books and months, so nothing is counted twice; daily charts "
                         "use the daily lines")
    return notes


def commit_import(session: Session, preview: ReportPreview, *, conflict_policy: str | None = None,
                  actor: str = OWNER) -> SalesImport:
    plan = plan_import(session, preview)
    if plan.same_file_import is not None:
        raise SalesError(f"This exact file was already imported on "
                         f"{plan.same_file_import.imported_at:%Y-%m-%d %H:%M} UTC (import "
                         f"#{plan.same_file_import.id}). Withdraw that import first if you want to import it again")
    if not preview.lines:
        raise SalesError("The file has no valid lines to import")
    if plan.conflicts and conflict_policy not in CONFLICT_POLICIES:
        raise SalesError(f"{len(plan.conflicts)} line(s) already have different figures from an earlier report. "
                         "Choose whether to use the newer figures or keep the ones already counted")
    period = preview.period_range
    row = SalesImport(
        filename=preview.filename[:200], file_sha256=preview.file_sha256, report_kind=preview.kind,
        period_start=period[0] if period else None, period_end=period[1] if period else None,
        rows_in_file=preview.total_rows, added_count=len(plan.new), duplicate_count=len(plan.duplicates),
        replaced_count=len(plan.conflicts) if conflict_policy == USE_NEW else 0,
        kept_older_count=len(plan.conflicts) if conflict_policy == KEEP_EXISTING else 0,
        error_count=len(preview.errors), column_map_json=json.dumps(preview.column_map, sort_keys=True),
        warnings_json=json.dumps(preview.warnings + plan.overlap_notes),
        errors_json=json.dumps([{"row": e.row, "message": e.message} for e in preview.errors[:500]]),
        imported_by=actor,
    )
    session.add(row)
    session.flush()
    use_new = conflict_policy == USE_NEW
    counted = {id(x) for x in plan.new} | ({id(x) for x, _ in plan.conflicts} if use_new else set())
    for line in preview.lines:
        session.add(_record(row.id, line, precedence=row.id if id(line) in counted else -row.id))
    record_audit(session, "sales_report_imported", actor=actor, entity_type="sales_import", entity_id=str(row.id),
                 details={"file": row.filename, "sha256": row.file_sha256, "kind": row.report_kind.value,
                          "added": row.added_count, "duplicates": row.duplicate_count,
                          "replaced": row.replaced_count, "kept_older": row.kept_older_count,
                          "errors": row.error_count})
    session.flush()
    return row


def _record(import_id: int, line: SalesLine, *, precedence: int) -> SalesRecord:
    return SalesRecord(
        import_id=import_id, source_row=line.row, kind=line.kind, line_key=line.line_key, value_hash=line.value_hash,
        period_start=line.period_start, period_end=line.period_end, granularity=line.granularity, title=line.title,
        author=line.author, identifier=line.identifier, marketplace=line.marketplace, book_format=line.book_format,
        royalty_type=line.royalty_type, transaction_type=line.transaction_type, units_sold=line.units_sold,
        units_refunded=line.units_refunded, net_units=line.net_units, units_ordered=line.units_ordered,
        free_units=line.free_units, kenp_pages=line.kenp_pages, list_price_micros=line.list_price_micros,
        offer_price_micros=line.offer_price_micros, delivery_cost_micros=line.delivery_cost_micros,
        manufacturing_cost_micros=line.manufacturing_cost_micros, royalty_micros=line.royalty_micros,
        currency=line.currency, precedence=precedence,
    )


def withdraw_import(session: Session, import_id: int, reason: str, *, actor: str = OWNER) -> SalesImport:
    row = session.get(SalesImport, import_id)
    if row is None:
        raise SalesError("This import does not exist")
    if row.status == SalesImportStatus.WITHDRAWN:
        raise SalesError("This import was already withdrawn")
    reason = (reason or "").strip()
    if len(reason) < 3:
        raise SalesError("Write why you are withdrawing this import")
    row.status = SalesImportStatus.WITHDRAWN
    row.withdrawn_at = _now()
    row.withdrawn_reason = reason[:1000]
    record_audit(session, "sales_import_withdrawn", actor=actor, entity_type="sales_import", entity_id=str(row.id),
                 details={"reason": row.withdrawn_reason})
    session.flush()
    return row


def list_imports(session: Session) -> list[SalesImport]:
    return list(session.scalars(select(SalesImport).order_by(SalesImport.imported_at.desc(), SalesImport.id.desc())))


def import_line_counts(session: Session, import_id: int) -> dict[str, int]:
    """How many of an import's lines count now (others are duplicates, kept-older or replaced since)."""
    total = list(session.scalars(select(SalesRecord.line_key).where(SalesRecord.import_id == import_id)))
    row = session.get(SalesImport, import_id)
    if row is None or row.status != SalesImportStatus.ACTIVE:
        return {"lines": len(total), "counting": 0}
    winners = _counting_by_key(session, set(total))
    counting = sum(1 for r in winners.values() if r.import_id == import_id)
    return {"lines": len(total), "counting": counting}


# --- linking report lines to book projects -----------------------------------------------------

# Books made on the Coloring book, Puzzle book and Journal and planner pages are not book projects. In the
# sales data they are named "maker:<book id>" where a project id would go, so their lines count for that book.
MAKER_PREFIX = "maker:"
MADE_NICHES = {"coloring": "Coloring books", "puzzle": "Puzzle books", "journal": "Journals and planners",
               TRACING: "Tracing books",
               **{kind: get_kind(kind).plural for kind in PAGE_KINDS}}
MADE_LABELS = {"coloring": "Coloring book", "puzzle": "Puzzle book", "journal": "Journal",
               TRACING: "Tracing book",
               **{kind: get_kind(kind).label for kind in PAGE_KINDS}}


def maker_key(book_id: str) -> str:
    return MAKER_PREFIX + book_id


def is_maker_key(key: str | None) -> bool:
    return bool(key) and key.startswith(MAKER_PREFIX)


@dataclass(frozen=True)
class BookLink:
    project_id: str  # a book project id, or "maker:<id>" for a coloring book, puzzle book or journal
    how: str  # "your link", "ASIN recorded in Publishing Manager", "ISBN in the KDP listing"


def book_links(session: Session) -> dict[str, BookLink]:
    """Identifier -> project, worked out now (so a later ASIN or link applies to old imports too)."""
    links: dict[str, BookLink] = {}
    for listing in session.scalars(select(ListingVersion).order_by(ListingVersion.id)):
        try:
            isbn = json.loads(listing.data_json).get("paperback_isbn")
        except (ValueError, AttributeError):
            isbn = None
        if isbn:
            try:
                key = v.normalize_identifier(isbn)
            except ValueError:
                continue
            links[key] = BookLink(listing.project_id, "ISBN in the KDP listing")
    for made in session.scalars(select(ColoringListing).order_by(ColoringListing.id)):
        try:
            isbn = json.loads(made.data_json).get("paperback_isbn")
            key = v.normalize_identifier(isbn) if isbn else None
        except (ValueError, AttributeError):
            key = None
        if key:
            links[key] = BookLink(maker_key(made.book_id), "ISBN in the KDP listing")
    for pub in session.scalars(select(Publication).where(Publication.asin.is_not(None))):
        links[pub.asin.upper()] = BookLink(pub.project_id, "ASIN recorded in Publishing Manager")
    for made_pub in session.scalars(select(ColoringPublication).where(ColoringPublication.asin.is_not(None))):
        links[made_pub.asin.upper()] = BookLink(maker_key(made_pub.book_id), "ASIN recorded in Publishing Manager")
    for link in session.scalars(select(SalesIdentifier)):
        links[link.identifier] = BookLink(link.project_id, "your link")
    for made_link in session.scalars(select(MakerIdentifier)):
        links[made_link.identifier] = BookLink(maker_key(made_link.book_id), "your link")
    return links


def link_identifier(session: Session, identifier: str, project_id: str, *, actor: str = OWNER) -> SalesIdentifier:
    try:
        key = v.normalize_identifier(identifier)
    except ValueError as exc:
        raise SalesError(str(exc)) from None
    if key is None:
        raise SalesError("Enter an ASIN or ISBN")
    pub = session.scalar(select(Publication).where(Publication.asin == key))
    made_pub = session.scalar(select(ColoringPublication).where(ColoringPublication.asin == key))
    if is_maker_key(project_id):
        return _link_made_book(session, key, project_id[len(MAKER_PREFIX):], pub, made_pub, actor)
    if session.get(Project, project_id) is None:
        raise SalesError("This book project does not exist")
    if (pub is not None and pub.project_id != project_id) or made_pub is not None:
        raise SalesError("This ASIN is recorded for another of your books in Publishing Manager")
    for old in session.scalars(select(MakerIdentifier).where(MakerIdentifier.identifier == key)):
        session.delete(old)  # one identifier has one book
    row = session.scalar(select(SalesIdentifier).where(SalesIdentifier.identifier == key))
    if row is None:
        row = SalesIdentifier(identifier=key, project_id=project_id, created_by=actor)
        session.add(row)
    else:
        row.project_id = project_id
    record_audit(session, "sales_identifier_linked", actor=actor, entity_type="project", entity_id=project_id,
                 details={"identifier": key})
    session.flush()
    return row


def _link_made_book(session: Session, key: str, book_id: str, pub, made_pub, actor: str) -> MakerIdentifier:
    book = session.get(ColoringBook, book_id)
    if book is None:
        raise SalesError("This book does not exist")
    if pub is not None or (made_pub is not None and made_pub.book_id != book_id):
        raise SalesError("This ASIN is recorded for another of your books in Publishing Manager")
    for old in session.scalars(select(SalesIdentifier).where(SalesIdentifier.identifier == key)):
        session.delete(old)  # one identifier has one book
    row = session.scalar(select(MakerIdentifier).where(MakerIdentifier.identifier == key))
    if row is None:
        row = MakerIdentifier(identifier=key, book_id=book_id, created_by=actor)
        session.add(row)
    else:
        row.book_id = book_id
    record_audit(session, "sales_identifier_linked", actor=actor, entity_type="coloring_book", entity_id=book_id,
                 details={"identifier": key})
    session.flush()
    return row


def unlink_identifier(session: Session, identifier: str, *, actor: str = OWNER) -> None:
    made = session.scalar(select(MakerIdentifier).where(MakerIdentifier.identifier == identifier))
    if made is not None:
        record_audit(session, "sales_identifier_unlinked", actor=actor, entity_type="coloring_book",
                     entity_id=made.book_id, details={"identifier": identifier})
        session.delete(made)
        session.flush()
        return
    row = session.scalar(select(SalesIdentifier).where(SalesIdentifier.identifier == identifier))
    if row is None:
        raise SalesError("There is no link for this ASIN or ISBN")
    record_audit(session, "sales_identifier_unlinked", actor=actor, entity_type="project", entity_id=row.project_id,
                 details={"identifier": identifier})
    session.delete(row)
    session.flush()


def own_links(session: Session) -> list[str]:
    return sorted(set(session.scalars(select(SalesIdentifier.identifier)))
                  | set(session.scalars(select(MakerIdentifier.identifier))))


def unlinked_identifiers(session: Session) -> list[dict]:
    links = book_links(session)
    seen: dict[str, dict] = {}
    for record in counting_records(session):
        key = record.identifier
        if key is None or key in links:
            continue
        item = seen.setdefault(key, {"identifier": key, "title": record.title, "lines": 0})
        item["lines"] += 1
    return sorted(seen.values(), key=lambda x: -x["lines"])


# --- KENP rates --------------------------------------------------------------------------------

def set_kenp_rate(session: Session, month: date, marketplace: str, rate: Decimal | str | float, *,
                  note: str | None = None, actor: str = OWNER) -> KenpRate:
    market = v.normalize_marketplace(marketplace)
    if market is None:
        raise SalesError("Pick a marketplace")
    currency = v.currency_for(market)
    if currency is None:
        raise SalesError("This marketplace's currency is not known")
    try:
        amount = v.parse_decimal(str(rate))
    except ValueError as exc:
        raise SalesError(f"Rate: {exc}") from None
    if amount is None or amount <= 0:
        raise SalesError("The rate must be above zero")
    if amount >= Decimal("0.1"):
        raise SalesError("That rate looks too high for one page; KDP's per-page rate is a fraction of a cent "
                         "(for example 0.0045)")
    micros = v.to_micros(amount)
    if micros == 0:
        raise SalesError("Enter the rate with up to 6 decimal places")
    start = v.month_start(month)
    row = session.scalar(select(KenpRate).where(KenpRate.month == start, KenpRate.marketplace == market))
    if row is None:
        row = KenpRate(month=start, marketplace=market, currency=currency, rate_micros_per_page=micros, note=note)
        session.add(row)
    else:
        row.rate_micros_per_page = micros
        row.note = note
    record_audit(session, "kenp_rate_set", actor=actor, entity_type="kenp_rate",
                 details={"month": start.isoformat(), "marketplace": market, "rate": str(amount)})
    session.flush()
    return row


def delete_kenp_rate(session: Session, rate_id: int, *, actor: str = OWNER) -> None:
    row = session.get(KenpRate, rate_id)
    if row is None:
        raise SalesError("This rate does not exist")
    record_audit(session, "kenp_rate_deleted", actor=actor, entity_type="kenp_rate",
                 details={"month": row.month.isoformat(), "marketplace": row.marketplace})
    session.delete(row)
    session.flush()


def kenp_rates(session: Session) -> list[KenpRate]:
    return list(session.scalars(select(KenpRate).order_by(KenpRate.month.desc(), KenpRate.marketplace)))


# --- royalty payments (paid) ----------------------------------------------------------------------

def add_payment(session: Session, *, royalty_month: date, marketplace: str, amount: Decimal | str | float,
                currency: str | None = None, paid_on: date | None = None, reference: str | None = None,
                note: str | None = None, source: EntrySource = EntrySource.MANUAL, actor: str = OWNER,
                today: date | None = None) -> RoyaltyPayment:
    market = v.normalize_marketplace(marketplace)
    if market is None:
        raise SalesError("Pick a marketplace")
    try:
        micros = v.parse_money_micros(str(amount))
        code = v.normalize_currency(currency) or v.currency_for(market)
    except ValueError as exc:
        raise SalesError(str(exc)) from None
    if micros is None:
        raise SalesError("Enter the amount paid")
    if code is None:
        raise SalesError("Enter the currency")
    today = today or date.today()
    month = v.month_start(royalty_month)
    if month > today:
        raise SalesError("The royalty month is in the future")
    if paid_on and paid_on > today:
        raise SalesError("The payment date is in the future")
    reference = (reference or "").strip()[:200] or None
    fp = payment_fingerprint(month, market, code, micros, paid_on, reference)
    if session.scalar(select(RoyaltyPayment.id).where(RoyaltyPayment.fingerprint == fp)) is not None:
        raise DuplicateEntryError("This payment is already recorded")
    row = RoyaltyPayment(royalty_month=month, marketplace=market, currency=code, amount_micros=micros,
                         paid_on=paid_on, reference=reference, note=(note or "").strip() or None, source=source,
                         fingerprint=fp, created_by=actor)
    session.add(row)
    session.flush()
    record_audit(session, "royalty_payment_added", actor=actor, entity_type="royalty_payment", entity_id=str(row.id),
                 details={"month": month.isoformat(), "marketplace": market, "currency": code,
                          "amount": str(v.micros_to_decimal(micros)), "source": source.value})
    return row


def import_payments(session: Session, preview: LedgerPreview, *, actor: str = OWNER) -> dict[str, int]:
    added = duplicates = 0
    for item in preview.rows:
        try:
            add_payment(session, royalty_month=item.royalty_month, marketplace=item.marketplace,
                        amount=str(v.micros_to_decimal(item.amount_micros)), currency=item.currency,
                        paid_on=item.paid_on, reference=item.reference, source=EntrySource.CSV_IMPORT, actor=actor)
            added += 1
        except DuplicateEntryError:
            duplicates += 1
    record_audit(session, "royalty_payments_imported", actor=actor, entity_type="royalty_payment",
                 details={"file": preview.filename, "added": added, "duplicates": duplicates,
                          "errors": len(preview.errors)})
    return {"added": added, "duplicates": duplicates, "errors": len(preview.errors)}


def delete_payment(session: Session, payment_id: int, *, actor: str = OWNER) -> None:
    row = session.get(RoyaltyPayment, payment_id)
    if row is None:
        raise SalesError("This payment does not exist")
    record_audit(session, "royalty_payment_deleted", actor=actor, entity_type="royalty_payment",
                 entity_id=str(row.id), details={"month": row.royalty_month.isoformat(), "marketplace": row.marketplace,
                                                 "amount": str(v.micros_to_decimal(row.amount_micros))})
    session.delete(row)
    session.flush()


def payments(session: Session) -> list[RoyaltyPayment]:
    return list(session.scalars(select(RoyaltyPayment).order_by(RoyaltyPayment.royalty_month.desc(),
                                                                 RoyaltyPayment.id.desc())))


# --- expenses -----------------------------------------------------------------------------------

def _expense_values(session: Session, spent_on: date, amount, currency: str | None, category: ExpenseCategory,
                    project_id: str | None, description: str, vendor: str | None, today: date | None):
    try:
        micros = v.parse_money_micros(str(amount), allow_negative=False)
        code = v.normalize_currency(currency) or v.PRIMARY_CURRENCY
    except ValueError as exc:
        raise SalesError(str(exc)) from None
    if not micros:
        raise SalesError("Enter an amount above zero")
    if spent_on > (today or date.today()):
        raise SalesError("The date is in the future")
    if spent_on.year < 2000:
        raise SalesError("The date is too far in the past")
    description = " ".join((description or "").split())
    if not description:
        raise SalesError("Describe the expense")
    if len(description) > 500:
        raise SalesError("The description is longer than 500 characters")
    if project_id is not None and session.get(Project, project_id) is None:
        raise SalesError("This book project does not exist")
    vendor = " ".join((vendor or "").split())[:200] or None
    return micros, code, description, vendor


def add_expense(session: Session, *, spent_on: date, amount, category: ExpenseCategory, description: str,
                currency: str | None = None, project_id: str | None = None, vendor: str | None = None,
                source: EntrySource = EntrySource.MANUAL, allow_duplicate: bool = False, actor: str = OWNER,
                today: date | None = None) -> Expense:
    micros, code, description, vendor = _expense_values(session, spent_on, amount, currency, category, project_id,
                                                         description, vendor, today)
    fp = expense_fingerprint(spent_on, micros, code, category, project_id, description, vendor)
    if not allow_duplicate and session.scalar(select(Expense.id).where(Expense.fingerprint == fp)) is not None:
        raise DuplicateEntryError("An expense with the same date, amount, category, book, description and vendor "
                                  "is already recorded")
    row = Expense(spent_on=spent_on, amount_micros=micros, currency=code, category=category, project_id=project_id,
                  description=description, vendor=vendor, source=source, fingerprint=fp)
    session.add(row)
    session.flush()
    record_audit(session, "expense_added", actor=actor, entity_type="expense", entity_id=str(row.id),
                 details={"date": spent_on.isoformat(), "amount": str(v.micros_to_decimal(micros)), "currency": code,
                          "category": category.value, "project": project_id, "source": source.value})
    return row


def update_expense(session: Session, expense_id: int, *, spent_on: date, amount, category: ExpenseCategory,
                   description: str, currency: str | None = None, project_id: str | None = None,
                   vendor: str | None = None, actor: str = OWNER, today: date | None = None) -> Expense:
    row = session.get(Expense, expense_id)
    if row is None:
        raise SalesError("This expense does not exist")
    micros, code, description, vendor = _expense_values(session, spent_on, amount, currency, category, project_id,
                                                         description, vendor, today)
    before = {"date": row.spent_on.isoformat(), "amount": str(v.micros_to_decimal(row.amount_micros)),
              "currency": row.currency, "category": row.category.value, "project": row.project_id}
    row.spent_on, row.amount_micros, row.currency, row.category = spent_on, micros, code, category
    row.project_id, row.description, row.vendor = project_id, description, vendor
    row.fingerprint = expense_fingerprint(spent_on, micros, code, category, project_id, description, vendor)
    record_audit(session, "expense_changed", actor=actor, entity_type="expense", entity_id=str(row.id),
                 details={"before": before, "after": {"date": spent_on.isoformat(),
                                                      "amount": str(v.micros_to_decimal(micros)), "currency": code,
                                                      "category": category.value, "project": project_id}})
    session.flush()
    return row


def delete_expense(session: Session, expense_id: int, *, actor: str = OWNER) -> None:
    row = session.get(Expense, expense_id)
    if row is None:
        raise SalesError("This expense does not exist")
    record_audit(session, "expense_deleted", actor=actor, entity_type="expense", entity_id=str(row.id),
                 details={"date": row.spent_on.isoformat(), "amount": str(v.micros_to_decimal(row.amount_micros)),
                          "currency": row.currency, "category": row.category.value, "description": row.description})
    session.delete(row)
    session.flush()


def expenses(session: Session) -> list[Expense]:
    return list(session.scalars(select(Expense).order_by(Expense.spent_on.desc(), Expense.id.desc())))


def resolve_book(session: Session, text: str | None) -> str | None:
    """A project from its ID or exact working title (case ignored). Raises when it is unclear."""
    if not text:
        return None
    text = text.strip()
    if session.get(Project, text) is not None:
        return text
    matches = list(session.scalars(select(Project.id).where(Project.working_title.ilike(text))))
    if len(matches) == 1:
        return matches[0]
    if not matches:
        raise SalesError(f"No book project is called '{text}'")
    raise SalesError(f"More than one book project is called '{text}'; use the project ID")


def import_expenses(session: Session, preview: LedgerPreview, *, actor: str = OWNER) -> dict[str, int]:
    added = duplicates = 0
    problems: list[str] = []
    for item in preview.rows:
        try:
            project_id = resolve_book(session, item.book)
        except SalesError as exc:
            problems.append(f"Row {item.row}: {exc}; saved without a book")
            project_id = None
        try:
            add_expense(session, spent_on=item.spent_on, amount=str(v.micros_to_decimal(item.amount_micros)),
                        category=item.category, description=item.description, currency=item.currency,
                        project_id=project_id, vendor=item.vendor, source=EntrySource.CSV_IMPORT, actor=actor)
            added += 1
        except DuplicateEntryError:
            duplicates += 1
    record_audit(session, "expenses_imported", actor=actor, entity_type="expense",
                 details={"file": preview.filename, "added": added, "duplicates": duplicates,
                          "errors": len(preview.errors)})
    return {"added": added, "duplicates": duplicates, "errors": len(preview.errors), "notes": problems}


# --- data for the dashboards -----------------------------------------------------------------------

SALES_COLUMNS = ["record_id", "import_id", "kind", "granularity", "period_start", "month", "title", "identifier",
                 "book", "project_id", "niche", "link", "marketplace", "book_format", "royalty_type",
                 "transaction_type", "units_sold", "units_refunded", "net_units", "units_ordered", "free_units",
                 "kenp_pages", "list_price_micros", "offer_price_micros", "delivery_cost_micros",
                 "manufacturing_cost_micros", "royalty_micros", "currency"]
_INT_COLUMNS = ["units_sold", "units_refunded", "net_units", "units_ordered", "free_units", "kenp_pages",
                "list_price_micros", "offer_price_micros", "delivery_cost_micros", "manufacturing_cost_micros",
                "royalty_micros"]


def _projects(session: Session) -> dict[str, tuple[str, str | None]]:
    rows = session.execute(select(Project.id, Project.working_title, Niche.name)
                           .outerjoin(Niche, Project.niche_id == Niche.id)).all()
    out = {pid: (title, niche) for pid, title, niche in rows}
    for book_id, title, kind in session.execute(select(ColoringBook.id, ColoringBook.title, ColoringBook.kind)):
        out[maker_key(book_id)] = (title, MADE_NICHES.get(kind or "coloring", "Coloring books"))
    return out


def sales_frame(session: Session) -> pd.DataFrame:
    """Every counting line, with its book project and niche. Unknown figures are <NA>, never 0."""
    links = book_links(session)
    projects = _projects(session)
    rows = []
    for r in counting_records(session):
        link = links.get(r.identifier or "")
        project_id = link.project_id if link else None
        title, niche = projects.get(project_id, (None, None)) if project_id else (None, None)
        net = r.net_units
        if net is None and r.units_sold is not None and r.units_refunded is not None:
            net = r.units_sold - r.units_refunded
        rows.append({
            "record_id": r.id, "import_id": r.import_id, "kind": r.kind.value, "granularity": r.granularity.value,
            "period_start": r.period_start, "month": v.month_start(r.period_start), "title": r.title,
            "identifier": r.identifier, "book": title or r.title or r.identifier, "project_id": project_id,
            "niche": niche, "link": link.how if link else None, "marketplace": r.marketplace,
            "book_format": r.book_format.value if r.book_format else None, "royalty_type": r.royalty_type,
            "transaction_type": r.transaction_type, "units_sold": r.units_sold, "units_refunded": r.units_refunded,
            "net_units": net, "units_ordered": r.units_ordered, "free_units": r.free_units,
            "kenp_pages": r.kenp_pages, "list_price_micros": r.list_price_micros,
            "offer_price_micros": r.offer_price_micros, "delivery_cost_micros": r.delivery_cost_micros,
            "manufacturing_cost_micros": r.manufacturing_cost_micros, "royalty_micros": r.royalty_micros,
            "currency": r.currency,
        })
    frame = pd.DataFrame(rows, columns=SALES_COLUMNS)
    for column in _INT_COLUMNS:
        frame[column] = frame[column].astype("Int64")
    return frame


def expenses_frame(session: Session) -> pd.DataFrame:
    projects = _projects(session)
    rows = [{"expense_id": e.id, "spent_on": e.spent_on, "month": v.month_start(e.spent_on),
             "amount_micros": e.amount_micros, "currency": e.currency, "category": e.category.value,
             "project_id": e.project_id, "book": projects.get(e.project_id, (None, None))[0] if e.project_id else None,
             "niche": projects.get(e.project_id, (None, None))[1] if e.project_id else None,
             "description": e.description, "vendor": e.vendor, "source": e.source.value}
            for e in expenses(session)]
    frame = pd.DataFrame(rows, columns=["expense_id", "spent_on", "month", "amount_micros", "currency", "category",
                                        "project_id", "book", "niche", "description", "vendor", "source"])
    frame["amount_micros"] = frame["amount_micros"].astype("Int64")
    return frame


def payments_frame(session: Session) -> pd.DataFrame:
    rows = [{"payment_id": p.id, "month": p.royalty_month, "marketplace": p.marketplace, "currency": p.currency,
             "amount_micros": p.amount_micros, "paid_on": p.paid_on, "reference": p.reference,
             "source": p.source.value} for p in payments(session)]
    frame = pd.DataFrame(rows, columns=["payment_id", "month", "marketplace", "currency", "amount_micros", "paid_on",
                                        "reference", "source"])
    frame["amount_micros"] = frame["amount_micros"].astype("Int64")
    return frame


def rates_lookup(session: Session) -> dict[tuple[date, str], int]:
    return {(r.month, r.marketplace): r.rate_micros_per_page for r in kenp_rates(session)}


def project_choices(session: Session) -> list[tuple[str, str]]:
    """Written book projects (expenses are kept against these)."""
    return [(p.id, p.working_title) for p in session.scalars(select(Project).order_by(Project.working_title))]


def link_choices(session: Session) -> list[tuple[str, str]]:
    """Every book a report line can be matched to: written books, then coloring books, puzzle books and journals."""
    made = [(maker_key(b.id), f"{b.title} ({MADE_LABELS.get(b.kind or 'coloring', 'Coloring book')})")
            for b in session.scalars(select(ColoringBook).order_by(ColoringBook.title))]
    return project_choices(session) + made
