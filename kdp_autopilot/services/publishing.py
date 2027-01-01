"""Publishing Manager (spec section 12): owner approval, status tracking, checklist, export and ASINs.

* Only the signed-in owner can approve publication or change a publishing
  status, and approval also needs the password re-entered.
* An approval records the exact manuscript version and its hash, the cover
  design, the production build and the hash of every production file, the
  listing version and the hashes of its description TXT and metadata JSON,
  the rights and AI declaration, the quality report and the originality
  report, with the time and a fingerprint (SHA-256) of all of these.
* Before every status change, export and page view the approval is checked
  against the current state and the files on disk. If anything approved
  changed, the approval is invalidated for good (with the reason), and a book
  that was approved or being submitted goes back to quality review.
* Nothing is ever submitted. This app does not connect to Amazon or KDP. The
  owner uploads the files on KDP's own website, then records here what
  happened (submitted, published with its ASIN, rejected).
"""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from kdp_autopilot import __version__
from kdp_autopilot.db.models import (
    ColoringPublication,
    Competitor,
    Project,
    Publication,
    PublicationApproval,
    PublicationEvent,
    UserSetting,
)
from kdp_autopilot.domain.enums import (
    PUBLICATION_FORMAT_LABELS,
    PUBLICATION_STATUS_LABELS,
    AssetKind,
    PublicationFormat,
    PublicationStatus,
)
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.listing.kdp_sheet import BookFacts, facts_from_written
from kdp_autopilot.logging_setup import get_logger
from kdp_autopilot.research.amazon_urls import KDP_URL, AmazonUrlError, canonical_url, normalize_asin
from kdp_autopilot.services import gate as pg
from kdp_autopilot.services import listing as lst
from kdp_autopilot.services import manuscripts as ms
from kdp_autopilot.services import owner_auth as auth
from kdp_autopilot.services import page_look as pl
from kdp_autopilot.services import production as prod
from kdp_autopilot.services import quality as qc
from kdp_autopilot.services import verification as vf
from kdp_autopilot.services.audit import record_audit
from kdp_autopilot.verify.contents import FileReport

log = get_logger("services.publishing")
OWNER = "owner"
VERIFIED = "verification"
CHECKLIST_KEY = "publishing.checklist."
S = PublicationStatus

# The owner's own actions. (from status, action) -> to status. "approve" has its own function.
TRANSITIONS: dict[tuple[PublicationStatus, str], PublicationStatus] = {
    (S.OWNER_APPROVED, "withdraw"): S.READY_FOR_APPROVAL,
    (S.OWNER_APPROVED, "start_submission"): S.SUBMISSION_IN_PROGRESS,
    (S.SUBMISSION_IN_PROGRESS, "cancel_submission"): S.OWNER_APPROVED,
    (S.SUBMISSION_IN_PROGRESS, "mark_submitted"): S.SUBMITTED,
    (S.SUBMITTED, "mark_published"): S.PUBLISHED,
    (S.SUBMITTED, "mark_rejected"): S.REJECTED,
    (S.REJECTED, "reopen"): S.QUALITY_REVIEW,
    (S.PUBLISHED, "reopen"): S.QUALITY_REVIEW,
}
ACTION_LABELS = {
    "approve": "Approve for publication", "withdraw": "Withdraw my approval",
    "start_submission": "I am starting the upload on KDP", "cancel_submission": "Stop: I have not submitted",
    "mark_submitted": "I submitted it on KDP", "mark_published": "KDP published it",
    "mark_rejected": "KDP rejected it", "reopen": "Reopen to make changes", "hold": "Put on hold",
    "resume": "Take off hold",
}
NEEDS_VALID_APPROVAL = {"start_submission", "mark_submitted"}
NEEDS_NOTE = {"mark_rejected", "hold"}
APPROVAL_LIVE = {S.OWNER_APPROVED, S.SUBMISSION_IN_PROGRESS}

