"""KDP Listing Builder service (spec section 11): listing versions, their files and their checks.

A listing is saved as an append-only version tied to one approved manuscript
version, its newest production build and cover design, and the owner's
rights and AI declaration. Saving writes the two production files the spec
names, the book description TXT and the listing metadata JSON, to the data
folder and records their SHA-256 hashes. Quality Control reads the newest
listing of the approved version for its metadata and description checks.

Nothing here contacts Amazon or KDP.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from dataclasses import dataclass, replace
from pathlib import Path

from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from kdp_autopilot.db.models import (
    ComplianceDeclaration,
    Competitor,
    ListingVersion,
    ManuscriptVersion,
    Project,
    UserSetting,
)
from kdp_autopilot.domain.enums import AssetKind, BookFormat, CheckStatus, ListingCheckGroup
from kdp_autopilot.listing.draft import Draft, build_draft
from kdp_autopilot.listing.model import BuildInfo, CompetitorInfo, ListingContext, ListingData
from kdp_autopilot.listing.rules import (
    DEFAULT_RULES,
    ListingRules,
    kindle_delivery_cost,
    kindle_royalty,
    minimum_paperback_price,
    paperback_royalty,
    printing_cost,
    rules_from_json,
)
from kdp_autopilot.listing.validate import (
    ListingCheck,
    check_from_dict,
    description_text,
    overall_status,
    validate_listing,
)
from kdp_autopilot.quality.reference_lists import BUILTIN_TRADEMARKS
from kdp_autopilot.quality.text import plain_text
from kdp_autopilot.services import manuscripts as ms
from kdp_autopilot.services import originality as og
from kdp_autopilot.services import production as prod
from kdp_autopilot.services.audit import record_audit

OWNER = "owner"
RULES_KEY = "listing.kdp_rules"
FILES_DIR = "listing"


class ListingError(ValueError):
    """A request was refused (shown to the owner as is)."""


# --- rules profile ----------------------------------------------------------------------------

def load_rules(session: Session) -> ListingRules:
    row = session.scalar(select(UserSetting).where(UserSetting.key == RULES_KEY))
    if row is None:
        return DEFAULT_RULES
    try:
        return rules_from_json(row.value)
    except (ValidationError, ValueError):
        return DEFAULT_RULES


def rules_are_customised(session: Session) -> bool:
    return session.scalar(select(UserSetting).where(UserSetting.key == RULES_KEY)) is not None


def save_rules(session: Session, raw_json: str, *, actor: str = OWNER) -> ListingRules:
    try:
        rules = ListingRules.model_validate_json(raw_json)
    except (ValidationError, ValueError) as exc:
        first = exc.errors()[0] if isinstance(exc, ValidationError) and exc.errors() else None
        where = ".".join(str(p) for p in first["loc"]) + ": " if first and first.get("loc") else ""
        raise ListingError(f"The rules are not valid. {where}{first['msg'] if first else exc}") from None
    row = session.scalar(select(UserSetting).where(UserSetting.key == RULES_KEY))
    value = rules.model_dump_json()
    if row is None:
        session.add(UserSetting(key=RULES_KEY, value=value))
    else:
        row.value = value
    session.flush()
    record_audit(session, "listing_rules_saved", actor=actor, entity_type="user_setting", entity_id=RULES_KEY)
    return rules


def reset_rules(session: Session, *, actor: str = OWNER) -> ListingRules:
    row = session.scalar(select(UserSetting).where(UserSetting.key == RULES_KEY))
    if row is not None:
        session.delete(row)
        session.flush()
        record_audit(session, "listing_rules_reset", actor=actor, entity_type="user_setting", entity_id=RULES_KEY)
    return DEFAULT_RULES


# --- context ------------------------------------------------------------------------------

def latest_declaration(session: Session, project_id: str) -> ComplianceDeclaration | None:
    return session.scalar(select(ComplianceDeclaration).where(ComplianceDeclaration.project_id == project_id)
                          .order_by(ComplianceDeclaration.id.desc()).limit(1))


def _competitors(session: Session, project: Project) -> tuple[list[CompetitorInfo], list[CompetitorInfo]]:
    """(competitors in this book's niche, every competitor in research)."""
    def info(c: Competitor) -> CompetitorInfo:
        fmt = c.book_format
        return CompetitorInfo(c.title, c.author, c.category, c.price_cents,
                              None if fmt is None else fmt == BookFormat.PAPERBACK,
                              None if fmt is None else fmt == BookFormat.KINDLE)
    every = list(session.scalars(select(Competitor)))
    niche = [info(c) for c in every if project.niche_id is not None and c.niche_id == project.niche_id]
    return niche, [info(c) for c in every]


def build_info(session: Session, version: ManuscriptVersion, files_root: Path | None) -> BuildInfo | None:
    build = prod.latest_build(session, version.id)
    if build is None:
        return None
    files = prod.build_files(build)
    epub = files.get(AssetKind.EPUB)
    ok = files_root is not None and not prod.integrity_problems(files_root, build)
    return BuildInfo(build_id=build.id, trim_key=build.trim_key, paper=build.paper, bleed=build.bleed,
                     page_count=build.page_count, spine_width_in=build.spine_width_in,
                     has_interior=AssetKind.INTERIOR_PDF in files, has_cover_pdf=AssetKind.COVER_PDF in files,
                     has_epub=epub is not None, has_kindle_cover=AssetKind.KINDLE_COVER_JPG in files,
                     epub_size_bytes=epub.size_bytes if epub else 0, files_ok=ok,
                     matches_version=build.version_hash == version.content_hash)


def cover_author(session: Session, version: ManuscriptVersion) -> tuple[int | None, str | None]:
    """(cover design id, author on it): the newest build's design, else the newest saved design."""
    build = prod.latest_build(session, version.id)
    row = build.cover_design if build is not None else prod.latest_cover_design(session,
                                                                               version.manuscript.project_id)
    if row is None:
        return None, None
    return row.id, prod.design_model(row).author


def context_for(session: Session, version: ManuscriptVersion, files_root: Path | None) -> ListingContext:
    manuscript = version.manuscript
    project = manuscript.project
    chapters, _, _ = og.version_texts(session, version)
    toc = tuple(entry["title"] for entry, _ in ms.version_chapters(session, version))
    niche, every = _competitors(session, project)
    decl = latest_declaration(session, project.id)
    try:
        outcomes = tuple(str(o) for o in json.loads(manuscript.learning_outcomes_json or "[]") if str(o).strip())
    except ValueError:
        outcomes = ()
    premise = manuscript.concept.premise if manuscript.concept is not None else None
    _, author = cover_author(session, version)
    return ListingContext(
        version_title=version.title, version_subtitle=version.subtitle, book_type=project.book_type,
        chapter_titles=toc, book_text="\n\n".join(plain_text(c.content) for c in chapters),
        niche_name=project.niche.name if project.niche else None, target_reader=manuscript.target_reader,
        age_range=manuscript.age_range, cover_author=author, build=build_info(session, version, files_root),
        rights_basis=decl.rights_basis if decl else None, ai_text=decl.ai_text if decl else None,
        ai_images=decl.ai_images if decl else None, ai_translation=decl.ai_translation if decl else None,
        # Names and titles are checked against every competitor; prices and categories come from this niche.
        competitors=tuple(niche) + tuple(c for c in every if c not in niche),
        trademarks=tuple(BUILTIN_TRADEMARKS) + tuple(og.load_watchlist(session)),
        premise=premise, learning_outcomes=outcomes,
    )


def _niche_only(ctx: ListingContext, session: Session, project: Project) -> ListingContext:
    niche, _ = _competitors(session, project)
    return replace(ctx, competitors=tuple(niche))


def approved_version(session: Session, project_id: str) -> ManuscriptVersion:
    project = session.get(Project, project_id)
    if project is None:
        raise ListingError(f"Project {project_id} does not exist.")
    if project.manuscript is None:
        raise ListingError("The book has no manuscript yet.")
    newest = ms.latest_version(session, project.manuscript.id)
    if newest is None or newest.locked_at is None:
        raise ListingError("Approve the newest manuscript version in the Manuscript Editor first.")
    return newest


def draft_for(session: Session, project_id: str, files_root: Path | None) -> Draft:
    version = approved_version(session, project_id)
    ctx = context_for(session, version, files_root)
    project = version.manuscript.project
    # Draft prices and categories only from this book's niche.
    return build_draft(_niche_only(ctx, session, project), load_rules(session))


# --- saving --------------------------------------------------------------------------------

def _canonical(data) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), default=str)


