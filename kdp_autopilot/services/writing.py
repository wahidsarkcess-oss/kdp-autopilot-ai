"""The writing check as a service (v0.17.0): flag what Quality Control would block right after a chapter is pasted,
ask Claude to fix it with a ready-made prompt, and put the fixes in.

Before the text is approved, fixes go straight into the chapter as a new revision (the owner reads every chapter
before approving it). After approval, the approved version never changes: fixes become proposed corrections that
the owner accepts or rejects in Quality Control, as with every other correction.

Nothing here verifies a claim, cites a source the owner has not added, or approves anything.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from kdp_autopilot.domain.enums import RevisionSource
from kdp_autopilot.quality import writing_check as wc
from kdp_autopilot.services import book_factory as bf
from kdp_autopilot.services import claims as claims_svc
from kdp_autopilot.services import manuscripts as ms
from kdp_autopilot.services.audit import record_audit

OWNER = "owner"
MAX_SOURCES = 25


class WritingCheckError(ValueError):
    """A fix was refused (shown to the owner as is)."""


@dataclass(frozen=True)
class ChapterFlags:
    chapter_id: int
    title: str
    flags: list[wc.Flag]


@dataclass(frozen=True)
class FixRequest:
    chapter_id: int
    title: str
    prompt: str
    sentences: tuple[str, ...]  # the flagged sentences, in prompt order (checked again when the answer is pasted)


@dataclass
class FixResult:
    changed: int = 0
    kept: int = 0
    deleted: int = 0
    corrections: list[int] = field(default_factory=list)  # proposed correction ids (approved text only)
    problems: list[str] = field(default_factory=list)
    remaining: int = 0  # flags left in the chapter afterwards (draft text only)


def author_sources(session: Session) -> list[str]:
    """The owner's Reference library, as citations the writing prompts may use (and the only ones)."""
    from kdp_autopilot.services import evidence as ev  # evidence imports claims, which this module also uses
    return [ev.format_citation(s) for s in ev.list_sources(session)][:MAX_SOURCES]


def sources_block(session: Session) -> str:
    sources = author_sources(session)
    if not sources:
        return ("The author's sources: none added yet. So do not cite any source: for clinical figures, teach the "
                "principle and point the reader to their organisation's chart, policy or the national guideline.")
    return "The author's sources (the only ones you may cite):\n" + "\n".join(f"- {s}" for s in sources)


def _texts(session: Session, project_id: str, version_id: int | None) -> list[tuple[int, str, str]]:
    """(chapter id, title, text): the version's text, or the newest text of each written chapter."""
    if version_id is not None:
        from kdp_autopilot.services import originality as og
        version = og.get_version(session, version_id)
        if version.manuscript.project_id != project_id:
            raise WritingCheckError("That version belongs to another book.")
        out = []
        for entry, revision in ms.version_chapters(session, version):
            if revision is not None:
                out.append((entry["chapter_id"], entry["title"], revision.content))
        return out
    project = bf.get_project(session, project_id)
    out = []
    for chapter in project.manuscript.chapters:
        revision = ms.latest_revision(session, chapter.id)
        if revision is not None:
            out.append((chapter.id, chapter.title, revision.content))
    return out


def chapter_flags(session: Session, project_id: str, *, version_id: int | None = None) -> list[ChapterFlags]:
    """Every written chapter with at least one flag, in book order."""
    from kdp_autopilot.services import originality as og
    project = bf.get_project(session, project_id)
    if og.is_story(session, project):
        return []  # a story states no facts to source
    clinical = claims_svc.is_clinical(session, project_id)
    out = []
    for chapter_id, title, text in _texts(session, project_id, version_id):
        flags = wc.review(text, clinical=clinical)
        if flags:
            out.append(ChapterFlags(chapter_id, title, flags))
    return out


def total_flags(session: Session, project_id: str, *, version_id: int | None = None) -> int:
    return sum(len(c.flags) for c in chapter_flags(session, project_id, version_id=version_id))


