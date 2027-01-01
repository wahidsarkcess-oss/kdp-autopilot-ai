"""The editing of a written book: eight stages, one editing round for each part of the text, and the readiness report.

The stages and what closes each one:

1. Planning                 the outline passes its checks and the owner approved it
2. Research                 every fact the plan asked to check is ticked
3. Drafting                 every chapter is written, and none stops halfway
4. Developmental editing    an editor has been through every chapter, and no structure problem is left
5. Copyediting              language, spelling and repetition checks have no failure
6. Fact-checking            no made-up authority, wrong sum, contradiction or statement nobody looked up is left
7. Final proofreading       the owner has read and approved the newest text
8. Publication validation   the files hold exactly that text and pass, and rights and AI use are declared

One copy and paste covers stages 4 to 7 for as many chapters as fit in an answer. Nothing goes into the text without the
owner's tick, every change is a new saved version of its chapter, and an approved text never changes by itself. A stage is
closed for a text, not for good: when a chapter changes, the stages that spoke about it open again, and the others stay.

Whether the book may be published is decided in ``services.gate``.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from kdp_autopilot.ai.base import GenerationRequest
from kdp_autopilot.bookcraft import checks as ck
from kdp_autopilot.bookcraft import edits as ed
from kdp_autopilot.bookcraft import kinds as k
from kdp_autopilot.bookcraft import prompts as pr
from kdp_autopilot.bookcraft import score as sc
from kdp_autopilot.bookcraft.checks.base import CRITICAL, MAJOR, BookText, Finding, Result, Status
from kdp_autopilot.bookcraft.tidy import tidy
from kdp_autopilot.db.models import ChapterRevision, ManuscriptVersion, Project
from kdp_autopilot.domain.enums import CheckStatus, RevisionSource
from kdp_autopilot.factory import additions, prompts
from kdp_autopilot.quality.text import ChapterText
from kdp_autopilot.services import book_factory as bf
from kdp_autopilot.services import book_pictures as bp
from kdp_autopilot.services import claims as claims_svc
from kdp_autopilot.services import craft as cr
from kdp_autopilot.services import manuscripts as ms
from kdp_autopilot.services import page_look as pl
from kdp_autopilot.services import production as prod
from kdp_autopilot.services import verification as vf
from kdp_autopilot.services.audit import record_audit
from kdp_autopilot.verify import facts as fc
from kdp_autopilot.verify import findings as fnd
from kdp_autopilot.verify import manuscript as mv
from kdp_autopilot.verify.model import BLOCKED, BLOCKER, CONSISTENCY, FACTS, PASSED, SUMS, WARNING, Problem

OWNER = "owner"
_EDIT = "craft-edit:"
CLAUDE, OWNER_READ = "claude", "owner"
EDITED = "Edited: "  # how the note of every revision made here starts


class EditorialError(ValueError):
    """A step was refused (shown to the owner as is)."""


# --- the text as the checks see it --------------------------------------------------------------------------------------

def _revisions(session: Session, project: Project, version: ManuscriptVersion | None):
    """(chapter, revision or None) for every chapter: the newest text, or the text of one saved version."""
    if version is None:
        return [(c, ms.latest_revision(session, c.id)) for c in project.manuscript.chapters]
    by_id = {c.id: c for c in project.manuscript.chapters}
    return [(by_id.get(entry["chapter_id"]), rev) for entry, rev in ms.version_chapters(session, version) if entry["chapter_id"] in by_id]


def book_text(session: Session, project_id: str, version: ManuscriptVersion | None = None) -> BookText:
    from kdp_autopilot.services import writing

    project = bf.get_project(session, project_id)
    m = project.manuscript
    craft = cr.craft_for(session, project)
    rows = _revisions(session, project, version)
    pictures = bp.pictures(session, project_id)
    written = [(c, r) for c, r in rows if r is not None]
    return BookText(
        title=(version.title if version else m.title) or project.working_title or "", subtitle=version.subtitle if version else m.subtitle,
        kind=craft.spec, craft=craft, chapters=tuple(ChapterText(c.position, c.title, r.content, c.target_words) for c, r in written),
        chapter_ids=tuple(c.id for c, _ in written), missing=tuple(c.title for c, r in rows if r is None),
        points={c.title: ms.chapter_points(c) for c, _ in written}, target_reader=m.target_reader or "", age_range=m.age_range,
        outcomes=tuple(json.loads(m.learning_outcomes_json or "[]")), sources=tuple(writing.author_sources(session)),
        pictures={c.title: (p.width, p.height, p.sha) for c, _ in written if (p := pictures.get(c.id))},
        clinical=claims_svc.is_clinical(session, project_id))


# --- what an editor has seen ---------------------------------------------------------------------------------------------

@dataclass
class EditLog:
    read: dict[str, dict] = field(default_factory=dict)  # chapter id -> {"rev": number, "by": who}
    ratings: list[dict] = field(default_factory=list)
    facts: list[dict] = field(default_factory=list)
    rewrites: list[dict] = field(default_factory=list)


def _log(session: Session, project_id: str) -> EditLog:
    data = cr.read_json(session, _EDIT + project_id)
    return EditLog(**{name: data.get(name) or default for name, default in (("read", {}), ("ratings", []), ("facts", []), ("rewrites", []))})


def _save_log(session: Session, project_id: str, log: EditLog) -> None:
    cr.write_setting(session, _EDIT + project_id, json.dumps(log.__dict__, ensure_ascii=False))


def chapters_read(session: Session, project: Project, log: EditLog | None = None) -> dict[int, str]:
    """{chapter id: who edited it}. An edit holds for the text it was about: a chapter written again by an AI afterwards, or
    changed in more than a few sentences by hand, counts as unread. The edits of the other chapters stay."""
    log = log or _log(session, project.id)
    out = {}
    for c in project.manuscript.chapters:
        entry = log.read.get(str(c.id))
        if not entry:
            continue
        at = int(entry.get("rev", 0))
        if session.scalar(select(ChapterRevision.id).where(ChapterRevision.chapter_id == c.id, ChapterRevision.revision_no > at,
                                                           ChapterRevision.generation_id.is_not(None)).limit(1)) is not None:
            continue
        fresh, share = _since(session, c.id, at)
        if (fresh > 150 and share > 0.12) or (fresh > 40 and share > 0.3):
            continue
        out[c.id] = entry.get("by", CLAUDE)
    return out


def _since(session: Session, chapter_id: int, revision_no: int) -> tuple[int, float]:
    """(new words, their share of the chapter) since this revision. Changes made by an editing step here don't count."""
    rows = session.execute(select(ChapterRevision.revision_no, ChapterRevision.note, ChapterRevision.content).where(
        ChapterRevision.chapter_id == chapter_id, ChapterRevision.revision_no >= revision_no).order_by(ChapterRevision.revision_no)).all()
    words, share = 0, 0.0
    for before, after in zip(rows, rows[1:], strict=False):
        if (after.note or "").startswith(EDITED + "tidied"):
            continue
        n, _ = mv.changed_share(before.content, after.content)
        words += n
        share = words / max(1, len(after.content.split()))
    return words, share


