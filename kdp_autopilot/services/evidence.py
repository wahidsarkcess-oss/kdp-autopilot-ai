"""The reference library and the evidence attached to each claim (schema v17).

* **Library sources** are typed by the owner from a source they hold: organisation or author, title, publication
  date, URL or DOI, type, the relevant passage or page, and when they last checked it. The app never looks a source
  up and never fills in a missing author, date, DOI or page; a missing detail is shown as missing.
* **Claim evidence** links one source to one claim, claim by claim. ``SUPPLIED`` says the owner named the source;
  ``CHECKED`` says they opened it and confirmed that it supports this exact sentence, at a given page or section.
  Only a CHECKED source lets a claim that must be verified be marked VERIFIED (``services/claims.py``).
* Evidence is append-only: withdrawing a source is a new row, and withdrawing the source a verdict rests on
  reopens the claim. Library entries can be corrected or retired (audited), never deleted, and each evidence row
  keeps a snapshot of the citation as it was when it was linked.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from kdp_autopilot.db.models import EVIDENCE_SOURCE_TYPES, ClaimEvidence, ClaimReview, EvidenceSource
from kdp_autopilot.services import claims as claims_svc
from kdp_autopilot.services import originality as og
from kdp_autopilot.services.audit import record_audit

OWNER = "owner"
SUPPLIED, CHECKED, WITHDRAWN = "SUPPLIED", "CHECKED", "WITHDRAWN"
STATUS_LABELS = {SUPPLIED: "Source supplied (not checked yet)", CHECKED: "Source checked: it supports this sentence",
                 WITHDRAWN: "Withdrawn"}
SOURCE_TYPE_LABELS = {"GUIDELINE": "Clinical or practice guideline", "JOURNAL_ARTICLE": "Journal article",
                      "BOOK": "Book or textbook", "GOVERNMENT": "Government or public-health body",
                      "PROFESSIONAL_BODY": "Professional body or regulator", "WEBSITE": "Website",
                      "OTHER": "Other"}
assert set(SOURCE_TYPE_LABELS) == set(EVIDENCE_SOURCE_TYPES)
MAX_FIELD = {"author_org": 300, "title": 500, "published": 40, "locator": 1000, "passage": 4000, "notes": 2000,
             "section": 300, "note": 1000}
STALE_AFTER = timedelta(days=365)
_DOI = re.compile(r"^10\.\d{4,9}/\S+$")
_YEAR = re.compile(r"\b(?:1[5-9]|20)\d{2}\b")


class EvidenceError(ValueError):
    """Shown to the owner as is."""


def _clean(value: str | None, field: str) -> str | None:
    value = " ".join((value or "").split()) if field not in ("passage", "notes") else (value or "").strip()
    if value and len(value) > MAX_FIELD[field]:
        raise EvidenceError(f"The {field.replace('_', ' ')} is longer than {MAX_FIELD[field]} characters.")
    return value or None


def normalize_locator(raw: str | None) -> str | None:
    """An https address or a DOI (``10.xxxx/...``; ``doi:`` and doi.org forms become the bare DOI)."""
    value = _clean(raw, "locator")
    if not value:
        return None
    doi = re.sub(r"^(?:doi:\s*|https?://(?:dx\.)?doi\.org/)", "", value, flags=re.I)
    if _DOI.match(doi):
        return doi
    if value.lower().startswith("https://") and "." in value[8:].split("/")[0] and " " not in value:
        return value
    if value.lower().startswith(("http://", "www.")):
        raise EvidenceError("Use the https address of the source (readers can't safely follow http links).")
    raise EvidenceError("The URL or DOI must be an https address or a DOI such as 10.1000/xyz123.")


def _validate(fields: dict) -> dict:
    out = {k: _clean(fields.get(k), k) for k in ("author_org", "title", "published", "passage", "notes")}
    if not out["author_org"] or len(out["author_org"]) < 2:
        raise EvidenceError("Give the author or organisation, as the source shows it.")
    if not out["title"] or len(out["title"]) < 3:
        raise EvidenceError("Give the title of the source.")
    if out["published"] and not (_YEAR.search(out["published"]) or out["published"].lower() in ("n.d.", "n.d")):
        raise EvidenceError("The publication date needs a year as the source gives it (or 'n.d.' if it has none).")
    out["locator"] = normalize_locator(fields.get("locator"))
    kind = fields.get("source_type")
    if kind not in EVIDENCE_SOURCE_TYPES:
        raise EvidenceError("Choose the type of source.")
    out["source_type"] = kind
    checked = fields.get("last_checked_on")
    if checked is not None and checked > date.today():
        raise EvidenceError("The date you last checked the source can't be in the future.")
    out["last_checked_on"] = checked
    return out


def add_source(session: Session, *, actor: str = OWNER, **fields) -> EvidenceSource:
    data = _validate(fields)
    row = EvidenceSource(created_by=actor, **data)
    session.add(row)
    session.flush()
    record_audit(session, "evidence_source_added", actor=actor, entity_type="evidence_source", entity_id=str(row.id),
                 details={"title": row.title[:200], "type": row.source_type})
    return row


def get_source(session: Session, source_id: int) -> EvidenceSource:
    row = session.get(EvidenceSource, source_id)
    if row is None:
        raise EvidenceError("That source is not in the library.")
    return row


def update_source(session: Session, source_id: int, *, actor: str = OWNER, **fields) -> EvidenceSource:
    """Correct a library entry. Evidence already linked keeps its own snapshot of the citation."""
    row = get_source(session, source_id)
    data = _validate(fields)
    changed = {k: [str(getattr(row, k)) if getattr(row, k) is not None else None,
                   str(v) if v is not None else None] for k, v in data.items() if getattr(row, k) != v}
    if not changed:
        raise EvidenceError("Nothing changed.")
    for key, value in data.items():
        setattr(row, key, value)
    row.updated_at = datetime.now(timezone.utc)
    session.flush()
    record_audit(session, "evidence_source_corrected", actor=actor, entity_type="evidence_source",
                 entity_id=str(row.id), details={"changed": {k: [str(a)[:200] if a else a, str(b)[:200] if b else b]
                                                             for k, (a, b) in changed.items()}})
    return row


def set_retired(session: Session, source_id: int, retired: bool, *, actor: str = OWNER) -> EvidenceSource:
    row = get_source(session, source_id)
    row.retired = retired
    row.updated_at = datetime.now(timezone.utc)
    session.flush()
    record_audit(session, "evidence_source_retired" if retired else "evidence_source_restored", actor=actor,
                 entity_type="evidence_source", entity_id=str(row.id))
    return row


def list_sources(session: Session, *, query: str = "", include_retired: bool = False) -> list[EvidenceSource]:
    stmt = select(EvidenceSource).order_by(EvidenceSource.author_org, EvidenceSource.title)
    if not include_retired:
        stmt = stmt.where(EvidenceSource.retired.is_(False))
    rows = list(session.scalars(stmt))
    words = query.lower().split()
    if words:
        rows = [r for r in rows if all(w in " ".join(filter(None, (r.author_org, r.title, r.published, r.locator,
                                                                    r.passage, r.notes))).lower() for w in words)]
    return rows


def format_citation(source: EvidenceSource) -> str:
    """The source as the owner entered it; missing details are named, never filled in."""
    parts = [source.author_org.rstrip("."), f"({source.published or 'no date given'})", source.title.rstrip(".")]
    text = ". ".join([parts[0] + " " + parts[1], parts[2]]) + "."
    if source.locator:
        text += f" {'https://doi.org/' + source.locator if _DOI.match(source.locator) else source.locator}"
    return text


def source_problems(source: EvidenceSource, today: date | None = None) -> list[str]:
    today = today or date.today()
    problems = []
    if not source.published:
        problems.append("No publication date entered")
    if not source.locator:
        problems.append("No URL or DOI entered")
    if not source.passage:
        problems.append("No passage or page recorded")
    if source.last_checked_on is None:
        problems.append("Never marked as checked")
    elif today - source.last_checked_on > STALE_AFTER:
        problems.append(f"Last checked {source.last_checked_on.isoformat()}, over a year ago")
    return problems


# --- claim evidence -------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Evidence:
    id: int
    claim_key: str
    source_id: int
    status: str
    section: str | None
    citation: str
    note: str | None
    recorded_at: datetime


def _current_rows(session: Session, project_id: str, claim_key: str | None = None) -> list[ClaimEvidence]:
    newest = (select(ClaimEvidence.claim_key, ClaimEvidence.source_id, func.max(ClaimEvidence.id).label("id"))
              .where(ClaimEvidence.project_id == project_id))
    if claim_key is not None:
        newest = newest.where(ClaimEvidence.claim_key == claim_key)
    newest = newest.group_by(ClaimEvidence.claim_key, ClaimEvidence.source_id).subquery()
    return list(session.scalars(select(ClaimEvidence).join(newest, ClaimEvidence.id == newest.c.id)
                                .order_by(ClaimEvidence.id)))


def _as_evidence(row: ClaimEvidence) -> Evidence:
    return Evidence(row.id, row.claim_key, row.source_id, row.status, row.section, row.citation, row.note,
                    row.recorded_at)


def evidence_by_claim(session: Session, project_id: str) -> dict[str, list[Evidence]]:
    """claim key -> current evidence (newest row per source, withdrawn ones left out)."""
    out: dict[str, list[Evidence]] = {}
    for row in _current_rows(session, project_id):
        if row.status != WITHDRAWN:
            out.setdefault(row.claim_key, []).append(_as_evidence(row))
    return out


def checked_evidence(session: Session, project_id: str, claim_key: str, evidence_id: int) -> Evidence | None:
    """The evidence row, if it is the current, CHECKED evidence for this claim in this project."""
    for row in _current_rows(session, project_id, claim_key):
        if row.id == evidence_id and row.status == CHECKED:
            return _as_evidence(row)
    return None


def claims_supported(session: Session, source_id: int) -> list[tuple[str, str, str]]:
    """(project id, claim key, status) for every claim the source is currently attached to."""
    newest = (select(func.max(ClaimEvidence.id)).where(ClaimEvidence.source_id == source_id)
              .group_by(ClaimEvidence.project_id, ClaimEvidence.claim_key))
    rows = session.scalars(select(ClaimEvidence).where(ClaimEvidence.id.in_(newest)))
    return [(r.project_id, r.claim_key, r.status) for r in rows if r.status != WITHDRAWN]


def _claim(session: Session, version_id: int, claim_key: str):
    version = og.get_version(session, version_id)
    match = next((c for c in claims_svc.claims_for_version(session, version) if c.claim.key == claim_key), None)
    if match is None:
        raise EvidenceError("That claim is not in this manuscript version any more. Reload the page.")
    return version, match


def attach(session: Session, version_id: int, claim_key: str, source_id: int, *, checked: bool,
           section: str | None = None, note: str | None = None, actor: str = OWNER) -> ClaimEvidence:
    """Attach a library source to one claim: supplied, or checked (the owner confirms it supports this sentence)."""
    version, match = _claim(session, version_id, claim_key)
    source = get_source(session, source_id)
    if source.retired:
        raise EvidenceError("This source is retired. Restore it in the library first, or choose another.")
    section = _clean(section, "section")
    note = _clean(note, "note")
    if checked and not section:
        raise EvidenceError("Say where in the source it says this: the page, section, table or paragraph.")
    project_id = version.manuscript.project_id
    current = {r.source_id: r for r in _current_rows(session, project_id, claim_key)}
    status = CHECKED if checked else SUPPLIED
    previous = current.get(source_id)
    if previous is not None and previous.status == status and previous.section == section:
        raise EvidenceError("This source is already recorded like that for this claim.")
    row = ClaimEvidence(project_id=project_id, claim_key=claim_key, source_id=source_id, status=status,
                        section=section, citation=format_citation(source), note=note, recorded_by=actor)
    session.add(row)
    session.flush()
    record_audit(session, "claim_evidence_recorded", actor=actor, entity_type="manuscript_version",
                 entity_id=str(version.id), details={"claim": claim_key, "source": source_id, "status": status,
                                                     "kinds": list(match.claim.kinds)})
    if previous is not None and previous.status == CHECKED and not checked:
        _reopen_if_resting_on(session, version_id, project_id, claim_key, previous.id, actor)
    return row


def withdraw(session: Session, version_id: int, claim_key: str, source_id: int, *, note: str | None = None,
             actor: str = OWNER) -> ClaimEvidence:
    version, _ = _claim(session, version_id, claim_key)
    project_id = version.manuscript.project_id
    current = {r.source_id: r for r in _current_rows(session, project_id, claim_key)}
    previous = current.get(source_id)
    if previous is None or previous.status == WITHDRAWN:
        raise EvidenceError("This source is not attached to this claim.")
    row = ClaimEvidence(project_id=project_id, claim_key=claim_key, source_id=source_id, status=WITHDRAWN,
                        section=previous.section, citation=previous.citation, note=_clean(note, "note"),
                        recorded_by=actor)
    session.add(row)
    session.flush()
    record_audit(session, "claim_evidence_withdrawn", actor=actor, entity_type="manuscript_version",
                 entity_id=str(version.id), details={"claim": claim_key, "source": source_id})
    _reopen_if_resting_on(session, version_id, project_id, claim_key, previous.id, actor)
    return row


def _reopen_if_resting_on(session: Session, version_id: int, project_id: str, claim_key: str, evidence_id: int,
                          actor: str) -> None:
    """A verdict whose checked source was withdrawn (or downgraded) is no longer verified: reopen the claim."""
    latest = claims_svc.latest_verdicts(session, project_id).get(claim_key)
    if latest is not None and latest.verdict == claims_svc.VERIFIED and latest.evidence_id == evidence_id:
        claims_svc.record_verdict(session, version_id, claim_key, claims_svc.REOPENED,
                                  note="Reopened: the checked source this verdict rested on was withdrawn.",
                                  actor=actor)


def last_evidence_at(session: Session, project_id: str) -> datetime | None:
    return session.scalar(select(func.max(ClaimEvidence.recorded_at)).where(ClaimEvidence.project_id == project_id))


def verdict_rests_on(session: Session, review: ClaimReview) -> Evidence | None:
    if review.evidence_id is None:
        return None
    row = session.get(ClaimEvidence, review.evidence_id)
    return _as_evidence(row) if row is not None else None
