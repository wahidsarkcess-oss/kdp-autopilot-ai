"""Originality Guard service: comparison library, owner watch list, review runs and finding resolution.

Reviews always run on a saved manuscript version, so every finding is tied to
exact, unchangeable text. SERIOUS findings block publishing approval until the
owner resolves them, either by changing the text and reviewing the new version,
or by recording why a finding is not a problem (audited). Human review is
mandatory: a report counts only after the owner has reviewed it.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from kdp_autopilot.db.models import (
    Chapter,
    ChapterRevision,
    ComparisonDocument,
    Competitor,
    GenerationRecord,
    Manuscript,
    ManuscriptVersion,
    OriginalityFinding,
    OriginalityReport,
    Project,
    UserSetting,
)
from kdp_autopilot.domain.enums import (
    ComparisonRights,
    FindingResolution,
    FindingSeverity,
)
from kdp_autopilot.files import UploadError, check_text_upload
from kdp_autopilot.quality.originality import (
    ENGINE_VERSION,
    ComparisonText,
    Embedder,
    OriginalityInput,
    OriginalitySettings,
    run_originality,
    settings_dict,
)
from kdp_autopilot.quality.text import ChapterText, words
from kdp_autopilot.services import manuscripts as ms
from kdp_autopilot.services.audit import record_audit

OWNER = "owner"
WATCHLIST_KEY = "originality.watchlist"
EMBEDDING_KEY = "originality.embeddings"
MAX_COMPARISON_CHARS = 500_000
MAX_COMPARISON_UPLOAD_BYTES = 2 * 1024 * 1024
MIN_DISMISS_NOTE = 15
MAX_WATCH_TERMS = 500


class OriginalityError(ValueError):
    """A request was refused (shown to the owner as is)."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# --- comparison library --------------------------------------------------------------------

def add_comparison_document(session: Session, *, title: str, text: str, rights: ComparisonRights,
                            author: str | None = None, source_note: str | None = None,
                            actor: str = OWNER) -> ComparisonDocument:
    title = (title or "").strip()
    text = (text or "").replace("\r\n", "\n").strip()
    if not title:
        raise OriginalityError("Give the comparison text a title.")
    if len(title) > 300:
        raise OriginalityError("The title is longer than 300 characters.")
    if not text:
        raise OriginalityError("The comparison text is empty.")
    if len(text) > MAX_COMPARISON_CHARS:
        raise OriginalityError(f"The comparison text is longer than {MAX_COMPARISON_CHARS:,} characters.")
    if "\x00" in text:
        raise OriginalityError("The comparison text contains binary data.")
    if len(words(text)) < 20:
        raise OriginalityError("The comparison text needs at least 20 words to be useful.")
    digest = _sha(text)
    if session.scalar(select(ComparisonDocument).where(ComparisonDocument.content_hash == digest)):
        raise OriginalityError("This text is already in the comparison library.")
    doc = ComparisonDocument(title=title, author=(author or "").strip()[:300] or None, rights_basis=rights,
                             source_note=(source_note or "").strip()[:2000] or None, content=text,
                             content_hash=digest, word_count=len(words(text)))
    session.add(doc)
    session.flush()
    record_audit(session, "comparison_document_added", actor=actor, entity_type="comparison_document",
                 entity_id=str(doc.id), details={"title": title, "rights": rights.value, "words": doc.word_count})
    return doc


def add_comparison_upload(session: Session, filename: str, data: bytes, *, title: str | None,
                          rights: ComparisonRights, author: str | None = None, source_note: str | None = None,
                          actor: str = OWNER) -> ComparisonDocument:
    try:
        checked = check_text_upload(filename, data, allowed_extensions=("txt", "md"),
                                    max_bytes=MAX_COMPARISON_UPLOAD_BYTES)
    except UploadError as exc:
        raise OriginalityError(str(exc)) from None
    return add_comparison_document(session, title=title or checked.filename, text=checked.text, rights=rights,
                                   author=author, source_note=source_note, actor=actor)


def list_comparison_documents(session: Session) -> list[ComparisonDocument]:
    return list(session.scalars(select(ComparisonDocument).order_by(ComparisonDocument.created_at.desc(),
                                                                    ComparisonDocument.id.desc())))