def changed_since_edit(session: Session, project: Project, log: EditLog | None = None) -> dict[int, int]:
    """{chapter id: words changed after its edit}, for the chapters whose edit still holds."""
    log = log or _log(session, project.id)
    return {cid: n for cid in chapters_read(session, project, log) if (n := _since(session, cid, int(log.read[str(cid)].get("rev", 0)))[0])}


def mark_edited(session: Session, project_id: str, chapter_ids: Sequence[int], *, confirmed: bool, actor: str = OWNER) -> int:
    """The owner edited these chapters themself (or had an editor do it)."""
    if not confirmed:
        raise EditorialError("Tick the box to say that you have edited these chapters.")
    project = bf.get_project(session, project_id)
    log, done = _log(session, project_id), 0
    for c in project.manuscript.chapters:
        rev = ms.latest_revision(session, c.id)
        if c.id in chapter_ids and rev is not None:
            log.read[str(c.id)] = {"rev": rev.revision_no, "by": OWNER_READ}
            done += 1
    _save_log(session, project_id, log)
    record_audit(session, "chapters_marked_edited", actor=actor, entity_type="project", entity_id=project_id, details={"chapters": done})
    return done


# --- one editing round ----------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Round:
    chapter_ids: tuple[int, ...]
    titles: tuple[str, ...]
    left_after: int  # chapters still waiting after this round
    request: GenerationRequest
    fingerprint: str  # of the texts that were sent


def _texts(session: Session, project: Project) -> dict[int, tuple[int, str, str]]:
    """{chapter id: (position, title, newest text)} for the written chapters."""
    out = {}
    for c in project.manuscript.chapters:
        if (rev := ms.latest_revision(session, c.id)) is not None:
            out[c.id] = (c.position, c.title, rev.content)
    return out


def next_round_ids(session: Session, project: Project) -> tuple[list[int], int]:
    """The next chapters for an editor, as many as fit in one round, and how many wait in all."""
    read, texts = chapters_read(session, project), _texts(session, project)
    waiting = [cid for cid in texts if cid not in read]
    chosen, words = [], 0
    for cid in waiting:
        n = len(texts[cid][2].split())
        if chosen and words + n > ed.WORDS_PER_ROUND:
            break
        chosen.append(cid)
        words += n
    return chosen, len(waiting)


def _print(texts: Sequence[str]) -> str:
    return hashlib.sha256("\x00".join(texts).encode()).hexdigest()[:16]


