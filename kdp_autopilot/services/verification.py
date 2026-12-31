"""What is known about one book: every statement to look up, every sum, the agreed edits, and what its files really hold.

``verify`` holds the checks; this module gives them the book's newest text and the files on disk, keeps what the owner
answered, and turns all of it into problems and into the basis that the scores rest on. It decides nothing about the book:
that is ``services.gate``.

Everything kept here lives in rows of the settings table, one of each for a book, tied to the exact words, sums or files
it was said about. When those change, what was said about them no longer counts. Older versions of the app ignore the rows.
"""

from __future__ import annotations

import hashlib
import json
from collections import OrderedDict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from kdp_autopilot.bookcraft.checks.base import BookText
from kdp_autopilot.db.models import ChapterRevision, CoverDesign, ManuscriptVersion, ProductionBuild, Project
from kdp_autopilot.domain.enums import AssetKind, CheckStatus
from kdp_autopilot.factory import additions
from kdp_autopilot.production import layouts
from kdp_autopilot.services import book_pictures as bp
from kdp_autopilot.services import claims as claims_svc
from kdp_autopilot.services import craft as cr
from kdp_autopilot.services import epubcheck as ec
from kdp_autopilot.services import manuscripts as ms
from kdp_autopilot.services import production as prod
from kdp_autopilot.verify import contents, docx_file, epub_file, exercises, facts, manuscript, pdf_file, second_read, story
from kdp_autopilot.verify.model import (BLOCKED, BLOCKER, CONSISTENCY, FACTS, FILES, LAYOUT, NOT_ASSESSED, NOTE, PASSED, PICTURES, STAGES, STEP, SUMS, WARNING, Basis, Problem)

OUTLINE, EDITS, FOUND_FACTS, ANSWERS, READING, FILE_CHECKS, EPUBCHECK = (
    "gate-outline:", "gate-edits:", "gate-facts:", "gate-answers:", "gate-reads:", "gate-files:", "gate-epubcheck:")
MOST_EDITS = 400


class EvidenceError(ValueError):
    """An answer was refused (shown to the owner as is)."""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sha(text: str) -> str:
    return hashlib.sha256((text or "").strip().encode("utf-8")).hexdigest()[:20]


def _save(session: Session, key: str, data: dict | None) -> None:
    cr.write_setting(session, key, json.dumps(data, ensure_ascii=False) if data else None)


# --- what the owner or an editor said, kept with the words it was said about ------------------------------------------------

def keep_outline(session: Session, project: Project) -> None:
    """The outline as it was approved, so that a later text can be compared with it (called by ``craft.approve_outline``)."""
    _save(session, OUTLINE + project.id, {"rows": [{"id": c.id, "title": c.title} for c in project.manuscript.chapters], "print": cr.fingerprint(project), "at": now()})


def outline(session: Session, project: Project) -> list[dict]:
    rows = cr.read_json(session, OUTLINE + project.id).get("rows", [])
    if not rows and cr.outline_approved(session, project):  # approved in v0.37, and nothing changed since
        rows = [{"id": c.id, "title": c.title} for c in project.manuscript.chapters]
    return [r for r in rows if isinstance(r, dict) and "id" in r and "title" in r]


def keep_edits(session: Session, project_id: str, edits: Sequence[manuscript.Edit], chapter_ids: Sequence[int]) -> None:
    """What the editor proposed for these chapters and what the owner ticked. A new round on a chapter replaces the old list."""
    rows = [r for r in cr.read_json(session, EDITS + project_id).get("rows", []) if r.get("chapter") not in chapter_ids]
    rows += [{"chapter": e.chapter, "kind": e.kind, "find": e.find[:600], "replace": e.replace[:600], "why": e.why[:240], "taken": e.taken} for e in edits]
    _save(session, EDITS + project_id, {"rows": rows[-MOST_EDITS:]})


def edits(session: Session, project_id: str) -> list[manuscript.Edit]:
    out = []
    for r in cr.read_json(session, EDITS + project_id).get("rows", []):
        try:
            out.append(manuscript.Edit(int(r["chapter"]), r["kind"], r["find"], r["replace"], r.get("why", ""), bool(r["taken"])))
        except (KeyError, TypeError, ValueError):
            continue
    return out