def delete_comparison_document(session: Session, doc_id: int, *, actor: str = OWNER) -> None:
    doc = session.get(ComparisonDocument, doc_id)
    if doc is None:
        raise OriginalityError(f"Comparison text {doc_id} does not exist.")
    record_audit(session, "comparison_document_deleted", actor=actor, entity_type="comparison_document",
                 entity_id=str(doc_id), details={"title": doc.title})
    session.delete(doc)
    session.flush()


# --- owner settings --------------------------------------------------------------------------

def _get_setting(session: Session, key: str) -> str | None:
    row = session.scalar(select(UserSetting).where(UserSetting.key == key))
    return row.value if row else None


def _set_setting(session: Session, key: str, value: str) -> None:
    row = session.scalar(select(UserSetting).where(UserSetting.key == key))
    if row is None:
        session.add(UserSetting(key=key, value=value))
    else:
        row.value = value
    session.flush()


def parse_terms(raw: str, *, max_terms: int = MAX_WATCH_TERMS, max_len: int = 100) -> list[str]:
    terms = []
    for line in (raw or "").replace(",", "\n").splitlines():
        term = " ".join(line.split())
        if not term:
            continue
        if len(term) > max_len:
            raise OriginalityError(f"'{term[:30]}…' is longer than {max_len} characters.")
        if term not in terms:
            terms.append(term)
    if len(terms) > max_terms:
        raise OriginalityError(f"Keep the list to {max_terms} entries.")
    return terms


def load_watchlist(session: Session) -> list[str]:
    raw = _get_setting(session, WATCHLIST_KEY)
    try:
        value = json.loads(raw) if raw else []
    except ValueError:
        return []
    return [str(v) for v in value if isinstance(v, str)] if isinstance(value, list) else []


def save_watchlist(session: Session, raw: str, *, actor: str = OWNER) -> list[str]:
    terms = parse_terms(raw)
    _set_setting(session, WATCHLIST_KEY, json.dumps(terms))
    record_audit(session, "trademark_watchlist_saved", actor=actor, entity_type="user_setting",
                 entity_id=WATCHLIST_KEY, details={"terms": len(terms)})
    return terms


