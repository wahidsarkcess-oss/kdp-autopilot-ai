"""The publication gate: may this book, with exactly this text and these files, go to the shop?

Six questions are kept apart, because a good answer to one says nothing about the others:

* quality         whether the text meets the editorial checks (and the ten scores)
* verification    whether facts, sums and answers were checked against something outside the text
* files           whether the PDF, EPUB and Word file are whole and hold the approved text
* compliance      whether rights and AI use are declared, and title and listing follow the shop's rules
* approval        whether the author approved exactly this text and these files
* readiness       the decision that follows from the five

*Technically ready* says that the app finds nothing open. It is not an approval: only the author can give that, with their
password, and only then is a book *publication-ready*. Neither says anything about what KDP will decide.

The decision holds for one text and one set of files. When a chapter, a picture, the cover or a file changes, it is made
again, and what no longer applies is taken back; what the change did not touch stays.

Everything found becomes an issue with a number (KDP-001) that keeps its number. An issue is closed by the app when the
same check runs again and no longer finds it. What only a reader could find is not closed by a check: it waits until the
corrected place was read again. The author can explain why something may stay as it is, where a check can be wrong about
it; that is an exception, never a repair, and it stays in the report. Facts, sums, safety and the shop's rules can't be
waved through: there the author has to show what proves it.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from kdp_autopilot.db.models import AuditLog, Project, PublicationApproval
from kdp_autopilot.factory import additions
from kdp_autopilot.quality.page_check import BOXES
from kdp_autopilot.services import book_factory as bf
from kdp_autopilot.services import claim_records as rec
from kdp_autopilot.services import craft as cr
from kdp_autopilot.services import editorial as el
from kdp_autopilot.services import manuscripts as ms
from kdp_autopilot.services import production as prod
from kdp_autopilot.services import verification as vf
from kdp_autopilot.services.audit import record_audit
from kdp_autopilot.services.verification import EvidenceError
from kdp_autopilot.verify import facts as fc
from kdp_autopilot.verify import model as md
from kdp_autopilot.verify import risk as rk
from kdp_autopilot.verify.model import BLOCKER, NOTE, STEP, WARNING, Problem

OWNER = "owner"
ENGINE = 2  # raise it when a rule of the gate changes; kept with every decision
PREFIX = "Publication check: "  # every line the gate adds to a book's open items starts so
_ISSUES, _RUNS = "gate-issues:", "gate-runs:"
KEEP_RUNS, KEEP_CLOSED = 30, 150
REASON = 15  # letters an explanation needs at least
_TEXT_STEPS = ("step_plan", "step_write", "step_halfway", "step_edit")
WEAK_OVERALL, WEAK_EACH = 65.0, 50.0  # below these a book is not put forward without a word from the owner

# How an issue is stored, and the word the author reads for it (``Issue.state``).
OPEN, FIXED, ACCEPTED, PAUSED, CORRECTED = "OPEN", "FIXED", "ACCEPTED", "PAUSED", "CORRECTED"
IN_PROGRESS, REOPENED, AWAITING, RESOLVED, EXCEPTION = "IN_PROGRESS", "REOPENED", "AWAITING_VERIFICATION", "VERIFIED_RESOLVED", "ACCEPTED_EXCEPTION"
STATE_LABELS = {OPEN: "Open", IN_PROGRESS: "In progress", CORRECTED: "Corrected", AWAITING: "Awaiting verification", RESOLVED: "Verified resolved", EXCEPTION: "Accepted exception", REOPENED: "Reopened"}
STATE_MEANS = {OPEN: "Nobody has dealt with it.", IN_PROGRESS: "You are working on it.", CORRECTED: "You changed the words. Nobody has read the place again yet.",
               AWAITING: "It can only be checked when the files are made again.", RESOLVED: "It was checked again and is gone.", EXCEPTION: "It is still there, and you explained why it stays.",
               REOPENED: "It was closed before, and it is back."}
HOW = {"check": "the same check ran again and no longer found it", "reading": "a new reading of the corrected text did not find it again", "you": "you read the corrected place again", "gone": "the words it was about are gone"}
# Here an explanation alone is not enough: the author must say what proves it.
_PROOF_ABOUT = {md.FACTS, md.SUMS, md.ANSWERS, md.ORIGINAL, md.RIGHTS, md.AI_USE, md.METADATA, md.FILES, md.PARTS}
_PROOF_CHECKS = {"safe_for_children", "safety_first", "credentials", "promises", "made_up_authority", "other_peoples_characters", "puzzles_right"}
PROOF = 10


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
    reviewed: str = ""  # when the owner began to work on it
    again: int = 0  # how often it came back
    about: str = ""  # the text of its chapter when it was explained
    version: str = ""  # the text it was decided about
    confirmed: bool = False  # the owner confirmed the exception
    evidence: str = ""  # what proves it, for what an explanation alone can't settle
    how: str = ""  # how it was closed (``HOW``)
    changed: str = ""  # when the words of a finding of the second reading changed
    serious: bool = False  # it was serious when it was found

    @property
    def id(self) -> str:
        return f"KDP-{self.number:03d}"

    @property
    def state(self) -> str:
        if self.status == OPEN:
            return IN_PROGRESS if self.reviewed else REOPENED if self.again else OPEN
        return {FIXED: RESOLVED, ACCEPTED: EXCEPTION, PAUSED: AWAITING}.get(self.status, self.status)

    @property
    def label(self) -> str:
        return STATE_LABELS[self.state]

    @property
    def needs_proof(self) -> bool:
        return needs_proof(self.problem)


def needs_proof(p: Problem) -> bool:
    """Whether an exception needs something that proves it, and not only a reason."""
    return p.requirement in _PROOF_ABOUT or p.check in _PROOF_CHECKS


def _load(session: Session, project_id: str) -> tuple[dict[str, Issue], int]:
    data = cr.read_json(session, _ISSUES + project_id)
    out = {}
    for key, row in data.get("issues", {}).items():
        try:
            out[key] = Issue(int(row["number"]), key, Problem(**{**row["problem"], "items": tuple(row["problem"].get("items", ()))}), row["status"], row["found"], row.get("closed", ""),
                             bool(row.get("auto")), row.get("reason", ""), row.get("reviewed", ""), int(row.get("again", 0)), row.get("about", ""), str(row.get("version", "")), bool(row.get("confirmed")),
                             row.get("evidence", ""), row.get("how", ""), row.get("changed", ""), bool(row.get("serious")))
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
            rows[key] = {**row, "problem": {name: value for name, value in asdict(replace(i.problem, items=i.problem.items[:12])).items() if value not in ("", None, (), False) or name == "old_books"}}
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
    """What an explanation was about. Where the words belong to the key of the problem, a change of them is a new problem; where it is known by something
    else (a name, for example), the words of both places are kept; anything without words is tied to its chapter."""
    if problem.quote and (problem.other or problem.check.startswith(("timeline_", "date_"))):
        return vf.sha("\n".join((" ".join(problem.quote.split()), " ".join(problem.other.split()))))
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


def _stands(problem: Problem, texts: Mapping[str, str]) -> bool:
    """The words of both places are still in the book."""
    places = [(problem.chapter, problem.quote), (problem.other_chapter, problem.other)]
    return all(additions.locate(texts.get(where or "", texts.get("", "")), words) is not None for where, words in places if words)


def _adopt(issues: dict[str, Issue], now: Mapping[str, Problem]) -> None:
    """An issue whose check names it in another way since a newer version of the app keeps its number."""
    for key, p in now.items():
        if key in issues or not p.quote:
            continue
        old = next((k for k, i in issues.items() if k not in now and i.problem.check == p.check and i.problem.chapter == p.chapter and " ".join(i.problem.quote.split()) == " ".join(p.quote.split())), None)
        if old is not None:
            issues[key] = replace(issues.pop(old), key=key)


def _waits(old: Issue, at: str) -> Issue:
    """What a reader found, after its words were changed: no check can tell whether it is right now."""
    p = old.problem
    title = p.title if p.title.startswith("Corrected") else f"Corrected, and not read again yet: {p.title[:1].lower()}{p.title[1:]}"
    both = f"'{p.chapter}' and '{p.other_chapter}'" if p.other_chapter else f"'{p.chapter}'"
    return replace(old, status=CORRECTED, changed=at, reviewed="", problem=replace(p, severity=STEP, title=title, keeps="",
                                                                                   fix=f"Let a new chat read {both} again (under 'A second, cold reading'), or read the place yourself and say that it is right now."))


def _track(issues: dict[str, Issue], following: int, problems: Sequence[Problem], texts: Mapping[str, str], *, files_seen: bool, read_at: Mapping[str, str] | None = None,
           quiet: set[str] | frozenset[str] = frozenset()) -> tuple[dict[str, Issue], int]:
    """The list after this check: new problems get a number, problems that are gone are closed, those that came back open again.

    ``read_at`` is {chapter title: when its text, as it is now, was read by the second reading}. ``quiet`` holds the keys of problems that are
    still true but not listed this time (a weak score while something worse stops the book): their issues stay as they are, with the owner's
    explanation, instead of being closed as fixed."""
    out, now, at = dict(issues), {p.key: p for p in problems}, vf.now()
    _adopt(out, now)
    for key, p in now.items():
        old = out.get(key)
        if old is None:
            out[key] = Issue(following, key, p, OPEN, at, serious=p.holds)
            following += 1
        elif old.status in (FIXED, CORRECTED):
            out[key] = replace(old, problem=p, status=OPEN, closed="", auto=False, reason="", about="", again=old.again + 1, how="", changed="", reviewed="", evidence="", confirmed=False, serious=old.serious or p.holds)
        elif old.status == ACCEPTED and not _still_explained(old, p, texts):
            out[key] = replace(old, problem=p, status=OPEN, closed="", reason="", about="", again=old.again + 1, reviewed="", evidence="", confirmed=False)
        else:
            out[key] = replace(old, problem=p, status=ACCEPTED if old.status == ACCEPTED else OPEN, serious=old.serious or p.holds)
    for key, old in out.items():
        if key in now or key in quiet or old.status == FIXED:
            continue
        if _of_files(old.problem) and not files_seen:  # nobody opened a new file, so nobody knows
            out[key] = replace(old, status=PAUSED if old.status == OPEN else old.status)
        elif old.problem.check == "second_read" and old.status != ACCEPTED:
            out[key] = _after_reading(old, texts, read_at or {}, at)
        else:
            out[key] = replace(old, status=FIXED, closed=at, auto=True, how="check")
    return out, following


def _after_reading(old: Issue, texts: Mapping[str, str], read_at: Mapping[str, str], at: str) -> Issue:
    """A finding of the second reading that is no longer on its list."""
    p = old.problem
    if old.status == OPEN and _stands(p, texts):
        return old  # a new reading did not name it; the words are still there, and nobody dealt with them
    if not old.serious and not p.holds:
        return replace(old, status=FIXED, closed=at, auto=True, how="gone")
    if old.status != CORRECTED:
        return _waits(old, at)
    places = [x for x in (p.chapter, p.other_chapter) if x and x in texts]
    if places and all(read_at.get(x, "") >= old.changed for x in places):
        return replace(old, status=FIXED, closed=at, auto=True, how="reading")
    return old


def to_read_again(session: Session, project_id: str) -> set[int]:
    """The chapters in which something serious was corrected that only a reader can judge."""
    known, _ = _load(session, project_id)
    wanted = {x for i in known.values() if i.status == CORRECTED for x in (i.problem.chapter, i.problem.other_chapter) if x}
    if not wanted:
        return set()
    return {c.id for c in bf.get_project(session, project_id).manuscript.chapters if c.title in wanted}


# --- the report ---------------------------------------------------------------------------------------------------------------

QUALITY, VERIFICATION, FILES, COMPLIANCE, APPROVAL, READINESS = "QUALITY", "VERIFICATION", "FILES", "COMPLIANCE", "APPROVAL", "READINESS"
QUESTIONS = {QUALITY: "Content quality", VERIFICATION: "Facts and evidence", FILES: "Book files", COMPLIANCE: "Shop rules and rights", APPROVAL: "Your approval", READINESS: "Ready to publish"}
ASKS = {QUALITY: "Does the text meet the editorial checks?", VERIFICATION: "Were the facts, sums and answers checked against something outside the text?", FILES: "Are the PDF, EPUB and Word file whole, and do they hold the approved text?",
        COMPLIANCE: "Are the rights and the use of AI declared, and do title and listing follow the rules?", APPROVAL: "Did you approve exactly this text and these files?", READINESS: "May this exact book go to the shop?"}
_PART = {md.SECTIONS: QUALITY, md.EDITING: QUALITY, md.STAGES: QUALITY, md.READERS: QUALITY, md.CONSISTENCY: QUALITY, md.ANSWERS: VERIFICATION, md.SUMS: VERIFICATION, md.FACTS: VERIFICATION,
         md.PICTURES: FILES, md.FILES: FILES, md.LAYOUT: FILES, md.PARTS: FILES, md.METADATA: COMPLIANCE, md.RIGHTS: COMPLIANCE, md.AI_USE: COMPLIANCE, md.ORIGINAL: COMPLIANCE}
_YOURS = {"step_approve", "step_quality_look", "step_originality_look"}  # steps that are the author's own look and word


def _about_question(p: Problem) -> str:
    return APPROVAL if p.check in _YOURS else _PART[p.requirement]


@dataclass(frozen=True)
class Question:
    """One of the six questions, with its own answer."""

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
class Approval:
    """One thing that was approved or done, for which text, and whether that still holds."""

    what: str
    holds: bool | None  # None: not given yet
    version: str  # the text it was given for
    on: str
    detail: str


@dataclass(frozen=True)
class Touched:
    """What changed since the last text you approved."""

    version_no: int
    changed: tuple[str, ...]
    same: tuple[str, ...]
    facts: tuple[str, ...]  # statements of the changed chapters that need another look
    issues: tuple[str, ...]  # open issues of the changed chapters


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
    approvals: tuple[Approval, ...] = ()
    touched: Touched | None = None
    code: str = ""  # of this report: another text, file, fact or issue gives another code

    @property
    def label(self) -> str:
        return md.STATUS_LABELS[self.status]

    @property
    def ready(self) -> bool:
        """Nothing is open, and the author approved exactly this book."""
        return self.status == md.READY

    @property
    def clear(self) -> bool:
        """The app finds nothing open. Whether the author approved is another question."""
        return self.status in (md.TECHNICALLY_READY, md.AWAITING_APPROVAL, md.READY)

    def _open(self, *severities: str) -> list[Issue]:
        rows = [i for i in self.issues if i.status in (OPEN, CORRECTED) and i.problem.severity in severities]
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
        return self._first_action or ("Approve the book with your password in the Publishing Manager." if self.status == md.AWAITING_APPROVAL else
                                      "Look through every printed page, then approve the book with your password in the Publishing Manager.")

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


def _weak(made: el.EditorialReport, *, under_worse: bool = False) -> Problem | None:
    """A score too low to put the book forward (when nothing worse is open). ``under_worse``: the same, also while critical findings are open,
    which then say more than the score."""
    s = made.score
    low = [c for c in s.categories if c.judged and c.score < WEAK_EACH and c.key != "publishing"]
    if (s.critical and not under_worse) or (s.overall >= WEAK_OVERALL and not low):
        return None
    what = f"The quality score is {s.overall:.0f}, under {WEAK_OVERALL:.0f}" if s.overall < WEAK_OVERALL else f"'{low[0].label}' scores {low[0].score:.0f}, under {WEAK_EACH:.0f}"
    return Problem("weak_score", md.EDITING, STEP, what, "A book this weak earns bad reviews, and those stay.", s.todos[0].detail if s.todos else "Give the weakest part another editing round.",
                   mark="weak", keeps="why you publish it as it is")


def _questions(made: el.EditorialReport, open_: Sequence[Problem], advice: Sequence[Problem], started: bool, drafting: bool, approval: PublicationApproval | None, lost: str) -> tuple[Question, ...]:
    keys = [x for x in QUESTIONS if x != READINESS]
    if not started:
        return tuple(Question(key, md.NOT_ASSESSED, "There is no text yet.") for key in keys)
    s, basis = made.score, made.evidence.basis

    def state(key: str, calm: str) -> tuple[str, str]:
        mine = [p for p in open_ if _about_question(p) == key]
        hard = [p for p in mine if p.severity == BLOCKER]
        if hard:
            return md.BLOCKED, hard[0].title + (f", and {len(hard) - 1} more." if len(hard) > 1 else ".")
        if mine:
            doing = drafting or any(p.check in ("step_write", "step_edit", "step_halfway", "step_files", "step_listing") for p in mine)
            return md.IN_PROGRESS if doing else md.AWAITING, mine[0].title + (f", and {len(mine) - 1} more." if len(mine) > 1 else ".")
        if told := [p for p in advice if _about_question(p) == key]:
            return md.NEEDS_ATTENTION, f"{told[0].title}" + (f", and {len(told) - 1} more" if len(told) > 1 else "") + ". This older book may go on all the same."
        return md.PASSED, calm
    low = s.status == "WORK" or s.overall < 80
    status, detail = state(QUALITY, "")
    if status == md.PASSED:
        status = md.IN_PROGRESS if drafting else md.NEEDS_ATTENTION if low else md.PASSED
    quality = Question(QUALITY, status, f"{s.overall:.0f} out of 100, {md.CONFIDENCE_LABELS[s.confidence].lower()}." + (f" {detail}" if detail else ""))
    told = made.evidence.tally
    facts = "The checks found nothing to look up." if not (told.total or basis.sums) else " ".join(x for x in (
        f"{told.human} of {told.total} statement(s) confirmed by a person, {told.supported} supported by an opened source that only Claude has read." if told.total else "",
        f"{told.said} rest on your word." if told.said else "", "The sums are worked out." if basis.sums else "") if x)
    if basis.files == md.NOT_ASSESSED and not any(_about_question(p) == FILES for p in open_):
        files = (md.NOT_ASSESSED, "The files are not made from this text yet.")
    else:
        files = state(FILES, "The PDF, EPUB and Word file were opened and hold the approved text.")
    return (quality, Question(VERIFICATION, *state(VERIFICATION, facts)), Question(FILES, *files), Question(COMPLIANCE, *state(COMPLIANCE, "Declared, listed and within the rules that the app knows.")),
            Question(APPROVAL, *_approval_state(made, open_, drafting, approval, lost)))


def _approval_state(made: el.EditorialReport, open_: Sequence[Problem], drafting: bool, approval: PublicationApproval | None, lost: str) -> tuple[str, str]:
    """Only what the author did counts here. That nothing is open never makes this question "yes"."""
    if approval is not None:
        return md.AUTHOR_APPROVED, f"You approved this exact text and these files on {approval.approved_at.date().isoformat()}."
    if drafting:
        return md.NOT_ASSESSED, "It comes last, when the book is finished."
    mine = [p.title for p in open_ if _about_question(p) == APPROVAL]
    if made.approved is None:
        return md.AWAITING_APPROVAL, " ".join(x for x in (lost, mine[0] + "." if mine else "You have not approved the newest text.") if x)
    return md.AWAITING_APPROVAL, " ".join(x for x in (lost, f"You approved the text (version {made.approved.version_no}). The approval of the finished book, with your password, is still to come.") if x)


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
            rests = {md.FACTS: f"Of {b.facts} statement(s), {b.facts_human} confirmed by a person who read the source and {b.facts_supported} supported by an opened source, as Claude reads it." if b.facts else
                     "The app found no statement that needs a source.",
                     md.SUMS: f"{b.sums - b.sums_waiting} answers with figures were worked out." if b.sums else "No answers with figures.",
                     md.PICTURES: "Each one is in the files." if files_there else "Checked in the text; the files are not made yet.",
                     md.ORIGINAL: "Compared with your own texts only."}
            bare = b.facts_said if key == md.FACTS else 0
            out.append((key, md.NEEDS_ATTENTION, f"{rests[key]} {bare} rest on your word alone.") if bare else (key, md.PASSED, rests.get(key, "")))
    return tuple(out)


def _judge(session: Session, project_id: str, files_root: Path | None, *, record: bool) -> GateReport:
    from kdp_autopilot.services import page_look as pl

    project = bf.get_project(session, project_id)
    made = el.report(session, project_id, files_root)
    if record and rec.sync(session, project, made.evidence.records):  # every statement gets its number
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
    weak = _weak(made) if texts[""] else None
    quiet: set[str] = set()
    if weak is not None and not any(p.severity == BLOCKER for p in problems):
        problems.append(weak)
    elif texts[""] and (hidden := weak or _weak(made, under_worse=True)) is not None:
        quiet.add(hidden.key)  # not shown while something worse stops the book, and yet still true: it keeps its state and the owner's words
    files_seen = made.evidence.basis.files != md.NOT_ASSESSED
    known, following = _load(session, project_id)
    contents = {c.id: rev.content for c in project.manuscript.chapters if (rev := ms.latest_revision(session, c.id)) is not None}
    read_at = {c.title: at for c in project.manuscript.chapters if (at := vf.read_at(session, project_id, contents).get(c.id))}
    before = dict(known)
    issues, following = _track(known, following, problems, texts, files_seen=files_seen, read_at=read_at, quiet=quiet)
    if record:
        _store(session, project_id, issues, following)
        _note_changes(session, project_id, before, issues)
    steps = _steps(session, project, made, build)
    open_issues = [i.problem for i in issues.values() if i.status in (OPEN, CORRECTED) and i.problem.holds]
    advice = [i.problem for i in issues.values() if i.status == OPEN and i.problem.advice]
    started = bool(texts[""])
    drafting = any(p.check in ("step_write", "step_halfway", "step_plan") for p in steps)
    everything = sorted([*open_issues, *steps], key=lambda p: md.SEVERITY_ORDER[p.severity])
    approval, lost = _approval_of(session, project_id, made.approved, build)
    # A weak score the owner explained (and confirmed) no longer holds the book back; one that is not explained does.
    explained_weak = weak is not None and (kept := issues.get(weak.key)) is not None and kept.status == ACCEPTED
    weak_left = weak is not None and not explained_weak
    if not started:
        status = md.NOT_ASSESSED
    elif drafting:
        status = md.IN_PROGRESS
    elif any(p.severity == BLOCKER for p in everything):
        status = md.BLOCKED
    elif approval is not None and (everything or made.score.critical or advice or weak_left):
        status = md.AUTHOR_APPROVED  # the approval stands; a newer rule asks for something that it did not ask for then
    elif everything:
        work = {"step_edit", "step_files", "step_listing"}
        status = md.NEEDS_ATTENTION if any(p.check == "weak_score" for p in everything) else md.IN_PROGRESS if any(p.check in work for p in everything) else md.AWAITING
    elif made.score.critical or advice or weak_left:
        status = md.NEEDS_ATTENTION  # an older book: nothing stops the approval, and yet it is not what "ready" promises
    elif approval is not None:
        status = md.READY
    else:  # a good result of every check is no approval
        status = md.AWAITING_APPROVAL if made.evidence.basis.pages_looked else md.TECHNICALLY_READY
    detail = {md.READY: "Every requirement is met, and you approved this text and these files. KDP makes its own review.", md.NOT_ASSESSED: "There is no text yet.",
              md.TECHNICALLY_READY: "The app finds nothing open. You have not looked through the printed pages and have not approved the book yet.",
              md.AWAITING_APPROVAL: "The app finds nothing open, and you looked through the pages. Only your approval is missing."}.get(
        status, "Nothing stops your approval of this older book, but the checks found things that would stop a new one." if not everything else f"{sum(p.severity == BLOCKER for p in everything)} thing(s) must be fixed, {sum(p.severity == STEP for p in everything)} still to do.")
    questions = (*_questions(made, everything, advice, started, drafting, approval, lost), Question(READINESS, status, detail))
    out = GateReport(made, status, questions, tuple(sorted(issues.values(), key=lambda i: i.number)), tuple(steps), _requirements(everything, advice, made.evidence, started),
                     made.approved.version_no if made.approved is not None else None, state.content_hash, build.id if build is not None else None, vf.now(),
                     tuple(cr.read_json(session, _RUNS + project_id).get("runs", [])), approved_on=approval.approved_at.date().isoformat() if approval is not None else "",
                     approvals=_approvals(session, project, made, build), touched=_touched(session, project, made, issues), code=_code(made, state.content_hash, build, issues, approval))
    return replace(out, runs=_remember(session, project_id, out)) if record and started else out


def _note_changes(session: Session, project_id: str, before: Mapping[str, Issue], after: Mapping[str, Issue]) -> None:
    """The app's own steps in the history: what it found, closed or opened again in this check."""
    numbers = {i.number: i for i in before.values()}
    fresh = [i.id for i in after.values() if i.number not in numbers]
    if fresh:
        record_audit(session, "publication_issues_found", entity_type="project", entity_id=project_id, details={"issues": fresh[:80], "count": len(fresh)})
    for i in after.values():
        old = numbers.get(i.number)
        if old is not None and old.status != i.status and i.status in (FIXED, CORRECTED, OPEN):
            what = {FIXED: "verified_resolved", CORRECTED: "corrected", OPEN: "reopened_by_check"}[i.status]
            record_audit(session, f"publication_issue_{what}", entity_type="project", entity_id=project_id, details={"issue": i.id, "check": i.problem.check, "was": old.status, **({"how": HOW.get(i.how, "")} if i.how else {})})