def say_facts(session: Session, project_id: str, keys: Sequence[str], source: str) -> int:
    """The owner looked these statements up; ``source`` says where."""
    data = cr.read_json(session, FOUND_FACTS + project_id)
    data.update({key: {"source": " ".join(source.split())[:400], "by": "owner", "at": now()} for key in keys})
    _save(session, FOUND_FACTS + project_id, data)
    return len(keys)


def keep_lookup(session: Session, project_id: str, looked: Sequence[facts.Looked]) -> None:
    """What Claude found on the web. It never replaces the owner's own word, and is no word of the owner's."""
    data = cr.read_json(session, FOUND_FACTS + project_id)
    for x in looked:
        if data.get(x.statement.key, {}).get("by") != "owner":
            data[x.statement.key] = {"source": x.source, "by": "lookup", "verdict": x.verdict, "better": x.better, "at": now()}
    _save(session, FOUND_FACTS + project_id, data)


def say_answers(session: Session, project_id: str, keys: Sequence[str]) -> int:
    """The owner worked these answers out by hand and they are right."""
    data = cr.read_json(session, ANSWERS + project_id)
    data.update({key: now() for key in keys})
    _save(session, ANSWERS + project_id, data)
    return len(keys)


def keep_reading(session: Session, project_id: str, texts: Mapping[int, str], found: Sequence[tuple[int, second_read.Found]]) -> None:
    """The result of a cold reading of these chapters ({chapter id: the text that was read})."""
    data = cr.read_json(session, READING + project_id)
    rows = [r for r in data.get("found", []) if r.get("chapter") not in texts]
    rows += [{"chapter": cid, "kind": f.kind, "serious": f.serious, "find": f.find, "why": f.why, "fix": f.fix} for cid, f in found]
    read = {**data.get("read", {}), **{str(cid): sha(text) for cid, text in texts.items()}}
    _save(session, READING + project_id, {"read": read, "found": rows, "at": now()})


def reading(session: Session, project_id: str, texts: Mapping[int, str]) -> tuple[set[int], list[tuple[int, second_read.Found]]]:
    """(chapters whose text was read cold and changed little since, what the reading found and still stands in the text)."""
    data = cr.read_json(session, READING + project_id)
    read = {int(cid) for cid in data.get("read", {}) if cid.isdigit() and int(cid) in texts}
    found = []
    for r in data.get("found", []):
        if r.get("chapter") in texts and additions.locate(texts[r["chapter"]], r.get("find", "")) is not None:
            found.append((r["chapter"], second_read.Found(0, r["kind"], bool(r["serious"]), r["find"], r["why"], r["fix"])))
    # Corrections after the reading don't undo it, as long as they stay small.
    return {cid for cid in read if data["read"][str(cid)] == sha(texts[cid]) or _small_change(session, cid, data["read"][str(cid)], texts[cid])}, found


def _small_change(session: Session, chapter_id: int, read: str, text: str) -> bool:
    """The text differs little from the revision that was read."""
    for old in session.scalars(select(ChapterRevision.content).where(ChapterRevision.chapter_id == chapter_id).order_by(ChapterRevision.revision_no.desc())):
        if sha(old) == read:
            words, share = manuscript.changed_share(old, text)
            return words <= 40 or share <= 0.05
    return False


def keep_epubcheck(session: Session, build: ProductionBuild, result: ec.EpubcheckResult) -> None:
    """The result of an EPUBCheck report that was matched with the build's EPUB (never one that could not be read)."""
    if result.status == CheckStatus.NOT_EVALUABLE or (epub := prod.build_files(build).get(AssetKind.EPUB)) is None:
        return
    _save(session, EPUBCHECK + build.project_id, {"sha": epub.sha256, "status": result.status.value, "detail": result.detail, "version": result.version,
                                                  "messages": list(result.messages[:20]), "at": now()})


def epubcheck(session: Session, build: ProductionBuild) -> dict:
    """The kept EPUBCheck result for exactly this build's EPUB, or {}."""
    data = cr.read_json(session, EPUBCHECK + build.project_id)
    epub = prod.build_files(build).get(AssetKind.EPUB)
    return data if epub is not None and data.get("sha") == epub.sha256 else {}


# --- the finished files -----------------------------------------------------------------------------------------------------

_FILES = {"pdf": AssetKind.INTERIOR_PDF, "epub": AssetKind.EPUB, "docx": AssetKind.MANUSCRIPT_DOCX}
FILE_NAMES = {"pdf": "Print PDF", "epub": "Kindle file (EPUB)", "docx": "Word file"}


