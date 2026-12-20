"""The chapter-by-chapter correction workspace (schema v17).

* ``propose`` records a change the owner wrote for one passage of one chapter, usually from a finding (a claim to
  reword, a citation to repair, a quotation to rewrite, a repeated passage). The app never writes the replacement
  and never replaces text by itself.
* ``edit``, ``accept`` and ``reject`` are the owner's decisions; every one is audited, with both texts.
* ``apply_accepted`` puts the accepted corrections into new chapter revisions and saves a new manuscript version.
  An approved version is never changed (database triggers refuse it): its chapters and content hash stay exactly as
  they were, and the new version needs its own checks and approval.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from kdp_autopilot.db.models import Chapter, ManuscriptCorrection, ManuscriptVersion
from kdp_autopilot.domain.enums import RevisionSource
from kdp_autopilot.services import manuscripts as ms
from kdp_autopilot.services import originality as og
from kdp_autopilot.services.audit import record_audit

OWNER = "owner"
PROPOSED, ACCEPTED, REJECTED, APPLIED = "PROPOSED", "ACCEPTED", "REJECTED", "APPLIED"
STATUS_LABELS = {PROPOSED: "Proposed", ACCEPTED: "Accepted (not applied yet)", REJECTED: "Rejected",
                 APPLIED: "Applied in a new version"}
KINDS = ("CLAIM", "CITATION", "QUOTATION", "REPETITION", "MISSED_CLAIM", "OTHER")
KIND_LABELS = {"CLAIM": "Claim", "CITATION": "Citation", "QUOTATION": "Quotation", "REPETITION": "Repetition",
               "MISSED_CLAIM": "Possible missed claim", "OTHER": "Other"}
MAX_TEXT = 20_000


class CorrectionError(ValueError):
    """Shown to the owner as is."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _clean(text: str | None) -> str:
    return (text or "").replace("\r\n", "\n").strip()


def _chapter_in_version(session: Session, version: ManuscriptVersion, chapter_id: int) -> str:
    for entry, rev in ms.version_chapters(session, version):
        if entry["chapter_id"] == chapter_id:
            if rev is None:
                raise CorrectionError("That chapter has no text in this version.")
            return rev.content
    raise CorrectionError("That chapter is not in this manuscript version.")


def chapter_id_for(session: Session, version: ManuscriptVersion, title: str) -> int | None:
    for entry, _ in ms.version_chapters(session, version):
        if entry["title"] == title:
            return entry["chapter_id"]
    return None


def propose(session: Session, version_id: int, chapter_id: int, original: str, proposed: str, *,
            kind: str = "OTHER", finding_key: str | None = None, summary: str | None = None,
            actor: str = OWNER) -> ManuscriptCorrection:
    version = og.get_version(session, version_id)
    original, proposed = _clean(original), _clean(proposed)
    if kind not in KINDS:
        raise CorrectionError("Unknown kind of finding.")
    if len(original) < 3:
        raise CorrectionError("Copy the exact passage to change from the chapter.")
    if len(original) > MAX_TEXT or len(proposed) > MAX_TEXT:
        raise CorrectionError(f"A passage can be at most {MAX_TEXT:,} characters.")
    if proposed == original:
        raise CorrectionError("The proposed text is the same as the original. Change it, or leave the passage as is.")
    content = _chapter_in_version(session, version, chapter_id)
    count = content.count(original)
    if count == 0:
        raise CorrectionError("That exact passage is not in this chapter in this version. Copy it again from the text.")
    if count > 1:
        raise CorrectionError(f"That passage appears {count} times in the chapter. Include more of the sentence so it "
                              "is found only once.")
    row = ManuscriptCorrection(project_id=version.manuscript.project_id, base_version_id=version.id,
                               chapter_id=chapter_id, finding_kind=kind, finding_key=finding_key,
                               finding_summary=(summary or KIND_LABELS[kind])[:500], original_text=original,
                               proposed_text=proposed, created_by=actor)
    session.add(row)
    session.flush()
    record_audit(session, "correction_proposed", actor=actor, entity_type="manuscript_correction",
                 entity_id=str(row.id), details={"version": version.id, "chapter": chapter_id, "kind": kind,
                                                 "finding": finding_key, "original": original[:500],
                                                 "proposed": proposed[:500]})
    return row


def get(session: Session, correction_id: int) -> ManuscriptCorrection:
    row = session.get(ManuscriptCorrection, correction_id)
    if row is None:
        raise CorrectionError("That correction does not exist.")
    return row