def _approval_of(session: Session, project_id: str, version, build) -> tuple[PublicationApproval | None, str]:
    """(the approval for publication that stands for exactly this text, these files, this listing and this declaration, or why an earlier one doesn't)."""
    from kdp_autopilot.services import listing as lst, quality as qc

    a = session.scalar(select(PublicationApproval).where(PublicationApproval.project_id == project_id).order_by(PublicationApproval.id.desc()).limit(1))
    if a is None:
        return None, ""
    day = a.approved_at.date().isoformat()
    if a.invalidated_at is not None:
        return None, f"Your approval of {day} no longer counts: {a.invalidation_reason}"
    if version is None or a.manuscript_hash != version.content_hash:
        return None, f"Your approval of {day} was for another text."
    listing, declared = lst.listing_for_version(session, version.id), qc.latest_declaration(session, project_id)
    for now, then, what in ((build.id if build is not None else None, a.production_build_id, "other files"), (listing.id if listing is not None else None, a.listing_version_id, "another listing"),
                            (declared.id if declared is not None else None, a.declaration_id, "another declaration of rights and AI use")):
        if now != then:
            return None, f"Your approval of {day} was for {what}."
    return a, ""


def _approvals(session: Session, project: Project, made: el.EditorialReport, build) -> tuple[Approval, ...]:
    """Everything that was approved or done for a text, and whether it holds for the newest one. What a change did not touch keeps its word."""
    chapters, out = project.manuscript.chapters, []
    craft = cr.stored(session, project.id)
    if craft is not None and craft.approved_outline:
        holds = cr.outline_approved(session, project)
        out.append(Approval("The outline", holds, "", craft.approved_at[:10], "" if holds else "The outline changed since."))
    version, same, changed = el.approved_chapters(session, project)
    if version is not None:
        day = version.locked_at.date().isoformat()
        out.append(Approval("The text, by you", not changed and made.approved is not None, f"version {version.version_no}", day,
                            "Every chapter is as you approved it." if not changed else f"{len(same)} of {len(chapters)} chapters are as you approved them. Changed since: {', '.join(changed)}."))
    elif chapters:
        out.append(Approval("The text, by you", None, "", "", "Not given yet."))
    read = el.chapters_read(session, project)
    if read:
        left = [c.title for c in chapters if c.id not in read]
        by = "you" if set(read.values()) == {el.OWNER_READ} else "Claude" if set(read.values()) == {el.CLAUDE} else "you and Claude"
        out.append(Approval(f"The edit, by {by}", not left, "", "", "It holds for every chapter." if not left else f"To do again: {', '.join(left)}."))
    texts = {c.id: rev.content for c in chapters if (rev := ms.latest_revision(session, c.id)) is not None}
    cold, _ = vf.reading(session, project.id, texts)
    if cold:
        left = [c.title for c in chapters if c.id not in cold]
        again = [c.title for c in chapters if c.id in to_read_again(session, project.id)]
        out.append(Approval("The second reading", not left and not again, "", "", "It holds for every chapter." if not left and not again else f"To read again: {', '.join(dict.fromkeys([*left, *again]))}."))
    for a in session.scalars(select(PublicationApproval).where(PublicationApproval.project_id == project.id).order_by(PublicationApproval.id.desc()).limit(3)):
        items = json.loads(a.approved_items_json)
        files = ", ".join(f"{name.lower().replace('_', ' ')} {sha[:10]}" for name, sha in sorted(items.get("build", {}).get("files", {}).items()))
        number = items.get("manuscript", {}).get("number", "?")
        out.append(Approval("The book for publication, by you with your password", a.invalidated_at is None, f"version {number}, files made in build {a.production_build_id}", a.approved_at.date().isoformat(),
                            f"Files: {files}." if a.invalidated_at is None else f"Taken back on {a.invalidated_at.date().isoformat()}: {a.invalidation_reason}"))
    return tuple(out)


