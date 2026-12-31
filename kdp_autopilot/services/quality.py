"""Quality Control service: compliance declarations, quality reports, owner review and the approval gate.

Every check returns PASS, WARNING, FAIL or NOT_EVALUABLE, and no missing check
ever counts as a pass. Formatting checks come from the newest Phase 5
production build of the version (its files are re-checked for changes first);
with no build they stay NOT_EVALUABLE. The listing metadata and book
description checks come from the newest KDP listing saved for the version
(Phase 6); with no current listing they stay NOT_EVALUABLE and block approval.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from kdp_autopilot.db.models import (
    AuditLog,
    ComplianceDeclaration,
    Competitor,
    ManuscriptVersion,
    OriginalityReport,
    Project,
    QualityReport,
    UserSetting,
)
from kdp_autopilot.domain.enums import (
    AIDisclosure,
    CheckStatus,
    FindingResolution,
    PublicationStatus,
    QualityCategory,
    RightsBasis,
)
from kdp_autopilot.domain.enums import ListingCheckGroup
from kdp_autopilot.factory.guards import find_placeholders
from kdp_autopilot.quality.checks import (
    AI_SOURCES,
    ENGINE_VERSION,
    Declaration,
    ListingResults,
    OriginalitySummary,
    QualityInput,
    revision_tool,
    run_quality,
)
from kdp_autopilot.services import claims as claims_svc
from kdp_autopilot.services import quotations as quotes_svc
from kdp_autopilot.services import listing as lst
from kdp_autopilot.services import manuscripts as ms
from kdp_autopilot.services import originality as og
from kdp_autopilot.services import page_look
from kdp_autopilot.services import production as prod
from kdp_autopilot.services.audit import record_audit

OWNER = "owner"
ALLOWLIST_KEY = "quality.spelling_allowlist"
QUALITY_STATUSES = {PublicationStatus.CONTENT_COMPLETE, PublicationStatus.QUALITY_REVIEW,
                    PublicationStatus.QUALITY_FAILED, PublicationStatus.READY_FOR_APPROVAL}


class QualityError(ValueError):
    """A request was refused (shown to the owner as is)."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(value: datetime | None) -> datetime | None:
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def _project(session: Session, project_id: str) -> Project:
    project = session.get(Project, project_id)
    if project is None:
        raise QualityError(f"Project {project_id} does not exist.")
    return project


# --- declarations and settings ----------------------------------------------------------------

def record_declaration(session: Session, project_id: str, *, rights_basis: RightsBasis, ai_text: AIDisclosure,
                       ai_images: AIDisclosure, ai_translation: AIDisclosure, notes: str | None = None,
                       actor: str = OWNER) -> ComplianceDeclaration:
    """Add the owner's rights and AI-use declaration. Older declarations are kept; the newest applies."""
    _project(session, project_id)
    declaration = ComplianceDeclaration(project_id=project_id, rights_basis=rights_basis, ai_text=ai_text,
                                        ai_images=ai_images, ai_translation=ai_translation,
                                        notes=(notes or "").strip()[:2000] or None, declared_by=actor)
    session.add(declaration)
    session.flush()
    record_audit(session, "compliance_declared", actor=actor, entity_type="project", entity_id=project_id,
                 details={"declaration": declaration.id, "rights": rights_basis.value, "ai_text": ai_text.value,
                          "ai_images": ai_images.value, "ai_translation": ai_translation.value})
    return declaration


def latest_declaration(session: Session, project_id: str) -> ComplianceDeclaration | None:
    return session.scalar(select(ComplianceDeclaration).where(ComplianceDeclaration.project_id == project_id)
                          .order_by(ComplianceDeclaration.id.desc()).limit(1))


def load_spelling_allowlist(session: Session) -> list[str]:
    row = session.scalar(select(UserSetting).where(UserSetting.key == ALLOWLIST_KEY))
    try:
        value = json.loads(row.value) if row else []
    except ValueError:
        return []
    return [str(v) for v in value if isinstance(v, str)] if isinstance(value, list) else []