def round_request(session: Session, project_id: str, chapter_ids: Sequence[int] | None = None, *, results: Sequence[Result] = ()) -> Round | None:
    """The prompt for the next editing round, or None when every chapter has had one."""
    from kdp_autopilot.services import writing

    project = bf.get_project(session, project_id)
    waiting, total = next_round_ids(session, project)
    chosen = list(chapter_ids) if chapter_ids is not None else waiting
    texts = _texts(session, project)
    chosen = [cid for cid in chosen if cid in texts]
    if not chosen:
        return None
    craft = cr.craft_for(session, project)
    kind = craft.spec
    titles = {texts[cid][1] for cid in chosen}
    found = [f"{f.message}" + (f" ({f.chapter})" if f.chapter else "") + (f': "{f.quote[:140]}"' if f.quote else "")
             for r in results if r.status in (Status.FAIL, Status.WARN) for f in r.findings if f.chapter is None or f.chapter in titles]
    first = min(texts[cid][0] for cid in chosen)
    earlier = cr.story_so_far(session, project, first)
    ctx = bf.build_context(session, project)
    book = prompts._book_section(ctx) + "\n" + writing.sources_block(session)
    prompt = ed.editor_prompt(kind, book=book, bible=pr.bible(craft), found=found, chapters=[texts[cid] for cid in chosen], earlier=earlier)
    left = total - len([c for c in chosen if c in waiting])
    return Round(tuple(chosen), tuple(texts[c][1] for c in chosen), max(0, left),
                 GenerationRequest("EDITING", prompts.SYSTEM_RULES, prompt, max_output_tokens=16_000), _print([texts[c][2] for c in chosen]))


@dataclass
class Draft:
    """An editor's answer, read and checked, before anything is changed."""

    chapter_ids: tuple[int, ...]
    planned: list[ed.Planned]
    ratings: list[ed.Rating]
    facts: list[ed.FactNote]
    rewrites: list[ed.Rewrite]
    problems: list[str]
    titles: dict[int, str]  # chapter number -> title

    @property
    def usable(self) -> list[ed.Planned]:
        return [p for p in self.planned if p.ok]


def read_round(session: Session, project_id: str, chapter_ids: Sequence[int], answer: str) -> Draft:
    if not (answer or "").strip():
        raise EditorialError("Paste Claude's answer first; the box is empty.")
    project = bf.get_project(session, project_id)
    texts = {cid: t for cid, t in _texts(session, project).items() if cid in chapter_ids}
    read = ed.read_answer(answer)
    if read.empty:
        raise EditorialError("No edits could be found in the answer. It must have lines such as '=== RATINGS ===' and '=== FIX 1 | chapter 1 | "
                             "language ==='. Copy Claude's whole answer.")
    by_number = {pos: content for pos, _, content in texts.values()}
    planned = ed.plan_fixes(by_number, read.fixes)
    everything = "\n\n".join(by_number.values())
    ratings = ed.proven_ratings(read.ratings, everything)
    facts = [f for f in read.facts if f.chapter in by_number and additions.locate(by_number[f.chapter], f.find)]
    if not ratings and not any(p.ok for p in planned) and not facts:
        raise EditorialError("Nothing in this answer quotes these chapters, so it can't be an edit of them. Copy the prompt again and paste the answer "
                             "to it.")
    problems = list(read.problems)
    if len(ratings) < len(read.ratings):
        problems.append(f"{len(read.ratings) - len(ratings)} rating(s) were left out because the words they quote are not in the book.")
    return Draft(tuple(chapter_ids), planned, ratings, facts, [r for r in read.rewrites if r.chapter in by_number], problems,
                 {pos: title for pos, title, _ in texts.values()})


@dataclass
class Applied:
    changed: int = 0
    chapters: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    facts: int = 0
    rewrites: int = 0


def _revise(session: Session, chapter_id: int, old: str, new: str, note: str, *, source: RevisionSource, acknowledge_locked: bool, actor: str) -> bool:
    if new.strip() == old.strip():
        return False
    try:
        ms.add_revision(session, chapter_id, new, source=source, note=EDITED + note, acknowledge_locked=acknowledge_locked, actor=actor)
    except ms.LockedManuscriptError:
        raise EditorialError("The text is already approved. Tick the box to change it; you approve the new text afterwards.") from None
    except ms.ManuscriptError as exc:
        raise EditorialError(str(exc)) from None
    return True