FILE_NAMES = {AssetKind.INTERIOR_PDF: "paperback-interior.pdf", AssetKind.COVER_PDF: "paperback-cover.pdf",
              AssetKind.EPUB: "kindle-ebook.epub", AssetKind.KINDLE_COVER_JPG: "kindle-cover.jpg",
              AssetKind.FRONT_COVER_PNG: "front-cover.png", AssetKind.MANUSCRIPT_DOCX: "manuscript.docx",
              AssetKind.MANUSCRIPT_MARKDOWN: "manuscript.md"}


class PublishingError(ValueError):
    """A request was refused (shown to the owner as is)."""


ERROR = PublishingError  # the name both publishing services give their refusal


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _project(session: Session, project_id: str) -> Project:
    project = session.get(Project, project_id)
    if project is None:
        raise PublishingError(f"Project {project_id} does not exist.")
    return project


def _canonical(data) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), default=str)


# --- what an approval covers -----------------------------------------------------------------------

@dataclass
class Snapshot:
    items: dict = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)
    print_files: pl.PrintFiles | None = None  # the PDFs to look through (not part of what an approval records)
    page_report: pl.PageReport | None = None
    puzzle_report: FileReport | None = None  # of a puzzle book: every puzzle solved again from the printed pages

    @property
    def fingerprint(self) -> str:
        return hashlib.sha256(_canonical(self.items).encode()).hexdigest()


def current_items(session: Session, project_id: str, files_root: Path) -> Snapshot:
    """Every id and file hash an approval would cover now, and anything that stops approval."""
    out = Snapshot()
    _check_pages(session, project_id, files_root, out)  # first: the gate reads its kept result
    gate = qc.readiness(session, project_id)
    version = gate.version
    if version is None or version.locked_at is None:
        out.problems.append("Approve the newest manuscript version in the Manuscript Editor first.")
        return out
    state = ms.current_state(session, version.manuscript)
    out.items["manuscript"] = {"version_id": version.id, "number": version.version_no,
                               "hash": version.content_hash, "chapters_now": state.content_hash}
    build = prod.latest_build(session, version.id)
    if build is None:
        out.problems.append("Build the production files in Cover Studio first.")
    else:
        out.items["build"] = {"id": build.id, "version_hash": build.version_hash,
                              "files": {role.value: a.sha256 for role, a in prod.build_files(build).items()}}
        out.problems.extend(prod.integrity_problems(files_root, build))
        out.items["cover_design"] = {"id": build.cover_design_id}
        newest_design = prod.latest_cover_design(session, project_id)
        out.items["newest_cover_design"] = {"id": newest_design.id if newest_design else None}
    listing = lst.listing_for_version(session, version.id)
    if listing is None:
        out.problems.append("Save the KDP listing in the KDP Listing Builder first.")
    else:
        out.items["listing"] = {"id": listing.id, "number": listing.listing_no, "hash": listing.content_hash,
                                "description_sha256": listing.description_sha256,
                                "metadata_sha256": listing.metadata_sha256}
        out.problems.extend(lst.file_problems(files_root, listing))
    decl = qc.latest_declaration(session, project_id)
    if decl is None:
        out.problems.append("Record the rights and AI declaration in Quality Control first.")
    else:
        out.items["declaration"] = {"id": decl.id, "rights_basis": decl.rights_basis.value,
                                    "ai_text": decl.ai_text.value, "ai_images": decl.ai_images.value,
                                    "ai_translation": decl.ai_translation.value}
    if gate.quality is not None:
        out.items["quality_report"] = {"id": gate.quality.id, "reviewed": gate.quality.reviewed_at is not None,
                                       "status": gate.quality.overall_status.value}
    if gate.originality is not None:
        out.items["originality_report"] = {"id": gate.originality.id,
                                           "reviewed": gate.originality.reviewed_at is not None}
    if not gate.ready:
        out.problems.extend(gate.reasons)
    # The check behind the decision (v0.38): which text, which files were opened, and what the owner explained.
    out.items[VERIFIED] = pg.stamp(session, project_id, files_root)
    return out