def save_spelling_allowlist(session: Session, raw: str, *, actor: str = OWNER) -> list[str]:
    try:
        words = [w.lower() for w in og.parse_terms(raw, max_terms=2000, max_len=60)]
    except og.OriginalityError as exc:
        raise QualityError(str(exc)) from None
    row = session.scalar(select(UserSetting).where(UserSetting.key == ALLOWLIST_KEY))
    if row is None:
        session.add(UserSetting(key=ALLOWLIST_KEY, value=json.dumps(words)))
    else:
        row.value = json.dumps(words)
    session.flush()
    record_audit(session, "spelling_allowlist_saved", actor=actor, entity_type="user_setting",
                 entity_id=ALLOWLIST_KEY, details={"words": len(words)})
    return words


# --- running ------------------------------------------------------------------------------

def originality_summary(report: OriginalityReport | None) -> OriginalitySummary | None:
    if report is None:
        return None
    counts = og.finding_counts(report)
    return OriginalitySummary(report_id=report.id, status=report.overall_status,
                              open_blocking=counts["open_serious"], open_warnings=counts["open_other"],
                              reviewed=report.reviewed_at is not None)


def build_input(session: Session, version: ManuscriptVersion, files_root: Path | None = None
                ) -> tuple[QualityInput, OriginalityReport | None, ComplianceDeclaration | None]:
    manuscript = version.manuscript
    project = manuscript.project
    chapters, missing, info = og.version_texts(session, version)
    toc = [entry["title"] for entry, _ in ms.version_chapters(session, version)]
    sources = frozenset(s for item in info.values() for s in item["sources"])
    tools = frozenset(revision_tool(s, p, n) for item in info.values() for s, p, n in item.get("tools", ())
                      if s in AI_SOURCES)
    decl_row = latest_declaration(session, project.id)
    declaration = None if decl_row is None else Declaration(decl_row.rights_basis, decl_row.ai_text,
                                                            decl_row.ai_images, decl_row.ai_translation)
    orig = og.latest_report(session, version.id)
    competitors = list(session.scalars(select(Competitor)))
    formatting = prod.formatting_for_version(session, version, files_root)
    summary = lst.summary_for_version(session, version, files_root)
    listing = None if summary is None else ListingResults(
        listing_no=summary.listing_no,
        metadata=[(c.name, c.status, c.detail) for c in summary.group(ListingCheckGroup.METADATA)],
        description=[(c.name, c.status, c.detail) for c in summary.group(ListingCheckGroup.DESCRIPTION)],
        stale=summary.stale)
    data = QualityInput(
        title=version.title, subtitle=version.subtitle, book_type=project.book_type, chapters=chapters,
        toc_titles=toc, missing_chapters=missing,
        chapter_validation={title: item["validation"] for title, item in info.items()},
        target_reader=manuscript.target_reader, reading_level=manuscript.reading_level,
        age_range=manuscript.age_range, revision_sources=sources, ai_tools=tools, declaration=declaration,
        originality=originality_summary(orig), competitor_titles=[c.title for c in competitors],
        competitor_authors=[c.author for c in competitors if c.author],
        spelling_allowlist=frozenset(load_spelling_allowlist(session)),
        formatting=formatting.checks, listing=listing,
        claim_verdicts=claims_svc.verdict_map(session, project.id),
        clinical=claims_svc.is_clinical(session, project.id),
        quote_dispositions=quotes_svc.disposition_map(session, project.id),
        manual_claims=claims_svc.manual_claim_tuples(session, project.id), story=og.is_story(session, project),
    )
    return data, orig, decl_row


