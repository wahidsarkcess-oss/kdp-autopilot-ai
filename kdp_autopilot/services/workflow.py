"""One view of a written book's whole way to Amazon: sixteen stages, from research to the KDP status.

Nothing is stored here. Every stage is worked out from the records the other pages already keep (research,
scores, the plan, chapter revisions, manuscript versions, originality and quality reports, claim verdicts,
production builds, listings, approvals, the package export and the publishing status), so this view can never
drift from the truth, and a change anywhere (an edited chapter, a new build) shows here at once.

Each stage is DONE, CURRENT (the next one to do), TODO, PROBLEM (something failed or went out of date) or
OPTIONAL (recommended, but the book can go on without it: research and scoring for a topic typed straight in).
The app never submits or publishes: the last two stages are the owner's own steps on KDP, recorded here.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from kdp_autopilot.db.models import AuditLog, Chapter, Competitor, ManuscriptVersion, Project
from kdp_autopilot.domain.enums import CheckStatus, PublicationStatus
from kdp_autopilot.services import listing as lst
from kdp_autopilot.services import manuscripts as ms
from kdp_autopilot.services import opportunities as opp
from kdp_autopilot.services import originality as og
from kdp_autopilot.services import production as prod
from kdp_autopilot.services import page_look
from kdp_autopilot.services import publishing as pub
from kdp_autopilot.services import quality as qsvc

S = PublicationStatus
DONE, CURRENT, TODO, PROBLEM, OPTIONAL = "DONE", "CURRENT", "TODO", "PROBLEM", "OPTIONAL"
AFTER_SUBMIT = {S.SUBMITTED, S.PUBLISHED}


@dataclass
class Stage:
    number: int
    key: str
    name: str
    status: str = TODO
    detail: str = ""
    page_key: str = "create-book"
    required: bool = True


@dataclass
class Workflow:
    project_id: str
    title: str
    stages: list[Stage]
    problems: list[str] = field(default_factory=list)

    @property
    def done(self) -> int:
        return sum(1 for s in self.stages if s.status == DONE)

    @property
    def next_stage(self) -> Stage | None:
        """The first required stage that is not done (a problem comes first, as it must be fixed)."""
        return next((s for s in self.stages if s.required and s.status in (PROBLEM, CURRENT, TODO)), None)

    @property
    def percent(self) -> float:
        required = [s for s in self.stages if s.required]
        return sum(1 for s in required if s.status == DONE) / len(required) if required else 0.0


def _short(problems: list[str]) -> str:
    """The page check's first item in a few words ("Page check, words that describe…"), and how many more."""
    first = problems[0].split(": ", 1)[0].split(" (", 1)[0].rstrip(".")
    more = len(problems) - 1
    return first + (f" (and {more} more)" if more else "")


def _aware(value: datetime | None) -> datetime | None:
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def _check(report, key: str) -> dict | None:
    return next((c for c in qsvc.report_checks(report) if c["key"] == key), None) if report else None


