"""Claim verification: the claims found in a manuscript version and the owner's verdict on each.

* ``claims_for_version`` lists every claim ``quality.claims`` finds in the version's text, each with the newest
  verdict recorded for it in the project (a verdict follows an unchanged sentence into later versions).
* ``record_verdict`` adds a verdict. It is append-only and audited: VERIFIED needs a source (where the owner
  checked it), NOT_A_CLAIM needs a note (why it is not a factual claim), REOPENED withdraws the earlier verdict.
* Since v0.16 (schema v17) a claim that must be verified (health, medical, research or science; and every
  figure in clinical or health material) is VERIFIED only on a library source the owner has marked as CHECKED
  for that sentence, with its page or section (``services/evidence.py``). A free-text source is still accepted
  for other claims. Must-verify claims can't be marked as not a claim, and a general review never settles them.
* The quality report's "Claims verified" check uses these verdicts: an unverified health, medical, research or
  science claim FAILS (blocks approval), other unverified claims are warnings. The app never marks a claim as
  true by itself.
* Since v0.39 every statement also has a record (``services.claim_records``). What the owner says there about a source
  they read counts here too when it is newer, under the same rules.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from kdp_autopilot.db.models import ClaimEvent, ClaimReview, ManualClaim, ManuscriptVersion, UserSetting
from kdp_autopilot.quality import claims as qc
from kdp_autopilot.quality import writing_check as wc
from kdp_autopilot.services import originality as og
from kdp_autopilot.services.audit import record_audit

OWNER = "owner"
VERIFIED, NOT_A_CLAIM, REOPENED = "VERIFIED", "NOT_A_CLAIM", "REOPENED"
TEACHING = qc.TEACHING  # stored as NOT_A_CLAIM with TEACHING_PREFIX on its note (no schema change, v0.16.3)
TEACHING_PREFIX = "[Teaching material] "
MIN_TEACHING_NOTE = 10
VERDICT_LABELS = {VERIFIED: "Verified with a source", NOT_A_CLAIM: "Not a factual claim",
                  TEACHING: "Teaching material (case study or exercise)", REOPENED: "Reopened"}
VERIFIED_TEXT = "VERIFIED_TEXT"  # verdict_map only: verified with a typed source, not a checked library source
MANUAL_ADDED, MANUAL_WITHDRAWN = "ADDED", "WITHDRAWN"
MIN_WITHDRAW_NOTE = 8
MAX_SOURCE = 1000
MAX_NOTE = 1000
MAX_MANUAL_PASSAGE = 600
CLINICAL_KEY = "project.clinical:"  # user_settings key + project id -> "1" for clinical or health material


class ClaimError(ValueError):
    """A verdict was refused (shown to the owner as is)."""


@dataclass(frozen=True)
class ClaimStatus:
    claim: qc.Claim
    verdict: str | None  # VERIFIED, NOT_A_CLAIM, TEACHING or None (unverified; REOPENED counts as unverified)
    source: str | None
    note: str | None
    reviewed_at: datetime | None
    evidence_id: int | None = None  # the checked claim evidence a VERIFIED verdict rests on (v17)
    # A typed source from a VERIFIED verdict that no longer counts: the claim must be verified with a checked
    # library source (v18). The old verdict stays in the history; this is shown so the owner can find the source.
    legacy_source: str | None = None

    @property
    def settled(self) -> bool:
        return self.verdict in (VERIFIED, NOT_A_CLAIM, TEACHING)


def _effective(row: ClaimReview) -> tuple[str, str | None]:
    """(verdict, note) as the app reads them: a NOT_A_CLAIM row whose note carries the teaching prefix is TEACHING."""
    note = row.note
    if row.verdict == NOT_A_CLAIM and note and note.startswith(TEACHING_PREFIX):
        return TEACHING, note[len(TEACHING_PREFIX):]
    return row.verdict, note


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


def manual_claims(session: Session, project_id: str) -> list[ManualClaim]:
    """The project's current manual claims (newest row per claim, withdrawn ones left out)."""
    newest = (select(func.max(ManualClaim.id)).where(ManualClaim.project_id == project_id)
              .group_by(ManualClaim.claim_key))
    rows = session.scalars(select(ManualClaim).where(ManualClaim.id.in_(newest)).order_by(ManualClaim.id))
    return [r for r in rows if r.action == "ADDED"]


def manual_claim_tuples(session: Session, project_id: str) -> list[tuple[str, str, tuple[str, ...]]]:
    return [(r.chapter_title, r.passage, tuple(r.kinds.split(","))) for r in manual_claims(session, project_id)]