def _check_pages(session: Session, project_id: str, files_root: Path, out: Snapshot) -> None:
    """Run the page check on the newest build's PDFs and open its PDF, EPUB and Word file (or take the kept results), when
    those files can be trusted."""
    manuscript = _project(session, project_id).manuscript
    version = ms.latest_version(session, manuscript.id) if manuscript is not None else None
    build = prod.latest_build(session, version.id) if version is not None else None
    if build is None or prod.integrity_problems(files_root, build):
        return
    out.print_files = pl.written_files(session, files_root, build)
    if out.print_files is not None:
        out.page_report = pl.report_for(session, out.print_files)
    vf.check_files(session, files_root, build)


_ITEM_REASONS = {
    "manuscript": "The manuscript changed (a new version, or chapters edited after approval).",
    "build": "The production build or one of its files changed.",
    "cover_design": "The cover design changed.",
    "newest_cover_design": "A newer cover design was saved.",
    "listing": "The KDP listing or its description or metadata file changed.",
    "declaration": "The rights and AI declaration changed.",
    "quality_report": "The quality report changed (new checks were run).",
    "originality_report": "The originality report changed.",
    "verification": "What the publication check rests on changed (its text, its files, an explanation of yours, or a source that says something else).",
}


def approved_items(approval: PublicationApproval) -> dict:
    return json.loads(approval.approved_items_json)


def approval_problems(session: Session, approval: PublicationApproval, files_root: Path) -> list[str]:
    """Why an approval no longer matches the book (empty while it is valid)."""
    if approval.invalidated_at is not None:
        return [approval.invalidation_reason or "The approval was invalidated."]
    now = current_items(session, approval.project_id, files_root)
    then = approved_items(approval)
    if VERIFIED not in then:  # approved before v0.38: it stays valid for the same text and files
        now.items.pop(VERIFIED, None)
    elif VERIFIED in now.items:  # or by v0.38, which wrote down less
        now.items[VERIFIED] = pg.fits(then[VERIFIED], now.items[VERIFIED])
    reasons = [_ITEM_REASONS.get(key, f"{key} changed.") for key in sorted(set(then) | set(now.items))
               if then.get(key) != now.items.get(key)]
    # Files that changed on disk without any database change. A new rule of the publication check cancels nothing by
    # itself: it speaks at the next approval.
    reasons.extend(p for p in now.problems if not p.startswith(pg.PREFIX) and ("changed on disk" in p or "missing" in p)
                   or p.startswith(pl.PROBLEM))  # an approval from before a page rule existed must meet it too
    if hashlib.sha256(_canonical(then).encode()).hexdigest() != approval.fingerprint:
        reasons.append("The stored approval record does not match its fingerprint.")
    return list(dict.fromkeys(reasons))


def current_approval(session: Session, project_id: str) -> PublicationApproval | None:
    """The newest approval that has not been invalidated."""
    return session.scalar(select(PublicationApproval).where(PublicationApproval.project_id == project_id,
                                                            PublicationApproval.invalidated_at.is_(None))
                          .order_by(PublicationApproval.id.desc()).limit(1))


def project_approvals(session: Session, project_id: str) -> list[PublicationApproval]:
    return list(session.scalars(select(PublicationApproval).where(PublicationApproval.project_id == project_id)
                                .order_by(PublicationApproval.id.desc())))


def _event(session: Session, project: Project, to: PublicationStatus, *, actor: str, note: str | None = None,
           approval_id: int | None = None) -> PublicationEvent:
    event = PublicationEvent(project_id=project.id, from_status=project.status, to_status=to, actor=actor,
                             note=(note or "").strip()[:2000] or None, approval_id=approval_id)
    session.add(event)
    old = project.status
    project.status = to
    session.flush()
    record_audit(session, "publication_status_changed", actor=actor, entity_type="project", entity_id=project.id,
                 details={"from": old.value, "to": to.value, "approval": approval_id, "note": event.note})
    return event


def _invalidate(session: Session, approval: PublicationApproval, reason: str, *, actor: str) -> None:
    approval.invalidated_at = _now()
    approval.invalidation_reason = reason[:2000]
    session.flush()
    record_audit(session, "publication_approval_invalidated", actor=actor, entity_type="publication_approval",
                 entity_id=str(approval.id), details={"reason": reason})