def apply_round(session: Session, project_id: str, draft: Draft, keep: Sequence[bool], *, tool: str = "Claude", acknowledge_locked: bool = False,
                actor: str = OWNER) -> Applied:
    """Put the ticked fixes in, keep the ratings, open facts and parts to write again, and count the chapters as edited."""
    project = bf.get_project(session, project_id)
    texts = _texts(session, project)
    out = Applied()
    chosen = [p.fix for p, yes in zip(draft.planned, keep, strict=True) if yes and p.ok]
    source = RevisionSource.MANUAL_CLAUDE if tool == "Claude" else RevisionSource.OLLAMA
    log = _log(session, project_id)
    numbers = {}
    for cid in draft.chapter_ids:
        if cid not in texts:
            continue
        position, title, content = texts[cid]
        numbers[position] = cid
        mine = [f for f in chosen if f.chapter == position]
        # The text may have changed since the answer was read: every fix is looked up again.
        good = [p.fix for p in ed.plan_fixes({position: content}, mine) if p.ok]
        out.skipped += [f"{title}: '{f.find[:60]}' was not found any more." for f in mine if f not in good]
        if good and _revise(session, cid, content, ed.apply_fixes(content, good), f"{len(good)} fix(es) by {tool}", source=source,
                            acknowledge_locked=acknowledge_locked, actor=actor):
            out.changed += len(good)
            out.chapters.append(title)
        rev = ms.latest_revision(session, cid)
        log.read[str(cid)] = {"rev": rev.revision_no, "by": CLAUDE}
    ids = {str(numbers[n]) for n in numbers}
    log.ratings = [r for r in log.ratings if not set(r.get("chapters", [])) & ids]
    log.ratings += [{"area": r.area, "score": r.score, "quote": r.quote[:300], "chapters": sorted(ids)} for r in draft.ratings]
    log.facts = [f for f in log.facts if str(f.get("chapter")) not in ids]
    log.facts += [{"chapter": numbers[f.chapter], "find": f.find[:400], "check": f.check, "done": False} for f in draft.facts if f.chapter in numbers]
    log.rewrites = [r for r in log.rewrites if str(r.get("chapter")) not in ids]
    log.rewrites += [{"chapter": numbers[r.chapter], "heading": r.heading, "why": r.why, "done": False} for r in draft.rewrites if r.chapter in numbers]
    out.facts, out.rewrites = len(draft.facts), len(draft.rewrites)
    _save_log(session, project_id, log)
    vf.keep_edits(session, project_id, [mv.Edit(numbers[p.fix.chapter], p.fix.kind, p.fix.find, p.fix.replace, p.fix.why, bool(yes))
                                        for p, yes in zip(draft.planned, keep, strict=True) if p.ok and p.fix.chapter in numbers], [numbers[n] for n in numbers])
    record_audit(session, "editing_round_applied", actor=actor, entity_type="project", entity_id=project_id,
                 details={"chapters": len(draft.chapter_ids), "fixes": out.changed, "facts": out.facts, "rewrites": out.rewrites, "tool": tool})
    return out


def open_facts(session: Session, project_id: str) -> list[tuple[int, dict]]:
    """(index, entry) of the statements an editor asked the owner to look up, while they still stand in the text."""
    project = bf.get_project(session, project_id)
    texts = _texts(session, project)
    return [(i, f) for i, f in enumerate(_log(session, project_id).facts)
            if not f.get("done") and f.get("chapter") in texts and additions.locate(texts[f["chapter"]][2], f.get("find", "")) is not None]


def close_fact(session: Session, project_id: str, index: int, *, source: str = "", actor: str = OWNER) -> None:
    """The owner looked the statement up. ``source`` says where; without one it rests on the owner's word."""
    log = _log(session, project_id)
    if not 0 <= index < len(log.facts):
        raise EditorialError("That fact is no longer listed.")
    log.facts[index].update(done=True, source=" ".join(source.split())[:400])
    _save_log(session, project_id, log)
    record_audit(session, "editor_fact_checked", actor=actor, entity_type="project", entity_id=project_id, details={"fact": index})


def mirror_fact(session: Session, project_id: str, text: str, done: bool, source: str = "") -> None:
    """Keep the editor's list in step with the record of the same statement (``services.claim_records``)."""
    log, words = _log(session, project_id), " ".join(text.split())
    mine = [f for f in log.facts if " ".join(str(f.get("find", "")).split()) == words and bool(f.get("done")) != done]
    for f in mine:
        f.update(done=done, source=" ".join(source.split())[:400] if done else "")
    if mine:
        _save_log(session, project_id, log)


def open_rewrites(session: Session, project_id: str) -> list[tuple[int, dict]]:
    return [(i, r) for i, r in enumerate(_log(session, project_id).rewrites) if not r.get("done")]


def close_rewrite(session: Session, project_id: str, index: int, *, reason: str = "") -> None:
    """Keep a part that the editor wanted written again. ``reason`` is kept with it."""
    log = _log(session, project_id)
    if 0 <= index < len(log.rewrites):
        log.rewrites[index].update(done=True, reason=" ".join(reason.split())[:400])
        _save_log(session, project_id, log)


# --- tidying without an AI, and writing one part again ----------------------------------------------------------------------

def tidy_preview(session: Session, project_id: str) -> dict[str, int]:
    project = bf.get_project(session, project_id)
    story = cr.kind_of(session, project).fiction
    total: dict[str, int] = {}
    for _, _, content in _texts(session, project).values():
        for what, n in tidy(content, fiction=story)[1].items():
            total[what] = total.get(what, 0) + n
    return total


