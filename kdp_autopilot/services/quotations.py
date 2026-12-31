"""The owner's decision on each quotation in a manuscript version (schema v17, append-only and audited).

The screen (``quality/quotations.py``) classifies quotations; only the owner says what one is. A decision follows
an unchanged passage into later versions and is asked for again when the passage changes. Nothing here touches
originality findings: a serious finding stays open until it is resolved on the Originality Guard page.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from kdp_autopilot.db.models import ManuscriptVersion, QuotationReview
from kdp_autopilot.quality import originality as qo
from kdp_autopilot.quality import quotations as qq
from kdp_autopilot.services import originality as og
from kdp_autopilot.services.audit import record_audit

OWNER = "owner"
ORIGINAL, ATTRIBUTED, PUBLIC_DOMAIN, LICENSED, PERMISSION = ("ORIGINAL", "ATTRIBUTED", "PUBLIC_DOMAIN", "LICENSED",
                                                             "PERMISSION")
NEEDS_REWRITE, NEEDS_REVIEW, REOPENED = "NEEDS_REWRITE", "NEEDS_REVIEW", "REOPENED"
DISPOSITION_LABELS = {
    ORIGINAL: "Original wording (my own words)", ATTRIBUTED: "Properly attributed",
    PUBLIC_DOMAIN: "Public-domain material", LICENSED: "Licensed material", PERMISSION: "Permission obtained",
    NEEDS_REWRITE: "Needs rewriting", NEEDS_REVIEW: "Needs further review", REOPENED: "Reopened",
}
# Decisions that say the quotation is still a problem: they block publishing approval until changed.
OPEN_PROBLEM = frozenset({NEEDS_REWRITE, NEEDS_REVIEW})
# Decisions that need a note saying where the licence, permission or public-domain status is recorded.
NEEDS_NOTE = frozenset({PUBLIC_DOMAIN, LICENSED, PERMISSION, ATTRIBUTED})
MAX_NOTE = 1000


class QuotationError(ValueError):
    """Shown to the owner as is."""


@dataclass(frozen=True)
class QuotationStatus:
    quote: qq.Quotation
    disposition: str | None  # None: no decision (or reopened)
    note: str | None
    reviewed_at: datetime | None

    @property
    def problem(self) -> bool:
        return self.disposition in OPEN_PROBLEM

    @property
    def undecided(self) -> bool:
        return self.disposition is None and self.quote.needs_decision


def latest_decisions(session: Session, project_id: str) -> dict[str, QuotationReview]:
    newest = (select(QuotationReview.quote_key, func.max(QuotationReview.id).label("id"))
              .where(QuotationReview.project_id == project_id).group_by(QuotationReview.quote_key).subquery())
    return {r.quote_key: r for r in session.scalars(select(QuotationReview).join(newest, QuotationReview.id ==
                                                                                 newest.c.id))}


def disposition_map(session: Session, project_id: str) -> dict[str, str]:
    """quote key -> current decision (reopened ones left out), for the quality check."""
    return {k: r.disposition for k, r in latest_decisions(session, project_id).items() if r.disposition != REOPENED}


def last_decision_at(session: Session, project_id: str) -> datetime | None:
    return session.scalar(select(func.max(QuotationReview.reviewed_at)).where(QuotationReview.project_id ==
                                                                               project_id))


def quotations_for_version(session: Session, version: ManuscriptVersion) -> list[QuotationStatus]:
    chapters, _, _ = og.version_texts(session, version)
    project = version.manuscript.project
    fiction = project is not None and (project.book_type in qo.FICTION_TYPES or og.is_story(session, project))
    decisions = latest_decisions(session, version.manuscript.project_id)
    out = []
    for quote in qq.quotations(chapters, fiction=fiction):
        row = decisions.get(quote.key)
        current = row.disposition if row is not None and row.disposition != REOPENED else None
        out.append(QuotationStatus(quote, current, row.note if row else None, row.reviewed_at if row else None))
    return out


def record_decision(session: Session, version_id: int, quote_key: str, disposition: str, *, note: str | None = None,
                    actor: str = OWNER) -> QuotationReview:
    version = og.get_version(session, version_id)
    match = next((q for q in quotations_for_version(session, version) if q.quote.key == quote_key), None)
    if match is None:
        raise QuotationError("That quotation is not in this manuscript version any more. Reload the page.")
    if disposition not in DISPOSITION_LABELS:
        raise QuotationError("Choose what this quotation is.")
    note = (note or "").strip() or None
    if note and len(note) > MAX_NOTE:
        raise QuotationError(f"The note is longer than {MAX_NOTE} characters.")
    if disposition == REOPENED and match.disposition is None:
        raise QuotationError("This quotation has no decision to reopen.")
    if disposition in NEEDS_NOTE and (not note or len(note) < 8):
        raise QuotationError({ATTRIBUTED: "Say who it is attributed to and where (author, work, page).",
                              PUBLIC_DOMAIN: "Say why it is public domain (author, work, date of first publication).",
                              LICENSED: "Say which licence covers it and where the licence is recorded.",
                              PERMISSION: "Say who gave permission, when, and where the permission is kept."}
                             [disposition])
    row = QuotationReview(project_id=version.manuscript.project_id, quote_key=quote_key,
                          chapter_title=match.quote.chapter[:300], passage=match.quote.passage,
                          category=match.quote.category, word_count=match.quote.words, disposition=disposition,
                          note=note, reviewed_by=actor)
    session.add(row)
    session.flush()
    record_audit(session, "quotation_decision_recorded", actor=actor, entity_type="manuscript_version",
                 entity_id=str(version.id), details={"quote": quote_key, "disposition": disposition,
                                                     "category": match.quote.category, "words": match.quote.words})
    return row


def mark_own_wording(session: Session, version_id: int, quote_keys, *, actor: str = OWNER) -> int:
    """Record "Original wording (my own words)" for each listed quotation that has no decision yet, after the owner
    confirmed it for all of them at once. Quotations already decided are left as they are. Returns how many."""
    version = og.get_version(session, version_id)
    wanted = set(quote_keys)
    open_ones = [q for q in quotations_for_version(session, version) if q.quote.key in wanted and q.disposition is None]
    for status in open_ones:
        record_decision(session, version_id, status.quote.key, ORIGINAL, actor=actor)
    return len(open_ones)