@dataclass(frozen=True)
class SyncResult:
    approval: PublicationApproval | None  # still valid after the check
    invalidated_now: list[str]  # reasons, when this check invalidated it
    warning: str | None = None  # for a book already submitted or published


def sync(session: Session, project_id: str, files_root: Path) -> SyncResult:
    """Check the current approval; invalidate it if anything approved changed."""
    project = _project(session, project_id)
    approval = current_approval(session, project_id)
    if approval is None:
        return SyncResult(None, [])
    problems = approval_problems(session, approval, files_root)
    if not problems:
        return SyncResult(approval, [])
    _invalidate(session, approval, " ".join(problems), actor="system")
    warning = None
    if project.status in APPROVAL_LIVE:
        _event(session, project, S.QUALITY_REVIEW, actor="system", approval_id=approval.id,
               note="Approval invalidated: " + " ".join(problems))
        qc.refresh_project_status(session, project)
    elif project.status in (S.SUBMITTED, S.PUBLISHED):
        warning = submitted_warning(problems)
    return SyncResult(None, problems, warning)


def submitted_warning(problems: list[str]) -> str:
    """For a book already sent to KDP: what the cancelled approval means for it."""
    if any(p.startswith(pl.PROBLEM) for p in problems):
        return ("The page check found problems in the files of this book, which you already submitted on KDP. Look at "
                "its pages below. If they are in the book on KDP too, upload corrected files there.")
    return ("Files or details changed after you approved this book. What you submitted on KDP is not affected, but "
            "approve again before you upload anything new.")


def cancelled_approval(session: Session, project_id: str) -> PublicationApproval | None:
    """The newest approval when the app cancelled it and the book has not been approved again."""
    newest = next(iter(project_approvals(session, project_id)), None)
    return newest if _cancelled_by_app(newest) else None


def _cancelled_by_app(approval) -> bool:
    reason = getattr(approval, "invalidation_reason", None) or ""
    return bool(reason) and not reason.startswith(("Withdrawn by the owner", "Reopened by the owner"))


def recheck_approvals(session_factory, files_root: Path) -> list[str]:
    """Check every approval in force against the rules of this version of the app. Run when the app starts, so a
    book approved before a rule existed doesn't stay approved until someone opens it. Returns what was cancelled."""
    from kdp_autopilot.db.models import ColoringApproval
    from kdp_autopilot.services import coloring_publishing as cp

    with session_factory() as session:
        jobs = [(sync, pid) for pid in session.scalars(select(PublicationApproval.project_id).where(
            PublicationApproval.invalidated_at.is_(None)).distinct())]
        jobs += [(cp.sync, bid) for bid in session.scalars(select(ColoringApproval.book_id).where(
            ColoringApproval.invalidated_at.is_(None)).distinct())]
    cancelled = []
    for check, book_id in jobs:
        try:
            with session_scope(session_factory) as session:
                if check(session, book_id, files_root).invalidated_now:
                    cancelled.append(book_id)
        except Exception:  # noqa: BLE001 - one unreadable book must not stop the app from starting
            log.exception("Could not re-check the approval of %s", book_id)
    return cancelled


# --- approval ------------------------------------------------------------------------------

def require_look(session: Session, snap: Snapshot, error: type[ValueError]) -> int:
    """Refuse an approval until the owner has looked at every printed page and the cover. Returns the page count."""
    if snap.print_files is None or snap.page_report is None:
        raise error("The printed pages could not be opened. Make the files again.")
    look = pl.look_at(session, snap.print_files, snap.page_report.page_count)
    if reason := pl.not_looked(look):
        raise error(reason)
    return look.page_count