def run_review(session: Session, version_id: int, *, actor: str = OWNER,
               files_root: Path | None = None) -> QualityReport:
    """Run every check. ``files_root`` is the data folder, needed to re-check the production files."""
    version = og.get_version(session, version_id)
    data, orig, declaration = build_input(session, version, files_root)
    build = prod.latest_build(session, version.id)
    listing = lst.listing_for_version(session, version.id)
    result = run_quality(data)
    report = QualityReport(
        project_id=version.manuscript.project_id, manuscript_version_id=version.id,
        originality_report_id=orig.id if orig else None, declaration_id=declaration.id if declaration else None,
        version_hash=version.content_hash, engine_version=ENGINE_VERSION, overall_status=result.overall_status,
        content_status=result.category_status(QualityCategory.CONTENT),
        formatting_status=result.category_status(QualityCategory.FORMATTING),
        compliance_status=result.category_status(QualityCategory.COMPLIANCE),
        checks_json=json.dumps([c.to_dict() for c in result.checks]),
        production_build_id=build.id if build else None,
        listing_version_id=listing.id if listing else None,
    )
    session.add(report)
    session.flush()
    record_audit(session, "quality_review_run", actor=actor, entity_type="manuscript_version",
                 entity_id=str(version.id), details={"report": report.id, "status": result.overall_status.value,
                                                     "blockers": len(result.blockers),
                                                     "production_build": report.production_build_id,
                                                     "listing": report.listing_version_id})
    refresh_project_status(session, version.manuscript.project)
    return report


def get_report(session: Session, report_id: int) -> QualityReport:
    report = session.get(QualityReport, report_id)
    if report is None:
        raise QualityError(f"Quality report {report_id} does not exist.")
    return report


def latest_report(session: Session, version_id: int) -> QualityReport | None:
    return session.scalar(select(QualityReport).where(QualityReport.manuscript_version_id == version_id)
                          .order_by(QualityReport.id.desc()).limit(1))


def project_reports(session: Session, project_id: str) -> list[QualityReport]:
    return list(session.scalars(select(QualityReport).where(QualityReport.project_id == project_id)
                                .order_by(QualityReport.id.desc())))


def report_checks(report: QualityReport) -> list[dict]:
    return json.loads(report.checks_json)


def blockers(report: QualityReport) -> list[dict]:
    return [c for c in report_checks(report) if c.get("blocks_approval")]


def owner_items(report: QualityReport) -> list[dict]:
    """Checks the owner confirms in their review: confirmable NOT_EVALUABLE checks and every WARNING."""
    return [c for c in report_checks(report) if c["status"] == CheckStatus.WARNING.value
            or (c["status"] == CheckStatus.NOT_EVALUABLE.value and c.get("owner_confirmable"))]


def stale_reasons(session: Session, report: QualityReport) -> list[str]:
    """Why a quality report no longer reflects the current inputs (empty when it is current)."""
    reasons = []
    orig = og.latest_report(session, report.manuscript_version_id)
    if (orig.id if orig else None) != report.originality_report_id:
        reasons.append("A newer originality report exists.")
    elif orig is not None:
        created = _aware(report.created_at)
        changed = [_aware(og.last_resolution_at(orig)), _aware(orig.reviewed_at)]
        if any(t is not None and t > created for t in changed):
            reasons.append("Originality findings or their review changed after this report.")
    declaration = latest_declaration(session, report.project_id)
    if (declaration.id if declaration else None) != report.declaration_id:
        reasons.append("The rights and AI declaration changed after this report.")
    build = prod.latest_build(session, report.manuscript_version_id)
    if (build.id if build else None) != report.production_build_id:
        reasons.append("A newer production build exists.")
    listing = lst.listing_for_version(session, report.manuscript_version_id)
    if (listing.id if listing else None) != report.listing_version_id:
        reasons.append("A newer KDP listing was saved after this report.")
    verdict_at = _aware(claims_svc.last_verdict_at(session, report.project_id))
    if verdict_at is not None and verdict_at > _aware(report.created_at):
        reasons.append("Claim verdicts changed after this report.")
    manual_at = _aware(claims_svc.last_manual_at(session, report.project_id))
    if manual_at is not None and manual_at > _aware(report.created_at):
        reasons.append("Manual claims were added or withdrawn after this report.")
    decision_at = _aware(quotes_svc.last_decision_at(session, report.project_id))
    if decision_at is not None and decision_at > _aware(report.created_at):
        reasons.append("Quotation decisions changed after this report.")
    clinical_at = _aware(session.scalar(select(func.max(AuditLog.occurred_at)).where(
        AuditLog.action == "project_clinical_set", AuditLog.entity_id == report.project_id)))
    if clinical_at is not None and clinical_at > _aware(report.created_at):
        reasons.append("The clinical or health material setting changed after this report.")
    return reasons


