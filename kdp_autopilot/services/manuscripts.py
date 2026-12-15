"""Manuscript versions and chapter revisions (Manuscript Editor).

Rules:
* Chapter text is never overwritten. Every change adds an immutable revision.
* A manuscript version is a snapshot of the latest revision of every chapter.
* Locking a version records the owner's content approval. A locked version
  can never change (enforced by database triggers). Any later edit needs the
  owner's explicit acknowledgement, is audited, and moves the project back to
  CONTENT_IN_PROGRESS; the edit becomes part of a new version, never the
  approved one.
"""

from __future__ import annotations

import difflib
import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from kdp_autopilot.db.models import Chapter, ChapterRevision, Manuscript, ManuscriptVersion, Project
from kdp_autopilot.domain.enums import CONTENT_EDIT_STATUSES, CheckStatus, PublicationStatus, RevisionSource
from kdp_autopilot.factory.chapter_checks import checks_to_dicts, overall_status, validate_chapter, word_count
from kdp_autopilot.services.audit import record_audit

OWNER = "owner"
MAX_CHAPTER_CHARS = 300_000


class ManuscriptError(ValueError):
    """A manuscript change was refused (shown to the owner as is)."""


class LockedManuscriptError(ManuscriptError):
    """The manuscript has an approved (locked) version; editing needs explicit acknowledgement."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def get_manuscript(session: Session, manuscript_id: int) -> Manuscript:
    manuscript = session.get(Manuscript, manuscript_id)
    if manuscript is None:
        raise ManuscriptError(f"Manuscript {manuscript_id} does not exist")
    return manuscript


def get_chapter(session: Session, chapter_id: int) -> Chapter:
    chapter = session.get(Chapter, chapter_id)
    if chapter is None:
        raise ManuscriptError(f"Chapter {chapter_id} does not exist")
    return chapter


def latest_revision(session: Session, chapter_id: int) -> ChapterRevision | None:
    return session.scalar(
        select(ChapterRevision).where(ChapterRevision.chapter_id == chapter_id)
        .order_by(ChapterRevision.revision_no.desc()).limit(1)
    )


def latest_version(session: Session, manuscript_id: int) -> ManuscriptVersion | None:
    return session.scalar(
        select(ManuscriptVersion).where(ManuscriptVersion.manuscript_id == manuscript_id)
        .order_by(ManuscriptVersion.version_no.desc()).limit(1)
    )


def locked_version(session: Session, manuscript_id: int) -> ManuscriptVersion | None:
    """The newest approved version, if any."""
    return session.scalar(
        select(ManuscriptVersion).where(ManuscriptVersion.manuscript_id == manuscript_id,
                                        ManuscriptVersion.locked_at.is_not(None))
        .order_by(ManuscriptVersion.version_no.desc()).limit(1)
    )


def is_locked(session: Session, manuscript_id: int) -> bool:
    """True when the newest version is approved, so any edit would depart from approved content."""
    newest = latest_version(session, manuscript_id)
    return newest is not None and newest.locked_at is not None


def chapter_points(chapter: Chapter) -> list[str]:
    raw = chapter.brief_points_json or chapter.key_points_json
    return list(json.loads(raw)) if raw else []


def add_revision(
    session: Session,
    chapter_id: int,
    content: str,
    *,
    source: RevisionSource,
    generation_id: int | None = None,
    note: str | None = None,
    acknowledge_locked: bool = False,
    actor: str = OWNER,
) -> ChapterRevision:
    chapter = get_chapter(session, chapter_id)
    content = (content or "").replace("\r\n", "\n").strip()
    if not content:
        raise ManuscriptError("Chapter text cannot be empty.")
    if len(content) > MAX_CHAPTER_CHARS:
        raise ManuscriptError(f"Chapter text is longer than {MAX_CHAPTER_CHARS:,} characters.")
    if "\x00" in content:
        raise ManuscriptError("Chapter text contains a NUL byte.")
    previous = latest_revision(session, chapter_id)
    if previous is not None and previous.content_hash == _sha(content):
        raise ManuscriptError("This text is the same as the current revision; nothing was saved.")
    locked = is_locked(session, chapter.manuscript_id)
    if locked and not acknowledge_locked:
        raise LockedManuscriptError(
            "This manuscript has an approved version. Confirm that you want to edit it; the approved "
            "version stays unchanged and your edit goes into a new version."
        )
    checks = validate_chapter(content, title=chapter.title, target_words=chapter.target_words,
                              points=chapter_points(chapter))
    next_no = (session.scalar(select(func.max(ChapterRevision.revision_no))
                              .where(ChapterRevision.chapter_id == chapter_id)) or 0) + 1
    revision = ChapterRevision(
        chapter_id=chapter_id, revision_no=next_no, content=content, content_hash=_sha(content),
        word_count=word_count(content), source=source, generation_id=generation_id,
        validation_status=overall_status(checks), validation_json=json.dumps(checks_to_dicts(checks)),
        note=(note or "").strip()[:500] or None,
    )
    session.add(revision)
    project = chapter.manuscript.project
    if project.status in (PublicationStatus.DRAFT, PublicationStatus.RESEARCH_APPROVED) or (
            locked and project.status in CONTENT_EDIT_STATUSES):
        project.status = PublicationStatus.CONTENT_IN_PROGRESS
    session.flush()
    record_audit(session, "chapter_revision_added", actor=actor, entity_type="chapter", entity_id=str(chapter_id),
                 details={"revision": next_no, "source": source.value, "words": revision.word_count,
                          "validation": revision.validation_status.value, "generation_id": generation_id})
    if locked:
        record_audit(session, "edited_after_content_approval", actor=actor, entity_type="manuscript",
                     entity_id=str(chapter.manuscript_id), details={"chapter_id": chapter_id, "revision": next_no})
    return revision


@dataclass(frozen=True)
class CurrentState:
    chapters: list[dict]
    content_hash: str
    word_count: int
    complete: bool
    failing_chapters: list[str]


def current_state(session: Session, manuscript: Manuscript) -> CurrentState:
    entries, words, missing, failing = [], 0, False, []
    for chapter in manuscript.chapters:
        rev = latest_revision(session, chapter.id)
        if rev is None:
            missing = True
            entries.append({"chapter_id": chapter.id, "position": chapter.position, "title": chapter.title,
                            "revision_id": None, "revision_no": None, "content_hash": None})
            continue
        words += rev.word_count
        if rev.validation_status == CheckStatus.FAIL:
            failing.append(chapter.title)
        entries.append({"chapter_id": chapter.id, "position": chapter.position, "title": chapter.title,
                        "revision_id": rev.id, "revision_no": rev.revision_no, "content_hash": rev.content_hash})
    fingerprint = json.dumps(
        {"title": manuscript.title, "subtitle": manuscript.subtitle,
         "chapters": [(e["position"], e["title"], e["content_hash"]) for e in entries]},
        sort_keys=True,
    )
    return CurrentState(entries, _sha(fingerprint), words, bool(entries) and not missing, failing)


def create_version(session: Session, manuscript_id: int, *, note: str | None = None,
                   actor: str = OWNER) -> ManuscriptVersion:
    manuscript = get_manuscript(session, manuscript_id)
    if not manuscript.title:
        raise ManuscriptError("Choose a title before saving a manuscript version.")
    if not manuscript.chapters:
        raise ManuscriptError("Create the table of contents before saving a manuscript version.")
    state = current_state(session, manuscript)
    if not any(e["revision_id"] for e in state.chapters):
        raise ManuscriptError("No chapter has any text yet.")
    previous = latest_version(session, manuscript_id)
    if previous is not None and previous.content_hash == state.content_hash:
        raise ManuscriptError(f"Nothing has changed since version {previous.version_no}.")
    version = ManuscriptVersion(
        manuscript_id=manuscript_id, version_no=(previous.version_no + 1) if previous else 1,
        title=manuscript.title, subtitle=manuscript.subtitle,
        chapters_json=json.dumps([{k: v for k, v in e.items() if k != "content_hash"} for e in state.chapters]),
        content_hash=state.content_hash, word_count=state.word_count, note=(note or "").strip()[:500] or None,
    )
    session.add(version)
    session.flush()
    record_audit(session, "manuscript_version_saved", actor=actor, entity_type="manuscript",
                 entity_id=str(manuscript_id), details={"version": version.version_no, "words": state.word_count,
                                                         "complete": state.complete})
    return version


def lock_version(session: Session, version_id: int, *, actor: str = OWNER) -> ManuscriptVersion:
    """Record the owner's content approval of one version (stage 14: the assembled manuscript)."""
    version = session.get(ManuscriptVersion, version_id)
    if version is None:
        raise ManuscriptError(f"Version {version_id} does not exist")
    if version.locked_at is not None:
        raise ManuscriptError(f"Version {version.version_no} is already approved.")
    manuscript = version.manuscript
    newest = latest_version(session, manuscript.id)
    if newest is None or newest.id != version.id:
        raise ManuscriptError("Only the newest version can be approved.")
    state = current_state(session, manuscript)
    if state.content_hash != version.content_hash:
        raise ManuscriptError("The manuscript has changed since this version was saved. Save a new version first.")
    if not state.complete:
        raise ManuscriptError("Every chapter needs text before the manuscript can be approved.")
    if state.failing_chapters:
        raise ManuscriptError("These chapters fail their structure checks: " + ", ".join(state.failing_chapters))
    version.locked_at = _now()
    version.locked_by = actor
    if manuscript.project.status in CONTENT_EDIT_STATUSES:
        manuscript.project.status = PublicationStatus.CONTENT_COMPLETE
    session.flush()
    record_audit(session, "manuscript_content_approved", actor=actor, entity_type="manuscript",
                 entity_id=str(manuscript.id), details={"version": version.version_no, "hash": version.content_hash})
    return version


