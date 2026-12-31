"""The publication gate: may this book, with exactly this text and these files, go to the shop?

Five questions are kept apart, because a good answer to one says nothing about the others:

* quality         how good the book looks to the checks (the ten scores)
* verification    whether facts, sums, story details, pictures and files were checked, and what is still unchecked
* editing         whether every editing stage was done on the text as it is now, and approved by the owner
* compliance      whether rights and AI use are declared, and title, listing and file rules are met
* readiness       the decision: every requirement met, nothing serious open

The decision holds for one text and one set of files. When a chapter, a picture, the cover or a file changes, it is made
again, and what no longer applies is taken back; what the change did not touch stays.

Everything found becomes an issue with a number (KDP-001) that keeps its number. An issue is closed by the app, when the
same check runs again and no longer finds it, or stays open. The owner can explain why something may stay as it is, where
a check can be wrong about it; nobody can mark a serious problem as fixed by hand.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from kdp_autopilot.db.models import Project, PublicationApproval
from kdp_autopilot.quality.page_check import BOXES
from kdp_autopilot.services import book_factory as bf
from kdp_autopilot.services import craft as cr
from kdp_autopilot.services import editorial as el
from kdp_autopilot.services import manuscripts as ms
from kdp_autopilot.services import production as prod
from kdp_autopilot.services import verification as vf
from kdp_autopilot.services.audit import record_audit
from kdp_autopilot.services.verification import EvidenceError
from kdp_autopilot.verify import facts as fc
from kdp_autopilot.verify import model as md
from kdp_autopilot.verify.model import BLOCKER, NOTE, STEP, WARNING, Problem

OWNER = "owner"
ENGINE = 1  # raise it when a rule of the gate changes; kept with every decision
PREFIX = "Publication check: "  # every line the gate adds to a book's open items starts so
_ISSUES, _RUNS = "gate-issues:", "gate-runs:"
KEEP_RUNS, KEEP_CLOSED = 30, 150
REASON = 15  # letters an explanation needs at least
_TEXT_STEPS = ("step_plan", "step_write", "step_halfway", "step_edit")
WEAK_OVERALL, WEAK_EACH = 65.0, 50.0  # below these a book is not put forward without a word from the owner

OPEN, FIXED, ACCEPTED, PAUSED = "OPEN", "FIXED", "ACCEPTED", "PAUSED"
ISSUE_LABELS = {OPEN: "Open", FIXED: "Fixed, checked again by the app", ACCEPTED: "Kept, with your explanation", PAUSED: "Checked again when the files are made"}


class GateError(ValueError):
    """A step was refused (shown to the owner as is)."""


# --- the list of issues -----------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Issue:
    number: int
    key: str
    problem: Problem
    status: str
    found: str  # when it was first seen
    closed: str = ""  # when it was last closed
    auto: bool = False  # closed because the same check ran again and no longer found it
    reason: str = ""  # the owner's explanation
    reviewed: str = ""  # when the owner last looked at it
    again: int = 0  # how often it came back
    about: str = ""  # the text of its chapter when it was explained

    @property
    def id(self) -> str:
        return f"KDP-{self.number:03d}"

    @property
    def label(self) -> str:
        return ISSUE_LABELS[self.status]


def _load(session: Session, project_id: str) -> tuple[dict[str, Issue], int]:
    data = cr.read_json(session, _ISSUES + project_id)
    out = {}
    for key, row in data.get("issues", {}).items():
        try:
            out[key] = Issue(int(row["number"]), key, Problem(**{**row["problem"], "items": tuple(row["problem"].get("items", ()))}), row["status"], row["found"], row.get("closed", ""),
                             bool(row.get("auto")), row.get("reason", ""), row.get("reviewed", ""), int(row.get("again", 0)), row.get("about", ""))
        except (KeyError, TypeError, ValueError):
            continue
    return out, max([int(data.get("next", 1)), *(i.number + 1 for i in out.values())])


def _store(session: Session, project_id: str, issues: Mapping[str, Issue], following: int) -> None:
    closed = sorted((i for i in issues.values() if i.status == FIXED), key=lambda i: i.closed)
    drop = {i.key for i in closed[:max(0, len(closed) - KEEP_CLOSED)]}
    rows = {}
    for key, i in sorted(issues.items(), key=lambda x: x[1].number):
        if key not in drop:
            row = {name: value for name, value in asdict(i).items() if name not in ("key", "problem") and value not in ("", 0, False)}
            rows[key] = {**row, "problem": {name: value for name, value in asdict(replace(i.problem, items=i.problem.items[:12])).items() if value not in ("", None, ())}}
            rows[key]["problem"].setdefault("why", "")
            rows[key]["problem"].setdefault("fix", "")
    value = json.dumps({"next": following, "issues": rows}, ensure_ascii=False)
    if cr.read_setting(session, _ISSUES + project_id) != value and (rows or cr.read_setting(session, _ISSUES + project_id)):
        cr.write_setting(session, _ISSUES + project_id, value)


def _texts(session: Session, project: Project) -> dict[str, str]:
    """{chapter title: its newest text}; "" stands for the whole book."""
    out = {c.title: rev.content for c in project.manuscript.chapters if (rev := ms.latest_revision(session, c.id)) is not None}
    out[""] = "\n".join(out.values())
    return out


def _about(problem: Problem, texts: Mapping[str, str]) -> str:
    """What an explanation was about. Words quoted in the problem are part of its key; anything else is tied to its chapter."""
    return "" if problem.quote else vf.sha(texts.get(problem.chapter or "", texts.get("", "")))


def _still_explained(issue: Issue, problem: Problem, texts: Mapping[str, str]) -> bool:
    return issue.status == ACCEPTED and bool(problem.keeps) and issue.about in ("", _about(problem, texts))


def accepted_keys(session: Session, project_id: str, problems: Sequence[Problem], contents: Mapping[int, str], project: Project) -> set[str]:
    """The problems that the owner explained, as long as the explanation is about the text as it is now."""
    known, _ = _load(session, project_id)
    if not any(i.status == ACCEPTED for i in known.values()):
        return set()
    texts = {c.title: contents[c.id] for c in project.manuscript.chapters if c.id in contents}
    texts[""] = "\n".join(texts.values())
    return {p.key for p in problems if p.key in known and _still_explained(known[p.key], p, texts)}


def _of_files(problem: Problem) -> bool:
    return problem.check.startswith(("pdf_", "epub_", "docx_", "file_"))


def _track(issues: dict[str, Issue], following: int, problems: Sequence[Problem], texts: Mapping[str, str], *, files_seen: bool) -> tuple[dict[str, Issue], int]:
    """The list after this check: new problems get a number, problems that are gone are closed, those that came back open again."""
    out, now, at = dict(issues), {p.key: p for p in problems}, vf.now()
    for key, p in now.items():
        old = out.get(key)
        if old is None:
            out[key] = Issue(following, key, p, OPEN, at)
            following += 1
        elif old.status == FIXED:
            out[key] = replace(old, problem=p, status=OPEN, closed="", auto=False, reason="", about="", again=old.again + 1)
        elif old.status == ACCEPTED and not _still_explained(old, p, texts):
            out[key] = replace(old, problem=p, status=OPEN, closed="", reason="", about="", again=old.again + 1)
        else:
            out[key] = replace(old, problem=p, status=ACCEPTED if old.status == ACCEPTED else OPEN)
    for key, old in out.items():
        if key in now or old.status == FIXED:
            continue
        if _of_files(old.problem) and not files_seen:  # nobody opened a new file, so nobody knows
            out[key] = replace(old, status=PAUSED if old.status == OPEN else old.status)
        else:
            out[key] = replace(old, status=FIXED, closed=at, auto=True)
    return out, following


# --- the report ---------------------------------------------------------------------------------------------------------------

QUALITY, VERIFICATION, EDITING, COMPLIANCE, READINESS = "QUALITY", "VERIFICATION", "EDITING", "COMPLIANCE", "READINESS"
QUESTIONS = {QUALITY: "Quality", VERIFICATION: "Checked facts and files", EDITING: "Editing and your approval", COMPLIANCE: "Shop rules and rights", READINESS: "Ready to publish"}
_PART = {md.SECTIONS: EDITING, md.EDITING: EDITING, md.STAGES: EDITING, md.READERS: EDITING, md.PICTURES: VERIFICATION, md.ANSWERS: VERIFICATION, md.SUMS: VERIFICATION,
         md.CONSISTENCY: VERIFICATION, md.FACTS: VERIFICATION, md.FILES: VERIFICATION, md.LAYOUT: VERIFICATION, md.PARTS: COMPLIANCE, md.METADATA: COMPLIANCE,
         md.RIGHTS: COMPLIANCE, md.AI_USE: COMPLIANCE, md.ORIGINAL: COMPLIANCE}


@dataclass(frozen=True)
class Question:
    """One of the five questions, with its own answer."""

    key: str
    status: str
    detail: str

    @property
    def label(self) -> str:
        return QUESTIONS[self.key]

    @property
    def status_label(self) -> str:
        return md.STATUS_LABELS[self.status]


@dataclass(frozen=True)
class GateReport:
    made: el.EditorialReport
    status: str
    questions: tuple[Question, ...]
    issues: tuple[Issue, ...]  # every issue on record, by number
    steps: tuple[Problem, ...]  # work that is still to be done (nothing is wrong with it), in its order
    requirements: tuple[tuple[str, str, str], ...]  # (key, status, what holds it or what it rests on)
    version_no: int | None  # of the approved text, when it is the newest
    text_hash: str
    build_id: int | None
    checked_at: str
    runs: tuple[dict, ...] = ()
    engine: int = ENGINE
    approved_on: str = ""  # the day of your approval for publication, while it stands

    @property
    def label(self) -> str:
        return md.STATUS_LABELS[self.status]

    @property
    def ready(self) -> bool:
        return self.status == md.READY

    def _open(self, *severities: str) -> list[Issue]:
        rows = [i for i in self.issues if i.status == OPEN and i.problem.severity in severities]
        return sorted(rows, key=lambda i: (md.SEVERITY_ORDER[i.problem.severity], i.number))

    @property
    def blockers(self) -> list[Issue]:
        """Issues that keep the book from the shop."""
        return self._open(BLOCKER, STEP)

    @property
    def warnings(self) -> list[Issue]:
        return self._open(WARNING)

    @property
    def notes(self) -> list[Issue]:
        return self._open(NOTE)

    @property
    def fixed(self) -> list[Issue]:
        return sorted((i for i in self.issues if i.status == FIXED), key=lambda i: i.closed, reverse=True)

    @property
    def explained(self) -> list[Issue]:
        return [i for i in self.issues if i.status == ACCEPTED]

    @property
    def to_do(self) -> list[Problem]:
        """The open work, in the order that saves doing things twice: the text first, then your approval, the files and the shop."""
        early = [p for p in self.steps if p.check in _TEXT_STEPS]
        return [*early, *(i.problem for i in self.blockers if i.problem.severity == STEP), *(p for p in self.steps if p not in early)]

    @property
    def next_action(self) -> str:
        """The one thing to do now."""
        if self.approved_on:
            said = f"Your approval of {self.approved_on} still stands."
            return said if self.ready else f"{said} Before you upload the book, look at this: {self._first_action}"
        return self._first_action or "Look through every printed page, then approve the book with your password in the Publishing Manager."

    @property
    def _first_action(self) -> str:
        first = next(iter(sorted([i.problem for i in self.blockers if i.problem.severity == BLOCKER], key=lambda p: _of_files(p))), None)
        if first is not None:
            return f"{first.where()}: {first.fix}" if first.chapter else first.fix
        if (todo := self.to_do):
            return todo[0].fix
        return "the things to look at below, if you want them better." if self.approved_on else ""


def _step(check: str, about: str, title: str, fix: str, *, severity: str = STEP, why: str = "") -> Problem:
    return Problem(f"step_{check}", about, severity, title, why, fix, mark=check)


def _steps(session: Session, project: Project, made: el.EditorialReport, build) -> list[Problem]:
    """What is still to be done before anybody can say yes, in the order it is done."""
    from kdp_autopilot.services import listing as lst, originality as og, quality as qc

    out, basis, approved = [], made.evidence.basis, made.approved
    chapters = project.manuscript.chapters
    written = [c for c in chapters if ms.latest_revision(session, c.id) is not None]
    if not chapters:
        return [_step("plan", md.SECTIONS, "The book has no outline yet", "Plan the book.")]
    if len(written) < len(chapters):
        out.append(_step("write", md.SECTIONS, f"{len(chapters) - len(written)} of {len(chapters)} chapters are not written yet", "Write the chapters that are missing."))
    if cr.parts(session, project.id):
        out.append(_step("halfway", md.SECTIONS, "A chapter stopped halfway", "Ask Claude for the rest of it."))
    if written and made.read_share < 0.95 and not made.legacy:
        left = len(chapters) - len(el.chapters_read(session, project))
        out.append(_step("edit", md.STAGES, f"{left} chapter(s) had no editing round since they were written or changed", "Do the editing round for them, or say that you edited them yourself."))
    if approved is None:
        out.append(_step("approve", md.STAGES, "You have not approved the newest text", next(s.detail for s in made.stages if s.number == 7)))
    if not basis.declared:
        for check, about, what in (("rights", md.RIGHTS, "your rights to the content"), ("ai", md.AI_USE, "how AI was used")):
            out.append(_step(check, about, f"You have not declared {what}", "Declare your rights and the use of AI on the Quality Control page. Only you can say it.",
                             severity=BLOCKER if approved is not None else STEP, why="The shop asks for it, and a wrong answer can cost you the account."))
    if approved is None:
        return out
    report = og.latest_report(session, approved.id)
    if report is None:
        out.append(_step("originality", md.ORIGINAL, "The approved text was not compared with your other books and texts", "Run the originality check, then look through its report."))
    elif serious := og.open_findings(report, blocking=True):
        out.append(_step("originality_open", md.ORIGINAL, f"{len(serious)} serious likeness(es) to other texts are open", "Look at them in the Originality Guard.", severity=BLOCKER,
                         why="Text that belongs to somebody else can cost you the account."))
    elif report.reviewed_at is None:
        out.append(_step("originality_look", md.ORIGINAL, "You have not looked through the originality report", "Read it in the Originality Guard and mark it as reviewed."))
    if build is None:
        out.append(_step("files", md.FILES, "The book files are not made from this text yet", "Make the book files."))
        return out
    if basis.files == md.NOT_ASSESSED:
        out.append(_step("check_files", md.FILES, "The files were not opened and checked yet", "Press 'Check again'."))
    listing = lst.listing_for_version(session, approved.id)
    if listing is None:
        out.append(_step("listing", md.METADATA, "The shop listing for this text is not saved yet", "Write it in the KDP Listing Builder and save it."))
    quality = qc.latest_report(session, approved.id)
    if quality is None or qc.stale_reasons(session, quality):
        out.append(_step("quality", md.METADATA, "Quality Control has not run on this text, these files and this listing", "Run the quality checks on the Quality Control page."))
    else:
        skip = {"rights", "ai_disclosure"} if not basis.declared else set()
        for c in qc.blockers(quality):
            if c["key"] in skip or c["category"] == "FORMATTING":
                continue
            failed = c["status"] == "FAIL"
            out.append(_step(f"qc_{c['key']}", md.METADATA if c["category"] == "COMPLIANCE" else md.EDITING, f"{c['name']}: {c['detail']}"[:300], "See the Quality Control page.",
                             severity=BLOCKER if failed else STEP, why="KDP's own rules ask for it." if c["category"] == "COMPLIANCE" else ""))
        if quality.reviewed_at is None:
            out.append(_step("quality_look", md.STAGES, "You have not looked through the quality report", "Read it on the Quality Control page and mark it as reviewed."))
    return out


def _weak(made: el.EditorialReport) -> Problem | None:
    """A score too low to put the book forward (when nothing worse is open)."""
    s = made.score
    low = [c for c in s.categories if c.judged and c.score < WEAK_EACH and c.key != "publishing"]
    if s.critical or (s.overall >= WEAK_OVERALL and not low):
        return None
    what = f"The quality score is {s.overall:.0f}, under {WEAK_OVERALL:.0f}" if s.overall < WEAK_OVERALL else f"'{low[0].label}' scores {low[0].score:.0f}, under {WEAK_EACH:.0f}"
    return Problem("weak_score", md.EDITING, STEP, what, "A book this weak earns bad reviews, and those stay.", s.todos[0].detail if s.todos else "Give the weakest part another editing round.",
                   mark="weak", keeps="why you publish it as it is")


def _questions(made: el.EditorialReport, open_: Sequence[Problem], advice: Sequence[Problem], started: bool, drafting: bool, basis) -> tuple[Question, ...]:
    if not started:
        return tuple(Question(key, md.NOT_ASSESSED, "There is no text yet.") for key in QUESTIONS)
    s = made.score

    def state(key: str, calm: str) -> tuple[str, str]:
        mine = [p for p in open_ if _PART[p.requirement] == key]
        hard = [p for p in mine if p.severity == BLOCKER]
        if hard:
            return md.BLOCKED, hard[0].title + (f", and {len(hard) - 1} more." if len(hard) > 1 else ".")
        if mine:
            doing = drafting or any(p.check in ("step_write", "step_edit", "step_halfway", "step_files", "step_listing") for p in mine)
            return md.IN_PROGRESS if doing else md.AWAITING, mine[0].title + (f", and {len(mine) - 1} more." if len(mine) > 1 else ".")
        if told := [p for p in advice if _PART[p.requirement] == key]:
            return md.NEEDS_ATTENTION, f"{told[0].title}" + (f", and {len(told) - 1} more" if len(told) > 1 else "") + ". This older book may go on all the same."
        if key == EDITING and made.legacy and made.read_share < 0.95:
            return md.NEEDS_ATTENTION, "You approved this text. It is an older book that had no editing round here; that stops nothing."
        return md.PASSED, calm
    quality = md.NEEDS_ATTENTION if s.status in ("WORK", "STOPPED") else md.IN_PROGRESS if drafting else md.PASSED if s.overall >= 80 else md.NEEDS_ATTENTION
    facts = "Nothing that nobody looked at is left." if basis.facts or basis.sums else "The checks found nothing open."
    return (Question(QUALITY, quality, f"{s.overall:.0f} out of 100, {md.CONFIDENCE_LABELS[s.confidence].lower()}."), Question(VERIFICATION, *state(VERIFICATION, facts)),
            Question(EDITING, *state(EDITING, "Every stage was done on this text, and you approved it.")),
            Question(COMPLIANCE, *state(COMPLIANCE, "Declared, listed and within the rules.")))


def _requirements(open_: Sequence[Problem], advice: Sequence[Problem], evidence: vf.Evidence, started: bool) -> tuple[tuple[str, str, str], ...]:
    b, out = evidence.basis, []
    files_there = b.files != md.NOT_ASSESSED
    for key, _ in md.REQUIREMENTS:
        mine = sorted((p for p in open_ if p.requirement == key), key=lambda p: md.SEVERITY_ORDER[p.severity])
        if mine:
            status = md.BLOCKED if mine[0].severity == BLOCKER else md.AWAITING
            out.append((key, status, mine[0].title + (f" (and {len(mine) - 1} more)" if len(mine) > 1 else "")))
        elif told := [p for p in advice if p.requirement == key]:
            out.append((key, md.NEEDS_ATTENTION, told[0].title + (f" (and {len(told) - 1} more)" if len(told) > 1 else "")))
        elif not started or (key in (md.FILES, md.LAYOUT, md.PARTS) and not files_there):
            out.append((key, md.NOT_ASSESSED, "The files are not made yet." if started else "There is no text yet."))
        else:
            rests = {md.FACTS: f"{b.facts_sourced} of {b.facts} statements were looked up with a source." if b.facts else "The app found no statement that needs a source.",
                     md.SUMS: f"{b.sums - b.sums_waiting} answers with figures were worked out." if b.sums else "No answers with figures.",
                     md.PICTURES: "Each one is in the files." if files_there else "Checked in the text; the files are not made yet.",
                     md.ORIGINAL: "Compared with your own texts only."}
            bare = b.facts - b.facts_sourced if key == md.FACTS else 0
            out.append((key, md.NEEDS_ATTENTION, f"{rests[key]} {bare} rest on your word alone.") if bare else (key, md.PASSED, rests.get(key, "")))
    return tuple(out)


def _judge(session: Session, project_id: str, files_root: Path | None, *, record: bool) -> GateReport:
    from kdp_autopilot.services import page_look as pl

    project = bf.get_project(session, project_id)
    made = el.report(session, project_id, files_root)
    texts = _texts(session, project)
    state = ms.current_state(session, project.manuscript)
    build = prod.latest_build(session, made.approved.id) if made.approved is not None else None
    problems = list(made.problems)
    if build is not None:  # the look at the printed pages (empty boxes, leftover notes) keeps its own rules
        kept = pl.stored_report(session, project_id, _interior(build))
        paper = pl._sells_paperback(session, build.manuscript_version_id)  # a Kindle shows the text in its own letters
        problems += [Problem("pdf_page_check", md.LAYOUT, NOTE if f.key == BOXES and not paper else BLOCKER, f"{f.title}: {f.detail}", "The buyer would see it on the page.", "Correct the text, then make the files again.",
                             page=f.pages[0] if f.pages else None, items=f.evidence[:6], mark=f"{f.key} {f.detail}") for f in (kept.findings if kept else ())]
    if (weak := _weak(made)) is not None and texts[""] and not any(p.severity == BLOCKER for p in problems):
        problems.append(weak)
    files_seen = made.evidence.basis.files != md.NOT_ASSESSED
    known, following = _load(session, project_id)
    issues, following = _track(known, following, problems, texts, files_seen=files_seen)
    if record:
        _store(session, project_id, issues, following)
    steps = _steps(session, project, made, build)
    open_issues = [i.problem for i in issues.values() if i.status == OPEN and i.problem.holds]
    advice = [i.problem for i in issues.values() if i.status == OPEN and i.problem.advice]
    started = bool(texts[""])
    drafting = any(p.check in ("step_write", "step_halfway", "step_plan") for p in steps)
    everything = sorted([*open_issues, *steps], key=lambda p: md.SEVERITY_ORDER[p.severity])
    if not started:
        status = md.NOT_ASSESSED
    elif drafting:
        status = md.IN_PROGRESS
    elif any(p.severity == BLOCKER for p in everything):
        status = md.BLOCKED
    elif everything:
        work = {"step_edit", "step_files", "step_listing"}
        status = md.NEEDS_ATTENTION if any(p.check == "weak_score" for p in everything) else md.IN_PROGRESS if any(p.check in work for p in everything) else md.AWAITING
    elif made.score.critical or advice or _weak(made) is not None:
        status = md.NEEDS_ATTENTION  # an older book: nothing stops the approval, and yet it is not what "ready" promises
    else:
        status = md.READY
    detail = {md.READY: "Every requirement is met for this text and these files.", md.NOT_ASSESSED: "There is no text yet."}.get(
        status, "Nothing stops your approval of this older book, but the checks found things that would stop a new one." if not everything else f"{sum(p.severity == BLOCKER for p in everything)} thing(s) must be fixed, {sum(p.severity == STEP for p in everything)} still to do.")
    questions = (*_questions(made, everything, advice, started, drafting, made.evidence.basis), Question(READINESS, status, detail))[-5:]
    out = GateReport(made, status, questions, tuple(sorted(issues.values(), key=lambda i: i.number)), tuple(steps), _requirements(everything, advice, made.evidence, started),
                     made.approved.version_no if made.approved is not None else None, state.content_hash, build.id if build is not None else None, vf.now(),
                     tuple(cr.read_json(session, _RUNS + project_id).get("runs", [])), approved_on=_approved_on(session, project_id, made.approved))
    return replace(out, runs=_remember(session, project_id, out)) if record and started else out


def _approved_on(session: Session, project_id: str, version) -> str:
    """The day the owner approved this very text for publication, if that approval was not taken back."""
    row = session.scalar(select(PublicationApproval).where(PublicationApproval.project_id == project_id, PublicationApproval.invalidated_at.is_(None))
                         .order_by(PublicationApproval.id.desc()).limit(1))
    return row.approved_at.date().isoformat() if row is not None and version is not None and row.manuscript_hash == version.content_hash else ""


def _interior(build) -> str | None:
    from kdp_autopilot.domain.enums import AssetKind
    asset = prod.build_files(build).get(AssetKind.INTERIOR_PDF)
    return asset.sha256 if asset is not None else None


def _remember(session: Session, project_id: str, r: GateReport) -> tuple[dict, ...]:
    """The history of decisions, one row for each time something changed."""
    row = {"engine": ENGINE, "text": r.text_hash[:16], "version": r.version_no, "build": r.build_id, "score": r.made.score.overall, "confidence": r.made.score.confidence,
           "status": r.status, "blockers": len(r.blockers) + len(r.steps), "warnings": len(r.warnings), "fixed": len(r.fixed), "explained": len(r.explained)}
    runs = list(r.runs)
    if not runs or {k: v for k, v in runs[-1].items() if k != "at"} != row:
        runs = [*runs, {"at": r.checked_at, **row}]
        runs = runs[:1] + runs[1:][-(KEEP_RUNS - 1):]  # the first one stays, to show how far the book has come
        cr.write_setting(session, _RUNS + project_id, json.dumps({"runs": runs}))
    return tuple(runs)


def check(session: Session, project_id: str, files_root: Path | None = None, *, again: bool = False) -> GateReport:
    """Check the newest text and its files, and bring the list of issues up to date. ``again`` opens the files once more even
    when a kept result fits them."""
    if again and files_root is not None:
        manuscript = bf.get_project(session, project_id).manuscript
        newest = ms.latest_version(session, manuscript.id) if manuscript is not None else None
        if newest is not None and (build := prod.latest_build(session, newest.id)) is not None:
            vf.check_files(session, files_root, build, again=True)
    return _judge(session, project_id, files_root, record=True)


def look(session: Session, project_id: str, files_root: Path | None = None) -> GateReport:
    """The same decision without writing anything down."""
    return _judge(session, project_id, files_root, record=False)


def reasons(session: Session, project_id: str, *, most: int = 12) -> list[str]:
    """What keeps the book from an approval to publish, one line each. Steps that the approval asks for by itself (the
    approved text, the files, the listing, the reviews, the page check) are left to it."""
    if bf.get_project(session, project_id).manuscript is None:
        return []
    r = look(session, project_id)
    lines = [f"{PREFIX}{i.problem.title}{f' ({i.problem.where()})' if i.problem.chapter or i.problem.page else ''}. {i.id}." for i in r.blockers if i.problem.check != "pdf_page_check"]
    lines += [f"{PREFIX}{p.title}." for p in r.steps if p.check == "step_edit"]
    lines = [md.grammar(x.replace("..", ".")) for x in lines]
    return lines if len(lines) <= most else [*lines[:most], f"{PREFIX}{len(lines) - most} more. See the whole list under 'Is it ready?'."]


# --- what the owner can say -------------------------------------------------------------------------------------------------

def _issue(session: Session, project_id: str, key: str) -> tuple[dict[str, Issue], int, Issue]:
    issues, following = _load(session, project_id)
    if key not in issues:
        raise GateError("That issue is no longer on the list. Check again.")
    return issues, following, issues[key]


def accept(session: Session, project_id: str, key: str, reason: str, *, actor: str = OWNER) -> Issue:
    """Keep something as it is, with an explanation. Only where a check can be wrong about it, never for a broken file, a missing part
    or a declaration."""
    issues, following, issue = _issue(session, project_id, key)
    reason = " ".join((reason or "").split())
    if issue.status != OPEN:
        raise GateError("That issue is not open any more.")
    if not issue.problem.keeps:
        raise GateError("This can only be closed by correcting it. The app checks it again afterwards.")
    if len(reason) < REASON:
        raise GateError(f"Say in a few words {issue.problem.keeps}.")
    project = bf.get_project(session, project_id)
    done = replace(issue, status=ACCEPTED, reason=reason[:600], closed=vf.now(), auto=False, about=_about(issue.problem, _texts(session, project)))
    issues[key] = done
    _store(session, project_id, issues, following)
    record_audit(session, "publication_issue_explained", actor=actor, entity_type="project", entity_id=project_id, details={"issue": done.id, "check": issue.problem.check, "reason": reason[:300]})
    return done


def reopen(session: Session, project_id: str, key: str, *, actor: str = OWNER) -> Issue:
    issues, following, issue = _issue(session, project_id, key)
    if issue.status != ACCEPTED:
        raise GateError("Only an issue that you explained can be opened again.")
    issues[key] = done = replace(issue, status=OPEN, reason="", closed="", about="")
    _store(session, project_id, issues, following)
    record_audit(session, "publication_issue_reopened", actor=actor, entity_type="project", entity_id=project_id, details={"issue": done.id})
    return done


def reviewed(session: Session, project_id: str, key: str, *, actor: str = OWNER) -> Issue:
    """The owner looked at it. That is worth knowing, and closes nothing."""
    issues, following, issue = _issue(session, project_id, key)
    issues[key] = done = replace(issue, reviewed=vf.now())
    _store(session, project_id, issues, following)
    record_audit(session, "publication_issue_reviewed", actor=actor, entity_type="project", entity_id=project_id, details={"issue": done.id})
    return done


def confirm_facts(session: Session, project_id: str, keys: Sequence[str], source: str, *, actor: str = OWNER) -> int:
    """The owner looked these statements up in ``source`` and they are right."""
    if fc.state_of(source) != fc.SOURCED:
        raise GateError("Write down where you looked, for example the name of a book, a website or an organization.")
    project = bf.get_project(session, project_id)
    found = {s.key: s for s in el.report(session, project_id).evidence.statements}
    doubts = {fc.Statement(" ".join(d["find"].split()), None, fc.CLAIM).key: i for i, d in el.open_facts(session, project_id)}
    wanted = [found[key] for key in dict.fromkeys(keys) if key in found]
    if not wanted:
        raise GateError("These statements are no longer in the book.")
    for s in wanted:
        if s.kind == fc.PLAN:
            cr.tick_fact(session, project, s.index, True, source, actor=actor)
        elif s.key in doubts:
            el.close_fact(session, project_id, doubts[s.key], source=source, actor=actor)
    vf.say_facts(session, project_id, [s.key for s in wanted if s.kind != fc.PLAN and s.key not in doubts], source)
    record_audit(session, "statements_looked_up", actor=actor, entity_type="project", entity_id=project_id, details={"statements": len(wanted), "source": source[:200]})
    return len(wanted)


def confirm_answers(session: Session, project_id: str, keys: Sequence[str], *, confirmed: bool, actor: str = OWNER) -> int:
    """The owner worked these answers out by hand."""
    if not confirmed:
        raise GateError("Tick the box to say that you worked these answers out yourself.")
    waiting = {e.key for e in el.report(session, project_id).evidence.sums_by_hand}
    wanted = [key for key in keys if key in waiting]
    vf.say_answers(session, project_id, wanted)
    record_audit(session, "answers_worked_out", actor=actor, entity_type="project", entity_id=project_id, details={"answers": len(wanted)})
    return len(wanted)


# --- what an approval covers -----------------------------------------------------------------------------------------------------

def stamp(session: Session, project_id: str, files_root: Path) -> dict:
    """What an approval to publish writes down about the check behind it: the text, the files that were opened, and what the owner explained."""
    r = look(session, project_id, files_root)
    build = prod.latest_build(session, r.made.approved.id) if r.made.approved is not None else None
    files = {} if build is None else {k: a.sha256 for k, a in ((kind, prod.build_files(build).get(role)) for kind, role in vf._FILES.items()) if a is not None and k in r.made.evidence.files}
    return {"text": r.text_hash, "files": files, "explained": sorted(i.key for i in r.explained)}


# --- the report as a file ---------------------------------------------------------------------------------------------------------

def _issue_lines(i: Issue) -> list[str]:
    p = i.problem
    out = [f"- **{i.id}. {md.SEVERITY_LABELS[p.severity]}: {p.title}**", f"  - Where: {p.where()}"]
    if p.quote:
        out.append("  - Words: “" + " ".join(p.quote.split())[:240] + "”")
    out += [f"  - {name}: {text}" for name, text in (("Why it matters", p.why), ("What to do", p.fix), ("More", p.detail)) if text]
    out += [f"  - {x}" for x in p.items[:12]]
    if len(p.items) > 12:
        out.append(f"  - and {len(p.items) - 12} more")
    out.append(f"  - Status: {i.label.lower()}. Found {i.found[:10]}." + (f" Your explanation: {i.reason}" if i.reason else "") + (f" It came back {i.again} time(s)." if i.again else ""))
    return out


def report_markdown(session: Session, project_id: str, files_root: Path | None = None) -> str:
    """The whole report, in the order a reader needs it."""
    r = look(session, project_id, files_root)
    project = bf.get_project(session, project_id)
    s, e = r.made.score, r.made.evidence
    out = [f"# Publication report: {project.manuscript.title}", "", f"**{r.label}.** Overall score {s.overall:.0f} out of 100 ({md.CONFIDENCE_LABELS[s.confidence].lower()}). Kind of book: {r.made.kind.label}.", "",
           f"Checked {r.checked_at[:16].replace('T', ' ')} UTC. " + (f"Text: approved version {r.version_no}" if r.version_no else "Text: the newest, not approved") + f" ({r.text_hash[:12]})."
           + (f" Files: build {r.build_id}." if r.build_id else " No files from this text yet."), "", f"**Next:** {r.next_action}", "", "## Five questions", "", "| | | |", "|---|---|---|"]
    out += [f"| {q.label} | {q.status_label} | {q.detail.replace('|', '/')} |" for q in r.questions]
    held = [x for i in r.blockers for x in _issue_lines(i)]
    out += ["", f"## What stops it ({len(r.blockers) + len(r.steps)})", "", *held]
    out += [f"- **{md.SEVERITY_LABELS[p.severity]}: {p.title}.** {p.fix}" for p in r.steps]
    if not held and not r.steps:
        out.append("Nothing.")
    out += ["", "## Ten scores", "", "| | Score | How sure | Why not higher |", "|---|---|---|---|"]
    out += [f"| {c.label} | {f'{c.score:.0f}' if c.judged else 'not assessed'} | {c.confidence_label} | {c.note} |" for c in s.categories]
    out += ["", "### What each score rests on", ""]
    for c in s.categories:
        out.append(f"- **{c.label}.** " + " ".join((*c.evidence, *(f"Not known: {x}" for x in c.limits), *(f"To do: {x}" for x in c.outstanding))))
    out += ["", "## Every requirement", "", "| | | |", "|---|---|---|"]
    out += [f"| {md.REQUIREMENT_LABELS[key]} | {md.STATUS_LABELS[status]} | {detail.replace('|', '/')} |" for key, status, detail in r.requirements]
    out += ["", "## The files", ""]
    for kind, name in vf.FILE_NAMES.items():
        if kind not in e.files:
            out.append(f"**{name}:** not checked for this text.")
            continue
        out += [f"**{name}: {'passed' if e.files[kind].ok else 'has a problem'}**", ""] + [f"- {x.status.lower()}: {x.label}. {x.detail}" for x in e.files[kind].lines]
        out += [f"- not covered: {x}" for x in e.files[kind].limits if not (kind == 'epub' and e.epubcheck)] + [""]
    if e.epubcheck:
        out.append(f"EPUBCheck: {e.epubcheck['detail']}")
    out += ["", "## What was verified", ""] + ([f"- {x}" for x in e.notes] or ["Nothing yet."])
    waiting = e.waiting
    out += ["", f"## Statements nobody has looked up ({len(waiting)})", ""] + ([f"- {x.chapter or 'Your plan'}: {x.text}" for x in waiting] or ["None that the app can see."])
    out += ["", f"## Look at ({len(r.warnings)})", ""] + ([x for i in r.warnings for x in _issue_lines(i)] or ["Nothing."])
    if r.notes:
        out += ["", f"## Good to know ({len(r.notes)})", ""] + [f"- {i.id}. {i.problem.title}" + (f" ({i.problem.where()})" if i.problem.chapter or i.problem.page else "") for i in r.notes]
    out += ["", f"## Fixed and checked again ({len(r.fixed)})", ""] + ([f"- {i.id}. {i.problem.title} (fixed {i.closed[:10]})" for i in r.fixed[:40]] or ["Nothing yet."])
    if r.explained:
        out += ["", f"## Kept, with your explanation ({len(r.explained)})", ""] + [f"- {i.id}. {i.problem.title}. Your words: {i.reason}" for i in r.explained]
    if len(r.runs) > 1:
        out += ["", "## How the book came along", "", "| Checked | Score | | Stops it |", "|---|---|---|---|"]
        out += [f"| {x['at'][:16].replace('T', ' ')} | {x['score']:.0f} | {md.STATUS_LABELS.get(x['status'], x['status'])} | {x['blockers']} |" for x in r.runs[-10:]]
    out += ["", "## Editing stages", ""] + [f"{x.number}. {x.name}: {'done' if x.done else 'open'}. {x.detail}" for x in r.made.stages]
    out += ["", "## Every check of the text", "", "| Check | Result | |", "|---|---|---|"] + [f"| {x.label} | {x.status.value.lower()} | {x.detail.replace('|', '/')} |" for x in s.results]
    out += ["", "## What this report can't tell", ""] + [f"- {x}" for x in s.limits]
    return md.grammar("\n".join(out)) + "\n"


__all__ = ["EvidenceError", "GateError", "GateReport", "Issue", "accept", "accepted_keys", "check", "confirm_answers", "confirm_facts", "look", "reasons", "reopen", "report_markdown", "reviewed",
           "stamp"]
