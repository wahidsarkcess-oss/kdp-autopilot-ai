"""The editing of a written book: eight stages, one editing round for each part of the text, and the readiness report.

The stages and what closes each one:

1. Planning                 the outline passes its checks and the owner approved it
2. Research                 every fact the plan asked to check is ticked
3. Drafting                 every chapter is written, and none stops halfway
4. Developmental editing    an editor has been through every chapter, and no structure problem is left
5. Copyediting              language, spelling and repetition checks have no failure
6. Fact-checking            no made-up authority, wrong sum, contradiction or open fact is left
7. Final proofreading       the owner has read and approved the newest text
8. Publication validation   the files are made from that text and pass, and rights and AI use are declared

One copy and paste covers stages 4 to 7 for as many chapters as fit in an answer. Nothing goes into the text without the
owner's tick, every change is a new saved version of its chapter, and an approved text never changes by itself.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass, field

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
from kdp_autopilot.services import production as prod
from kdp_autopilot.services.audit import record_audit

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
    """{chapter id: who edited it}. A chapter written again by an AI after its edit counts as unread."""
    log = log or _log(session, project.id)
    out = {}
    for c in project.manuscript.chapters:
        entry = log.read.get(str(c.id))
        if entry and session.scalar(select(ChapterRevision.id).where(
                ChapterRevision.chapter_id == c.id, ChapterRevision.revision_no > int(entry.get("rev", 0)),
                ChapterRevision.generation_id.is_not(None)).limit(1)) is None:
            out[c.id] = entry.get("by", CLAUDE)
    return out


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
    import hashlib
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
    record_audit(session, "editing_round_applied", actor=actor, entity_type="project", entity_id=project_id,
                 details={"chapters": len(draft.chapter_ids), "fixes": out.changed, "facts": out.facts, "rewrites": out.rewrites, "tool": tool})
    return out


def open_facts(session: Session, project_id: str) -> list[tuple[int, dict]]:
    """(index, entry) of the statements an editor asked the owner to look up, while they still stand in the text."""
    project = bf.get_project(session, project_id)
    texts = _texts(session, project)
    return [(i, f) for i, f in enumerate(_log(session, project_id).facts)
            if not f.get("done") and f.get("chapter") in texts and additions.locate(texts[f["chapter"]][2], f.get("find", "")) is not None]


def close_fact(session: Session, project_id: str, index: int, *, actor: str = OWNER) -> None:
    log = _log(session, project_id)
    if not 0 <= index < len(log.facts):
        raise EditorialError("That fact is no longer listed.")
    log.facts[index]["done"] = True
    _save_log(session, project_id, log)
    record_audit(session, "editor_fact_checked", actor=actor, entity_type="project", entity_id=project_id, details={"fact": index})


def open_rewrites(session: Session, project_id: str) -> list[tuple[int, dict]]:
    return [(i, r) for i, r in enumerate(_log(session, project_id).rewrites) if not r.get("done")]


def close_rewrite(session: Session, project_id: str, index: int) -> None:
    log = _log(session, project_id)
    if 0 <= index < len(log.rewrites):
        log.rewrites[index]["done"] = True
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
    legacy: bool  # made before v0.37: the report advises, it stops nothing

    @property
    def next_stage(self) -> Stage | None:
        return next((s for s in self.stages if not s.done), None)


def _file_results(session: Session, project: Project, approved: ManuscriptVersion | None) -> tuple[list[Result], bool]:
    """The checks of the finished files, as results of the report; and whether the files stand for the approved text."""
    if approved is None:
        return [], False
    build = prod.latest_build(session, approved.id)
    if build is None:
        return [], False
    out = []
    for c in prod.build_checks(build):
        status = {CheckStatus.PASS.value: Status.PASS, CheckStatus.WARNING.value: Status.WARN, CheckStatus.FAIL.value: Status.FAIL}.get(c["status"], Status.SKIP)
        score = {Status.PASS: 100.0, Status.WARN: 72.0, Status.FAIL: 20.0}.get(status, 0.0)
        out.append(Result(f"file_{c['key']}", f"Files: {c['name'].lower()}", k.PUBLISHING, CRITICAL if status == Status.FAIL else MAJOR, status, score,
                          c["detail"], () if status == Status.PASS else (Finding(c["detail"], fix="Make the files again."),)))
    ok = not any(r.status == Status.FAIL for r in out)
    if cr.stored(session, project.id) is not None:
        out.append(_design_result(session, project, build, ok))
    return out, ok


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
    out.append(Result("ai_declared", "Rights and AI use are declared", k.PUBLISHING, MAJOR, Status.PASS if declared else Status.WARN, 100.0 if declared else 60.0,
                      "Declared. KDP asks the same question." if declared else "KDP asks whether AI made the text or pictures. Declare it on the Quality Control page.",
                      () if declared else (Finding("Not declared yet.", fix="Declare it on the Quality Control page."),)))
    if approved is not None and (report := og.latest_report(session, approved.id)) is not None:
        serious = og.open_findings(report, blocking=True)
        out.append(Result("originality_review", "Compared with your other books and texts", k.ORIGINALITY, CRITICAL, Status.FAIL if serious else Status.PASS,
                          20.0 if serious else 100.0, f"{len(serious)} serious finding(s) are open." if serious else "No serious match with your saved texts.",
                          tuple(Finding(f.message, f.location) for f in serious[:10])))
    return out


def report(session: Session, project_id: str) -> EditorialReport:
    """The readiness report for the newest text of a book."""
    project = bf.get_project(session, project_id)
    m = project.manuscript
    stored = cr.stored(session, project_id)
    book = book_text(session, project_id)
    log = _log(session, project_id)
    newest = ms.latest_version(session, m.id)
    state = ms.current_state(session, m)
    approved = newest if newest is not None and newest.locked_at is not None and newest.content_hash == state.content_hash else None
    file_results, files_ok = _file_results(session, project, approved)
    planned = cr.outline_checks(session, project) if stored is not None else []
    results = ck.run(book) + planned + _extra_results(session, project, log, approved) + file_results
    read = chapters_read(session, project, log)
    texts = {c.id: ms.latest_revision(session, c.id) for c in m.chapters}
    words = sum(r.word_count for r in texts.values() if r is not None)
    share = sum(r.word_count for cid, r in texts.items() if r is not None and cid in read) / words if words else 0.0
    results.append(Result("edited", "Every chapter had its edit", k.EDITORIAL, MAJOR, Status.PASS if share > 0.95 else Status.WARN,
                          35 + 65 * share, f"{len(read)} of {len(m.chapters)} chapters have been edited."))
    ratings = ed.proven_ratings([ed.Rating(r["area"], float(r["score"]), r["quote"]) for r in log.ratings], book.text)
    stages = _stages(session, project, book, results, read, approved, files_ok, stored)
    unfinished = [f"{s.name}: {s.detail}" for s in stages if not s.done]
    return EditorialReport(sc.build(book.kind, results, ratings=ratings, read_share=share, unfinished=unfinished), stages, book.kind, share, stored is None)


def _stages(session: Session, project: Project, book: BookText, results: Sequence[Result], read: dict[int, str], approved, files_ok: bool, stored
            ) -> tuple[Stage, ...]:
    failed = {r.key: r for r in results if r.status == Status.FAIL}
    chapters = project.manuscript.chapters

    def worst(keys) -> str:
        return next((f"{r.label}: {r.detail}" for key, r in failed.items() if key in keys), "")
    outline = [r for r in cr.outline_checks(session, project) if r.status == Status.FAIL and r.severity == CRITICAL]
    started = bool(book.chapters)
    planned = bool(chapters) and not outline and (started or cr.outline_approved(session, project))
    facts = (stored.facts if stored else [])
    left = [f for f in facts if not f.checked]
    parts = cr.parts(session, project.id)
    drafted = bool(chapters) and not book.missing and "whole_chapters" not in failed and not parts
    structure = {r.key for r in results if r.category == k.STRUCTURE} | {"editor_rewrites", "covers_plan"}
    accuracy = {r.key for r in results if r.category == k.ACCURACY} - {"facts_checked"}
    unread = len([c for c in chapters if c.id not in read])
    declared = any(r.key == "ai_declared" and r.status == Status.PASS for r in results)
    rows = (
        (planned, "Approved." if planned else outline[0].detail if outline else "Approve the outline."),
        (bool(chapters) and not left, "Nothing left to look up." if not left else f"{len(left)} fact(s) still to look up."),
        (drafted, "All written." if drafted else f"{len(book.missing)} chapter(s) to write." if book.missing else worst({"whole_chapters"})
         or f"{len(parts)} chapter(s) stopped halfway."),
        (drafted and not unread and not worst(structure), "Done." if drafted and not unread and not worst(structure) else
         f"{unread} chapter(s) still need their editing round." if unread else worst(structure)),
        (drafted and not worst(_COPY), "Clean." if drafted and not worst(_COPY) else worst(_COPY) or "Waits for the chapters."),
        (drafted and not worst(accuracy) and not left, "Nothing open." if drafted and not worst(accuracy) and not left else worst(accuracy)
         or (f"{len(left)} fact(s) still to look up." if left else "Waits for the chapters.")),
        (approved is not None, "You approved this text." if approved is not None else "Read the text and approve it."),
        (approved is not None and files_ok and declared, "The files pass and the rights are declared." if approved is not None and files_ok and declared
         else "Declare the rights and the use of AI on the Quality Control page." if approved is not None and files_ok else "Make the book files." if approved is None or
         prod.latest_build(session, approved.id) is None else "The files have a problem."))
    return tuple(Stage(i, name, done, detail, criteria) for i, ((name, criteria), (done, detail)) in enumerate(zip(CRITERIA, rows, strict=True), 1))


def blocking_reasons(session: Session, project_id: str) -> list[str]:
    """Critical problems of a book with a stored kind (v0.37), one line each, for the approval to publish."""
    if cr.stored(session, project_id) is None:
        return []
    made = report(session, project_id)
    return [f"{r.label}: {r.detail}" for r in made.score.critical if not r.key.startswith("file_") and r.key != "originality_review"]


def report_markdown(session: Session, project_id: str) -> str:
    """The whole report as a file the owner can keep."""
    project = bf.get_project(session, project_id)
    made = report(session, project_id)
    s = made.score
    out = [f"# Readiness report: {project.manuscript.title}", "", f"Kind of book: {made.kind.label}. Status: **{s.label}**. Overall: **{s.overall:.0f} out of 100**.",
           "", "## Scores", "", "| | Score | |", "|---|---|---|"]
    out += [f"| {c.label} | {c.score:.0f} | {c.note} |" for c in s.categories]
    out += ["", "## Editing stages", ""] + [f"{x.number}. {x.name}: {'done' if x.done else 'open'}. {x.detail}" for x in made.stages]
    out += ["", "## What to do", ""]
    for t in s.todos:
        tag = {CRITICAL: "MUST FIX", MAJOR: "Fix"}.get(t.severity, "Hint")
        out.append(f"- **{tag}: {t.title}.** {t.detail}")
        out += [f"  - {f.chapter + ': ' if f.chapter else ''}{f.message}{' “' + ' '.join(f.quote.split())[:160] + '”' if f.quote else ''}" for f in t.findings[:6]]
    if not s.todos:
        out.append("Nothing.")
    out += ["", "## Every check", "", "| Check | Result | |", "|---|---|---|"]
    out += [f"| {r.label} | {r.status.value.lower()} | {r.detail.replace('|', '/')} |" for r in s.results]
    out += ["", "## What this report can't tell", ""] + [f"- {x}" for x in s.limits]
    return "\n".join(out) + "\n"
