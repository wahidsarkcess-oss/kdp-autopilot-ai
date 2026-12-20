"""Findings grouped by chapter, and the review reports and CSV export (v0.16).

Every report names the manuscript version, whether it is approved, and its content hash, so a report can't be
mistaken for one about other text. Reports describe what the rule-based screens found and what the owner recorded;
they never say that a claim is true, that a source supports it, or that a quotation is cleared.
"""

from __future__ import annotations

import csv
import io
import json
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from kdp_autopilot.db.models import ManuscriptVersion
from kdp_autopilot.domain.enums import OriginalityCheck
from kdp_autopilot.quality import citations as qcit
from kdp_autopilot.quality import claims as qc
from kdp_autopilot.services import claims as claims_svc
from kdp_autopilot.services import corrections as corr
from kdp_autopilot.services import evidence as ev
from kdp_autopilot.services import originality as og
from kdp_autopilot.services import quotations as quotes_svc


@dataclass(frozen=True)
class Finding:
    kind: str  # CLAIM, CITATION, QUOTATION, REPETITION, MISSED_CLAIM
    chapter: str
    passage: str
    reason: str
    severity: str  # BLOCKING, HIGH, MEDIUM, NOTE
    status: str  # what the owner has recorded, in words
    key: str
    resolved: bool


def version_label(version: ManuscriptVersion) -> str:
    state = "approved" if version.locked_at else "draft"
    return f"Manuscript version {version.version_no} ({state}), content hash {version.content_hash}"


def findings(session: Session, version: ManuscriptVersion) -> list[Finding]:
    """Every finding for the version, from all the screens, with what the owner has recorded for each."""
    project_id = version.manuscript.project_id
    clinical = claims_svc.is_clinical(session, project_id)
    chapters, _, _ = og.version_texts(session, version)
    out: list[Finding] = []
    statuses = claims_svc.claims_for_version(session, version)
    evidence = ev.evidence_by_claim(session, project_id)
    for status in statuses:
        claim = status.claim
        sev = qc.severity(claim, clinical)
        must = qc.must_verify(claim, clinical)
        settled = status.verdict == claims_svc.VERIFIED or (status.verdict == claims_svc.NOT_A_CLAIM
                                                            and (not must or qc.may_dismiss(claim)))
        rows = evidence.get(claim.key, [])
        if status.verdict:
            said = claims_svc.VERDICT_LABELS[status.verdict]
            if status.verdict == claims_svc.NOT_A_CLAIM and must and not qc.may_dismiss(claim):
                said += " (not accepted: this claim must be verified)"
        elif status.legacy_source:
            said = "Reopened: verified earlier with a typed source; needs a checked library source"
        elif any(r.status == ev.CHECKED for r in rows):
            said = "Source checked, verdict not recorded"
        elif rows:
            said = "Source supplied, not checked"
        else:
            said = "Open"
        reason = "; ".join(qc.detection_reasons(claim.text))
        if claim.manual:
            added = "Tracked after a correction" if qc.tracked_after_correction(claim) else "Added by you"
            reason = added + (f"; {reason}" if reason else "")
        out.append(Finding("CLAIM", claim.chapter, claim.text, reason, sev,
                           said, claim.key, settled))
    for chapter, text, reason in qc.possible_missed_claims(chapters, [s.claim for s in statuses]):
        out.append(Finding("MISSED_CLAIM", chapter, text, reason, "NOTE", "Hint only (not counted as a claim)",
                           qc.claim_key(text), False))
    verdicts = claims_svc.verdict_map(session, project_id)
    for problem in qcit.problems(chapters, clinical=clinical, verdicts=verdicts):
        out.append(Finding("CITATION", problem.chapter, problem.passage, f"{problem.label}: {problem.detail}",
                           "BLOCKING" if problem.blocking else "MEDIUM", "Open", problem.key, False))
    for status in quotes_svc.quotations_for_version(session, version):
        q = status.quote
        if status.disposition:
            said = quotes_svc.DISPOSITION_LABELS[status.disposition]
        else:
            said = "No decision" if q.needs_decision else "No decision needed"
        sev = "BLOCKING" if status.problem else ("HIGH" if q.long else ("MEDIUM" if q.needs_decision else "NOTE"))
        out.append(Finding("QUOTATION", q.chapter, q.passage, f"{q.label}: {q.reason}", sev, said, q.key,
                           status.disposition is not None and not status.problem))
    report = og.latest_report(session, version.id)
    if report is not None:
        for f in report.findings:
            if f.check_key != OriginalityCheck.CHAPTER_REPETITION:
                continue
            data = json.loads(f.evidence_json)
            out.append(Finding("REPETITION", _chapter_title(f.location, chapters), data.get("excerpt") or f.message,
                               f.message, "MEDIUM", "Dismissed: " + (f.resolution_note or "") if f.resolved_at else
                               "Open", f"orig-{f.id}", f.resolved_at is not None))
    return out


