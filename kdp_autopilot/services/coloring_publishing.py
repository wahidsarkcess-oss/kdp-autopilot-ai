"""Coloring books in the KDP Listing Builder and Publishing Manager.

A coloring book made on the Coloring book page has no manuscript, quality
report or production build, so it cannot use the written-book records. It
gets the same steps with its own records:

* **Listing.** A first draft built from the book (design count, styles, level,
  trim, paper, page count), checked by ``kdp_autopilot.listing.coloring`` and
  saved as an append-only version with its description TXT and metadata JSON,
  each recorded with its SHA-256.
* **Approval.** Only the signed-in owner who re-entered the password can
  approve. The approval records the book's details and designs, the hash of
  every made file and the listing with its two files, with a fingerprint.
* **Invalidation.** Before every status change, export and page view, the
  approval is compared with the book as it is now and with the files on disk.
  If anything approved changed (a redrawn page, a new cover, new files, a new
  listing, a file edited or lost on disk), the approval is cancelled for good,
  with the reason.
* **Publishing.** A checklist, guided KDP steps and a package of exactly what
  was approved. The owner uploads the files on KDP's own website and records
  here what happened (submitted, published with its ASIN, rejected).

Nothing here contacts Amazon or KDP, and nothing costs money.
"""

from __future__ import annotations

import hashlib
import html
import io
import json
import re
import zipfile
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from kdp_autopilot import __version__
from kdp_autopilot.db.models import (
    ColoringApproval,
    ColoringBook,
    ColoringEvent,
    ColoringListing,
    ColoringPublication,
    Competitor,
    Publication,
    UserSetting,
)
from kdp_autopilot.domain.enums import (
    AI_DISCLOSURE_LABELS,
    PUBLICATION_STATUS_LABELS,
    BookFormat,
    CheckStatus,
    PaperType,
    PublicationStatus,
)
from kdp_autopilot.listing.coloring import (
    AI_NOTE,
    LOW_CONTENT_NOTE,
    ai_note,
    low_content_note,
    maker_page,
    ColoringFacts,
    ColoringListingData,
    draft,
    validate_coloring_listing,
)
from kdp_autopilot.listing.draft import Draft
from kdp_autopilot.listing.model import CompetitorInfo
from kdp_autopilot.listing.rules import minimum_paperback_price, paperback_royalty, printing_cost
from kdp_autopilot.listing.validate import ListingCheck, check_from_dict, description_text, overall_status
from kdp_autopilot.makers.kinds import PAGE_KINDS, get_kind
from kdp_autopilot.quality.reference_lists import BUILTIN_TRADEMARKS
from kdp_autopilot.research.amazon_urls import KDP_URL, AmazonUrlError, normalize_asin
from kdp_autopilot.services import coloring as cs
from kdp_autopilot.services import listing as lst
from kdp_autopilot.services import originality as og
from kdp_autopilot.services import owner_auth as auth
from kdp_autopilot.services import page_look as pl
from kdp_autopilot.services.audit import record_audit
from kdp_autopilot.services.publishing import (
    ACTION_LABELS,
    APPROVAL_LIVE,
    ASIN_STATUSES,
    NEEDS_NOTE,
    NEEDS_VALID_APPROVAL,
    TRANSITIONS,
    Snapshot,
    _cancelled_by_app,
    product_url,
    require_look,
    submitted_warning,
)

OWNER = "owner"
FILES_DIR = "coloring_listing"
CHECKLIST_KEY = "publishing.coloring_checklist."
S = PublicationStatus
# Before approval, a coloring book is either not ready yet (Draft) or ready for the owner's approval.
PRE_APPROVAL = {S.DRAFT, S.QUALITY_REVIEW, S.READY_FOR_APPROVAL}
PACKAGE_NAMES = {"interior": "paperback-interior.pdf", "cover": "paperback-cover.pdf", "front": "front-cover.png"}

__all__ = ["ACTION_LABELS", "AI_NOTE", "LOW_CONTENT_NOTE", "KDP_URL", "product_url"]