def _touched(session: Session, project: Project, made: el.EditorialReport, issues: Mapping[str, Issue]) -> Touched | None:
    """What the changes since the last approved text concern: these chapters, their statements and their issues, and nothing else."""
    version, same, changed = el.approved_chapters(session, project)
    if version is None or not changed:
        return None
    facts = tuple(f"{r.statement.id} ({fc.STATE_LABELS[r.state].lower()}): {r.statement.text[:160]}" for r in made.evidence.records if r.statement.chapter in changed and not r.statement.settled)
    mine = tuple(f"{i.id}: {i.problem.title}" for i in issues.values() if i.status in (OPEN, CORRECTED) and (i.problem.chapter in changed or i.problem.other_chapter in changed))
    return Touched(version.version_no, tuple(changed), tuple(same), facts, mine)


def _code(made: el.EditorialReport, text: str, build, issues: Mapping[str, Issue], approval) -> str:
    """Ten letters for exactly this state of the book. A saved report with other letters is about an older one."""
    parts = [text, str(build.id if build is not None else 0), str(approval.id if approval is not None else 0), str(ENGINE), f"{made.score.overall:.1f}", *sorted(f"{r.key}{r.state}" for r in made.evidence.records),
             *sorted(f"{i.number}{i.status}" for i in issues.values())]
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()[:10].upper()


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