def file_reports(session: Session, build: ProductionBuild) -> dict[str, contents.FileReport]:
    """The kept results for exactly these files and this version of the checks."""
    data = cr.read_json(session, FILE_CHECKS + build.project_id)
    if data.get("version_hash") != build.version_hash:
        return {}
    files, out = prod.build_files(build), {}
    for kind, role in _FILES.items():
        row = data.get(kind)
        if row and role in files and row.get("sha") == files[role].sha256 and row.get("report", {}).get("version") == contents.VERSION:
            try:
                out[kind] = contents.FileReport.from_dict(row["report"])
            except (KeyError, TypeError):
                continue
    return out


def check_files(session: Session, files_root: Path, build: ProductionBuild, *, again: bool = False) -> dict[str, contents.FileReport]:
    """Open the PDF, EPUB and Word file of a build and compare them with the text they were made from.

    Kept results are used while neither the files nor the checks changed. A file that is missing or changed on disk is not
    opened: that is a problem of its own (``production.integrity_problems``)."""
    out = {} if again else file_reports(session, build)
    if len(out) == len(_FILES):
        return out
    files = prod.build_files(build)
    todo = [k for k, role in _FILES.items() if k not in out and role in files and prod.verify_asset(files_root, files[role]) is None]
    if not todo:
        return out
    version = session.get(ManuscriptVersion, build.manuscript_version_id)
    options = prod.PrintOptions.model_validate_json(build.settings_json)
    design = prod.design_model(session.get(CoverDesign, build.cover_design_id))
    laid = prod.build_layout(build)
    places = laid.get("pictures")
    if places is None:  # files made before v0.38 did not write down which chapters have a picture
        have = bp.pictures(session, build.project_id)
        places = [c.position for c in version.manuscript.chapters if c.id in have]
    exp = contents.expected(prod.book_content(session, version, design, options, "", {int(p): b"" for p in places}), layouts.get(options.layout))
    spec = prod.load_spec(session)
    trim = spec.trim(build.trim_key)
    for kind in todo:
        path = prod.asset_path(files_root, files[_FILES[kind]])
        if kind == "pdf":
            out[kind] = pdf_file.check(path, exp, chapter_pages=laid["chapter_pages"], numbered=laid["numbered_pages"], padded=laid.get("padded_pages", 0), spec=spec,
                                       trim=trim, margins=laid["margins"], bleed=build.bleed)
        elif kind == "epub":
            out[kind] = epub_file.check(path, exp)
        else:
            out[kind] = docx_file.check(path, exp, trim=trim, margins=laid["margins"])
    _save(session, FILE_CHECKS + build.project_id, {"version_hash": build.version_hash, "at": now(), **{k: {"sha": files[_FILES[k]].sha256, "report": r.to_dict()}
                                                                                                         for k, r in out.items()}})
    return out


_MEASURED = {"page_dimensions": LAYOUT, "margins": LAYOUT, "gutter": LAYOUT, "bleed": LAYOUT, "pagination": LAYOUT, "font_embedding": FILES, "image_resolution": PICTURES,
             "missing_pages": LAYOUT, "cover_dimensions": LAYOUT, "epub_structure": FILES}