def approve(session: Session, project_id: str, token: str | None, files_root: Path, *,
            note: str | None = None) -> PublicationApproval:
    """The owner's publication approval. Needs a signed-in owner who re-entered the password."""
    owner_session = auth.require_owner(session, token, fresh_password=True)
    project = _project(session, project_id)
    sync(session, project_id, files_root)
    qc.refresh_project_status(session, project)
    if project.status != S.READY_FOR_APPROVAL:
        raise PublishingError(f"The book is '{PUBLICATION_STATUS_LABELS[project.status]}', not ready for approval.")
    if current_approval(session, project_id) is not None:
        raise PublishingError("This book already has a valid approval.")
    pg.check(session, project_id, files_root)
    snap = current_items(session, project_id, files_root)
    if snap.problems:
        raise PublishingError("Not ready for approval: " + " ".join(dict.fromkeys(snap.problems)))
    looked = require_look(session, snap, PublishingError)
    gate = qc.readiness(session, project_id)
    approval = PublicationApproval(
        project_id=project_id, manuscript_version_id=gate.version.id, manuscript_hash=gate.version.content_hash,
        cover_design_id=snap.items["cover_design"]["id"], production_build_id=snap.items["build"]["id"],
        listing_version_id=snap.items["listing"]["id"], declaration_id=snap.items["declaration"]["id"],
        quality_report_id=gate.quality.id, originality_report_id=gate.originality.id,
        approved_items_json=_canonical(snap.items), fingerprint=snap.fingerprint, approved_by=OWNER,
        owner_session_id=owner_session.id, note=(note or "").strip()[:2000] or None,
    )
    session.add(approval)
    owner_session.reauth_at = None  # one password confirmation, one approval
    session.flush()
    record_audit(session, "publication_approved", actor=OWNER, entity_type="project", entity_id=project_id,
                 details={"approval": approval.id, "fingerprint": approval.fingerprint, "pages_looked_at": looked,
                          "manuscript_version": approval.manuscript_version_id,
                          "build": approval.production_build_id, "listing": approval.listing_version_id})
    _event(session, project, S.OWNER_APPROVED, actor=OWNER, approval_id=approval.id, note=note)
    return approval


# --- the owner's status changes -------------------------------------------------------------------

def held_from(session: Session, project_id: str) -> PublicationStatus | None:
    event = session.scalar(select(PublicationEvent).where(PublicationEvent.project_id == project_id,
                                                          PublicationEvent.to_status == S.ON_HOLD)
                           .order_by(PublicationEvent.id.desc()).limit(1))
    return event.from_status if event else None


def available_actions(session: Session, project: Project) -> list[str]:
    actions = [a for (status, a) in TRANSITIONS if status == project.status]
    if project.status == S.READY_FOR_APPROVAL:
        actions.insert(0, "approve")
    actions.append("resume" if project.status == S.ON_HOLD else "hold")
    return actions


def checklist_items(listing_data) -> list[tuple[str, str]]:
    """The publishing checklist, for the formats the approved listing sells."""
    items = [("files", "I saved the approved files and checked that each one opens."),
             ("account", f"I signed in to KDP myself at {KDP_URL} (this app never asks for that password).")]
    if listing_data is None or listing_data.sell_kindle:
        items += [("kindle_details", "Kindle eBook: I entered the title, author, description, keywords, "
                                     "categories and reading age exactly as listed here."),
                  ("kindle_content", "Kindle eBook: I uploaded the EPUB and the Kindle cover and "
                                     "checked them in KDP's previewer."),
                  ("kindle_pricing", "Kindle eBook: I chose the royalty plan and price myself.")]
    if listing_data is None or listing_data.sell_paperback:
        items += [("paper_details", "Paperback: I entered the same details as the eBook."),
                  ("paper_content", "Paperback: I chose the trim size, paper and bleed listed here, uploaded the inside "
                                    "pages and the cover, and checked KDP's previewer."),
                  ("paper_pricing", "Paperback: I set the price myself after checking KDP's printing cost.")]
    items += [("ai_questions", "I answered KDP's AI content questions truthfully, as I recorded them in the app."),
              ("rights", "I read KDP's terms and the content guidelines on KDP myself before publishing.")]
    return items