def tidy_book(session: Session, project_id: str, *, acknowledge_locked: bool = False, actor: str = OWNER) -> tuple[int, dict[str, int]]:
    """(chapters changed, {what was changed: how often})."""
    project = bf.get_project(session, project_id)
    story = cr.kind_of(session, project).fiction
    done, total = 0, {}
    log = _log(session, project_id)
    for cid, (_, _, content) in _texts(session, project).items():
        new, what = tidy(content, fiction=story)
        if what and _revise(session, cid, content, new, "tidied by the app", source=RevisionSource.OWNER_EDIT, acknowledge_locked=acknowledge_locked,
                            actor=actor):
            done += 1
            for name, n in what.items():
                total[name] = total.get(name, 0) + n
    _save_log(session, project_id, log)
    return done, total


def section_request(session: Session, project_id: str, chapter_id: int, index: int, *, reasons: Sequence[str] = (), wish: str = "") -> GenerationRequest:
    project = bf.get_project(session, project_id)
    texts = _texts(session, project)
    if chapter_id not in texts:
        raise EditorialError("That chapter has no text yet.")
    _, title, content = texts[chapter_id]
    parts = ed.sections(content)
    if not 0 <= index < len(parts):
        raise EditorialError("That part is no longer in the chapter.")
    part = parts[index]
    craft = cr.craft_for(session, project)
    prompt = "\n\n".join(x for x in (
        prompts._book_section(bf.build_context(session, project)), pr.bible(craft), pr.writing(craft.spec),
        pr.section_request(craft.spec, title, part.heading, content[part.start:part.end].strip(), content[:part.start].strip(),
                           content[part.end:].strip(), list(reasons), wish)) if x)
    return GenerationRequest("SECTION", prompts.SYSTEM_RULES, prompt, max_output_tokens=max(1500, part.words * 3))


def apply_section(session: Session, project_id: str, chapter_id: int, index: int, answer: str, *, before: str, tool: str = "Claude",
                  acknowledge_locked: bool = False, actor: str = OWNER) -> int:
    """Put a newly written part in its place; the rest of the chapter stays letter for letter. Returns the change in words.

    ``before`` is the part as it stood when the prompt was made: if the chapter changed since, nothing is replaced."""
    from kdp_autopilot.factory.guards import check_text

    project = bf.get_project(session, project_id)
    texts = _texts(session, project)
    if not (answer or "").strip():
        raise EditorialError("Paste Claude's answer first; the box is empty.")
    if chapter_id not in texts:
        raise EditorialError("That chapter has no text yet.")
    _, title, content = texts[chapter_id]
    parts = ed.sections(content)
    if not 0 <= index < len(parts) or content[parts[index].start:parts[index].end].strip() != before.strip():
        raise EditorialError("This chapter changed after the prompt was made. Copy the new prompt and ask again.")
    problems = [f.message for f in check_text(answer) if f.blocking]
    if problems:
        raise EditorialError(f"The new part was refused because it {problems[0]}.")
    new = ed.replace_section(content, parts[index], answer)
    old_words, new_words = parts[index].words, len(answer.split())
    if new_words < max(8, old_words * 0.3):
        raise EditorialError(f"The new part has only {new_words} words; the old one has {old_words}. Copy Claude's whole answer.")
    source = RevisionSource.MANUAL_CLAUDE if tool == "Claude" else RevisionSource.OLLAMA
    if not _revise(session, chapter_id, content, new, f"one part written again by {tool}", source=source, acknowledge_locked=acknowledge_locked, actor=actor):
        raise EditorialError("The new part is the same as the old one.")
    log = _log(session, project_id)
    for r in log.rewrites:
        if r.get("chapter") == chapter_id and (not r.get("heading") or r["heading"].lower() == parts[index].heading.lower()):
            r["done"] = True
    _save_log(session, project_id, log)
    return len(new.split()) - len(content.split())


# --- the report -------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Stage:
    number: int
    name: str
    done: bool
    detail: str  # what closed it, or what is still open
    criteria: str


CRITERIA = (
    ("Planning", "The outline passes its checks and you approved it."),
    ("Research", "Every fact the plan rests on is ticked as checked."),
    ("Drafting", "Every chapter is written and none stops halfway."),
    ("Developmental editing", "Every chapter had its editing round and no structure problem is left."),
    ("Copyediting", "The language, spelling and repetition checks show no failure."),
    ("Fact-checking", "No made-up authority, wrong sum, contradiction or open fact is left."),
    ("Final proofreading", "You have read and approved the newest text."),
    ("Publication validation", "The book files are made from that text and pass their checks, and rights and AI use are declared."))
_COPY = {"grammar", "spelling", "worn_phrases", "empty_sentences", "repeated_passages", "repeated_ideas", "placeholders"}