def _file_problems(session: Session, project: Project, build: ProductionBuild, reports: Mapping[str, contents.FileReport], files_root: Path | None, sells: tuple[bool, bool]
                   ) -> list[Problem]:
    kindle, paper = sells
    out: list[Problem] = []
    if files_root is not None:
        out += [Problem("file_changed", FILES, BLOCKER, p.rstrip("."), "The check and your approval were about another file.", "Make the files again.", mark=p)
                for p in prod.integrity_problems(files_root, build)]
    for c in prod.build_checks(build):
        if c["status"] == CheckStatus.PASS.value or (c["key"] == "epub_structure" and "epub" in reports):
            continue
        hard = c["status"] != CheckStatus.WARNING.value
        out.append(Problem(f"file_{c['key']}", _MEASURED.get(c["key"], LAYOUT), BLOCKER if hard else WARNING, f"{c['name']}: {c['detail']}"[:300],
                           "KDP may send the file back." if hard else "It can look bad in print.", "Correct it in step 5, then make the files again.", items=tuple(c.get("evidence", ())[:6]),
                           mark=c["key"]))
    for kind, report in reports.items():
        for p in report.problems:
            if (kind == "epub" and not kindle or kind == "pdf" and not paper) and p.holds:
                p = replace(p, severity=NOTE, why=f"You don't sell this kind of file, so it stops nothing. {p.why}")
            out.append(p)
    known = prod.build_layout(build).get("pictures")
    if isinstance(known, dict):
        have = bp.pictures(session, project.id)
        current = {str(c.position): have[c.id].sha for c in project.manuscript.chapters if c.id in have}
        titles = {str(c.position): c.title for c in project.manuscript.chapters}
        out += [Problem("file_old_picture", FILES, BLOCKER, "The picture of this part changed after the files were made", "The files still show the old one.", "Make the files again.",
                        titles.get(p), mark="old picture") for p in sorted(set(known) | set(current)) if known.get(p) != current.get(p)]
    newest = prod.latest_cover_design(session, project.id)
    if newest is not None and newest.id != build.cover_design_id:
        out.append(Problem("file_old_cover", FILES, BLOCKER, "You saved another cover after the files were made", "The files still have the earlier cover.", "Make the files again.",
                           mark=f"cover {newest.id}", keeps="why the files should keep the earlier cover"))
    if (row := epubcheck(session, build)) and row["status"] == CheckStatus.FAIL.value:
        out.append(Problem("epub_epubcheck", FILES, BLOCKER if kindle else NOTE, "EPUBCheck found errors in the EPUB", row["detail"], "Make the files again. If the errors stay, sell the printed book only.",
                           items=tuple(row.get("messages", ())[:8]), mark="epubcheck"))
    return out


# --- everything together ----------------------------------------------------------------------------------------------------

@dataclass
class Evidence:
    """What is known about the newest text of a book, and about its files."""

    problems: list[Problem] = field(default_factory=list)
    basis: Basis = field(default_factory=Basis)
    sums: list[exercises.Exercise] = field(default_factory=list)
    sums_by_hand: list[exercises.Exercise] = field(default_factory=list)  # still to be worked out by a person
    statements: list[facts.Statement] = field(default_factory=list)
    files: dict[str, contents.FileReport] = field(default_factory=dict)
    epubcheck: dict = field(default_factory=dict)
    edits_in: int = 0  # agreed changes that were found in the text
    edits_asked: int = 0
    compared: int = 0  # chapters compared with their text before the edit
    notes: list[str] = field(default_factory=list)

    @property
    def waiting(self) -> list[facts.Statement]:
        return [s for s in self.statements if s.state in (facts.WAITING, facts.FOUND)]


@dataclass(frozen=True)
class _Read:
    sums: tuple[exercises.Exercise, ...]
    statements: tuple[facts.Statement, ...]
    problems: tuple[Problem, ...]


_KEPT: OrderedDict[str, object] = OrderedDict()


def _once(key: str, make: Callable[[], object]):
    """``make()``, kept in memory for the last few texts: a page of the app asks more than once."""
    key = hashlib.sha256(key.encode()).hexdigest()
    if (kept := _KEPT.get(key)) is None:
        kept = _KEPT[key] = make()
        while len(_KEPT) > 24:
            _KEPT.popitem(last=False)
    return kept


def _read(book: BookText) -> _Read:
    """What the text alone tells."""
    return _once(repr(book), lambda: _Read(tuple(exercises.solve_book(book)), tuple(facts.find(book)), tuple(story.problems(book) + manuscript.unfinished(book))))


def _new_mistakes(book: BookText, before: dict[int, str]) -> tuple[list[Problem], int]:
    return _once(f"{book!r} {before!r}", lambda: manuscript.new_mistakes(book, before))


def before_edits(session: Session, chapter_ids: Sequence[int], mark: str) -> dict[int, str]:
    """{chapter id: its text before the latest run of corrections}. ``mark`` starts the note of every corrected revision."""
    out = {}
    for cid in chapter_ids:
        rows = session.execute(select(ChapterRevision.note, ChapterRevision.id).where(ChapterRevision.chapter_id == cid).order_by(ChapterRevision.revision_no)).all()
        last = next((i for i in range(len(rows) - 1, 0, -1) if (rows[i][0] or "").startswith(mark)), None)
        while last and last > 1 and (rows[last - 1][0] or "").startswith(mark):
            last -= 1
        if last:
            out[cid] = session.get(ChapterRevision, rows[last - 1][1]).content
    return out