def accept(session: Session, project_id: str, key: str, reason: str, *, confirmed: bool = False, evidence: str = "", actor: str = OWNER) -> Issue:
    """Keep something as it is, with an explanation: an exception, which stays in the report. Only where a check can be wrong about it, never for a broken
    file, a missing part, a statement without a source or a declaration. Where safety, facts or the shop's rules are concerned, a reason is not enough:
    ``evidence`` must say what proves it."""
    issues, following, issue = _issue(session, project_id, key)
    reason, evidence = " ".join((reason or "").split()), " ".join((evidence or "").split())
    if issue.status != OPEN:
        raise GateError("That issue is not open any more.")
    if not issue.problem.keeps:
        raise GateError("This can only be closed by correcting it. The app checks it again afterwards.")
    if len(reason) < REASON:
        raise GateError(f"Say in a few words {issue.problem.keeps}.")
    if issue.problem.holds:
        if not confirmed:
            raise GateError("Tick the box to confirm that you read this issue and take it on yourself.")
        if issue.needs_proof and (len(evidence) < PROOF or not fc.names_a_source(evidence)):
            raise GateError("Here an explanation alone is not enough. Write down what proves it: a source, a document you have, or the calculation.")
    project = bf.get_project(session, project_id)
    state, newest = ms.current_state(session, project.manuscript), ms.latest_version(session, project.manuscript.id)
    version = f"version {newest.version_no}" if newest is not None and newest.content_hash == state.content_hash else f"text {state.content_hash[:12]}"
    done = replace(issue, status=ACCEPTED, reason=reason[:600], evidence=evidence[:600], confirmed=confirmed, closed=vf.now(), auto=False, version=version, about=_about(issue.problem, _texts(session, project)))
    issues[key] = done
    _store(session, project_id, issues, following)
    record_audit(session, "publication_issue_explained", actor=actor, entity_type="project", entity_id=project_id,
                 details={"issue": done.id, "check": issue.problem.check, "severity": issue.problem.severity, "title": issue.problem.title[:200], "reason": reason[:300], "evidence": evidence[:300] or None, "confirmed": confirmed, "text": version,
                          "text_hash": state.content_hash[:16]})
    return done