@dataclass(frozen=True)
class EditorialReport:
    score: sc.Report
    stages: tuple[Stage, ...]
    kind: k.WrittenKind
    read_share: float
    legacy: bool  # made before v0.37: the checks of the text advise, only what every book needs stops it
    evidence: vf.Evidence
    problems: tuple[Problem, ...]  # everything found in the text and the files, before the owner's explanations
    approved: ManuscriptVersion | None = None  # the approved version, when it is the newest text

    @property
    def next_stage(self) -> Stage | None:
        return next((s for s in self.stages if not s.done), None)


def _file_results(session: Session, project: Project, approved: ManuscriptVersion | None) -> list[Result]:
    """The measurements of the finished files, as results of the report."""
    if approved is None:
        return []
    build = prod.latest_build(session, approved.id)
    if build is None:
        return []
    out = []
    for c in prod.build_checks(build):
        status = {CheckStatus.PASS.value: Status.PASS, CheckStatus.WARNING.value: Status.WARN, CheckStatus.FAIL.value: Status.FAIL}.get(c["status"], Status.SKIP)
        score = {Status.PASS: 100.0, Status.WARN: 72.0, Status.FAIL: 20.0}.get(status, 0.0)
        out.append(Result(f"file_{c['key']}", f"Files: {c['name'].lower()}", k.PUBLISHING, CRITICAL if status == Status.FAIL else MAJOR, status, score,
                          c["detail"], () if status == Status.PASS else (Finding(c["detail"], fix="Make the files again."),)))
    ok = not any(r.status == Status.FAIL for r in out)
    if cr.stored(session, project.id) is not None:
        out.append(_design_result(session, project, build, ok))
    return out


def _design_result(session: Session, project: Project, build, ok: bool) -> Result:
    """Whether the pages were made with a design that suits this kind of book."""
    from kdp_autopilot.production import layouts

    kind = cr.kind_of(session, project)
    used = layouts.get(prod.PrintOptions.model_validate_json(build.settings_json).layout)
    fits = used.key == kind.layout or {used.key, kind.layout} <= {"novel", "stories"}
    detail = f"'{used.label}' design, {build.trim_key.replace('x', ' x ')} in, {build.page_count} pages."
    if ok and fits:
        return Result("page_design", "The page design suits the book", k.VISUAL, MAJOR, Status.PASS, 95.0, detail)
    fix = "Make the files again and look at every page." if not ok else f"Choose the '{layouts.get(kind.layout).label}' design in step 5."
    return Result("page_design", "The page design suits the book", k.VISUAL, MAJOR, Status.FAIL if not ok else Status.WARN, 20.0 if not ok else 70.0, detail,
                  (Finding(detail, fix=fix),))


def _extra_results(session: Session, project: Project, log: EditLog, approved: ManuscriptVersion | None) -> list[Result]:
    out = []
    facts = open_facts(session, project.id)
    if log.facts:
        out.append(Result("editor_facts", "The editor's questions are answered", k.ACCURACY, MAJOR, Status.FAIL if facts else Status.PASS,
                          100.0 if not facts else max(20.0, 70.0 - 8 * len(facts)),
                          f"{len(facts)} statement(s) the editor doubts are still open." if facts else "Every doubted statement was checked or changed.",
                          tuple(Finding(f["check"] or "Check this.", next((c.title for c in project.manuscript.chapters if c.id == f["chapter"]), None),
                                        f["find"], "Look it up, then tick it or change the sentence.") for _, f in facts)))
    rewrites = [r for _, r in open_rewrites(session, project.id)]
    if log.rewrites:
        out.append(Result("editor_rewrites", "Weak parts are written again", k.CONTENT, MAJOR, Status.FAIL if rewrites else Status.PASS,
                          100.0 if not rewrites else max(20.0, 68.0 - 10 * len(rewrites)),
                          f"The editor wants {len(rewrites)} part(s) written again." if rewrites else "Every part the editor sent back was written again.",
                          tuple(Finding(r["why"] or "Write this part again.",
                                        next((c.title for c in project.manuscript.chapters if c.id == r["chapter"]), None), r["heading"]) for r in rewrites)))
    from kdp_autopilot.services import originality as og
    from kdp_autopilot.services import quality as qc

    declared = qc.latest_declaration(session, project.id)
    out.append(Result("ai_declared", "Rights and AI use are declared", k.PUBLISHING, MAJOR, Status.PASS if declared else Status.WARN, 100.0 if declared else 40.0,
                      "Declared. KDP asks the same question." if declared else "KDP asks whether AI made the text or pictures. Declare it on the Quality Control page.",
                      () if declared else (Finding("Not declared yet.", fix="Declare it on the Quality Control page."),)))
    if approved is not None and (report := og.latest_report(session, approved.id)) is not None:
        serious = og.open_findings(report, blocking=True)
        out.append(Result("originality_review", "Compared with your other books and texts", k.ORIGINALITY, CRITICAL, Status.FAIL if serious else Status.PASS,
                          20.0 if serious else 100.0, f"{len(serious)} serious finding(s) are open." if serious else "No serious match with your saved texts.",
                          tuple(Finding(f.message, f.location) for f in serious[:10])))
    return out