def _doubts(rows: Sequence[dict], titles: Mapping[int, str], texts: Mapping[int, str], found: Sequence[facts.Statement]) -> list[facts.Statement]:
    """The statements an editor asked to look up, while they still stand in the text."""
    out = []
    for r in rows:
        if r.get("chapter") not in texts or additions.locate(texts[r["chapter"]], r.get("find", "")) is None:
            continue
        words = " ".join(r["find"].split())
        state = facts.WAITING if not r.get("done") else facts.state_of(r.get("source", ""))
        if not any(words in s.text or s.text in words for s in found):
            out.append(facts.Statement(words, titles.get(r["chapter"]), facts.CLAIM, state, r.get("source", "")))
    return out


def collect(session: Session, project: Project, book: BookText, *, doubts: Sequence[dict], read_share: float, edited_by_owner: bool, edit_mark: str,
            approved: ManuscriptVersion | None, files_root: Path | None, sells: tuple[bool, bool] = (True, True), listing: bool = False, declared: bool = False,
            originality_run: bool = False, compared_with: int = 0, pages_looked: bool = False) -> Evidence:
    """Everything the checks of ``verify`` find for this text, and for the files made from it."""
    pid = project.id
    seen = _read(book)
    texts = dict(zip(book.chapter_ids, (c.content for c in book.chapters), strict=False))
    titles = dict(zip(book.chapter_ids, (c.title for c in book.chapters), strict=False))
    problems = list(seen.problems)
    legacy = cr.stored(session, pid) is None

    # sums and answers
    said = cr.read_json(session, ANSWERS + pid)
    by_hand = [e for e in seen.sums if e.state == exercises.BY_HAND and e.key not in said]
    problems += [Problem("answer_wrong", SUMS, BLOCKER, f"The answer to {e.name[0].lower()}{e.name[1:]} is wrong", "A learner who worked it out right would think it is wrong.",
                         e.how, e.unit, quote=" ".join(e.answer.split())[:300], detail=" ".join(e.question.split())[:300], keeps="how you worked it out", mark=f"answer {e.key}")
                 for e in seen.sums if e.state == exercises.WRONG]
    if by_hand:
        problems.append(Problem("answers_by_hand", SUMS, STEP, f"{len(by_hand)} answer(s) with figures wait for somebody to work them out", "The app could not work them out from the question, so nobody knows yet whether they are right.",
                                "Work them out by hand, then say that they are right.", items=tuple(f"{e.unit}, {e.name}: {' '.join(e.question.split())[:140]} Answer: {' '.join(e.answer.split())[:100]}" for e in by_hand), mark="by hand"))

    # statements to look up
    looked = cr.read_json(session, FOUND_FACTS + pid)
    statements = facts.settle(list(seen.statements), looked, claims_svc.verdict_map(session, pid))
    statements += _doubts(doubts, titles, texts, statements)
    doubted = [s for s in statements if s.state == facts.WAITING and looked.get(s.key, {}).get("verdict") in ("wrong", "depends")]
    problems += [Problem("fact_wrong", FACTS, BLOCKER if row["verdict"] == "wrong" else STEP, "A source that Claude found says otherwise" if row["verdict"] == "wrong" else "By the source that Claude found, this is not always so",
                         "A reader who looks it up finds the same.", f"Open the source. If it is right, correct the sentence. Claude's note: {row['better']}" if row.get("better") else "Open the source and correct the sentence.",
                         s.chapter, quote=s.text[:300], detail=f"Source named by Claude: {row['source']}" if row.get("source") else "", keeps="where you looked, and why your words are right",
                         old_books=False) for s in doubted for row in (looked[s.key],)]
    waiting = [s for s in statements if s.state in (facts.WAITING, facts.FOUND) and s not in doubted]
    if waiting:
        problems.append(Problem("facts_waiting", FACTS, WARNING if legacy else STEP, f"{len(waiting)} statement(s) that nobody has looked up", "A reader who knows better will say so in a review, and the shop acts on wrong health or safety advice.",
                                "Look each one up in a source you trust, then say where you looked. Change the sentence if it is wrong." + (
                                    f" Claude named a source for {n}: open those first." if (n := sum(s.state == facts.FOUND for s in waiting)) else ""),
                                items=tuple(f"{s.chapter or 'Your plan'}: {s.text[:200]}" for s in waiting), mark="facts"))
    bare = [s for s in statements if s.state == facts.SAID]
    if risky := [s for s in bare if s.kind == facts.HEALTH]:
        problems.append(Problem("facts_health", FACTS, WARNING if legacy else STEP, f"{len(risky)} statement(s) about health or safety need a source", "Somebody could be hurt by a mistake here, so your word alone is not enough.",
                                "Write down where you looked.", items=tuple(f"{s.chapter or 'Your plan'}: {s.text[:200]}" for s in risky), mark="health"))
    elif bare:
        problems.append(Problem("facts_said", FACTS, WARNING, f"{len(bare)} statement(s) rest on your word, without a source", "If a reader asks, you have nothing to show.", "Write down where you looked.",
                                items=tuple(f"{s.chapter or 'Your plan'}: {s.text[:200]}" for s in bare), mark="said"))

    # the outline and the edits
    rows = outline(session, project)
    problems += manuscript.outline_problems(book, rows)
    asked = edits(session, pid)
    more, there = manuscript.edit_problems(book, asked)
    problems += more
    fresh, compared = _new_mistakes(book, before_edits(session, list(texts), edit_mark))
    problems += fresh

    # a second reading
    read, found = reading(session, pid, texts)
    problems += [second_read.problem(f, titles[cid]) for cid, f in found]
    if not legacy and read_share >= 0.95 and (unread := [titles[cid] for cid in texts if cid not in read]):
        problems.append(Problem("cold_reading", STAGES, STEP, "The finished text had no second reading" if len(unread) == len(texts) else
                                f"{len(unread)} chapter(s) had no second reading, or changed much since", "The checks can't follow a story or judge an argument. A reader who starts fresh finds "
                                "what they miss, such as a person who is in two places at once.", "Let a new chat read the text for problems (one copy and paste for most books). You find it under 'A second, cold reading'.",
                                items=tuple(unread[:12]), keeps="who read the finished text, and when", old_books=False, mark="cold reading"))

    # the files
    build = prod.latest_build(session, approved.id) if approved is not None else None
    reports: dict[str, contents.FileReport] = {}
    files, official = NOT_ASSESSED, {}
    if build is not None:
        reports = check_files(session, files_root, build) if files_root is not None else file_reports(session, build)
        official = epubcheck(session, build)
        file_problems = _file_problems(session, project, build, reports, files_root, sells)
        problems += file_problems
        files = BLOCKED if any(p.holds for p in file_problems) else PASSED if len(reports) == len(_FILES) else NOT_ASSESSED
    if book.kind.key == "childrens" and book.pictures:
        problems.append(Problem("pictures_by_eye", CONSISTENCY, NOTE, "The app can't compare a picture with its words", "A child notices at once when the hat has another color.",
                                "Look at every picture beside its words: who is there, what they wear, how many, day or night.", mark="by eye"))
    limits = tuple(x for r in reports.values() for x in r.limits if not (r.kind == "epub" and official))
    all_read, serious = bool(texts) and set(texts) <= read, any(f.serious for _, f in found)
    basis = Basis(read_share=read_share, edited_by_owner=edited_by_owner, second_read=all_read and not serious, second_open=all_read and serious,
                  facts=len(statements), facts_sourced=sum(s.state == facts.SOURCED for s in statements), facts_waiting=len(waiting) + len(doubted),
                  sums=sum(e.state != exercises.WORDS for e in seen.sums), sums_waiting=len(by_hand), fiction=book.kind.fiction, originality_run=originality_run, compared_with=compared_with,
                  outline_kept=bool(rows), declared=declared, files=files, epubcheck=bool(official) and official["status"] != CheckStatus.FAIL.value, listing=listing,
                  approved=approved is not None, pages_looked=pages_looked, limits=limits)
    notes = []
    if seen.sums:
        right = sum(e.state == exercises.RIGHT for e in seen.sums)
        notes.append(f"{len(seen.sums)} questions have an answer. {right} answers with figures were worked out again and are right; "
                     f"{sum(e.state == exercises.WORDS for e in seen.sums)} answers have nothing to calculate.")
    if book.kind.fiction:
        notes.append(story.looked_at(book))
    if asked:
        notes.append(f"{there} of {sum(e.taken for e in asked)} changes you agreed to were found in the text.")
    if compared:
        notes.append(f"{compared} edited chapters were compared with their text before the edit; {len(fresh)} new slip(s) came in with a correction." if fresh else
                     f"{compared} edited chapters were compared with their text before the edit; no new mistake came in with a correction.")
    if rows:
        notes.append("The chapters were compared with the outline you approved.")
    return Evidence(problems, basis, list(seen.sums), by_hand, statements, reports, official, there, sum(e.taken for e in asked), compared, [n for n in notes if n])