def version_chapters(session: Session, version: ManuscriptVersion) -> list[tuple[dict, ChapterRevision | None]]:
    out = []
    for entry in json.loads(version.chapters_json):
        rev = session.get(ChapterRevision, entry["revision_id"]) if entry.get("revision_id") else None
        out.append((entry, rev))
    return out


def assemble_markdown(session: Session, version_id: int) -> str:
    """The full manuscript of one version as Markdown (Cover Studio makes the DOCX, PDF and EPUB files)."""
    version = session.get(ManuscriptVersion, version_id)
    if version is None:
        raise ManuscriptError(f"Version {version_id} does not exist")
    parts = [f"# {version.title}"]
    if version.subtitle:
        parts.append(f"## {version.subtitle}")
    status = "approved" if version.locked_at else "draft"
    parts.append(f"<!-- Manuscript version {version.version_no} ({status}), {version.word_count:,} words -->")
    for entry, rev in version_chapters(session, version):
        if rev is None:
            parts.append(f"# {entry['title']}\n\n*(No text yet.)*")
        else:
            parts.append(rev.content)
    return "\n\n".join(parts).strip() + "\n"


def revision_diff(older: ChapterRevision, newer: ChapterRevision) -> str:
    return "".join(difflib.unified_diff(
        older.content.splitlines(keepends=True), newer.content.splitlines(keepends=True),
        fromfile=f"revision {older.revision_no}", tofile=f"revision {newer.revision_no}",
    ))


def project_manuscript(session: Session, project_id: str) -> Manuscript:
    project = session.get(Project, project_id)
    if project is None or project.manuscript is None:
        raise ManuscriptError("This project has no manuscript.")
    return project.manuscript