def _write_once(files_root: Path, rel: str, data: bytes) -> None:
    base = (Path(files_root) / FILES_DIR).resolve()
    path = (Path(files_root) / rel).resolve()
    if base not in path.parents:
        raise ListingError("Unsafe listing file path.")
    if path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == hashlib.sha256(data).hexdigest():
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)
    os.replace(tmp, path)


def file_path(files_root: Path, rel: str) -> Path:
    base = (Path(files_root) / FILES_DIR).resolve()
    path = (Path(files_root) / rel).resolve()
    if base not in path.parents:
        raise ListingError("Unsafe listing file path.")
    return path


def snapshot_for(session: Session, version: ManuscriptVersion, ctx: ListingContext, data: ListingData,
                 rules: ListingRules) -> dict:
    """The facts the listing was made for: versions, specifications, prices and declaration."""
    project_id = version.manuscript.project_id
    build = prod.latest_build(session, version.id)
    design_id, author = cover_author(session, version)
    decl = latest_declaration(session, project_id)
    b = ctx.build
    pricing: dict = {}
    if b is not None:
        pricing["paperback_printing_cost"] = printing_cost(rules, b.paper, b.page_count, b.trim_key)
        pricing["paperback_minimum_price"] = minimum_paperback_price(rules, b.paper, b.page_count,
                                                                    b.trim_key)
        pricing["kindle_delivery_cost"] = kindle_delivery_cost(rules, b.epub_size_bytes)
        if data.paperback_price:
            pricing["paperback_royalty_estimate"] = paperback_royalty(rules, data.paperback_price, b.paper,
                                                                      b.page_count, b.trim_key)
        if data.kindle_price:
            pricing["kindle_royalty_estimate"] = kindle_royalty(rules, data.kindle_price,
                                                                data.kindle_royalty_plan.value == "70",
                                                                b.epub_size_bytes)
    return {
        "manuscript_version": {"id": version.id, "number": version.version_no, "hash": version.content_hash,
                               "title": version.title, "subtitle": version.subtitle, "words": version.word_count},
        "production_build": None if build is None else {
            "id": build.id, "trim": build.trim_key, "paper": build.paper.value, "bleed": build.bleed,
            "pages": build.page_count, "spine_width_in": build.spine_width_in,
            "files": {role.value: {"name": a.filename, "sha256": a.sha256, "bytes": a.size_bytes}
                      for role, a in prod.build_files(build).items()}},
        "cover_design": None if design_id is None else {"id": design_id, "author": author},
        "declaration": None if decl is None else {
            "id": decl.id, "rights_basis": decl.rights_basis.value, "ai_text": decl.ai_text.value,
            "ai_images": decl.ai_images.value, "ai_translation": decl.ai_translation.value},
        "pricing_estimates": pricing,
        "notice": "Royalties are estimates from your listing rules. Nothing here predicts or guarantees sales "
                  "or ranking.",
    }