def confirm_corrected(session: Session, project_id: str, key: str, *, confirmed: bool, note: str = "", actor: str = OWNER) -> Issue:
    """The author read the corrected place, and the place it disagreed with, and says that they agree now."""
    issues, following, issue = _issue(session, project_id, key)
    if issue.status != CORRECTED:
        raise GateError("Only an issue whose words were corrected can be confirmed.")
    if not confirmed:
        raise GateError("Tick the box to say that you read the corrected place again yourself.")
    issues[key] = done = replace(issue, status=FIXED, closed=vf.now(), auto=False, how="you", reason=" ".join((note or "").split())[:600])
    _store(session, project_id, issues, following)
    record_audit(session, "publication_issue_confirmed_corrected", actor=actor, entity_type="project", entity_id=project_id, details={"issue": done.id, "note": done.reason or None})
    return done


def passage(session: Session, project_id: str, issue: Issue, *, other: bool = False) -> tuple[int, str] | None:
    """(chapter id, the exact words as they stand in the text) of the place an issue is about, or of the other place."""
    p = issue.problem
    where, words = (p.other_chapter, p.other) if other else (p.chapter, p.quote)
    chapter = next((c for c in bf.get_project(session, project_id).manuscript.chapters if c.title == where), None)
    rev = ms.latest_revision(session, chapter.id) if chapter is not None and words else None
    spot = additions.locate(rev.content, words) if rev is not None else None
    return (chapter.id, rev.content[spot[0]:spot[1]]) if spot else None