def book_workflow(session: Session, project_id: str, files_root: Path) -> Workflow:
    """The sixteen stages of one written book; ``files_root`` is the data folder, to re-check saved files."""
    project = session.get(Project, project_id)
    if project is None:
        raise ValueError(f"Project {project_id} does not exist.")
    st = [Stage(1, "research", "Research the niche", page_key="research-a-niche", required=False),
          Stage(2, "evaluate", "Evaluate the opportunity", page_key="opportunities", required=False),
          Stage(3, "concept", "Approve the book concept"),
          Stage(4, "outline", "Create the outline"),
          Stage(5, "chapters", "Write the chapters"),
          Stage(6, "manuscript", "Review and approve the manuscript"),
          Stage(7, "references", "Verify claims and references", page_key="quality-control"),
          Stage(8, "originality", "Run the originality checks", page_key="originality-guard"),
          Stage(9, "quality", "Run the quality checks", page_key="quality-control"),
          Stage(10, "files", "Make the interior and cover"),
          Stage(11, "validate", "Validate the files"),
          Stage(12, "listing", "Write the KDP listing", page_key="kdp-listing-builder"),
          Stage(13, "pricing", "Check prices and royalties", page_key="kdp-listing-builder"),
          Stage(14, "approval", "Approve for publication", page_key="publishing-manager"),
          Stage(15, "package", "Export the publication package", page_key="publishing-manager"),
          Stage(16, "status", "Submit on KDP and record the status", page_key="publishing-manager")]
    by = {s.key: s for s in st}
    manuscript = project.manuscript
    title = (manuscript.title if manuscript else None) or project.working_title

    # 1-2: research and scoring (recommended).
    if project.niche_id is not None:
        books = session.scalar(select(func.count()).select_from(Competitor)
                               .where(Competitor.niche_id == project.niche_id)) or 0
        if books:
            by["research"].status, by["research"].detail = DONE, f"{project.niche.name}: {books} competitor(s)"
        else:
            by["research"].status = OPTIONAL
            by["research"].detail = f"{project.niche.name}: no competitors recorded yet"
        score = opp.latest_score(session, project.niche_id)
        if score is not None:
            result = opp.load_result(score)
            by["evaluate"].status = DONE
            by["evaluate"].detail = (f"{result.overall_score:.0f}/100, {result.confidence.value.lower()} confidence"
                                     if result.overall_score is not None else "Insufficient data to score")
        else:
            by["evaluate"].status, by["evaluate"].detail = OPTIONAL, "Not scored"
    else:
        by["research"].status = by["evaluate"].status = OPTIONAL
        by["research"].detail = "The book was started from a topic, without niche research"

    # 3-5: plan and chapters.
    chapters = list(session.scalars(select(Chapter).where(Chapter.manuscript_id == manuscript.id)
                                    .order_by(Chapter.position))) if manuscript else []
    if manuscript is not None and manuscript.title:
        by["concept"].status, by["concept"].detail = DONE, manuscript.title
    if chapters:
        by["outline"].status, by["outline"].detail = DONE, f"{len(chapters)} chapters planned"
        written = sum(1 for c in chapters if ms.latest_revision(session, c.id) is not None)
        by["chapters"].detail = f"{written} of {len(chapters)} written"
        by["chapters"].status = DONE if written == len(chapters) else TODO

    # 6: the approved manuscript version.
    version: ManuscriptVersion | None = ms.latest_version(session, manuscript.id) if manuscript else None
    gate = qsvc.readiness(session, project.id) if version is not None else None
    if version is not None and version.locked_at is not None:
        state = ms.current_state(session, manuscript)
        if state.content_hash != version.content_hash:
            by["manuscript"].status = PROBLEM
            by["manuscript"].detail = f"Chapters changed after version {version.version_no} was approved"
        else:
            by["manuscript"].status, by["manuscript"].detail = DONE, f"Version {version.version_no} approved"
    elif version is not None:
        by["manuscript"].detail = f"Version {version.version_no} saved, not approved yet"
    locked = by["manuscript"].status == DONE

    # 7-9: claims and references, originality, quality.
    report = gate.quality if gate else None
    stale = bool(gate and gate.quality_stale)
    if locked and report is not None:
        claims, cites = _check(report, "claims_verified"), _check(report, "citations")
        statuses = [c["status"] for c in (claims, cites) if c]
        if CheckStatus.FAIL.value in statuses:
            by["references"].status = PROBLEM
            by["references"].detail = next(c["detail"] for c in (claims, cites) if c and c["status"] == "FAIL")
        elif stale:
            by["references"].status, by["references"].detail = PROBLEM, "The quality report is out of date"
        elif statuses:
            by["references"].status = DONE
            by["references"].detail = ("Some claims or citations have warnings" if "WARNING" in statuses
                                       else "Claims and citations checked")
    orig = gate.originality if gate else None
    if locked and orig is not None:
        serious = og.open_findings(orig, blocking=True)
        if serious:
            by["originality"].status = PROBLEM
            by["originality"].detail = f"{len(serious)} serious finding(s) open"
        elif orig.reviewed_at is None:
            by["originality"].detail = "Report ready: review it"
        else:
            by["originality"].status, by["originality"].detail = DONE, "Reviewed, no serious findings open"
    if locked and report is not None:
        blockers = qsvc.blockers(report)
        if stale:
            by["quality"].status, by["quality"].detail = PROBLEM, "Out of date: run the quality review again"
        elif blockers:
            by["quality"].status = PROBLEM
            by["quality"].detail = f"{len(blockers)} check(s) block approval"
        elif report.reviewed_at is None:
            by["quality"].detail = "Report ready: review and sign it"
        else:
            by["quality"].status, by["quality"].detail = DONE, f"Report {report.id} reviewed"

    # 10-11: production files and their validation (from the build's own checks).
    build = prod.latest_build(session, version.id) if locked else None
    if build is not None:
        by["files"].status, by["files"].detail = DONE, f"Build {build.id}"
        status = build.formatting_status
        stopped = page_look.written_problems(session, build)
        if stopped:
            by["validate"].status, by["validate"].detail = PROBLEM, _short(stopped)
            by["validate"].page_key = "quality-control"  # it lists each item with the button that fixes it
        elif status == CheckStatus.FAIL:
            by["validate"].status, by["validate"].detail = PROBLEM, "A formatting check failed on the newest files"
        elif status in (CheckStatus.PASS, CheckStatus.WARNING):
            by["validate"].status, by["validate"].detail = DONE, f"Formatting checks: {status.value.lower()}"
        else:
            by["validate"].detail = "Some formatting checks could not run: see the build"

    # 12-13: listing and prices.
    summary = lst.summary_for_version(session, version, files_root) if locked else None
    if summary is not None:
        by["listing"].status, by["listing"].detail = DONE, f"Listing {summary.listing_no} saved"
        if summary.stale:
            by["listing"].status, by["listing"].detail = PROBLEM, summary.stale[0]
        price = next((c for c in summary.checks if c.key == "prices"), None)
        if price is None or price.status == CheckStatus.NOT_EVALUABLE:
            by["pricing"].detail = "Prices not checked yet"
        elif price.status == CheckStatus.FAIL:
            by["pricing"].status, by["pricing"].detail = PROBLEM, price.detail
        else:
            by["pricing"].status = DONE
            by["pricing"].detail = "Prices cover printing; royalties shown are estimates, not earnings"

    # 14-16: approval, package and the owner's KDP steps.
    approval = pub.current_approval(session, project.id)
    if approval is not None:
        by["approval"].status, by["approval"].detail = DONE, f"Approved {approval.approved_at:%Y-%m-%d}"
        exported = session.scalar(select(func.max(AuditLog.occurred_at)).where(
            AuditLog.action == "approved_package_exported", AuditLog.entity_id == project.id))
        if exported is not None and _aware(exported) >= _aware(approval.approved_at):
            by["package"].status, by["package"].detail = DONE, f"Exported {exported:%Y-%m-%d}"
        else:
            by["package"].detail = "Download the approved package"
    elif project.status == S.READY_FOR_APPROVAL:
        by["approval"].detail = "Ready: approve with your password"
    if project.status in AFTER_SUBMIT:
        by["status"].status = DONE if project.status == S.PUBLISHED else CURRENT
        by["status"].detail = "Published on Amazon" if project.status == S.PUBLISHED else "Submitted; waiting for KDP"
    elif project.status in (S.REJECTED, S.ON_HOLD):
        by["status"].status = PROBLEM
        by["status"].detail = "Rejected by KDP: fix and approve again" if project.status == S.REJECTED else "On hold"

    nxt = next((s for s in st if s.required and s.status in (TODO, PROBLEM, CURRENT)), None)
    if nxt is not None and nxt.status == TODO:
        nxt.status = CURRENT
    problems = [f"{s.name}: {s.detail}" for s in st if s.status == PROBLEM]
    return Workflow(project.id, title, st, problems)