def claims_for_version(session: Session, version: ManuscriptVersion) -> list[ClaimStatus]:
    chapters, _, _ = og.version_texts(session, version)
    project_id = version.manuscript.project_id
    verdicts = latest_verdicts(session, project_id)
    clinical = is_clinical(session, project_id)
    story = og.is_story(session, version.manuscript.project)  # nothing in a story is a claim unless the owner adds it
    found = qc.merge_manual([] if story else qc.extract_claims(chapters), chapters, manual_claim_tuples(session, project_id))
    newer = _record_words(session, project_id, verdicts)
    out = []
    for claim in found:
        row = verdicts.get(claim.key)
        if (said := newer.get(claim.key)) is not None:
            out.append(_from_record(claim, *said, qc.must_verify(claim, clinical)))
            continue
        verdict, note = _effective(row) if row is not None else (None, None)
        verdict = verdict if verdict != REOPENED else None
        legacy = None
        if verdict == VERIFIED and row.evidence_id is None and qc.must_verify(claim, clinical):
            verdict, legacy = None, row.source  # a typed source never settles a claim that must be verified
        out.append(ClaimStatus(claim, verdict, row.source if verdict else None, note,
                               row.reviewed_at if row else None, row.evidence_id if verdict else None, legacy))
    return out


def _record_words(session: Session, project_id: str, verdicts: dict[str, ClaimReview]) -> dict[str, tuple[str, str, str, datetime, bool]]:
    """What the owner said in the record of a statement (``services.claim_records``), where that is newer than the verdict given here. So
    nobody has to confirm a statement twice."""
    from kdp_autopilot.services import claim_records  # it imports this module

    def at(value: datetime) -> datetime:
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return {key: said for key, said in claim_records.owner_words(session, project_id).items() if key not in verdicts or at(said[3]) > at(verdicts[key].reviewed_at)}


def _from_record(claim: qc.Claim, verdict: str, source: str, note: str, at: datetime, strong: bool, must: bool) -> ClaimStatus:
    """A statement as its record has it, under the rules of this page: what must be verified needs a source that can be opened again,
    and a health or research statement can't be dismissed."""
    if verdict == VERIFIED and must and not strong:
        return ClaimStatus(claim, None, None, note or None, at, None, source)
    if verdict == NOT_A_CLAIM and (claim.strict or must) and not qc.may_dismiss(claim) or verdict == REOPENED:
        return ClaimStatus(claim, None, None, note or None, at, None, None)
    return ClaimStatus(claim, verdict, source if verdict == VERIFIED else None, note or None, at, None, None)


def verdict_map(session: Session, project_id: str) -> dict[str, str]:
    """claim key -> settled verdict, for the quality check: VERIFIED (on checked evidence), VERIFIED_TEXT (with a
    typed source) or NOT_A_CLAIM. The check accepts only VERIFIED for a claim that must be verified."""
    out, rows = {}, latest_verdicts(session, project_id)
    for key, row in rows.items():
        if row.verdict == VERIFIED:
            out[key] = VERIFIED if row.evidence_id is not None else VERIFIED_TEXT
        elif row.verdict == NOT_A_CLAIM:
            out[key] = _effective(row)[0]
    for key, (verdict, _, _, _, strong) in _record_words(session, project_id, rows).items():
        out.pop(key, None)
        if verdict == VERIFIED:
            out[key] = VERIFIED if strong else VERIFIED_TEXT
        elif verdict == NOT_A_CLAIM:
            out[key] = NOT_A_CLAIM
    return out


def last_verdict_at(session: Session, project_id: str) -> datetime | None:
    mine = session.scalar(select(func.max(ClaimReview.reviewed_at)).where(ClaimReview.project_id == project_id))
    there = session.scalar(select(func.max(ClaimEvent.occurred_at)).where(ClaimEvent.project_id == project_id, ClaimEvent.by_whom == "OWNER", ClaimEvent.kind.in_(("READ", "NO_FACT", "RESET"))))
    return max((x for x in (mine, there) if x is not None), default=None)