def correct(session: Session, project_id: str, key: str, text: str, *, other: bool = False, confirmed: bool, acknowledge_locked: bool = False, note: str = "", files_root: Path | None = None, actor: str = OWNER) -> Issue:
    """Put the author's corrected words in the place an issue is about, as a new version, and check the book again. The old words stay in the history.
    Returns the issue as the new check sees it."""
    issue = _issue(session, project_id, key)[2]
    if issue.status not in (OPEN, CORRECTED):
        raise GateError("That issue is not open any more.")
    if not confirmed:
        raise GateError("Tick the box to say that these words may go into your book.")
    spot = passage(session, project_id, issue, other=other)
    if spot is None:
        raise GateError("The app can't find these words just once in the chapter. Change them in the Manuscript Editor.")
    project = bf.get_project(session, project_id)
    if ms.is_locked(session, project.manuscript.id) and not acknowledge_locked:
        raise GateError("The text is approved. Tick the box to change it; you read and approve the new text afterwards.")
    if " ".join((text or "").split()) == " ".join(spot[1].split()):
        raise GateError("Write the corrected words. They are the same as before.")
    try:
        version = rec.change_text(session, project, spot[0], spot[1], (text or "").strip(), kind="OTHER", finding=issue.key, summary=f"{issue.id}: {issue.problem.title}", note=note)
    except rec.RecordError as exc:
        raise GateError(str(exc)) from None
    record_audit(session, "publication_issue_corrected_by_author", actor=actor, entity_type="project", entity_id=project_id,
                 details={"issue": issue.id, "was": spot[1][:400], "now": (text or "").strip()[:400], "suggested": issue.problem.better[:400] or None, "version": version.version_no})
    after = check(session, project_id, files_root)
    return next((i for i in after.issues if i.number == issue.number), issue)


def reopen(session: Session, project_id: str, key: str, *, actor: str = OWNER) -> Issue:
    issues, following, issue = _issue(session, project_id, key)
    if issue.status != ACCEPTED:
        raise GateError("Only an issue that you explained can be opened again.")
    issues[key] = done = replace(issue, status=OPEN, reason="", closed="", about="", evidence="", confirmed=False, again=issue.again + 1, reviewed="")
    _store(session, project_id, issues, following)
    record_audit(session, "publication_issue_reopened", actor=actor, entity_type="project", entity_id=project_id, details={"issue": done.id})
    return done


def reviewed(session: Session, project_id: str, key: str, *, actor: str = OWNER) -> Issue:
    """The owner works on it. That is worth knowing, and closes nothing."""
    issues, following, issue = _issue(session, project_id, key)
    issues[key] = done = replace(issue, reviewed=vf.now())
    _store(session, project_id, issues, following)
    record_audit(session, "publication_issue_reviewed", actor=actor, entity_type="project", entity_id=project_id, details={"issue": done.id})
    return done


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
    against = sorted(x.key for x in r.made.evidence.records if x.state == fc.CONTRADICTED)
    return {"engine": ENGINE, "text": r.text_hash, "files": files, "explained": sorted(i.key for i in r.explained), "against": against}


def fits(then: dict, now: dict) -> dict:
    """The stamp of now, as far as an approval from an older version of the app can be compared with it: that one wrote down fewer things, or
    under another ENGINE, and a new rule cancels no approval. So only what the approval wrote down is compared, and never the engine number."""
    if "engine" in then:
        return {**{k: now.get(k) for k in then if k != "engine"}, "engine": then["engine"]}
    return {**{k: now.get(k) for k in then if k in ("text", "files")}, **{k: v for k, v in then.items() if k not in ("text", "files")}}


# --- the report as a file ---------------------------------------------------------------------------------------------------------

def _issue_lines(i: Issue) -> list[str]:
    p = i.problem
    out = [f"- **{i.id}. {md.SEVERITY_LABELS[p.severity]}: {p.title}**", f"  - Where: {p.where()}"]
    if p.quote:
        out.append("  - Words: “" + " ".join(p.quote.split())[:240] + "”")
    if p.other:
        out.append(f"  - Other place, {p.other_chapter}: “" + " ".join(p.other.split())[:240] + "”")
    out += [f"  - {name}: {text}" for name, text in (("Why it matters", p.why), ("What to do", p.fix), ("Suggested words", p.better), ("More", p.detail)) if text]
    if p.on_purpose:
        out.append("  - It may be meant this way. Nothing is changed by itself.")
    out += [f"  - {x}" for x in p.items[:12]]
    if len(p.items) > 12:
        out.append(f"  - and {len(p.items) - 12} more")
    out.append(f"  - Status: {i.label.lower()}. Found {i.found[:10]}." + (f" It came back {i.again} time(s)." if i.again else ""))
    return out