_CHECKED: dict[str, list[Result]] = {}


def _check_text(book: BookText) -> list[Result]:
    """The checks of the text, kept for the last few texts: one page of the app asks several times."""
    key = hashlib.sha256(repr(book).encode()).hexdigest()
    if key not in _CHECKED:
        while len(_CHECKED) >= 12:
            _CHECKED.pop(next(iter(_CHECKED)))
        _CHECKED[key] = ck.run(book)
    return list(_CHECKED[key])


def _advise_only(problems: Sequence[Problem]) -> list[Problem]:
    return [replace(p, severity=WARNING, keeps="", advice=True) if p.holds and not p.old_books else p for p in problems]


def _pages_looked(session: Session, files_root: Path | None, build) -> bool:
    if build is None:
        return False
    files = pl.written_files(session, files_root or Path("."), build)  # the path is not opened here
    return files is not None and pl.look_at(session, files, build.page_count).done


def report(session: Session, project_id: str, files_root: Path | None = None) -> EditorialReport:
    """The scores, the stages and everything the checks found, for the newest text of a book.

    With ``files_root`` (the data folder) the finished files are opened and compared with the text; without it the kept
    results of the last file check are used."""
    from kdp_autopilot.services import gate, listing as lst, originality as og, quality as qc

    project = bf.get_project(session, project_id)
    m = project.manuscript
    stored = cr.stored(session, project_id)
    book = book_text(session, project_id)
    log = _log(session, project_id)
    newest = ms.latest_version(session, m.id)
    state = ms.current_state(session, m)
    approved = newest if newest is not None and newest.locked_at is not None and newest.content_hash == state.content_hash else None
    read = chapters_read(session, project, log)
    texts = {c.id: ms.latest_revision(session, c.id) for c in m.chapters}
    words = sum(r.word_count for r in texts.values() if r is not None)
    share = sum(r.word_count for cid, r in texts.items() if r is not None and cid in read) / words if words else 0.0

    listing = lst.listing_for_version(session, approved.id) if approved is not None else None
    sold = lst.listing_data(listing) if listing is not None else None
    compared = og.latest_report(session, approved.id) if approved is not None else None
    evidence = vf.collect(
        session, project, book, doubts=log.facts, read_share=share, edited_by_owner=bool(read) and all(by == OWNER_READ for by in read.values()), edit_mark=EDITED,
        approved=approved, files_root=files_root, sells=(sold.sell_kindle, sold.sell_paperback) if sold is not None else (True, True), listing=listing is not None,
        declared=qc.latest_declaration(session, project_id) is not None, originality_run=compared is not None,
        compared_with=json.loads(compared.settings_json).get("comparison_texts", 0) + json.loads(compared.settings_json).get("other_books", 0) if compared is not None else 0,
        pages_looked=_pages_looked(session, files_root, prod.latest_build(session, approved.id) if approved is not None else None))
    planned = cr.outline_checks(session, project) if stored is not None else []
    results = _check_text(book) + planned + _extra_results(session, project, log, approved) + _file_results(session, project, approved)
    problems = [p for r in results for p in fnd.problems_of(r)]
    known = {(p.chapter, p.requirement) for p in problems if p.check == "whole_chapters"}
    problems += [p for p in evidence.problems if not (p.check == "chapter_abrupt" and (p.chapter, p.requirement) in known)]
    if stored is None:
        problems = _advise_only(problems)
    problems = list({p.key: p for p in reversed(problems)}.values())[::-1]
    accepted = gate.accepted_keys(session, project_id, problems, {t.chapter_id: t.content for t in texts.values() if t is not None}, project)
    results = fnd.explained(results, accepted)
    open_ = [p for p in problems if p.holds and p.key not in accepted]
    ratings = ed.proven_ratings([ed.Rating(r["area"], float(r["score"]), r["quote"]) for r in log.ratings], book.text)
    stages = _stages(session, project, book, results, read, approved, evidence, open_, stored)
    unfinished = [f"{s.name}: {s.detail}" for s in stages if not s.done]
    from_results = {p.key for r in results for p in fnd.problems_of(r)}
    score = sc.build(book.kind, results, ratings=ratings, read_share=share, unfinished=unfinished, basis=evidence.basis, problems=[p for p in open_ if p.key not in from_results])
    return EditorialReport(score, stages, book.kind, share, stored is None, evidence, tuple(problems), approved)