def mark_reviewed(session: Session, report_id: int, *, confirmed: bool, note: str | None = None,
                  actor: str = OWNER) -> QualityReport:
    report = get_report(session, report_id)
    if report.reviewed_at is not None:
        raise QualityError("This report is already reviewed.")
    latest = latest_report(session, report.manuscript_version_id)
    if latest is None or latest.id != report.id:
        raise QualityError("A newer report exists for this version. Review that one.")
    if stale_reasons(session, report):
        raise QualityError("This report is out of date. Run the quality checks again first.")
    if not confirmed:
        raise QualityError("Confirm that you read the report and checked the items marked for your review.")
    report.reviewed_at = _now()
    report.reviewed_by = actor
    report.review_note = (note or "").strip()[:2000] or None
    session.flush()
    record_audit(session, "quality_report_reviewed", actor=actor, entity_type="quality_report",
                 entity_id=str(report.id), details={"items_confirmed": [c["key"] for c in owner_items(report)],
                                                    "blockers": len(blockers(report))})
    refresh_project_status(session, session.get(Project, report.project_id))
    return report


# --- the approval gate ----------------------------------------------------------------------

@dataclass
class Readiness:
    ready: bool
    reasons: list[str] = field(default_factory=list)
    version: ManuscriptVersion | None = None
    originality: OriginalityReport | None = None
    quality: QualityReport | None = None
    quality_stale: bool = False

    @property
    def failed(self) -> bool:
        """True when a check failed or a serious originality finding is open (not just incomplete)."""
        if self.originality is not None and og.open_findings(self.originality, blocking=True):
            return True
        if self.quality is None or self.quality_stale:
            return False
        return any(c["status"] == CheckStatus.FAIL.value for c in blockers(self.quality))


def readiness(session: Session, project_id: str) -> Readiness:
    """Whether the project's approved manuscript may go forward to publishing approval."""
    project = _project(session, project_id)
    manuscript = project.manuscript
    if manuscript is None:
        return Readiness(False, ["The book has no manuscript yet."])
    newest = ms.latest_version(session, manuscript.id)
    if newest is None or newest.locked_at is None:
        return Readiness(False, ["Approve the newest manuscript version in the Manuscript Editor first."], newest)
    state = ms.current_state(session, manuscript)
    out = Readiness(False, [], newest, og.latest_report(session, newest.id), latest_report(session, newest.id))
    if state.content_hash != newest.content_hash:
        out.reasons.append("Chapters changed after the manuscript was approved. Save and approve a new version.")
    if out.originality is None:
        out.reasons.append("Run the originality review on the approved version.")
    else:
        serious = og.open_findings(out.originality, blocking=True)
        if serious:
            out.reasons.append(f"{len(serious)} serious originality finding(s) are still open.")
        if out.originality.reviewed_at is None:
            out.reasons.append("Review the originality report.")
    if out.quality is None:
        out.reasons.append("Run the quality checks on the approved version.")
    else:
        stale = stale_reasons(session, out.quality)
        out.quality_stale = bool(stale)
        out.reasons.extend(stale)
        for check in blockers(out.quality):
            out.reasons.append(f"{check['name']}: {check['status']}. {check['detail']}")
        if out.quality.reviewed_at is None:
            out.reasons.append("Review the quality report.")
    if out.quality is None or not any(c["key"] == "content_policy" for c in blockers(out.quality)):
        # Read live, so a report made before a placeholder rule existed can't let one through.
        out.reasons.extend(placeholder_reasons(session, newest))
    # Critical problems of the readiness report, for books planned with a kind (v0.37). Older books are only advised.
    from kdp_autopilot.services import editorial
    out.reasons.extend(r for r in editorial.blocking_reasons(session, project_id) if not any(r[:40] in x for x in out.reasons))
    # The check of the printed pages, once it has run on the newest files (publishing.current_items runs it).
    out.reasons.extend(page_look.written_problems(session, prod.latest_build(session, newest.id)))
    out.ready = not out.reasons
    return out