def _exception_lines(i: Issue) -> list[str]:
    return [f"- **{i.id}. {md.SEVERITY_LABELS[i.problem.severity]}: {i.problem.title}** ({i.problem.where()})", f"  - Your explanation: {i.reason}", *([f"  - What proves it: {i.evidence}"] if i.evidence else []),
            f"  - You {'confirmed' if i.confirmed else 'explained'} it on {i.closed[:16].replace('T', ' ')} UTC" + (f", for {i.version}." if i.version else ", before version 0.39."), "  - It was not corrected. It is still in the book."]


def _fact_lines(r: rec.Record) -> list[str]:
    s = r.statement
    out = [f"- **{s.id}. {fc.STATE_LABELS[s.state]}.** {s.text}", f"  - Where: {s.chapter or 'your plan'}. Risk: {rk.RISK_SHORT[s.risk]}. {s.why}"]
    if r.best_source is not None:
        x = r.best_source
        out.append(f"  - Source: {x.label}" + (f", {x.section}" if x.section else "") + (f", published {x.published}" if x.published else "") + (f", opened {x.accessed}" if x.accessed else ", not opened") + (f". {x.link}" if x.link else "."))
    d = r.deciding
    if d is not None and d.kind in ("READ", "COMPARED"):
        out.append(f"  - Read by {d.reviewer}" + (f" on {d.at[:10]}" if d.at else "") + (f", against version {d.version_no}" if d.version_no else "") + (f": “{d.excerpt[:240]}”" if d.excerpt else "") + (f" {d.explanation}" if d.explanation else ""))
    if r.replaces:
        out.append(f"  - It took the place of: “{r.replaces[:240]}”")
    return out


_AUDIT = {"publication_issues_found": "The app found new issues", "publication_issue_verified_resolved": "Checked again and gone", "publication_issue_corrected": "The words were changed, not read again yet", "publication_issue_reopened_by_check": "Opened again by the app",
          "publication_issue_explained": "You kept an issue, with an explanation", "publication_issue_reopened": "You opened an issue again", "publication_issue_reviewed": "You began to work on an issue", "publication_issue_confirmed_corrected": "You read a corrected place again",
          "publication_issue_corrected_by_author": "You corrected a place in the text", "statement_suggested": "A source was suggested", "statement_opened": "The app opened a source", "statement_not_opened": "A source could not be opened", "statement_pasted": "You copied in what a source says",
          "statement_compared": "Claude compared a statement with a source", "statement_read": "A person read a source", "statement_proposed": "A correction was proposed", "statement_rejected": "A correction was rejected", "statement_corrected": "A statement was corrected",
          "statement_no_fact": "A statement was set aside as no fact", "statement_reset": "A statement was opened again", "statement_risk": "The risk of a statement was raised", "statement_added": "You added a statement", "cold_reading_added": "A second reading was added",
          "answers_worked_out": "You worked out answers by hand", "publication_approved": "You approved the book for publication", "publication_status_changed": "The status of the book changed", "chapters_marked_edited": "You marked chapters as edited",
          "editing_round_applied": "An editing round went into the text"}


def history(session: Session, project_id: str, most: int = 60) -> list[tuple[str, str, str, str]]:
    """(when, who, what, more) of the newest steps taken for this book, newest first. Only steps the audit log really holds."""
    rows = session.scalars(select(AuditLog).where(AuditLog.entity_type == "project", AuditLog.entity_id == project_id, AuditLog.action.in_(list(_AUDIT))).order_by(AuditLog.id.desc()).limit(most))
    out = []
    for row in rows:
        try:
            d = json.loads(row.details or "{}")
        except ValueError:
            d = {}
        parts = [str(d.get("issue") or d.get("statement") or ""), {"SUPPORTS": "it agrees", "CONTRADICTS": "it says something else", "INSUFFICIENT": "it does not settle it"}.get(str(d.get("verdict")), ""), str(d.get("reason") or d.get("how") or "")[:160],
                 str(d.get("source") or "")[:120], f"{d['count']} issues" if "count" in d else "", f"version {d['version']}" if isinstance(d.get("version"), int) else str(d.get("text") or "") if row.action == "publication_issue_explained" else ""]
        out.append((rec._iso(row.occurred_at)[:16].replace("T", " "), {"owner": "You", "claude": "Claude", "system": "The app"}.get(row.actor, row.actor), _AUDIT[row.action], ", ".join(x for x in parts if x)))
    return out


