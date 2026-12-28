"""Taking an approved book to KDP by hand: its files one by one, and "I submitted it" in one step (v0.25).

Works for written books and for books made on the maker pages. Both publishing services
(``services.publishing`` and ``services.coloring_publishing``) offer the same functions, so this module takes the
one that owns the book as ``service``. Nothing here contacts Amazon or KDP.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.orm import Session

from kdp_autopilot.db.models import ColoringBook, Project
from kdp_autopilot.domain.enums import AssetKind, PublicationStatus
from kdp_autopilot.listing import kdp_sheet as ks
from kdp_autopilot.services import coloring as cs
from kdp_autopilot.services import coloring_publishing as cp
from kdp_autopilot.services import page_look as pl
from kdp_autopilot.services import production as prod
from kdp_autopilot.services import publishing as pub

LABELS = {ks.INSIDE: "Inside pages (PDF)", ks.COVER: "Paperback cover (PDF)", ks.EPUB: "Kindle eBook (EPUB)",
          ks.KINDLE_COVER: "Kindle cover (JPG)"}
MIME = {ks.INSIDE: "application/pdf", ks.COVER: "application/pdf", ks.EPUB: "application/epub+zip",
        ks.KINDLE_COVER: "image/jpeg"}
ROLES = {ks.INSIDE: AssetKind.INTERIOR_PDF, ks.COVER: AssetKind.COVER_PDF, ks.EPUB: AssetKind.EPUB,
         ks.KINDLE_COVER: AssetKind.KINDLE_COVER_JPG}
MADE_FILES = {ks.INSIDE: "interior", ks.COVER: "cover"}


class KdpUploadError(ValueError):
    """A request was refused (shown to the owner as is)."""


@dataclass(frozen=True)
class UploadFile:
    key: str
    label: str
    name: str
    mime: str
    data: bytes


def service_for(session: Session, book_id: str):
    """The publishing service that owns this book."""
    if session.get(Project, book_id) is not None:
        return pub
    if session.get(ColoringBook, book_id) is not None:
        return cp
    raise KdpUploadError("That book does not exist any more.")


def _approved(session: Session, service, book_id: str, files_root: Path):
    """The approval in force, checked again now (the page check included), or a refusal."""
    approval = service.sync(session, book_id, files_root).approval
    if approval is None:
        raise KdpUploadError("There is no valid approval. Approve the book first; only approved files can be saved.")
    return approval


def sheets(session: Session, book_id: str) -> list[ks.Sheet]:
    """What to enter on KDP, from the approved listing (nothing without an approval)."""
    service = service_for(session, book_id)
    approval = service.current_approval(session, book_id)
    if approval is None:
        return []
    return ks.sheets(service.approved_listing_data(session, approval), service.sheet_facts(session, approval))


def upload_files(session: Session, book_id: str, files_root: Path) -> list[UploadFile]:
    """Every file KDP needs for the approved formats, each read back and compared with the approved hash."""
    service = service_for(session, book_id)
    approval = _approved(session, service, book_id, files_root)
    facts = service.sheet_facts(session, approval)
    items = service.approved_items(approval)
    out = []
    for key in ks.file_keys(service.approved_listing_data(session, approval)):
        try:
            data, sha = (_written(session, files_root, approval, items, key) if service is pub else
                         _made(session, files_root, book_id, items, key))
        except (prod.ProductionError, cs.ColoringError) as exc:
            raise KdpUploadError(str(exc)) from exc
        if hashlib.sha256(data).hexdigest() != sha:
            raise KdpUploadError(f"{LABELS[key]} is not the file you approved. Look at the book again and approve it.")
        out.append(UploadFile(key, LABELS[key], facts.file_name(key), MIME[key], data))
    return out


def _written(session: Session, files_root: Path, approval, items: dict, key: str) -> tuple[bytes, str]:
    role = ROLES[key]
    files = prod.build_files(prod.get_build(session, approval.production_build_id))
    if role not in files:
        raise KdpUploadError(f"The approved files have no {LABELS[key]}.")
    return prod.read_asset(files_root, files[role]), items["build"]["files"][role.value]


def _made(session: Session, files_root: Path, book_id: str, items: dict, key: str) -> tuple[bytes, str]:
    _, data, _ = cs.read_file(files_root, session.get(ColoringBook, book_id), MADE_FILES[key])
    return data, items["book"]["files"][MADE_FILES[key]]


def print_files(session: Session, book_id: str, files_root: Path) -> tuple[pl.PrintFiles, bool]:
    """The approved inside pages to make listing pictures from, and whether they are printed to the edge."""
    service = service_for(session, book_id)
    approval = _approved(session, service, book_id, files_root)
    if service is pub:
        files = pl.written_files(session, files_root, prod.get_build(session, approval.production_build_id))
    else:
        files = pl.made_files(files_root, session.get(ColoringBook, book_id))
    if files is None:
        raise KdpUploadError("This book has no print file to take pictures from.")
    return files, service.sheet_facts(session, approval).bleed


def record_submitted(session: Session, book_id: str, token: str | None, files_root: Path) -> PublicationStatus:
    """The owner says they submitted the book on KDP. The checklist must be complete (the service checks it)."""
    service = service_for(session, book_id)
    if _status(session, service, book_id) == PublicationStatus.OWNER_APPROVED:
        service.transition(session, book_id, "start_submission", token, files_root)
    return service.transition(session, book_id, "mark_submitted", token, files_root)


def _status(session: Session, service, book_id: str) -> PublicationStatus:
    return session.get(Project, book_id).status if service is pub else cp.status_of(session, book_id)