def _stages(session: Session, project: Project, book: BookText, results: Sequence[Result], read: dict[int, str], approved, evidence: vf.Evidence,
            open_: Sequence[Problem], stored) -> tuple[Stage, ...]:
    failed = {r.key: r for r in results if r.status == Status.FAIL}
    chapters = project.manuscript.chapters

    def worst(keys) -> str:
        return next((f"{r.label}: {r.detail}" for key, r in failed.items() if key in keys), "")

    def stopped(*about: str) -> str:
        return next((f"{p.title}." for p in open_ if p.requirement in about and p.severity == BLOCKER), "")
    outline = [r for r in cr.outline_checks(session, project) if r.status == Status.FAIL and r.severity == CRITICAL]
    started = bool(book.chapters)
    planned = bool(chapters) and not outline and (started or cr.outline_approved(session, project))
    plan_left = [s for s in evidence.waiting if s.kind == fc.PLAN]
    parts = cr.parts(session, project.id)
    halfway = stopped("sections")
    drafted = bool(chapters) and not book.missing and not halfway and not parts
    structure = {r.key for r in results if r.category == k.STRUCTURE} | {"editor_rewrites", "covers_plan"}
    unread = len([c for c in chapters if c.id not in read])
    editing = worst(structure) or stopped("editing")
    waiting, by_hand = len(evidence.waiting), len(evidence.sums_by_hand)
    wrong = stopped(FACTS, SUMS, CONSISTENCY, "answers") or worst({r.key for r in results if r.category == k.ACCURACY} - {"facts_checked"})
    checked = drafted and not wrong and not waiting and not by_hand
    declared, files_ok = evidence.basis.declared, evidence.basis.files == PASSED
    later = changed_since_edit(session, project)
    edited = "Done." + (f" {sum(later.values())} words changed since, in {len(later)} chapter(s): a small change, so the edit still counts." if later else "")
    last, unchanged = kept_approval(session, project)
    rows = (
        (planned, "Approved." if planned else outline[0].detail if outline else "Approve the outline."),
        (bool(chapters) and not plan_left, "Nothing left to look up." if not plan_left else f"{len(plan_left)} fact(s) of the plan still to look up."),
        (drafted, "All written." if drafted else f"{len(book.missing)} chapter(s) to write." if book.missing else halfway or f"{len(parts)} chapter(s) stopped halfway."),
        (drafted and not unread and not editing, edited if drafted and not unread and not editing else
         f"{unread} chapter(s) still need their editing round." if unread else editing or "Waits for the chapters."),
        (drafted and not worst(_COPY), "Clean." if drafted and not worst(_COPY) else worst(_COPY) or "Waits for the chapters."),
        (checked, "Nothing open." if checked else wrong or (f"{waiting} statement(s) still to look up." if waiting else
         f"{by_hand} answer(s) to work out by hand." if by_hand else "Waits for the chapters.")),
        (approved is not None, f"You approved this text (version {approved.version_no})." if approved is not None else
         f"The text changed after you approved version {last.version_no}. {unchanged} of {len(chapters)} chapters are as you approved them; read the others and approve again."
         if last is not None else "Read the text and approve it."),
        (approved is not None and files_ok and declared, "The files hold the approved text and the rights are declared." if approved is not None and files_ok and declared
         else "Make the book files." if approved is None or prod.latest_build(session, approved.id) is None else
         stopped("files", "parts", "layout", "pictures") or "The files have a problem." if evidence.basis.files == BLOCKED else
         "The files were not opened and checked yet." if not files_ok else "Declare the rights and the use of AI on the Quality Control page."))
    return tuple(Stage(i, name, done, detail, criteria) for i, ((name, criteria), (done, detail)) in enumerate(zip(CRITERIA, rows, strict=True), 1))


def approved_chapters(session: Session, project: Project) -> tuple[ManuscriptVersion | None, list[str], list[str]]:
    """(the newest version you approved, the chapters that still have exactly that text, those that changed or came in since)."""
    last = session.scalar(select(ManuscriptVersion).where(ManuscriptVersion.manuscript_id == project.manuscript.id, ManuscriptVersion.locked_at.is_not(None))
                          .order_by(ManuscriptVersion.version_no.desc()).limit(1))
    if last is None:
        return None, [], []
    then = {e["chapter_id"]: rev.content_hash for e, rev in ms.version_chapters(session, last) if rev is not None}
    same, changed = [], []
    for e in ms.current_state(session, project.manuscript).chapters:
        (same if e["content_hash"] and then.get(e["chapter_id"]) == e["content_hash"] else changed).append(e["title"])
    return last, same, changed


def kept_approval(session: Session, project: Project) -> tuple[ManuscriptVersion | None, int]:
    """(the newest version you approved, how many chapters still have exactly that text)."""
    last, same, _ = approved_chapters(session, project)
    return last, len(same)


def blocking_reasons(session: Session, project_id: str) -> list[str]:
    """What the publication gate has open for this book, one line each (kept here for the readers of v0.37)."""
    from kdp_autopilot.services import gate
    return gate.reasons(session, project_id)


def report_markdown(session: Session, project_id: str, files_root: Path | None = None) -> str:
    """The whole report as a file the owner can keep."""
    from kdp_autopilot.services import gate
    return gate.report_markdown(session, project_id, files_root)