def report_markdown(session: Session, project_id: str, files_root: Path | None = None) -> str:
    """The whole report, in the order a reader needs it."""
    from kdp_autopilot.services import listing as lst

    r = look(session, project_id, files_root)
    project = bf.get_project(session, project_id)
    s, e, told = r.made.score, r.made.evidence, r.made.evidence.tally
    cell = lambda x: str(x).replace("|", "/")  # noqa: E731
    sold = lst.listing_for_version(session, r.made.approved.id) if r.made.approved is not None else None
    categories = ", ".join(lst.listing_data(sold).categories) if sold is not None else ""
    editorial = [i for i in r.issues if i.status in (OPEN, CORRECTED, PAUSED) and i.problem.requirement != md.FACTS]
    blocking = [i for i in r.blockers if i.problem.severity == BLOCKER]
    out = [f"# Publication report: {project.manuscript.title}", "", f"**{r.label}.** {r.questions[-1].detail}", "", f"**Next:** {r.next_action}", "",
           f"Report {r.code}, checked {r.checked_at[:16].replace('T', ' ')} UTC. It is about the text and the files of that moment. After any change the card in the app shows another code, and this report is out of date.", "",
           "| | |", "|---|---|", f"| Title | {cell(project.manuscript.title)} |", f"| Kind of book | {cell(r.made.kind.label)} |", f"| Shop categories | {cell(categories or 'not chosen yet')} |",
           f"| Text | {f'approved version {r.version_no}' if r.version_no else 'the newest text, not approved'} ({r.text_hash[:12]}) |", f"| Files | {f'build {r.build_id}' if r.build_id else 'not made from this text yet'} |",
           f"| Overall score | {s.overall:.0f} out of 100, {md.CONFIDENCE_LABELS[s.confidence].lower()} |", f"| Your approval | {cell(md.STATUS_LABELS[next(q.status for q in r.questions if q.key == APPROVAL)])} |",
           f"| Statements to check | {told.total} |", f"| Confirmed by a person | {told.human} |", f"| Supported by an opened source, read by Claude only | {told.supported} |", f"| Contradicted by a source | {told.contradicted} |",
           f"| On your word, without a source | {told.said} |", f"| Not settled yet | {told.unresolved} |", f"| Serious problems | {len(blocking) + sum(p.severity == BLOCKER for p in r.steps)} |", f"| Open issues, without facts | {len(editorial)} |", f"| Verified resolved | {len(r.fixed)} |",
           f"| Accepted exceptions | {len(r.explained)} |", "", "## Six separate questions", "", "| | | |", "|---|---|---|"]
    out += [f"| {q.label} | {q.status_label} | {cell(q.detail)} |" for q in r.questions]
    out += ["", "A good answer to one says nothing about the others. \"Technically ready\" is not your approval, and your approval is not KDP's: Amazon makes its own review of every book."]
    held = [x for i in r.blockers for x in _issue_lines(i)]
    out += ["", f"## What stops it ({len(r.blockers) + len(r.steps)})", "", *held]
    out += [f"- **{md.SEVERITY_LABELS[p.severity]}: {p.title}.** {p.fix}" for p in r.steps]
    if not held and not r.steps:
        out.append("Nothing.")
    if r.explained:
        out += ["", f"## Accepted exceptions ({len(r.explained)})", "", "These are not repaired. You decided that they stay.", ""] + [x for i in r.explained for x in _exception_lines(i)]
    out += ["", "## Ten scores", "", "| | Score | How sure | Why not higher |", "|---|---|---|---|"]
    out += [f"| {c.label} | {f'{c.score:.0f}' if c.judged else 'not assessed'} | {c.confidence_label} | {cell(c.note)} |" for c in s.categories]
    out += ["", "A score never outweighs something that stops the book.", "", "### What each score rests on", ""]
    for c in s.categories:
        out.append(f"- **{c.label}.** " + " ".join(x for x in (c.checked_by, *c.evidence, *(f"Not known: {x}" for x in c.limits), *(f"To do: {x}" for x in c.outstanding)) if x))
    out += ["", f"## Facts and their sources ({told.total})", ""]
    if not e.records:
        out.append("The app found no statement to look up. It can miss one.")
    else:
        out += ["A suggested source proves nothing. \"Source accessed\" says that a page was opened, not that it agrees. \"Supported by source\" is Claude's reading. Only \"Human verified\" says that a person read the source.", ""]
        rank = {state: n for n, state in enumerate((fc.CONTRADICTED, fc.RECHECK, fc.CORRECTED, fc.NOT_CHECKED, fc.SUGGESTED, fc.ACCESSED, fc.INSUFFICIENT, fc.SAID, fc.SUPPORTED, fc.HUMAN, fc.NO_FACT))}
        out += [x for row in sorted(e.records, key=lambda x: (rank[x.state], rk.RISK_ORDER[x.statement.risk], x.statement.number)) for x in _fact_lines(row)]
    out += ["", "## What was approved, and for which text", "", "| | Holds | For | On | |", "|---|---|---|---|---|"]
    out += [f"| {cell(a.what)} | {'yes' if a.holds else 'not yet' if a.holds is None else 'no'} | {cell(a.version)} | {a.on} | {cell(a.detail)} |" for a in r.approvals]
    if r.touched is not None:
        t = r.touched
        out += ["", f"### Changed since you approved version {t.version_no}", "", f"- Chapters: {', '.join(t.changed)}", f"- Not touched, and still as you approved them: {', '.join(t.same) or 'none'}", *(f"- Look again at {x}" for x in (*t.facts, *t.issues))]
    out += ["", "## Every requirement", "", "| | | |", "|---|---|---|"]
    out += [f"| {md.REQUIREMENT_LABELS[key]} | {md.STATUS_LABELS[status]} | {cell(detail)} |" for key, status, detail in r.requirements]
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
    out += ["", f"## Look at ({len(r.warnings)})", ""] + ([x for i in r.warnings for x in _issue_lines(i)] or ["Nothing."])
    if r.notes:
        out += ["", f"## Good to know ({len(r.notes)})", ""] + [f"- {i.id}. {i.problem.title}" + (f" ({i.problem.where()})" if i.problem.chapter or i.problem.page else "") for i in r.notes]
    out += ["", f"## Verified resolved ({len(r.fixed)})", ""] + ([f"- {i.id}. {i.problem.title} (closed {i.closed[:10]}: {HOW.get(i.how, HOW['check'])})" for i in r.fixed[:40]] or ["Nothing yet."])
    if len(r.runs) > 1:
        out += ["", "## How the book came along", "", "| Checked | Score | | Stops it |", "|---|---|---|---|"]
        out += [f"| {x['at'][:16].replace('T', ' ')} | {x['score']:.0f} | {md.STATUS_LABELS.get(x['status'], x['status'])} | {x['blockers']} |" for x in r.runs[-10:]]
    if rows := history(session, project_id):
        out += ["", "## History", "", "| When (UTC) | Who | What | |", "|---|---|---|---|"] + [f"| {at} | {who} | {what} | {cell(more)} |" for at, who, what, more in rows]
    out += ["", "## Editing stages", ""] + [f"{x.number}. {x.name}: {'done' if x.done else 'open'}. {x.detail}" for x in r.made.stages]
    out += ["", "## Every check of the text", "", "| Check | Result | |", "|---|---|---|"] + [f"| {x.label} | {x.status.value.lower()} | {cell(x.detail)} |" for x in s.results]
    out += ["", "## What this report can't tell", ""] + [f"- {x}" for x in (*s.limits, "Nobody at Amazon has seen this book. This report does not say that KDP will accept it.")]
    return md.grammar("\n".join(out)) + "\n"


def report_pdf(session: Session, project_id: str, files_root: Path | None = None) -> bytes:
    """The same report as a PDF."""
    from kdp_autopilot.production.report_pdf import render_report_pdf

    return render_report_pdf(report_markdown(session, project_id, files_root), title=f"Publication report: {bf.get_project(session, project_id).manuscript.title}")


__all__ = ["EvidenceError", "GateError", "GateReport", "Issue", "accept", "accepted_keys", "check", "confirm_answers", "confirm_corrected", "correct", "fits", "history", "look", "passage", "reasons", "reopen",
           "report_markdown", "report_pdf", "reviewed", "stamp", "to_read_again"]