def record_verdict(session: Session, version_id: int, claim_key: str, verdict: str, *, source: str | None = None,
                   note: str | None = None, evidence_id: int | None = None, actor: str = OWNER) -> ClaimReview:
    version = og.get_version(session, version_id)
    match = next((c for c in claims_for_version(session, version) if c.claim.key == claim_key), None)
    if match is None:
        raise ClaimError("That claim is not in this manuscript version any more. Reload the page.")
    project_id = version.manuscript.project_id
    must = qc.must_verify(match.claim, is_clinical(session, project_id))
    source = " ".join((source or "").split()) or None
    note = (note or "").strip() or None
    if verdict not in VERDICT_LABELS:
        raise ClaimError("Choose a verdict.")
    if verdict != VERIFIED and evidence_id is not None:
        raise ClaimError("Only a verified claim rests on a source.")
    if verdict == VERIFIED:
        if evidence_id is not None:
            from kdp_autopilot.services.evidence import checked_evidence  # evidence imports this module
            evidence = checked_evidence(session, project_id, claim_key, evidence_id)
            if evidence is None:
                raise ClaimError("That source is not marked as checked for this claim. Open the source, confirm "
                                 "it supports this sentence and record the page or section first.")
            source = f"{evidence.citation} At: {evidence.section}"[:MAX_SOURCE]
        elif must:
            raise ClaimError("Say where you checked it: choose a source from the reference library and confirm, with "
                             "the page or section, that it supports this exact sentence.")
        if not source or len(source) < 8:
            raise ClaimError("Say where you checked it: the book, article, guideline or web page and its date.")
        if len(source) > MAX_SOURCE:
            raise ClaimError(f"The source is longer than {MAX_SOURCE} characters.")
    if note and note.startswith(TEACHING_PREFIX.strip()):
        raise ClaimError("Start the note with your own words.")
    if verdict == TEACHING:
        if not note or len(note) < MIN_TEACHING_NOTE:
            raise ClaimError("Say in a short note what this is (for example, the case-study patient's observations "
                             "or a practice calculation) and why the reader is not meant to learn it as fact.")
        if not qc.teaching_allowed(match.claim):
            raise ClaimError("A sentence marked SOURCE NEEDED, tracked after a marker was replaced, or with research "
                             "wording is presented as fact: verify it with a source, or reword or remove it.")
    if verdict == NOT_A_CLAIM:
        if not note:
            raise ClaimError("Add a short note on why this is not a factual claim (for example, an example or an "
                             "opinion clearly marked as one).")
        if match.claim.strict and not qc.may_dismiss(match.claim):
            raise ClaimError("Health, medical, research and science statements can't be dismissed: verify them "
                             "with a source, or reword or remove them in the text.")
        if must and not qc.may_dismiss(match.claim):
            raise ClaimError("Figures in clinical or health material can't be dismissed: verify them with a "
                             "source, or reword or remove them in the text.")
    if note and len(note) > MAX_NOTE:
        raise ClaimError(f"The note is longer than {MAX_NOTE} characters.")
    if verdict == REOPENED and not match.settled:
        raise ClaimError("This claim has no verdict to reopen.")
    stored, stored_note = (NOT_A_CLAIM, TEACHING_PREFIX + note) if verdict == TEACHING else (verdict, note)
    row = ClaimReview(project_id=version.manuscript.project_id, claim_key=claim_key,
                      chapter_title=match.claim.chapter[:300], claim_text=match.claim.text,
                      kinds=",".join(match.claim.kinds), verdict=stored, source=source if verdict == VERIFIED else None,
                      note=stored_note, reviewed_by=actor, evidence_id=evidence_id if verdict == VERIFIED else None)
    session.add(row)
    session.flush()
    record_audit(session, "claim_verdict_recorded", actor=actor, entity_type="manuscript_version",
                 entity_id=str(version.id), details={"claim": claim_key, "verdict": verdict,
                                                     "kinds": list(match.claim.kinds), "evidence": evidence_id})
    return row


# --- case studies and exercises in one step (v0.17.2) -------------------------------------------------

@dataclass(frozen=True)
class TeachingCandidate:
    status: ClaimStatus
    place: str  # the heading it sits under, or "" when only a named patient suggests a case study
    under_heading: bool  # under a case-study, exercise or answers heading (offered ticked)


def teaching_candidates(session: Session, version: ManuscriptVersion) -> list[TeachingCandidate]:
    """Open claims that may be recorded as teaching material and look like it: under a case-study, exercise,
    question or answers heading, or naming a patient ("Mr Silva"). The owner reads and confirms the list."""
    chapters, _, _ = og.version_texts(session, version)
    clinical = is_clinical(session, version.manuscript.project_id)
    places: dict[tuple[str, str], str] = {}
    for chapter in chapters:
        for key, heading in wc.teaching_places(chapter.content).items():
            places[(chapter.title, key)] = heading
    out = []
    for status in claims_for_version(session, version):
        claim = status.claim
        if qc.settled_by(status.verdict, claim, clinical) or not qc.teaching_allowed(claim):
            continue
        heading = places.get((claim.chapter, claim.key))
        if heading is not None:
            out.append(TeachingCandidate(status, heading, True))
        elif wc.CASE_PERSON.search(claim.text):
            out.append(TeachingCandidate(status, "", False))
    return out