def save_listing(session: Session, files_root: Path, project_id: str, data: ListingData, *,
                 actor: str = OWNER) -> ListingVersion:
    """Check and save a new listing version, writing its description TXT and metadata JSON."""
    version = approved_version(session, project_id)
    rules = load_rules(session)
    ctx = context_for(session, version, files_root)
    checks = validate_listing(data, ctx, rules)
    snapshot = snapshot_for(session, version, ctx, data, rules)
    listing_dict = data.model_dump(mode="json")
    content_hash = hashlib.sha256(_canonical({"listing": listing_dict, "snapshot": snapshot}).encode()).hexdigest()
    number = (session.scalar(select(func.max(ListingVersion.listing_no))
                             .where(ListingVersion.project_id == project_id)) or 0) + 1
    description = (data.description + "\n").encode("utf-8")
    metadata = {
        "format": "kdp-autopilot-listing-metadata", "format_version": 1, "project_id": project_id,
        "listing_number": number, "content_hash": content_hash, "listing": listing_dict, "snapshot": snapshot,
        "description_plain_text": description_text(data.description),
        "checks": [c.to_dict() for c in checks], "rules": json.loads(rules.model_dump_json()),
        "notice": "Enter these details on KDP yourself. This file is not uploaded anywhere by this app.",
    }
    meta_bytes = (json.dumps(metadata, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    d_sha, m_sha = hashlib.sha256(description).hexdigest(), hashlib.sha256(meta_bytes).hexdigest()
    d_rel = f"{FILES_DIR}/{project_id}/listing-{number:03d}-{d_sha[:12]}-description.txt"
    m_rel = f"{FILES_DIR}/{project_id}/listing-{number:03d}-{m_sha[:12]}-metadata.json"
    _write_once(files_root, d_rel, description)
    _write_once(files_root, m_rel, meta_bytes)
    build = prod.latest_build(session, version.id)
    design_id, _ = cover_author(session, version)
    decl = latest_declaration(session, project_id)
    row = ListingVersion(
        project_id=project_id, listing_no=number, manuscript_version_id=version.id,
        production_build_id=build.id if build else None, cover_design_id=design_id,
        declaration_id=decl.id if decl else None, data_json=_canonical(listing_dict), snapshot_json=_canonical(snapshot),
        rules_json=rules.model_dump_json(), checks_json=json.dumps([c.to_dict() for c in checks]),
        overall_status=overall_status(checks).value, content_hash=content_hash,
        description_rel_path=d_rel, description_sha256=d_sha, metadata_rel_path=m_rel, metadata_sha256=m_sha,
        created_by=actor,
    )
    session.add(row)
    session.flush()
    record_audit(session, "listing_saved", actor=actor, entity_type="project", entity_id=project_id,
                 details={"listing": row.id, "number": number, "status": row.overall_status,
                          "manuscript_version": version.id, "build": row.production_build_id})
    return row


# --- reading -------------------------------------------------------------------------------

def get_listing(session: Session, listing_id: int) -> ListingVersion:
    row = session.get(ListingVersion, listing_id)
    if row is None:
        raise ListingError(f"Listing {listing_id} does not exist.")
    return row


def latest_listing(session: Session, project_id: str) -> ListingVersion | None:
    return session.scalar(select(ListingVersion).where(ListingVersion.project_id == project_id)
                          .order_by(ListingVersion.listing_no.desc()).limit(1))


def listing_for_version(session: Session, version_id: int) -> ListingVersion | None:
    """The newest listing saved, if it was made for this manuscript version."""
    version = session.get(ManuscriptVersion, version_id)
    if version is None:
        return None
    row = latest_listing(session, version.manuscript.project_id)
    return row if row is not None and row.manuscript_version_id == version_id else None


def project_listings(session: Session, project_id: str) -> list[ListingVersion]:
    return list(session.scalars(select(ListingVersion).where(ListingVersion.project_id == project_id)
                                .order_by(ListingVersion.listing_no.desc())))


def listing_data(row: ListingVersion) -> ListingData:
    return ListingData.model_validate_json(row.data_json)


def listing_snapshot(row: ListingVersion) -> dict:
    return json.loads(row.snapshot_json)


def listing_checks(row: ListingVersion) -> list[ListingCheck]:
    return [check_from_dict(c) for c in json.loads(row.checks_json)]


def file_problems(files_root: Path, row: ListingVersion) -> list[str]:
    problems = []
    for label, rel, sha in (("description TXT", row.description_rel_path, row.description_sha256),
                            ("listing metadata JSON", row.metadata_rel_path, row.metadata_sha256)):
        try:
            path = file_path(files_root, rel)
        except ListingError as exc:
            problems.append(str(exc))
            continue
        if not path.is_file():
            problems.append(f"The {label} of listing {row.listing_no} is missing from the data folder.")
        elif hashlib.sha256(path.read_bytes()).hexdigest() != sha:
            problems.append(f"The {label} of listing {row.listing_no} changed on disk since it was saved.")
    return problems


def read_file(files_root: Path, row: ListingVersion, which: str) -> bytes:
    rel, sha = ((row.description_rel_path, row.description_sha256) if which == "description"
                else (row.metadata_rel_path, row.metadata_sha256))
    data = file_path(files_root, rel).read_bytes()
    if hashlib.sha256(data).hexdigest() != sha:
        raise ListingError("The listing file changed on disk since it was saved. Save the listing again.")
    return data


def stale_reasons(session: Session, row: ListingVersion, files_root: Path | None) -> list[str]:
    """Why a saved listing no longer matches the book (empty when it is current)."""
    reasons = []
    version = session.get(ManuscriptVersion, row.manuscript_version_id)
    newest = ms.latest_version(session, version.manuscript_id)
    if newest is None or newest.id != version.id:
        reasons.append("The listing was made for an older manuscript version.")
    build = prod.latest_build(session, version.id)
    if (build.id if build else None) != row.production_build_id:
        reasons.append("A newer production build exists; save the listing again so its specifications match.")
    design_id, _ = cover_author(session, version)
    if design_id != row.cover_design_id:
        reasons.append("The cover design changed after the listing was saved.")
    decl = latest_declaration(session, row.project_id)
    if (decl.id if decl else None) != row.declaration_id:
        reasons.append("The rights and AI declaration changed after the listing was saved.")
    if load_rules(session).model_dump_json() != row.rules_json:
        reasons.append("Your listing rules changed after the listing was saved.")
    if files_root is None:
        reasons.append("The listing files could not be re-checked from here. Run the checks from the app.")
    else:
        reasons.extend(file_problems(files_root, row))
    return reasons


@dataclass(frozen=True)
class ListingSummary:
    """What Quality Control needs from the newest listing of a version."""

    listing_id: int
    listing_no: int
    checks: tuple[ListingCheck, ...]
    stale: tuple[str, ...]

    def group(self, group: ListingCheckGroup) -> list[ListingCheck]:
        return [c for c in self.checks if c.group == group]


def summary_for_version(session: Session, version: ManuscriptVersion, files_root: Path | None
                        ) -> ListingSummary | None:
    row = listing_for_version(session, version.id)
    if row is None:
        return None
    return ListingSummary(row.id, row.listing_no, tuple(listing_checks(row)),
                          tuple(stale_reasons(session, row, files_root)))


def listing_blockers(row: ListingVersion) -> list[ListingCheck]:
    return [c for c in listing_checks(row) if c.status in (CheckStatus.FAIL, CheckStatus.NOT_EVALUABLE)]