def _one(session: Session, project_id: str, chapter_id: int, version_id: int | None) -> tuple[str, str, list]:
    for cid, title, text in _texts(session, project_id, version_id):
        if cid == chapter_id:
            return title, text, wc.review(text, clinical=claims_svc.is_clinical(session, project_id))
    raise WritingCheckError("That chapter has no text yet.")


def fix_request(session: Session, project_id: str, chapter_id: int, *, version_id: int | None = None) -> FixRequest:
    title, _, flags = _one(session, project_id, chapter_id, version_id)
    if not flags:
        raise WritingCheckError("Nothing in this chapter is flagged.")
    sources = author_sources(session)
    prompt = wc.fix_prompt(title, flags, sources, clinical=claims_svc.is_clinical(session, project_id))
    return FixRequest(chapter_id, title, prompt, tuple(f.sentence for f in flags))


def apply_fix_answer(session: Session, project_id: str, chapter_id: int, sentences: tuple[str, ...], answer: str,
                     *, version_id: int | None = None, actor: str = OWNER, tool: str = "Claude") -> FixResult:
    """Put Claude's fixes in: as a new revision of a draft chapter, or as proposed corrections to an approved
    version. Refused if the chapter changed since the prompt was made (the numbers would point elsewhere).

    ``tool`` names who wrote the fixes ("Claude" for a pasted answer, "OpenRouter (<model>)" for v0.19); either way
    the fixed text counts as AI-written."""
    if not (answer or "").strip():
        raise WritingCheckError("Paste Claude's answer first; the box is empty.")
    title, text, flags = _one(session, project_id, chapter_id, version_id)
    if tuple(f.sentence for f in flags) != tuple(sentences):
        raise WritingCheckError("This chapter changed since the prompt was made. Copy the new prompt into Claude.")
    fixes = wc.read_fixes(answer, len(flags))
    result = FixResult(kept=len(fixes.kept), deleted=sum(1 for v in fixes.replacements.values() if not v),
                       problems=list(fixes.problems))
    if not fixes.replacements:
        if not fixes.kept:
            raise WritingCheckError(" ".join(fixes.problems) or "No fixes were found in the answer.")
        return result

    if version_id is None:
        project = bf.get_project(session, project_id)
        if ms.is_locked(session, project.manuscript.id):
            raise WritingCheckError("This book's text is approved: fix it in Quality Control, where each fix "
                                    "becomes a correction for you to accept.")
        new_text, problems = wc.apply_fixes(text, flags, fixes)
        result.problems += problems
        if new_text == text:
            raise WritingCheckError(" ".join(result.problems) or "Nothing changed.")
        source = RevisionSource.MANUAL_CLAUDE if tool == "Claude" else RevisionSource.OLLAMA  # see bf._SOURCE_FOR
        ms.add_revision(session, chapter_id, new_text, source=source,
                        note=f"Writing check: {len(fixes.replacements)} sentence(s) fixed by {tool}"[:500], actor=actor)
        result.changed = len(fixes.replacements) - len(problems)
        result.remaining = len(wc.review(new_text, clinical=claims_svc.is_clinical(session, project_id)))
    else:
        from kdp_autopilot.services import corrections as corr
        for n, new in sorted(fixes.replacements.items()):
            flag = flags[n - 1]
            matches = list(wc._span_pattern(flag.sentence).finditer(text))
            if len(matches) != 1:
                result.problems.append(f"FIX {n}: the sentence was not found exactly once, so no correction was "
                                       "made for it.")
                continue
            try:
                row = corr.propose(session, version_id, chapter_id, matches[0].group(0), new,
                                   kind="CITATION" if flag.marked else "CLAIM",
                                   summary=f"Writing check fix from {tool}: {flag.reason}"[:500], actor=actor)
            except corr.CorrectionError as exc:
                result.problems.append(f"FIX {n}: {exc}")
                continue
            result.corrections.append(row.id)
        result.changed = len(result.corrections)
    record_audit(session, "writing_check_fixes_applied", actor=actor, entity_type="chapter", entity_id=str(chapter_id),
                 details={"chapter": title[:200], "flags": len(flags), "changed": result.changed,
                          "kept": result.kept, "deleted": result.deleted, "version": version_id,
                          "corrections": result.corrections, "tool": tool[:120]})
    return result