def placeholder_reasons(session: Session, version: ManuscriptVersion) -> list[str]:
    """One line for each chapter of the version that still has placeholder text, such as "[KDP-assigned ISBN]"."""
    return [f"Placeholder text in '{entry['title']}': {', '.join(found[:3])}. Delete it in the Manuscript Editor."
            for entry, rev in ms.version_chapters(session, version)
            if rev is not None and (found := find_placeholders(rev.content))]


def refresh_project_status(session: Session, project: Project | None) -> PublicationStatus | None:
    """Move a project between CONTENT_COMPLETE, QUALITY_REVIEW, QUALITY_FAILED and READY_FOR_APPROVAL."""
    if project is None or project.status not in QUALITY_STATUSES:
        return None
    gate = readiness(session, project.id)
    if gate.version is None or gate.version.locked_at is None:
        return None
    if gate.originality is None and gate.quality is None:
        new = PublicationStatus.CONTENT_COMPLETE
    elif gate.ready:
        new = PublicationStatus.READY_FOR_APPROVAL
    elif gate.failed:
        new = PublicationStatus.QUALITY_FAILED
    else:
        new = PublicationStatus.QUALITY_REVIEW
    if new != project.status:
        old = project.status
        project.status = new
        session.flush()
        record_audit(session, "project_status_changed", entity_type="project", entity_id=project.id,
                     details={"from": old.value, "to": new.value, "reason": "quality gate"})
    return new


# --- export ------------------------------------------------------------------------------

def report_bundle(session: Session, version_id: int) -> dict:
    """Everything known about one version's originality and quality, as plain data for JSON export."""
    version = og.get_version(session, version_id)
    orig = og.latest_report(session, version.id)
    quality = latest_report(session, version.id)
    gate = readiness(session, version.manuscript.project_id)
    declaration = latest_declaration(session, version.manuscript.project_id)

    def when(value):
        return _aware(value).isoformat() if value else None

    return {
        "notice": "These checks find risks. They are not legal advice and do not prove the book is free of "
                  "copyright or trademark problems.",
        "project_id": version.manuscript.project_id,
        "version": {"id": version.id, "number": version.version_no, "title": version.title,
                    "subtitle": version.subtitle, "words": version.word_count, "hash": version.content_hash,
                    "approved": version.locked_at is not None},
        "declaration": None if declaration is None else {
            "rights_basis": declaration.rights_basis.value, "ai_text": declaration.ai_text.value,
            "ai_images": declaration.ai_images.value, "ai_translation": declaration.ai_translation.value,
            "notes": declaration.notes, "declared_at": when(declaration.declared_at)},
        "originality": None if orig is None else {
            "report_id": orig.id, "status": orig.overall_status.value, "engine": orig.engine_version,
            "created_at": when(orig.created_at), "reviewed_at": when(orig.reviewed_at),
            "review_note": orig.review_note, "checks": og.report_checks(orig),
            "settings": json.loads(orig.settings_json),
            "findings": [{"id": f.id, "check": f.check_key.value, "severity": f.severity.value,
                          "confidence": f.confidence.value, "blocking": f.blocking, "location": f.location,
                          "message": f.message, "evidence": json.loads(f.evidence_json),
                          "resolution": f.resolution.value, "resolution_note": f.resolution_note,
                          "resolved_at": when(f.resolved_at)} for f in orig.findings]},
        "quality": None if quality is None else {
            "report_id": quality.id, "status": quality.overall_status.value, "engine": quality.engine_version,
            "content": quality.content_status.value, "formatting": quality.formatting_status.value,
            "compliance": quality.compliance_status.value, "created_at": when(quality.created_at),
            "reviewed_at": when(quality.reviewed_at), "review_note": quality.review_note,
            "production_build_id": quality.production_build_id, "listing_version_id": quality.listing_version_id,
            "stale": stale_reasons(session, quality), "checks": report_checks(quality)},
        "ready_for_approval": gate.ready if gate.version and gate.version.id == version.id else False,
        "open_reasons": gate.reasons if gate.version and gate.version.id == version.id else
        ["This is not the newest manuscript version."],
    }