class EmbeddingOptions(BaseModel):
    """Optional local embedding comparison through Ollama. Off by default."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = False
    model: str = Field(default="", max_length=200)

    @field_validator("model")
    @classmethod
    def _clean(cls, value: str) -> str:
        value = value.strip()
        if value and not all(ch.isalnum() or ch in "._:-/" for ch in value):
            raise ValueError("model name may contain only letters, digits and . _ : - /")
        return value


def load_embedding_options(session: Session) -> EmbeddingOptions:
    raw = _get_setting(session, EMBEDDING_KEY)
    if not raw:
        return EmbeddingOptions()
    try:
        return EmbeddingOptions.model_validate(json.loads(raw))
    except (ValueError, ValidationError):
        return EmbeddingOptions()


def save_embedding_options(session: Session, options: EmbeddingOptions, *, actor: str = OWNER) -> EmbeddingOptions:
    options = EmbeddingOptions.model_validate(options.model_dump())
    if options.enabled and not options.model:
        raise OriginalityError("Name the Ollama embedding model to use, for example nomic-embed-text.")
    _set_setting(session, EMBEDDING_KEY, options.model_dump_json())
    record_audit(session, "embedding_settings_saved", actor=actor, entity_type="user_setting",
                 entity_id=EMBEDDING_KEY, details=options.model_dump())
    return options


# --- gathering a version's text ------------------------------------------------------------

def version_texts(session: Session, version: ManuscriptVersion) -> tuple[list[ChapterText], list[str], dict]:
    """Chapters with text in the version, titles of chapters without text, and per-chapter info."""
    written, missing, info = [], [], {}
    for entry, rev in ms.version_chapters(session, version):
        chapter = session.get(Chapter, entry["chapter_id"])
        target = chapter.target_words if chapter else None
        if rev is None:
            missing.append(entry["title"])
            continue
        written.append(ChapterText(entry["position"], entry["title"], rev.content, target))
        history = session.execute(select(ChapterRevision.source, GenerationRecord.provider, ChapterRevision.note)
                                  .outerjoin(GenerationRecord, GenerationRecord.id == ChapterRevision.generation_id)
                                  .where(ChapterRevision.chapter_id == entry["chapter_id"],
                                         ChapterRevision.revision_no <= rev.revision_no)).all()
        info[entry["title"]] = {"validation": rev.validation_status, "sources": {row[0] for row in history},
                                "tools": {tuple(row) for row in history}}
    return written, missing, info


def get_version(session: Session, version_id: int) -> ManuscriptVersion:
    version = session.get(ManuscriptVersion, version_id)
    if version is None:
        raise OriginalityError(f"Manuscript version {version_id} does not exist.")
    return version


def _other_books(session: Session, manuscript: Manuscript) -> list[ComparisonText]:
    books = []
    for other in session.scalars(select(Manuscript).where(Manuscript.id != manuscript.id)):
        newest = ms.latest_version(session, other.id)
        if newest is None:
            continue
        text = "\n\n".join(rev.content for _, rev in ms.version_chapters(session, newest) if rev is not None)
        if text.strip():
            books.append(ComparisonText(f"book:{other.project_id}", newest.title, "book", text))
    return books


def is_story(session: Session, project) -> bool:
    """A novel or short stories (v0.37): speech is not a quotation there, and nothing in it is a claim."""
    from kdp_autopilot.bookcraft.kinds import FICTION
    from kdp_autopilot.services import craft as cr
    record = cr.stored(session, project.id)
    return record is not None and record.spec.family == FICTION


def build_input(session: Session, version: ManuscriptVersion, *, embedder: Embedder | None = None) -> OriginalityInput:
    manuscript = version.manuscript
    project = manuscript.project
    chapters, _, _ = version_texts(session, version)
    competitors = list(session.scalars(select(Competitor)))
    others = [m.title for m in session.scalars(select(Manuscript).where(Manuscript.id != manuscript.id)) if m.title]
    return OriginalityInput(
        title=version.title, subtitle=version.subtitle, chapters=chapters, book_type=project.book_type,
        comparisons=[ComparisonText(f"comparison:{d.id}", d.title, "comparison", d.content, d.rights_basis)
                     for d in list_comparison_documents(session)],
        other_books=_other_books(session, manuscript),
        competitor_titles=[c.title for c in competitors],
        competitor_authors=[c.author for c in competitors if c.author],
        other_project_titles=others, watchlist=load_watchlist(session), embedder=embedder,
        story=is_story(session, project),
    )


# --- running and reviewing -------------------------------------------------------------------

def run_review(session: Session, version_id: int, *, embedder: Embedder | None = None,
               settings: OriginalitySettings | None = None, actor: str = OWNER) -> OriginalityReport:
    version = get_version(session, version_id)
    settings = settings or OriginalitySettings()
    data = build_input(session, version, embedder=embedder)
    result = run_originality(data, settings)
    report = OriginalityReport(
        project_id=version.manuscript.project_id, manuscript_version_id=version.id,
        version_hash=version.content_hash, engine_version=ENGINE_VERSION, overall_status=result.overall_status,
        checks_json=json.dumps([c.to_dict() for c in result.checks]),
        settings_json=json.dumps({**settings_dict(settings), "comparison_texts": len(data.comparisons),
                                  "other_books": len(data.other_books),
                                  "competitor_titles": len(data.competitor_titles),
                                  "watchlist_terms": len(data.watchlist),
                                  "embeddings": data.embedder is not None}),
    )
    session.add(report)
    session.flush()
    for f in result.findings:
        session.add(OriginalityFinding(
            report_id=report.id, check_key=f.check, severity=f.severity, confidence=f.confidence,
            blocking=f.blocking, location=(f.location or None) and f.location[:300], message=f.message,
            evidence_json=json.dumps(f.evidence, default=str)))
    session.flush()
    record_audit(session, "originality_review_run", actor=actor, entity_type="manuscript_version",
                 entity_id=str(version.id), details={"report": report.id, "status": result.overall_status.value,
                                                     "findings": len(result.findings),
                                                     "serious": len(result.blocking_findings)})
    from kdp_autopilot.services.quality import refresh_project_status
    refresh_project_status(session, version.manuscript.project)
    return report


def get_report(session: Session, report_id: int) -> OriginalityReport:
    report = session.get(OriginalityReport, report_id)
    if report is None:
        raise OriginalityError(f"Originality report {report_id} does not exist.")
    return report


def latest_report(session: Session, version_id: int) -> OriginalityReport | None:
    return session.scalar(select(OriginalityReport).where(OriginalityReport.manuscript_version_id == version_id)
                          .order_by(OriginalityReport.id.desc()).limit(1))


def project_reports(session: Session, project_id: str) -> list[OriginalityReport]:
    return list(session.scalars(select(OriginalityReport).where(OriginalityReport.project_id == project_id)
                                .order_by(OriginalityReport.id.desc())))


def open_findings(report: OriginalityReport, *, blocking: bool | None = None) -> list[OriginalityFinding]:
    return [f for f in report.findings if f.resolution == FindingResolution.OPEN
            and (blocking is None or f.blocking == blocking)]


def dismiss_finding(session: Session, finding_id: int, note: str, *, actor: str = OWNER) -> OriginalityFinding:
    finding = session.get(OriginalityFinding, finding_id)
    if finding is None:
        raise OriginalityError(f"Finding {finding_id} does not exist.")
    if finding.resolution != FindingResolution.OPEN:
        raise OriginalityError("This finding is already resolved.")
    note = " ".join((note or "").split())
    if len(note) < MIN_DISMISS_NOTE:
        raise OriginalityError(f"Explain in at least {MIN_DISMISS_NOTE} characters why this finding is not a problem.")
    finding.resolution = FindingResolution.DISMISSED
    finding.resolution_note = note[:2000]
    finding.resolved_at = _now()
    finding.resolved_by = actor
    session.flush()
    record_audit(session, "originality_finding_dismissed", actor=actor, entity_type="originality_finding",
                 entity_id=str(finding.id), details={"report": finding.report_id, "check": finding.check_key.value,
                                                     "severity": finding.severity.value, "note": note[:500]})
    from kdp_autopilot.services.quality import refresh_project_status
    refresh_project_status(session, session.get(Project, finding.report.project_id))
    return finding


def mark_reviewed(session: Session, report_id: int, *, note: str | None = None, actor: str = OWNER) -> OriginalityReport:
    report = get_report(session, report_id)
    if report.reviewed_at is not None:
        raise OriginalityError("This report is already reviewed.")
    latest = latest_report(session, report.manuscript_version_id)
    if latest is None or latest.id != report.id:
        raise OriginalityError("A newer report exists for this version. Review that one.")
    report.reviewed_at = _now()
    report.reviewed_by = actor
    report.review_note = (note or "").strip()[:2000] or None
    session.flush()
    record_audit(session, "originality_report_reviewed", actor=actor, entity_type="originality_report",
                 entity_id=str(report.id), details={"open_serious": len(open_findings(report, blocking=True))})
    from kdp_autopilot.services.quality import refresh_project_status
    refresh_project_status(session, session.get(Project, report.project_id))
    return report


def finding_counts(report: OriginalityReport) -> dict[str, int]:
    counts = {s.value: 0 for s in FindingSeverity}
    for f in report.findings:
        counts[f.severity.value] += 1
    counts["open_serious"] = len(open_findings(report, blocking=True))
    counts["open_other"] = sum(1 for f in open_findings(report, blocking=False)
                               if f.severity in (FindingSeverity.HIGH, FindingSeverity.MEDIUM))
    counts["dismissed"] = sum(1 for f in report.findings if f.resolution == FindingResolution.DISMISSED)
    return counts


def report_checks(report: OriginalityReport) -> list[dict]:
    return json.loads(report.checks_json)


def last_resolution_at(report: OriginalityReport) -> datetime | None:
    times = [f.resolved_at for f in report.findings if f.resolved_at]
    return max(times) if times else None


def count_reports(session: Session) -> int:
    return int(session.scalar(select(func.count()).select_from(OriginalityReport)) or 0)