def guided_steps(listing_data) -> list[str]:
    steps = [f"Open KDP in your browser yourself: {KDP_URL}. Sign in with your own Amazon account. This app never "
             "asks for, stores or uses that password, and never opens KDP for you.",
             "Choose to create a new title (or open the draft you already started)."]
    if listing_data is None or listing_data.sell_kindle:
        steps += ["Kindle eBook details: copy the title, subtitle, author, description (description.txt), "
                  "keywords, categories and reading age from listing-metadata.json.",
                  "Kindle eBook content: upload kindle-ebook.epub as the manuscript and kindle-cover.jpg as the "
                  "cover. Answer KDP's AI content questions as your checklist says. Check the online previewer.",
                  "Kindle eBook pricing: choose the royalty plan and price. KDP shows the real royalty there."]
    if listing_data is None or listing_data.sell_paperback:
        steps += ["Paperback details: enter the same details. Use KDP's free ISBN or your own.",
                  "Paperback content: choose the trim size, paper and bleed shown in the package, upload "
                  "paperback-interior.pdf and paperback-cover.pdf, and check KDP's previewer.",
                  "Paperback pricing: KDP shows the real printing cost and minimum price there. Order a proof copy "
                  "if you want to see the printed book first."]
    steps += ["Submit on KDP only when you are satisfied. Then come back here and press 'I submitted it on KDP'.",
              "When KDP emails that the book is live, record each ASIN here and press 'KDP published it'."]
    return steps


def sheet_facts(session: Session, approval: PublicationApproval) -> BookFacts:
    """What the KDP sheet needs beside the approved listing."""
    listing = lst.get_listing(session, approval.listing_version_id)
    return facts_from_written(lst.listing_data(listing), lst.listing_snapshot(listing))


def _checklist_key(project_id: str) -> str:
    return CHECKLIST_KEY + project_id


def load_checklist(session: Session, project_id: str) -> dict[str, bool]:
    """Ticks for the current approval only; a new approval starts a fresh checklist."""
    approval = current_approval(session, project_id)
    row = session.scalar(select(UserSetting).where(UserSetting.key == _checklist_key(project_id)))
    if approval is None or row is None:
        return {}
    try:
        data = json.loads(row.value)
    except ValueError:
        return {}
    if data.get("approval_id") != approval.id:
        return {}
    return {k: bool(v) for k, v in data.get("ticks", {}).items()}


def save_checklist(session: Session, project_id: str, ticks: dict[str, bool], token: str | None) -> dict[str, bool]:
    auth.require_owner(session, token)
    approval = current_approval(session, project_id)
    if approval is None:
        raise PublishingError("There is no valid approval, so there is no publishing checklist yet.")
    value = json.dumps({"approval_id": approval.id, "ticks": {k: bool(v) for k, v in ticks.items()}})
    row = session.scalar(select(UserSetting).where(UserSetting.key == _checklist_key(project_id)))
    if row is None:
        session.add(UserSetting(key=_checklist_key(project_id), value=value))
    else:
        row.value = value
    session.flush()
    record_audit(session, "publishing_checklist_saved", actor=OWNER, entity_type="project", entity_id=project_id,
                 details={"approval": approval.id, "ticked": sorted(k for k, v in ticks.items() if v)})
    return load_checklist(session, project_id)


def approved_listing_data(session: Session, approval: PublicationApproval | None):
    if approval is None:
        return None
    return lst.listing_data(lst.get_listing(session, approval.listing_version_id))