def bundle_markdown(bundle: dict) -> str:
    v = bundle["version"]
    lines = [f"# Quality and originality report: {v['title']}", "",
             f"Manuscript version {v['number']} ({'approved' if v['approved'] else 'draft'}), "
             f"{v['words']:,} words. Content hash `{v['hash'][:16]}`.", "", f"> {bundle['notice']}", ""]
    lines += ["## Ready for publishing approval", "",
              "Yes." if bundle["ready_for_approval"] else "Not yet:", ""]
    lines += [f"- {r}" for r in bundle["open_reasons"]] + [""]
    decl = bundle["declaration"]
    lines += ["## Rights and AI declaration", ""]
    lines += (["Not declared yet.", ""] if decl is None else [
        f"- Rights: {decl['rights_basis']}", f"- AI text: {decl['ai_text']}", f"- AI images: {decl['ai_images']}",
        f"- AI translation: {decl['ai_translation']}", ""])
    orig = bundle["originality"]
    lines += ["## Originality", ""]
    if orig is None:
        lines += ["Not run yet.", ""]
    else:
        lines += [f"Overall: **{orig['status']}** (report {orig['report_id']}, "
                  f"{'reviewed' if orig['reviewed_at'] else 'not reviewed'}).", "",
                  "| Check | Status | Detail |", "|---|---|---|"]
        lines += [f"| {c['label']} | {c['status']} | {c['detail'].replace('|', '/')} |" for c in orig["checks"]]
        lines += ["", "### Findings", ""]
        if not orig["findings"]:
            lines += ["None.", ""]
        for f in orig["findings"]:
            state = "open" if f["resolution"] == FindingResolution.OPEN.value else \
                f"dismissed: {f['resolution_note']}"
            lines.append(f"- **{f['severity']}** ({f['confidence']} confidence), {f['check']}"
                         f"{', ' + f['location'] if f['location'] else ''}: {f['message']} [{state}]")
        lines.append("")
    quality = bundle["quality"]
    lines += ["## Quality control", ""]
    if quality is None:
        lines += ["Not run yet.", ""]
    else:
        lines += [f"Overall: **{quality['status']}**. Content {quality['content']}, formatting "
                  f"{quality['formatting']}, compliance {quality['compliance']} "
                  f"({'reviewed' if quality['reviewed_at'] else 'not reviewed'}).", ""]
        if quality["stale"]:
            lines += [f"Out of date: {' '.join(quality['stale'])}", ""]
        for category in QualityCategory:
            lines += [f"### {category.value.title()}", "", "| Check | Status | Detail |", "|---|---|---|"]
            lines += [f"| {c['name']} | {c['status']} | {c['detail'].replace('|', '/')} |"
                      for c in quality["checks"] if c["category"] == category.value]
            lines.append("")
    return "\n".join(lines)