class ColoringKdpError(ValueError):
    """A request was refused (shown to the owner as is)."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _canonical(data) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), default=str)


def _book(session: Session, book_id: str) -> ColoringBook:
    book = session.get(ColoringBook, book_id)
    if book is None:
        raise ColoringKdpError("That coloring book was not found.")
    return book


BOOK_KINDS = {"coloring": "coloring_book", "puzzle": "puzzle_book", "journal": "journal", "why": "why_book",
              "lessons": "life_lessons_book", "facts": "fun_facts_book", "wyr": "would_you_rather_book"}
KIND_OF_BOOK_KIND = {v: k for k, v in BOOK_KINDS.items()}


def kind_key(book: ColoringBook) -> str:
    return cs.kind_of(book).key


def book_kind_name(book: ColoringBook) -> str:
    """The "book_kind" written in listing files and packages."""
    return BOOK_KINDS[kind_key(book)]


def _act(session: Session, book_id: str, what: str) -> str:
    book = session.get(ColoringBook, book_id)
    return cs._act(book, what) if book is not None else f"coloring.{what}"


# --- the book as it is now ---------------------------------------------------------------------

def made_file_problems(files_root: Path, book: ColoringBook) -> list[str]:
    """Why the made files cannot be trusted (missing, changed on disk, or not made for these designs)."""
    build = cs.last_build(book)
    if book.built_at is None or not build:
        what = "designs" if kind_key(book) == "coloring" else "pages"
        return [f"The book files are not made for the current {what}. Press 'Make the book files' on the "
                f"{maker_page(kind_key(book))} page."]
    problems = []
    for kind in cs.FILE_KINDS:
        try:
            cs.read_file(files_root, book, kind)
        except (cs.ColoringError, OSError) as exc:
            problems.append(str(exc))
    return problems


def book_state(book: ColoringBook) -> dict:
    """Everything about the book that its files and listing are made from."""
    build = cs.last_build(book) or {}
    # Only for designed journals, so the state of every other book (and its approval) stays the same.
    design = {"design": json.loads(book.options_json)["design"]} if cs.is_designed(book) else {}
    return {
        **design,
        "id": book.id, "title": book.title, "subtitle": book.subtitle, "author": book.author,
        "level": book.level, "trim": book.trim_key, "paper": book.paper.value, "styles": list(cs.styles_of(book)),
        "pages": json.loads(book.pages_json), "cover": [book.cover_style, book.cover_seed, book.cover_palette],
        "back_text": book.back_text, "engine_version": book.engine_version,
        "built_at": book.built_at.isoformat() if book.built_at else None,
        "files": {k: v["sha256"] for k, v in build.get("files", {}).items()} if book.built_at else {},
    }


def book_state_hash(book: ColoringBook) -> str:
    return hashlib.sha256(_canonical(book_state(book)).encode()).hexdigest()


def _competitors(session: Session) -> tuple[CompetitorInfo, ...]:
    out = []
    for c in session.scalars(select(Competitor)):
        fmt = c.book_format
        out.append(CompetitorInfo(c.title, c.author, c.category, c.price_cents,
                                  None if fmt is None else fmt == BookFormat.PAPERBACK,
                                  None if fmt is None else fmt == BookFormat.KINDLE))
    return tuple(out)


def facts_for(session: Session, book: ColoringBook, files_root: Path | None) -> ColoringFacts:
    build = cs.last_build(book)
    built = book.built_at is not None and bool(build)
    files_ok = built and files_root is not None and not made_file_problems(files_root, book)
    passed = built and all(c.get("status") != CheckStatus.FAIL.value for c in build.get("checks", []))
    pages = cs.pages_of(book)
    counts: dict[str, int] = {}
    for p in pages:
        counts[p.style] = counts.get(p.style, 0) + 1
    return ColoringFacts(
        title=book.title, subtitle=book.subtitle, author=book.author,
        style_labels=tuple(cs.style_label(book, s) for s in cs.styles_of(book)), level=book.level,
        level_label=cs.level_label(book), designs=len(pages), trim_key=book.trim_key,
        paper=book.paper, built=built, build_passed=passed, files_ok=files_ok,
        page_count=int(build["page_count"]) if built else 0,
        spine_width_in=float(build.get("spine_in", 0.0)) if built else 0.0,
        competitors=_competitors(session),
        trademarks=tuple(BUILTIN_TRADEMARKS) + tuple(og.load_watchlist(session)),
        kind=kind_key(book), type_counts=tuple((s, counts.get(s, 0)) for s in cs.styles_of(book)),
        topics=tuple(dict.fromkeys(p.theme for p in pages if p.theme)) if kind_key(book) in PAGE_KINDS else (),
        pictures=_picture_count(book), **_design_facts(book, build),
    )


def _design_facts(book: ColoringBook, build: dict | None) -> dict:
    """What the listing needs to know about a designed journal ({} for every other book)."""
    designed = cs._designed(book)
    if designed is None:
        return {}
    design = designed.design_of(book)
    return {"preset": design.preset.key, "look": design.theme.key,
            "bleed": bool((build or {}).get("bleed", True))}


def _picture_count(book: ColoringBook) -> int:
    if kind_key(book) not in PAGE_KINDS:
        return 0
    from kdp_autopilot.services import why_books  # imported here: it builds on services.coloring

    return why_books.picture_count(book)


def books(session: Session, kind: str | None = None) -> list[ColoringBook]:
    """The books made on the Coloring book, Puzzle book and Journal and planner pages (one kind, or all)."""
    return cs.list_books(session, kind)


# --- listing ---------------------------------------------------------------------------------

def draft_for(session: Session, book_id: str, files_root: Path | None) -> Draft:
    book = _book(session, book_id)
    facts = facts_for(session, book, files_root)
    rules = lst.load_rules(session)
    result = draft(facts, rules)
    return _from_series(session, book, facts, rules, result)


def _from_series(session: Session, book: ColoringBook, facts, rules, result: Draft) -> Draft:
    """A book made with "Make another like this" starts from the earlier book's latest listing: its keywords,
    categories, reading age and price (never below KDP's minimum for this book). The description is drafted
    from this book, so its numbers are right."""
    source = cs.based_on(session, book.id)
    row = latest_listing(session, source.id) if source is not None else None
    if row is None:
        return result
    earlier = listing_data(row)
    update = {"keywords": list(earlier.keywords), "categories": list(earlier.categories),
              "reading_age_min": earlier.reading_age_min, "reading_age_max": earlier.reading_age_max}
    note = (f"Keywords, categories, reading age and price come from '{source.title}', the book this one was made "
            "from. Read them again: change any that don't fit this book.")
    if earlier.paperback_price and facts.page_count:
        minimum = minimum_paperback_price(rules, facts.paper, facts.page_count,
                                                                    facts.trim_key)
        update["paperback_price"] = round(max(earlier.paperback_price, minimum), 2)
        if earlier.paperback_price < minimum:
            note += f" The price was raised to KDP's minimum for {facts.page_count} pages."
    return Draft(listing=result.listing.model_copy(update=update), notes=[note, *result.notes])


def _file_path(files_root: Path, rel: str) -> Path:
    base = (Path(files_root) / FILES_DIR).resolve()
    path = (Path(files_root) / rel).resolve()
    if base not in path.parents:
        raise ColoringKdpError("Unsafe listing file path.")
    return path


def _write(files_root: Path, rel: str, data: bytes) -> None:
    path = _file_path(files_root, rel)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".tmp-{path.name}")
    tmp.write_bytes(data)
    tmp.replace(path)


def _snapshot(book: ColoringBook, facts: ColoringFacts, data: ColoringListingData, rules) -> dict:
    pricing = {}
    if facts.page_count:
        pricing["paperback_printing_cost"] = printing_cost(rules, facts.paper, facts.page_count, facts.trim_key)
        pricing["paperback_minimum_price"] = minimum_paperback_price(rules, facts.paper, facts.page_count,
                                                                    facts.trim_key)
        if data.paperback_price:
            pricing["paperback_royalty_estimate"] = paperback_royalty(rules, data.paperback_price, facts.paper,
                                                                      facts.page_count, facts.trim_key)
    return {
        "book_kind": book_kind_name(book),
        "book": {"id": book.id, "designs": facts.designs, "styles": list(facts.style_labels),
                 "level": facts.level_label, "state_hash": book_state_hash(book)},
        "paperback": {"trim": facts.trim_key, "paper": facts.paper.value, "bleed": facts.bleed,
                      "pages": facts.page_count, "spine_width_in": facts.spine_width_in,
                      "files": book_state(book)["files"]},
        "pricing_estimates": pricing,
        "notice": "Royalties are estimates from your listing rules. Nothing here predicts or guarantees sales "
                  "or ranking.",
    }


def save_listing(session: Session, files_root: Path, book_id: str, data: ColoringListingData, *,
                 actor: str = OWNER) -> ColoringListing:
    """Check and save a new listing version for a coloring book, writing its description TXT and metadata JSON."""
    book = _book(session, book_id)
    if book.built_at is None or not cs.last_build(book):
        raise ColoringKdpError(f"Make the book files on the {maker_page(kind_key(book))} page first, so the listing "
                               "uses the real page count and paperback size.")
    # The title and subtitle always come from the book (they are printed on the cover and title page).
    data = data.model_copy(update={"title": book.title, "subtitle": book.subtitle})
    rules = lst.load_rules(session)
    facts = facts_for(session, book, files_root)
    checks = validate_coloring_listing(data, facts, rules)
    snapshot = _snapshot(book, facts, data, rules)
    listing_dict = data.model_dump(mode="json")
    content_hash = hashlib.sha256(_canonical({"listing": listing_dict, "snapshot": snapshot}).encode()).hexdigest()
    number = (session.scalar(select(func.max(ColoringListing.listing_no))
                             .where(ColoringListing.book_id == book_id)) or 0) + 1
    description = (data.description + "\n").encode("utf-8")
    metadata = {
        "format": "kdp-autopilot-listing-metadata", "format_version": 1, "book_kind": book_kind_name(book),
        "coloring_book_id": book_id, "listing_number": number, "content_hash": content_hash,
        "listing": listing_dict, "snapshot": snapshot, "description_plain_text": description_text(data.description),
        "checks": [c.to_dict() for c in checks], "rules": json.loads(rules.model_dump_json()),
        "kdp_notes": {"low_content": low_content_note(kind_key(book)), "ai_content": ai_note(kind_key(book), designed=cs.is_designed(book))},
        "notice": "Enter these details on KDP yourself. This file is not uploaded anywhere by this app.",
    }
    meta_bytes = (json.dumps(metadata, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    d_sha, m_sha = hashlib.sha256(description).hexdigest(), hashlib.sha256(meta_bytes).hexdigest()
    d_rel = f"{FILES_DIR}/{book_id}/listing-{number:03d}-{d_sha[:12]}-description.txt"
    m_rel = f"{FILES_DIR}/{book_id}/listing-{number:03d}-{m_sha[:12]}-metadata.json"
    _write(files_root, d_rel, description)
    _write(files_root, m_rel, meta_bytes)
    row = ColoringListing(
        book_id=book_id, listing_no=number, book_state_hash=book_state_hash(book), data_json=_canonical(listing_dict),
        snapshot_json=_canonical(snapshot), rules_json=rules.model_dump_json(),
        checks_json=json.dumps([c.to_dict() for c in checks]), overall_status=overall_status(checks).value,
        content_hash=content_hash, description_rel_path=d_rel, description_sha256=d_sha, metadata_rel_path=m_rel,
        metadata_sha256=m_sha, created_by=actor)
    session.add(row)
    session.flush()
    record_audit(session, cs._act(book, "listing_saved"), actor=actor, entity_type="coloring_book", entity_id=book_id,
                 details={"listing": row.id, "number": number, "status": row.overall_status})
    refresh_status(session, book_id, files_root)
    return row


def latest_listing(session: Session, book_id: str) -> ColoringListing | None:
    return session.scalar(select(ColoringListing).where(ColoringListing.book_id == book_id)
                          .order_by(ColoringListing.listing_no.desc()).limit(1))


def get_listing(session: Session, listing_id: int) -> ColoringListing:
    row = session.get(ColoringListing, listing_id)
    if row is None:
        raise ColoringKdpError(f"Listing {listing_id} does not exist.")
    return row


def listing_data(row: ColoringListing) -> ColoringListingData:
    return ColoringListingData.model_validate_json(row.data_json)


def listing_checks(row: ColoringListing) -> list[ListingCheck]:
    return [check_from_dict(c) for c in json.loads(row.checks_json)]


def listing_file_problems(files_root: Path, row: ColoringListing) -> list[str]:
    problems = []
    for label, rel, sha in (("description TXT", row.description_rel_path, row.description_sha256),
                            ("listing metadata JSON", row.metadata_rel_path, row.metadata_sha256)):
        path = _file_path(files_root, rel)
        if not path.is_file():
            problems.append(f"The {label} of listing {row.listing_no} is missing from the data folder.")
        elif hashlib.sha256(path.read_bytes()).hexdigest() != sha:
            problems.append(f"The {label} of listing {row.listing_no} changed on disk since it was saved.")
    return problems


def read_listing_file(files_root: Path, row: ColoringListing, which: str) -> bytes:
    rel, sha = ((row.description_rel_path, row.description_sha256) if which == "description"
                else (row.metadata_rel_path, row.metadata_sha256))
    path = _file_path(files_root, rel)
    if not path.is_file():
        raise ColoringKdpError("The listing file is missing from the data folder. Save the listing again.")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != sha:
        raise ColoringKdpError("The listing file changed on disk since it was saved. Save the listing again.")
    return data


def stale_reasons(session: Session, row: ColoringListing, files_root: Path | None) -> list[str]:
    """Why a saved listing no longer matches the book (empty when it is current)."""
    book = _book(session, row.book_id)
    reasons = []
    if book.built_at is None:
        reasons.append("The designs or details changed after the listing was saved, and the book files need making "
                       "again.")
    elif book_state_hash(book) != row.book_state_hash:
        reasons.append("The book or its files changed after the listing was saved; save the listing again.")
    if lst.load_rules(session).model_dump_json() != row.rules_json:
        reasons.append("Your listing rules changed after the listing was saved.")
    if files_root is None:
        reasons.append("The listing files could not be re-checked from here.")
    else:
        reasons.extend(listing_file_problems(files_root, row))
    return reasons


# --- status ---------------------------------------------------------------------------------

def publication(session: Session, book_id: str) -> ColoringPublication:
    row = session.get(ColoringPublication, book_id)
    if row is None:
        row = ColoringPublication(book_id=book_id, status=S.DRAFT, marketplace=lst.load_rules(session).marketplace)
        session.add(row)
        session.flush()
    return row


def status_of(session: Session, book_id: str) -> PublicationStatus:
    row = session.get(ColoringPublication, book_id)
    return row.status if row is not None else S.DRAFT


def current_items(session: Session, book_id: str, files_root: Path) -> Snapshot:
    """Every detail and file hash an approval would cover now, and anything that stops approval."""
    book = _book(session, book_id)
    out = Snapshot()
    out.items["book"] = book_state(book)
    problems = made_file_problems(files_root, book)
    out.problems.extend(problems)
    build = cs.last_build(book)
    if book.built_at is not None and build:
        failed = [c["name"] for c in build.get("checks", []) if c.get("status") == CheckStatus.FAIL.value]
        if failed:
            out.problems.append("The file checks after making failed: " + ", ".join(failed) + ".")
        if not problems and (files := pl.made_files(files_root, book)) is not None:
            out.print_files, out.page_report = files, pl.report_for(session, files)
            out.problems.extend(out.page_report.problems)
    listing = latest_listing(session, book_id)
    if listing is None:
        out.problems.append("Save the book's listing in the KDP Listing Builder first.")
        return out
    out.items["listing"] = {"id": listing.id, "number": listing.listing_no, "hash": listing.content_hash,
                            "description_sha256": listing.description_sha256,
                            "metadata_sha256": listing.metadata_sha256}
    out.problems.extend(stale_reasons(session, listing, files_root))
    blockers = [c for c in listing_checks(listing) if c.blocks_approval]
    for c in blockers:
        out.problems.append(f"Listing check '{c.name}': {c.detail}")
    return out


def _pre_approval_status(session: Session, book_id: str, files_root: Path) -> PublicationStatus:
    ready = not current_items(session, book_id, files_root).problems
    return S.READY_FOR_APPROVAL if ready else S.DRAFT


def refresh_status(session: Session, book_id: str, files_root: Path) -> PublicationStatus:
    """Before approval, the status follows the book: ready for approval when nothing stops it, else Draft."""
    row = publication(session, book_id)
    if row.status in PRE_APPROVAL:
        row.status = _pre_approval_status(session, book_id, files_root)
        session.flush()
    return row.status


_ITEM_REASONS = {
    "book": "The book changed (its details, pages, cover or made files).",
    "listing": "The KDP listing or its description or metadata file changed.",
}


def approved_items(approval: ColoringApproval) -> dict:
    return json.loads(approval.approved_items_json)


def approval_problems(session: Session, approval: ColoringApproval, files_root: Path) -> list[str]:
    """Why an approval no longer matches the book (empty while it is valid)."""
    if approval.invalidated_at is not None:
        return [approval.invalidation_reason or "The approval was invalidated."]
    now = current_items(session, approval.book_id, files_root)
    then = approved_items(approval)
    reasons = [_ITEM_REASONS.get(key, f"{key} changed.") for key in sorted(set(then) | set(now.items))
               if then.get(key) != now.items.get(key)]
    reasons.extend(p for p in now.problems if "changed" in p or "missing" in p or "not made" in p
                   or p.startswith(pl.PROBLEM))
    if hashlib.sha256(_canonical(then).encode()).hexdigest() != approval.fingerprint:
        reasons.append("The stored approval record does not match its fingerprint.")
    return list(dict.fromkeys(reasons))


def current_approval(session: Session, book_id: str) -> ColoringApproval | None:
    return session.scalar(select(ColoringApproval).where(ColoringApproval.book_id == book_id,
                                                         ColoringApproval.invalidated_at.is_(None))
                          .order_by(ColoringApproval.id.desc()).limit(1))


def cancelled_approval(session: Session, book_id: str) -> ColoringApproval | None:
    """The newest approval when the app cancelled it and the book has not been approved again."""
    newest = session.scalar(select(ColoringApproval).where(ColoringApproval.book_id == book_id)
                            .order_by(ColoringApproval.id.desc()).limit(1))
    return newest if _cancelled_by_app(newest) else None


def _event(session: Session, book_id: str, to: PublicationStatus, *, actor: str, note: str | None = None,
           approval_id: int | None = None) -> ColoringEvent:
    row = publication(session, book_id)
    event = ColoringEvent(book_id=book_id, from_status=row.status, to_status=to, actor=actor,
                          note=(note or "").strip()[:2000] or None, approval_id=approval_id)
    session.add(event)
    old = row.status
    row.status = to
    session.flush()
    record_audit(session, _act(session, book_id, "publication_status_changed"), actor=actor,
                 entity_type="coloring_book",
                 entity_id=book_id, details={"from": old.value, "to": to.value, "approval": approval_id})
    return event


def _invalidate(session: Session, approval: ColoringApproval, reason: str, *, actor: str) -> None:
    approval.invalidated_at = _now()
    approval.invalidation_reason = reason[:2000]
    session.flush()
    record_audit(session, _act(session, approval.book_id, "approval_invalidated"), actor=actor,
                 entity_type="coloring_book", entity_id=approval.book_id,
                 details={"approval": approval.id, "reason": reason})


class SyncResult:
    def __init__(self, approval, invalidated_now, warning=None):
        self.approval = approval
        self.invalidated_now = invalidated_now
        self.warning = warning


def sync(session: Session, book_id: str, files_root: Path) -> SyncResult:
    """Check the current approval; invalidate it if anything approved changed. Then refresh the status."""
    _book(session, book_id)
    approval = current_approval(session, book_id)
    if approval is None:
        refresh_status(session, book_id, files_root)
        return SyncResult(None, [])
    problems = approval_problems(session, approval, files_root)
    if not problems:
        return SyncResult(approval, [])
    _invalidate(session, approval, " ".join(problems), actor="system")
    warning = None
    status = status_of(session, book_id)
    if status in APPROVAL_LIVE:
        _event(session, book_id, _pre_approval_status(session, book_id, files_root), actor="system",
               approval_id=approval.id, note="Approval invalidated: " + " ".join(problems))
    elif status in (S.SUBMITTED, S.PUBLISHED):
        warning = submitted_warning(problems)
    return SyncResult(None, problems, warning)


# --- approval and the owner's status changes -----------------------------------------------------

def approve(session: Session, book_id: str, token: str | None, files_root: Path, *,
            note: str | None = None) -> ColoringApproval:
    """The owner's publication approval. Needs a signed-in owner who re-entered the password."""
    owner_session = auth.require_owner(session, token, fresh_password=True)
    sync(session, book_id, files_root)
    status = status_of(session, book_id)
    if status != S.READY_FOR_APPROVAL:
        snap = current_items(session, book_id, files_root)
        detail = (" " + " ".join(dict.fromkeys(snap.problems))) if snap.problems else ""
        raise ColoringKdpError(f"The book is '{PUBLICATION_STATUS_LABELS[status]}', not ready for approval.{detail}")
    if current_approval(session, book_id) is not None:
        raise ColoringKdpError("This book already has a valid approval.")
    snap = current_items(session, book_id, files_root)
    if snap.problems:
        raise ColoringKdpError("Not ready for approval: " + " ".join(dict.fromkeys(snap.problems)))
    looked = require_look(session, snap, ColoringKdpError)
    approval = ColoringApproval(book_id=book_id, listing_id=snap.items["listing"]["id"],
                                approved_items_json=_canonical(snap.items), fingerprint=snap.fingerprint,
                                approved_by=OWNER, owner_session_id=owner_session.id,
                                note=(note or "").strip()[:2000] or None)
    session.add(approval)
    owner_session.reauth_at = None  # one password confirmation, one approval
    session.flush()
    record_audit(session, _act(session, book_id, "approved"), actor=OWNER,
                 entity_type="coloring_book", entity_id=book_id,
                 details={"approval": approval.id, "fingerprint": approval.fingerprint, "pages_looked_at": looked,
                          "listing": approval.listing_id})
    _event(session, book_id, S.OWNER_APPROVED, actor=OWNER, approval_id=approval.id, note=note)
    return approval


def held_from(session: Session, book_id: str) -> PublicationStatus | None:
    event = session.scalar(select(ColoringEvent).where(ColoringEvent.book_id == book_id,
                                                       ColoringEvent.to_status == S.ON_HOLD)
                           .order_by(ColoringEvent.id.desc()).limit(1))
    return event.from_status if event else None


def available_actions(session: Session, book_id: str) -> list[str]:
    status = status_of(session, book_id)
    actions = [a for (st, a) in TRANSITIONS if st == status]
    if status == S.READY_FOR_APPROVAL:
        actions.insert(0, "approve")
    actions.append("resume" if status == S.ON_HOLD else "hold")
    return actions


def approved_listing_data(session: Session, approval: ColoringApproval | None) -> ColoringListingData | None:
    if approval is None:
        return None
    return listing_data(get_listing(session, approval.listing_id))


def _paper_label(paper: PaperType | str) -> str:
    value = paper.value if isinstance(paper, PaperType) else str(paper)
    return {PaperType.BW_CREAM.value: "black & white interior on cream paper",
            PaperType.STANDARD_COLOR_WHITE.value: "standard color interior on white paper",
            PaperType.PREMIUM_COLOR_WHITE.value: "premium color interior on white paper"}.get(
        value, "black & white interior on white paper")


LOW_CONTENT_TICKS = {
    "coloring": ("Paperback: I read KDP's low-content question and answered it myself (KDP's help says "
                 "coloring books are generally not low-content)."),
    "puzzle": ("Paperback: I read KDP's low-content question and answered it myself (KDP's help says puzzle "
               "books are generally not low-content)."),
    "journal": ("Paperback: I ticked KDP's 'Low-content book' box (KDP's help says journals and planners are "
                "low-content), and chose my own ISBN or none, since KDP gives no free ISBN to low-content books."),
    "why": ("Paperback: I read KDP's low-content question and answered it myself (a Why book is full of text and "
            "pictures, so it is not low-content)."),
}
LOW_CONTENT_TICKS.update({
    kind: (f"Paperback: I read KDP's low-content question and answered it myself (a {get_kind(kind).name} has its own "
           "text on every page, so it is not low-content).") for kind in PAGE_KINDS if kind not in LOW_CONTENT_TICKS})


def checklist_items(listing: ColoringListingData | None = None, kind: str = "coloring", *,
                    bleed: bool = False) -> list[tuple[str, str]]:
    return [
        ("files", "I downloaded the approved package and checked every file opens."),
        ("account", f"I signed in to KDP myself at {KDP_URL} (this app never asks for that password)."),
        ("paper_details", "Paperback: I entered the title, subtitle, author, description, keywords, categories "
                          "and reading age exactly as in the package."),
        ("low_content", LOW_CONTENT_TICKS[kind]),
        ("paper_content", f"Paperback: I chose the trim size and paper from the package with "
                          f"{'bleed' if bleed else 'no bleed'}, uploaded "
                          "paperback-interior.pdf and paperback-cover.pdf, and checked every page in KDP's "
                          "previewer."),
        ("paper_pricing", "Paperback: I set the price myself after checking KDP's printing cost."),
        ("ai_questions", "I answered KDP's AI content questions as in my AI disclosure checklist."),
        ("rights", "I read KDP's terms and content guidelines on KDP myself before publishing."),
    ]


def _bleed_choice(paperback: dict) -> str:
    return "'Bleed (PDF only)'" if paperback.get("bleed") else "'No bleed'"


def guided_steps(listing: ColoringListingData | None, snapshot: dict | None = None) -> list[str]:
    paperback = (snapshot or {}).get("paperback", {})
    trim = paperback.get("trim", "the trim size in the package").replace("x", " x ")
    paper = _paper_label(paperback.get("paper", PaperType.BW_WHITE.value))
    pages = paperback.get("pages")
    price = f"${listing.paperback_price:.2f}" if listing and listing.paperback_price else "your price"
    kind = KIND_OF_BOOK_KIND.get((snapshot or {}).get("book_kind", "coloring_book"), "coloring")
    a_book = {"coloring": "A coloring book", "puzzle": "A puzzle book", "journal": "A journal or planner",
              }.get(kind) or f"A {get_kind(kind).name}"
    isbn = ("Low-content books get no free KDP ISBN: enter your own ISBN, or choose to publish without one if KDP "
            "offers that." if kind == "journal" else "Use KDP's free ISBN or your own.")
    return [
        f"Open KDP in your browser yourself: {KDP_URL}. Sign in with your own Amazon account. This app never asks "
        "for, stores or uses that password, and never opens KDP for you.",
        f"Choose to create a new Paperback. {a_book} is not made as a Kindle eBook here.",
        "Paperback details: copy the title, subtitle, author, description (description.txt), keywords, categories "
        "and reading age from listing-metadata.json. " + low_content_note(kind),
        f"Paperback content: {isbn} Choose {paper}, trim size {trim} in, and "
        f"{_bleed_choice(paperback)} "
        f"for the interior. Upload paperback-interior.pdf as the manuscript"
        f"{f' ({pages} pages)' if pages else ''} and paperback-cover.pdf as a cover you already have. Pick matte "
        "or glossy yourself.",
        "Answer KDP's AI content questions as your AI disclosure checklist says. Then open KDP's previewer and look "
        "at every page and the cover.",
        f"Paperback pricing: KDP shows the real printing cost and minimum price there. Enter {price} or the price "
        "you choose. Order a proof copy if you want to see the printed book first.",
        "Submit on KDP only when you are satisfied. Then come back here and press 'I submitted it on KDP'.",
        "When KDP emails that the book is live, record its ASIN here and press 'KDP published it'.",
    ]


@dataclass(frozen=True)
class KdpField:
    """One box of KDP's paperback form, ready to copy: ``value`` is pasted as is; ``hint`` says what to do."""

    section: str
    label: str
    value: str
    hint: str = ""


def plain_description(description: str) -> str:
    """The description without its simple HTML: paragraphs on their own lines and "• " list items."""
    text = re.sub(r"(?i)<li[^>]*>", "\n• ", description or "")
    text = re.sub(r"(?i)</p\s*>|<br\s*/?>|</ul\s*>|</ol\s*>", "\n", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = html.unescape(text)
    lines = [" ".join(line.split()) for line in text.splitlines()]
    out: list[str] = []
    for line in lines:
        if line.startswith("• ") and out and not out[-1]:
            out.pop()  # a list follows its heading directly
        if line or (out and out[-1]):
            out.append(line)
    return "\n".join(out).strip()


def split_author(author: str) -> tuple[str, str]:
    """KDP asks for first and last name separately: the last word is the last name, the rest the first name."""
    words = (author or "").split()
    if len(words) < 2:
        return (words[0] if words else "", "")
    return " ".join(words[:-1]), words[-1]


def kdp_form_fields(listing: ColoringListingData | None, snapshot: dict | None = None) -> list[KdpField]:
    """Every value to enter on KDP for an approved coloring book, puzzle book or journal, in the order of KDP's
    paperback form (Details, Content, Rights and pricing). Only what was approved is used."""
    if listing is None:
        return []
    paperback = (snapshot or {}).get("paperback", {})
    kind = KIND_OF_BOOK_KIND.get((snapshot or {}).get("book_kind", "coloring_book"), "coloring")
    first, last = split_author(listing.author)
    details, content, pricing = "1. Paperback details", "2. Paperback content", "3. Rights and pricing"
    fields = [
        KdpField(details, "Language", listing.language),
        KdpField(details, "Book title", listing.title),
    ]
    if listing.subtitle:
        fields.append(KdpField(details, "Subtitle", listing.subtitle))
    fields += [
        KdpField(details, "Author: first name", first, "Check the split: KDP has separate boxes for first, middle "
                                                         "and last name."),
        KdpField(details, "Author: last name", last),
        KdpField(details, "Description (plain text)", plain_description(listing.description),
                 "Paste this in KDP's description box."),
        KdpField(details, "Description (with formatting tags)", listing.description,
                 "Only if you want the bold heading and list: use it where KDP accepts HTML. If KDP shows the tags "
                 "as text, use the plain text above."),
    ]
    for i, keyword in enumerate([k for k in listing.keywords if k.strip()], 1):
        fields.append(KdpField(details, f"Keyword {i}", keyword))
    for i, category in enumerate([c for c in listing.categories if c.strip()], 1):
        fields.append(KdpField(details, f"Category {i}", category,
                               "KDP's category picker has no box to paste in: type words from this to find it."))
    if listing.reading_age_min is not None or listing.reading_age_max is not None:
        fields.append(KdpField(details, "Reading age", f"{listing.reading_age_min or ''} to "
                                                       f"{listing.reading_age_max or ''}".strip()))
    fields.append(KdpField(details, "Low-content book", "Leave unticked" if kind != "journal" else "Tick it",
                           low_content_note(kind)))
    trim = str(paperback.get("trim", "")).replace("x", " x ")
    fields += [
        KdpField(content, "ISBN", listing.paperback_isbn or ("KDP's free ISBN" if kind != "journal" else
                                                             "Your own ISBN, or publish without one"),
                 "" if listing.paperback_isbn else "Choose this option on KDP; there is nothing to paste."),
        KdpField(content, "Ink and paper", _paper_label(paperback.get("paper", PaperType.BW_WHITE.value))),
        KdpField(content, "Trim size", f"{trim} in" if trim else ""),
        KdpField(content, "Bleed", _bleed_choice(paperback).strip("'")),
        KdpField(content, "Manuscript", "paperback-interior.pdf"
                 + (f" ({paperback['pages']} pages)" if paperback.get("pages") else ""),
                 "Upload this file from the approved package."),
        KdpField(content, "Book cover", "paperback-cover.pdf", "Choose 'Upload a cover you already have'."),
        KdpField(content, "AI-generated content: text", AI_DISCLOSURE_LABELS[listing.ai_text]),
        KdpField(content, "AI-generated content: images", AI_DISCLOSURE_LABELS[listing.ai_images]),
        KdpField(pricing, "Primary marketplace", listing.marketplace),
    ]
    if listing.paperback_price:
        fields.append(KdpField(pricing, "List price (USD)", f"{listing.paperback_price:.2f}",
                               "KDP shows the real printing cost and minimum price next to it."))
    return [f for f in fields if f.value]


def _checklist_key(book_id: str) -> str:
    return CHECKLIST_KEY + book_id


def load_checklist(session: Session, book_id: str) -> dict[str, bool]:
    approval = current_approval(session, book_id)
    row = session.scalar(select(UserSetting).where(UserSetting.key == _checklist_key(book_id)))
    if approval is None or row is None:
        return {}
    try:
        data = json.loads(row.value)
    except ValueError:
        return {}
    if data.get("approval_id") != approval.id:
        return {}
    return {k: bool(v) for k, v in data.get("ticks", {}).items()}


def save_checklist(session: Session, book_id: str, ticks: dict[str, bool], token: str | None) -> dict[str, bool]:
    auth.require_owner(session, token)
    approval = current_approval(session, book_id)
    if approval is None:
        raise ColoringKdpError("There is no valid approval, so there is no publishing checklist yet.")
    value = json.dumps({"approval_id": approval.id, "ticks": {k: bool(v) for k, v in ticks.items()}})
    row = session.scalar(select(UserSetting).where(UserSetting.key == _checklist_key(book_id)))
    if row is None:
        session.add(UserSetting(key=_checklist_key(book_id), value=value))
    else:
        row.value = value
    session.flush()
    record_audit(session, _act(session, book_id, "publishing_checklist_saved"), actor=OWNER,
                 entity_type="coloring_book",
                 entity_id=book_id, details={"approval": approval.id,
                                             "ticked": sorted(k for k, v in ticks.items() if v)})
    return load_checklist(session, book_id)


def transition(session: Session, book_id: str, action: str, token: str | None, files_root: Path, *,
               note: str | None = None) -> PublicationStatus:
    """One of the owner's own status changes. Approval has its own function (it needs the password again)."""
    if action == "approve":
        raise ColoringKdpError("Use the approval form, which asks for your password again.")
    auth.require_owner(session, token)
    result = sync(session, book_id, files_root)
    if result.invalidated_now and action in NEEDS_VALID_APPROVAL:
        raise ColoringKdpError("The approval is no longer valid: " + " ".join(result.invalidated_now))
    if action in NEEDS_NOTE and not (note or "").strip():
        raise ColoringKdpError("Add a short note saying why.")
    status = status_of(session, book_id)
    if action == "hold":
        if status == S.ON_HOLD:
            raise ColoringKdpError("The book is already on hold.")
        _event(session, book_id, S.ON_HOLD, actor=OWNER, note=note)
        return S.ON_HOLD
    if action == "resume":
        if status != S.ON_HOLD:
            raise ColoringKdpError("The book is not on hold.")
        back = held_from(session, book_id) or S.DRAFT
        if back in APPROVAL_LIVE and current_approval(session, book_id) is None:
            back = S.DRAFT
        if back in PRE_APPROVAL:
            back = _pre_approval_status(session, book_id, files_root)
        _event(session, book_id, back, actor=OWNER, note=note)
        return back
    target = TRANSITIONS.get((status, action))
    if target is None:
        raise ColoringKdpError(f"'{ACTION_LABELS.get(action, action)}' is not possible while the book is "
                               f"'{PUBLICATION_STATUS_LABELS[status]}'.")
    approval = current_approval(session, book_id)
    if action in NEEDS_VALID_APPROVAL and approval is None:
        raise ColoringKdpError("Approve the book first.")
    if action == "mark_submitted":
        ticks = load_checklist(session, book_id)
        missing = [label for key, label in checklist_items(kind=kind_key(_book(session, book_id)), bleed=cs.is_designed(_book(session, book_id)))
                   if not ticks.get(key)]
        if missing:
            raise ColoringKdpError(f"Tick every item of the publishing checklist first ({len(missing)} left).")
    if action == "mark_published" and not publication(session, book_id).asin:
        raise ColoringKdpError("Record the ASIN from KDP first.")
    if action in ("withdraw", "reopen") and approval is not None:
        _invalidate(session, approval, "Withdrawn by the owner." if action == "withdraw" else
                    "Reopened by the owner to make changes.", actor=OWNER)
    if target in PRE_APPROVAL:
        target = _pre_approval_status(session, book_id, files_root)  # a coloring book has no quality review
    _event(session, book_id, target, actor=OWNER, note=note,
           approval_id=approval.id if approval and action in NEEDS_VALID_APPROVAL | {"mark_published",
                                                                                    "mark_rejected"} else None)
    if action == "mark_submitted":
        row = publication(session, book_id)
        row.submitted_on = row.submitted_on or date.today()
        session.flush()
    return target


def history(session: Session, book_id: str) -> list[ColoringEvent]:
    return list(session.scalars(select(ColoringEvent).where(ColoringEvent.book_id == book_id)
                                .order_by(ColoringEvent.id.desc())))


def asin_in_use(session: Session, asin: str, *, book_id: str | None = None) -> str | None:
    """Why this ASIN cannot be recorded for the coloring book (None when it is free)."""
    other = session.scalar(select(ColoringPublication).where(ColoringPublication.asin == asin))
    if other is not None and other.book_id != book_id:
        return f"ASIN {asin} is already recorded for another coloring book."
    if session.scalar(select(Publication).where(Publication.asin == asin).limit(1)) is not None:
        return f"ASIN {asin} is already recorded for one of your written books."
    if session.scalar(select(Competitor).where(Competitor.asin == asin).limit(1)) is not None:
        return f"ASIN {asin} belongs to a competitor book in your research, not to this book."
    return None


def record_asin(session: Session, book_id: str, asin: str, token: str | None, *, published_on: date | None = None,
                notes: str | None = None) -> ColoringPublication:
    """Record the paperback ASIN KDP gave the coloring book. Typed by the owner; nothing is looked up online."""
    auth.require_owner(session, token)
    _book(session, book_id)
    row = publication(session, book_id)
    if row.status not in ASIN_STATUSES:
        raise ColoringKdpError("Record an ASIN after you have submitted the book on KDP.")
    try:
        value = normalize_asin(asin)
    except AmazonUrlError as exc:
        raise ColoringKdpError(str(exc)) from None
    if problem := asin_in_use(session, value, book_id=book_id):
        raise ColoringKdpError(problem)
    old = row.asin
    row.asin = value
    row.marketplace = lst.load_rules(session).marketplace
    if published_on is not None:
        row.published_on = published_on
    if notes is not None:
        row.notes = notes.strip()[:2000] or None
    session.flush()
    record_audit(session, _act(session, book_id, "asin_recorded"), actor=OWNER,
                 entity_type="coloring_book", entity_id=book_id,
                 details={"asin": value, "previous": old})
    return row


# --- export -------------------------------------------------------------------------------------

def export_package(session: Session, book_id: str, files_root: Path) -> tuple[str, bytes]:
    """A zip of exactly what was approved, with a manifest of hashes. Only while the approval is valid."""
    result = sync(session, book_id, files_root)
    approval = result.approval
    if approval is None:
        raise ColoringKdpError("There is no valid approval. Approve the book first; the package contains only "
                               "approved files.")
    book = _book(session, book_id)
    listing = get_listing(session, approval.listing_id)
    data = listing_data(listing)
    manifest_files = {}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        def add(name: str, content: bytes) -> None:
            zf.writestr(name, content)
            manifest_files[name] = {"sha256": hashlib.sha256(content).hexdigest(), "bytes": len(content)}

        for kind, name in PACKAGE_NAMES.items():
            _, content, _ = cs.read_file(files_root, book, kind)
            add(f"files/{name}", content)
        add("listing/description.txt", read_listing_file(files_root, listing, "description"))
        add("listing/listing-metadata.json", read_listing_file(files_root, listing, "metadata"))
        snapshot = json.loads(listing.snapshot_json)
        steps = "\n".join(f"{i}. {s}" for i, s in enumerate(guided_steps(data, snapshot), 1))
        add("KDP-STEPS.md", (f"# Publishing on KDP: {data.title}\n\nThis app does not publish anything. Follow "
                             f"these steps yourself on KDP's website.\n\n{steps}\n\n## AI content questions\n\n"
                             f"{ai_note(kind_key(book), designed=cs.is_designed(book))}\n").encode("utf-8"))
        manifest = {
            "format": "kdp-autopilot-approved-package", "book_kind": book_kind_name(book), "app_version": __version__,
            "coloring_book_id": book_id,
            "approval": {"id": approval.id, "approved_at": approval.approved_at, "fingerprint": approval.fingerprint,
                         "approved_items": approved_items(approval)},
            "files": manifest_files,
            "notice": "Only the owner can submit this book, on KDP's own website.",
        }
        zf.writestr("manifest.json", json.dumps(manifest, indent=2, default=str))
    record_audit(session, cs._act(book, "package_exported"), actor=OWNER,
                 entity_type="coloring_book", entity_id=book_id,
                 details={"approval": approval.id, "files": len(manifest_files)})
    return f"{cs.file_slug(data.title)}-approved-package-{approval.id}.zip", buf.getvalue()


# --- deleting ------------------------------------------------------------------------------------

def deletion_problem(session: Session, book_id: str) -> str | None:
    """Why a coloring book must be kept (None when it can be deleted)."""
    if session.scalar(select(ColoringApproval.id).where(ColoringApproval.book_id == book_id).limit(1)) is not None \
            or session.scalar(select(ColoringEvent.id).where(ColoringEvent.book_id == book_id).limit(1)) is not None:
        return ("This book was approved for KDP, so it is kept with its approval history. Put it on hold in the "
                "Publishing Manager instead.")
    return None


def delete_records(session: Session, book_id: str, files_root: Path) -> None:
    """Remove a never-approved book's listings, listing files and status row (before the book itself)."""
    if problem := deletion_problem(session, book_id):
        raise ColoringKdpError(problem)
    for row in session.scalars(select(ColoringListing).where(ColoringListing.book_id == book_id)):
        session.delete(row)
    row = session.get(ColoringPublication, book_id)
    if row is not None:
        session.delete(row)
    session.flush()
    folder = Path(files_root) / FILES_DIR / book_id
    if folder.is_dir():
        import shutil

        shutil.rmtree(folder, ignore_errors=True)