def _chapter_title(location: str | None, chapters) -> str:
    for chapter in chapters:
        if location and (location == chapter.title or location.endswith(chapter.title)):
            return chapter.title
    return location or "Whole book"


def by_chapter(version_chapters: list[str], items: list[Finding]) -> dict[str, list[Finding]]:
    """Every chapter of the version in order (with an empty list when it has no findings), then any others."""
    grouped: dict[str, list[Finding]] = {title: [] for title in version_chapters}
    for item in items:
        grouped.setdefault(item.chapter, []).append(item)
    return grouped


CSV_FIELDS = ("manuscript_version", "content_hash", "approved", "kind", "chapter", "severity", "status", "resolved",
              "reason", "passage", "key")


def findings_csv(version: ManuscriptVersion, items: list[Finding]) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(CSV_FIELDS)
    for f in items:
        writer.writerow([version.version_no, version.content_hash, "yes" if version.locked_at else "no", f.kind,
                         f.chapter, f.severity, f.status, "yes" if f.resolved else "no", f.reason, _safe(f.passage),
                         f.key])
    return buffer.getvalue().encode("utf-8-sig")


def _safe(text: str) -> str:
    """Spreadsheet-safe cell: a passage starting with =, +, - or @ is not run as a formula."""
    return "'" + text if text[:1] in ("=", "+", "-", "@") else text


REPORTS = {
    "claims": "Unresolved clinical and must-verify claims",
    "citations": "Citation repair",
    "quotations": "Quotation and copyright review",
    "repetition": "Chapter repetition",
    "sources": "Source inventory",
    "corrections": "Corrections",
}


def report_markdown(session: Session, version: ManuscriptVersion, which: str,
                    items: list[Finding] | None = None) -> str:
    """One report as Markdown. ``items``: the version's findings when already worked out (they are the same for
    every report of the version)."""
    items = findings(session, version) if items is None else items
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines = [f"# {REPORTS[which]}: {version.title}", "", f"{version_label(version)}", f"Generated {now}.", "",
             "Rule-based screens and the owner's own records only. The app does not decide that a claim is true, "
             "that a source supports it, or that a quotation is cleared for use.", ""]
    project_id = version.manuscript.project_id

    def listing(kind: str, keep) -> None:
        chosen = [f for f in items if f.kind == kind and keep(f)]
        if not chosen:
            lines.append("Nothing to report.")
            return
        for chapter, group in by_chapter([], chosen).items():
            lines.extend([f"## {chapter}", ""])
            for f in group:
                lines.append(f"- **{f.severity}** · {f.status} · {f.reason}")
                lines.append(f"  > {f.passage[:600]}")
            lines.append("")

    if which == "claims":
        listing("CLAIM", lambda f: not f.resolved and f.severity == qc.BLOCKING)
    elif which == "citations":
        listing("CITATION", lambda f: True)
    elif which == "quotations":
        listing("QUOTATION", lambda f: f.severity != "NOTE" or f.status not in ("No decision needed",))
    elif which == "repetition":
        listing("REPETITION", lambda f: True)
    elif which == "sources":
        evidence = ev.evidence_by_claim(session, project_id)
        claims = {s.claim.key: s.claim for s in claims_svc.claims_for_version(session, version)}
        per_source: dict[int, list[tuple[str, ev.Evidence]]] = defaultdict(list)
        for key, rows in evidence.items():
            for row in rows:
                per_source[row.source_id].append((key, row))
        sources = ev.list_sources(session, include_retired=True)
        if not sources:
            lines.append("The reference library is empty.")
        for source in sources:
            problems = ev.source_problems(source)
            lines.append(f"## {ev.format_citation(source)}")
            lines.append(f"- Type: {ev.SOURCE_TYPE_LABELS[source.source_type]}"
                         + (" (retired)" if source.retired else ""))
            lines.append(f"- Last checked: {source.last_checked_on.isoformat() if source.last_checked_on else 'never'}")
            if problems:
                lines.append(f"- Missing or out of date: {'; '.join(problems)}")
            for key, row in per_source.get(source.id, []):
                claim = claims.get(key)
                where = claim.chapter if claim else "not in this version"
                lines.append(f"  - {ev.STATUS_LABELS[row.status]} at {row.section or 'no page given'} ({where}): "
                             f"{(claim.text if claim else key)[:200]}")
            lines.append("")
    elif which == "corrections":
        rows = corr.project_corrections(session, project_id)
        p = corr.progress(rows)
        lines.append(f"{p.total} correction(s): {p.proposed} proposed, {p.accepted} accepted, {p.rejected} rejected, "
                     f"{p.applied} applied.")
        lines.append("")
        for row in rows:
            lines.append(f"- #{row.id} {corr.STATUS_LABELS[row.status]} · {corr.KIND_LABELS[row.finding_kind]} · "
                         f"{row.finding_summary[:120]}")
            lines.append(f"  - Original: {row.original_text[:400]}")
            lines.append(f"  - Proposed: {row.proposed_text[:400]}")
    else:
        raise KeyError(which)
    return "\n".join(lines).rstrip() + "\n"