def transition(session: Session, project_id: str, action: str, token: str | None, files_root: Path, *,
               note: str | None = None) -> PublicationStatus:
    """One of the owner's own status changes. Approval has its own function (it needs the password again)."""
    if action == "approve":
        raise PublishingError("Use the approval form, which asks for your password again.")
    auth.require_owner(session, token)
    project = _project(session, project_id)
    result = sync(session, project_id, files_root)
    if result.invalidated_now and action in NEEDS_VALID_APPROVAL:
        raise PublishingError("The approval is no longer valid: " + " ".join(result.invalidated_now))
    if action in NEEDS_NOTE and not (note or "").strip():
        raise PublishingError("Add a short note saying why.")
    if action == "hold":
        if project.status == S.ON_HOLD:
            raise PublishingError("The book is already on hold.")
        _event(session, project, S.ON_HOLD, actor=OWNER, note=note)
        return project.status
    if action == "resume":
        if project.status != S.ON_HOLD:
            raise PublishingError("The book is not on hold.")
        back = held_from(session, project_id) or S.QUALITY_REVIEW
        if back in APPROVAL_LIVE and current_approval(session, project_id) is None:
            back = S.QUALITY_REVIEW
        _event(session, project, back, actor=OWNER, note=note)
        qc.refresh_project_status(session, project)
        return project.status
    target = TRANSITIONS.get((project.status, action))
    if target is None:
        raise PublishingError(f"'{ACTION_LABELS.get(action, action)}' is not possible while the book is "
                              f"'{PUBLICATION_STATUS_LABELS[project.status]}'.")
    approval = current_approval(session, project_id)
    if action in NEEDS_VALID_APPROVAL and approval is None:
        raise PublishingError("Approve the book first.")
    if action == "mark_submitted":
        listing = approved_listing_data(session, approval)
        ticks = load_checklist(session, project_id)
        missing = [label for key, label in checklist_items(listing) if not ticks.get(key)]
        if missing:
            raise PublishingError(f"Tick every item of the publishing checklist first ({len(missing)} left).")
    if action == "mark_published" and not any(p.asin for p in publications(session, project_id)):
        raise PublishingError("Record at least one ASIN from KDP first.")
    if action in ("withdraw", "reopen") and approval is not None:
        _invalidate(session, approval, "Withdrawn by the owner." if action == "withdraw" else
                    "Reopened by the owner to make changes.", actor=OWNER)
    _event(session, project, target, actor=OWNER, note=note,
           approval_id=approval.id if approval and action in NEEDS_VALID_APPROVAL | {"mark_published",
                                                                                    "mark_rejected"} else None)
    if action == "mark_submitted":
        for fmt in _formats(approved_listing_data(session, approval)):
            pub = _publication(session, project_id, fmt)
            pub.submitted_on = pub.submitted_on or date.today()
            pub.approval_id = approval.id
        session.flush()
    if target == S.QUALITY_REVIEW or target == S.READY_FOR_APPROVAL:
        if target == S.READY_FOR_APPROVAL:
            project.status = S.QUALITY_REVIEW
        qc.refresh_project_status(session, project)
    return project.status


def history(session: Session, project_id: str) -> list[PublicationEvent]:
    return list(session.scalars(select(PublicationEvent).where(PublicationEvent.project_id == project_id)
                                .order_by(PublicationEvent.id.desc())))


# --- ASINs ------------------------------------------------------------------------------------

def _formats(listing_data) -> list[PublicationFormat]:
    if listing_data is None:
        return []
    return ([PublicationFormat.KINDLE] if listing_data.sell_kindle else []) + \
        ([PublicationFormat.PAPERBACK] if listing_data.sell_paperback else [])


def _publication(session: Session, project_id: str, fmt: PublicationFormat) -> Publication:
    pub = session.scalar(select(Publication).where(Publication.project_id == project_id,
                                                   Publication.book_format == fmt))
    if pub is None:
        pub = Publication(project_id=project_id, book_format=fmt)
        session.add(pub)
        session.flush()
    return pub


def publications(session: Session, project_id: str) -> list[Publication]:
    return list(session.scalars(select(Publication).where(Publication.project_id == project_id)
                                .order_by(Publication.book_format)))


ASIN_STATUSES = {S.SUBMITTED, S.PUBLISHED, S.REJECTED, S.ON_HOLD}