def record_teaching_many(session: Session, version_id: int, keys: list[str], note: str, *,
                         actor: str = OWNER) -> tuple[int, list[tuple[str, str]]]:
    """Record each ticked claim as teaching material with the owner's note (and the heading it sits under).
    Every one goes through the same rules as a single verdict; a refused one is reported, not recorded."""
    note = " ".join((note or "").split())
    if len(note) < MIN_TEACHING_NOTE:
        raise ClaimError("Say in a short note what these are (for example, case-study patients' observations and "
                         "practice questions) and that the reader is not meant to learn them as fact.")
    if not keys:
        raise ClaimError("Tick at least one sentence.")
    version = og.get_version(session, version_id)
    places = {c.status.claim.key: c.place for c in teaching_candidates(session, version)}
    done, refused = 0, []
    for key in dict.fromkeys(keys):
        if key not in places:
            refused.append((key, "It is no longer an open case-study or exercise sentence in this version."))
            continue
        full = f"{note} (under '{places[key]}')" if places[key] else note
        try:
            with session.begin_nested():
                record_verdict(session, version_id, key, TEACHING, note=full[:MAX_NOTE], actor=actor)
        except ClaimError as exc:
            refused.append((key, str(exc)))
            continue
        done += 1
    record_audit(session, "claims_teaching_recorded_together", actor=actor, entity_type="manuscript_version",
                 entity_id=str(version_id), details={"recorded": done, "refused": len(refused)})
    return done, refused


def last_manual_at(session: Session, project_id: str) -> datetime | None:
    return session.scalar(select(func.max(ManualClaim.recorded_at)).where(ManualClaim.project_id == project_id))


def add_manual_claim(session: Session, version_id: int, chapter_title: str, passage: str, kinds: list[str], *,
                     note: str | None = None, actor: str = OWNER) -> ManualClaim:
    """Add a claim from an exact passage of one chapter of this version. It then follows every rule a detected
    claim follows: a must-verify kind needs a checked library source, can't be dismissed, and blocks approval."""
    version = og.get_version(session, version_id)
    text_ = " ".join((passage or "").split())
    kinds = [k for k in qc.KIND_LABELS if k in set(kinds or [])]
    if not kinds:
        raise ClaimError("Choose what kind of claim it is (health or medical, research, figure or promise).")
    if len(text_.split()) < 3:
        raise ClaimError("Copy the exact sentence or passage from the chapter (at least three words).")
    if len(text_) > MAX_MANUAL_PASSAGE:
        raise ClaimError("A claim can be at most 600 characters: copy just the sentence that makes it.")
    chapters, _, _ = og.version_texts(session, version)
    chapter = next((c for c in chapters if c.title == chapter_title), None)
    if chapter is None:
        raise ClaimError("That chapter has no text in this version.")
    if text_ not in " ".join(chapter.content.split()):
        raise ClaimError("That exact passage is not in this chapter in this version. Copy it again from the text.")
    project_id = version.manuscript.project_id
    key = qc.claim_key(text_)
    if any(r.claim_key == key for r in manual_claims(session, project_id)):
        raise ClaimError("You have already added this passage as a claim.")
    note = (note or "").strip() or None
    if note and len(note) > MAX_NOTE:
        raise ClaimError(f"The note is longer than {MAX_NOTE} characters.")
    row = ManualClaim(project_id=project_id, claim_key=key, chapter_title=chapter_title[:300], passage=text_,
                      kinds=",".join(kinds), action=MANUAL_ADDED, note=note, recorded_by=actor)
    session.add(row)
    session.flush()
    record_audit(session, "manual_claim_added", actor=actor, entity_type="manuscript_version",
                 entity_id=str(version.id), details={"claim": key, "kinds": kinds, "chapter": chapter_title[:200]})
    return row


def withdraw_manual_claim(session: Session, version_id: int, claim_key: str, note: str, *,
                          actor: str = OWNER) -> ManualClaim:
    """Take back a manual claim added by mistake, with a reason. Audited and kept in the history. A sentence the
    screen also detects stays a claim with all its rules."""
    version = og.get_version(session, version_id)
    project_id = version.manuscript.project_id
    current = next((r for r in manual_claims(session, project_id) if r.claim_key == claim_key), None)
    if current is None:
        raise ClaimError("This is not one of your manual claims.")
    note = " ".join((note or "").split())
    if len(note) < MIN_WITHDRAW_NOTE:
        raise ClaimError(f"Say in at least {MIN_WITHDRAW_NOTE} characters why you are withdrawing it.")
    row = ManualClaim(project_id=project_id, claim_key=claim_key, chapter_title=current.chapter_title,
                      passage=current.passage, kinds=current.kinds, action=MANUAL_WITHDRAWN, note=note[:MAX_NOTE],
                      recorded_by=actor)
    session.add(row)
    session.flush()
    record_audit(session, "manual_claim_withdrawn", actor=actor, entity_type="manuscript_version",
                 entity_id=str(version.id), details={"claim": claim_key, "note": note[:500]})
    return row
