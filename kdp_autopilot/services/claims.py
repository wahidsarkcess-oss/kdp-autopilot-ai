"""Claim verification: the claims found in a manuscript version and the owner's verdict on each.

* ``claims_for_version`` lists every claim ``quality.claims`` finds in the version's text, each with the newest
  verdict recorded for it in the project (a verdict follows an unchanged sentence into later versions).
* ``record_verdict`` adds a verdict. It is append-only and audited: VERIFIED needs a source (where the owner
  checked it), NOT_A_CLAIM needs a note (why it is not a factual claim), REOPENED withdraws the earlier verdict.
* The quality report's "Claims verified" check uses these verdicts: an unverified health, medical, research or
  science claim FAILS (blocks approval), other unverified claims are warnings. The app never marks a claim as
  true by itself.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from kdp_autopilot.db.models import ClaimReview, ManuscriptVersion, UserSetting
from kdp_autopilot.quality import claims as qc
from kdp_autopilot.services import originality as og
from kdp_autopilot.services.audit import record_audit

OWNER = "owner"
VERIFIED, NOT_A_CLAIM, REOPENED = "VERIFIED", "NOT_A_CLAIM", "REOPENED"
VERDICT_LABELS = {VERIFIED: "Verified with a source", NOT_A_CLAIM: "Not a factual claim", REOPENED: "Reopened"}
MAX_SOURCE = 1000
MAX_NOTE = 1000
CLINICAL_KEY = "project.clinical:"  # user_settings key + project id -> "1" for clinical or health material


class ClaimError(ValueError):
    """A verdict was refused (shown to the owner as is)."""


@dataclass(frozen=True)
class ClaimStatus:
    claim: qc.Claim
    verdict: str | None  # VERIFIED, NOT_A_CLAIM or None (unverified; REOPENED counts as unverified)
    source: str | None
    note: str | None
    reviewed_at: datetime | None

    @property
    def settled(self) -> bool:
        return self.verdict in (VERIFIED, NOT_A_CLAIM)


def is_clinical(session: Session, project_id: str) -> bool:
    row = session.scalar(select(UserSetting).where(UserSetting.key == CLINICAL_KEY + project_id))
    return row is not None and row.value == "1"


def set_clinical(session: Session, project_id: str, clinical: bool, *, actor: str = OWNER) -> None:
    """Clinical or health material: every figure in it must also be verified before approval."""
    row = session.scalar(select(UserSetting).where(UserSetting.key == CLINICAL_KEY + project_id))
    if clinical and row is None:
        session.add(UserSetting(key=CLINICAL_KEY + project_id, value="1"))
    elif clinical and row is not None:
        row.value = "1"
    elif row is not None:
        session.delete(row)
    session.flush()
    record_audit(session, "project_clinical_set", actor=actor, entity_type="project", entity_id=project_id,
                 details={"clinical": clinical})


def latest_verdicts(session: Session, project_id: str) -> dict[str, ClaimReview]:
    newest = (select(ClaimReview.claim_key, func.max(ClaimReview.id).label("id"))
              .where(ClaimReview.project_id == project_id).group_by(ClaimReview.claim_key).subquery())
    rows = session.scalars(select(ClaimReview).join(newest, ClaimReview.id == newest.c.id))
    return {row.claim_key: row for row in rows}


def claims_for_version(session: Session, version: ManuscriptVersion) -> list[ClaimStatus]:
    chapters, _, _ = og.version_texts(session, version)
    verdicts = latest_verdicts(session, version.manuscript.project_id)
    out = []
    for claim in qc.extract_claims(chapters):
        row = verdicts.get(claim.key)
        verdict = row.verdict if row is not None and row.verdict != REOPENED else None
        out.append(ClaimStatus(claim, verdict, row.source if verdict else None, row.note if row else None,
                               row.reviewed_at if row else None))
    return out


def verdict_map(session: Session, project_id: str) -> dict[str, str]:
    """claim key -> settled verdict (VERIFIED or NOT_A_CLAIM), for the quality check."""
    return {k: r.verdict for k, r in latest_verdicts(session, project_id).items() if r.verdict != REOPENED}


def last_verdict_at(session: Session, project_id: str) -> datetime | None:
    return session.scalar(select(func.max(ClaimReview.reviewed_at)).where(ClaimReview.project_id == project_id))


def record_verdict(session: Session, version_id: int, claim_key: str, verdict: str, *, source: str | None = None,
                   note: str | None = None, actor: str = OWNER) -> ClaimReview:
    version = og.get_version(session, version_id)
    match = next((c for c in claims_for_version(session, version) if c.claim.key == claim_key), None)
    if match is None:
        raise ClaimError("That claim is not in this manuscript version any more. Reload the page.")
    source = " ".join((source or "").split()) or None
    note = (note or "").strip() or None
    if verdict not in VERDICT_LABELS:
        raise ClaimError("Choose a verdict.")
    if verdict == VERIFIED:
        if not source or len(source) < 8:
            raise ClaimError("Say where you checked it: the book, article, guideline or web page and its date.")
        if len(source) > MAX_SOURCE:
            raise ClaimError(f"The source is longer than {MAX_SOURCE} characters.")
    if verdict == NOT_A_CLAIM:
        if not note:
            raise ClaimError("Add a short note on why this is not a factual claim (for example, an example or an "
                             "opinion clearly marked as one).")
        if match.claim.strict:
            raise ClaimError("Health, medical, research and science statements can't be dismissed: verify them "
                             "with a source, or reword or remove them in the text.")
    if note and len(note) > MAX_NOTE:
        raise ClaimError(f"The note is longer than {MAX_NOTE} characters.")
    if verdict == REOPENED and not match.settled:
        raise ClaimError("This claim has no verdict to reopen.")
    row = ClaimReview(project_id=version.manuscript.project_id, claim_key=claim_key,
                      chapter_title=match.claim.chapter[:300], claim_text=match.claim.text,
                      kinds=",".join(match.claim.kinds), verdict=verdict, source=source if verdict == VERIFIED else None,
                      note=note, reviewed_by=actor)
    session.add(row)
    session.flush()
    record_audit(session, "claim_verdict_recorded", actor=actor, entity_type="manuscript_version",
                 entity_id=str(version.id), details={"claim": claim_key, "verdict": verdict,
                                                     "kinds": list(match.claim.kinds)})
    return row