def record_asin(session: Session, project_id: str, book_format: PublicationFormat, asin: str, token: str | None, *,
                published_on: date | None = None, notes: str | None = None) -> Publication:
    """Record the ASIN KDP gave one format. Typed by the owner; nothing is looked up online."""
    auth.require_owner(session, token)
    project = _project(session, project_id)
    if project.status not in ASIN_STATUSES:
        raise PublishingError("Record an ASIN after you have submitted the book on KDP.")
    try:
        value = normalize_asin(asin)
    except AmazonUrlError as exc:
        raise PublishingError(str(exc)) from None
    other = session.scalar(select(Publication).where(Publication.asin == value))
    if other is not None and not (other.project_id == project_id and other.book_format == book_format):
        raise PublishingError(f"ASIN {value} is already recorded for another book or format.")
    if session.scalar(select(Competitor).where(Competitor.asin == value).limit(1)) is not None:
        raise PublishingError(f"ASIN {value} belongs to a competitor book in your research, not to this book.")
    if session.scalar(select(ColoringPublication).where(ColoringPublication.asin == value).limit(1)) is not None:
        raise PublishingError(f"ASIN {value} is already recorded for one of your coloring books.")
    pub = _publication(session, project_id, book_format)
    old = pub.asin
    pub.asin = value
    pub.marketplace = lst.load_rules(session).marketplace
    if published_on is not None:
        pub.published_on = published_on
    if notes is not None:
        pub.notes = notes.strip()[:2000] or None
    session.flush()
    record_audit(session, "publication_asin_recorded", actor=OWNER, entity_type="project", entity_id=project_id,
                 details={"format": book_format.value, "asin": value, "previous": old})
    return pub


def product_url(asin: str | None) -> str | None:
    """The public Amazon product page address for an ASIN (shown as text; never fetched)."""
    return canonical_url(asin) if asin else None


# --- export ------------------------------------------------------------------------------------

def export_package(session: Session, project_id: str, files_root: Path) -> tuple[str, bytes]:
    """A zip of exactly what was approved, with a manifest of hashes. Only while the approval is valid."""
    result = sync(session, project_id, files_root)
    approval = result.approval
    if approval is None:
        raise PublishingError("There is no valid approval. Approve the book first; the package contains only "
                              "approved files.")
    build = prod.get_build(session, approval.production_build_id)
    listing = lst.get_listing(session, approval.listing_version_id)
    data = lst.listing_data(listing)
    manifest_files = {}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        def add(name: str, content: bytes) -> None:
            zf.writestr(name, content)
            manifest_files[name] = {"sha256": hashlib.sha256(content).hexdigest(), "bytes": len(content)}

        files = prod.build_files(build)
        for role in prod.BUILD_ROLES:
            if role in files:
                add(f"files/{FILE_NAMES[role]}", prod.read_asset(files_root, files[role]))
        add("listing/description.txt", lst.read_file(files_root, listing, "description"))
        add("listing/listing-metadata.json", lst.read_file(files_root, listing, "metadata"))
        bundle = qc.report_bundle(session, approval.manuscript_version_id)
        add("reports/quality-and-originality.md", qc.bundle_markdown(bundle).encode("utf-8"))
        steps = "\n".join(f"{i}. {s}" for i, s in enumerate(guided_steps(data), 1))
        add("KDP-STEPS.md", (f"# Publishing on KDP: {data.title}\n\nThis app does not publish anything. Follow "
                             f"these steps yourself on KDP's website.\n\n{steps}\n").encode("utf-8"))
        manifest = {
            "format": "kdp-autopilot-approved-package", "app_version": __version__, "project_id": project_id,
            "approval": {"id": approval.id, "approved_at": approval.approved_at, "fingerprint": approval.fingerprint,
                         "approved_items": approved_items(approval)},
            "files": manifest_files,
            "notice": "Only the owner can submit this book, on KDP's own website.",
        }
        zf.writestr("manifest.json", json.dumps(manifest, indent=2, default=str))
    record_audit(session, "approved_package_exported", actor=OWNER, entity_type="project", entity_id=project_id,
                 details={"approval": approval.id, "files": len(manifest_files)})
    slug = prod._slug(data.title)
    return f"{slug}-approved-package-{approval.id}.zip", buf.getvalue()


def status_label(status: PublicationStatus) -> str:
    return PUBLICATION_STATUS_LABELS[status]


def format_label(fmt: PublicationFormat) -> str:
    return PUBLICATION_FORMAT_LABELS[fmt]