def edit(session: Session, correction_id: int, proposed: str, *, actor: str = OWNER) -> ManuscriptCorrection:
    row = get(session, correction_id)
    if row.status != PROPOSED:
        raise CorrectionError("Only a correction that is still proposed can be edited.")
    proposed = _clean(proposed)
    if proposed == row.original_text:
        raise CorrectionError("The proposed text is the same as the original.")
    if proposed == row.proposed_text:
        raise CorrectionError("Nothing changed.")
    if len(proposed) > MAX_TEXT:
        raise CorrectionError(f"A passage can be at most {MAX_TEXT:,} characters.")
    before = row.proposed_text
    row.proposed_text = proposed
    session.flush()
    record_audit(session, "correction_edited", actor=actor, entity_type="manuscript_correction", entity_id=str(row.id),
                 details={"before": before[:500], "after": proposed[:500]})
    return row


def _decide(session: Session, correction_id: int, status: str, note: str | None, actor: str) -> ManuscriptCorrection:
    row = get(session, correction_id)
    if row.status != PROPOSED:
        raise CorrectionError(f"This correction is already {STATUS_LABELS[row.status].lower()}.")
    row.status = status
    row.decision_note = (note or "").strip()[:1000] or None
    row.decided_at = _now()
    row.decided_by = actor
    session.flush()
    record_audit(session, "correction_accepted" if status == ACCEPTED else "correction_rejected", actor=actor,
                 entity_type="manuscript_correction", entity_id=str(row.id),
                 details={"original": row.original_text[:500], "proposed": row.proposed_text[:500],
                          "note": row.decision_note})
    return row


def accept(session: Session, correction_id: int, *, note: str | None = None, actor: str = OWNER) -> ManuscriptCorrection:
    return _decide(session, correction_id, ACCEPTED, note, actor)


def reject(session: Session, correction_id: int, *, note: str | None = None, actor: str = OWNER) -> ManuscriptCorrection:
    return _decide(session, correction_id, REJECTED, note, actor)


def project_corrections(session: Session, project_id: str) -> list[ManuscriptCorrection]:
    return list(session.scalars(select(ManuscriptCorrection).where(ManuscriptCorrection.project_id == project_id)
                                .order_by(ManuscriptCorrection.id)))


@dataclass(frozen=True)
class Progress:
    proposed: int
    accepted: int
    rejected: int
    applied: int

    @property
    def total(self) -> int:
        return self.proposed + self.accepted + self.rejected + self.applied


def progress(rows: list[ManuscriptCorrection]) -> Progress:
    counts = defaultdict(int)
    for row in rows:
        counts[row.status] += 1
    return Progress(counts[PROPOSED], counts[ACCEPTED], counts[REJECTED], counts[APPLIED])


def apply_accepted(session: Session, project_id: str, *, actor: str = OWNER) -> ManuscriptVersion:
    """Apply every accepted correction of the project as new chapter revisions, then save a new version.

    All or nothing: if any accepted passage is no longer found exactly once in its chapter's current text, nothing
    is changed and the owner is told which ones to fix.
    """
    rows = [r for r in project_corrections(session, project_id) if r.status == ACCEPTED]
    if not rows:
        raise CorrectionError("No accepted corrections to apply.")
    by_chapter: dict[int, list[ManuscriptCorrection]] = defaultdict(list)
    for row in rows:
        by_chapter[row.chapter_id].append(row)
    new_texts: dict[int, str] = {}
    problems = []
    for chapter_id, items in by_chapter.items():
        revision = ms.latest_revision(session, chapter_id)
        text = revision.content if revision else ""
        for row in items:
            count = text.count(row.original_text)
            if count != 1:
                where = "is no longer in" if count == 0 else f"appears {count} times in"
                problems.append(f"Correction {row.id}: the original passage {where} the chapter's current text.")
                continue
            text = text.replace(row.original_text, row.proposed_text, 1)
        new_texts[chapter_id] = text
    if problems:
        raise CorrectionError(" ".join(problems) + " Reject those corrections or propose them again from the current "
                              "text.")
    manuscript_id = session.get(Chapter, rows[0].chapter_id).manuscript_id
    revisions = {}
    for chapter_id, text in new_texts.items():
        ids = ", ".join(str(r.id) for r in by_chapter[chapter_id])
        revisions[chapter_id] = ms.add_revision(session, chapter_id, text, source=RevisionSource.OWNER_EDIT,
                                                note=f"Corrections {ids} from the correction workspace",
                                                acknowledge_locked=True, actor=actor)
    version = ms.create_version(session, manuscript_id, note=f"{len(rows)} correction(s) applied", actor=actor)
    for row in rows:
        row.status = APPLIED
        row.applied_revision_id = revisions[row.chapter_id].id
        row.applied_version_id = version.id
    session.flush()
    record_audit(session, "corrections_applied", actor=actor, entity_type="manuscript", entity_id=str(manuscript_id),
                 details={"corrections": [r.id for r in rows], "version": version.version_no,
                          "hash": version.content_hash})
    return version
